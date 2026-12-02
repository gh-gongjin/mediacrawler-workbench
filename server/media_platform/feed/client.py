# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""订阅源客户端：把订阅地址抓回来并交给解析器。

订阅源都是普通网页，公开可读，不需要登录态；解析用标准库，
所以这个模块只负责发请求和处理重试。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict

from tools import utils
from tools.httpx_util import make_async_client

from .parser import FeedParseError, parse_feed_document

DEFAULT_USER_AGENT = "media-workbench:0.1 (rss collector)"
MAX_ATTEMPTS = 3


class FeedFetchError(Exception):
    """订阅源抓取失败"""


class FeedClient:
    """按订阅地址发请求；同一个客户端可以服务多个订阅源。"""

    def __init__(
        self,
        proxy: str = "",
        socket_timeout: int = 20,
        min_interval: float = 0.5,
        user_agent: str = DEFAULT_USER_AGENT,
    ):
        self.proxy = proxy or ""
        self.socket_timeout = socket_timeout
        self.min_interval = max(0.0, float(min_interval))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self._last_request_at = 0.0
        self._client = make_async_client(
            proxy=self.proxy or None,
            timeout=self.socket_timeout,
            follow_redirects=True,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5",
            },
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.min_interval:
            await asyncio.sleep(self.min_interval - elapsed)
        self._last_request_at = time.monotonic()

    async def _request(self, url: str) -> bytes:
        last_status = 0
        for attempt in range(MAX_ATTEMPTS):
            await self._throttle()
            try:
                response = await self._client.get(url)
            except Exception as exc:
                delay = 3.0 * (attempt + 1)
                utils.logger.warning(
                    f"[FeedClient] 请求出错（{type(exc).__name__}），{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            last_status = response.status_code
            if response.status_code == 429:
                delay = 5.0 * (attempt + 1)
                utils.logger.warning(f"[FeedClient] 触发限流，等待 {delay:.0f}s 后重试: {url}")
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 500:
                delay = 3.0 * (attempt + 1)
                utils.logger.warning(
                    f"[FeedClient] 服务端返回 {response.status_code}，{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 400:
                raise FeedFetchError(f"HTTP {response.status_code}: {url}")
            return response.content
        raise FeedFetchError(f"连续请求失败（最后状态 {last_status}），已重试 {MAX_ATTEMPTS} 次: {url}")

    async def fetch_feed(self, url: str) -> Dict[str, Any]:
        """抓一个订阅源，返回解析后的条目列表。"""
        payload = await self._request(url)
        try:
            document = parse_feed_document(payload, source_url=url)
        except FeedParseError as exc:
            raise FeedFetchError(str(exc)) from exc
        document["url"] = url
        return document
