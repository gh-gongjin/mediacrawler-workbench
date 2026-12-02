# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""知乎热榜。接口需要登录 Cookie 与 x-zse 签名，复用采集端的签名实现。"""

import re
from typing import List, Optional

import httpx

from api.schemas.discover import HotItem, HotSourceStatus
from api.services import platform_auth
from tools.httpx_util import make_async_client

from .common import (
    USER_AGENT,
    HotAdapterError,
    clean_text,
    format_heat,
    now_ts,
)

HOT_URL = "https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total"


def _parse_heat(text: str) -> Optional[int]:
    match = re.search(r"([\d.]+)\s*(亿|万)?", clean_text(text))
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2)
    if unit == "亿":
        value *= 100_000_000
    elif unit == "万":
        value *= 10_000
    return int(value)


def _rows(payload: dict) -> List[dict]:
    rows = payload.get("data")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


async def fetch(limit: int) -> List[HotItem]:
    cookies = platform_auth.get_cookies("zhihu")
    if not cookies:
        raise HotAdapterError(
            HotSourceStatus.LOGIN_REQUIRED,
            "知乎热榜需要登录：请先在「平台配置」保存知乎 Cookie",
        )

    try:
        from media_platform.zhihu.help import sign

        query = f"limit={max(1, min(limit, 50))}&desktop=true"
        signed = sign(f"{HOT_URL}?{query}", cookies)
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": "https://www.zhihu.com/hot",
            "cookie": cookies,
            "x-zse-96": signed["x-zse-96"],
            "x-zst-81": signed["x-zst-81"],
        }
        async with make_async_client(timeout=10, follow_redirects=True) as client:
            response = await client.get(f"{HOT_URL}?{query}", headers=headers)
    except HotAdapterError:
        raise
    except Exception as exc:  # execjs/签名环境缺失时按平台失败降级
        raise HotAdapterError(HotSourceStatus.ERROR, f"知乎热榜签名失败：{exc}") from exc

    if response.status_code in (401, 403):
        raise HotAdapterError(
            HotSourceStatus.LOGIN_REQUIRED,
            "知乎登录态已失效：请在「平台配置」重新保存知乎 Cookie",
        )
    try:
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HotAdapterError(HotSourceStatus.ERROR, f"知乎热榜请求失败：{exc}") from exc

    fetched_at = now_ts()
    items: List[HotItem] = []
    for row in _rows(payload):
        target = row.get("target") or {}
        title = clean_text((target.get("title_area") or {}).get("text"))
        if not title:
            continue
        metrics = clean_text((target.get("metrics_area") or {}).get("text"))
        heat = _parse_heat(metrics)
        cover = clean_text(target.get("image_url"))
        if not cover:
            children = row.get("children") or []
            if children and isinstance(children[0], dict):
                cover = clean_text(children[0].get("thumbnail"))
        items.append(
            HotItem(
                id=f"zhihu:{row.get('card_id') or row.get('id') or title}",
                platform="zhihu",
                rank=len(items) + 1,
                title=title,
                url=clean_text((target.get("link") or {}).get("url")),
                heat=heat,
                heat_label=format_heat(heat) or metrics,
                kind="keyword",
                cover=cover or None,
                fetched_at=fetched_at,
            )
        )
        if len(items) >= limit:
            break

    if not items:
        raise HotAdapterError(HotSourceStatus.ERROR, "知乎热榜返回为空")
    return items
