# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""猫耳 FM 探针适配器（B 批，docs/10 §29）。

推荐列表找个在播房间 → ``live/<id>`` 一次拿状态与 ``channel`` 里的 FLV / HLS。
运行时那份在 ``live_sites/sites/missevan.py``，两层纯函数各自独立。
"""

from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate

ORIGIN = "https://fm.missevan.com"
UA = "Mozilla/5.0"
HEADERS = {"Referer": ORIGIN + "/", "Origin": ORIGIN, "User-Agent": UA, **DEFAULT_HEADERS}


def _rows(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    info = (payload or {}).get("info")
    rows = (info or {}).get("Datas") if isinstance(info, dict) else None
    return [row for row in rows or [] if isinstance(row, dict)]


def first_live_room(payload: Dict[str, Any]) -> str:
    for row in _rows(payload):
        state = row.get("status") if isinstance(row.get("status"), dict) else {}
        try:
            opened = int(state.get("open"))
        except (TypeError, ValueError):
            continue
        room_id = str(row.get("room_id") or "")
        if opened == 1 and room_id.isdigit():
            return room_id
    return ""


def _url(value: Any, suffix: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    uri = urlparse(text)
    if uri.scheme not in ("http", "https") or not (uri.hostname or "").endswith(".bilivideo.com"):
        return ""
    return text if uri.path.endswith(suffix) else ""


def play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    info = (payload or {}).get("info")
    room = (info or {}).get("room") if isinstance(info, dict) else None
    channel = (room or {}).get("channel") if isinstance(room, dict) else None
    if not isinstance(channel, dict):
        return []
    out: List[Dict[str, Any]] = []
    for protocol, key, suffix in (("flv", "flv_pull_url", ".flv"), ("hls", "hls_pull_url", ".m3u8")):
        url = _url(channel.get(key), suffix)
        if url:
            out.append({"url": url, "protocol": protocol})
    return out


class MissevanProbeAdapter(BaseProbeAdapter):
    id = "missevan"
    name = "猫耳 FM"

    def discover_room(self) -> str:
        payload = self.transport.get(f"{ORIGIN}/api/v2/chatroom/open/list?p=1", HEADERS).json()
        return first_live_room(payload)

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        payload = self.transport.get(f"{ORIGIN}/api/v2/live/{room_id}", HEADERS).json()
        return [
            PlayCandidate(url=item["url"], headers=dict(HEADERS), protocol=item["protocol"])
            for item in play_lines(payload)
        ]
