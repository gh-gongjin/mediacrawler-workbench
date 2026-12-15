# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YY 直播探针适配器（B 批，docs/10 §29）。

首页推荐 ``more/page.action``（``biz=other``）找在播频道 →
``POST stream-manager/v3/channel/streams``（JSON 正文按 ``text/plain`` 发，
表单编码会被回 500）拿 ``avp_info_res.stream_line_addr`` 的 CDN 线路。
运行时那份在 ``live_sites/sites/yy.py``。
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List
from urllib.parse import urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate

ORIGIN = "https://www.yy.com"
STREAM_MANAGER = "https://stream-manager.yy.com/v3/channel/streams"
SDK_VERSION = "5.23.0-beta.2"
API_HEADERS = {
    "Accept": "*/*",
    "Origin": ORIGIN,
    "Referer": ORIGIN + "/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    **DEFAULT_HEADERS,
}
MEDIA_HEADERS = {
    "Origin": ORIGIN,
    "Referer": ORIGIN + "/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
    ),
}


def first_channel(payload: Dict[str, Any]) -> str:
    data = (payload or {}).get("data")
    rows = (data or {}).get("data") if isinstance(data, dict) else None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("sid") or "")
        if sid.isdigit():
            return sid
    return ""


def stream_body(sid: str, ssid: str, gear: int, sequence: int) -> Dict[str, Any]:
    return {
        "head": {
            "seq": sequence,
            "appidstr": "0",
            "bidstr": "121",
            "cidstr": sid,
            "sidstr": ssid,
            "uid64": 0,
            "client_type": 108,
            "client_ver": SDK_VERSION,
            "stream_sys_ver": 1,
            "app": "yylive_web",
            "playersdk_ver": SDK_VERSION,
            "thundersdk_ver": "0",
            "streamsdk_ver": SDK_VERSION,
        },
        "client_attribute": {
            "client": "web",
            "model": "web0",
            "cpu": "",
            "graphics_card": "",
            "os": "chrome",
            "osversion": "128.0.0.0",
            "vsdk_version": "",
            "app_identify": "",
            "app_version": "",
            "business": "",
            "width": "1366",
            "height": "768",
            "scale": "",
            "client_type": 8,
            "h265": 0,
        },
        "avp_parameter": {
            "version": 1,
            "client_type": 8,
            "service_type": 0,
            "imsi": 0,
            "send_time": int(sequence) // 1000,
            "line_seq": -1,
            "gear": gear,
            "ssl": 1,
            "stream_format": 0,
        },
    }


def stream_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    avp = (payload or {}).get("avp_info_res")
    addresses = (avp or {}).get("stream_line_addr") if isinstance(avp, dict) else None
    if not isinstance(addresses, dict):
        return []
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for value in addresses.values():
        cdn = (value or {}).get("cdn_info") if isinstance(value, dict) else None
        url = str((cdn or {}).get("url") or "").strip()
        if url.startswith("//"):
            url = "https:" + url
        if not url or url in seen:
            continue
        uri = urlparse(url)
        if uri.scheme not in ("http", "https") or not uri.hostname:
            continue
        seen.add(url)
        out.append({"url": url, "protocol": "hls" if uri.path.lower().endswith(".m3u8") else "flv"})
    return out


class YyProbeAdapter(BaseProbeAdapter):
    id = "yy"
    name = "YY 直播"

    def discover_room(self) -> str:
        url = f"{ORIGIN}/more/page.action?page=1&pageSize=30&biz=other&subBiz=idx&moduleId=-1"
        payload = self.transport.get(url, API_HEADERS).json()
        return first_channel(payload)

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        sequence = int(time.time() * 1000)
        url = (
            f"{STREAM_MANAGER}?uid=0&cid={room_id}&sid={room_id}"
            f"&appid=0&sequence={sequence}&encode=json"
        )
        headers = {
            **API_HEADERS,
            "Content-Type": "text/plain;charset=UTF-8",
            "Referer": f"{ORIGIN}/{room_id}/{room_id}",
        }
        payload = self.transport.post(
            url,
            headers,
            content=json.dumps(stream_body(room_id, room_id, 1, sequence)).encode("utf-8"),
        ).json()
        return [
            PlayCandidate(url=item["url"], headers=dict(MEDIA_HEADERS), protocol=item["protocol"])
            for item in stream_lines(payload)
        ]
