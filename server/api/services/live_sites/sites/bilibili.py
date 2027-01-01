# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""哔哩哔哩直播适配器（docs/10 §3.4 A 批 / §7 契约）。

真实接口（2026-11-10 只读核验，证据见 ``docs/11_直播P0探针证据.md``）：

- 房间信息：``/room/v1/Room/get_info`` → ``live_status`` / ``title`` / ``uid``
- 作者名：``/live_user/v1/Master/info`` → ``data.info.uname``（实测可取）
- 播放线路：``/xlive/web-room/v2/index/getRoomPlayInfo`` → ``stream[].format[].codec[]``
  同时给 FLV 与 HLS；``base_url`` **自带 ``?``**，必须 ``host + "/" + base_url + extra``。
- 批量开播态：``/xlive/web-room/v1/index/getRoomBaseInfo`` → ``data.by_room_ids``
  （§24）。旧的 ``/room/v1/Room/get_info_by_ids`` 已在 2026-11-11 实测
  返回「方法未在控制器中找到」，不能再用。
- 匿名降档：请求 ``qn=10000`` 实测 ``current_qn=250``，所以只报
  ``applied_quality_id`` 与 ``quality_unconfirmed``，不谎报原画（§16.2-3）。

解析全是纯函数，``transport`` 注入；单测不联网。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import signing
from ..base import (
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    PROTOCOL_FLV,
    PROTOCOL_HLS,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
    pick_headers,
)
from ..bilibili_danmaku import stream_bilibili_danmaku
from ..errors import ApiChanged, NetworkFailure, StreamUnavailable
from ..quality_label import normalize
from ..transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport

API_ROOM = "https://api.live.bilibili.com/room/v1/Room/get_info"
API_MASTER = "https://api.live.bilibili.com/live_user/v1/Master/info"
API_PLAY = "https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo"
API_ROOM_BASE = "https://api.live.bilibili.com/xlive/web-room/v1/index/getRoomBaseInfo"
API_SEARCH = signing.BILIBILI_SEARCH_API

# 一次批量请求的房间数上限。接口没有公开限额，但 URL 太长会被网关拒掉，
# 分批后 patrol 侧仍是一次 _refresh 调用，不影响「一次问完」的语义。
ROOM_BATCH_SIZE = 50

_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Referer": "https://live.bilibili.com/",
    "Origin": "https://live.bilibili.com",
}

_PROTOCOL_NAMES = {"http_stream": PROTOCOL_FLV, "http_hls": PROTOCOL_HLS}


def join_line(host: str, base_url: str, extra: str = "") -> str:
    """按实测规则拼线路：``host + "/" + base_url + extra``。

    ``base_url`` 自己带 ``?``，所以不能先补问号再拼 ``extra``；只拼 ``host+extra``
    会拼出 ``*.bilivideo.comexpires=...`` 这种非法 host（P0 已踩过）。
    """
    host = (host or "").strip().rstrip("/")
    base = (base_url or "").strip().lstrip("/")
    tail = (extra or "").strip()
    if not host or not base:
        return ""
    url = f"{host}/{base}"
    if tail:
        if not tail.startswith(("?", "&")):
            tail = "?" + tail if "?" not in base else "&" + tail
        url += tail
    return url


def parse_room_detail(payload: Dict[str, Any], room_id: str) -> LiveRoomDetail:
    """房间信息 → ``LiveRoomDetail``；平台明确说没在播才写 offline。"""
    code = payload.get("code")
    if code not in (0, "0", None):
        message = str(payload.get("message") or payload.get("msg") or "")
        if "不存在" in message or "no such" in message.lower():
            raise StreamUnavailable(message or "房间不存在")
        raise ApiChanged(f"bilibili get_info code={code}")
    data = payload.get("data") or {}
    live_status = data.get("live_status")
    if live_status == 1:
        status = STATUS_LIVE
    elif live_status in (0, 2):
        status = STATUS_OFFLINE
    else:
        status = STATUS_UNKNOWN
    live_time = str(data.get("live_time") or "")
    return LiveRoomDetail(
        platform="bilibili",
        room_id=str(data.get("room_id") or room_id),
        status=status,
        title=str(data.get("title") or ""),
        anchor_id=str(data.get("uid") or ""),
        live_started_at=_parse_live_time(live_time),
        reason="" if status == STATUS_LIVE else f"live_status={live_status}",
    )


