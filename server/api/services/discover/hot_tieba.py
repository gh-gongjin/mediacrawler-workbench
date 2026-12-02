# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""百度贴吧热议话题榜。"""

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

URL = "https://tieba.baidu.com/hottopic/browse/topicList"


def _absolute(url: str) -> str:
    if url.startswith("/"):
        return f"https://tieba.baidu.com{url}"
    return url


async def fetch(limit: int) -> List[HotItem]:
    headers = {"User-Agent": USER_AGENT, "Referer": "https://tieba.baidu.com/"}
    try:
        async with make_async_client(timeout=10, follow_redirects=True) as client:
            response = await client.get(URL, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"贴吧热榜请求失败：{exc}") from exc

    rows = (((payload.get("data") or {}).get("bang_topic") or {}).get("topic_list") or [])
    fetched_at = now_ts()
    items: List[HotItem] = []
    for row in rows:
        title = clean_text(row.get("topic_name"))
        if not title:
            continue
        heat = to_int(row.get("discuss_num"))
        items.append(
            HotItem(
                id=f"tieba:{row.get('topic_id') or title}",
                platform="tieba",
                rank=len(items) + 1,
                title=title,
                url=_absolute(clean_text(row.get("topic_url"))),
                heat=heat,
                heat_label=format_heat(heat),
                kind="keyword",
                cover=clean_text(row.get("topic_pic")) or None,
                fetched_at=fetched_at,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        raise HotAdapterError(HotSourceStatus.ERROR, "贴吧热榜返回为空")
    return items
