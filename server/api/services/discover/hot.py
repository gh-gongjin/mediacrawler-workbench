# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""热榜聚合：分钟级 TTL 缓存、单平台请求合并、逐平台降级。"""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

from api.schemas.discover import HotItem, HotListResponse, HotSource, HotSourceStatus

from . import (
    hot_bilibili,
    hot_douyin,
    hot_reddit,
    hot_tieba,
    hot_toutiao,
    hot_weibo,
    hot_zhihu,
)
from .common import HotAdapterError, now_ts

Adapter = Callable[[int], Awaitable[List[HotItem]]]

# 前端最短刷新档位是 5 分钟；缓存 4 分钟，既挡住手动连点，又保证每轮轮询都能取到新数据。
CACHE_TTL_SECONDS = 240.0
ERROR_TTL_SECONDS = 20.0

ADAPTERS: Dict[str, Adapter] = {
    "wb": hot_weibo.fetch,
    "dy": hot_douyin.fetch,
    "bili": hot_bilibili.fetch,
    "zhihu": hot_zhihu.fetch,
    "tt": hot_toutiao.fetch,
    "tieba": hot_tieba.fetch,
    "rdt": hot_reddit.fetch,
}

UNSUPPORTED: Dict[str, str] = {
    "ks": "快手暂未提供可用的公开热榜接口",
    "x": "X 的趋势接口需要登录与签名，暂未接入",
    "ig": "Instagram 暂未提供公开趋势接口",
    "tk": "TikTok 暂未提供公开趋势接口",
    "fb": "Facebook 暂未提供公开趋势接口",
    "yt": "YouTube 已下线公开趋势页，需接入官方 Data API",
    "feed": "RSS 订阅源没有热榜",
}

ALIASES = {
    "weibo": "wb",
    "bilibili": "bili",
    "douyin": "dy",
    "toutiao": "tt",
    "reddit": "rdt",
    "youtube": "yt",
}

_cache: Dict[Tuple[str, int], Tuple[float, HotListResponse]] = {}
_last_items: Dict[str, List[HotItem]] = {}
_prev_ranks: Dict[str, Dict[str, int]] = {}
_locks: Dict[str, asyncio.Lock] = {}


def normalize_platform(value: str) -> str:
    platform = str(value or "").strip().lower()
    return ALIASES.get(platform, platform)


def is_known_platform(platform: str) -> bool:
    return platform in ADAPTERS or platform in UNSUPPORTED


def reset_cache() -> None:
    """测试与手动刷新用：清空快照、排名基线与缓存。"""
    _cache.clear()
    _last_items.clear()
    _prev_ranks.clear()
    _locks.clear()


def _mark_trends(platform: str, items: List[HotItem]) -> None:
    previous = _prev_ranks.get(platform)
    if previous is not None:
        for item in items:
            old_rank = previous.get(item.id)
            if old_rank is None:
                item.trend = "new"
                item.trend_delta = None
                continue
            delta = old_rank - item.rank
            item.trend = "up" if delta > 0 else "down" if delta < 0 else "flat"
            item.trend_delta = delta or None
    _prev_ranks[platform] = {item.id: item.rank for item in items}


def _source(platform: str, status: HotSourceStatus, error: Optional[str] = None) -> HotSource:
    return HotSource(
        platform=platform,
        status=status,
        fetched_at=now_ts() if status is HotSourceStatus.OK else None,
        error=error,
    )


async def _fetch(platform: str, limit: int) -> Tuple[List[HotItem], HotSource]:
    adapter = ADAPTERS.get(platform)
    if adapter is None:
        reason = UNSUPPORTED.get(platform, "暂不支持该平台的热榜")
        return [], _source(platform, HotSourceStatus.UNSUPPORTED, reason)

    try:
        items = await adapter(limit)
    except HotAdapterError as exc:
        return list(_last_items.get(platform, [])), _source(platform, exc.status, exc.message)
    except Exception as exc:  # 适配器内部异常也不能拖垮整个接口
        return list(_last_items.get(platform, [])), _source(
            platform, HotSourceStatus.ERROR, f"热榜抓取异常：{exc}"
        )

    _mark_trends(platform, items)
    _last_items[platform] = list(items)
    return items, _source(platform, HotSourceStatus.OK)


async def get_hot(platform: str, limit: int = 50) -> HotListResponse:
    code = normalize_platform(platform)
    if not is_known_platform(code):
        raise ValueError(f"未知平台：{platform}")

    if code in UNSUPPORTED:
        return HotListResponse(
            items=[],
            sources=[_source(code, HotSourceStatus.UNSUPPORTED, UNSUPPORTED[code])],
            cached=False,
        )

    key = (code, limit)
    cached = _cache.get(key)
    if cached and cached[0] > time.monotonic():
        response = cached[1].model_copy(deep=True)
        response.cached = True
        return response

    lock = _locks.setdefault(code, asyncio.Lock())
    async with lock:
        cached = _cache.get(key)
        if cached and cached[0] > time.monotonic():
            response = cached[1].model_copy(deep=True)
            response.cached = True
            return response

        items, source = await _fetch(code, limit)
        response = HotListResponse(
            items=items[:limit],
            sources=[source],
            cached=False,
        )
        ttl = CACHE_TTL_SECONDS if source.status is HotSourceStatus.OK else ERROR_TTL_SECONDS
        _cache[key] = (time.monotonic() + ttl, response.model_copy(deep=True))
        return response
