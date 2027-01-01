# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""虎牙直播适配器（按参照项目的 profileRoom 链路，docs/10 §26 / §32）。

2026-11-10 曾把「CDN 请求被拒」误记为权限策略并让探针零请求；按参照项目
重签 fm 模板后真机读到 FLV 首字节。

2026-11-11 的 30 分钟长跑把这条路的上限摸清了：房间页只下发
``sFlvUrl / sFlvAntiCode``，适配器只建得起**一条** FLV 线，首字节 359 ms 就
PASS，但连续拉 12.2 s（3~5 MB）必被 CDN EOF，备线为零，重连只能原地重试。
按参照项目改走移动端 ``profileRoom``：一次拿到三家 CDN 的 FLV 与 HLS 共 6 条
线路，每条线路的 anticode 是**服务端已签好的凭据**（``ctype=tars_mp``）。

真机对照实验（2026-11-11，room 10188，ffmpeg 连读 90 s）：

===========================  ==============  ==========================
线路                          结果            说明
===========================  ==============  ==========================
flv/AL 接口原串               连读 90 s 通过  只补 ``codec=264``
flv/TX 接口原串               连读 90 s 通过  同上
flv/AL 用主播 uid 重签         0.6 s I/O 错误  重签把凭据改成另一个身份
flv/AL 用匿名观众 uid 重签     0.4 s I/O 错误  同上
hls/AL 接口原串               HTTP 200        播放列表正常下发
hls/AL 用观众 uid 重签        HTTP 403        签名与凭据不匹配
===========================  ==============  ==========================