def _parse_live_time(value: str) -> float:
    """``live_time`` 形如 ``2026-11-10 12:00:00``，转 epoch；解析失败返回 0。"""
    if not value:
        return 0.0
    from datetime import datetime

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).timestamp()
        except ValueError:
            continue
    return 0.0


def parse_room_status_batch(
    payload: Dict[str, Any], room_ids: List[str]
) -> Dict[str, str]:
    """批量房间信息 → ``{请求时用的 room_id: 开播态}``（§24）。

    真机实测（2026-11-11）有两个必须处理的坑：

    1. ``data.by_room_ids`` 的键是**长房间号**。请求短号 ``1`` 时返回的是
       ``"5440": {short_id: 1, ...}``。只按请求 id 直接查字典，短号房会
       永远 ``unknown``，自动录就永远不触发。所以要用 ``short_id`` 反查。
    2. 接口**不返回不存在的房间**（请求 ``999999999999`` 时响应里没有它）。
       这时必须留空让巡检填 ``unknown``，**绝不能猜成 offline** ——
       offline 会让巡检停掉正在录的会话。

    ``live_status=2`` 是轮播（重播录像），与逐个查询的
    :func:`parse_room_detail` 保持一致归到 ``offline``，避免两条刷新路径
    对同一房间给出不同结论。
    """
    code = payload.get("code")
    if code not in (0, "0", None):
        raise ApiChanged(f"bilibili getRoomBaseInfo code={code}")
    raw = (payload.get("data") or {}).get("by_room_ids")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        # ``[]`` 之类说明接口结构变了。不能用 ``or {}`` 静默吞掉：
        # 那会让所有房间变成 unknown，自动录永远不触发且查不出原因。
        # 抛出去让巡检退回逐个查询。
        raise ApiChanged("bilibili getRoomBaseInfo by_room_ids 不是对象")

    # 短号索引。只纳入不与任何长号键冲突的 short_id：直接键匹配优先，
    # 免得把「某个房间的短号」误认成「另一个房间的长号」。
    short_index: Dict[str, Dict[str, Any]] = {}
    for key, item in raw.items():
        if not isinstance(item, dict):
            continue
        short = str(item.get("short_id") or "0")
        if short in ("0", ""):
            continue
        if str(key) == short or short in raw or short in short_index:
            continue
        short_index[short] = item

    result: Dict[str, str] = {}
    for room_id in room_ids:
        item = raw.get(room_id)
        if not isinstance(item, dict):
            item = short_index.get(room_id)
        if not isinstance(item, dict):
            # 平台没给这个房间 → 不写结果，由巡检填 unknown
            continue
        live_status = item.get("live_status")
        if live_status in (1, "1"):
            result[room_id] = STATUS_LIVE
        elif live_status in (0, 2, "0", "2"):
            result[room_id] = STATUS_OFFLINE
        else:
            result[room_id] = STATUS_UNKNOWN
    return result


