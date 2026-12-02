# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""今日头条热榜（热点事件维度）。"""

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

URL = "https://www.toutiao.com/hot-event/hot-board/"


async def fetch(limit: int) -> List[HotItem]:
    headers = {"User-Agent": USER_AGENT, "Referer": "https://www.toutiao.com/"}
    try:
        async with make_async_client(timeout=10, follow_redirects=True) as client:
            response = await client.get(URL, params={"origin": "toutiao_pc"}, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"头条热榜请求失败：{exc}") from exc

    fetched_at = now_ts()
    items: List[HotItem] = []
    for row in payload.get("data") or []:
        title = clean_text(row.get("Title"))
        if not title:
            continue
        cluster_id = clean_text(row.get("ClusterId"))
        heat = to_int(row.get("HotValue"))
        items.append(
            HotItem(
                id=f"tt:{cluster_id or title}",
                platform="tt",
                rank=len(items) + 1,
                title=title,
                url=clean_text(row.get("Url")),
                heat=heat,
                heat_label=format_heat(heat),
                kind="keyword",
                fetched_at=fetched_at,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        raise HotAdapterError(HotSourceStatus.ERROR, "头条热榜返回为空")
    return items
