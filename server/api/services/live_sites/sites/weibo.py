# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""微博直播适配器（B 批第七家，docs/10 §29）。

链路按参照项目的 ``weibo_api.dart`` / ``weibo_site.dart`` 独立实现：
一个请求 ``GET /l/!/2/wblive/room/show_pc_live.json?live_id=<id>`` 拿全状态
与媒体地址。**一场直播一个房间号**（``1022:232132…``），主播 uid 不是房间；
主播下一场是新房间，所以这里不「跟到下一场」，如实照参照项目的口径。

``status`` 1 在播 / 3 已结束有回放 / 5 已结束；``play_switch`` 0 关掉播放；
``watch_limit`` 非 0 有观看限制。后两种在播也拿不到地址，``reason`` 写明，
播放时抛 ``StreamUnavailable``——不把「拿到了页面」当成「取到了流」。
"""

from __future__ import annotations

import json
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


def _payload(response: Any) -> Dict[str, Any]:
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"weibo 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged("weibo 返回结构不是对象")
    return data


class WeiboLiveSite:
    id = "weibo"
    name = "微博直播"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport = transport

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _detail(self, live_id: str) -> Dict[str, Any]:
        url = (
            f"{signing.WEIBO_ORIGIN}{signing.WEIBO_DETAIL_PATH}"
            f"?live_id={quote(str(live_id), safe='')}"
        )
        response = await self.transport.get(url, headers=signing.WEIBO_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"weibo HTTP {response.status_code}")
        if response.status_code in (401, 403):
            raise ApiChanged(f"weibo HTTP {response.status_code}（风控）")
        if response.status_code >= 400:
            raise ApiChanged(f"weibo HTTP {response.status_code}")
        return _payload(response)

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        if not signing.weibo_live_id(room_id):
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason="微博的房间号是「场次 id」（例如 1022:232132…），不是主播 uid",
            )
        try:
            payload = await self._detail(room_id)
        except (ApiChanged, NetworkFailure) as exc:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=f"show_pc_live 未取到：{type(exc).__name__}",
            )
        room = signing.parse_weibo_room(payload, room_id)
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
        payload = await self._detail(room_id)
        room = signing.parse_weibo_room(payload, room_id)
        raw_lines: List[Dict[str, Any]] = signing.weibo_play_lines(room)
        if not raw_lines:
            reason = str(room.get("reason") or "") or "show_pc_live 未给出可用线路"
            raise StreamUnavailable(f"weibo: {reason}")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            qualities=[{"id": "original", "label": "原始流"}],
            # 一场直播只有一路原始流，没有档位可选。
            applied_quality_id="original",
            quality_unconfirmed=bool(quality_id) and quality_id != "original",
        )
