# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Bluesky 客户端：走公开 AppView 的 XRPC 接口读账号、帖子与评论。

公开 AppView 的读接口不需要登录态也不需要申请应用，只有搜索接口要鉴权，
所以这里只覆盖账号主页、作者作品流和帖子楼中楼。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional, Tuple

from tools import utils
from tools.httpx_util import make_async_client

from .helpers import iso_to_timestamp

DEFAULT_USER_AGENT = "media-workbench:0.1 (bluesky collector)"
MAX_PAGE_SIZE = 100
# 转发项过滤后可能要连翻好几页才凑够上限
MAX_FEED_PAGES = 10
# 作者主页流里标记转发项的类型
REPOST_REASON_TYPE = "app.bsky.feed.defs#reasonRepost"


class BlueskyFetchError(Exception):
    """Bluesky 接口抓取失败"""


class BlueskyClient:
    def __init__(
        self,
        proxy: str = "",
        socket_timeout: int = 20,
        min_interval: float = 0.5,
        user_agent: str = DEFAULT_USER_AGENT,
        base_url: str = "https://public.api.bsky.app",
    ):
        self.proxy = proxy or ""
        self.socket_timeout = socket_timeout
        self.min_interval = max(0.0, float(min_interval))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.base_url = (base_url or "https://public.api.bsky.app").rstrip("/")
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

    async def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.min_interval:
            await asyncio.sleep(self.min_interval - elapsed)
        self._last_request_at = time.monotonic()

    async def _get(self, path: str, params: Dict[str, Any]) -> Any:
        query = {key: value for key, value in params.items() if value not in (None, "")}
        url = f"{self.base_url}{path}"
        last_status = 0

        for attempt in range(3):
            await self._throttle()
            try:
                response = await self._client.get(url, params=query)
            except Exception as exc:
                delay = 3.0 * (attempt + 1)
                utils.logger.warning(
                    f"[BlueskyClient] 请求出错（{type(exc).__name__}），{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            last_status = response.status_code
            if response.status_code == 429:
                delay = 5.0 * (attempt + 1)
                utils.logger.warning(f"[BlueskyClient] 触发限流，等待 {delay:.0f}s 后重试: {url}")
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 400:
                raise BlueskyFetchError(f"HTTP {response.status_code}: {url}")
            try:
                return response.json()
            except ValueError as exc:
                raise BlueskyFetchError(f"响应不是合法 JSON: {url}") from exc
        raise BlueskyFetchError(f"连续请求失败（最后状态 {last_status}），已重试 3 次: {url}")

    # ------------------------------------------------------------------ 采集

    async def get_profile(self, actor: str) -> Dict[str, Any]:
        """取账号资料。"""
        payload = await self._get("/xrpc/app.bsky.actor.getProfile", {"actor": actor})
        return payload if isinstance(payload, dict) else {}

    async def get_author_feed(
        self, actor: str, limit: int, cursor: str = ""
    ) -> Tuple[List[Dict[str, Any]], str]:
        """取账号发布的作品，返回 (帖子列表, 下一页游标)。

        作者主页流里混着转发：转发项带 reasonRepost 标记，作者是原作者而不是本账号，
        采集"某个创作者的作品"时要把它们剔掉。剔掉之后一页常常不够数，
        所以要带着游标继续翻页，直到攒够 limit 条或流被翻完。
        """
        limit = max(1, int(limit))
        collected: List[Dict[str, Any]] = []
        next_cursor = cursor

        for _page in range(MAX_FEED_PAGES):
            raw, page_cursor = await self._get_author_feed_page(actor, limit, next_cursor)
            for post in raw:
                collected.append(post)
                if len(collected) >= limit:
                    return collected[:limit], page_cursor
            if not page_cursor or not raw:
                break
            next_cursor = page_cursor

        return collected, next_cursor

    async def _get_author_feed_page(
        self, actor: str, limit: int, cursor: str
    ) -> Tuple[List[Dict[str, Any]], str]:
        """取一页作者主页流，剔掉转发项。"""
        page_size = max(1, min(int(limit), MAX_PAGE_SIZE))
        params: Dict[str, Any] = {"actor": actor, "limit": page_size}
        if cursor:
            params["cursor"] = cursor
        payload = await self._get("/xrpc/app.bsky.feed.getAuthorFeed", params)
        if not isinstance(payload, dict):
            return [], ""
        feed = payload.get("feed") or []
        posts: List[Dict[str, Any]] = []
        for item in feed:
            if not isinstance(item, dict):
                continue
            reason = item.get("reason") or {}
            if str(reason.get("$type") or "") == REPOST_REASON_TYPE:
                continue
            post = item.get("post")
            if isinstance(post, dict):
                posts.append(post)
        return posts, str(payload.get("cursor") or "")

    async def get_post_thread(
        self, uri: str, depth: int = 2
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """取帖子详情与楼中楼评论，返回 (帖子, 摊平后的评论列表)。"""
        params: Dict[str, Any] = {"uri": uri}
        if depth:
            params["depth"] = max(1, int(depth))
        payload = await self._get("/xrpc/app.bsky.feed.getPostThread", params)
        thread = (payload or {}).get("thread") or {} if isinstance(payload, dict) else {}
        post = thread.get("post") or {}
        comments = flatten_replies(thread.get("replies") or [])
        return post, comments


def rkey_of(uri: str) -> str:
    """从 at:// 记录地址里取记录键（帖子/评论的唯一短码）。"""
    text = str(uri or "").strip()
    return text.rsplit("/", 1)[-1] if text else ""


def flatten_replies(replies: Any, parent_rkey: str = "0") -> List[Dict[str, Any]]:
    """把 Bluesky 的嵌套回复树摊平成带 parent_id 的列表。

    接口返回的记录键不在独立字段里，只在 uri 的末段；
    父评论同理在 record.reply.parent.uri 的末段，取不到时退回树里的上级。
    """
    result: List[Dict[str, Any]] = []
    if not isinstance(replies, list):
        return result

    for entry in replies:
        if not isinstance(entry, dict):
            continue
        post = entry.get("post")
        if not isinstance(post, dict):
            continue
        uri = str(post.get("uri") or "")
        rkey = rkey_of(uri)
        if not rkey:
            continue
        record = post.get("record") or {}
        reply_ref = record.get("reply") or {}
        parent_ref = reply_ref.get("parent") or {}
        own_parent = rkey_of(parent_ref.get("uri")) or parent_rkey
        result.append(
            {
                "id": rkey,
                "parent_id": own_parent or "0",
                "text": str(record.get("text") or ""),
                "author": str((post.get("author") or {}).get("handle") or ""),
                "author_did": str((post.get("author") or {}).get("did") or ""),
                "created_at": iso_to_timestamp(record.get("createdAt") or post.get("createdAt")),
                "like_count": int(post.get("likeCount") or 0),
                "reply_count": int(post.get("replyCount") or 0),
                "uri": uri,
            }
        )
        children = entry.get("replies")
        if children:
            result.extend(flatten_replies(children, parent_rkey=rkey))
    return result
