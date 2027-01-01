# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AcFun 直播适配器（B 批第一家，docs/10 §28）。

链路按参照项目的 ``acfun_api.dart`` / ``acfun_site.dart`` 独立实现：
匿名 ``visitor/login`` 拿 ``acfun.api.visitor_st``，再带会话请求
``startPlay``；不登录时 ``startPlay`` 只回 ``result 11``（网络错误），
看起来像「接口坏了」，实际是缺匿名会话。真机验证见 §28.4。

房间信息走 ``live/info?authorId=``：有 ``liveId`` 即在播。**没有作者名**
判证据不足（``unknown``），绝不猜 ``offline``。
"""

from __future__ import annotations

import json
import random
import time
from typing import Any, Dict, Optional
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
    "Origin": signing.ACFUN_ORIGIN,
    "Referer": signing.ACFUN_ORIGIN + "/",
}
# 匿名会话有效期（参照项目按 5 分钟复用）；过期或被拒就重登一次
_SESSION_TTL = 300.0


def _payload(response: Any) -> Dict[str, Any]:
    # 用 text 而不是 response.json()：注入式 transport 只保证 text 字段，
    # 与 douyu / huya / douyin 三个适配器保持一致。
    try:
        data = json.loads(getattr(response, "text", "") or "")
    except (ValueError, TypeError) as exc:
        raise ApiChanged(f"acfun 返回非 JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise ApiChanged("acfun 返回结构不是对象")
    return data


class AcfunSite:
    id = "acfun"
    name = "AcFun"

    def __init__(
        self,
        transport: Optional[AsyncTransport] = None,
        rng: Optional[random.Random] = None,
        now: Optional[Any] = None,
    ) -> None:
        self._transport = transport
        self._rng = rng or random.Random()
        self._now = now or time.time
        self._device_id = ""
        self._session: Dict[str, Any] = {}
        self._expires_at = 0.0

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    async def _visitor(self, force: bool = False) -> Dict[str, Any]:
        if not force and self._session and self._now() < self._expires_at:
            return self._session
        if not self._device_id:
            self._device_id = signing.acfun_device_id(self._rng)
        response = await self.transport.post(
            signing.ACFUN_VISITOR_API,
            headers={**_HEADERS, "Cookie": f"_did={self._device_id}"},
            data={"sid": "acfun.api.visitor"},
        )
        if response.status_code >= 500:
            raise NetworkFailure(f"acfun visitor HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"acfun visitor HTTP {response.status_code}")
        try:
            parsed = signing.parse_acfun_visitor(_payload(response))
        except ValueError as exc:
            raise ApiChanged(str(exc)) from exc
        self._session = {
            "user_id": parsed["user_id"],
            "token": parsed["token"],
            "device_id": self._device_id,
        }
        self._expires_at = self._now() + _SESSION_TTL
        return self._session

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        response = await self.transport.get(
            f"{signing.ACFUN_ROOM_INFO_API}?{urlencode({'authorId': room_id})}",
            headers=_HEADERS,
        )
        if response.status_code >= 500:
            raise NetworkFailure(f"acfun HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"acfun HTTP {response.status_code}")
        info = signing.parse_acfun_room(_payload(response))
        status = info.get("status") or STATUS_UNKNOWN
        if status == "live":
            status = STATUS_LIVE
        elif status == "offline":
            status = STATUS_OFFLINE
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=status,
            title=str(info.get("title") or ""),
            anchor_id=str(info.get("anchor_id") or ""),
            anchor_name=str(info.get("anchor_name") or ""),
            live_started_at=float(info.get("live_started_at") or 0.0),
            reason=str(info.get("reason") or ""),
        )

    async def _start_play(self, room_id: str) -> Dict[str, Any]:
        session = await self._visitor()
        query = urlencode({
            "subBiz": "mainApp",
            "kpn": "ACFUN_APP",
            "kpf": "PC_WEB",
            "userId": session["user_id"],
            "did": session["device_id"],
            "acfun.api.visitor_st": session["token"],
        })
        response = await self.transport.post(
            f"{signing.ACFUN_START_PLAY_API}?{query}",
            headers=_HEADERS,
            data={"authorId": room_id, "pullStreamType": "FLV"},
        )
        if response.status_code >= 500:
            raise NetworkFailure(f"acfun startPlay HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"acfun startPlay HTTP {response.status_code}")
        payload = _payload(response)
        result = str(payload.get("result"))
        if result == "11":
            # 会话被拒：丢掉缓存重登一次，仍失败才报错（参照项目同一策略）
            session = await self._visitor(force=True)
            query = urlencode({
                "subBiz": "mainApp",
                "kpn": "ACFUN_APP",
                "kpf": "PC_WEB",
                "userId": session["user_id"],
                "did": session["device_id"],
                "acfun.api.visitor_st": session["token"],
            })
            response = await self.transport.post(
                f"{signing.ACFUN_START_PLAY_API}?{query}",
                headers=_HEADERS,
                data={"authorId": room_id, "pullStreamType": "FLV"},
            )
            payload = _payload(response)
            result = str(payload.get("result"))
        if result != "1":
            message = str(payload.get("error_msg") or f"result {result}")
            raise StreamUnavailable(f"acfun startPlay: {message}")
        return payload

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        payload = await self._start_play(room_id)
        raw_lines = signing.acfun_play_lines(payload)
        if not raw_lines:
            # 不该静默返回「成功的空线路」：让上层如实显示失败
            raise StreamUnavailable("acfun: startPlay 未给出可用线路")
        lines = [
            LiveLine(url=item["url"], protocol=item["protocol"], headers=item["headers"])
            for item in raw_lines
        ]
        # 平台给了 qualityType，但我们不改线路档位（拉的是清单里的线路），
        # 请求过档位就标未确认，与快手 / 三家口径一致。
        applied = ""
        if quality_id:
            for item, raw in zip(lines, raw_lines):
                if item.url == raw["url"] and raw.get("quality_id") == quality_id:
                    applied = quality_id
                    break
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=lines,
            applied_quality_id=applied,
            quality_unconfirmed=bool(quality_id) and not applied,
        )

    async def get_categories(self) -> list[Dict[str, str]]:
        """获取 AcFun 直播分区列表（满足 CategoryProvider 协议）。"""
        return [
            {"id": "1", "name": "游戏"},
            {"id": "2", "name": "娱乐"},
            {"id": "3", "name": "虚拟偶像"},
            {"id": "4", "name": "才艺"},
            {"id": "5", "name": "户外"},
            {"id": "6", "name": "二次元"},
        ]

    async def get_recommend_rooms(self, page: int = 1, category_id: str = "") -> list[Dict[str, Any]]:
        """获取 AcFun 当前热门直播间列表（满足 RecommendProvider 协议）。"""
        count = 20
        pcursor = (max(1, int(page)) - 1) * count
        params: Dict[str, Any] = {"count": count, "pcursor": pcursor}
        cat = str(category_id or "").strip()
        if cat.isdigit():
            params["filters"] = json.dumps([{"filterType": 1, "filterId": int(cat)}], separators=(",", ":"))
        url = f"{signing.ACFUN_CHANNEL_API}?{urlencode(params)}"
        response = await self.transport.get(url, headers=_HEADERS)
        if response.status_code >= 500:
            raise NetworkFailure(f"acfun recommend HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"acfun recommend HTTP {response.status_code}")
        payload = _payload(response)
        items = payload.get("liveList") or []
        result: list[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            user = item.get("user") if isinstance(item.get("user"), dict) else {}
            rid = str(item.get("authorId") or user.get("id") or "").strip()
            if not rid:
                continue
            cover_urls = item.get("coverUrls") if isinstance(item.get("coverUrls"), list) else []
            cover = str(cover_urls[0] if cover_urls else "").strip()
            type_info = item.get("type") if isinstance(item.get("type"), dict) else {}
            try:
                online = int(item.get("onlineCount") or 0)
            except (TypeError, ValueError):
                online = 0
            result.append(
                {
                    "platform": self.id,
                    "room_id": rid,
                    "anchor_name": str(user.get("name") or "").strip(),
                    "title": str(item.get("title") or "").strip(),
                    "cover": cover,
                    "online": online,
                    "area": str(type_info.get("name") or "").strip(),
                }
            )
        return result
