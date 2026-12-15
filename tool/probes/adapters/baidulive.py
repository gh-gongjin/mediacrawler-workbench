# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""百度直播探针适配器（B 批，docs/10 §28）。

PC feed（带 md5 签名表单）发现在播房间 → 房间命令 371 确认在播并取
``video.live_flv_url`` / ``live_hls_url``。运行时那份在
``live_sites/sites/baidulive.py``，两层纯函数各自独立，常量由依赖守卫比对。
"""

from __future__ import annotations

import hashlib
import json
import random
import string
import time
from typing import Any, Dict, List
from urllib.parse import urlencode, urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate, USER_AGENT

ORIGIN = "https://live.baidu.com"
FEED_URL = "https://tiebac.baidu.com/livefeed/feed"
ROOM_HOST = "mbd.baidu.com"
ROOM_PATH = "/searchbox"
FEED_SECRET = "CtmXzYPtdE58nCCcvqM0ectyqW3N5rfY"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
DID_ALPHABET = string.ascii_lowercase + string.digits

HEADERS = {
    **DEFAULT_HEADERS,
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Origin": ORIGIN,
    "Referer": ORIGIN + "/",
}
FEED_HEADERS = {**HEADERS, "Content-Type": "application/x-www-form-urlencoded"}
MEDIA_HEADERS = {"Referer": ORIGIN + "/", "Origin": ORIGIN}


def device_id() -> str:
    return "".join(random.choice(DID_ALPHABET) for _ in range(16))


def feed_sign(fields: Dict[str, str]) -> str:
    canonical = "&".join(f"{key}={fields[key]}" for key in sorted(fields) if key != "sign")
    return hashlib.md5(f"{canonical}&{FEED_SECRET}".encode("utf-8")).hexdigest()


def feed_form(uid: str, millis: int) -> Dict[str, str]:
    form = {
        "appname": "pclive",
        "sid": "",
        "ua": "320_480_pc_1.0_0",
        "uid": uid,
        "timestamp": str(int(millis) // 1000),
        "source": "pclive",
        "resource": "banner,tab,feed",
        "scene": "pc_channel",
        "session_id": "",
        "refresh_type": "0",
        "refresh_index": "0",
        "tab": "rec",
        "channel_id": "570",
    }
    form["sign"] = feed_sign(form)
    return form


def first_live_room(payload: Dict[str, Any]) -> str:
    data = (payload or {}).get("data")
    feed = (data or {}).get("feed") if isinstance(data, dict) else None
    items = (feed or {}).get("items") if isinstance(feed, dict) else None
    if not isinstance(items, list):
        return ""
    for item in items:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("room_id") or "")
        if rid.isdigit() and str(item.get("live_status")) == "1":
            return rid
    return ""


def room_query(room_id: str, uid: str, millis: int) -> Dict[str, str]:
    share_task = json.dumps({"room_id": room_id}, separators=(",", ":"))
    data = json.dumps(
        {
            "data": {"room_id": room_id, "device_id": uid, "source_type": 0},
            "replay_slice": 0,
            "nid": "",
            "schemeParams": {
                "src_pre": "pc",
                "src_suf": "other",
                "bd_vid": "",
                "share_uid": "",
                "share_cuk": "",
                "share_ecid": "",
                "zb_tag": "",
                "shareTaskInfo": share_task,
                "share_from": "",
                "ext_params": "",
                "nid": "",
            },
        },
        separators=(",", ":"),
    )
    return {
        "cmd": "371",
        "action": "star",
        "service": "bdbox",
        "osname": "pc",
        "data": data,
        "ua": "360_740_ANDROID_0",
        "bd_vid": "",
        "uid": uid,
        "_": str(int(millis)),
    }


def command_371(payload: Dict[str, Any]) -> Dict[str, Any]:
    data = (payload or {}).get("data")
    command = (data or {}).get("371") if isinstance(data, dict) else None
    return command if isinstance(command, dict) else {}


def room_is_live(command: Dict[str, Any]) -> bool:
    if str(command.get("is_forbidden_url") or "0") not in ("0", ""):
        return False
    if str(command.get("ban_status") or "0") not in ("0", ""):
        return False
    return str(command.get("status")) == "0"


def play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    video = command_371(payload).get("video")
    if not isinstance(video, dict):
        return []
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for key in ("live_flv_url", "live_flv_url_origin", "live_hls_url", "live_hls_url_origin"):
        url = str(video.get(key) or "").strip()
        if not url or url in seen:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        seen.add(url)
        lines.append({
            "url": url,
            "protocol": "hls" if parsed.path.lower().endswith(".m3u8") else "flv",
            "quality": "",
        })
    return lines


class BaiduLiveProbeAdapter(BaseProbeAdapter):
    id = "baidulive"
    name = "百度直播"

    def discover_room(self) -> str:
        uid = device_id()
        self._uid = uid
        form = feed_form(uid, int(time.time() * 1000))
        payload = self.transport.post(FEED_URL, FEED_HEADERS, data=form).json()
        return first_live_room(payload)

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        uid = getattr(self, "_uid", "") or device_id()
        query = room_query(room_id, uid, int(time.time() * 1000))
        payload = self.transport.get(f"https://{ROOM_HOST}{ROOM_PATH}?{urlencode(query)}", HEADERS).json()
        return [
            PlayCandidate(
                url=item["url"],
                headers=dict(MEDIA_HEADERS),
                protocol=item["protocol"],
                quality=item["quality"],
            )
            for item in play_lines(payload)
        ]
