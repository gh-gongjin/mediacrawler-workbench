# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""克拉克拉探针适配器（B 批，docs/10 §29）。

热门时间线找个在播主播 → ``personalH5`` 拿本场 ``roomIdStr`` →
``getRoomInfo`` 拿 ``flvPlayUrl`` / ``hlsPlayUrl``。
运行时那份在 ``live_sites/sites/kilakila.py``。
"""

from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate

ORIGIN = "https://live.kilakila.cn"
OWNER_HOST = "live.hongrenshuo.com.cn"
MEDIA_HOST = "pull.live.hongrenshuo.com.cn"
HEADERS = {"Referer": ORIGIN + "/", "User-Agent": "Mozilla/5.0", **DEFAULT_HEADERS}


def first_live_uid(payload: Dict[str, Any]) -> str:
    """时间线一行的 ``roomResq`` 里才有 uid 与 status；``dataType`` 8 是在播。"""
    root = (payload or {}).get("data")
    body = (root or {}).get("body") if isinstance(root, dict) else None
    data = (body or {}).get("b") if isinstance(body, dict) else None
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            if int(row.get("dataType")) != 8:
                continue
        except (TypeError, ValueError):
            continue
        room = row.get("roomResq") if isinstance(row.get("roomResq"), dict) else {}
        try:
            if int(room.get("status")) != 4:
                continue
        except (TypeError, ValueError):
            continue
        uid = str(room.get("uid") or "")
        if uid.isdigit():
            return uid
    return ""


def broadcast_id(payload: Dict[str, Any]) -> str:
    data = (payload or {}).get("data")
    card = (data or {}).get("liveCard") if isinstance(data, dict) else None
    if not isinstance(card, dict):
        return ""
    try:
        state = int(card.get("status"))
    except (TypeError, ValueError):
        return ""
    room_id = str(card.get("roomIdStr") or "")
    return room_id if state == 4 and room_id.isdigit() else ""


def _media(value: Any, room_id: str, suffix: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    uri = urlparse(text)
    if uri.scheme != "https" or uri.hostname != MEDIA_HOST or uri.path != f"/hrs/{room_id}{suffix}":
        return ""
    return text if "auth_key=" in (uri.query or "") else ""


def play_lines(payload: Dict[str, Any], room_id: str) -> List[Dict[str, Any]]:
    room = (payload or {}).get("b")
    if not isinstance(room, dict):
        return []
    out: List[Dict[str, Any]] = []
    for protocol, key, suffix in (("flv", "flvPlayUrl", ".flv"), ("hls", "hlsPlayUrl", ".m3u8")):
        url = _media(room.get(key), room_id, suffix)
        if url:
            out.append({"url": url, "protocol": protocol})
    return out


class KilakilaProbeAdapter(BaseProbeAdapter):
    id = "kilakila"
    name = "克拉克拉"

    def discover_room(self) -> str:
        url = (
            f"{ORIGIN}/pcLive/timeline?tag=0&type=0&genderType=0&pageNo=1&pageSize=10"
        )
        payload = self.transport.get(url, HEADERS).json()
        return first_live_uid(payload)

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        profile = self.transport.get(f"https://{OWNER_HOST}/Tg/personalH5?uid={room_id}", HEADERS).json()
        broadcast = broadcast_id(profile)
        if not broadcast:
            return []
        payload = self.transport.get(f"{ORIGIN}/LiveRoom/getRoomInfo?roomId={broadcast}", HEADERS).json()
        return [
            PlayCandidate(url=item["url"], headers=dict(HEADERS), protocol=item["protocol"])
            for item in play_lines(payload, broadcast)
        ]
