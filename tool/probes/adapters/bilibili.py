# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""哔哩哔哩 A 批探针（真实匿名取流）。

实测链路（2026-11-10）：``getRoomPlayInfo`` -> ``stream[].format[].codec[]``
的 ``base_url`` **自带 ``?``**，``url_info[].host`` 只有域名，``extra`` 是查询串；
正确拼法是 ``host + "/" + base_url + extra``，不能额外补 ``?``（实测补了会 404）。
"""

from __future__ import annotations

from typing import Any, Dict, List

from .base import DEFAULT_HEADERS, BaseProbeAdapter, PlayCandidate

ROOM_API = (
    "https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo"
    "?room_id={room_id}&protocol=0,1&format=0,1,2&codec=0,1&qn=0&platform=web&ptype=8"
)
RECOMMEND_API = (
    "https://api.live.bilibili.com/room/v1/room/get_user_recommend"
    "?platform=web&parent_area_id=1&area_id=0&page=1"
)
REFERER = "https://live.bilibili.com/"


def parse_play_info(payload: Dict[str, Any]) -> List[PlayCandidate]:
    """纯函数：把 playurl 结构摊成线路列表，可离线断言。"""
    playurl = (((payload or {}).get("data") or {}).get("playurl_info") or {}).get("playurl") or {}
    lines: List[PlayCandidate] = []
    for stream in playurl.get("stream") or []:
        protocol = "hls" if "hls" in (stream.get("protocol_name") or "") else "flv"
        for fmt in stream.get("format") or []:
            for codec in fmt.get("codec") or []:
                base_url = codec.get("base_url") or ""
                for info in codec.get("url_info") or []:
                    host = (info.get("host") or "").rstrip("/")
                    extra = info.get("extra") or ""
                    if not host or not base_url:
                        continue
                    # base_url 尾部已有 '?' 时不能再补，否则 CDN 返回 404
                    sep = "" if ("?" in base_url or extra.startswith("?")) else "?"
                    url = f"{host}/{base_url.lstrip('/')}{sep}{extra}"
                    lines.append(
                        PlayCandidate(
                            url=url,
                            headers={"Referer": REFERER},
                            protocol=protocol,
                            quality=str(codec.get("current_qn") or ""),
                        )
                    )
    return lines


class BilibiliProbeAdapter(BaseProbeAdapter):
    id = "bilibili"
    name = "哔哩哔哩"

    def discover_room(self) -> str:
        response = self.transport.get(RECOMMEND_API, {**DEFAULT_HEADERS, "Referer": REFERER})
        data = response.json().get("data") or []
        for item in data if isinstance(data, list) else []:
            for key in ("roomid", "room_id", "id"):
                value = item.get(key) if isinstance(item, dict) else None
                if value:
                    return str(value)
        return ""

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        response = self.transport.get(
            ROOM_API.format(room_id=room_id),
            {**DEFAULT_HEADERS, "Referer": REFERER},
        )
        return parse_play_info(response.json())
