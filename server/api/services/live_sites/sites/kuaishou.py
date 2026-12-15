# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""快手直播适配器（docs/10 §3.4 A 批）。

真实形态（2026-11-10 只读核验）：

- 房间页 ``https://live.kuaishou.com/u/<room_id>`` 的 SSR HTML 里内嵌 ``playUrls``，
  线路形如 ``.../xxx.flv``；``/`` 被写成 ``\\u002F``，不还原一条线路都解析不到。
- 作者名取页面里的 ``userName``；取不到就留空由素材层回落，**不编造**。
- 页面没有 ``playUrls`` 时可能是未开播，也可能是风控，**一律返回 unknown**，
  绝不据此写 offline（§14-11）。

解析全是纯函数，``transport`` 注入；单测不联网。
"""

from __future__ import annotations

import html as html_module
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from ..base import (
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    PROTOCOL_FLV,
    PROTOCOL_HLS,
    STATUS_LIVE,
    STATUS_UNKNOWN,
    pick_headers,
)
from ..errors import ApiChanged, NetworkFailure, StreamUnavailable
from ..transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport

PAGE_URL = "https://live.kuaishou.com/u/{room_id}"

_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Referer": "https://live.kuaishou.com/",
}

_URL_RE = re.compile(r'"url"\s*:\s*"([^"]+)"')
# 主播必须取 ``playList`` 里的 ``author`` 对象。页面别处的 ``userName`` 是
# ``liveroom.noticeList[].userName``（系统公告，值恒为「快手平台帐号」），
# 拿它当主播名会把素材作者写错，且与 creator_hash 指向的真实主播对不上。
_PLAYLIST_KEY = '"playList"'
_META_WINDOW = 40000
_AUTHOR_RE = re.compile(
    r'"author"\s*:\s*\{\s*"id"\s*:\s*"([^"]{1,64})"\s*,\s*"name"\s*:\s*"([^"]{0,80})"'
)
_CAPTION_RE = re.compile(r'"caption"\s*:\s*"([^"]{1,80})"')


def unescape_slashes(text: str) -> str:
    """还原 ``\\u002F`` / ``\\/``；快手首页与房间页都会把 ``/`` 转义。"""
    return (text or "").replace("\\u002F", "/").replace("\\u002f", "/").replace("\\/", "/")


def parse_play_urls(page: str) -> List[str]:
    """从页面里取出 http(s) 的 flv/m3u8 线路，去重保序。"""
    text = unescape_slashes(page)
    if "playUrls" not in text:
        return []
    lines: List[str] = []
    seen: set[str] = set()
    for match in _URL_RE.finditer(text):
        url = html_module.unescape(match.group(1))
        if not url.startswith(("http://", "https://")):
            continue
        path = urlsplit(url).path.lower()
        if not path.endswith((".flv", ".m3u8")):
            continue
        if url in seen:
            continue
        seen.add(url)
        lines.append(url)
    return lines


def _room_window(text: str) -> str:
    """把解析范围收进 ``playList`` 段，避免命中页面别处的同名键。"""
    index = text.find(_PLAYLIST_KEY)
    if index < 0:
        return text
    return text[index : index + _META_WINDOW]


def parse_room_meta(page: str, room_id: str) -> Dict[str, str]:
    """作者 id / 作者名 / 标题；取不到的字段留空，**不用系统公告冒名**。"""
    text = unescape_slashes(page)
    window = _room_window(text)
    author = _AUTHOR_RE.search(window)
    caption = _CAPTION_RE.search(window) or _CAPTION_RE.search(text)
    return {
        "room_id": room_id,
        "anchor_id": author.group(1) if author else "",
        "anchor_name": author.group(2) if author else "",
        "title": caption.group(1) if caption else "",
    }


def build_play_info(page: str, room_id: str) -> LivePlayInfo:
    """页面 → ``LivePlayInfo``；没有线路抛 ``StreamUnavailable``（不写 offline）。"""
    urls = parse_play_urls(page)
    if not urls:
        raise StreamUnavailable("快手房间页未下发 playUrls（可能未开播或风控）")
    meta = parse_room_meta(page, room_id)
    lines: List[LiveLine] = []
    for url in urls:
        protocol = PROTOCOL_HLS if urlsplit(url).path.lower().endswith(".m3u8") else PROTOCOL_FLV
        lines.append(
            LiveLine(
                url=url,
                protocol=protocol,
                quality_id="",
                quality_label="",
                headers=pick_headers(_HEADERS),
            )
        )
    return LivePlayInfo(
        platform="kuaishou",
        room_id=room_id,
        lines=lines,
        qualities=[],
        headers=pick_headers(_HEADERS),
        applied_quality_id="",
        quality_unconfirmed=False,
    )


class KuaishouSite:
    id = "kuaishou"
    name = "快手"

    def __init__(self, transport: Optional[AsyncTransport] = None, now: Any = None) -> None:
        self._transport = transport
        self._now = now

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _fetch_page(self, room_id: str) -> str:
        response = await self.transport.get(
            PAGE_URL.format(room_id=room_id), headers=pick_headers(_HEADERS)
        )
        if response.status_code >= 500:
            raise NetworkFailure(f"kuaishou HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"kuaishou HTTP {response.status_code}")
        return response.text

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        page = await self._fetch_page(room_id)
        meta = parse_room_meta(page, room_id)
        live = bool(parse_play_urls(page))
        return LiveRoomDetail(
            platform="kuaishou",
            room_id=meta["room_id"],
            status=STATUS_LIVE if live else STATUS_UNKNOWN,
            title=meta["title"],
            anchor_id=meta["anchor_id"],
            anchor_name=meta["anchor_name"],
            reason="" if live else "页面未下发 playUrls（未开播或风控，证据不足不下结论）",
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        return build_play_info(await self._fetch_page(room_id), room_id)
