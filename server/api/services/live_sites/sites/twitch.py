# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Twitch 直播适配器（GQL StreamMetadata + Usher HLS）。"""

from __future__ import annotations

import json
import random
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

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
from ..twitch_danmaku import stream_twitch_danmaku

TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
TWITCH_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
TWITCH_USHER_URL = "https://usher.ttvnw.net/api/channel/hls/{channel}.m3u8"

_GQL_HEADERS = {
    "Client-ID": TWITCH_CLIENT_ID,
    "User-Agent": DEFAULT_UA,
    "Content-Type": "application/json",
}


def parse_twitch_room_detail(payload: Dict[str, Any], room_id: str) -> LiveRoomDetail:
    data = payload.get("data") if isinstance(payload, dict) else None
    user = data.get("user") if isinstance(data, dict) else None
    if not isinstance(user, dict):
        return LiveRoomDetail(platform="twitch", room_id=room_id, status=STATUS_OFFLINE)
    stream = user.get("stream")
    anchor_name = str(user.get("displayName") or user.get("login") or room_id).strip()
    if not isinstance(stream, dict) or not stream.get("id"):
        return LiveRoomDetail(
            platform="twitch",
            room_id=room_id,
            status=STATUS_OFFLINE,
            anchor_name=anchor_name,
        )
    broadcast = user.get("broadcastSettings") if isinstance(user.get("broadcastSettings"), dict) else {}
    title = str(stream.get("title") or broadcast.get("title") or "").strip()
    return LiveRoomDetail(
        platform="twitch",
        room_id=room_id,
        status=STATUS_LIVE,
        title=title,
        anchor_id=str(user.get("id") or ""),
        anchor_name=anchor_name,
    )


def parse_twitch_m3u8(m3u8_text: str, room_id: str) -> LivePlayInfo:
    lines: List[LiveLine] = []
    qualities: List[Dict[str, str]] = []
    seen_q: set[str] = set()
    pending_label = ""
    for raw in (m3u8_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-STREAM-INF"):
            pending_label = ""
            if 'VIDEO="' in line:
                pending_label = line.split('VIDEO="', 1)[1].split('"', 1)[0]
            elif "RESOLUTION=" in line:
                pending_label = line.split("RESOLUTION=", 1)[1].split(",", 1)[0]
            continue
        if line.startswith("#"):
            continue
        if line.startswith(("http://", "https://")):
            label = pending_label or f"线路 {len(lines) + 1}"
            qid = label
            lines.append(
                LiveLine(
                    url=line,
                    protocol=PROTOCOL_HLS,
                    quality_id=qid,
                    quality_label=label,
                    headers={"User-Agent": DEFAULT_UA},
                )
            )
            if qid not in seen_q:
                seen_q.add(qid)
                qualities.append({"id": qid, "label": label})
            pending_label = ""
    if not lines:
        raise StreamUnavailable("twitch: 未解析出可用 HLS 线路")
    return LivePlayInfo(
        platform="twitch",
        room_id=room_id,
        lines=lines,
        qualities=qualities,
        headers={"User-Agent": DEFAULT_UA},
        applied_quality_id=lines[0].quality_id,
    )


class TwitchSite:
    id = "twitch"
    name = "Twitch"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport: AsyncTransport = transport or HttpxAsyncTransport()

    async def _gql(self, query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
        resp = await self._transport.post(
            TWITCH_GQL_URL,
            headers=_GQL_HEADERS,
            content=body,
        )
        if resp.status_code >= 500:
            raise NetworkFailure(f"twitch GQL HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise ApiChanged(f"twitch GQL HTTP {resp.status_code}")
        try:
            return json.loads(resp.text)
        except Exception as exc:  # noqa: BLE001
            raise ApiChanged(f"twitch GQL 非法 JSON: {exc}") from exc

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        channel = (room_id or "").strip().lower()
        query = (
            "query($login:String!){user(login:$login)"
            "{id login displayName broadcastSettings{title} stream{id title}}}"
        )
        payload = await self._gql(query, {"login": channel})
        return parse_twitch_room_detail(payload, channel)

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        channel = (room_id or "").strip().lower()
        query = (
            "query($login:String!){streamPlaybackAccessToken("
            "channelName:$login,params:{platform:\"web\",playerBackend:\"mediaplayer\",playerType:\"site\"}"
            "){value signature}}"
        )
        payload = await self._gql(query, {"login": channel})
        token = (payload.get("data") or {}).get("streamPlaybackAccessToken")
        if not isinstance(token, dict) or not token.get("value") or not token.get("signature"):
            raise StreamUnavailable("twitch: 未获取到播放令牌（可能未开播）")
        params = urlencode(
            {
                "allow_source": "true",
                "fast_bread": "true",
                "p": random.randint(100000, 999999),
                "sig": token["signature"],
                "token": token["value"],
            }
        )
        usher_url = f"{TWITCH_USHER_URL.format(channel=channel)}?{params}"
        resp = await self._transport.get(usher_url, headers={"User-Agent": DEFAULT_UA})
        if resp.status_code >= 500:
            raise NetworkFailure(f"twitch usher HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise StreamUnavailable(f"twitch usher HTTP {resp.status_code}")
        info = parse_twitch_m3u8(resp.text, channel)
        if quality_id:
            matched = [l for l in info.lines if l.quality_id == quality_id]
            if matched:
                info.lines = matched + [l for l in info.lines if l.quality_id != quality_id]
                info.applied_quality_id = quality_id
        return info

    def get_danmaku(self, room_id: str, stop_event: Any = None) -> Any:
        """返回 Twitch 匿名 IRC WebSocket 实时弹幕异步迭代器（满足 DanmakuProvider）。"""
        return stream_twitch_danmaku(room_id, stop_event=stop_event)
