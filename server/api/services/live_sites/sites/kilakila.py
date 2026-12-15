# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""克拉克拉适配器（B 批第九家，docs/10 §29）。

链路按参照项目的 ``kilakila_api.dart`` / ``kilakila_site.dart`` 独立实现：

1. ``GET https://live.hongrenshuo.com.cn/Tg/personalH5?uid=<uid>``：主播与
   当前这场直播（``data.liveCard``）；``liveCard`` 只有 ``roomSourceType`` /
   ``recommendSource`` 两个路由字段时表示没在播；
2. ``GET https://live.kilakila.cn/LiveRoom/getRoomInfo?roomId=<本场 id>``：
   ``b.flvPlayUrl`` / ``b.hlsPlayUrl`` 是带 ``auth_key`` 的线路。

房间号是主播 uid（每场的 ``roomIdStr`` 会变）。状态 4 在播、10 已结束；
付费直播（``goldPrice`` > 0）在播也拿不到线路，``reason`` 写明。
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional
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
        raise ApiChanged(f"kilakila {what} 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged(f"kilakila {what} 返回结构不是对象")
    return data


class KilakilaSite:
    id = "kilakila"
    name = "克拉克拉"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport = transport

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _get(self, url: str, what: str) -> Dict[str, Any]:
        response = await self.transport.get(url, headers=signing.KILAKILA_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"kilakila {what} HTTP {response.status_code}")
        if response.status_code in (401, 403):
            raise ApiChanged(f"kilakila {what} HTTP {response.status_code}（风控）")
        if response.status_code >= 400:
            raise ApiChanged(f"kilakila {what} HTTP {response.status_code}")
        return _payload(response, what)

    async def _profile(self, room_id: str) -> Dict[str, Any]:
        return signing.parse_kilakila_profile(
            await self._get(
                f"https://{signing.KILAKILA_OWNER_HOST}{signing.KILAKILA_PROFILE_PATH}"
                f"?uid={quote(str(room_id), safe='')}",
                "personalH5",
            ),
            room_id,
        )

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        if not signing.kilakila_uid(room_id):
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason="克拉克拉房间号是主播 uid（数字）",
            )
        try:
            room = await self._profile(room_id)
        except (ApiChanged, NetworkFailure) as exc:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=f"personalH5 未取到：{type(exc).__name__}",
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
        room = await self._profile(room_id)
        if room.get("paid"):
            raise StreamUnavailable("kilakila: 付费直播，拿不到线路")
        broadcast_id = str(room.get("broadcast_id") or "")
        if not broadcast_id:
            reason = str(room.get("reason") or "") or "personalH5 说当前没有在播"
            raise StreamUnavailable(f"kilakila: {reason}")
        info = signing.parse_kilakila_room_info(
            await self._get(
                f"{signing.KILAKILA_ORIGIN}{signing.KILAKILA_ROOM_INFO_PATH}"
                f"?roomId={quote(broadcast_id, safe='')}",
                "getRoomInfo",
            ),
            broadcast_id,
        )
        raw_lines = info.get("lines") or []
        if not raw_lines:
            reason = str(info.get("reason") or "") or "getRoomInfo 未给出可用线路"
            raise StreamUnavailable(f"kilakila: {reason}")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            qualities=[{"id": "original", "label": "原画"}],
            applied_quality_id="original",
            quality_unconfirmed=False,
        )
