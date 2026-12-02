# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Mastodon 客户端：走公开实例 API 读账号、动态与回复。

每个实例都有自己的 API，公开接口不需要登录态：
账号资料是 ``/api/v1/accounts/lookup``，账号动态是 ``/api/v1/accounts/<id>/statuses``，
动态详情是 ``/api/v1/statuses/<id>``，回复树是 ``/api/v1/statuses/<id>/context``，
标签动态是 ``/api/v1/timelines/tag/<标签>``。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

from tools import utils
from tools.httpx_util import make_async_client

from .helpers import iso_to_timestamp, normalize_instance, strip_html

DEFAULT_USER_AGENT = "media-workbench:0.1 (mastodon collector)"
MAX_PAGE_SIZE = 40


class MastodonFetchError(Exception):
    """Mastodon 接口抓取失败"""


class MastodonClient:
    """按实例域名发请求；同一个客户端可以服务多个实例。"""

    def __init__(
        self,
        proxy: str = "",
        socket_timeout: int = 20,
        min_interval: float = 0.5,
        user_agent: str = DEFAULT_USER_AGENT,
        default_instance: str = "https://mastodon.social",
    ):
        self.proxy = proxy or ""
        self.socket_timeout = socket_timeout
        self.min_interval = max(0.0, float(min_interval))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.default_instance = normalize_instance(default_instance) or "mastodon.social"
        self._last_request_at = 0.0
        self._client = make_async_client(
            proxy=self.proxy or None,
            timeout=self.socket_timeout,
            follow_redirects=True,
            headers={"User-Agent": self.user_agent, "Accept": "application/json"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------ 请求

    def resolve_instance(self, instance: str = "") -> str:
        """没指定实例时用默认实例。"""
        return normalize_instance(instance) or self.default_instance

    async def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.min_interval:
            await asyncio.sleep(self.min_interval - elapsed)
        self._last_request_at = time.monotonic()

    async def _request(
        self, instance: str, path: str, params: Optional[Dict[str, Any]] = None
    ) -> Any:
        query = {
            key: value
            for key, value in (params or {}).items()
            if value not in (None, "", [])
        }
        url = f"https://{self.resolve_instance(instance)}{path}"
        last_status = 0

        for attempt in range(3):
            await self._throttle()
            try:
                response = await self._client.get(url, params=query)
            except Exception as exc:
                delay = 3.0 * (attempt + 1)
                utils.logger.warning(
                    f"[MastodonClient] 请求出错（{type(exc).__name__}），{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            last_status = response.status_code
            if response.status_code == 429:
                delay = 5.0 * (attempt + 1)
                utils.logger.warning(f"[MastodonClient] 触发限流，等待 {delay:.0f}s 后重试: {url}")
                await asyncio.sleep(delay)
                continue
            if response.status_code in (401, 403):
                raise MastodonFetchError(f"HTTP {response.status_code} 需要登录态: {url}")
            if response.status_code == 404:
                raise MastodonFetchError(f"HTTP 404 接口没有这条数据: {url}")
            if response.status_code >= 400:
                raise MastodonFetchError(f"HTTP {response.status_code}: {url}")
            try:
                return response.json()
            except ValueError as exc:
                raise MastodonFetchError(f"响应不是合法 JSON: {url}") from exc
        raise MastodonFetchError(f"连续请求失败（最后状态 {last_status}），已重试 3 次: {url}")

    # ------------------------------------------------------------------ 采集

    async def lookup_account(self, username: str, instance: str = "") -> Dict[str, Any]:
        """按用户名查账号资料；账号在自己的实例上查最准。"""
        payload = await self._request(instance, "/api/v1/accounts/lookup", {"acct": username})
        return payload if isinstance(payload, dict) else {}

    async def list_account_statuses(
        self,
        account_id: str,
        instance: str = "",
        *,
        max_id: str = "",
        limit: int = MAX_PAGE_SIZE,
        exclude_replies: bool = False,
        exclude_reblogs: bool = True,
    ) -> List[Dict[str, Any]]:
        """翻账号的动态，旧一页用 max_id 接着往下翻。"""
        params: Dict[str, Any] = {"limit": max(1, min(int(limit), MAX_PAGE_SIZE))}
        if max_id:
            params["max_id"] = max_id
        if exclude_replies:
            params["exclude_replies"] = "true"
        if exclude_reblogs:
            params["exclude_reblogs"] = "true"
        payload = await self._request(
            instance, f"/api/v1/accounts/{account_id}/statuses", params
        )
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict)]

    async def list_tag_statuses(
        self,
        tag: str,
        instance: str = "",
        *,
        max_id: str = "",
        limit: int = MAX_PAGE_SIZE,
    ) -> List[Dict[str, Any]]:
        """翻标签动态（关键词采集走这条路）。"""
        params: Dict[str, Any] = {"limit": max(1, min(int(limit), MAX_PAGE_SIZE))}
        if max_id:
            params["max_id"] = max_id
        payload = await self._request(instance, f"/api/v1/timelines/tag/{tag}", params)
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict)]

    async def get_status(self, status_id: str, instance: str = "") -> Dict[str, Any]:
        """取动态详情。"""
        payload = await self._request(instance, f"/api/v1/statuses/{status_id}")
        return payload if isinstance(payload, dict) else {}

    async def get_context(self, status_id: str, instance: str = "") -> Dict[str, Any]:
        """取动态的上下文（上级链与回复）。"""
        payload = await self._request(instance, f"/api/v1/statuses/{status_id}/context")
        return payload if isinstance(payload, dict) else {}


def flatten_replies(
    statuses: Any, parent_id: str = "0", max_depth: int = 1
) -> List[Dict[str, Any]]:
    """把回复树摊平成带 parent_id 的列表。

    回复对象带 ``in_reply_to_id``，父级就是它；``max_depth`` 限制递归层数。
    """
    result: List[Dict[str, Any]] = []
    if not isinstance(statuses, list) or max_depth < 1:
        return result

    for entry in statuses:
        if not isinstance(entry, dict):
            continue
        status_id = str(entry.get("id") or "").strip()
        if not status_id:
            continue
        account = entry.get("account") or {}
        text = strip_html(str(entry.get("content") or ""))
        spoiler = str(entry.get("spoiler_text") or "").strip()
        if spoiler:
            text = f"{spoiler}\n{text}".strip()
        result.append(
            {
                "id": status_id,
                "parent_id": str(entry.get("in_reply_to_id") or parent_id or "0"),
                "text": text,
                "author": str(account.get("username") or ""),
                "author_name": str(account.get("display_name") or ""),
                "author_id": str(account.get("id") or ""),
                "author_acct": str(account.get("acct") or ""),
                "created_at": iso_to_timestamp(entry.get("created_at")),
                "like_count": int(entry.get("favourites_count") or 0),
                "reply_count": int(entry.get("replies_count") or 0),
            }
        )
        if max_depth > 1:
            result.extend(
                flatten_replies(
                    entry.get("replies") or [], parent_id=status_id, max_depth=max_depth - 1
                )
            )
    return result
