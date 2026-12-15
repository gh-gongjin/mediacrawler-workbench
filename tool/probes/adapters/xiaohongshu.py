# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""小红书直播探针适配器（B 批，docs/10 §30）。

小红书没有公开目录：一个房间就是一页 ``GET /livestream/<room_id>``。探针先读
种子房间页，不在播就顺着页面里的 ``nextRoomInfo`` 往下走（这是**发现**在播房间
用的，不是房间数据来源——房间数据只认这一页自己的 ``roomInfo``）。
运行时那份在 ``live_sites/sites/xiaohongshu.py``。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List
from urllib.parse import quote, urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate

ORIGIN = "https://www.xiaohongshu.com"
ROOM_PATH = "/livestream/"
UA = (
    "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 "
    "Chrome/87.0.4280.141 Mobile Safari/537.36"
)
# 顺序要紧：``**DEFAULT_HEADERS`` 里带桌面 Chrome UA，放在后面会把移动 UA 覆盖掉，
# 桌面页的 hydration 是 ``pageStatus: pending``（数据留到客户端再取），解析不出东西。
HEADERS = {**DEFAULT_HEADERS, "Referer": ORIGIN + "/", "User-Agent": UA}
MEDIA_HEADERS: Dict[str, str] = {"Referer": ORIGIN + "/", "User-Agent": UA}
MEDIA_HOST_SUFFIX = ".xhscdn.com"
STATE_MARKER = "window.__INITIAL_STATE__="
# 种子房间：只用来「找到一场在播」的入口；房间号会轮换，链路不依赖它。
SEED_ROOMS = ("570235147191998259",)
MAX_HOPS = 5
_ROOM_ID = re.compile(r"^[1-9][0-9]{0,19}$")


def _object_text(source: str, start: int) -> str:
    depth = 0
    quoted = escaped = False
    for offset in range(start, len(source)):
        char = source[offset]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : offset + 1]
    return ""


def _strip_undefined(source: str) -> str:
    out: List[str] = []
    quoted = escaped = False
    index = 0
    while index < len(source):
        char = source[index]
        if quoted:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            out.append(char)
        elif source.startswith("undefined", index):
            out.append("null")
            index += len("undefined") - 1
        else:
            out.append(char)
        index += 1
    return "".join(out)


def live_stream(html: str) -> Dict[str, Any]:
    text = str(html or "")
    index = text.find(STATE_MARKER)
    if index < 0:
        return {}
    rest = text[index + len(STATE_MARKER) :]
    brace = rest.find("{")
    if brace < 0:
        return {}
    payload = _object_text(rest, brace)
    if not payload:
        return {}
    try:
        state = json.loads(_strip_undefined(payload))
    except (TypeError, ValueError):
        return {}
    stream = state.get("liveStream") if isinstance(state, dict) else None
    return stream if isinstance(stream, dict) else {}


def is_live(stream: Dict[str, Any]) -> bool:
    data = (stream or {}).get("roomData")
    info = (data or {}).get("roomInfo") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        return False
    try:
        code = int(info.get("status"))
    except (TypeError, ValueError):
        return False
    return (stream or {}).get("pageStatus") == "success" and code == 2 and (stream or {}).get("liveStatus") == "success"


def next_room(stream: Dict[str, Any]) -> str:
    candidate = (stream or {}).get("nextRoomInfo")
    room = str((candidate or {}).get("roomId") or "").strip() if isinstance(candidate, dict) else ""
    return room if _ROOM_ID.match(room) else ""


def _media(value: Any, room_id: str) -> str:
    text = str(value or "").strip()
    if not text or re.search(r"[\\\s]", text):
        return ""
    uri = urlparse(text)
    if uri.scheme not in ("http", "https") or not uri.hostname:
        return ""
    if not uri.hostname.endswith(MEDIA_HOST_SUFFIX):
        return ""
    if "@" in (uri.netloc or "") or uri.fragment:
        return ""
    return text if uri.path in (f"/live/{room_id}.flv", f"/live/{room_id}.m3u8") else ""


def play_lines(stream: Dict[str, Any], room_id: str) -> List[Dict[str, Any]]:
    data = (stream or {}).get("roomData")
    info = (data or {}).get("roomInfo") if isinstance(data, dict) else None
    config = (info or {}).get("pullConfig") if isinstance(info, dict) else None
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except (TypeError, ValueError):
            return []
    if not isinstance(config, dict):
        return []
    rows: List[tuple] = []
    seen: set = set()
    for codec in ("h264", "h265"):
        group = config.get(codec)
        if not isinstance(group, list):
            continue
        for row in group:
            if not isinstance(row, dict):
                continue
            url = _media(row.get("master_url"), room_id)
            if not url or url in seen:
                continue
            seen.add(url)
            protocol = "hls" if urlparse(url).path.endswith(".m3u8") else "flv"
            quality = str(row.get("quality_type_name") or row.get("quality_type") or "").strip()
            rows.append(((codec, protocol), {"url": url, "protocol": protocol, "quality": quality}))
    order = {("h264", "flv"): 0, ("h264", "hls"): 1, ("h265", "flv"): 2, ("h265", "hls"): 3}
    rows.sort(key=lambda item: order.get(item[0], 9))
    return [item[1] for item in rows]


class XiaohongshuProbeAdapter(BaseProbeAdapter):
    id = "xiaohongshu"
    name = "小红书直播"

    def _page(self, room_id: str) -> Dict[str, Any]:
        url = f"{ORIGIN}{ROOM_PATH}{quote(room_id, safe='')}"
        return live_stream(self.transport.get(url, HEADERS).text)

    def discover_room(self) -> str:
        for seed in SEED_ROOMS:
            room = seed
            for _ in range(MAX_HOPS):
                stream = self._page(room)
                if is_live(stream):
                    return room
                room = next_room(stream)
                if not room:
                    break
        return ""

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        return [
            PlayCandidate(url=item["url"], headers=dict(MEDIA_HEADERS), protocol=item["protocol"], quality=item["quality"])
            for item in play_lines(self._page(room_id), room_id)
        ]
