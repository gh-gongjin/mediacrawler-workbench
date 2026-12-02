# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Dev.to 客户端：走公开的 Forem API 读账号、文章与评论。

公开接口不需要登录态：账号资料是 ``/api/users/by_username``，文章列表是
``/api/articles``（可按用户名或标签过滤），文章详情是 ``/api/articles/<id>``，
评论是 ``/api/comments?a_id=<id>``。接口只支持按标签检索，不支持全文搜索，
所以关键词采集走的是标签维度。
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from tools import utils
from tools.httpx_util import make_async_client

from .helpers import iso_to_timestamp, strip_html

DEFAULT_USER_AGENT = "media-workbench:0.1 (dev.to collector)"
MAX_PAGE_SIZE = 1000
# 翻页上限：作者的历史文章可能有上千篇，全量采集时按页推进但要有边界
MAX_ARTICLE_PAGES = 20

# 文章页里带数字 ID 的两种写法
_ARTICLE_ID_PATTERNS = (
    re.compile(r'data-article-id="(\d+)"'),
    re.compile(r"article_id=(\d+)"),
)


class DevToFetchError(Exception):
    """Dev.to 接口抓取失败"""


class DevToClient:
    def __init__(
        self,
        proxy: str = "",
        socket_timeout: int = 20,
        min_interval: float = 0.5,
        user_agent: str = DEFAULT_USER_AGENT,
        base_url: str = "https://dev.to",
        cookie: str = "",
    ):
        self.proxy = proxy or ""
        self.socket_timeout = socket_timeout
        self.min_interval = max(0.0, float(min_interval))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.base_url = (base_url or "https://dev.to").rstrip("/")
        self.cookie = (cookie or "").strip()
        self._last_request_at = 0.0
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if self.cookie:
            # 公开接口不需要登录态，用户粘了 Cookie 就带上
            headers["Cookie"] = self.cookie
        self._client = make_async_client(
            proxy=self.proxy or None,
            timeout=self.socket_timeout,
            follow_redirects=True,
            headers=headers,
        )

    async def close(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------ 请求

    async def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.min_interval:
            await asyncio.sleep(self.min_interval - elapsed)
        self._last_request_at = time.monotonic()

    def _url(self, path: str) -> str:
        return path if path.startswith("http") else f"{self.base_url}{path}"

    async def _request(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        query = {
            key: value
            for key, value in (params or {}).items()
            if value not in (None, "", [])
        }
        url = self._url(path)
        last_status = 0

        for attempt in range(3):
            await self._throttle()
            try:
                response = await self._client.get(url, params=query)
            except Exception as exc:
                delay = 3.0 * (attempt + 1)
                utils.logger.warning(
                    f"[DevToClient] 请求出错（{type(exc).__name__}），{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            last_status = response.status_code
            if response.status_code == 429:
                delay = 5.0 * (attempt + 1)
                utils.logger.warning(f"[DevToClient] 触发限流，等待 {delay:.0f}s 后重试: {url}")
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 400:
                raise DevToFetchError(f"HTTP {response.status_code}: {url}")
            try:
                return response.json()
            except ValueError as exc:
                raise DevToFetchError(f"响应不是合法 JSON: {url}") from exc
        raise DevToFetchError(f"连续请求失败（最后状态 {last_status}），已重试 3 次: {url}")

    async def _request_text(self, url: str) -> str:
        """取网页正文（文章页里带数字 ID，只能从 HTML 里读）。"""
        last_status = 0
        for attempt in range(3):
            await self._throttle()
            try:
                response = await self._client.get(self._url(url))
            except Exception as exc:
                delay = 3.0 * (attempt + 1)
                utils.logger.warning(
                    f"[DevToClient] 请求出错（{type(exc).__name__}），{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            last_status = response.status_code
            if response.status_code == 429:
                delay = 5.0 * (attempt + 1)
                utils.logger.warning(f"[DevToClient] 触发限流，等待 {delay:.0f}s 后重试: {url}")
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 400:
                raise DevToFetchError(f"HTTP {response.status_code}: {url}")
            return response.text
        raise DevToFetchError(f"连续请求失败（最后状态 {last_status}），已重试 3 次: {url}")

    # ------------------------------------------------------------------ 采集

    async def get_user(self, username: str) -> Dict[str, Any]:
        """取账号资料。"""
        payload = await self._request("/api/users/by_username", {"url": username})
        return payload if isinstance(payload, dict) else {}

    async def list_articles(
        self,
        *,
        username: str = "",
        tag: str = "",
        page: int = 1,
        per_page: int = 30,
    ) -> List[Dict[str, Any]]:
        """取文章列表，可按用户名或标签过滤。

        接口的页码从 1 开始，page=0 会被当成第一页。
        """
        params: Dict[str, Any] = {"per_page": max(1, min(int(per_page), MAX_PAGE_SIZE))}
        params["page"] = max(1, int(page or 1))
        if username:
            params["username"] = username
        if tag:
            params["tag"] = tag
        payload = await self._request("/api/articles", params)
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict)]

    async def get_article(self, article_id: str) -> Dict[str, Any]:
        """取文章详情（含正文与封面）。"""
        payload = await self._request(f"/api/articles/{article_id}")
        return payload if isinstance(payload, dict) else {}

    async def get_comments(self, article_id: str) -> List[Dict[str, Any]]:
        """取文章评论，返回的是根评论，回复挂在 children 里。"""
        payload = await self._request("/api/comments", {"a_id": article_id})
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict)]

    async def resolve_article_id(self, url: str) -> str:
        """从文章地址换出接口用的数字 ID。

        文章地址末尾的短码不是数字 ID，页面上才有：data-article-id 属性
        或者 reactions 预加载链接里的 article_id 参数。
        """
        html_text = await self._request_text(url)
        for pattern in _ARTICLE_ID_PATTERNS:
            match = pattern.search(html_text)
            if match:
                return match.group(1)
        raise DevToFetchError(f"文章地址里没有找到文章 ID: {url}")


def flatten_comments(
    comments: Any, parent_id: str = "0", max_depth: int = 1
) -> List[Dict[str, Any]]:
    """把嵌套的评论树摊平成带 parent_id 的列表。

    评论本身没有父级字段，父级只能从 children 的嵌套关系里得到。
    ``max_depth`` 限制递归层数：1 表示只留一级评论。
    """
    result: List[Dict[str, Any]] = []
    if not isinstance(comments, list) or max_depth < 1:
        return result

    for entry in comments:
        if not isinstance(entry, dict):
            continue
        comment_id = str(entry.get("id_code") or "").strip()
        if not comment_id:
            continue
        user = entry.get("user") or {}
        children = entry.get("children") or []
        result.append(
            {
                "id": comment_id,
                "parent_id": parent_id,
                "text": strip_html(str(entry.get("body_html") or "")),
                "author": str(user.get("username") or ""),
                "author_name": str(user.get("name") or ""),
                "created_at": iso_to_timestamp(entry.get("created_at")),
                "reply_count": len(children) if isinstance(children, list) else 0,
            }
        )
        if isinstance(children, list) and children and max_depth > 1:
            result.extend(
                flatten_comments(children, parent_id=comment_id, max_depth=max_depth - 1)
            )
    return result
