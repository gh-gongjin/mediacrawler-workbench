# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音热搜榜。匿名接口，不需要 a_bogus 签名。"""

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

URL = "https://www.douyin.com/aweme/v1/web/hot/search/list/"


def _cover(row: dict) -> str:
    url_list = ((row.get("word_cover") or {}).get("url_list") or [])
    return clean_text(url_list[0]) if url_list else ""


async def fetch(limit: int) -> List[HotItem]:
    params = {
        "device_platform": "webapp",
        "aid": "6383",
        "channel": "channel_pc_web",
    }
    headers = {"User-Agent": USER_AGENT, "Referer": "https://www.douyin.com/"}
    try:
        async with make_async_client(timeout=10, follow_redirects=True) as client:
            response = await client.get(URL, params=params, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"抖音热榜请求失败：{exc}") from exc

    rows = ((payload.get("data") or {}).get("word_list") or [])
    fetched_at = now_ts()
    items: List[HotItem] = []
    for row in rows:
        word = clean_text(row.get("word"))
        if not word:
            continue
        sentence_id = clean_text(row.get("sentence_id"))
        heat = to_int(row.get("hot_value"))
        items.append(
            HotItem(
                id=f"dy:{sentence_id or word}",
                platform="dy",
                rank=len(items) + 1,
                title=word,
                url=f"https://www.douyin.com/hot/{sentence_id}" if sentence_id else "",
                heat=heat,
                heat_label=format_heat(heat),
                kind="keyword",
                cover=_cover(row) or None,
                fetched_at=fetched_at,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        raise HotAdapterError(HotSourceStatus.ERROR, "抖音热榜返回为空")
    return items
