# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TikTok 采集器：用 TikTokApi 读作品，浏览器只用于接口签名。

公开主页的作品可以匿名读取；关键词搜索与评论必须登录 Cookie
（``sessionid``），由采集页或「平台配置」提供。没登录时搜索直接
给出可操作的提示，不做无效请求。
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import tiktok as tiktok_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import (
    COMMENTS_NEED_LOGIN,
    SEARCH_NEEDS_LOGIN,
    TikTokAuthError,
    TikTokClient,
    TikTokFetchError,
)
from .helpers import (
    TikTokInputError,
    build_profile_url,
    build_video_url,
    extract_video_id,
    parse_creator_input,
    split_inputs,
)
from .parser import post_title

PLATFORM_CODE = "tk"


class TikTokCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[TikTokClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "TIKTOK_PROXY", ""))
        utils.logger.info(f"[TikTokCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = TikTokClient(
            cookie=getattr(config, "COOKIES", "") or "",
            ms_token=getattr(config, "TIKTOK_MS_TOKEN", "") or "",
            proxy=proxy,
            request_timeout=getattr(config, "TIKTOK_TIMEOUT", 90),
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        # 搜索必须登录，先判掉，免得白起一次浏览器会话再报同样的错
        if config.CRAWLER_TYPE == "search" and not self.client.is_logged_in:
            utils.logger.error(f"[TikTokCrawler.start] {SEARCH_NEEDS_LOGIN}")
            self.client = None
            return
        try:
            try:
                await self.client.connect()
            except TikTokFetchError as exc:
                utils.logger.error(f"[TikTokCrawler.start] {exc}")
                return
            if not self.client.is_logged_in:
                utils.logger.warning(
                    "[TikTokCrawler.start] 未登录：TikTok 的关键词搜索与评论需要登录 Cookie，"
                    "请在采集页或「平台配置」里填入包含 sessionid 的 Cookie；"
                    "主页作品可以匿名读取"
                )
            else:
                utils.logger.info("[TikTokCrawler.start] 登录态: 已登录")
            if config.CRAWLER_TYPE == "search":
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_videos(config.TIKTOK_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_videos(config.TIKTOK_CREATOR_ID_LIST)
            else:
                utils.logger.warning(f"[TikTokCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}")
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[TikTokCrawler.start] TikTok Crawler finished ...")

    async def search(self):
        """按关键词搜索作品。"""
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        keywords = split_inputs(config.KEYWORDS)
        if not keywords:
            utils.logger.warning("[TikTokCrawler.search] 未提供关键词")
            return
        for keyword in keywords:
            source_keyword_var.set(keyword)
            utils.logger.info(f"[TikTokCrawler.search] 关键词: {keyword}, 上限: {limit}")
            try:
                items = await self.client.search(keyword, limit)
            except TikTokAuthError as exc:
                utils.logger.error(f"[TikTokCrawler.search] {exc}")
                return
            except TikTokFetchError as exc:
                utils.logger.error(f"[TikTokCrawler.search] 关键词 {keyword} 搜索失败: {exc}")
                continue
            for item in items:
                await self._process_item(item)

    async def get_creator_videos(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[TikTokCrawler.get_creator_videos] 未提供账号")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                _kind, username = parse_creator_input(creator_input)
            except TikTokInputError as exc:
                utils.logger.error(f"[TikTokCrawler.get_creator_videos] {exc}")
                continue
            source_keyword_var.set(f"@{username}")
            try:
                profile, items = await self.client.fetch_user_videos(username, limit)
            except TikTokFetchError as exc:
                utils.logger.error(f"[TikTokCrawler.get_creator_videos] {exc}")
                continue
            utils.logger.info(
                f"[TikTokCrawler.get_creator_videos] 账号: @{username}, "
                f"作品数: {profile.get('videos', 0)}, 上限: {limit}"
            )
            for item in items:
                await self._process_item(item)

    async def get_specified_videos(self, video_inputs: List[str]):
        if not video_inputs:
            utils.logger.warning("[TikTokCrawler.get_specified_videos] 未提供视频地址")
            return
        for video_input in video_inputs:
            try:
                video_id = extract_video_id(video_input)
            except TikTokInputError as exc:
                utils.logger.error(f"[TikTokCrawler.get_specified_videos] {exc}")
                continue
            source_keyword_var.set(build_video_url("", video_id))
            try:
                item = await self.client.fetch_video(video_id, video_input)
            except TikTokFetchError as exc:
                utils.logger.error(f"[TikTokCrawler.get_specified_videos] {exc}")
                continue
            await self._process_item(item)

    # ------------------------------------------------------------------ 采集

    async def _process_item(self, item: Dict) -> None:
        video_id = str(item.get("id") or "").strip()
        if not video_id:
            return
        utils.logger.info(f"[TikTokCrawler._process_item] 抓取作品: {video_id}")
        info = self._build_post_info(item)
        try:
            await tiktok_store.update_tiktok_post(info)
            if config.ENABLE_GET_COMMENTS:
                await self._store_comments(video_id)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(f"[TikTokCrawler._process_item] 保存作品 {video_id} 数据失败: {exc}")
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_post_info(self, item: Dict) -> Dict:
        author = item.get("author") or {}
        username = str(author.get("username") or item.get("username") or "")
        displayname = str(author.get("nickname") or "") or username
        text = str(item.get("text") or "")
        medias = item.get("medias") or []
        video_id = str(item.get("id") or "")
        return {
            "post_id": video_id,
            "post_url": build_video_url(username, video_id),
            "post_type": str(item.get("post_type") or "video"),
            "title": post_title(text, username),
            "desc": text[:500],
            "body_text": text,
            "author": displayname,
            "author_name": displayname,
            "author_id": str(author.get("id") or username),
            "author_handle": username,
            "profile_url": build_profile_url(username) if username else "",
            "created_at": int(item.get("created_at") or 0),
            "liked_count": int(item.get("liked") or 0),
            "comment_count": int(item.get("comment_count") or 0),
            "share_count": int(item.get("share_count") or 0),
            "view_count": int(item.get("play_count") or 0),
            "collect_count": int(item.get("collect_count") or 0),
            "tags": ",".join(item.get("tags") or []),
            "cover_url": str(item.get("cover_url") or ""),
            "body_images": [url for url, kind in medias if kind == "image"],
            "body_videos": [url for url, kind in medias if kind == "video"],
        }

    async def _store_comments(self, video_id: str) -> None:
        limit = max(1, int(config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES))
        if not self.client.is_logged_in:
            utils.logger.warning(f"[TikTokCrawler._store_comments] {COMMENTS_NEED_LOGIN}")
            return
        try:
            comments = await self.client.fetch_comments(video_id, limit)
        except TikTokFetchError as exc:
            utils.logger.error(f"[TikTokCrawler._store_comments] 获取评论失败 {video_id}: {exc}")
            return
        for comment in comments:
            await tiktok_store.update_tiktok_comment(video_id, self._build_comment(comment))

    @staticmethod
    def _build_comment(comment: Dict) -> Dict:
        return {
            "id": str(comment.get("id") or ""),
            "parent_id": str(comment.get("parent_id") or "0"),
            "text": str(comment.get("text") or ""),
            "author": str(comment.get("author") or ""),
            "author_id": str(comment.get("author_id") or ""),
            "likes": int(comment.get("likes") or 0),
            "reply_count": int(comment.get("reply_count") or 0),
            "created_at": int(comment.get("created_at") or 0),
        }

    # ------------------------------------------------------------------ 媒体

    async def download_media(self, info: Dict) -> None:
        """下载作品里的图片与视频；媒体是旁路能力，失败不打断主流程。"""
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
            utils.logger.error(f"[TikTokCrawler.download_media] 媒体下载异常: {exc}")

    async def _download(self, url: str, post_id: str, stem: str, media_type: MediaType) -> None:
        if not url.startswith("http"):
            return
        downloader = await self._get_media_downloader()
        await downloader.download(
            MediaItem(
                url=url,
                media_type=media_type,
                content_id=post_id,
                stem=stem,
            )
        )

    async def _get_media_downloader(self) -> MediaDownloader:
        proxy = self.client.proxy if self.client else None
        headers = await self.client.media_headers() if self.client else {}
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform=PLATFORM_CODE,
                proxy=proxy,
                extra_headers=headers,
            )
        else:
            self._media_downloader.update_credentials(proxy=proxy, extra_headers=headers)
        return self._media_downloader

    async def launch_browser(self, *args, **kwargs):
        """TikTok 的浏览器实例由 TikTokApi 自己管理，这里不额外启动。"""
        raise NotImplementedError("TikTok crawler does not launch a browser directly")
