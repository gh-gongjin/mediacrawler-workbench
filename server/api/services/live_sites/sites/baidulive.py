# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""百度直播（pclive）适配器（B 批第四家，docs/10 §28）。

链路按参照项目的 ``baidulive_api.dart`` / ``baidulive_site.dart`` 独立实现：
feed 表单带 ``sign``（md5 排序字段 + web 常量）→ 房间命令 371 → ``video`` 里
``live_flv_url`` / ``live_hls_url`` 摊平。

**状态只认参照项目那套映射**：``status`` 0 在播、2/20 关播、3 已结束、-1/1 预告；
其余（含结构改版、没有 371）一律 ``unknown``。房间被禁播/封禁时即便 ``status=0``
也拿不到流，同样按证据不足处理并写明原因，不当成「在播可录」。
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
    "User-Agent": signing.BAIDU_UA,
    "Accept": "application/json, text/plain, */*",
    "Origin": signing.BAIDU_ORIGIN,
    "Referer": signing.BAIDU_ORIGIN + "/",
}
_FEED_HEADERS = {**_HEADERS, "Content-Type": "application/x-www-form-urlencoded"}
_STATE = {
    "live": STATUS_LIVE,
    "offline": STATUS_OFFLINE,
    "ended": STATUS_OFFLINE,
}


def _payload(response: Any) -> Dict[str, Any]:
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"baidulive 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged("baidulive 返回结构不是对象")
    return data


class BaiduLiveSite:
    id = "baidulive"
    name = "百度直播"

    def __init__(
        self,
        transport: Optional[AsyncTransport] = None,
        device_id: Optional[str] = None,
    ) -> None:
        self._transport = transport
        # 同一实例复用同一个 device_id：feed 与房间命令要一致
        self._device_id = device_id or signing.baidu_device_id()

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _get(self, url: str) -> Dict[str, Any]:
        response = await self.transport.get(url, headers=_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"baidulive HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"baidulive HTTP {response.status_code}")
        return _payload(response)

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        query = signing.baidu_room_query(room_id, self._device_id, int(time.time() * 1000))
        url = (
            f"https://{signing.BAIDU_ROOM_HOST}{signing.BAIDU_ROOM_PATH}"
            f"?{urlencode(query)}"
        )
        room = signing.parse_baidu_room(await self._get(url), room_id)
        state = room.get("status") or ""
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=_STATE.get(state, STATUS_UNKNOWN),
            title=str(room.get("title") or ""),
            anchor_id=str(room.get("anchor_id") or ""),
            anchor_name=str(room.get("anchor_name") or ""),
            live_started_at=float(room.get("live_started_at") or 0.0),
            reason=str(room.get("reason") or ""),
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        query = signing.baidu_room_query(room_id, self._device_id, int(time.time() * 1000))
        url = (
            f"https://{signing.BAIDU_ROOM_HOST}{signing.BAIDU_ROOM_PATH}"
            f"?{urlencode(query)}"
        )
        payload = await self._get(url)
        raw_lines = signing.baidu_play_lines(payload)
        if not raw_lines:
            raise StreamUnavailable("baidulive: 命令 371 未给出线路")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        # 百度这套接口没有档位协商参数：请求过档位就如实标「未确认」，不冒充。
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            applied_quality_id="",
            quality_unconfirmed=bool(quality_id),
        )
