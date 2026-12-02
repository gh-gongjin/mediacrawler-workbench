# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Facebook 采集器：用浏览器渲染页面，从 DOM 里取内容。

Facebook 的内容全在登录墙后面，所以三种采集模式都要登录：搜索、详情与
创作者主页。Cookie 由采集页或「平台配置」提供；没填 Cookie 时会开一个
可见窗口等手动登录，登录成功后继续采集。
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import facebook as facebook_store
from tools import utils
from tools.crawl_progress import record_failure, set_stop_reason
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import (
    FacebookAuthError,
    FacebookClient,
    FacebookFetchError,
)
from .helpers import (
    FacebookInputError,
    build_page_url,
    normalize_post_url,
    parse_cookie_string,
    parse_creator_input,
    split_inputs,
)
from .media import resolve_video
from .parser import post_title

PLATFORM_CODE = "fb"


def _login_detail(exc: FacebookAuthError) -> str:
    """任务列表里的补救说明；没有单独的说明就退回异常本身。"""
    return str(getattr(exc, "detail", "") or exc)


class FacebookCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[FacebookClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "FACEBOOK_PROXY", ""))
        utils.logger.info(f"[FacebookCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = FacebookClient(
            cookie=getattr(config, "COOKIES", "") or "",
            proxy=proxy,
            request_timeout=getattr(config, "FACEBOOK_TIMEOUT", 60),
            headless=bool(getattr(config, "HEADLESS", True)),
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            try:
                await self.client.connect()
            except FacebookAuthError as exc:
                utils.logger.error(f"[FacebookCrawler.start] {exc}")
                await set_stop_reason("login_required", _login_detail(exc))
                return
            except FacebookFetchError as exc:
                utils.logger.error(f"[FacebookCrawler.start] {exc}")
                await set_stop_reason("error", str(exc))
                return
            utils.logger.info("[FacebookCrawler.start] 登录态: 已登录")
            if config.CRAWLER_TYPE == "search":
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_posts(config.FACEBOOK_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_posts(config.FACEBOOK_CREATOR_ID_LIST)
            else:
                utils.logger.warning(
                    f"[FacebookCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}"
                )
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[FacebookCrawler.start] Facebook Crawler finished ...")

    async def search(self):
        """按关键词搜索帖子。"""
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        keywords = split_inputs(config.KEYWORDS)
        if not keywords:
            utils.logger.warning("[FacebookCrawler.search] 未提供关键词")
            return
        for keyword in keywords:
            source_keyword_var.set(keyword)
            utils.logger.info(
                f"[FacebookCrawler.search] 关键词: {keyword}, 上限: {limit}"
            )
            try:
                posts = await self.client.search(keyword, limit)
            except FacebookAuthError as exc:
                utils.logger.error(f"[FacebookCrawler.search] 关键词 {keyword} 登录态失效: {exc}")
                await record_failure(keyword, "login_required", _login_detail(exc))
                await set_stop_reason("login_required", _login_detail(exc))
                continue
            except FacebookFetchError as exc:
                utils.logger.error(
                    f"[FacebookCrawler.search] 关键词 {keyword} 搜索失败: {exc}"
                )
                await record_failure(keyword, "error", str(exc))
                continue
            for post in posts:
                await self._process_post(post)

    async def get_creator_posts(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[FacebookCrawler.get_creator_posts] 未提供主页")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                _kind, page = parse_creator_input(creator_input)
            except FacebookInputError as exc:
                utils.logger.error(f"[FacebookCrawler.get_creator_posts] {exc}")
                await record_failure(creator_input, "unparsed", str(exc))
                continue
            source_keyword_var.set(build_page_url(page))
            utils.logger.info(
                f"[FacebookCrawler.get_creator_posts] 主页: {page}, 上限: {limit}"
            )
            try:
                posts = await self.client.fetch_page_posts(page, limit)
            except FacebookAuthError as exc:
                utils.logger.error(f"[FacebookCrawler.get_creator_posts] 主页 {page} 登录态失效: {exc}")
                await record_failure(page, "login_required", _login_detail(exc))
                await set_stop_reason("login_required", _login_detail(exc))
                continue
            except FacebookFetchError as exc:
                utils.logger.error(
                    f"[FacebookCrawler.get_creator_posts] 主页 {page} 读取失败: {exc}"
                )
                await record_failure(page, "error", str(exc))
                continue
            for post in posts:
                await self._process_post(post)

    async def get_specified_posts(self, post_inputs: List[str]):
        if not post_inputs:
            utils.logger.warning("[FacebookCrawler.get_specified_posts] 未提供作品地址")
            return
        for post_input in post_inputs:
            try:
                url = normalize_post_url(post_input)
            except FacebookInputError as exc:
                utils.logger.error(f"[FacebookCrawler.get_specified_posts] {exc}")
                await record_failure(post_input, "unparsed", str(exc))
                continue
            source_keyword_var.set(url)
            try:
                post = await self.client.fetch_post(url)
            except FacebookAuthError as exc:
                utils.logger.error(f"[FacebookCrawler.get_specified_posts] 作品 {url} 登录态失效: {exc}")
                await record_failure(url, "login_required", _login_detail(exc))
                await set_stop_reason("login_required", _login_detail(exc))
                continue
            except FacebookFetchError as exc:
                utils.logger.error(
                    f"[FacebookCrawler.get_specified_posts] 作品 {url} 读取失败: {exc}"
                )
                await record_failure(url, "error", str(exc))
                continue
            await self._process_post(post)

    # ------------------------------------------------------------------ 采集

    async def _process_post(self, item: Dict) -> None:
        post_id = str(item.get("id") or "").strip()
        if not post_id:
            return
        utils.logger.info(f"[FacebookCrawler._process_post] 抓取动态: {post_id}")
        info = self._build_post_info(item)
        try:
            await facebook_store.update_facebook_post(info)
            if config.ENABLE_GET_COMMENTS:
                await self._store_comments(info)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(
                f"[FacebookCrawler._process_post] 保存动态 {post_id} 数据失败: {exc}"
            )
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_post_info(self, item: Dict) -> Dict:
        author = str(item.get("author") or "")
        text = str(item.get("text") or "")
        medias = item.get("medias") or []
        url = str(item.get("url") or "")
        return {
            "post_id": str(item.get("id") or ""),
            "post_url": url,
            "post_type": str(item.get("post_type") or "text"),
            "title": post_title(text, author),
            "desc": text[:500],
            "body_text": text,
            "author": author,
            "author_name": author,
            "author_id": str(item.get("author_url") or author),
            "author_handle": "",
            "profile_url": "",
            "created_at": int(item.get("created_at") or 0),
            "liked_count": int(item.get("liked") or 0),
            "comment_count": int(item.get("comment_count") or 0),
            "share_count": int(item.get("share_count") or 0),
            "view_count": 0,
            "collect_count": 0,
            "tags": "",
            "cover_url": str(item.get("cover_url") or ""),
            "body_images": [media_url for media_url, kind in medias if kind == "image"],
            "body_videos": [media_url for media_url, kind in medias if kind == "video"],
        }

    async def _store_comments(self, info: Dict) -> None:
        limit = max(1, int(config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES))
        url = str(info.get("post_url") or "")
        if not url:
            return
        try:
            comments = await self.client.fetch_comments(url, limit)
        except FacebookFetchError as exc:
            utils.logger.error(
                f"[FacebookCrawler._store_comments] 获取评论失败 {url}: {exc}"
            )
            return
        for comment in comments:
            await facebook_store.update_facebook_comment(
                str(info.get("post_id") or ""), self._build_comment(comment)
            )

    @staticmethod
    def _build_comment(comment: Dict) -> Dict:
        return {
            "id": str(comment.get("id") or ""),
            "parent_id": str(comment.get("parent_id") or "0"),
            "text": str(comment.get("text") or ""),
            "author": str(comment.get("author") or ""),
            "author_id": str(comment.get("author_id") or ""),
            "likes": int(comment.get("likes") or 0),
            "reply_count": 0,
            "created_at": int(comment.get("created_at") or 0),
        }

    # ------------------------------------------------------------------ 媒体

    async def download_media(self, info: Dict) -> None:
        """下载动态里的图片与视频；媒体是旁路能力，失败不打断主流程。"""
        post_id = str(info.get("post_id") or "").strip()
        if not post_id:
            return
        try:
            cover = str(info.get("cover_url") or "")
            images = list(info.get("body_images") or [])
            videos = list(info.get("body_videos") or [])
            if cover and cover not in images:
                await self._download(cover, post_id, "cover", MediaType.IMAGE)
            for index, url in enumerate(images, start=1):
                await self._download(url, post_id, f"img{index:02d}", MediaType.IMAGE)
            video_urls = await self._resolve_videos(info, videos)
            for index, url in enumerate(video_urls, start=1):
                await self._download(url, post_id, f"vid{index:02d}", MediaType.VIDEO)
        except Exception as exc:
            utils.logger.error(f"[FacebookCrawler.download_media] 媒体下载异常: {exc}")

    async def _resolve_videos(self, info: Dict, videos: List[str]) -> List[str]:
        """视频直链优先用 yt-dlp 解析，拿不到才退回页面里的地址。"""
        url = str(info.get("post_url") or "")
        if url:
            resolved = await resolve_video(
                url,
                cookies=parse_cookie_string(getattr(config, "COOKIES", "") or ""),
                proxy=resolve_proxy(getattr(config, "FACEBOOK_PROXY", "")),
            )
            direct = str((resolved or {}).get("url") or "")
            if direct:
                return [direct]
        return [item for item in videos if item.startswith("http")]

    async def _download(
        self, url: str, post_id: str, stem: str, media_type: MediaType
    ) -> None:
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
                extra_headers={"Referer": "https://www.facebook.com/"},
            )
        else:
            self._media_downloader.update_credentials(
                proxy=self.client.proxy if self.client else None
            )
        return self._media_downloader

    async def launch_browser(self, *args, **kwargs):
        """Facebook 的浏览器实例由采集器自己管理，这里不额外启动。"""
        raise NotImplementedError("Facebook crawler does not launch a browser directly")
