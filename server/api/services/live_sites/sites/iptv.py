# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""自定义 & IPTV 直播适配器：支持直接输入 HLS/FLV 流地址及解析 M3U 频道列表。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from ..base import (
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    PROTOCOL_FLV,
    PROTOCOL_HLS,
    STATUS_LIVE,
    STATUS_UNKNOWN,
)
from ..errors import StreamUnavailable
from ..transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport

_EXTINF_RE = re.compile(r"^#EXTINF:[^,]*,(.*)$")
_ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')


def parse_m3u(content: str) -> List[Dict[str, str]]:
    """解析标准 #EXTM3U / #EXTINF 频道清单为 [{name, group, url}]。"""
    channels: List[Dict[str, str]] = []
    pending_name = ""
    pending_group = ""
    for raw in (content or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            match = _EXTINF_RE.match(line)
            pending_name = match.group(1).strip() if match else ""
            attrs = dict(_ATTR_RE.findall(line))
            pending_group = (attrs.get("group-title") or "").strip()
            if not pending_name and attrs.get("tvg-name"):
                pending_name = attrs["tvg-name"].strip()
            continue
        if line.startswith("#"):
            continue
        if line.startswith(("http://", "https://")):
            name = pending_name or urlparse(line).netloc or "IPTV 频道"
            channels.append(
                {
                    "name": name[:80],
                    "group": pending_group[:40],
                    "url": line,
                }
            )
            pending_name = ""
            pending_group = ""
    return channels


def _infer_protocol(url: str) -> str:
    path = urlparse(url).path.lower()
    if path.endswith(".flv") or ".flv?" in url.lower():
        return PROTOCOL_FLV
    return PROTOCOL_HLS


class IptvSite:
    id = "iptv"
    name = "自定义 & IPTV"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport: AsyncTransport = transport or HttpxAsyncTransport()

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        url = (room_id or "").strip()
        if not url.startswith(("http://", "https://")):
            raise StreamUnavailable("IPTV 频道地址必须以 http:// 或 https:// 开头")
        title = urlparse(url).netloc or "自定义流"
        status = STATUS_UNKNOWN
        try:
            resp = await self._transport.get(
                url,
                headers={"User-Agent": DEFAULT_UA},
                timeout=8.0,
            )
            if 200 <= resp.status_code < 400:
                status = STATUS_LIVE
        except Exception:  # noqa: BLE001
            status = STATUS_UNKNOWN
        return LiveRoomDetail(
            platform=self.id,
            room_id=url,
            status=status,
            title=title,
            anchor_name=title,
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        url = (room_id or "").strip()
        if not url.startswith(("http://", "https://")):
            raise StreamUnavailable("IPTV 频道地址必须以 http:// 或 https:// 开头")
        proto = _infer_protocol(url)
        line = LiveLine(
            url=url,
            protocol=proto,
            quality_id="0",
            quality_label="原画",
            headers={"User-Agent": DEFAULT_UA},
        )
        return LivePlayInfo(
            platform=self.id,
            room_id=url,
            lines=[line],
            qualities=[{"id": "0", "label": "原画"}],
            headers={"User-Agent": DEFAULT_UA},
            applied_quality_id="0",
            quality_unconfirmed=False,
        )
