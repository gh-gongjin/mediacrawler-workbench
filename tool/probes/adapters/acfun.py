# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AcFun 探针适配器（B 批，docs/10 §28）。

链路与运行时 ``live_sites/sites/acfun.py`` 同一口径：
``visitor/login`` 匿名会话 → ``startPlay`` → ``liveAdaptiveManifest`` 线路。
不登录直接打 ``startPlay`` 只回 ``result 11``，看起来像接口坏了。

纯函数与运行时那份各自独立实现（运行时不许 import 探针包），
关键常量由 ``check_live_deps.py`` 比对，防止两层漂移。
"""

from __future__ import annotations

import json
import random
import string
from typing import Any, Dict, List
from urllib.parse import urlencode, urlparse

from .base import BaseProbeAdapter, DEFAULT_HEADERS, PlayCandidate, USER_AGENT

ORIGIN = "https://live.acfun.cn"
VISITOR_API = "https://id.app.acfun.cn/rest/app/visitor/login"
START_PLAY_API = "https://api.kuaishouzt.com/rest/zt/live/web/startPlay"
CHANNEL_API = ORIGIN + "/api/channel/list"

HEADERS = {
    **DEFAULT_HEADERS,
    "User-Agent": USER_AGENT,
    "Origin": ORIGIN,
    "Referer": ORIGIN + "/",
}
MEDIA_HEADERS = {"Referer": ORIGIN + "/", "Origin": ORIGIN}


def device_id(rng: random.Random | None = None) -> str:
    generator = rng or random.Random()
    alphabet = string.ascii_lowercase + string.digits
    return "web_" + "".join(generator.choice(alphabet) for _ in range(16))


def parse_channel_room(payload: Dict[str, Any]) -> str:
    rooms = ((payload or {}).get("channelListData") or {}).get("liveList") or []
    if not isinstance(rooms, list):
        return ""
    for item in rooms:
        if isinstance(item, dict) and str(item.get("authorId") or "").isdigit():
            return str(item["authorId"])
    return ""


def parse_visitor(payload: Dict[str, Any]) -> Dict[str, str]:
    root = payload or {}
    if str(root.get("result")) != "0":
        raise ValueError(f"visitor/login: result {root.get('result')}")
    user_id = str(root.get("userId") or "")
    token = str(root.get("acfun.api.visitor_st") or "")
    if not user_id or not token:
        raise ValueError("visitor/login: 缺少 userId 或 visitor_st")
    return {"user_id": user_id, "token": token}


def parse_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    root = payload or {}
    if str(root.get("result")) != "1":
        return []
    data = root.get("data") if isinstance(root.get("data"), dict) else {}
    play_res = data.get("videoPlayRes")
    if isinstance(play_res, str):
        try:
            play_res = json.loads(play_res)
        except (ValueError, TypeError):
            play_res = None
    manifests = (play_res or {}).get("liveAdaptiveManifest") if isinstance(play_res, dict) else None
    if not isinstance(manifests, list):
        return []
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for manifest in manifests:
        adaptation = (manifest or {}).get("adaptationSet") or {}
        for rep in adaptation.get("representation") or []:
            if not isinstance(rep, dict) or rep.get("hidden") is True:
                continue
            url = str(rep.get("url") or "")
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or url in seen:
                continue
            seen.add(url)
            lines.append({
                "url": url,
                "protocol": "hls" if parsed.path.lower().endswith(".m3u8") else "flv",
                "quality": str(rep.get("qualityType") or rep.get("name") or ""),
            })
    return lines


class AcfunProbeAdapter(BaseProbeAdapter):
    id = "acfun"
    name = "AcFun"

    def __init__(self, transport, now=None, sleep=None, rng: random.Random | None = None) -> None:
        super().__init__(
            transport,
            **({"now": now} if now else {}),
            **({"sleep": sleep} if sleep else {}),
        )
        self.rng = rng or random.Random()
        self._did = ""
        self._session: Dict[str, str] = {}

    def discover_room(self) -> str:
        response = self.transport.get(f"{CHANNEL_API}?{urlencode({'count': 10})}", HEADERS)
        return parse_channel_room(response.json())

    def _visitor(self) -> Dict[str, str]:
        if self._session:
            return self._session
        if not self._did:
            self._did = device_id(self.rng)
        response = self.transport.post(
            VISITOR_API,
            headers={**HEADERS, "Cookie": f"_did={self._did}"},
            data={"sid": "acfun.api.visitor"},
        )
        self._session = parse_visitor(response.json())
        return self._session

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        session = self._visitor()
        query = urlencode({
            "subBiz": "mainApp",
            "kpn": "ACFUN_APP",
            "kpf": "PC_WEB",
            "userId": session["user_id"],
            "did": self._did,
            "acfun.api.visitor_st": session["token"],
        })
        response = self.transport.post(
            f"{START_PLAY_API}?{query}",
            headers=HEADERS,
            data={"authorId": room_id, "pullStreamType": "FLV"},
        )
        return [
            PlayCandidate(
                url=item["url"],
                headers=dict(MEDIA_HEADERS),
                protocol=item["protocol"],
                quality=item["quality"],
            )
            for item in parse_lines(response.json())
        ]
