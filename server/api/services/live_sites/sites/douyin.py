# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音直播适配器（匿名 ttwid + a_bogus 签名，docs/10 §26）。

账号 Cookie 是可选增强，不是前置：首页响应里的匿名 ``ttwid`` 就能取流。
签名对最终发送的 query 计算，UA 必须与请求一致；签名纯函数在 ``..signing``。
分区推荐接口用来自动发现在播 ``web_rid``，不写死公开房间号。
"""

from __future__ import annotations

import json
import random
import re
from typing import Any, Dict, List, Optional

from .. import quality_label, signing
from ..base import (
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
)
from ..douyin_danmaku import stream_douyin_danmaku
from ..errors import ApiChanged, NetworkFailure, StreamUnavailable
from ..transport import AsyncTransport, HttpxAsyncTransport


class DouyinSite:
    id = "douyin"
    name = "抖音"

    def __init__(
        self,
        transport: Optional[AsyncTransport] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self._transport = transport
        self._rng = rng or random.Random()
        self._cookie = ""
        self._categories_cache: List[Dict[str, str]] = []

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    @staticmethod
    def _headers(cookie: str = "") -> Dict[str, str]:
        headers = {
            "User-Agent": signing.DOUYIN_UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": signing.DOUYIN_ORIGIN + "/",
        }
        if cookie:
            headers["Cookie"] = cookie
        return headers

    async def _anonymous_cookie(self) -> str:
        if not self._cookie:
            response = await self.transport.get(
                signing.DOUYIN_HOME_PAGE, headers=self._headers()
            )
            if response.status_code >= 400:
                raise NetworkFailure(f"douyin 首页 HTTP {response.status_code}")
            self._cookie = signing.anonymous_cookie(
                {"set-cookie": "\n".join(response.headers.get_list("set-cookie"))}
                if hasattr(response.headers, "get_list")
                else {"set-cookie": str(response.headers.get("set-cookie", ""))}
            )
        return self._cookie

    async def discover_room(self) -> str:
        url = signing.signed_url(
            signing.DOUYIN_PARTITION_API,
            signing.DOUYIN_PARTITION_PARAMS,
            user_agent=signing.DOUYIN_UA,
            rng=self._rng,
        )
        response = await self.transport.get(url, headers=self._headers(await self._anonymous_cookie()))
        return signing.first_web_rid(json.loads(response.text))

    async def _enter(self, room_id: str) -> Dict[str, Any]:
        url = signing.signed_url(
            signing.DOUYIN_ENTER_API,
            {
                "app_name": "douyin_web",
                "enter_from": "web_live",
                "live_id": "1",
                "web_rid": room_id,
                "is_need_double_stream": "false",
            },
            user_agent=signing.DOUYIN_UA,
            rng=self._rng,
        )
        response = await self.transport.get(url, headers=self._headers(await self._anonymous_cookie()))
        if response.status_code >= 400:
            raise NetworkFailure(f"douyin enter HTTP {response.status_code}")
        payload = json.loads(response.text)
        if not isinstance(payload, dict):
            raise ApiChanged("douyin enter: 响应不是对象（接口改版）")
        return payload

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        payload = await self._enter(room_id)
        data = payload.get("data") or {}
        room_status = (data or {}).get("room_status")
        rooms = (data or {}).get("data") or []
        live = bool(signing.douyin_play_lines(payload))
        if live:
            status = STATUS_LIVE
        elif room_status in (2, "2", 4, "4"):
            status = STATUS_OFFLINE
        else:
            status = STATUS_UNKNOWN
        room = rooms[0] if rooms and isinstance(rooms[0], dict) else {}
        owner = room.get("owner") or {}
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=status,
            title=str(room.get("title") or ""),
            anchor_name=str(owner.get("nickname") or ""),
            reason="" if status != STATUS_UNKNOWN else "enter 未给明确开播态",
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        payload = await self._enter(room_id)
        raw_lines = signing.douyin_play_lines(payload)
        if not raw_lines:
            raise StreamUnavailable("douyin: enter 未下发 stream_url（可能已关播或风控）")

        # 档位表：只列 enter 真的下发过、且是**登记过的画质**的档位。``lls`` / ``backup``
        # / ``md`` / ``ao`` 这类非画质键不是给用户选的东西，摆出来只会是一排「未知」。
        # 一条都没标码的旧线路返回空表，页面据此说明「该平台没给可切换档位」。
        qualities: List[Dict[str, str]] = []
        seen_quality: set = set()
        for item in raw_lines:
            qid = str(item.get("quality_id") or "")
            if not qid or qid in seen_quality:
                continue
            if not quality_label.known(self.id, qid):
                continue
            seen_quality.add(qid)
            qualities.append({"id": qid, "label": quality_label.normalize(self.id, qid)})

        wanted = str(quality_id or "").strip()
        matched = [item for item in raw_lines if str(item.get("quality_id") or "") == wanted]
        if wanted and matched:
            chosen = matched
        else:
            # 没指定档位 / 指定了平台没给的档位：退回接收顺序里的第一个档位，
            # 把它同档位的其它协议一起留着做兜底（同分辨率，concat 不会花）。
            default_qid = str(raw_lines[0].get("quality_id") or "")
            chosen = [
                item for item in raw_lines if str(item.get("quality_id") or "") == default_qid
            ] or raw_lines[:1]
        applied = str(chosen[0].get("quality_id") or "")
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=[
                LiveLine(
                    url=item["url"],
                    protocol=item["protocol"],
                    headers=item["headers"],
                    quality_id=str(item.get("quality_id") or ""),
                    quality_label=quality_label.normalize(self.id, item.get("quality_id")),
                )
                for item in chosen
            ],
            qualities=qualities,
            applied_quality_id=applied,
            # 用户点了某档、平台却没给这一档 = 未确认；不许把请求值说成实给档位
            quality_unconfirmed=bool(wanted) and wanted != applied,
        )

    def get_danmaku(self, room_id: str, stop_event: Any = None) -> Any:
        """返回抖音直播间实时弹幕异步迭代器（满足 DanmakuProvider 协议）。"""
        return stream_douyin_danmaku(room_id, stop_event=stop_event)

    async def search_rooms(self, keyword: str) -> List[Dict[str, Any]]:
        """按昵称搜创作者并挑出直播间候选（满足 RoomSearch 协议）。

        懒导入 ``douyin_resolver``：它拉着整个浏览器/签名栈，进模块顶层导入
        会把 ``live_sites`` 的导入顺序搅乱；同时保证单测替换模块属性仍然生效。
        """
        from ...douyin_resolver import search_douyin_live_rooms

        return await search_douyin_live_rooms(keyword)

    async def get_categories(self) -> List[Dict[str, str]]:
        """获取抖音直播热门分区分类列表（满足 CategoryProvider 协议）。"""
        if self._categories_cache:
            return list(self._categories_cache)
        fallback = [
            {"id": "4:103", "name": "游戏"},
            {"id": "4:101", "name": "聊天"},
            {"id": "4:102", "name": "音乐"},
            {"id": "4:105", "name": "舞蹈"},
            {"id": "4:104", "name": "二次元"},
            {"id": "1:1010045", "name": "王者荣耀"},
            {"id": "1:1010032", "name": "和平精英"},
            {"id": "1:1010014", "name": "英雄联盟"},
        ]
        try:
            response = await self.transport.get(
                signing.DOUYIN_HOME_PAGE, headers=self._headers(self._cookie)
            )
            if response.status_code < 400:
                if not self._cookie:
                    self._cookie = signing.anonymous_cookie(
                        {"set-cookie": "\n".join(response.headers.get_list("set-cookie"))}
                        if hasattr(response.headers, "get_list")
                        else {"set-cookie": str(response.headers.get("set-cookie", ""))}
                    )
                matches = re.findall(
                    r'\\"partition\\":\{\\"id_str\\":\\"(\d+)\\",\\"type\\":(\d+),\\"title\\":\\"([^\\"]+)\\"',
                    response.text or "",
                )
                seen: set[str] = set()
                top_cats: List[Dict[str, str]] = []
                sub_cats: List[Dict[str, str]] = []
                for part_id, part_type, title in matches:
                    cid = f"{part_type}:{part_id}"
                    name = title.strip()
                    if not name or cid in seen:
                        continue
                    seen.add(cid)
                    item = {"id": cid, "name": name}
                    if part_type == "4":
                        top_cats.append(item)
                    elif part_type == "1":
                        sub_cats.append(item)
                merged = (top_cats + sub_cats)[:20]
                if merged:
                    self._categories_cache = merged
                    return list(merged)
        except Exception:
            pass
        self._categories_cache = fallback
        return list(fallback)

    async def get_recommend_rooms(self, page: int = 1, category_id: str = "") -> List[Dict[str, Any]]:
        """获取抖音当前热门分区直播间列表（满足 RecommendProvider 协议）。"""
        count = 15
        offset = (max(1, int(page)) - 1) * count
        params = dict(signing.DOUYIN_PARTITION_PARAMS)
        params["count"] = str(count)
        params["offset"] = str(offset)
        cat = str(category_id or "").strip()
        if ":" in cat:
            part_type, part_id = cat.split(":", 1)
            if part_type.isdigit() and part_id.isdigit():
                params["partition_type"] = part_type
                params["partition"] = part_id
        cat_name = next((c["name"] for c in self._categories_cache if c["id"] == cat), "")
        url = signing.signed_url(
            signing.DOUYIN_PARTITION_API,
            params,
            user_agent=signing.DOUYIN_UA,
            rng=self._rng,
        )
        response = await self.transport.get(url, headers=self._headers(await self._anonymous_cookie()))
        if response.status_code >= 500:
            raise NetworkFailure(f"douyin recommend HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ApiChanged(f"douyin recommend HTTP {response.status_code}")
        try:
            payload = json.loads(response.text)
        except (ValueError, TypeError) as exc:
            raise ApiChanged(f"douyin recommend 返回非 JSON: {type(exc).__name__}") from exc
        if not isinstance(payload, dict):
            raise ApiChanged("douyin recommend 响应不是对象")

        entries = (payload.get("data") or {}).get("data") or []
        result: List[Dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            room = entry.get("room") if isinstance(entry.get("room"), dict) else {}
            owner = room.get("owner") if isinstance(room.get("owner"), dict) else {}
            rid = str(entry.get("web_rid") or owner.get("web_rid") or "").strip()
            if not rid:
                continue
            cover_obj = room.get("cover") if isinstance(room.get("cover"), dict) else {}
            cover_urls = cover_obj.get("url_list") if isinstance(cover_obj.get("url_list"), list) else []
            cover = str(cover_urls[0] if cover_urls else "").strip()
            view_stats = room.get("room_view_stats") if isinstance(room.get("room_view_stats"), dict) else {}
            raw_online = view_stats.get("display_value") or room.get("user_count") or 0
            try:
                online = int(raw_online)
            except (TypeError, ValueError):
                online = 0
            sub_part = entry.get("sub_partition") if isinstance(entry.get("sub_partition"), dict) else {}
            main_part = entry.get("partition") if isinstance(entry.get("partition"), dict) else {}
            area = str(sub_part.get("title") or main_part.get("title") or cat_name or "").strip()
            result.append(
                {
                    "platform": self.id,
                    "room_id": rid,
                    "anchor_name": str(owner.get("nickname") or "").strip(),
                    "title": str(room.get("title") or "").strip(),
                    "cover": cover,
                    "online": online,
                    "area": area,
                }
            )
        return result
