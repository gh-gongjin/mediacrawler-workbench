# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网易 CC 探针适配器（B 批，docs/10 §28）。

``/api/category/live/`` 发现在播房间 → ``video_play_url`` 取
``videourl`` / ``bakvideourl`` 两条 FLV 线路。运行时那份在
``live_sites/sites/cc.py``，两层纯函数各自独立，常量由依赖守卫比对。
"""

from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlencode, urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate, USER_AGENT

ORIGIN = "https://cc.163.com"
CATALOG_API = ORIGIN + "/api/category/live/"
PLAY_API = "https://vapi.cc.163.com/video_play_url"

HEADERS = {**DEFAULT_HEADERS, "User-Agent": USER_AGENT, "Referer": ORIGIN + "/"}
MEDIA_HEADERS = {"Referer": ORIGIN + "/", "Origin": ORIGIN}


def catalog_room(payload: Dict[str, Any]) -> str:
    lives = (payload or {}).get("lives")
    if not isinstance(lives, list):
        return ""
    for item in lives:
        if isinstance(item, dict) and str(item.get("ccid") or "").isdigit():
            return str(item["ccid"])
    return ""


def play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    root = payload or {}
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for value in (root.get("videourl"), root.get("bakvideourl")):
        url = str(value or "")
        if not url or url in seen:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        seen.add(url)
        lines.append({
            "url": url,
            "protocol": "hls" if parsed.path.lower().endswith(".m3u8") else "flv",
            "quality": str(root.get("vbrname_sel") or ""),
        })
    return lines


class CcProbeAdapter(BaseProbeAdapter):
    id = "cc"
    name = "网易 CC"

    def discover_room(self) -> str:
        query = urlencode({"format": "json", "start": "0", "size": "10"})
        return catalog_room(self.transport.get(f"{CATALOG_API}?{query}", HEADERS).json())

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        query = urlencode({
            "src": "webcc_h5",
            "vbrmode": "1",
            "use_new_vbrmap": "1",
            "secure": "1",
        })
        payload = self.transport.get(f"{PLAY_API}/{room_id}?{query}", HEADERS).json()
        return [
            PlayCandidate(
                url=item["url"],
                headers=dict(MEDIA_HEADERS),
                protocol=item["protocol"],
                quality=item["quality"],
            )
            for item in play_lines(payload)
        ]
