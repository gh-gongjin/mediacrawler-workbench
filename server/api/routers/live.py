# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播接口（docs/10 §6）。

P1 起会话是真会话：``POST /sessions`` 走 ``LiveSessionManager``，配额、排队、
ffmpeg 录制、入库都是真实状态。**没有实现适配器的平台仍然明确拒绝**，
不返回假的「录制中」。

P2 起「观看」是真的：``GET /hls/{sid}/{name}`` 服务**正在录的那份本地分片**
（与源协议无关，FLV 会话也能播），``/ws/live`` 每秒推一次会话快照替代轮询。
两个端点都不接受 ``url`` 入参，中继只服务自己登记过的 token——不是开放代理。

P2 补「默认只看不录」：``POST /sessions`` 的 ``record`` 默认 ``false``，
只观看时同样拉流切片供播放，但分片只做环形缓冲、结束不入库；
要录制必须显式传 ``record: true``。
"""

from __future__ import annotations

import asyncio
import inspect
import time
from pathlib import Path
from typing import Any, Dict, Tuple

import httpx
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from media_platform.douyin.exception import DouYinSearchBlocked

from ..services import (
    live_danmaku,
    live_patrol,
    live_probe_patrol,
    live_relay,
    live_session,
    live_settings,
    live_state,
)
from ..services.douyin_resolver import ResolverUnavailable, resolver_status_code
from ..services.live_sites import (
    GROUP_DOMESTIC,
    GROUP_IPTV,
    GROUP_LABELS,
    GROUP_OVERSEAS,
    P0_BLOCKED_REASONS,
    PLATFORM_SPECS,
    ApiChanged,
    NetworkFailure,
    RoomSearch,
    is_retired_link,
    parse_share_link,
    probe_status,
    registry,
)
from ..services.live_sites.base import CategoryProvider, RecommendProvider
from ..services.live_sites.quality_label import normalize as quality_label_normalize
from ..services.live_sites.share_resolver import ShareLinkError, resolve_share_link
from ..services.live_sites.sites.iptv import parse_m3u
from ..services.live_sites.transport import resolve_platform_cookie

router = APIRouter(prefix="/live", tags=["live"])

_ERROR_MESSAGES: Dict[str, str] = {
    "retired": "该平台已停用，历史房间仍可保留，但不再解析新链接",
    "unsupported_platform": "无法识别的直播平台",
    "empty_room_id": "房间号不能为空",
    "duplicate_room": "这个房间已经在关注列表里",
    "room_not_found": "关注列表里没有这个房间",
    "unsupported_link": "无法识别的链接形态；请粘贴直播间主页链接，或手动填平台与房间号",
    "short_link_pending": "短链解析属于 P0 探针范围，当前请改用直播间主页链接",
    "platform_not_implemented": "该平台尚无真实取流适配器（P0 未跑到媒体首字节），不能启动录制",
    "queue_full": "录制队列已满，先停掉一些会话再试",
    "session_not_found": "没有这个录制会话",
    "session_not_active": "会话已经结束，改不了录制方式",
    "record_downgrade_unsupported": "会话进行中不能关掉录制；要停请先停止会话",
    "no_line": "平台未返回可播线路，未启动录制",
}


def _http_error(code: str, status: int = 409) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={
            "code": code,
            "message": _ERROR_MESSAGES.get(code, code),
        },
    )


def _settings_response() -> Dict[str, Any]:
    data = live_settings.get()
    counts = live_session.counts()
    return {**data, **counts, "p0_pending": not registry.implemented_ids()}


class LiveSettingsUpdate(BaseModel):
    max_concurrency: int | None = None
    queue_capacity: int | None = None
    auto_record: bool | None = None
    prefetch_enabled: bool | None = None
    prefetch_max_mb: int | None = None
    reconnect_max: int | None = None
    record_max_gb: int | None = None
    watch_buffer_seconds: int | None = None
    watch_flv_direct: bool | None = None
    auto_highlights: bool | None = None
    disk_auto_prune: bool | None = None
    auto_split_minutes: int | None = None
    webhook_url: str | None = None


class AddRoomRequest(BaseModel):
    platform: str | None = None
    room_id: str | None = None
    name: str | None = None
    url: str | None = None


class WatchRequest(BaseModel):
    enabled: bool


class StartSessionRequest(BaseModel):
    room_id: str
    quality_id: str | None = None
    # 默认只看不录：不传 record 就是纯观看（环形缓冲、不入库）。
    # 要录必须显式传 true，避免「忘了传就默默录满一块盘」。
    record: bool = False


@router.get("/settings")
async def get_settings():
    return _settings_response()


@router.put("/settings")
async def save_settings(request: LiveSettingsUpdate):
    payload = request.model_dump(exclude_none=True)
    # 配置落盘是同步 IO，放线程里；派发必须在事件循环里做，所以分开调
    await asyncio.to_thread(live_settings.apply_settings, payload)
    live_session.dispatch()
    return _settings_response()


class WebhookTestRequest(BaseModel):
    url: str = ""


@router.post("/webhook/test")
async def test_webhook(request: WebhookTestRequest):
    ok = await live_settings.emit_webhook(
        "live.test",
        "拾流直播通知测试",
        "Webhook 连通性测试成功，开播与录制完成时将自动推送消息。",
        url=request.url,
    )
    if not ok:
        raise _http_error("webhook_send_failed", 502)
    return {"ok": True}


@router.get("/platforms")
async def get_platforms():
    implemented = set(registry.implemented_ids())
    items = []
    for platform_id, name, group in PLATFORM_SPECS:
        status = probe_status(platform_id)
        items.append(
            {
                "id": platform_id,
                "name": name,
                "group": group,
                "group_label": GROUP_LABELS[group],
                "implemented": platform_id in implemented,
                "probe_status": status,
                "requires_login": None,
                "retired": False,
                "capabilities": sorted(registry.capabilities(platform_id)),
                # 平台探针巡检的最近一条结果（§25）。纯只读，与 probe_status
                # （P0 静态证据）分开：一个说「当初验过」，一个说「现在还通不通」。
                # 没巡检过的已实现平台 status 为空，前端显示「未检测」，不编造结论。
                "link_check": {
                    **live_probe_patrol.platform_result(platform_id),
                    **(
                        {"status": "not_implemented", "reason": "not_implemented"}
                        if platform_id not in implemented
                        else {}
                    ),
                },
                "next_action": P0_BLOCKED_REASONS.get(
                    platform_id,
                    "已接入，可录制" if platform_id in implemented else "未实现适配器",
                ),
            }
        )
    groups = []
    for group in (GROUP_DOMESTIC, GROUP_OVERSEAS, GROUP_IPTV):
        groups.append(
            {
                "id": group,
                "label": GROUP_LABELS[group],
                "count": sum(1 for item in items if item["group"] == group),
                "implemented": sum(
                    1 for item in items if item["group"] == group and item["implemented"]
                ),
            }
        )
    return {
        "groups": groups,
        "items": items,
        "total": len(items),
        "implemented_total": len(implemented),
        "p0_pending": not implemented,
    }


@router.get("/rooms")
async def get_rooms():
    items = await asyncio.to_thread(live_state.rooms)
    # 把巡检拿到的实时开播态并进响应，但**不覆盖**落盘的 status：
    # 一个是「用户意图 + 适配器可用性」，一个是「上一轮巡检看到什么」，
    # 混成一个字段会让「房间明明在播却显示 pending_p0」这种假象更难查。
    seen = live_patrol.snapshot().get("rooms") or {}
    for item in items:
        info = seen.get(str(item.get("id") or ""))
        if info:
            item["live_status"] = info.get("status", "")
            item["live_checked_at"] = info.get("checked_at", 0.0)
    return {"items": items, "total": len(items)}


@router.get("/rooms/search")
async def search_rooms(
    platform: str = Query("douyin"),
    q: str = Query(..., min_length=1),
):
    """按主播昵称模糊搜直播间。**能力靠协议探测**，不按平台名写分支。

    目前抖音（浏览器搜创作者）与虎牙（``getSearchContent``）实现了它；
    其它平台一律 ``search_unsupported``，不返回空列表假装搜过了。
    """
    pid = (platform or "").strip() or "douyin"
    adapter = registry.get(pid)
    if adapter is None or not isinstance(adapter, RoomSearch):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "search_unsupported",
                "message": "这个平台还没有按昵称搜直播间的能力",
            },
        )
    try:
        items = await adapter.search_rooms(q)
    except ResolverUnavailable as exc:
        raise HTTPException(status_code=resolver_status_code(exc), detail=str(exc)) from exc
    except DouYinSearchBlocked as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except (NetworkFailure, ApiChanged) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "search_upstream_failed", "message": exc.message},
        ) from exc
    return {"platform": pid, "query": q.strip(), "items": items}


@router.post("/rooms")
async def add_room(request: AddRoomRequest):
    platform = (request.platform or "").strip()
    room_id = (request.room_id or "").strip()
    room_name = (request.name or "").strip()
    if request.url:
        try:
            resolved = await resolve_share_link(request.url)
        except ShareLinkError as exc:
            raise _http_error(exc.code, 400) from exc
        platform = resolved["platform"]
        room_id = resolved["room_id"]
        if not room_name:
            room_name = resolved.get("name", "")
    room, code = await asyncio.to_thread(
        live_state.add_room, platform, room_id, room_name
    )
    if code:
        raise _http_error(code, 409 if code == "duplicate_room" else 400)
    return room


@router.delete("/rooms/{room_id}")
async def delete_room(room_id: str):
    removed = await asyncio.to_thread(live_state.remove_room, room_id)
    if not removed:
        raise _http_error("room_not_found", 404)
    return {"removed": room_id}


@router.post("/rooms/{room_id}/watch")
async def set_watch(room_id: str, request: WatchRequest):
    """关注开关：只决定房间在不在关注列表，**不影响**是否自动录。"""
    room = await asyncio.to_thread(live_state.set_watch, room_id, request.enabled)
    if room is None:
        raise _http_error("room_not_found", 404)
    return room


@router.post("/rooms/{room_id}/auto-record")
async def set_auto_record(room_id: str, request: WatchRequest):
    """开播自动录开关（P3）。与关注解耦：关注是列表语义，这里是录制意图。"""
    room, code = await asyncio.to_thread(
        live_state.set_auto_record, room_id, request.enabled
    )
    if code == "room_not_found":
        raise _http_error(code, 404)
    if code == "platform_not_implemented":
        raise _http_error(code, 409)
    return room


class RoomQualityRequest(BaseModel):
    quality_id: str = ""


@router.post("/rooms/{room_id}/quality")
async def set_room_quality(room_id: str, request: RoomQualityRequest):
    room, code = await asyncio.to_thread(
        live_state.set_preferred_quality, room_id, request.quality_id
    )
    if room is None:
        raise _http_error(code or "room_not_found", 404)
    return {"room": room}


class RoomRulesRequest(BaseModel):
    record_keywords: str = ""
    record_schedule: str = ""


@router.post("/rooms/{room_id}/rules")
async def set_room_rules(room_id: str, request: RoomRulesRequest):
    room, code = await asyncio.to_thread(
        live_state.set_record_rules,
        room_id,
        request.record_keywords,
        request.record_schedule,
    )
    if room is None:
        raise _http_error(code or "room_not_found", 404)
    return {"room": room}


@router.post("/recordings/{sid}/burn-danmaku")
async def burn_recording_danmaku(sid: str):
    from ..services import live_danmaku

    ok, code, result = await live_danmaku.burn_danmaku_to_recording(sid)
    if not ok:
        raise _http_error(code or "burn_failed", 404 if "not_found" in code else 409)
    return {"ok": True, "recording": result}


@router.get("/sessions/{sid}/subtitles")
async def get_session_subtitles(sid: str, target_lang: str = Query("zh", max_length=16)):
    from ..services import live_danmaku

    ok, code, result = await live_danmaku.live_segment_subtitles(sid, target_lang=target_lang)
    if not ok:
        raise _http_error(code or "session_not_found", 404)
    return result


@router.get("/sessions")
async def get_sessions():
    # 带 danmaku：与 /ws/live 的快照同形，WebSocket 断开退回轮询时弹幕列表不会突然清空
    items = live_session.sessions()
    return {"items": items, "danmaku": live_session.danmaku_map(items), **live_session.counts()}


@router.get("/patrol")
async def get_patrol():
    """开播自动录巡检的最近状态（每平台结果、失败原因、上一轮起了什么）。"""
    return live_patrol.snapshot()


@router.post("/patrol/run")
async def run_patrol():
    """手动跑一轮巡检。

    调度器自己跑的时候不用这个接口；它是给「刚打开开关想立刻确认一下」用的。
    巡检内部有重入保护，连点不会叠着打平台接口。
    """
    return await live_patrol.tick_once()


@router.get("/probe-patrol")
async def get_probe_patrol():
    """平台探针巡检快照：每平台一条取流链路结果、计数与失败原因（§25）。

    与 ``/patrol`` 完全分开：那边是开播状态（服务于自动录，会起停会话），
    这边是取流链路健康（纯只读，不起停任何东西）。
    """
    return live_probe_patrol.snapshot()


@router.post("/probe-patrol/run")
async def run_probe_patrol():
    """手动跑一轮平台探针巡检，给「平台接入状态」页的「立即检测」按钮用。"""
    return await live_probe_patrol.tick_once()


@router.post("/sessions")
async def start_session(request: StartSessionRequest):
    room = await asyncio.to_thread(live_state.get_room, request.room_id)
    if room is None:
        raise _http_error("room_not_found", 404)
    session, code = await live_session.start(
        room, request.quality_id or "", record=bool(request.record)
    )
    if code == "platform_not_implemented":
        raise _http_error(code, 409)
    if code == "queue_full":
        raise _http_error(code, 429)
    # already_running 是幂等语义：返回现有会话，不新建、不报错
    return {"session": session, "code": code}


@router.post("/sessions/{sid}/stop")
async def stop_session(sid: str):
    stopped = await asyncio.to_thread(live_session.stop, sid)
    if not stopped:
        raise _http_error("session_not_found", 404)
    return {"stopped": sid}


class SessionRecordRequest(BaseModel):
    record: bool = True


@router.post("/sessions/{sid}/record")
async def set_session_record(sid: str, request: SessionRecordRequest):
    """会话内补录：只看不录 → 录制（docs/10 §22 补充）。

    只做单向升级：分片本来就在写，升级只是停掉环形回收、把 record 置真，
    不必停流重拉（重拉丢现场，抖音还要再赌一次风控）。已经在缓冲窗口外被删掉
    的分片补不回来，页面按 ``record_upgraded_at`` 如实标注。

    **反向不支持**：删掉的分片不可逆，硬降级等于替用户丢素材；要停就停会话。
    """
    if not request.record:
        raise _http_error("record_downgrade_unsupported", 409)
    upgraded, code = await asyncio.to_thread(live_session.upgrade_to_record, sid)
    if not upgraded:
        raise _http_error(code, 404 if code == "session_not_found" else 409)
    session = live_session.session(sid)
    return {"session": session.as_dict() if session is not None else None}


@router.post("/sessions/{sid}/hls-fallback")
async def ensure_session_hls_fallback(sid: str):
    """FLV 直推异常时按需拉起本地 ffmpeg HLS 切片作为回退。"""
    ok, code = await asyncio.to_thread(live_session.ensure_hls_fallback, sid)
    if not ok:
        raise _http_error(code, 404 if code == "session_not_found" else 409)
    session = live_session.session(sid)
    return {"session": session.as_dict() if session is not None else None}


class SessionQualityRequest(BaseModel):
    # 空串 = 回到「自动」（由平台决定给哪一档），与起播时的语义一致
    quality_id: str = ""


class SessionClipRequest(BaseModel):
    seconds: int = 60


@router.post("/sessions/{sid}/clip")
async def clip_live_session(sid: str, request: SessionClipRequest):
    """边录边剪：无损截取当前直播会话最近 N 秒分片并入库。"""
    ok, code, clip = await live_session.clip_recent(sid, request.seconds)
    if not ok:
        raise _http_error(code, 404 if code == "session_not_found" else 409)
    return {"ok": True, "clip": clip}


@router.post("/sessions/{sid}/quality")
async def set_session_quality(sid: str, request: SessionQualityRequest):
    """会话中换清晰度。

    与补录（``/record``）不同，这里**必须**重开一路 ffmpeg：抖音的档位码就是
    流地址的 key，换档等于换流，平台不给轨道级切换。但会话不换——分片目录、
    续号、录像开关都留着，成片只有切换处一次分辨率跳变，不会断成两段。
    """
    switched, code = await asyncio.to_thread(
        live_session.switch_quality, sid, request.quality_id
    )
    if not switched:
        raise _http_error(code, 404 if code == "session_not_found" else 409)
    session = live_session.session(sid)
    return {"session": session.as_dict() if session is not None else None}


# 档位查询要真去问平台一次（抖音 enter / B站 playinfo），房间里点来点去会重复
# 打接口。15 秒缓存足够覆盖「选中房间 → 点开始」这段手速，也不至于让档位陈旧。
_QUALITY_TTL_SECONDS = 15.0
_qualities_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _quality_options(items: Any) -> list:
    """适配器的档位表有两种键名（id/label 与 quality_id/quality_label），统一成前者。"""
    options = []
    seen = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        qid = str(item.get("id") or item.get("quality_id") or "").strip()
        if not qid or qid in seen:
            continue
        seen.add(qid)
        label = str(item.get("label") or item.get("quality_label") or "").strip() or qid
        options.append({"id": qid, "label": label})
    return options


@router.get("/rooms/{room_id}/qualities")
async def get_room_qualities(room_id: str, refresh: bool = False):
    """房间可选清晰度（起播前查）。

    只列适配器**实际下发过**的档位：平台没给档位码就返回空表，页面据此说
    「该平台没有可切换档位」，而不是摆四个点不动的按钮糊弄人。
    """
    room = await asyncio.to_thread(live_state.get_room, room_id)
    if room is None:
        raise _http_error("room_not_found", 404)
    platform = str(room.get("platform") or "")
    adapter = registry.get(platform)
    response: Dict[str, Any] = {
        "room_key": room_id,
        "platform": platform,
        "implemented": adapter is not None,
        "items": [],
        "applied_quality_id": "",
        "applied_quality_label": "",
        "reason": "" if adapter is not None else "platform_not_implemented",
    }
    if adapter is None:
        return response

    now = time.monotonic()
    cached = _qualities_cache.get(room_id)
    if not refresh and cached is not None and now - cached[0] < _QUALITY_TTL_SECONDS:
        return cached[1]

    try:
        play = await adapter.get_play_info(str(room.get("room_id") or room_id), "")
    except Exception as error:  # noqa: BLE001 - 起播前的查询失败只影响下拉，不该把页面打成 500
        response["reason"] = str(error)[:160] or error.__class__.__name__
        return response

    response["items"] = _quality_options(play.qualities)
    response["applied_quality_id"] = play.applied_quality_id
    response["applied_quality_label"] = quality_label_normalize(
        platform, play.applied_quality_id
    )
    _qualities_cache[room_id] = (now, response)
    return response


@router.get("/hls/{sid}/{name}")
async def local_hls(sid: str, name: str):
    """同源播放：``index.m3u8`` + token 分段，**不接受任何 URL 入参**。

    播放列表优先取**本地正在录的分片**（与源协议无关，FLV 会话也能播），
    本地还没切出第一片时才回退到改写上游列表（仅 HLS 源）。
    """
    if not sid or ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status_code=404, detail={"code": "invalid_path"})
    lease = live_relay.relay.get_lease(sid)
    if lease is None:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})
    try:
        if name == live_relay.PLAYLIST_NAME:
            body = live_relay.relay.local_playlist(sid)
            if body is not None:
                content_type = live_relay.PLAYLIST_TYPE
            else:
                # 本地还没切出第一片：HLS 源先去取上游列表，FLV 源没有上游列表可读，
                # 就发一份**合法空窗口**。发 404 会让 hls.js 把「等首片」算成致命错误，
                # 播放器停在「播放失败」不再自愈（2026-12-03 现场，docs/10 §36）。
                try:
                    content_type, body = await live_relay.relay.fetch_playlist(sid)
                except KeyError:
                    content_type = live_relay.PLAYLIST_TYPE
                    body = live_relay.build_empty_playlist()
        else:
            content_type, body = await live_relay.relay.fetch_object(sid, name)
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    except ValueError as error:
        raise HTTPException(status_code=502, detail={"code": str(error)})
    return Response(
        content=body,
        media_type=content_type,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/flv/{sid}")
async def local_flv(sid: str):
    """HTTP-FLV 低延迟直推中继：只服务已登记租约的 FLV 会话，供纯观看秒开。"""
    lease = live_relay.relay.get_lease(sid)
    if lease is None or lease.expired():
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    if lease.protocol != "flv" or not lease.url:
        raise HTTPException(status_code=404, detail={"code": "not_flv"})

    headers = dict(lease.headers or {})
    if not any(k.lower() == "user-agent" for k in headers):
        headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    if not any(k.lower() == "cookie" for k in headers):
        cookie = resolve_platform_cookie(lease.platform)
        if cookie:
            headers["Cookie"] = cookie

    client = httpx.AsyncClient(timeout=None, follow_redirects=True)
    req = client.build_request("GET", lease.url, headers=headers)
    try:
        upstream = await client.send(req, stream=True)
    except Exception as exc:  # noqa: BLE001
        await client.aclose()
        raise HTTPException(status_code=502, detail={"message": f"FLV 拉流失败: {exc}"}) from exc

    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail={"message": f"FLV 上游 HTTP {upstream.status_code}"})

    async def _stream():
        try:
            async for chunk in upstream.aiter_bytes():
                if chunk:
                    yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        _stream(),
        media_type="video/x-flv",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/sessions/{sid}/danmaku")
async def get_session_danmaku(sid: str, after_seq: int = Query(0, ge=0)):
    """获取指定会话的实时弹幕缓冲（支持按 seq 增量拉取）。"""
    items = live_session.danmaku(sid, after_seq=after_seq)
    return {"sid": sid, "items": items}


@router.get("/sessions/{sid}/danmaku-density")
async def get_session_danmaku_density(
    sid: str, bucket_seconds: int = Query(10, ge=1, le=120)
):
    """统计录制会话的弹幕密度分布与高能时刻点。"""
    record = live_session.session(sid)
    if record is None:
        raise _http_error(404, "session_not_found")
    merged_path = str(record.get("merged_path") or "").strip()
    if merged_path:
        jsonl_path = Path(merged_path).with_suffix(".danmaku.jsonl")
    else:
        jsonl_path = Path(live_session.default_manager.runtime_dir) / "live_segments" / sid / "danmaku.jsonl"
    return await asyncio.to_thread(live_danmaku.danmaku_density, jsonl_path, bucket_seconds)


class ParseM3uRequest(BaseModel):
    content: str = ""
    url: str = ""


@router.post("/iptv/parse-m3u")
async def parse_iptv_m3u(request: ParseM3uRequest):
    """解析 M3U/M3U8 频道列表（支持直接传文本或远程 M3U URL）。"""
    text = (request.content or "").strip()
    if not text and (request.url or "").strip():
        target = request.url.strip()
        if not target.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail={"message": "M3U 地址必须以 http:// 或 https:// 开头"})
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                resp = await client.get(target)
            if resp.status_code >= 400:
                raise HTTPException(status_code=502, detail={"message": f"获取 M3U 失败: HTTP {resp.status_code}"})
            text = resp.text
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail={"message": f"获取 M3U 失败: {exc}"}) from exc
    channels = parse_m3u(text)
    return {"channels": channels, "total": len(channels)}


@router.get("/platforms/{platform}/categories")
async def get_platform_categories(platform: str):
    """获取指定平台的直播分类/分区列表。"""
    pid = (platform or "").strip()
    adapter = registry.get(pid)
    if adapter is None:
        raise _http_error("platform_not_implemented", 400)
    if not isinstance(adapter, CategoryProvider):
        return {"platform": pid, "items": []}
    try:
        items = await adapter.get_categories()
    except (ApiChanged, NetworkFailure) as exc:
        raise HTTPException(status_code=502, detail={"message": str(exc)}) from exc
    return {"platform": pid, "items": items}


@router.get("/platforms/{platform}/recommend")
async def get_platform_recommend(
    platform: str,
    page: int = Query(1, ge=1, le=20),
    category: str = Query("", max_length=64),
):
    """获取指定平台当前热门/推荐直播间列表，支持按分类/分区查询。"""
    pid = (platform or "").strip()
    adapter = registry.get(pid)
    if adapter is None:
        raise _http_error("platform_not_implemented", 400)
    if not isinstance(adapter, RecommendProvider):
        raise HTTPException(
            status_code=400,
            detail={"code": "recommend_unsupported", "message": "该平台暂不支持热门发现"},
        )
    cat = (category or "").strip()
    try:
        params = inspect.signature(adapter.get_recommend_rooms).parameters
        if "category_id" in params:
            items = await adapter.get_recommend_rooms(page=page, category_id=cat)
        else:
            items = await adapter.get_recommend_rooms(page=page)
    except (ApiChanged, NetworkFailure) as exc:
        raise HTTPException(status_code=502, detail={"message": str(exc)}) from exc
    return {
        "platform": pid,
        "page": page,
        "category": cat,
        "has_more": len(items) > 0,
        "items": items,
    }


@router.get("/backup")
async def export_live_backup():
    """导出直播设置、关注房间与录制规则备份 JSON。"""
    return await asyncio.to_thread(live_settings.export_backup)


@router.post("/backup/restore")
async def restore_live_backup(payload: Dict[str, Any]):
    """从备份 JSON 恢复直播设置与关注房间。"""
    try:
        return await asyncio.to_thread(live_settings.restore_backup, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc)}) from exc


class WebDavSyncRequest(BaseModel):
    action: str = "push"
    url: str
    username: str = ""
    password: str = ""


@router.post("/backup/webdav")
async def sync_live_webdav(request: WebDavSyncRequest):
    """通过 WebDAV 推送或拉取直播配置备份。"""
    try:
        return await asyncio.to_thread(
            live_settings.sync_webdav,
            request.action,
            request.url,
            request.username,
            request.password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc)}) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail={"message": str(exc)}) from exc


# 推送节奏：录制中的进度（分段数/体积/时长）与实际状态变化都靠它带出去。
# 1 秒一次全量快照，会话数是个位数，开销远小于前端原来的 5 秒轮询。
WS_INTERVAL_SECONDS = 1.0


@router.websocket("/ws/live")
async def live_stream(websocket: WebSocket) -> None:
    """会话快照推送，替前端轮询（docs/10 §6）。

    读循环只用来「等一小会儿或等到客户端断开」，不解析客户端消息：
    这样断开能被立刻感知，又不必为纯单向推送编一套订阅协议。
    """
    await websocket.accept()
    try:
        while True:
            await websocket.send_json(live_session.snapshot())
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=WS_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass
    except WebSocketDisconnect:
        return
    except RuntimeError:
        # 连接已被服务端关闭（重载/退出），没有可回复的对象
        return
