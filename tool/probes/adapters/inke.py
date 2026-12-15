# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""映客探针适配器（B 批，docs/10 §29）。

网站展示位找个在播主播 → App ``now_publish`` 拿即构原画与网宿 H.264 两条线路。
运行时那份在 ``live_sites/sites/inke.py``。
"""

from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate

ORIGIN = "https://www.inke.cn"
WEB_API = "https://webapi.busi.inke.cn/web"
APP_API = "https://service.inke.cn/api/live"
HEADERS = {"Referer": ORIGIN + "/", "Origin": ORIGIN, "User-Agent": "Mozilla/5.0", **DEFAULT_HEADERS}


def first_live_uid(payload: Dict[str, Any]) -> str:
    data = (payload or {}).get("data")
    rows = (data or {}).get("list") if isinstance(data, dict) else None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        uid = str(row.get("uid") or "")
        if uid.isdigit():
            return uid
    return ""


def _pull(value: Any, host: str, path: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    uri = urlparse(text)
    if uri.scheme not in ("http", "https") or uri.hostname != host or uri.path != path:
        return ""
    return text


def play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    live = (payload or {}).get("live")
    if not isinstance(live, dict):
        return []
    live_id = str(live.get("id") or "")
    if not live_id.isdigit():
        return []
    out: List[Dict[str, Any]] = []
    for url in (
        _pull(live.get("stream_multi_addr"), "live-pull-zego.ikstatic.cn", f"/inkemain/{live_id}_0_en.flv"),
        _pull(live.get("stream_addr"), "live-pull-ws.ikstatic.cn", f"/live/{live_id}_t.flv"),
    ):
        if url:
            out.append({"url": url, "protocol": "flv"})
    return out


class InkeProbeAdapter(BaseProbeAdapter):
    id = "inke"
    name = "映客"

    def discover_room(self) -> str:
        payload = self.transport.get(f"{WEB_API}/Live_top_pc", HEADERS).json()
        return first_live_uid(payload)

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        payload = self.transport.get(f"{APP_API}/now_publish?id={room_id}", HEADERS).json()
        return [
            PlayCandidate(url=item["url"], headers=dict(HEADERS), protocol=item["protocol"])
            for item in play_lines(payload)
        ]
