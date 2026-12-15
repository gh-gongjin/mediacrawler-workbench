# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音 A 批探针：匿名 ttwid + a_bogus 签名 + enter 接口取流（docs/10 §26）。

2026-11-10 的旧记录把 ``web_stream_url=null`` 归因为「需要有头浏览器 + 登录态」，
于是适配器固定返回 ``anonymous_no_stream``。参照项目 ``douyin_site.dart`` 的做法：

1. ``GET live.douyin.com/?from_nav=1`` 的 ``set-cookie`` 拿**匿名** ``ttwid``
   与 ``UIFID_TEMP``（账号 Cookie 只是可选增强，不是前置）；
2. ``DouyinSigner.signed_url()`` 给 ``/webcast/room/web/enter/`` 拼固定浏览器
   参数 + ``msToken`` + ``a_bogus``（算法口径见同目录 ``douyin_sign.py``）；
3. 响应的 ``data.data[0].stream_url`` 里摊出 FLV / HLS 线路。

只有签名与实际发送的 UA、query 完全一致，服务端才会下发 ``stream_url``。
"""

from __future__ import annotations

import json
import random
import re
from typing import Any, Dict, List
from urllib.parse import urlparse

from .base import BaseProbeAdapter, PlayCandidate
from .douyin_sign import signed_url

HOME_PAGE = "https://live.douyin.com/?from_nav=1"
ENTER_API = "https://live.douyin.com/webcast/room/web/enter/"
PARTITION_API = "https://live.douyin.com/webcast/web/partition/detail/room/v2/"
ORIGIN = "https://live.douyin.com"
# 分区推荐：参照项目 douyin_site.dart 的 getCategoryRooms 参数口径
PARTITION_PARAMS = {
    "app_name": "douyin_web",
    "live_id": "1",
    "device_platform": "web",
    "language": "zh-CN",
    "enter_from": "link_share",
    "cookie_enabled": "true",
    "screen_width": "1980",
    "screen_height": "1080",
    "browser_online": "true",
    "count": "15",
    "offset": "0",
    "req_from": "2",
    "partition": "1",
    "partition_type": "1",
}
DOUYIN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)
_COOKIE_RE = re.compile(r"^\s*(ttwid|UIFID_TEMP)=([^;]+)", re.I)
_RID_RE = re.compile(r'\\?"web_rid\\?"\s*:\s*\\?"?(\d{6,20})')


def anonymous_cookie(headers: Dict[str, str]) -> str:
    """纯函数：从 ``set-cookie``（换行分隔）提取匿名 ttwid；不返回其它 Cookie。"""
    pairs: Dict[str, str] = {}
    for line in (headers or {}).get("set-cookie", "").split("\n"):
        match = _COOKIE_RE.match(line)
        if match:
            pairs[match.group(1)] = match.group(2)
    if not pairs.get("ttwid"):
        return ""
    return "; ".join(f"{key}={value}" for key, value in pairs.items())


def discover_room_from_home(html: str) -> str:
    """纯函数：RSC 数据里找 web_rid；找不到就返回空串，由 CLI 的 --room 提供。"""
    match = _RID_RE.search(html or "")
    return match.group(1) if match else ""


def first_web_rid(payload: Dict[str, Any]) -> str:
    """纯函数：分区推荐响应里取第一个在播 ``web_rid``。"""
    found: List[str] = []

    def walk(value: Any) -> None:
        if found:
            return
        if isinstance(value, dict):
            rid = value.get("web_rid")
            if isinstance(rid, (str, int)) and str(rid).isdigit():
                found.append(str(rid))
                return
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk((payload or {}).get("data"))
    return found[0] if found else ""


def parse_enter(payload: Dict[str, Any]) -> List[PlayCandidate]:
    """纯函数：摊平 ``stream_url`` 的多档位 FLV / HLS 线路，去重保序。"""
    data = (payload or {}).get("data")
    if not isinstance(data, dict):
        return []
    rooms = data.get("data") or []
    if not isinstance(rooms, list) or not rooms:
        return []
    stream_url = (rooms[0] or {}).get("stream_url") or {}
    if not isinstance(stream_url, dict):
        return []

    urls: List[str] = []

    def collect(value: Any) -> None:
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            if urlparse(value).hostname and value not in urls:
                urls.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    # 旧结构：直接给档位 → URL 的映射
    collect(stream_url.get("flv_pull_url"))
    collect(stream_url.get("hls_pull_url_map"))
    # 新结构：live_core_sdk_data.pull_data.stream_data 是 JSON 字符串
    sdk = (stream_url.get("live_core_sdk_data") or {}).get("pull_data") or {}
    raw = (sdk.get("stream_data") or {}) if isinstance(sdk, dict) else {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = {}
    if isinstance(raw, dict):
        collect(raw.get("data") or raw)

    lines: List[PlayCandidate] = []
    for url in urls:
        protocol = "hls" if ".m3u8" in url else "flv"
        lines.append(
            PlayCandidate(
                url=url,
                headers={"Referer": ORIGIN + "/", "Origin": ORIGIN},
                protocol=protocol,
            )
        )
    return lines


class DouyinProbeAdapter(BaseProbeAdapter):
    id = "douyin"
    name = "抖音"

    def __init__(self, transport, now=None, sleep=None, rng: random.Random | None = None) -> None:
        import time

        super().__init__(
            transport,
            now=now or time.monotonic,
            sleep=sleep or time.sleep,
        )
        self.rng = rng or random.Random()
        self._cookie = ""

    def _anonymous_cookie(self) -> str:
        """匿名 ttwid 只取一次；账号 Cookie 是可选增强，不是前置条件。"""
        if not self._cookie:
            response = self.transport.get(HOME_PAGE, self._headers())
            self._cookie = anonymous_cookie(response.headers)
        return self._cookie

    def discover_room(self) -> str:
        # 首页 RSC 通常不直接下发 web_rid，按参照项目用分区推荐接口找在播房间。
        url = signed_url(
            PARTITION_API, PARTITION_PARAMS, user_agent=DOUYIN_UA, rng=self.rng
        )
        response = self.transport.get(url, self._headers(self._anonymous_cookie()))
        return first_web_rid(response.json())

    @staticmethod
    def _headers(cookie: str = "") -> Dict[str, str]:
        headers = {
            "User-Agent": DOUYIN_UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": ORIGIN + "/",
        }
        if cookie:
            headers["Cookie"] = cookie
        return headers

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        if not room_id:
            raise ValueError("抖音需要 web_rid：请用 --room 提供（分区推荐未返回在播房间）")
        cookie = self._anonymous_cookie()
        url = signed_url(
            ENTER_API,
            {
                "app_name": "douyin_web",
                "enter_from": "web_live",
                "live_id": "1",
                "web_rid": room_id,
                "is_need_double_stream": "false",
            },
            user_agent=DOUYIN_UA,
            rng=self.rng,
        )
        response = self.transport.get(url, self._headers(cookie))
        lines = parse_enter(response.json())
        return lines
