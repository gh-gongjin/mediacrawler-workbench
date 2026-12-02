# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Reddit 客户端：走官方 API 拿帖子列表、帖子详情与评论树。

两种鉴权方式：
- 配了 REDDIT_CLIENT_ID 时走 OAuth（oauth.reddit.com），凭据只从环境变量读；
- 没配凭据时退回公开 JSON 接口（www.reddit.com 的 .json 端点）。

Reddit 对匿名请求有频率限制，这里做了两件事：
- 每次请求之间保持最小间隔（默认 1 秒，符合官方建议的 QPM 上限）；
- 命中 429 时按 Retry-After 退避重试，而不是直接失败。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

from tools import utils
from tools.httpx_util import make_async_client

DEFAULT_USER_AGENT = "linux:media-workbench:0.1 (by /u/media-workbench)"
MAX_PAGE_SIZE = 100
ANON_BASE_URL = "https://www.reddit.com"
OAUTH_BASE_URL = "https://oauth.reddit.com"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
# Reddit 在限流响应里给出 x-ratelimit-reset：距离下一次请求允许还差多少秒
RATELIMIT_RESET_HEADER = "x-ratelimit-reset"
RATELIMIT_MARGIN = 1.0


class RedditFetchError(Exception):
    """Reddit 接口抓取失败"""


class RedditBlockedError(RedditFetchError):
    """Reddit 拒绝服务该请求（风控 403），需要换通道。"""