def parse_play_info(payload: Dict[str, Any], room_id: str, requested_qn: str = "") -> LivePlayInfo:
    """播放接口 → 多线路 + 质量列表 + 实际档位。"""
    code = payload.get("code")
    if code not in (0, "0", None):
        raise ApiChanged(f"bilibili playinfo code={code}")
    data = payload.get("data") or {}
    playurl_info = data.get("playurl_info") or {}
    playurl = playurl_info.get("playurl") or {}
    streams = playurl.get("stream") or []

    lines: List[LiveLine] = []
    qualities: List[Dict[str, str]] = []
    applied_qn = ""
    seen_quality: set[str] = set()

    for stream in streams:
        protocol = _PROTOCOL_NAMES.get(str(stream.get("protocol_name") or ""), "")
        if not protocol:
            continue
        for fmt in stream.get("format") or []:
            for codec in fmt.get("codec") or []:
                cur_qn = str(codec.get("current_qn") or "")
                if not applied_qn and cur_qn:
                    applied_qn = cur_qn
                for qn in codec.get("accept_qn") or []:
                    key = str(qn)
                    if key in seen_quality:
                        continue
                    seen_quality.add(key)
                    qualities.append(
                        {
                            "quality_id": key,
                            "quality_label": normalize("bilibili", key),
                        }
                    )
                base_url = str(codec.get("base_url") or "")
                for host_info in codec.get("url_info") or []:
                    url = join_line(
                        str(host_info.get("host") or ""),
                        base_url,
                        str(host_info.get("extra") or ""),
                    )
                    if not url:
                        continue
                    lines.append(
                        LiveLine(
                            url=url,
                            protocol=protocol,
                            quality_id=cur_qn,
                            quality_label=normalize("bilibili", cur_qn),
                            headers=pick_headers(_HEADERS),
                        )
                    )

    if not lines:
        raise StreamUnavailable("playinfo 未返回任何线路")

    return LivePlayInfo(
        platform="bilibili",
        room_id=room_id,
        lines=lines,
        qualities=qualities,
        headers=pick_headers(_HEADERS),
        applied_quality_id=applied_qn,
        quality_unconfirmed=bool(requested_qn) and str(requested_qn) != applied_qn,
    )


