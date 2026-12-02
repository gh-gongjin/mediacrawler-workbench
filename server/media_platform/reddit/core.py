# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Reddit 采集器：不启动浏览器，直接用公开 JSON 接口拉取帖子与评论。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import reddit as reddit_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import DEFAULT_USER_AGENT, RedditClient, RedditFetchError, extract_media
from .helpers import (
    RedditInputError,
    parse_creator_input,
    parse_post_id,
    split_inputs,
)


class RedditCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[RedditClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "REDDIT_PROXY", ""))
        utils.logger.info(f"[RedditCrawler.start] 代理: {describe_proxy(proxy)}")
        if not proxy:
            utils.logger.warning(
                "[RedditCrawler.start] 未检测到代理，直连 Reddit 在部分网络环境下不可达；"
                "可在 config/reddit_config.py 设置 REDDIT_PROXY"
            )

        self.client = RedditClient(
            proxy=proxy,
            socket_timeout=getattr(config, "REDDIT_TIMEOUT", 20),
            min_interval=getattr(config, "REDDIT_REQUEST_INTERVAL", 1.0),
            user_agent=getattr(config, "REDDIT_USER_AGENT", "") or DEFAULT_USER_AGENT,
            cookie=getattr(config, "COOKIES", ""),
            client_id=getattr(config, "REDDIT_CLIENT_ID", ""),
            client_secret=getattr(config, "REDDIT_CLIENT_SECRET", ""),
            refresh_token=getattr(config, "REDDIT_REFRESH_TOKEN", ""),
            rss_interval=getattr(config, "REDDIT_RSS_INTERVAL", 15.0),
        )
        if not self.client.has_oauth:
            utils.logger.warning(
                "[RedditCrawler.start] 未配置 REDDIT_CLIENT_ID，走公开 JSON 接口；"
                "Reddit 对匿名请求会返回 403「You've been blocked by network security」，"
                "换代理节点无效，出路只有两个：填 Cookie 登录，或去 "
                "https://www.reddit.com/prefs/apps 申请应用拿 Client ID"
            )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            if config.CRAWLER_TYPE == "search":
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_posts(config.REDDIT_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_posts(config.REDDIT_CREATOR_ID_LIST)
            else:
                utils.logger.warning(f"[RedditCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}")
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[RedditCrawler.start] Reddit Crawler finished ...")

    async def search(self):
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        sort = getattr(config, "REDDIT_SORT", "relevance")
        time_range = getattr(config, "REDDIT_TIME_RANGE", "week")
        for keyword in split_inputs(config.KEYWORDS):
            source_keyword_var.set(keyword)
            utils.logger.info(
                f"[RedditCrawler.search] 关键词: {keyword}, 上限: {limit}, 排序: {sort}"
            )
            try:
                post_ids = await self.client.search_posts(
                    keyword, limit, sort=sort, time_range=time_range, page=config.START_PAGE
                )
            except RedditFetchError as exc:
                utils.logger.error(f"[RedditCrawler.search] 搜索失败 '{keyword}': {exc}")
                continue
            if not post_ids:
                utils.logger.info(f"[RedditCrawler.search] 关键词 '{keyword}' 无搜索结果")
                continue
            for post_id in post_ids:
                await self._process_post(post_id)

    async def get_specified_posts(self, post_inputs: List[str]):
        if not post_inputs:
            utils.logger.warning("[RedditCrawler.get_specified_posts] 未提供帖子地址或 ID")
            return
        for post_input in post_inputs:
            await self._process_post(post_input)

    async def get_creator_posts(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[RedditCrawler.get_creator_posts] 未提供版块或用户")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                kind, name = parse_creator_input(creator_input)
            except RedditInputError as exc:
                utils.logger.error(f"[RedditCrawler.get_creator_posts] {exc}")
                continue
            utils.logger.info(
                f"[RedditCrawler.get_creator_posts] {'版块' if kind == 'subreddit' else '用户'}: {name}, 上限: {limit}"
            )
            try:
                if kind == "subreddit":
                    post_ids = await self.client.subreddit_posts(
                        name, limit, sort=getattr(config, "REDDIT_SUBREDDIT_SORT", "new"), page=config.START_PAGE
                    )
                else:
                    post_ids = await self.client.user_posts(name, limit, page=config.START_PAGE)
            except RedditFetchError as exc:
                utils.logger.error(f"[RedditCrawler.get_creator_posts] 获取帖子失败: {exc}")
                continue
            if not post_ids:
                utils.logger.info(
                    f"[RedditCrawler.get_creator_posts] 无可用帖子: {creator_input}"
                    + (
                        "（若要采集用户作品，请写成 u/用户名 或用户主页链接）"
                        if kind == "subreddit"
                        else ""
                    )
                )
                continue
            for post_id in post_ids:
                await self._process_post(post_id)

    async def _process_post(self, post_input: str) -> None:
        try:
            post_id = parse_post_id(post_input)
        except RedditInputError as exc:
            utils.logger.error(f"[RedditCrawler._process_post] {exc}")
            return

        max_comments = (
            config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES if config.ENABLE_GET_COMMENTS else 0
        )
        utils.logger.info(f"[RedditCrawler._process_post] 抓取帖子: {post_id}")
        try:
            detail = await self.client.post_detail(
                post_id,
                comment_limit=max_comments,
                comment_depth=getattr(config, "REDDIT_COMMENT_DEPTH", 3),
            )
        except RedditFetchError as exc:
            utils.logger.error(f"[RedditCrawler._process_post] 获取帖子 {post_id} 失败: {exc}")
            return

        post = detail.get("post") or {}
        if not post:
            utils.logger.warning(f"[RedditCrawler._process_post] 帖子 {post_id} 无数据")
            return

        info = self._build_post_info(post, post_id)
        try:
            await reddit_store.update_reddit_post(info)
            await self._store_comments(post_id, detail.get("comments") or [])
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(f"[RedditCrawler._process_post] 保存帖子 {post_id} 数据失败: {exc}")
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_post_info(self, post: Dict, post_id: str) -> Dict:
        media = extract_media(post)
        permalink = str(post.get("permalink") or "")
        if permalink.startswith("http"):
            post_url = permalink
        elif permalink:
            post_url = f"https://www.reddit.com{permalink}"
        else:
            post_url = f"https://www.reddit.com/comments/{post_id}"
        post_type = "video" if post.get("is_video") else ("self" if post.get("is_self") else "link")
        return {
            "post_id": post_id,
            "post_url": post_url,
            "title": str(post.get("title") or "")[:500],
            "desc": str(post.get("selftext") or "")[:500],
            "author": str(post.get("author") or ""),
            "subreddit": str(post.get("subreddit") or ""),
            "created_utc": int(post.get("created_utc") or 0),
            "score": int(post.get("score") or 0),
            "ups": int(post.get("ups") or 0),
            "upvote_ratio": float(post.get("upvote_ratio") or 0),
            "num_comments": int(post.get("num_comments") or 0),
            "over_18": bool(post.get("over_18")),
            "domain": str(post.get("domain") or ""),
            "post_type": post_type,
            "cover_url": media["cover_url"],
            "video_url": media["video_url"],
        }

    async def _store_comments(self, post_id: str, comments: List[Dict]) -> None:
        if not config.ENABLE_GET_COMMENTS:
            return
        for comment in comments:
            await reddit_store.update_reddit_comment(post_id, comment)

    # ------------------------------------------------------------------ 媒体

    async def download_media(self, info: Dict) -> None:
        """下载封面与视频；媒体是旁路能力，失败不打断主流程。"""
        post_id = str(info.get("post_id") or "").strip()
        if not post_id:
            return
        try:
            await self._download_cover(info, post_id)
            await self._download_video(info, post_id)
        except Exception as exc:
            utils.logger.error(f"[RedditCrawler.download_media] 媒体下载异常: {exc}")

    async def _download_cover(self, info: Dict, post_id: str) -> None:
        cover = info.get("cover_url") or ""
        if not cover.startswith("http"):
            return
        downloader = self._get_media_downloader()
        await downloader.download(
            MediaItem(
                url=cover,
                media_type=MediaType.IMAGE,
                content_id=post_id,
                stem="cover",
                extension=".jpg",
            )
        )

    async def _download_video(self, info: Dict, post_id: str) -> None:
        video = info.get("video_url") or ""
        if not video.startswith("http"):
            return
        downloader = self._get_media_downloader()
        await downloader.download(
            MediaItem(
                url=video,
                media_type=MediaType.VIDEO,
                content_id=post_id,
                stem="video",
                extension=".mp4",
            )
        )

    def _media_base_dir(self) -> Path:
        raw = getattr(config, "SAVE_DATA_PATH", "") or "data"
        return Path(raw)

    def _get_media_downloader(self) -> MediaDownloader:
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform="reddit",
                proxy=self.client.proxy or None,
            )
        else:
            self._media_downloader.update_credentials(proxy=self.client.proxy or None)
        return self._media_downloader

    async def launch_browser(self, *args, **kwargs):
        """Reddit 采集不启动浏览器。"""
        raise NotImplementedError("Reddit crawler does not use a browser")
