# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网易 CC 直播适配器（B 批第二家，docs/10 §28）。

链路按参照项目的 ``cc_api.dart`` / ``cc_site.dart`` 独立实现：
``activitylives/anchor/lives`` 拿 channel_id → ``live/channel`` 拿
``status``（1 在播 / 0 关播）→ ``video_play_url`` 拿 ``videourl``。

**拿不到 channel 或 status 时判 ``unknown``**，不猜 ``offline``：
猜错会停掉正在录的会话。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from .. import signing
from ..base import (
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
)
from ..errors import ApiChanged, NetworkFailure, StreamUnavailable
from ..transport import AsyncTransport, HttpxAsyncTransport

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Referer": signing.CC_ORIGIN + "/",
}


def _payload(response: Any) -> Dict[str, Any]:
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"cc 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged("cc 返回结构不是对象")
    return data


class CcSite:
    id = "cc"
    name = "网易 CC"

    def __init__(self, transport: Optional[AsyncTransport] = None) -> None:
        self._transport = transport
        self._categories_cache: List[Dict[str, str]] = []

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _get(self, url: str) -> Dict[str, Any]:
        response = await self.transport.get(url, headers=_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"cc HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"cc HTTP {response.status_code}")
        return _payload(response)

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        anchor = signing.parse_cc_anchor(
            await self._get(
                f"{signing.CC_ANCHOR_LIVES_API}?{urlencode({'anchor_ccid': room_id})}"
            ),
            room_id,
        )
        if not anchor:
            return LiveRoomDetail(
                platform=self.id,
                room_id=room_id,
                status=STATUS_UNKNOWN,
                reason="anchor/lives 未给出 channel_id，证据不足",
            )
        channel = signing.parse_cc_channel(
            await self._get(
                f"{signing.CC_CHANNEL_API}?{urlencode({'channelids': anchor['channel_id']})}"
            ),
            room_id,
        )
        status = channel.get("status") or ""
        if status == "live":
            state = STATUS_LIVE
        elif status == "offline":
            state = STATUS_OFFLINE
        else:
            state = STATUS_UNKNOWN
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=state,
            title=str(channel.get("title") or ""),
            anchor_id=str(channel.get("anchor_id") or anchor.get("anchor_id") or ""),
            anchor_name=str(channel.get("anchor_name") or anchor.get("nickname") or ""),
            live_started_at=float(channel.get("live_started_at") or 0.0),
            reason=str(channel.get("reason") or ""),
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        query = urlencode({
            "src": "webcc_h5",
            "vbrmode": "1",
            "use_new_vbrmap": "1",
            "secure": "1",
        })
        payload = await self._get(
            f"{signing.CC_PLAY_API}/{room_id}?{query}"
        )
        raw_lines: List[Dict[str, Any]] = signing.cc_play_lines(payload)
        if not raw_lines:
            raise StreamUnavailable("cc: video_play_url 未给出线路")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        # ``vbrname_sel`` 是服务端实际选中的档位（原样回显）；请求的档位与它
        # 不一致就标「未确认」，不拿请求值冒充实给档位。
        applied = str(payload.get("vbrname_sel") or "")
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            applied_quality_id=applied,
            quality_unconfirmed=bool(quality_id) and applied != quality_id,
        )

    async def get_categories(self) -> List[Dict[str, str]]:
        """获取网易 CC 游戏分类列表（满足 CategoryProvider 协议）。"""
        if self._categories_cache:
            return list(self._categories_cache)
        try:
            payload = await self._get("https://api.cc.163.com/v1/wapcc/gamecategory?catetype=1")
            items = (
                (payload.get("data") or {}).get("category_info", {}).get("game_list") or []
            )
            result = [
                {"id": str(item.get("gametype")), "name": str(item.get("name") or "").strip()}
                for item in items
                if isinstance(item, dict) and item.get("gametype") is not None and item.get("name")
            ][:20]
            self._categories_cache = result
            return list(result)
        except Exception:
            return []

    async def get_recommend_rooms(self, page: int = 1, category_id: str = "") -> List[Dict[str, Any]]:
        """获取网易 CC 当前热门直播间列表（满足 RecommendProvider 协议）。"""
        size = 20
        start = (max(1, int(page)) - 1) * size
        params: Dict[str, Any] = {"format": "json", "start": start, "size": size}
        cat = str(category_id or "").strip()
        if cat:
            params["gametype"] = cat
        url = f"{signing.CC_CATEGORY_LIVE_API}?{urlencode(params)}"
        payload = await self._get(url)
        items = payload.get("lives") or []
        result: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("ccid") or item.get("cuteid") or "").strip()
            if not rid:
                continue
            try:
                online = int(item.get("visitor") or item.get("hot_score") or 0)
            except (TypeError, ValueError):
                online = 0
            result.append(
                {
                    "platform": self.id,
                    "room_id": rid,
                    "anchor_name": str(item.get("nickname") or "").strip(),
                    "title": str(item.get("title") or "").strip(),
                    "cover": str(item.get("cover") or item.get("poster") or "").strip(),
                    "online": online,
                    "area": str(item.get("gamename") or "").strip(),
                }
            )
        return result