class BilibiliSite:
    id = "bilibili"
    name = "哔哩哔哩"

    def __init__(self, transport: Optional[AsyncTransport] = None, now: Any = None) -> None:
        self._transport = transport
        self._now = now
        self._categories_cache: List[Dict[str, str]] = []

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _get_json(self, url: str, params: Dict[str, Any], referer: str = "") -> Dict[str, Any]:
        from urllib.parse import urlencode

        headers = dict(_HEADERS)
        if referer:
            headers["Referer"] = referer
        # doseq=True：批量接口的 room_ids 需要重复参数（room_ids=1&room_ids=2）；
        # 对标量参数的行为与原来一致。
        response = await self.transport.get(
            f"{url}?{urlencode(params, doseq=True)}", headers=headers
        )
        if response.status_code >= 500:
            raise NetworkFailure(f"bilibili HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"bilibili HTTP {response.status_code}")
        try:
            return response.json()
        except Exception as exc:  # noqa: BLE001
            raise ApiChanged("bilibili 返回非 JSON") from exc

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        detail = parse_room_detail(await self._get_json(API_ROOM, {"room_id": room_id}), room_id)
        if detail.anchor_id:
            try:
                master = await self._get_json(API_MASTER, {"uid": detail.anchor_id})
                info = ((master.get("data") or {}).get("info") or {})
                detail.anchor_name = str(info.get("uname") or "")
            except Exception:  # noqa: BLE001
                # 作者名取不到不影响录制；留空由素材层回落到房间标题，不编造
                detail.anchor_name = ""
        return detail

    async def get_room_status_batch(self, room_ids: List[str]) -> Dict[str, str]:
        """一次（或每 50 个一次）问完所有房间的开播态（§24）。

        返回值只包含平台明确给了信息的房间；缺的由巡检填 ``unknown``。
        任何一层失败都抛出去，让 ``live_patrol`` 退回逐个查询，
        不要在这里静默吞掉 —— 静默失败会伪装成「查过了」。
        """
        ordered: List[str] = []
        for value in room_ids or []:
            text = str(value or "").strip()
            if text and text not in ordered:
                ordered.append(text)
        if not ordered:
            return {}

        result: Dict[str, str] = {}
        for offset in range(0, len(ordered), ROOM_BATCH_SIZE):
            chunk = ordered[offset : offset + ROOM_BATCH_SIZE]
            payload = await self._get_json(
                API_ROOM_BASE,
                {"req_biz": "web_room_componet", "room_ids": chunk},
                referer="https://live.bilibili.com/",
            )
            result.update(parse_room_status_batch(payload, chunk))
        return result

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        params: Dict[str, Any] = {
            "room_id": room_id,
            "protocol": "0,1",
            "format": "0,1,2",
            "codec": "0",
            "platform": "web",
            "ptype": 8,
        }
        params["qn"] = int(quality_id) if str(quality_id).isdigit() else 10000
        payload = await self._get_json(
            API_PLAY, params, referer=f"https://live.bilibili.com/{room_id}"
        )
        return parse_play_info(payload, room_id, str(quality_id))

    async def search_rooms(self, keyword: str) -> List[Dict[str, Any]]:
        """按主播昵称模糊搜直播间（站内综合搜索的 ``search_type=live`` 分支）。

        解析全在 ``signing.parse_bilibili_search`` 这个纯函数里，单测不联网。
        ``code`` 非 0 一律抛出去：-352 是风控、不是「没搜到」，
        静默返回空列表会让用户以为主播不存在。
        """
        query = str(keyword or "").strip()
        if not query:
            return []
        payload = await self._get_json(
            API_SEARCH,
            signing.bilibili_search_params(query),
            referer="https://live.bilibili.com/",
        )
        if payload.get("code") not in (0, "0", None):
            raise ApiChanged(f"bilibili search code={payload.get('code')}")
        return signing.parse_bilibili_search(payload, query)

    def get_danmaku(self, room_id: str, stop_event: Any = None) -> Any:
        """返回哔哩哔哩聊天频道的实时弹幕异步迭代器（满足 DanmakuProvider）。"""
        return stream_bilibili_danmaku(room_id, stop_event=stop_event)

    async def get_categories(self) -> List[Dict[str, str]]:
        """获取哔哩哔哩直播一级分区列表（满足 CategoryProvider 协议）。"""
        if self._categories_cache:
            return list(self._categories_cache)
        payload = await self._get_json(
            "https://api.live.bilibili.com/xlive/web-interface/v1/index/getWebAreaList",
            {"source_id": 2},
            referer="https://live.bilibili.com/",
        )
        items = (payload.get("data") or {}).get("data") or []
        result = [
            {"id": str(item.get("id")), "name": str(item.get("name") or "").strip()}
            for item in items
            if isinstance(item, dict) and item.get("id") and item.get("name")
        ]
        self._categories_cache = result
        return list(result)

    async def get_recommend_rooms(self, page: int = 1, category_id: str = "") -> List[Dict[str, Any]]:
        """获取哔哩哔哩当前热门直播间列表（按在线人气排序），支持按一级分区筛选。"""
        cat = str(category_id or "").strip()
        parent_area_id = int(cat) if cat.isdigit() else 0
        payload = await self._get_json(
            "https://api.live.bilibili.com/xlive/web-interface/v1/second/getListByArea",
            {
                "platform": "web",
                "sort_type": "online",
                "page_size": 20,
                "page": max(1, int(page)),
                "parent_area_id": parent_area_id,
                "area_id": 0,
            },
            referer="https://live.bilibili.com/",
        )
        items = (payload.get("data") or {}).get("list") or []
        result: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("roomid") or "").strip()
            if not rid:
                continue
            result.append(
                {
                    "platform": self.id,
                    "room_id": rid,
                    "anchor_name": str(item.get("uname") or "").strip(),
                    "title": str(item.get("title") or "").strip(),
                    "cover": str(item.get("cover") or item.get("user_cover") or "").strip(),
                    "online": int(item.get("online") or 0),
                    "area": str(item.get("area_name") or "").strip(),
                }
            )
        return result
