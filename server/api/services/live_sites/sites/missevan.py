# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""猫耳 FM 适配器（B 批第六家，docs/10 §29）。

链路按参照项目的 ``missevan_api.dart`` / ``missevan_site.dart`` 独立实现：
一个请求 ``GET /api/v2/live/<room_id>`` 拿全——``info.room.status.open`` 是
状态、``info.room`` 是标题与主播、``info.room.channel`` 的
``flv_pull_url`` / ``hls_pull_url`` 是线路。

**语音平台**：只有一路流（``qn=10000`` 原画），FLV 与 HLS 是同一路流的两种
封装，先 FLV。解析不到线路就抛 ``StreamUnavailable``，不返回空壳。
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


def _payload(response: Any) -> Dict[str, Any]:
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"missevan 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged("missevan 返回结构不是对象")
    return data


class MissevanSite:
    id = "missevan"
    name = "猫耳 FM"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport = transport

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _life(self, room_id: str) -> Dict[str, Any]:
        url = f"{signing.MISSEVAN_ORIGIN}{signing.MISSEVAN_LIVE_PATH}{quote(str(room_id), safe='')}"
        response = await self.transport.get(url, headers=signing.MISSEVAN_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"missevan HTTP {response.status_code}")
        if response.status_code in (401, 403):
            raise ApiChanged(f"missevan HTTP {response.status_code}（风控）")
        if response.status_code >= 400:
            raise ApiChanged(f"missevan HTTP {response.status_code}")
        return _payload(response)

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        if not signing.missevan_id(room_id):
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason="猫耳房间号是数字",
            )
        try:
            payload = await self._life(room_id)
        except (ApiChanged, NetworkFailure) as exc:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=f"live 接口未取到：{type(exc).__name__}",
            )
        room = signing.parse_missevan_room(payload, room_id)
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
        payload = await self._life(room_id)
        raw_lines = signing.missevan_play_lines(payload)
        if not raw_lines:
            room = signing.parse_missevan_room(payload, room_id)
            reason = str(room.get("reason") or "")
            raise StreamUnavailable(f"missevan: live 接口未给出可用线路{('：' + reason) if reason else ''}")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            qualities=[{"id": "10000", "label": "原画"}],
            # 只有一档流：请求哪档都是这档，服务端实给的就是它。
            applied_quality_id="10000",
            quality_unconfirmed=False,
        )
