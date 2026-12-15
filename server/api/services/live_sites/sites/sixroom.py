# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""六间房适配器（B 批第五家，docs/10 §28）。

链路按参照项目的 ``sixroom_api.dart`` / ``sixroom_site.dart`` 独立实现：
移动端列表拿 ``rid`` / ``uid`` → ``inroom`` 表单 POST（``ruid`` 是主播 uid）
拿 ``liveinfo.id`` + ``flvtitle`` → 线路是 ``wlive.6rooms.com/httpflv/<flvTitle>.flv``。

**状态判定**：``liveinfo.id`` 与 ``flvtitle`` 都在才在播；只有其一是「关播」；
两者都缺（结构改版）或 ``flag != 001`` 判 ``unknown``——不猜 ``offline``。
私密房 / 黑屏房有 ``isPriveRoom`` / ``blackScreenInfo``，即便在播也拿不到流，
按证据不足处理并说明原因。
"""

from __future__ import annotations

import json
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
    "User-Agent": signing.SIXROOM_UA,
    "Accept": "application/json, text/plain, */*",
    "Referer": signing.SIXROOM_ORIGIN + "/",
}
_FORM_HEADERS = {**_HEADERS, "Content-Type": "application/x-www-form-urlencoded"}


def _payload(response: Any) -> Dict[str, Any]:
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"sixroom 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged("sixroom 返回结构不是对象")
    return data


class SixRoomSite:
    id = "sixroom"
    name = "六间房"

    def __init__(
        self,
        transport: Optional[AsyncTransport] = None,
        user_id: Optional[str] = None,
    ) -> None:
        self._transport = transport
        # inroom 要 ``ruid``（主播 uid），房间号不够：允许调用方先给，否则现查
        self._user_id = user_id or ""

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _inroom(self, room_id: str) -> Dict[str, Any]:
        user_id = self._user_id or await self._user_id_of(room_id)
        if not user_id:
            raise ApiChanged("sixroom: 拿不到主播 uid，无法请求 inroom")
        url = f"{signing.SIXROOM_ORIGIN}{signing.SIXROOM_INROOM_PATH}"
        response = await self.transport.post(
            url,
            headers=_FORM_HEADERS,
            data=signing.sixroom_inroom_form(user_id),
        )
        if response.status_code >= 500:
            raise NetworkFailure(f"sixroom inroom HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"sixroom inroom HTTP {response.status_code}")
        return _payload(response)

    async def _user_id_of(self, room_id: str) -> str:
        """按房间号在列表里翻主播 uid；翻不到返回空串（不编造）。"""
        for page in (1, 2, 3):
            params = signing.sixroom_list_params(page=page, size=50)
            url = f"{signing.SIXROOM_ORIGIN}{signing.SIXROOM_LIST_PATH}?{urlencode(params)}"
            response = await self.transport.get(url, headers=_HEADERS)
            if response.status_code >= 400:
                return ""
            for card in signing.parse_sixroom_cards(_payload(response), limit=50):
                if card["room_id"] == str(room_id):
                    self._user_id = card["user_id"]
                    return card["user_id"]
        return ""

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        try:
            payload = await self._inroom(room_id)
        except (ApiChanged, NetworkFailure) as exc:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason=f"inroom 未取到：{type(exc).__name__}",
            )
        room = signing.parse_sixroom_room(payload, room_id)
        state = room.get("status") or ""
        if room.get("restricted"):
            status = STATUS_UNKNOWN
        elif state == "live":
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
            reason="房间私密或黑屏，拿不到流" if room.get("restricted") else str(room.get("reason") or ""),
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        payload = await self._inroom(room_id)
        raw_lines = signing.sixroom_play_lines(payload)
        if not raw_lines:
            raise StreamUnavailable("sixroom: inroom 未给出可用线路")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            applied_quality_id="",
            quality_unconfirmed=bool(quality_id),
        )
