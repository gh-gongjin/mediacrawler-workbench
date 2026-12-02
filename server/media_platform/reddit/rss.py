# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Reddit RSS 通道。

Reddit 已对公开 JSON 接口做了 IP 级风控（未带令牌时一律 403），
但同一套内容的 Atom 订阅仍然可读，所以这里作为降级通道：

- 列表：``/search.rss``、``/r/<版块>/<排序>.rss``、``/user/<用户>/submitted.rss``
- 详情与评论：``/comments/<帖子ID>/.rss``（首条是帖子，其余是评论）

RSS 的限流比 JSON 严格得多，同一 IP 大约 15 秒才能稳定取到一次，
所以这里的默认间隔是 15 秒，命中 429 再退避 20 秒重试。
"""

from __future__ import annotations

import asyncio
import html as html_lib
import re
import time
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree

from tools import utils
from tools.httpx_util import make_async_client

from .client import DEFAULT_USER_AGENT, RedditFetchError

ATOM_NS = "{http://www.w3.org/2005/Atom}"
DEFAULT_RSS_INTERVAL = 15.0
RSS_BACKOFF_SEC = 20.0
MAX_ATTEMPTS = 4
# Reddit 在限流响应里给出 x-ratelimit-reset：距离下一次请求允许还差多少秒
RATELIMIT_RESET_HEADER = "x-ratelimit-reset"
RATELIMIT_MARGIN = 1.0

_IMG_SRC_PATTERN = re.compile(r"<img[^>]+src=\"([^\"]+)\"", re.IGNORECASE)
_TAG_PATTERN = re.compile(r"<[^>]+>")
# 作者名形如 /u/name 或 /user/name，只去掉前缀，不要把名字里以 u 开头的字母也吃掉
_AUTHOR_PREFIX_PATTERN = re.compile(r"^/+(?:u|user)/", re.IGNORECASE)


class RedditRssError(RedditFetchError):
    """Reddit RSS 抓取失败"""


def _plain_text(html_content: str) -> str:
    """把 RSS content 里的 HTML 片段转成纯文本。"""
    if not html_content:
        return ""
    text = _TAG_PATTERN.sub(" ", html_content)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_timestamp(value: str) -> int:
    """把 Atom 的 ISO 时间戳转成 epoch 秒。"""
    text = (value or "").strip()
    if not text:
        return 0
    from datetime import datetime

    normalized = text.replace("Z", "+00:00")
    try:
        return int(datetime.fromisoformat(normalized).timestamp())
    except ValueError:
        return 0


def _entry_link(entry: ElementTree.Element) -> str:
    for link in entry.findall(f"{ATOM_NS}link"):
        href = link.get("href") or ""
        if href:
            return href
    return ""


def _entry_text(entry: ElementTree.Element, tag: str) -> str:
    node = entry.find(f"{ATOM_NS}{tag}")
    return (node.text or "").strip() if node is not None and node.text else ""


def parse_atom_entries(xml_text: str) -> List[Dict[str, Any]]:
    """把 Atom feed 拆成归一化条目。

    帖子条目 id 形如 ``t3_abc123``，评论条目形如 ``t1_def456``，
    搜索订阅里还会有版块条目 ``t5_xyz``。
    """
    if not xml_text:
        return []
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise RedditRssError(f"RSS 响应不是合法 XML: {exc}") from exc

    entries: List[Dict[str, Any]] = []
    for entry in root.findall(f"{ATOM_NS}entry"):
        raw_id = _entry_text(entry, "id")
        kind = ""
        post_id = raw_id
        if raw_id.startswith("t3_"):
            kind = "t3"
            post_id = raw_id[3:]
        elif raw_id.startswith("t1_"):
            kind = "t1"
            post_id = raw_id[3:]
        elif raw_id.startswith("t5_"):
            kind = "t5"
            post_id = raw_id[3:]

        author_node = entry.find(f"{ATOM_NS}author")
        author = ""
        if author_node is not None:
            name_node = author_node.find(f"{ATOM_NS}name")
            if name_node is not None and name_node.text:
                author = _AUTHOR_PREFIX_PATTERN.sub("", name_node.text.strip())

        subreddit = ""
        for category in entry.findall(f"{ATOM_NS}category"):
            term = category.get("term") or ""
            if term:
                subreddit = term
                break

        content = _entry_text(entry, "content")
        cover_url = ""
        img_match = _IMG_SRC_PATTERN.search(content)
        if img_match:
            cover_url = html_lib.unescape(img_match.group(1))

        entries.append(
            {
                "id": post_id,
                "kind": kind,
                "title": _entry_text(entry, "title"),
                "content": content,
                "text": _plain_text(content),
                "author": author,
                "subreddit": subreddit,
                "created_utc": _parse_timestamp(_entry_text(entry, "updated")),
                "permalink": _entry_link(entry),
                "cover_url": cover_url,
            }
        )
    return entries


class RedditRssClient:
    """Reddit 的 Atom 订阅通道。"""

    BASE_URL = "https://www.reddit.com"

    def __init__(
        self,
        proxy: str = "",
        socket_timeout: int = 20,
        min_interval: float = DEFAULT_RSS_INTERVAL,
        user_agent: str = "",
        cookie: str = "",
    ):
        self.proxy = proxy or ""
        self.socket_timeout = socket_timeout
        self.min_interval = max(0.0, float(min_interval or DEFAULT_RSS_INTERVAL))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.cookie = (cookie or "").strip()
        self._last_request_at = 0.0
        self._next_allowed_at = 0.0
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/atom+xml, application/xml;q=0.9, */*;q=0.5",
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

    async def close(self) -> None:
        await self._client.aclose()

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

    async def _fetch_feed(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        query = {key: value for key, value in (params or {}).items() if value not in (None, "")}
        url = f"{self.BASE_URL}{path}"
        for attempt in range(MAX_ATTEMPTS):
            await self._throttle()
            try:
                response = await self._client.get(url, params=query)
            except Exception as exc:
                delay = RSS_BACKOFF_SEC * (attempt + 1)
                utils.logger.warning(
                    f"[RedditRssClient] 请求出错（{type(exc).__name__}），{delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            reset = self._apply_rate_limit(response)
            if response.status_code == 200:
                return response.text
            if response.status_code == 429:
                delay = reset if reset > 0 else RSS_BACKOFF_SEC * (attempt + 1)
                utils.logger.warning(
                    f"[RedditRssClient] RSS 触发限流，等待 {delay:.0f}s 后重试: {url}"
                )
                await asyncio.sleep(delay)
                continue
            raise RedditRssError(f"HTTP {response.status_code}: {url}")
        raise RedditRssError(f"RSS 连续限流，重试 {MAX_ATTEMPTS} 次仍未成功: {url}")

    async def _entries(
        self, path: str, params: Optional[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        xml_text = await self._fetch_feed(path, params)
        return parse_atom_entries(xml_text)

    @staticmethod
    def _post_ids(entries: List[Dict[str, Any]], limit: int) -> List[str]:
        """只留帖子条目；搜索订阅里前面还会有版块条目（t5_），要先过滤再截断。"""
        limit = max(1, int(limit))
        ids: List[str] = []
        for entry in entries:
            if entry.get("kind") != "t3" or not entry.get("id"):
                continue
            ids.append(entry["id"])
            if len(ids) >= limit:
                break
        return ids

    async def search_posts(
        self,
        keyword: str,
        limit: int,
        sort: str = "relevance",
        time_range: str = "week",
        page: int = 1,
    ) -> List[str]:
        if page > 1:
            utils.logger.warning("[RedditRssClient] RSS 不支持翻页，忽略起始页设置")
        entries = await self._entries(
            "/search.rss",
            {"q": keyword, "sort": sort, "t": time_range},
        )
        return self._post_ids(entries, limit)

    async def subreddit_posts(
        self, subreddit: str, limit: int, sort: str = "new", page: int = 1
    ) -> List[str]:
        if page > 1:
            utils.logger.warning("[RedditRssClient] RSS 不支持翻页，忽略起始页设置")
        entries = await self._entries(f"/r/{subreddit}/{sort}.rss", {})
        return self._post_ids(entries, limit)

    async def user_posts(self, username: str, limit: int, page: int = 1) -> List[str]:
        if page > 1:
            utils.logger.warning("[RedditRssClient] RSS 不支持翻页，忽略起始页设置")
        entries = await self._entries(f"/user/{username}/submitted.rss", {})
        return self._post_ids(entries, limit)

    async def post_detail(
        self, post_id: str, comment_limit: int = 0, comment_depth: int = 3
    ) -> Dict[str, Any]:
        entries = await self._entries(f"/comments/{post_id}/.rss", {})
        post: Dict[str, Any] = {}
        comments: List[Dict[str, Any]] = []
        for entry in entries:
            if entry.get("kind") == "t3" and not post:
                post = _to_post(entry)
            elif entry.get("kind") == "t1":
                comments.append(_to_comment(entry))
        if comment_limit:
            comments = comments[:comment_limit]
        return {"post": post, "comments": comments}


def _to_post(entry: Dict[str, Any]) -> Dict[str, Any]:
    """把 RSS 条目转成与 JSON 接口同形的帖子数据。"""
    cover_url = entry.get("cover_url") or ""
    preview: Dict[str, Any] = {}
    if cover_url:
        preview = {"images": [{"source": {"url": cover_url}}]}
    text = entry.get("text") or ""
    # 外链帖的 RSS 正文是「submitted by ... to ... [link] [comments]」，正文帖则是 SC_OFF 包裹的原文
    is_self = "submitted by" not in text[:200]
    return {
        "id": entry.get("id") or "",
        "title": entry.get("title") or "",
        "selftext": text if is_self else "",
        "author": entry.get("author") or "",
        "subreddit": entry.get("subreddit") or "",
        "created_utc": entry.get("created_utc") or 0,
        "score": 0,
        "ups": 0,
        "upvote_ratio": 0,
        "num_comments": 0,
        "domain": "reddit.com",
        "permalink": entry.get("permalink") or "",
        "is_self": is_self,
        "is_video": False,
        "over_18": False,
        "preview": preview,
        "media": {},
        "media_metadata": {},
        "thumbnail": cover_url,
    }


def _to_comment(entry: Dict[str, Any]) -> Dict[str, Any]:
    """把 RSS 条目转成与 JSON 接口同形的评论数据。"""
    return {
        "id": entry.get("id") or "",
        # RSS 的评论是平铺的，拿不到父评论，统一记成一级评论
        "parent_id": "0",
        "body": entry.get("text") or "",
        "author": entry.get("author") or "",
        "created_utc": entry.get("created_utc") or 0,
        "score": 0,
        "reply_count": 0,
        "permalink": entry.get("permalink") or "",
        "subreddit": entry.get("subreddit") or "",
    }
