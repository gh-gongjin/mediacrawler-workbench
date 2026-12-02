# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""X（Twitter）采集器：不启动浏览器，用 twscrape 读推文。

X 的搜索、详情与创作者三个入口都要登录，Cookie（auth_token 与 ct0）
由采集页或「平台配置」提供；没有 Cookie 时直接提示，不做无效请求。
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import x as x_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import XAuthError, XClient, XFetchError
from .helpers import (
    XInputError,
    build_profile_url,
    build_tweet_url,
    extract_tweet_id,
    parse_creator_input,
    split_inputs,
)
from .parser import collect_medias, expand_text, post_type_of, quote_url, tweet_title

PLATFORM_CODE = "x"


class XCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[XClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "X_PROXY", ""))
        utils.logger.info(f"[XCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = XClient(
            cookie=getattr(config, "COOKIES", "") or "",
            proxy=proxy,
            request_timeout=getattr(config, "X_TIMEOUT", 60),
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            try:
                await self.client.connect()
            except XAuthError as exc:
                utils.logger.error(f"[XCrawler.start] {exc}")
                return
            if not self.client.is_logged_in:
                utils.logger.error(
                    "[XCrawler.start] 未登录：X 的搜索、详情与创作者采集都需要登录 Cookie，"
                    "请在采集页或「平台配置」里填入 auth_token 与 ct0"
                )
                return
            utils.logger.info("[XCrawler.start] 登录态: 已登录")
            if config.CRAWLER_TYPE == "search":
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_tweets(config.X_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_tweets(config.X_CREATOR_ID_LIST)
            else:
                utils.logger.warning(f"[XCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}")
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[XCrawler.start] X Crawler finished ...")

    async def search(self):
        """按关键词搜索最新推文。"""
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        keywords = split_inputs(config.KEYWORDS)
        if not keywords:
            utils.logger.warning("[XCrawler.search] 未提供关键词")
            return
        for keyword in keywords:
            source_keyword_var.set(keyword)
            utils.logger.info(f"[XCrawler.search] 关键词: {keyword}, 上限: {limit}")
            try:
                tweets = await self.client.search(keyword, limit)
            except XFetchError as exc:
                utils.logger.error(f"[XCrawler.search] 关键词 {keyword} 搜索失败: {exc}")
                continue
            for tweet in tweets:
                await self._process_tweet(tweet)

    async def get_creator_tweets(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[XCrawler.get_creator_tweets] 未提供账号")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                kind, value = parse_creator_input(creator_input)
            except XInputError as exc:
                utils.logger.error(f"[XCrawler.get_creator_tweets] {exc}")
                continue
            source_keyword_var.set(f"@{value}" if kind == "username" else value)
            try:
                if kind == "id":
                    user = await self.client.fetch_user_by_id(value)
                else:
                    user = await self.client.fetch_user(value)
            except XFetchError as exc:
                utils.logger.error(f"[XCrawler.get_creator_tweets] {exc}")
                continue
            username = str(user.get("username") or value)
            utils.logger.info(
                f"[XCrawler.get_creator_tweets] 账号: @{username}, "
                f"作品数: {user.get('statuses', 0)}, 上限: {limit}"
            )
            try:
                tweets = await self.client.fetch_user_tweets(str(user.get("id") or ""), limit)
            except XFetchError as exc:
                utils.logger.error(f"[XCrawler.get_creator_tweets] {exc}")
                continue
            for tweet in tweets:
                if tweet.get("is_retweet"):
                    # 转发不是本人作品
                    continue
                await self._process_tweet(tweet)

    async def get_specified_tweets(self, tweet_inputs: List[str]):
        if not tweet_inputs:
            utils.logger.warning("[XCrawler.get_specified_tweets] 未提供推文地址")
            return
        for tweet_input in tweet_inputs:
            try:
                tweet_id = extract_tweet_id(tweet_input)
            except XInputError as exc:
                utils.logger.error(f"[XCrawler.get_specified_tweets] {exc}")
                continue
            source_keyword_var.set(build_tweet_url(tweet_id))
            try:
                tweet = await self.client.fetch_tweet(tweet_id)
            except XFetchError as exc:
                utils.logger.error(f"[XCrawler.get_specified_tweets] {exc}")
                continue
            await self._process_tweet(tweet)

    # ------------------------------------------------------------------ 采集

    async def _process_tweet(self, tweet: Dict) -> None:
        tweet_id = str(tweet.get("id") or "").strip()
        if not tweet_id:
            return
        utils.logger.info(f"[XCrawler._process_tweet] 抓取推文: {tweet_id}")
        info = self._build_post_info(tweet)
        try:
            await x_store.update_x_post(info)
            if config.ENABLE_GET_COMMENTS:
                await self._store_replies(tweet_id)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(f"[XCrawler._process_tweet] 保存推文 {tweet_id} 数据失败: {exc}")
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_post_info(self, tweet: Dict) -> Dict:
        user = tweet.get("user") or {}
        username = str(user.get("username") or "")
        displayname = str(user.get("displayname") or "") or username
        text = expand_text(str(tweet.get("text") or ""), tweet.get("links") or [])
        medias, cover = collect_medias(tweet)
        return {
            "post_id": str(tweet.get("id") or ""),
            "post_url": str(tweet.get("url") or "") or build_tweet_url(str(tweet.get("id") or "")),
            "post_type": post_type_of(tweet),
            "title": tweet_title(text, username),
            "desc": text[:500],
            "body_text": text,
            "author": displayname,
            "author_name": displayname,
            "author_id": str(user.get("id") or username),
            "author_handle": username,
            "profile_url": str(user.get("profile_url") or "") or build_profile_url(username),
            "created_at": int(tweet.get("created_at") or 0),
            "liked_count": int(tweet.get("liked") or 0),
            "comment_count": int(tweet.get("replies") or 0),
            "retweet_count": int(tweet.get("retweets") or 0),
            "view_count": int(tweet.get("views") or 0),
            "tags": ",".join(tweet.get("hashtags") or []),
            "cover_url": cover,
            "body_images": [url for url, kind in medias if kind == "image"],
            "body_videos": [url for url, kind in medias if kind == "video"],
            "quoted_url": quote_url(tweet) or "",
        }

    async def _store_replies(self, tweet_id: str) -> None:
        limit = max(1, int(config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES))
        try:
            replies = await self.client.fetch_replies(tweet_id, limit)
        except XFetchError as exc:
            utils.logger.error(f"[XCrawler._store_replies] 获取回复失败 {tweet_id}: {exc}")
            return
        for reply in replies:
            await x_store.update_x_comment(tweet_id, self._build_reply(reply))

    @staticmethod
    def _build_reply(reply: Dict) -> Dict:
        user = reply.get("user") or {}
        username = str(user.get("username") or "")
        displayname = str(user.get("displayname") or "") or username
        return {
            "id": str(reply.get("id") or ""),
            "parent_id": "0",
            "text": expand_text(str(reply.get("text") or ""), reply.get("links") or []),
            "author": displayname,
            "author_id": str(user.get("id") or username),
            "likes": int(reply.get("liked") or 0),
            "reply_count": int(reply.get("replies") or 0),
            "created_at": int(reply.get("created_at") or 0),
        }

    # ------------------------------------------------------------------ 媒体

    async def download_media(self, info: Dict) -> None:
        """下载推文里的图片与视频；媒体是旁路能力，失败不打断主流程。"""
        post_id = str(info.get("post_id") or "").strip()
        if not post_id:
            return
        try:
            cover = str(info.get("cover_url") or "")
            images = list(info.get("body_images") or [])
            videos = list(info.get("body_videos") or [])
            index = 0
            if cover and cover not in images:
                await self._download(cover, post_id, "cover", MediaType.IMAGE)
            for url in images:
                index += 1
                await self._download(url, post_id, f"img{index:02d}", MediaType.IMAGE)
            for url in videos:
                index += 1
                await self._download(url, post_id, f"vid{index:02d}", MediaType.VIDEO)
        except Exception as exc:
            utils.logger.error(f"[XCrawler.download_media] 媒体下载异常: {exc}")

    async def _download(self, url: str, post_id: str, stem: str, media_type: MediaType) -> None:
        if not url.startswith("http"):
            return
        downloader = self._get_media_downloader()
        await downloader.download(
            MediaItem(
                url=url,
                media_type=media_type,
                content_id=post_id,
                stem=stem,
            )
        )

    def _get_media_downloader(self) -> MediaDownloader:
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform=PLATFORM_CODE,
                proxy=self.client.proxy if self.client else None,
            )
        else:
            self._media_downloader.update_credentials(
                proxy=self.client.proxy if self.client else None
            )
        return self._media_downloader

    async def launch_browser(self, *args, **kwargs):
        """X 采集不启动浏览器。"""
        raise NotImplementedError("X crawler does not use a browser")
