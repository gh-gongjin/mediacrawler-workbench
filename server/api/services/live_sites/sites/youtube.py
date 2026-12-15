# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube Live 适配器（解析直播页 ytInitialPlayerResponse → HLS Manifest）。"""

from __future__ import annotations

import json
import re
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
from ..transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport
from ..youtube_danmaku import stream_youtube_danmaku

_PLAYER_RE = re.compile(r"ytInitialPlayerResponse\s*=\s*(\{.+?\})\s*;", re.DOTALL)


def _youtube_target_url(room_id: str) -> str:
    clean = (room_id or "").strip()
    if clean.startswith(("http://", "https://")):
        return clean
    if clean.startswith("@"):
        return f"https://www.youtube.com/{clean}/live"
    if clean.startswith("UC") and len(clean) >= 20:
        return f"https://www.youtube.com/channel/{clean}/live"
    return f"https://www.youtube.com/watch?v={clean}"


def parse_youtube_player(html: str, room_id: str) -> tuple[LiveRoomDetail, str]:
    match = _PLAYER_RE.search(html or "")
    if not match:
        raise ApiChanged("youtube: 页面未找到 ytInitialPlayerResponse")
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ApiChanged(f"youtube: player JSON 解析失败: {exc}") from exc

    details = data.get("videoDetails") if isinstance(data.get("videoDetails"), dict) else {}
    is_live = bool(details.get("isLive"))
    title = str(details.get("title") or "").strip()
    author = str(details.get("author") or "").strip()
    anchor_id = str(details.get("channelId") or "").strip()
    streaming = data.get("streamingData") if isinstance(data.get("streamingData"), dict) else {}
    hls_url = str(streaming.get("hlsManifestUrl") or "").strip()

    if not is_live:
        return (
            LiveRoomDetail(
                platform="youtube",
                room_id=room_id,
                status=STATUS_OFFLINE,
                title=title,
                anchor_id=anchor_id,
                anchor_name=author,
            ),
            "",
        )
    return (
        LiveRoomDetail(
            platform="youtube",
            room_id=room_id,
            status=STATUS_LIVE,
            title=title,
            anchor_id=anchor_id,
            anchor_name=author,
        ),
        hls_url,
    )


class YouTubeLiveSite:
    id = "youtube"
    name = "YouTube Live"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport: AsyncTransport = transport or HttpxAsyncTransport()

    async def _fetch_html(self, room_id: str) -> str:
        url = _youtube_target_url(room_id)
        resp = await self._transport.get(
            url,
            headers={"User-Agent": DEFAULT_UA, "Accept-Language": "en-US,en;q=0.9"},
        )
        if resp.status_code >= 500:
            raise NetworkFailure(f"youtube HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise ApiChanged(f"youtube HTTP {resp.status_code}")
        return resp.text

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        html = await self._fetch_html(room_id)
        detail, _ = parse_youtube_player(html, room_id)
        return detail

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        html = await self._fetch_html(room_id)
        detail, hls_url = parse_youtube_player(html, room_id)
        if detail.status != STATUS_LIVE or not hls_url:
            raise StreamUnavailable("youtube: 频道未开播或未返回 HLS 流")
        line = LiveLine(
            url=hls_url,
            protocol=PROTOCOL_HLS,
            quality_id="source",
            quality_label="原画",
            headers={"User-Agent": DEFAULT_UA},
        )
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=[line],
            qualities=[{"id": "source", "label": "原画"}],
            headers={"User-Agent": DEFAULT_UA},
            applied_quality_id="source",
        )

    def get_danmaku(self, room_id: str, stop_event: Any = None) -> Any:
        """返回 YouTube Live Chat 实时弹幕异步迭代器（满足 DanmakuProvider）。"""
        return stream_youtube_danmaku(room_id, stop_event=stop_event, transport=self._transport)