所以这一家**不重签**：``sign_anti_code`` 留给房间页那条旧路径与纯函数测试
（探针仍在用），运行时只做 ``codec=264`` / ``ratio`` 的媒体参数修正——
改这两个参数不会破坏 ``wsSecret``（它算在模板上，不算在最终 query 上），
真机已验证。
"""

from __future__ import annotations

import json
import random
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from .. import signing
from ..base import (
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
)
from ..errors import ApiChanged, NetworkFailure, StreamUnavailable
from ..huya_danmaku import stream_huya_danmaku
from ..transport import AsyncTransport, HttpxAsyncTransport

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Referer": signing.HUYA_ORIGIN + "/",
}


class HuyaSite:
    id = "huya"
    name = "虎牙"

    def __init__(
        self,
        transport: Optional[AsyncTransport] = None,
        now_ms: Optional[Any] = None,
    ) -> None:
        self._transport = transport
        self._now_ms_fn = now_ms
        self._last_ms = 0
        self._categories_cache: List[Dict[str, str]] = []

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    def _now_ms(self) -> int:
        """签名用的毫秒时钟：**严格递增**，同一毫秒内签两条线不会撞 seqid。"""
        wall = int(self._now_ms_fn() if self._now_ms_fn is not None else time.time() * 1000)
        self._last_ms = wall if wall > self._last_ms else self._last_ms + 1
        return self._last_ms

    async def _fetch_profile(self, room_id: str) -> Dict[str, Any]:
        url = signing.HUYA_PROFILE_API + "?" + urlencode(
            signing.huya_profile_params(room_id, self._now_ms())
        )
        response = await self.transport.get(url, headers=signing.huya_profile_headers())
        if response.status_code >= 500:
            raise NetworkFailure(f"huya HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"huya HTTP {response.status_code}")
        try:
            payload = json.loads(response.text)
        except (TypeError, ValueError) as error:
            raise ApiChanged("huya profileRoom 不是 JSON") from error
        if not isinstance(payload, dict):
            raise ApiChanged("huya profileRoom 不是 JSON 对象")
        return payload

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        parsed = signing.parse_huya_profile(await self._fetch_profile(room_id))
        state = parsed["status"]
        if state == STATUS_LIVE:
            status = STATUS_LIVE
        elif state == "replay":
            # 平台明确说这场已结束、只剩回放：这不是「读不懂」，可以判不在播；
            # 但原因要写清楚，免得被当成主播关播又开播的抖动。
            status = STATUS_OFFLINE
        elif state == STATUS_OFFLINE:
            status = STATUS_OFFLINE
        else:
            # 读不懂一律 unknown，**绝不猜 offline**（猜错会停掉正在录的会话）
            status = STATUS_UNKNOWN
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=status,
            title=parsed["title"],
            anchor_id=parsed["anchor_id"],
            anchor_name=parsed["anchor_name"],
            live_started_at=parsed["live_started_at"],
            reason=parsed["reason"],
        )

    async def search_rooms(self, keyword: str) -> List[Dict[str, Any]]:
        """按主播昵称模糊搜直播间（``getSearchContent``，``typ=-5``）。

        搜索域名的响应没有签名要求，也不要 Cookie；解析全在
        ``signing.parse_huya_search`` 这个纯函数里，单测不联网。
        """
        query = str(keyword or "").strip()
        if not query:
            return []
        url = signing.HUYA_SEARCH_API + "?" + urlencode(
            signing.huya_search_params(query)
        )
        response = await self.transport.get(url, headers=signing.huya_search_headers())
        if response.status_code >= 500:
            raise NetworkFailure(f"huya search HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"huya search HTTP {response.status_code}")
        try:
            payload = json.loads(response.text)
        except (TypeError, ValueError) as error:
            raise ApiChanged("huya getSearchContent 不是 JSON") from error
        return signing.parse_huya_search(payload, query)

    def get_danmaku(self, room_id: str, stop_event: Any = None) -> Any:
        """返回虎牙直播间实时弹幕异步迭代器（满足 DanmakuProvider 协议）。"""
        return stream_huya_danmaku(room_id, stop_event=stop_event)

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        parsed = signing.parse_huya_profile(await self._fetch_profile(room_id))
        if parsed["status"] != STATUS_LIVE:
            detail = parsed["reason"] or f"房间状态是 {parsed['status'] or 'unknown'}"
            raise StreamUnavailable(f"huya: {detail}")
        headers = signing.huya_media_headers(room_id)
        lines = []
        for item in parsed["lines"]:
            # 接口下发的 anticode 已经是签名好的凭据，只补媒体参数。
            # 重签会把凭据改成另一个身份，真机实测立刻掉线（见模块 docstring）。
            query = signing.huya_media_query(item["anti_code"])
            lines.append(
                LiveLine(
                    url=signing.huya_line_url(item, query),
                    protocol=item["format"],
                    headers=dict(headers),
                )
            )
        if not lines:
            raise StreamUnavailable("huya: profileRoom 没有可用的线路")
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            applied_quality_id="",
            quality_unconfirmed=bool(quality_id),
        )

    # ------------------------------------------------------------ native 凭据
    # W15：另一条凭据族。参考项目的 PC 客户端对 FLV 一律用 WUP
    # ``getCdnTokenInfoEx`` 下发的**模板**重签；profileRoom 给的是**已签凭据**，
    # 两者混用会立刻掉线（见模块 docstring）。所以这里是独立方法，不塞进
    # ``get_play_info``：默认路径保持 W13/W14 真机验证过的原串不变，调用方
    # 必须显式选择 native，才能换这族凭据。
    async def _fetch_native_token(self, stream_name: str, *, now_s: float) -> Any:
        response = await self.transport.post(
            signing.HUYA_WUP_API,
            headers=signing.huya_wup_headers(),
            content=signing.huya_cdn_token_request(stream_name),
        )
        status = response.status_code
        if status >= 500:
            raise NetworkFailure(f"huya WUP HTTP {status}")
        if status >= 400:
            raise ApiChanged(f"huya WUP HTTP {status}")
        try:
            result = signing.parse_huya_cdn_token(response.content, status)
        except ValueError as error:
            raise ApiChanged(f"huya WUP 包解析失败: {error}") from error
        if result.code != 0 or not result.token:
            raise StreamUnavailable(
                f"huya: getCdnTokenInfoEx code={result.code}，没有 sFlvToken"
            )
        try:
            invalid_at = signing.huya_token_invalid_at(
                result.token, result.expire_time, now_s
            )
        except ValueError as error:
            raise ApiChanged(f"huya: native token 缺少 wsTime: {error}") from error
        if invalid_at <= now_s:
            raise StreamUnavailable("huya: native token 到手即过期")
        return result

    async def get_native_play_info(
        self, room_id: str, quality_id: str = ""
    ) -> LivePlayInfo:
        """WUP native 凭据版线路；只产出 FLV，空线路一律抛错。

        **不能用于长录**（§34.7 真机）：20 分钟对照里 14 秒就耗尽重连预算，
        失败根因未定位（已排除「凭据 300 s 过期」——同一条 URL 在 T+360
        仍能重新建连）。当前只作为显式开关下的取证/对照入口。
        """
        parsed = signing.parse_huya_profile(await self._fetch_profile(room_id))
        if parsed["status"] != STATUS_LIVE:
            detail = parsed["reason"] or f"房间状态是 {parsed['status'] or 'unknown'}"
            raise StreamUnavailable(f"huya: {detail}")
        headers = signing.huya_media_headers(room_id)
        now_s = time.time()
        tokens: Dict[str, Any] = {}
        lines = []
        for item in parsed["lines"]:
            if item["format"] != "flv":
                continue  # native token 只服务 FLV，HLS 仍用它自己的 anticode
            name = item["stream_name"]
            if name not in tokens:
                tokens[name] = await self._fetch_native_token(name, now_s=now_s)
            result = tokens[name]
            uid = item["presenter_uid"] or signing.huya_fallback_viewer_uid(
                random.Random()
            )
            try:
                signed = signing.sign_anti_code(
                    result.token,
                    stream_name=name,
                    uid=uid,
                    now_ms=self._now_ms(),
                )
            except ValueError as error:
                raise ApiChanged(f"huya: native token 重签失败: {error}") from error
            lines.append(
                LiveLine(
                    url=signing.huya_line_url(item, signing.huya_media_query(signed)),
                    protocol="flv",
                    headers=dict(headers),
                )
            )
        if not lines:
            raise StreamUnavailable("huya: native 凭据没有产出任何 FLV 线路")
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            applied_quality_id="",
            quality_unconfirmed=bool(quality_id),
        )

    async def get_categories(self) -> List[Dict[str, str]]:
        """获取虎牙热门游戏与娱乐分类列表（满足 CategoryProvider 协议）。"""
        if self._categories_cache:
            return list(self._categories_cache)
        seen: set[str] = set()
        result: List[Dict[str, str]] = []
        for buss_type in (1, 8, 3):
            if len(result) >= 20:
                break
            url = f"https://live.cdn.huya.com/liveconfig/game/bussLive?bussType={buss_type}"
            try:
                response = await self.transport.get(url, headers=signing.huya_search_headers())
                if response.status_code >= 400:
                    continue
                payload = json.loads(response.text)
            except Exception:
                continue
            for item in payload.get("data") or []:
                if not isinstance(item, dict):
                    continue
                raw_gid = item.get("gid")
                name = str(item.get("gameFullName") or "").strip()
                if raw_gid is None or not name:
                    continue
                try:
                    gid = str(int(raw_gid))
                except (TypeError, ValueError):
                    continue
                if gid in seen:
                    continue
                seen.add(gid)
                result.append({"id": gid, "name": name})
                if len(result) >= 20:
                    break
        self._categories_cache = result
        return list(result)

    async def get_recommend_rooms(self, page: int = 1, category_id: str = "") -> List[Dict[str, Any]]:
        """获取虎牙热门直播间列表，支持按游戏/分区 ID 筛选。"""
        cat = str(category_id or "").strip()
        game_param = f"&gameId={cat}" if cat.isdigit() else ""
        url = (
            "https://www.huya.com/cache.php?m=LiveList&do=getLiveListByPage"
            f"{game_param}&tagAll=0&page={max(1, int(page))}"
        )
        response = await self.transport.get(url, headers=signing.huya_search_headers())
        if response.status_code >= 500:
            raise NetworkFailure(f"huya recommend HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"huya recommend HTTP {response.status_code}")
        payload = json.loads(response.text)
        items = (payload.get("data") or {}).get("datas") or []
        result: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("profileRoom") or "").strip()
            if not rid:
                continue
            result.append(
                {
                    "platform": self.id,
                    "room_id": rid,
                    "anchor_name": str(item.get("nick") or "").strip(),
                    "title": str(item.get("introduction") or item.get("roomName") or "").strip(),
                    "cover": str(item.get("screenshot") or "").strip(),
                    "online": int(item.get("totalCount") or 0),
                    "area": str(item.get("gameFullName") or "").strip(),
                }
            )
        return result
