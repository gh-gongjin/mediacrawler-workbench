# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""斗鱼直播适配器（按参照项目的签名播放链路，docs/10 §26）。

签名与解析的纯函数在 ``..signing``；这里只负责异步编排与 ``LiveSiteAdapter``
契约。默认线路常被本机网络层拦，按 ``cdnsWithName`` 逐条重新签表单，
把多条线路交给录制层的游标推进，不把局部拦截当成平台不可用。
"""

from __future__ import annotations

import json
import random
import time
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
from ..douyu_danmaku import stream_douyu_danmaku
from ..errors import ApiChanged, NetworkFailure, SiteError, StreamUnavailable
from ..transport import AsyncTransport, HttpxAsyncTransport

ROOM_DETAIL_API = "https://www.douyu.com/betard/{room_id}"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Referer": signing.DOUYU_ORIGIN + "/",
}


def _json(response: Any) -> Dict[str, Any]:
    payload = json.loads(response.text)
    if not isinstance(payload, dict):
        raise ApiChanged("douyu: 响应不是对象（接口改版）")
    return payload


class DouyuSite:
    id = "douyu"
    name = "斗鱼"

    def __init__(
        self,
        transport: Optional[AsyncTransport] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self._transport = transport
        self._rng = rng or random.Random()
        self._categories_cache: List[Dict[str, str]] = []

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        response = await self.transport.get(
            ROOM_DETAIL_API.format(room_id=room_id), headers=_HEADERS
        )
        if response.status_code >= 400:
            return LiveRoomDetail(
                platform=self.id, room_id=room_id, status=STATUS_UNKNOWN,
                reason=f"betard HTTP {response.status_code}，证据不足不下结论",
            )
        room = (_json(response).get("room") or {})
        show_status = room.get("show_status")
        # 只有平台明确给 1/2 才下结论，其余一律 unknown
        if show_status in (1, "1"):
            status = STATUS_LIVE
        elif show_status in (2, "2"):
            status = STATUS_OFFLINE
        else:
            status = STATUS_UNKNOWN
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=status,
            title=str(room.get("room_name") or ""),
            anchor_name=str(room.get("nickname") or ""),
            reason="" if status != STATUS_UNKNOWN else "betard 未给明确开播态",
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        did = signing.generate_device_id(self._rng)
        headers = {
            **_HEADERS,
            "Cookie": f"dy_did={did}; acf_did={did}",
        }
        descriptor_response = await self.transport.get(
            f"{signing.DOUYU_ENCRYPTION_API}?{urlencode({'did': did})}", headers=headers
        )
        if descriptor_response.status_code >= 400:
            raise NetworkFailure(f"douyu getEncryption HTTP {descriptor_response.status_code}")
        descriptor = signing.parse_descriptor(_json(descriptor_response))
        play_headers = {
            **headers,
            "Referer": f"{signing.DOUYU_ORIGIN}/{room_id}",
            "Origin": signing.DOUYU_ORIGIN,
        }

        async def request(cdn: str) -> Dict[str, Any]:
            response = await self.transport.post(
                signing.DOUYU_PLAY_API.format(room_id=room_id),
                headers=play_headers,
                data=signing.signed_form(
                    descriptor, room_id=room_id, tt=int(time.time()), did=did, cdn=cdn
                ),
            )
            if response.status_code >= 400:
                raise ApiChanged(f"douyu getH5PlayV1 HTTP {response.status_code}")
            return _json(response)

        first = await request("")
        raw_lines = signing.douyu_play_lines(first)
        seen = {item["url"] for item in raw_lines}
        for cdn in signing.cdn_choices(first):
            # 单条线路的控制面请求失败只代表这条线路不可用；不能让它把
            # 默认线路已经拿到的地址一起作废（真机上默认 CDN 反而常握手失败）。
            try:
                payload = await request(cdn)
            except (SiteError, ValueError):
                continue
            for item in signing.douyu_play_lines(payload):
                if item["url"] not in seen:
                    seen.add(item["url"])
                    raw_lines.append(item)
        if not raw_lines:
            raise StreamUnavailable("douyu: 所有 CDN 线路都没解析出播放地址")
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=[
                LiveLine(
                    url=item["url"],
                    protocol=item["protocol"],
                    headers=item["headers"],
                )
                for item in raw_lines
            ],
            # 斗鱼签名表单不带清晰度档位，请求值不能冒充服务端实给档位
            applied_quality_id="",
            quality_unconfirmed=bool(quality_id),
        )

    async def search_rooms(self, keyword: str) -> List[Dict[str, Any]]:
        """按主播昵称模糊搜直播间（``searchShow``）。

        解析全在 ``signing.parse_douyu_search`` 这个纯函数里，单测不联网；
        ``error`` 非 0 一律抛出去，不把接口异常说成「没搜到」。
        """
        query = str(keyword or "").strip()
        if not query:
            return []
        url = (
            f"{signing.DOUYU_SEARCH_SHOW_API}?"
            f"{urlencode(signing.douyu_search_params(query))}"
        )
        response = await self.transport.get(url, headers=signing.douyu_search_headers())
        if response.status_code >= 500:
            raise NetworkFailure(f"douyu search HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"douyu search HTTP {response.status_code}")
        payload = _json(response)
        if payload.get("error") not in (0, "0", None):
            raise ApiChanged(f"douyu searchShow error={payload.get('error')}")
        return signing.parse_douyu_search(payload, query)

    def get_danmaku(self, room_id: str, stop_event: Any = None) -> Any:
        """返回斗鱼弹幕服的实时弹幕异步迭代器（满足 DanmakuProvider）。"""
        return stream_douyu_danmaku(room_id, stop_event=stop_event)

    async def get_categories(self) -> List[Dict[str, str]]:
        """获取斗鱼一级分区分类列表（满足 CategoryProvider 协议）。"""
        if self._categories_cache:
            return list(self._categories_cache)
        response = await self.transport.get("https://m.douyu.com/api/cate/list", headers=_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"douyu categories HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"douyu categories HTTP {response.status_code}")
        payload = _json(response)
        items = (payload.get("data") or {}).get("cate1Info") or []
        result = [
            {"id": str(item.get("cate1Id")), "name": str(item.get("cate1Name") or "").strip()}
            for item in items
            if isinstance(item, dict) and item.get("cate1Id") and item.get("cate1Name")
        ]
        self._categories_cache = result
        return list(result)

    async def get_recommend_rooms(self, page: int = 1, category_id: str = "") -> List[Dict[str, Any]]:
        """获取斗鱼热门直播间列表，支持按一级分类筛选。"""
        cat = str(category_id or "").strip()
        cate_path = f"1_{cat}" if cat.isdigit() else "0_0"
        url = f"https://www.douyu.com/gapi/rkc/directory/mixList/{cate_path}/{max(1, int(page))}"
        response = await self.transport.get(url, headers=_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"douyu recommend HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"douyu recommend HTTP {response.status_code}")
        payload = _json(response)
        items = (payload.get("data") or {}).get("rl") or []
        result: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("rid") or "").strip()
            if not rid:
                continue
            result.append(
                {
                    "platform": self.id,
                    "room_id": rid,
                    "anchor_name": str(item.get("nn") or "").strip(),
                    "title": str(item.get("rn") or "").strip(),
                    "cover": str(item.get("rs1") or "").strip(),
                    "online": int(item.get("ol") or 0),
                    "area": str(item.get("c2name") or "").strip(),
                }
            )
        return result
