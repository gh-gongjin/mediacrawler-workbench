# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""酷狗直播探针适配器（B 批，docs/10 §28）。

推荐列表发现在播房间 → ``getEnterRoomInfo`` 确认 roomId 归属 →
``streamaddr`` 取 ``lines[].streamProfiles[].httpsFlv`` / ``httpsHls``。
运行时那份在 ``live_sites/sites/kugoulive.py``，两层纯函数各自独立，
常量由依赖守卫比对。
"""

from __future__ import annotations

import time
from typing import Any, Dict, List
from urllib.parse import urlencode, urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate, USER_AGENT

ORIGIN = "https://fanxing.kugou.com"
API_HOST = "fx1.service.kugou.com"
ROOM_HOST = "service2.fanxing.kugou.com"
LIST_PATH = "/mfanxing-home/h5/cdn/room/index/list"
ROOM_INFO_PATH = "/roomcen/room/web/cdn/getEnterRoomInfo"
STREAM_PATH = "/video/pc/live/pull/mutiline/streamaddr"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

HEADERS = {
    **DEFAULT_HEADERS,
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Origin": ORIGIN,
    "Referer": ORIGIN + "/",
}
MEDIA_HEADERS = {"Referer": ORIGIN + "/", "Origin": ORIGIN}


def list_params(page: int = 1) -> Dict[str, str]:
    return {
        "pid": "0",
        "kugouId": "0",
        "doubleLiveFirst": "1",
        "sysVersion": "0",
        "platform": "7",
        "device": "PureLive-Web",
        "channel": "0",
        "version": "99999",
        "longitude": "0",
        "latitude": "0",
        "appid": "1010",
        "liveTypeFilter": "0",
        "isNew": "0",
        "entranceType": "0",
        "uiMode": "0",
        "page": str(page),
    }


def stream_params(room_id: str, millis: int) -> Dict[str, str]:
    return {
        "std_rid": str(room_id),
        "std_plat": "7",
        "std_kid": "0",
        "streamType": "1-2-4-5-8",
        "ua": "fx-flash",
        "targetLiveTypes": "1-5-6",
        "version": "1000",
        "supportEncryptMode": "1",
        "appid": "1010",
        "_": str(int(millis)),
    }


def first_room(payload: Dict[str, Any]) -> str:
    data = (payload or {}).get("data")
    rows = (data or {}).get("list") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return ""
    for row in rows:
        if isinstance(row, dict) and str(row.get("roomId") or "").isdigit():
            return str(row["roomId"])
    return ""


def room_is_live(payload: Dict[str, Any]) -> bool:
    data = (payload or {}).get("data")
    if not isinstance(data, dict):
        return False
    info = data.get("normalRoomInfo")
    info = info if isinstance(info, dict) else {}
    live_type = data.get("liveType", info.get("liveType"))
    session = str(data.get("liveSessionId") or info.get("liveSessionId") or "")
    return str(live_type) != "-1" and bool(session)


def play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    root = payload or {}
    data = root.get("data")
    if not isinstance(data, dict) or str(data.get("status")) != "1":
        return []
    lines = data.get("lines")
    if not isinstance(lines, list):
        return []
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for flv_only in (True, False):
        for line in lines:
            if not isinstance(line, dict):
                continue
            for profile in line.get("streamProfiles") or []:
                if not isinstance(profile, dict):
                    continue
                key = "httpsFlv" if flv_only else "httpsHls"
                for url in profile.get(key) or []:
                    url = str(url or "").strip()
                    if not url or url in seen:
                        continue
                    parsed = urlparse(url)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname:
                        continue
                    seen.add(url)
                    out.append({
                        "url": url,
                        "protocol": "flv" if flv_only else "hls",
                        "quality": str(profile.get("rate") or ""),
                    })
    return out


class KugouLiveProbeAdapter(BaseProbeAdapter):
    id = "kugoulive"
    name = "酷狗直播"

    def discover_room(self) -> str:
        url = f"https://{API_HOST}{LIST_PATH}?{urlencode(list_params(1))}"
        rid = first_room(self.transport.get(url, HEADERS).json())
        if not rid:
            return ""
        # 列表里的房间未必真在播，取房间信息再确认一次，避免拿离线房间去探。
        info = self.transport.get(
            f"https://{ROOM_HOST}{ROOM_INFO_PATH}?{urlencode({'roomId': rid})}",
            HEADERS,
        ).json()
        return rid if room_is_live(info) else ""

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        params = stream_params(room_id, int(time.time() * 1000))
        url = f"https://{API_HOST}{STREAM_PATH}?{urlencode(params)}"
        payload = self.transport.get(url, HEADERS).json()
        return [
            PlayCandidate(
                url=item["url"],
                headers=dict(MEDIA_HEADERS),
                protocol=item["protocol"],
                quality=item["quality"],
            )
            for item in play_lines(payload)
        ]
