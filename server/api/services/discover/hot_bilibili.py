# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""B 站综合热门（作品维度，可直接走指定作品采集）。"""

from typing import List

import httpx

from api.schemas.discover import HotItem, HotSourceStatus
from tools.httpx_util import make_async_client

from .common import (
    USER_AGENT,
    HotAdapterError,
    clean_text,
    format_heat,
    now_ts,
    to_int,
)

URL = "https://api.bilibili.com/x/web-interface/popular"


async def fetch(limit: int) -> List[HotItem]:
    params = {"ps": max(1, min(limit, 50)), "pn": 1}
    headers = {"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"}
    try:
        async with make_async_client(timeout=10, follow_redirects=True) as client:
            response = await client.get(URL, params=params, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"B站热门请求失败：{exc}") from exc

    if payload.get("code") != 0:
        message = clean_text(payload.get("message")) or "未知错误"
        raise HotAdapterError(HotSourceStatus.ERROR, f"B站热门接口返回 {message}")

    fetched_at = now_ts()
    items: List[HotItem] = []
    for row in (payload.get("data") or {}).get("list") or []:
        bvid = clean_text(row.get("bvid"))
        title = clean_text(row.get("title"))
        if not bvid or not title:
            continue
        heat = to_int((row.get("stat") or {}).get("view"))
        cover = clean_text(row.get("pic"))
        items.append(
            HotItem(
                id=f"bili:{bvid}",
                platform="bili",
                rank=len(items) + 1,
                title=title,
                url=f"https://www.bilibili.com/video/{bvid}",
                heat=heat,
                heat_label=format_heat(heat),
                kind="content",
                content_id=bvid,
                cover=cover.replace("http://", "https://", 1) if cover else None,
                author=clean_text((row.get("owner") or {}).get("name")) or None,
                fetched_at=fetched_at,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        raise HotAdapterError(HotSourceStatus.ERROR, "B站热门返回为空")
    return items
