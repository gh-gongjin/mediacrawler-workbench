# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Kick 直播适配器（v2 channels 接口 + HLS playback_url）。"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from ..base import (
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    PROTOCOL_HLS,
    STATUS_LIVE,
    STATUS_OFFLINE,
)
from ..errors import ApiChanged, NetworkFailure, StreamUnavailable
from ..kick_danmaku import stream_kick_danmaku
from ..transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport

KICK_CHANNEL_API = "https://kick.com/api/v2/channels/{channel}"


def parse_kick_channel(payload: Dict[str, Any], room_id: str) -> tuple[LiveRoomDetail, str]:
    if not isinstance(payload, dict):
        raise ApiChanged("kick: 返回结构不是对象")
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    anchor_name = str(user.get("username") or payload.get("slug") or room_id).strip()
    stream = payload.get("livestream")
    playback_url = str(payload.get("playback_url") or "").strip()
    if not isinstance(stream, dict) or not stream.get("is_live"):
        return (
            LiveRoomDetail(
                platform="kick",
                room_id=room_id,
                status=STATUS_OFFLINE,
                anchor_name=anchor_name,
            ),
            "",
        )
    title = str(stream.get("session_title") or "").strip()
    return (
        LiveRoomDetail(
            platform="kick",
            room_id=room_id,
            status=STATUS_LIVE,
            title=title,
            anchor_id=str(payload.get("id") or ""),
            anchor_name=anchor_name,
        ),
        playback_url,
    )


class KickSite:
    id = "kick"
    name = "Kick"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport: AsyncTransport = transport or HttpxAsyncTransport()

    async def _fetch_channel(self, room_id: str) -> Dict[str, Any]:
        slug = (room_id or "").strip().lower()
        url = KICK_CHANNEL_API.format(channel=slug)
        resp = await self._transport.get(
            url,
            headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
        )
        if resp.status_code >= 500:
            raise NetworkFailure(f"kick HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise ApiChanged(f"kick HTTP {resp.status_code}")
        try:
            return json.loads(resp.text)
        except Exception as exc:  # noqa: BLE001
            raise ApiChanged(f"kick 返回非 JSON: {exc}") from exc

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        payload = await self._fetch_channel(room_id)
        detail, _ = parse_kick_channel(payload, (room_id or "").strip().lower())
        return detail

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        slug = (room_id or "").strip().lower()
        payload = await self._fetch_channel(slug)
        detail, playback_url = parse_kick_channel(payload, slug)
        if detail.status != STATUS_LIVE or not playback_url:
            raise StreamUnavailable("kick: 主播未开播或未返回 playback_url")
        line = LiveLine(
            url=playback_url,
            protocol=PROTOCOL_HLS,
            quality_id="source",
            quality_label="原画",
            headers={"User-Agent": DEFAULT_UA},
        )
        return LivePlayInfo(
            platform=self.id,
            room_id=slug,
            lines=[line],
            qualities=[{"id": "source", "label": "原画"}],
            headers={"User-Agent": DEFAULT_UA},
            applied_quality_id="source",
        )

    def get_danmaku(self, room_id: str, stop_event: Any = None) -> Any:
        """返回 Kick Pusher 聊天频道实时弹幕异步迭代器（满足 DanmakuProvider）。"""
        return stream_kick_danmaku(room_id, stop_event=stop_event, transport=self._transport)