class RedditClient:
    def __init__(
        self,
        proxy: str = "",
        socket_timeout: int = 20,
        min_interval: float = 1.0,
        user_agent: str = DEFAULT_USER_AGENT,
        cookie: str = "",
        client_id: str = "",
        client_secret: str = "",
        refresh_token: str = "",
        rss_interval: float = 15.0,
    ):
        self.proxy = proxy or ""
        self.socket_timeout = socket_timeout
        self.min_interval = max(0.0, float(min_interval))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.cookie = (cookie or "").strip()
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.refresh_token = (refresh_token or "").strip()
        self.rss_interval = max(0.0, float(rss_interval))
        self._transport = "json"
        self._rss_client = None
        self._token = ""
        self._last_request_at = 0.0
        self._next_allowed_at = 0.0
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if self.cookie:
            headers["Cookie"] = self.cookie
        self._client = make_async_client(
            proxy=self.proxy or None,
            timeout=self.socket_timeout,
            follow_redirects=True,
            headers=headers,
        )

    @property
    def base_url(self) -> str:
        return OAUTH_BASE_URL if self._token else ANON_BASE_URL

    @property
    def has_oauth(self) -> bool:
        return bool(self.client_id)

    async def close(self) -> None:
        await self._client.aclose()
        if self._rss_client is not None:
            await self._rss_client.close()
            self._rss_client = None

    # ------------------------------------------------------------------ 鉴权

    async def _ensure_token(self) -> str:
        """换取 OAuth 令牌；没有凭据时返回空串，走公开 JSON 接口。"""
        if self._token:
            return self._token
        if not self.client_id:
            return ""

        attempts = []
        if self.refresh_token:
            attempts.append(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": self.refresh_token,
                }
            )
        attempts.append({"grant_type": "client_credentials"})

        last_error = ""
        for payload in attempts:
            try:
                response = await self._client.post(
                    TOKEN_URL,
                    data=payload,
                    auth=(self.client_id, self.client_secret),
                )
            except Exception as exc:  # 网络异常按换一种授权方式重试
                last_error = str(exc)
                continue
            if response.status_code >= 400:
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                continue
            try:
                data = response.json()
            except ValueError:
                last_error = "令牌响应不是合法 JSON"
                continue
            token = str(data.get("access_token") or "")
            if token:
                self._token = token
                utils.logger.info("[RedditClient] 已获取 OAuth 令牌，改用 oauth.reddit.com")
                return token
            last_error = "令牌响应里没有 access_token"
        raise RedditFetchError(f"获取 Reddit OAuth 令牌失败：{last_error}")

    # ------------------------------------------------------------------ 请求

    async def _throttle(self) -> None:
        now = time.monotonic()
        if now < self._next_allowed_at:
            await asyncio.sleep(self._next_allowed_at - now)
        self._next_allowed_at = time.monotonic() + self.min_interval

    def _apply_rate_limit(self, response) -> float:
        """按响应里的 x-ratelimit-reset 安排下一次请求的时间，返回该等待秒数。"""
        raw = response.headers.get(RATELIMIT_RESET_HEADER) or ""
        try:
            reset = float(raw)
        except ValueError:
            return 0.0
        if reset <= 0:
            return 0.0
        deadline = time.monotonic() + reset + RATELIMIT_MARGIN
        self._next_allowed_at = max(self._next_allowed_at, deadline)
        return reset

    async def _request_json(self, path: str, params: Dict[str, Any]) -> Any:
        query = {key: value for key, value in params.items() if value not in (None, "")}
        query.setdefault("raw_json", 1)
        url = f"{self.base_url}{path}"
        last_status = 0

        for attempt in range(3):
            await self._throttle()
            token = await self._ensure_token()
            url = f"{self.base_url}{path}"
            headers = {"Authorization": f"bearer {token}"} if token else {}
            try:
                response = await self._client.get(url, params=query, headers=headers)
            except Exception as exc:
                delay = 5.0 * (attempt + 1)
                utils.logger.warning(
                    f"[RedditClient] 请求出错（{type(exc).__name__}），{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            last_status = response.status_code
            reset = self._apply_rate_limit(response)
            if response.status_code == 401 and token:
                # 令牌过期或失效，重新换取后再试
                utils.logger.warning("[RedditClient] OAuth 令牌失效，重新换取")
                self._token = ""
                continue
            if response.status_code == 429:
                retry_after = response.headers.get("retry-after") or ""
                delay = float(retry_after) if retry_after.isdigit() else (reset or 5.0 * (attempt + 1))
                utils.logger.warning(
                    f"[RedditClient] 触发限流，等待 {delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 400:
                if response.status_code == 403:
                    raise RedditBlockedError(f"HTTP 403（被风控拦截）: {url}")
                raise RedditFetchError(f"HTTP {response.status_code}: {url}")
            try:
                return response.json()
            except ValueError as exc:
                raise RedditFetchError(f"响应不是合法 JSON: {url}") from exc
        raise RedditFetchError(f"连续请求失败（最后状态 {last_status}），已重试 3 次: {url}")

    async def _listing_page(
        self, path: str, params: Dict[str, Any], page: int, page_size: int
    ) -> List[Dict]:
        """按 after 游标翻页，返回指定页的子条目。"""
        page = max(1, int(page))
        page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
        children: List[Dict] = []
        after: Optional[str] = None

        for _ in range(page):
            query = dict(params)
            query["limit"] = page_size
            if after:
                query["after"] = after
            payload = await self._request_json(path, query)
            listing = payload.get("data", {}) if isinstance(payload, dict) else {}
            children = listing.get("children", []) or []
            after = listing.get("after")
            if not after:
                break
        return children

    @staticmethod
    def _post_ids(children: List[Dict]) -> List[str]:
        ids: List[str] = []
        for child in children:
            if child.get("kind") != "t3":
                continue
            post_id = str((child.get("data") or {}).get("id") or "").strip()
            if post_id:
                ids.append(post_id)
        return ids

    # ------------------------------------------------------------------ 通道

    def _rss(self):
        """按需创建 RSS 降级通道。"""
        if self._rss_client is None:
            from .rss import RedditRssClient

            self._rss_client = RedditRssClient(
                proxy=self.proxy,
                socket_timeout=self.socket_timeout,
                min_interval=self.rss_interval,
                user_agent=self.user_agent,
                cookie=self.cookie,
            )
        return self._rss_client

    def _switch_to_rss(self) -> None:
        """JSON 接口被风控时降级到 RSS。"""
        self._transport = "rss"
        utils.logger.warning(
            "[RedditClient] JSON 接口被 Reddit 风控拦截（403），改用 RSS 通道；"
            "RSS 限流严格，单次请求间隔约 15 秒"
        )

    # ------------------------------------------------------------------ 采集

    async def search_posts(
        self,
        keyword: str,
        limit: int,
        sort: str = "relevance",
        time_range: str = "week",
        page: int = 1,
    ) -> List[str]:
        """按关键词搜索帖子，返回帖子 ID 列表。"""
        if self._transport == "rss":
            return await self._rss().search_posts(
                keyword, limit, sort=sort, time_range=time_range, page=page
            )
        try:
            return await self._search_posts_json(keyword, limit, sort, time_range, page)
        except RedditBlockedError:
            self._switch_to_rss()
            return await self._rss().search_posts(
                keyword, limit, sort=sort, time_range=time_range, page=page
            )

    async def _search_posts_json(
        self,
        keyword: str,
        limit: int,
        sort: str = "relevance",
        time_range: str = "week",
        page: int = 1,
    ) -> List[str]:
        limit = max(1, int(limit))
        page_size = min(limit, MAX_PAGE_SIZE)
        children = await self._listing_page(
            "/search.json",
            {"q": keyword, "sort": sort, "t": time_range, "type": "link"},
            page=page,
            page_size=page_size,
        )
        return self._post_ids(children)[:limit]

    async def subreddit_posts(
        self, subreddit: str, limit: int, sort: str = "new", page: int = 1
    ) -> List[str]:
        """按版块拉取帖子，返回帖子 ID 列表。"""
        if self._transport == "rss":
            return await self._rss().subreddit_posts(subreddit, limit, sort=sort, page=page)
        try:
            return await self._subreddit_posts_json(subreddit, limit, sort, page)
        except RedditBlockedError:
            self._switch_to_rss()
            return await self._rss().subreddit_posts(subreddit, limit, sort=sort, page=page)

    async def _subreddit_posts_json(
        self, subreddit: str, limit: int, sort: str = "new", page: int = 1
    ) -> List[str]:
        limit = max(1, int(limit))
        page_size = min(limit, MAX_PAGE_SIZE)
        children = await self._listing_page(
            f"/r/{subreddit}/{sort}.json",
            {},
            page=page,
            page_size=page_size,
        )
        return self._post_ids(children)[:limit]

    async def user_posts(self, username: str, limit: int, page: int = 1) -> List[str]:
        """按用户拉取其发布的帖子，返回帖子 ID 列表。"""
        if self._transport == "rss":
            return await self._rss().user_posts(username, limit, page=page)
        try:
            return await self._user_posts_json(username, limit, page)
        except RedditBlockedError:
            self._switch_to_rss()
            return await self._rss().user_posts(username, limit, page=page)

    async def _user_posts_json(self, username: str, limit: int, page: int = 1) -> List[str]:
        limit = max(1, int(limit))
        page_size = min(limit, MAX_PAGE_SIZE)
        children = await self._listing_page(
            f"/user/{username}/submitted.json",
            {},
            page=page,
            page_size=page_size,
        )
        return self._post_ids(children)[:limit]

    async def post_detail(
        self, post_id: str, comment_limit: int = 0, comment_depth: int = 3
    ) -> Dict[str, Any]:
        """取帖子详情与评论树。"""
        if self._transport == "rss":
            return await self._rss().post_detail(
                post_id, comment_limit=comment_limit, comment_depth=comment_depth
            )
        try:
            return await self._post_detail_json(post_id, comment_limit, comment_depth)
        except RedditBlockedError:
            self._switch_to_rss()
            return await self._rss().post_detail(
                post_id, comment_limit=comment_limit, comment_depth=comment_depth
            )

    async def _post_detail_json(
        self, post_id: str, comment_limit: int = 0, comment_depth: int = 3
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"limit": max(0, int(comment_limit)) or 100}
        if comment_limit:
            params["depth"] = max(1, int(comment_depth))
        payload = await self._request_json(f"/comments/{post_id}.json", params)

        post_data: Dict[str, Any] = {}
        comments: List[Dict] = []
        if isinstance(payload, list):
            for listing in payload:
                if not isinstance(listing, dict):
                    continue
                children = (listing.get("data") or {}).get("children") or []
                for child in children:
                    kind = child.get("kind")
                    data = child.get("data") or {}
                    if kind == "t3" and not post_data:
                        post_data = data
                    elif kind == "t1":
                        comments.extend(flatten_comments([child], data.get("link_id", "")))
        return {"post": post_data, "comments": comments}


def flatten_comments(children: List[Dict], link_fullname: str) -> List[Dict]:
    """把 Reddit 嵌套评论树摊平成带 parent_id 的列表。"""
    result: List[Dict] = []
    for child in children:
        if child.get("kind") != "t1":
            continue
        data = child.get("data") or {}
        replies = data.get("replies")
        reply_children = []
        if isinstance(replies, dict):
            reply_children = (replies.get("data") or {}).get("children") or []

        parent_id = str(data.get("parent_id") or "")
        if not parent_id or parent_id == link_fullname or parent_id.startswith("t3_"):
            parent_id = "0"
        elif parent_id.startswith("t1_"):
            parent_id = parent_id[3:]
        else:
            parent_id = "0"

        result.append(
            {
                "id": str(data.get("id") or ""),
                "parent_id": parent_id,
                "body": str(data.get("body") or ""),
                "author": str(data.get("author") or ""),
                "created_utc": int(data.get("created_utc") or 0),
                "score": int(data.get("score") or 0),
                "reply_count": len(reply_children),
                "permalink": str(data.get("permalink") or ""),
                "subreddit": str(data.get("subreddit") or ""),
            }
        )
        if reply_children:
            result.extend(flatten_comments(reply_children, link_fullname))
    return result


def extract_media(data: Dict[str, Any]) -> Dict[str, str]:
    """从帖子数据里抽出封面图与视频直链。"""
    cover_url = ""
    thumbnail = str(data.get("thumbnail") or "")
    if thumbnail.startswith("http"):
        cover_url = thumbnail

    if not cover_url:
        images = (data.get("preview") or {}).get("images") or []
        if images:
            source = (images[0] or {}).get("source") or {}
            if source.get("url", "").startswith("http"):
                cover_url = source["url"]

    if not cover_url:
        metadata = data.get("media_metadata") or {}
        for item in metadata.values():
            candidate = (item.get("s") or {}).get("u") or ""
            if candidate.startswith("http"):
                cover_url = candidate
                break

    video_url = ""
    reddit_video = (data.get("media") or {}).get("reddit_video") or {}
    if reddit_video.get("fallback_url", "").startswith("http"):
        video_url = reddit_video["fallback_url"]

    external_url = str(data.get("url") or "")
    if not video_url and data.get("is_video") and external_url.endswith(".mp4"):
        video_url = external_url

    return {"cover_url": cover_url, "video_url": video_url}
