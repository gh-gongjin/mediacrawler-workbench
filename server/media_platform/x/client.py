# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""X（Twitter）接口客户端：twscrape + 账号池（Cookie 登录）。

X 的 GraphQL 接口全部要求登录，所以这里把用户粘贴的 Cookie 写进
twscrape 的账号池（``data/.runtime/x_accounts.db``），再由 twscrape
负责请求签名、限流轮换与重试。
"""

from __future__ import annotations

import asyncio
import calendar
import json
from pathlib import Path
from typing import Dict, List, Optional

import paths
from tools import utils
from twscrape import API, GqlFeaturesOutdatedError, NoAccountError
from twscrape.http import ConnectError, HttpError, HttpStatusError

from .helpers import cookie_account_label, parse_cookie_string

# 一份可用的 X 登录态至少要有这两个 Cookie
REQUIRED_COOKIES = ("auth_token", "ct0")
ACCOUNTS_DB_NAME = "x_accounts.db"
# 校验登录态时读的账号：X 官方账号，一定存在
PROBE_LOGIN = "x"


class XFetchError(Exception):
    """X 请求失败"""


class XAuthError(XFetchError):
    """X 登录态缺失或失效"""


def _to_timestamp(value) -> int:
    if value is None:
        return 0
    return int(calendar.timegm(value.utctimetuple()))


def _user_to_dict(user) -> Dict:
    return {
        "id": str(user.id),
        "username": str(user.username or ""),
        "displayname": str(user.displayname or ""),
        "description": str(user.rawDescription or ""),
        "followers": int(user.followersCount or 0),
        "statuses": int(user.statusesCount or 0),
        "protected": bool(user.protected),
        "profile_url": f"https://x.com/{user.username}",
    }


def _tweet_to_dict(tweet) -> Dict:
    media = tweet.media
    quoted = tweet.quotedTweet
    return {
        "id": str(tweet.id_str),
        "url": str(tweet.url or ""),
        "created_at": _to_timestamp(tweet.date),
        "lang": str(tweet.lang or ""),
        "text": str(tweet.rawContent or ""),
        "hashtags": [str(tag) for tag in tweet.hashtags or []],
        "liked": int(tweet.likeCount or 0),
        "replies": int(tweet.replyCount or 0),
        "retweets": int(tweet.retweetCount or 0),
        "quotes": int(tweet.quoteCount or 0),
        "views": int(tweet.viewCount or 0),
        "in_reply_to_id": str(tweet.inReplyToTweetId or ""),
        "is_retweet": tweet.retweetedTweet is not None,
        "quoted": {"url": str(quoted.url or "")} if quoted else None,
        "links": [
            {"url": str(link.url or ""), "short": str(link.tcourl or "")}
            for link in tweet.links or []
        ],
        "user": _user_to_dict(tweet.user),
        "media": {
            "photos": [{"url": str(photo.url or "")} for photo in media.photos],
            "videos": [
                {
                    "thumbnailUrl": str(video.thumbnailUrl or ""),
                    "variants": [
                        {
                            "url": str(variant.url or ""),
                            "bitrate": int(variant.bitrate or 0),
                            "contentType": str(variant.contentType or ""),
                        }
                        for variant in video.variants
                    ],
                }
                for video in media.videos
            ],
            "animated": [
                {
                    "videoUrl": str(item.videoUrl or ""),
                    "thumbnailUrl": str(item.thumbnailUrl or ""),
                }
                for item in media.animated
            ],
        },
    }


class XClient:
    """对 twscrape 的薄封装：Cookie 登录、错误翻译、结果转成普通字典。"""

    def __init__(
        self,
        cookie: str = "",
        proxy: Optional[str] = None,
        request_timeout: int = 60,
        accounts_db_path: str = "",
    ):
        self._cookie = (cookie or "").strip()
        self._proxy = (proxy or "").strip()
        self._timeout = max(10, int(request_timeout or 60))
        self._accounts_db_path = (accounts_db_path or "").strip()
        self._api: Optional[API] = None
        self._logged_in = False

    @property
    def proxy(self) -> Optional[str]:
        return self._proxy or None

    @property
    def is_logged_in(self) -> bool:
        return self._logged_in

    async def connect(self) -> None:
        """把 Cookie 写进账号池并校验一次登录态。"""
        if not self._cookie:
            return

        cookies = parse_cookie_string(self._cookie)
        missing = [name for name in REQUIRED_COOKIES if not cookies.get(name)]
        if missing:
            raise XAuthError(
                "Cookie 里缺少 " + " 和 ".join(missing) + "，"
                "X 的采集需要登录后的 auth_token 与 ct0"
            )

        db_path = self._resolve_db_path()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._api = API(
            str(db_path),
            proxy=self.proxy,
            raise_when_no_account=True,
            wait_timeout=0,
        )
        label = cookie_account_label(cookies)
        try:
            await self._api.pool.add_account_cookies(label, json.dumps(cookies))
        except Exception as exc:  # noqa: BLE001 - 账号池写库失败按登录失败报
            raise XAuthError(f"保存 X 登录态失败: {exc}") from exc

        try:
            probe = await self._translate(self._api.user_by_login(PROBE_LOGIN))
        except XFetchError as exc:
            raise XAuthError(str(exc)) from exc
        if probe is None:
            raise XAuthError(
                "X 登录 Cookie 没有被接受（可能已过期），请在「平台配置」里重新粘贴"
            )
        self._logged_in = True

    async def close(self) -> None:
        """twscrape 每次请求自开连接，账号池是文件，没有要关的句柄。"""
        self._api = None
        self._logged_in = False

    # ------------------------------------------------------------------ 读取

    async def fetch_user(self, username: str) -> Dict:
        user = await self._translate(self._require_api().user_by_login(username))
        if user is None:
            raise XFetchError(f"账号不存在或已不可见: {username}")
        return _user_to_dict(user)

    async def fetch_user_by_id(self, user_id: str) -> Dict:
        user = await self._translate(self._require_api().user_by_id(int(user_id)))
        if user is None:
            raise XFetchError(f"账号不存在或已不可见: {user_id}")
        return _user_to_dict(user)

    async def fetch_user_tweets(self, user_id: str, limit: int) -> List[Dict]:
        limit = max(1, limit)
        tweets = await self._collect(
            self._require_api().user_tweets(int(user_id), limit=limit), limit
        )
        return [_tweet_to_dict(tweet) for tweet in tweets]

    async def fetch_tweet(self, tweet_id: str) -> Dict:
        tweet = await self._translate(self._require_api().tweet_details(int(tweet_id)))
        if tweet is None:
            raise XFetchError(f"推文不存在、已删除或不可见: {tweet_id}")
        return _tweet_to_dict(tweet)

    async def fetch_replies(self, tweet_id: str, limit: int) -> List[Dict]:
        limit = max(1, limit)
        tweets = await self._collect(
            self._require_api().tweet_replies(int(tweet_id), limit=limit), limit
        )
        return [_tweet_to_dict(tweet) for tweet in tweets]

    async def search(self, keyword: str, limit: int) -> List[Dict]:
        limit = max(1, limit)
        tweets = await self._collect(
            self._require_api().search(keyword, limit=limit), limit
        )
        return [_tweet_to_dict(tweet) for tweet in tweets]

    # ------------------------------------------------------------------ 内部

    async def _collect(self, source, limit: int) -> List:
        """把 twscrape 的异步生成器读成列表。

        search / tweet_replies / user_tweets 都是异步生成器，直接丢给
        ``asyncio.wait_for`` 会报 "an asyncio.Future, a coroutine or an
        awaitable is required"，评论与搜索因此一条都取不到。读到 limit 条
        就停并关掉生成器，别让它继续翻页发请求。
        """

        async def drain() -> List:
            items: List = []
            try:
                async for item in source:
                    items.append(item)
                    if len(items) >= limit:
                        break
            finally:
                aclose = getattr(source, "aclose", None)
                if aclose is not None:
                    await aclose()
            return items

        return await self._translate(drain())

    def _resolve_db_path(self) -> Path:
        if self._accounts_db_path:
            return Path(self._accounts_db_path)
        return paths.RUNTIME_DIR / ACCOUNTS_DB_NAME

    def _require_api(self) -> API:
        if self._api is None:
            raise XAuthError(
                "X 的采集需要登录 Cookie：请在采集页或「平台配置」里填入"
                "包含 auth_token 与 ct0 的 Cookie"
            )
        return self._api

    async def _translate(self, awaitable):
        """执行 twscrape 调用并翻译错误；重试与限流轮换由 twscrape 负责。"""
        try:
            return await asyncio.wait_for(awaitable, timeout=self._timeout)
        except XFetchError:
            raise
        except NoAccountError as exc:
            raise XAuthError(
                "X 没有可用账号：Cookie 可能已失效，或账号正在限流，"
                "请稍后重试并在「平台配置」里更新 Cookie"
            ) from exc
        except asyncio.TimeoutError as exc:
            raise XFetchError(f"X 请求超时（{self._timeout}s）") from exc
        except GqlFeaturesOutdatedError as exc:
            raise XFetchError(
                "X 接口特性已变化，需要升级 twscrape 才能继续采集"
            ) from exc
        except HttpStatusError as exc:
            status = exc.response.status_code
            if status == 429:
                raise XFetchError("X 返回限流（429），请稍后再试") from exc
            if status in (401, 403):
                raise XAuthError(
                    "X 登录态被拒绝（401/403），请重新登录并更新 Cookie"
                ) from exc
            raise XFetchError(f"X 请求失败（HTTP {status}）") from exc
        except ConnectError as exc:
            raise XFetchError(f"连接 X 失败，请检查网络或代理: {exc}") from exc
        except HttpError as exc:
            raise XFetchError(f"X 请求失败: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - 采集不能因单次请求崩溃
            utils.logger.warning(f"[XClient] 未预期的错误: {type(exc).__name__}: {exc}")
            raise XFetchError(f"X 请求失败: {exc}") from exc
