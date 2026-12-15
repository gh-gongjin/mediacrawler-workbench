# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""映客适配器（B 批第八家，docs/10 §29）。

链路按参照项目的 ``inke_api.dart`` / ``inke_site.dart`` 独立实现：

1. 网站 ``GET /web/live_share_pc?uid=<uid>``：``error_code`` 1099999920 明确
   「当前用户无直播」；其余非 0 是结构改版，判 ``unknown``；
2. App ``GET /api/live/now_publish?id=<uid>``：当前这场直播的两条线路——
   ``stream_multi_addr``（即构原画）在前，``stream_addr``（网宿 H.264）在后。

房间号是主播 uid（每场的 liveid 会变）。参照项目在展示位里找拉流地址，
展示位没有的房间放不了；这里直接问 App，覆盖更全。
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
        raise ApiChanged(f"inke {what} 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged(f"inke {what} 返回结构不是对象")
    return data


class InkeSite:
    id = "inke"
    name = "映客"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport = transport

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _get(self, url: str, what: str) -> Dict[str, Any]:
        response = await self.transport.get(url, headers=signing.INKE_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"inke {what} HTTP {response.status_code}")
        if response.status_code in (401, 403):
            raise ApiChanged(f"inke {what} HTTP {response.status_code}（风控）")
        if response.status_code >= 400:
            raise ApiChanged(f"inke {what} HTTP {response.status_code}")
        return _payload(response, what)

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        if not signing.inke_uid(room_id):
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason="映客房间号是主播 uid（数字）",
            )
        try:
            payload = await self._get(
                f"{signing.INKE_WEB_API}/live_share_pc?uid={quote(str(room_id), safe='')}",
                "live_share_pc",
            )
        except (ApiChanged, NetworkFailure) as exc:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=f"live_share_pc 未取到：{type(exc).__name__}",
            )
        room = signing.parse_inke_room(payload, room_id)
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
        payload = await self._get(
            f"{signing.INKE_APP_API}/now_publish?id={quote(str(room_id), safe='')}",
            "now_publish",
        )
        raw_lines = signing.inke_play_lines(payload, room_id)
        if not raw_lines:
            try:
                code = int(payload.get("dm_error"))
            except (TypeError, ValueError):
                code = -1
            raise StreamUnavailable(
                f"inke: now_publish 未给出可用线路（dm_error={code}）"
            )
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            qualities=[{"id": "origin", "label": "原画"}, {"id": "flv", "label": "FLV"}],
            applied_quality_id="origin",
            quality_unconfirmed=False,
        )
