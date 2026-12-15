# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""微博直播探针适配器（B 批，docs/10 §29）。

推荐快照找个在播场次 → ``show_pc_live`` 拿 ``live_origin_flv_url`` /
``live_origin_hls_url``。运行时那份在 ``live_sites/sites/weibo.py``。
"""

from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import quote, urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate

ORIGIN = "https://weibo.com"
RECOMMEND_PATH = "/l/!/2/wblive/pc_recommend/list.json"
DETAIL_PATH = "/l/!/2/wblive/room/show_pc_live.json"
HEADERS = {"Referer": ORIGIN + "/l/wblive/", "User-Agent": "Mozilla/5.0", **DEFAULT_HEADERS}
MEDIA_HEADERS: Dict[str, str] = {}


def first_live_id(payload: Dict[str, Any]) -> str:
    data = (payload or {}).get("data")
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        live_id = str(row.get("liveid") or "")
        if ":" in live_id:
            return live_id
    return ""


def _media(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    uri = urlparse(value)
    return value if uri.scheme in ("http", "https") and uri.hostname else ""


def play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    item = (payload or {}).get("data")
    if not isinstance(item, dict):
        return []
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for key in ("live_origin_flv_url", "live_origin_hls_url"):
        url = _media(item.get(key))
        if not url or url in seen:
            continue
        seen.add(url)
        protocol = "hls" if urlparse(url).path.lower().endswith(".m3u8") else "flv"
        out.append({"url": url, "protocol": protocol})
    return out


class WeiboProbeAdapter(BaseProbeAdapter):
    id = "weibo"
    name = "微博直播"

    def discover_room(self) -> str:
        payload = self.transport.get(f"{ORIGIN}{RECOMMEND_PATH}?count=100&uid=", HEADERS).json()
        return first_live_id(payload)

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        url = f"{ORIGIN}{DETAIL_PATH}?live_id={quote(room_id, safe='')}"
        payload = self.transport.get(url, HEADERS).json()
        return [
            PlayCandidate(url=item["url"], headers=dict(MEDIA_HEADERS), protocol=item["protocol"])
            for item in play_lines(payload)
        ]
