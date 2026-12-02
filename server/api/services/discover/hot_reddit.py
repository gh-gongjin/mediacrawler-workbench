# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Reddit 热门榜。部分网络会被 Reddit 直接拒绝，失败按平台降级。"""

from typing import List

import httpx

import config
from api.schemas.discover import HotItem, HotSourceStatus
from tools.httpx_util import make_async_client
from tools.proxy import resolve_proxy

from .common import HotAdapterError, clean_text, format_heat, now_ts, to_int

URL = "https://www.reddit.com/r/popular/hot.json"
USER_AGENT = "media-workbench/1.1 (trending snapshot)"


def _cover(row: dict) -> str:
    thumb = clean_text(row.get("thumbnail"))
    return thumb if thumb.startswith("http") else ""


async def fetch(limit: int) -> List[HotItem]:
    proxy = resolve_proxy(getattr(config, "REDDIT_PROXY", ""))
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        async with make_async_client(
            timeout=12, follow_redirects=True, proxy=proxy or None
        ) as client:
            response = await client.get(
                URL, params={"limit": max(1, min(limit, 100)), "raw_json": 1}, headers=headers
            )
    except httpx.HTTPError as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"Reddit 热门请求失败：{exc}") from exc

    if response.status_code in (401, 403):
        raise HotAdapterError(
            HotSourceStatus.ERROR,
            "Reddit 对当前出口 IP 做了匿名风控，请更换代理节点后重试",
        )
    try:
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"Reddit 热门请求失败：{exc}") from exc

    fetched_at = now_ts()
    items: List[HotItem] = []
    for child in ((payload.get("data") or {}).get("children") or []):
        row = child.get("data") if isinstance(child, dict) else None
        if not isinstance(row, dict):
            continue
        title = clean_text(row.get("title"))
        reddit_id = clean_text(row.get("id"))
        if not title or not reddit_id:
            continue
        heat = to_int(row.get("score"))
        items.append(
            HotItem(
                id=f"rdt:{reddit_id}",
                platform="rdt",
                rank=len(items) + 1,
                title=title,
                url=f"https://www.reddit.com{clean_text(row.get('permalink'))}",
                heat=heat,
                heat_label=format_heat(heat),
                kind="content",
                content_id=reddit_id,
                cover=_cover(row) or None,
                author=clean_text(row.get("author")) or None,
                fetched_at=fetched_at,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        raise HotAdapterError(HotSourceStatus.ERROR, "Reddit 热门返回为空")
    return items
