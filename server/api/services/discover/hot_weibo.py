# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""微博实时热搜。匿名可用，必须带 weibo.com 的 Referer。"""

from typing import List
from urllib.parse import quote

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

URL = "https://weibo.com/ajax/side/hotSearch"


async def fetch(limit: int) -> List[HotItem]:
    headers = {"User-Agent": USER_AGENT, "Referer": "https://weibo.com/"}
    try:
        async with make_async_client(timeout=10, follow_redirects=True) as client:
            response = await client.get(URL, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"微博热榜请求失败：{exc}") from exc

    rows = ((payload.get("data") or {}).get("realtime") or [])
    fetched_at = now_ts()
    items: List[HotItem] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("is_ad"):
            continue
        word = clean_text(row.get("word") or row.get("note"))
        if not word:
            continue
        scheme = clean_text(row.get("word_scheme")) or f"#{word}#"
        heat = to_int(row.get("num"))
        items.append(
            HotItem(
                id=f"wb:{scheme}",
                platform="wb",
                rank=len(items) + 1,
                title=word,
                url=f"https://s.weibo.com/weibo?q={quote(scheme)}",
                heat=heat,
                heat_label=format_heat(heat),
                kind="keyword",
                fetched_at=fetched_at,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        raise HotAdapterError(HotSourceStatus.ERROR, "微博热榜返回为空")
    return items
