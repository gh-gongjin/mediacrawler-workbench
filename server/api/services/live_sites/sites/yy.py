# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YY 直播适配器（B 批第十家，docs/10 §29）。

链路按参照项目的 ``yy_api.dart`` / ``yy_site.dart`` 独立实现：

1. ``GET /api/liveInfoDetail/<sid>/<sid>/0``：在播给 ``data``；关播、未知频道
   与短号一律给 ``data: null``，无法区分；
2. ``data`` 为 null 时读房间页 ``https://www.yy.com/<id>``，从 ``pageInfo``
   拿规范频道号（短号会变）、主播名与房间名，据此判「关播」；404 页与没有
   ``pageInfo`` 都属于证据不足，判 ``unknown``；
3. 线路走 ``POST https://stream-manager.yy.com/v3/channel/streams``：JSON 正文
   按 ``text/plain`` 发送（Web SDK 就是这么发的，表单编码会被回 500），
   ``avp_info_res.stream_line_addr`` 每一条是一个 CDN；
4. stream-manager 拿不到线路时回落到手机页的 ``hls/new/get``（一路 HLS）。

``applied_quality_id`` 只记服务端实给的 gear；回落 HLS 时如实标「未确认」。
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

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
from ..transport import AsyncTransport, HttpxAsyncTransport


def _payload(response: Any, what: str) -> Dict[str, Any]:
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"yy {what} 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged(f"yy {what} 返回结构不是对象")
    return data


