# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""小红书直播适配器（B 批第八家，docs/10 §30）。

链路按参照项目的 ``xiaohongshu_api.dart`` / ``xiaohongshu_site.dart`` 独立实现：
**没有公开目录**，一个房间就是一页 ``GET /livestream/<room_id>``，状态与线路都
在页面的 hydration 脚本（``window.__INITIAL_STATE__`` 的 ``liveStream``）里。

房间号是「一场直播」的号：主播下次开播是新号，这里不「跟到下一场」。
``status`` 2 在播 / 3 已结束；受限（付费、群聊 / 家族、地区）与「页面没讲
观看条件」一律不给线路，``reason`` 写明原因——拿不到就是拿不到，不把页面
当成流。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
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


class XiaohongshuLiveSite:
    id = "xiaohongshu"
    name = "小红书直播"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport = transport

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _page(self, room_id: str) -> str:
        url = f"{signing.XHS_ORIGIN}{signing.XHS_ROOM_PATH}{quote(room_id, safe='')}"
        response = await self.transport.get(url, headers=signing.XHS_HEADERS)
        status = int(getattr(response, "status_code", 0) or 0)
        if status >= 500:
            raise NetworkFailure(f"xiaohongshu HTTP {status}")
        if status in (401, 403, 406):
            raise ApiChanged(f"xiaohongshu HTTP {status}（风控）")
        if status == 429:
            raise ApiChanged("xiaohongshu HTTP 429（限流）")
        if status >= 400:
            raise ApiChanged(f"xiaohongshu HTTP {status}")
        return str(getattr(response, "text", "") or "")

    async def _room(self, room_id: str) -> Dict[str, Any]:
        room = signing.parse_xhs_room(await self._page(room_id), room_id)
        room["room_id"] = room_id
        return room

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        if not signing.xhs_room_id(room_id):
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason="小红书的房间号是「这一场直播」的号（纯数字），不是主播 id",
            )
        try:
            room = await self._room(room_id)
        except (ApiChanged, NetworkFailure) as exc:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=f"分享页未取到：{type(exc).__name__}",
            )
        state = room.get("status") or ""
        if state == "live":
            status = STATUS_LIVE
        elif state == "offline":
            status = STATUS_OFFLINE
        else:
            status = STATUS_UNKNOWN
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=status,
            title=str(room.get("title") or ""),
            anchor_id=str(room.get("anchor_id") or ""),
            anchor_name=str(room.get("anchor_name") or ""),
            live_started_at=float(room.get("live_started_at") or 0.0),
            reason=str(room.get("reason") or ""),
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        if not signing.xhs_room_id(room_id):
            raise StreamUnavailable("xiaohongshu: 房间号是「这一场直播」的号（纯数字）")
        room = await self._room(room_id)
        state = room.get("status") or ""
        if state == "offline":
            raise StreamUnavailable("xiaohongshu: 本场已结束")
        if state != "live":
            reason = str(room.get("reason") or "") or "分享页没有说在播"
            raise StreamUnavailable(f"xiaohongshu: {reason}")
        raw_lines: List[Dict[str, Any]] = signing.xhs_play_lines(room)
        if not raw_lines:
            reason = str(room.get("reason") or "") or "分享页没给出可用线路"
            raise StreamUnavailable(f"xiaohongshu: {reason}")
        wanted = str(quality_id or "").strip()
        qualities = signing.xhs_qualities(raw_lines)
        if wanted:
            picked = [line for line in raw_lines if line.get("quality_id") == wanted]
            if picked:
                raw_lines = picked
            elif qualities:
                # 页面已经没这一档：不给「换一档凑合」，让上层重新决定。
                raise StreamUnavailable(f"xiaohongshu: 页面没有档位 {wanted}")
        lines = [
            LiveLine(
                url=item["url"],
                protocol=item["protocol"],
                quality_id=str(item.get("quality_id") or ""),
                quality_label=str(item.get("quality_label") or ""),
                headers=dict(item.get("headers") or {}),
            )
            for item in raw_lines
        ]
        applied = str(lines[0].quality_id or "")
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            qualities=qualities,
            headers=dict(signing.XHS_MEDIA_HEADERS),
            # 页面给的档位就是服务端实给的档位，没有「请求 vs 实给」的落差。
            applied_quality_id=applied,
            quality_unconfirmed=bool(wanted) and wanted != applied,
        )
