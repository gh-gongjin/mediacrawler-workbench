# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播分享口令与短链在线解析。"""

from __future__ import annotations

from typing import Dict
from urllib.parse import urljoin

import httpx

from .site_ids import extract_share_url, is_retired_link, parse_share_link

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_DOUYIN_REFLOW_INFO_API = "https://webcast.amemv.com/webcast/room/reflow/info/"
_MAX_REDIRECTS = 5


class ShareLinkError(RuntimeError):
    """分享链接解析失败，携带标准错误码。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


async def _follow_short_link(url: str) -> str:
    current = url
    async with httpx.AsyncClient(
        follow_redirects=False,
        timeout=10.0,
        headers={"User-Agent": _UA},
    ) as client:
        for _ in range(_MAX_REDIRECTS):
            resp = await client.get(current)
            if resp.status_code in (301, 302, 303, 307, 308):
                location = str(resp.headers.get("location") or "").strip()
                if not location:
                    break
                current = urljoin(current, location)
                parsed = parse_share_link(current)
                if parsed.get("platform") or parsed.get("reason") == "douyin_reflow":
                    return current
                continue
            break
    return current


async def _resolve_douyin_reflow(reflow_room_id: str) -> Dict[str, str]:
    async with httpx.AsyncClient(
        timeout=10.0,
        headers={"User-Agent": _UA},
    ) as client:
        resp = await client.get(
            _DOUYIN_REFLOW_INFO_API,
            params={
                "type_id": "0",
                "live_id": "1",
                "room_id": reflow_room_id,
                "app_id": "1128",
            },
        )
        if resp.status_code >= 400:
            raise ShareLinkError("short_link_pending")
        payload = resp.json()
    room = ((payload or {}).get("data") or {}).get("room") or {}
    owner = room.get("owner") if isinstance(room.get("owner"), dict) else {}
    web_rid = str(owner.get("web_rid") or "").strip()
    nickname = str(owner.get("nickname") or "").strip()
    return {
        "platform": "douyin",
        "room_id": web_rid or reflow_room_id,
        "name": nickname,
    }


async def resolve_share_link(raw_url: str) -> Dict[str, str]:
    """从分享口令或短链解析出 ``{platform, room_id, name}``。"""
    target = extract_share_url(raw_url) or (raw_url or "").strip()
    if not target or is_retired_link(target):
        raise ShareLinkError("retired" if is_retired_link(target) else "unsupported_link")

    parsed = parse_share_link(target)
    if parsed.get("platform"):
        return {
            "platform": str(parsed["platform"]),
            "room_id": str(parsed["room_id"]),
            "name": "",
        }

    if parsed.get("reason") == "short_link":
        try:
            final_url = await _follow_short_link(str(parsed.get("resolved_url") or target))
        except httpx.HTTPError as exc:
            raise ShareLinkError("short_link_pending") from exc
        if is_retired_link(final_url):
            raise ShareLinkError("retired")
        parsed = parse_share_link(final_url)
        if parsed.get("platform"):
            return {
                "platform": str(parsed["platform"]),
                "room_id": str(parsed["room_id"]),
                "name": "",
            }

    if parsed.get("reason") == "douyin_reflow":
        reflow_id = str(parsed.get("reflow_room_id") or "").strip()
        if not reflow_id:
            raise ShareLinkError("unsupported_link")
        try:
            return await _resolve_douyin_reflow(reflow_id)
        except httpx.HTTPError as exc:
            raise ShareLinkError("short_link_pending") from exc

    if parsed.get("needs_resolving"):
        raise ShareLinkError("short_link_pending")
    raise ShareLinkError("unsupported_link")