class YySite:
    id = "yy"
    name = "YY 直播"

    def __init__(
        self,
        transport: Optional[AsyncTransport] = None,
        now_ms: Optional[Callable[[], int]] = None,
    ) -> None:
        self._transport = transport
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        # 房间号 → 规范频道号；短号会在房间页里换成本号，据此只查一次
        self._channels: Dict[str, Tuple[str, str]] = {}

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _get(self, url: str, what: str) -> Any:
        response = await self.transport.get(url, headers=signing.YY_API_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"yy {what} HTTP {response.status_code}")
        if response.status_code in (401, 403):
            raise ApiChanged(f"yy {what} HTTP {response.status_code}（风控）")
        if response.status_code >= 400:
            raise ApiChanged(f"yy {what} HTTP {response.status_code}")
        return response

    async def _live_detail(self, room_id: str, sid: str = "") -> Optional[Dict[str, Any]]:
        """``liveInfoDetail``：``data: null`` 返回 None，其余异常抛出去。"""
        channel = sid or room_id
        response = await self._get(
            f"{signing.YY_ORIGIN}/api/liveInfoDetail/{quote(channel, safe='')}/"
            f"{quote(channel, safe='')}/0",
            "liveInfoDetail",
        )
        detail = signing.parse_yy_live_detail(_payload(response, "liveInfoDetail"), room_id)
        if detail and detail.get("status") == "live":
            self._channels[room_id] = (detail["sid"], detail["ssid"])
        return detail

    async def _room_page(self, room_id: str) -> Dict[str, Any]:
        response = await self._get(f"{signing.YY_ORIGIN}/{quote(room_id, safe='')}", "房间页")
        page = signing.parse_yy_room_page(getattr(response, "text", "") or "", room_id)
        if page.get("status") == "offline":
            self._channels[room_id] = (page["sid"], page["ssid"])
        return page

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        if not signing.yy_channel(room_id):
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason="YY 房间号是频道号（数字）",
            )
        try:
            detail = await self._live_detail(room_id)
            if detail and detail.get("status") == "live":
                return LiveRoomDetail(
                    platform=self.id,
                    room_id=room_id,
                    status=STATUS_LIVE,
                    title=str(detail.get("title") or ""),
                    anchor_id=str(detail.get("anchor_id") or ""),
                    anchor_name=str(detail.get("anchor_name") or ""),
                    live_started_at=float(detail.get("live_started_at") or 0.0),
                )
            if detail is not None and not detail.get("status"):
                # 结构改版：接口答了但读不懂，不猜关播。
                return LiveRoomDetail(
                    platform=self.id,
                    room_id=room_id,
                    status=STATUS_UNKNOWN,
                    reason=str(detail.get("reason") or "liveInfoDetail 读不懂"),
                )
            page = await self._room_page(room_id)
            if page.get("status") == "offline":
                # 短号会换成本号：拿到规范频道号再问一次，别把在播误判成关播。
                if page["sid"] != str(room_id):
                    again = await self._live_detail(room_id, sid=page["sid"])
                    if again and again.get("status") == "live":
                        return LiveRoomDetail(
                            platform=self.id,
                            room_id=room_id,
                            status=STATUS_LIVE,
                            title=str(again.get("title") or ""),
                            anchor_id=str(again.get("anchor_id") or ""),
                            anchor_name=str(again.get("anchor_name") or ""),
                            live_started_at=float(again.get("live_started_at") or 0.0),
                        )
                return LiveRoomDetail(
                    platform=self.id,
                    room_id=room_id,
                    status=STATUS_OFFLINE,
                    title=str(page.get("title") or ""),
                    anchor_id=str(page.get("anchor_id") or ""),
                    anchor_name=str(page.get("anchor_name") or ""),
                )
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=str(page.get("reason") or "房间页读不懂"),
            )
        except (ApiChanged, NetworkFailure) as exc:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=f"接口未取到：{type(exc).__name__}",
            )

    async def _channel_of(self, room_id: str) -> Tuple[str, str]:
        known = self._channels.get(room_id)
        if known:
            return known
        detail = await self._live_detail(room_id)
        if detail and detail.get("status") == "live":
            return (detail["sid"], detail["ssid"])
        page = await self._room_page(room_id)
        if page.get("sid"):
            return (page["sid"], page["ssid"])
        raise StreamUnavailable("yy: 拿不到频道号")

    async def _streams(self, sid: str, ssid: str, gear: int) -> Dict[str, Any]:
        sequence = int(self._now_ms())
        body = signing.yy_stream_body(sid, ssid, gear, sequence)
        response = await self.transport.post(
            f"{signing.YY_STREAM_MANAGER}?uid=0&cid={quote(sid, safe='')}&sid={quote(ssid, safe='')}"
            f"&appid=0&sequence={sequence}&encode=json",
            headers=signing.yy_stream_headers(sid, ssid),
            content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        )
        if response.status_code >= 500:
            raise NetworkFailure(f"yy stream-manager HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"yy stream-manager HTTP {response.status_code}")
        return _payload(response, "stream-manager")

    async def _mobile(self, sid: str, ssid: str, rate: str) -> Dict[str, Any]:
        url = (
            f"{signing.YY_MOBILE_HLS}/{quote(sid, safe='')}/{quote(ssid, safe='')}/{quote(rate, safe='')}"
            "?source=wapyy&callback="
        )
        response = await self.transport.get(
            url,
            headers={
                **signing.YY_API_HEADERS,
                "Referer": f"https://wap.yy.com/mobileweb/{sid}/{ssid}",
                "User-Agent": signing.YY_MOBILE_UA,
            },
        )
        if response.status_code >= 400:
            return {"url": "", "reason": f"mobile HLS HTTP {response.status_code}"}
        return signing.parse_yy_mobile_hls(getattr(response, "text", "") or "")

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        sid, ssid = await self._channel_of(room_id)
        gear = int(quality_id) if str(quality_id).isdigit() else 1
        payload = await self._streams(sid, ssid, gear)
        merged = signing.yy_stream_lines(payload)
        lines: List[LiveLine] = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in merged.get("lines") or []
        ]
        applied = str(merged.get("applied") or "")
        if lines:
            return LivePlayInfo(
                platform=self.id,
                room_id=room_id,
                lines=lines,
                applied_quality_id=applied,
                quality_unconfirmed=bool(quality_id) and applied != str(quality_id),
            )
        # stream-manager 没给线路：回落到手机页 HLS，如实标「档位未确认」。
        fallback = await self._mobile(sid, ssid, "4000")
        url = str(fallback.get("url") or "")
        if not url:
            raise StreamUnavailable(
                f"yy: stream-manager 与手机 HLS 都没给出线路（{fallback.get('reason') or '无' }）"
            )
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=[LiveLine(url=url, protocol="hls", headers=dict(signing.YY_MEDIA_HEADERS))],
            applied_quality_id="",
            quality_unconfirmed=True,
        )
