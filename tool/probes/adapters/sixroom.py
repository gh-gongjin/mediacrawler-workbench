# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""六间房探针适配器（B 批，docs/10 §28）。

移动端列表发现在播卡片 → ``inroom`` 表单 POST（``ruid`` = 主播 uid）→
``liveinfo.content[<lane>].flvtitle`` 取 ``wlive.6rooms.com/httpflv/<flvTitle>.flv``。
运行时那份在 ``live_sites/sites/sixroom.py``，两层纯函数各自独立。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List
from urllib.parse import urlencode

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate

ORIGIN = "https://v.6.cn"
LIST_PATH = "/coop/mobile/index.php"
INROOM_PATH = "/coop/mobile/index.php?padapi=coop-mobile-inroom.php"
MEDIA_BASE = "https://wlive.6rooms.com/httpflv"
UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)

HEADERS = {
    **DEFAULT_HEADERS,
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Referer": ORIGIN + "/",
}
FORM_HEADERS = {**HEADERS, "Content-Type": "application/x-www-form-urlencoded"}
MEDIA_HEADERS = {"Referer": ORIGIN + "/"}


def list_params(page: int = 1, size: int = 20) -> Dict[str, str]:
    return {
        "padapi": "coop-mobile-getlivelistnew.php",
        "av": "3.1",
        "encpass": "",
        "logiuid": "",
        "isnew": "1",
        "size": str(size),
        "p": str(page),
        "type": "u0",
    }


def inroom_form(user_id: str) -> Dict[str, str]:
    return {
        "av": "3.1",
        "encpass": "",
        "logiuid": "",
        "project": "v6iphone",
        "rate": "1",
        "rid": "",
        "ruid": str(user_id),
    }


def first_card(payload: Dict[str, Any]) -> Dict[str, str]:
    content = (payload or {}).get("content")
    if not isinstance(content, dict):
        return {}
    for value in content.values():
        if not isinstance(value, list):
            continue
        for card in value:
            if not isinstance(card, dict):
                continue
            rid = str(card.get("rid") or "")
            uid = str(card.get("uid") or "")
            if rid.isdigit() and uid.isdigit():
                return {"room_id": rid, "user_id": uid}
    return {}


def play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    content = (payload or {}).get("content")
    live = (content or {}).get("liveinfo") if isinstance(content, dict) else None
    if not isinstance(live, dict):
        return []
    live_id = str(live.get("id") or "")
    if not live_id.isdigit():
        return []
    # liveinfo 没有 uid（uid 在各条线路里）：只钉 v<uid>-<本场 liveId> 的形态
    pattern = re.compile(rf"^v\d+-{re.escape(live_id)}(?:-many)?$")
    lanes = live.get("content")
    titles: List[str] = []
    if isinstance(lanes, dict):
        for lane in lanes.values():
            if not isinstance(lane, dict):
                continue
            for key in ("flvtitle", "flvTitleForPC", "flvTitleForMobile"):
                value = str(lane.get(key) or "")
                if value and value not in titles:
                    titles.append(value)
            info = lane.get("streamInfo")
            if isinstance(info, dict):
                titles.extend(k for k in info if isinstance(k, str) and k not in titles)
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for title in titles:
        if not pattern.match(title):
            continue
        url = f"{MEDIA_BASE}/{title}.flv"
        if url in seen:
            continue
        seen.add(url)
        out.append({"url": url, "protocol": "flv", "quality": ""})
    return out


class SixRoomProbeAdapter(BaseProbeAdapter):
    id = "sixroom"
    name = "六间房"

    def discover_room(self) -> str:
        url = f"{ORIGIN}{LIST_PATH}?{urlencode(list_params())}"
        card = first_card(self.transport.get(url, HEADERS).json())
        if not card:
            return ""
        self._user_id = card["user_id"]
        return card["room_id"]

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        user_id = getattr(self, "_user_id", "")
        if not user_id:
            return []
        try:
            payload = self.transport.post(
                f"{ORIGIN}{INROOM_PATH}", FORM_HEADERS, data=inroom_form(user_id)
            ).json()
        except ValueError:
            return []
        if not isinstance(payload, dict):
            return []
        return [
            PlayCandidate(
                url=item["url"],
                headers=dict(MEDIA_HEADERS),
                protocol=item["protocol"],
                quality=item["quality"],
            )
            for item in play_lines(payload)
        ]
