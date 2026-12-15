# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""酷狗直播（fanxing）适配器（B 批第三家，docs/10 §28）。

链路按参照项目的 ``kugoulive_api.dart`` / ``kugoulive_site.dart`` 独立实现：
推荐列表拿房间号 → ``getEnterRoomInfo`` 判状态 → ``streamaddr`` 拿多线路。
全程普通 GET，没有签名计算。

**状态判定只认两条硬证据**：``liveType=-1`` 判关播、有 ``liveSessionId`` 判在播；
两者都没有（含房间不存在、字段改版）一律 ``unknown``，不猜 ``offline``。
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Optional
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
from ..transport import AsyncTransport, HttpxAsyncTransport

_HEADERS = {
    "User-Agent": signing.KUGOU_UA,
    "Accept": "application/json, text/plain, */*",
    "Origin": signing.KUGOU_ORIGIN,
    "Referer": signing.KUGOU_ORIGIN + "/",
}


def _payload(response: Any) -> Dict[str, Any]:
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"kugoulive 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged("kugoulive 返回结构不是对象")
    return data


class KugouLiveSite:
    id = "kugoulive"
    name = "酷狗直播"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport = transport

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _get(self, url: str) -> Dict[str, Any]:
        response = await self.transport.get(url, headers=_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"kugoulive HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"kugoulive HTTP {response.status_code}")
        return _payload(response)

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        url = (
            f"https://{signing.KUGOU_ROOM_HOST}{signing.KUGOU_ROOM_INFO_PATH}"
            f"?{urlencode({'roomId': room_id})}"
        )
        room = signing.parse_kugou_room(await self._get(url), room_id)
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
        params = signing.kugou_stream_params(room_id, int(time.time() * 1000))
        url = (
            f"https://{signing.KUGOU_API_HOST}{signing.KUGOU_STREAM_PATH}"
            f"?{urlencode(params)}"
        )
        payload = await self._get(url)
        raw_lines = signing.kugou_play_lines(payload)
        if not raw_lines:
            raise StreamUnavailable("kugoulive: streamaddr 未给出线路")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        # 酷狗的 ``rate`` 是服务端给的档位编号（1–4），路线本身不带协商参数：
        # 这里原样记为实给档位，请求别的档位时如实标「未确认」。
        applied = str(raw_lines[0].get("quality_id") or "")
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            applied_quality_id=applied,
            quality_unconfirmed=bool(quality_id) and applied != quality_id,
        )
