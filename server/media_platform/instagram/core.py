# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Instagram 采集器：不启动浏览器，用 instaloader 读主页与作品。

公开主页与作品匿名可读；评论与私密内容需要登录（Cookie）。
Instagram 没有面向公开的关键词检索，所以只支持详情与创作者两种模式。
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import instagram as instagram_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import InstagramClient, InstagramFetchError
from .helpers import (
    InstagramInputError,
    build_post_url,
    build_profile_url,
    extract_shortcode,
    first_line,
    normalize_username,
    split_inputs,
)

# 单条作品最多落盘多少个媒体
MAX_MEDIA_PER_POST = 10

PLATFORM_CODE = "instagram"


class InstagramCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[InstagramClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "INSTAGRAM_PROXY", ""))
        utils.logger.info(f"[InstagramCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = InstagramClient(
            proxy=proxy,
            request_timeout=getattr(config, "INSTAGRAM_TIMEOUT", 30),
            min_interval=getattr(config, "INSTAGRAM_REQUEST_INTERVAL", 1.5),
            user_agent=getattr(config, "INSTAGRAM_USER_AGENT", ""),
            cookie=getattr(config, "COOKIES", "") or "",
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            await self.client.connect()
            utils.logger.info(
                f"[InstagramCrawler.start] 登录态: "
                f"{'已登录' if self.client.is_logged_in else '匿名'}"
            )
            if config.CRAWLER_TYPE == "detail":
                await self.get_specified_posts(config.INSTAGRAM_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_posts(config.INSTAGRAM_CREATOR_ID_LIST)
            elif config.CRAWLER_TYPE == "search":
                await self.search()
            else:
                utils.logger.warning(
                    f"[InstagramCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}"
                )
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[InstagramCrawler.start] Instagram Crawler finished ...")

    async def search(self):
        """公开接口没有关键词检索，关键词模式筛不出作品。"""
        utils.logger.error(
            "[InstagramCrawler.search] Instagram 不支持关键词检索，请改用作品详情或创作者模式"
        )

    async def get_creator_posts(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[InstagramCrawler.get_creator_posts] 未提供账号")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                username = normalize_username(creator_input)
            except InstagramInputError as exc:
                utils.logger.error(f"[InstagramCrawler.get_creator_posts] {exc}")
                continue
            source_keyword_var.set(username)
            try:
                profile = await self.client.fetch_profile(username)
            except InstagramFetchError as exc:
                utils.logger.error(f"[InstagramCrawler.get_creator_posts] {exc}")
                continue
            if profile.get("is_private") and not self.client.is_logged_in:
                utils.logger.error(
                    f"[InstagramCrawler.get_creator_posts] 账号 {username} 是私密的，"
                    f"需要先在「平台配置」里填入 Instagram Cookie"
                )
                continue
            utils.logger.info(
                f"[InstagramCrawler.get_creator_posts] 账号: {profile.get('username') or username}, "
                f"作品数: {profile.get('media_count', 0)}, 上限: {limit}"
            )
            try:
                posts = await self.client.fetch_posts(username, limit)
            except InstagramFetchError as exc:
                utils.logger.error(f"[InstagramCrawler.get_creator_posts] {exc}")
                continue
            for post in posts:
                await self._process_post(post)

    async def get_specified_posts(self, post_inputs: List[str]):
        if not post_inputs:
            utils.logger.warning("[InstagramCrawler.get_specified_posts] 未提供作品地址")
            return
        for post_input in post_inputs:
            try:
                shortcode = extract_shortcode(post_input)
            except InstagramInputError as exc:
                utils.logger.error(f"[InstagramCrawler.get_specified_posts] {exc}")
                continue
            source_keyword_var.set(build_post_url(shortcode))
            try:
                post = await self.client.fetch_post(shortcode)
            except InstagramFetchError as exc:
                utils.logger.error(f"[InstagramCrawler.get_specified_posts] {exc}")
                continue
            await self._process_post(post)

    # ------------------------------------------------------------------ 采集

    async def _process_post(self, post: Dict) -> None:
        shortcode = str(post.get("shortcode") or "").strip()
        if not shortcode:
            return
        utils.logger.info(f"[InstagramCrawler._process_post] 抓取作品: {shortcode}")
        info = self._build_post_info(post)
        try:
            await instagram_store.update_instagram_post(info)
            if config.ENABLE_GET_COMMENTS:
                await self._store_comments(shortcode)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(
                f"[InstagramCrawler._process_post] 保存作品 {shortcode} 数据失败: {exc}"
            )
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_post_info(self, post: Dict) -> Dict:
        shortcode = str(post.get("shortcode") or "")
        caption = str(post.get("caption") or "")
        owner_username = str(post.get("owner_username") or "")
        medias = self._extract_medias(post)
        return {
            "post_id": shortcode,
            "post_url": str(post.get("post_url") or build_post_url(shortcode)),
            "post_type": "video" if post.get("is_video") else "image",
            "title": (first_line(caption) or f"{owner_username} 的作品")[:500],
            "desc": caption[:500],
            "body_text": caption,
            "author": owner_username,
            "author_name": owner_username,
            "author_id": str(post.get("owner_id") or owner_username),
            "profile_url": build_profile_url(owner_username) if owner_username else "",
            "created_at": int(post.get("created_at") or 0),
            "liked_count": int(post.get("likes") or 0),
            "comment_count": int(post.get("comment_count") or 0),
            "view_count": int(post.get("video_view_count") or 0),
            "tags": ",".join(post.get("tags") or []),
            "location": str(post.get("location") or ""),
            "cover_url": medias[0][0] if medias else "",
            "body_images": [url for url, kind in medias if kind == "image"],
            "body_videos": [url for url, kind in medias if kind == "video"],
        }

    @staticmethod
    def _extract_medias(post: Dict) -> List[tuple]:
        """取作品里的媒体，返回 [(地址, 类型)]。"""
        result: List[tuple] = []
        for url, kind in post.get("media") or []:
            if not url or kind not in ("image", "video"):
                continue
            result.append((url, kind))
            if len(result) >= MAX_MEDIA_PER_POST:
                break
        return result

    async def _store_comments(self, shortcode: str) -> None:
        limit = max(1, int(config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES))
        try:
            comments = await self.client.fetch_comments(
                shortcode, limit, include_replies=bool(config.ENABLE_GET_SUB_COMMENTS)
            )
        except InstagramFetchError as exc:
            utils.logger.error(f"[InstagramCrawler._store_comments] {exc}")
            return
        for comment in comments:
            await instagram_store.update_instagram_comment(shortcode, comment)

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
            utils.logger.error(f"[InstagramCrawler.download_media] 媒体下载异常: {exc}")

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
        """Instagram 采集不启动浏览器。"""
        raise NotImplementedError("Instagram crawler does not use a browser")
