# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Dev.to 采集器：不启动浏览器，直接用公开 Forem API 拉取文章与评论。

Dev.to 的公开接口没有全文搜索，关键词只能落到标签维度，
所以搜索模式实际是「按标签浏览文章」。
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import devto as devto_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import DevToClient, DevToFetchError, flatten_comments
from .helpers import (
    DevToInputError,
    build_profile_url,
    iso_to_timestamp,
    markdown_to_text,
    parse_article_input,
    parse_tag,
    parse_username,
    split_inputs,
)

# 单篇文章最多落盘多少张正文插图
MAX_BODY_IMAGES = 10
# 正文插图的 Markdown 写法
_MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")
# 只下载 dev.to 自己的图床，避免把外链图片也拖下来
_MEDIA_HOST_MARKERS = (".dev.to", "dev-to-uploads.s3")

PLATFORM_CODE = "devto"


class DevToCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[DevToClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "DEVTO_PROXY", ""))
        utils.logger.info(f"[DevToCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = DevToClient(
            proxy=proxy,
            socket_timeout=getattr(config, "DEVTO_TIMEOUT", 20),
            min_interval=getattr(config, "DEVTO_REQUEST_INTERVAL", 0.5),
            user_agent=getattr(config, "DEVTO_USER_AGENT", ""),
            base_url=getattr(config, "DEVTO_API_BASE", "https://dev.to"),
            cookie=getattr(config, "COOKIES", ""),
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            if config.CRAWLER_TYPE == "search":
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_articles(config.DEVTO_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_articles(config.DEVTO_CREATOR_ID_LIST)
            else:
                utils.logger.warning(f"[DevToCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}")
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[DevToCrawler.start] Dev.to Crawler finished ...")

    async def search(self):
        """Dev.to 没有全文搜索接口，关键词被当作标签浏览文章。"""
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for keyword in split_inputs(config.KEYWORDS):
            try:
                tag = parse_tag(keyword)
            except DevToInputError as exc:
                utils.logger.error(f"[DevToCrawler.search] {exc}")
                continue
            source_keyword_var.set(keyword)
            utils.logger.info(f"[DevToCrawler.search] 标签: {tag}, 上限: {limit}")
            await self._collect_articles(tag=tag, limit=limit, label=f"标签 {tag}")

    async def get_specified_articles(self, article_inputs: List[str]):
        if not article_inputs:
            utils.logger.warning("[DevToCrawler.get_specified_articles] 未提供文章地址或 ID")
            return
        for article_input in article_inputs:
            try:
                kind, value = parse_article_input(article_input)
            except DevToInputError as exc:
                utils.logger.error(f"[DevToCrawler.get_specified_articles] {exc}")
                continue
            article_id = value
            if kind == "url":
                try:
                    article_id = await self.client.resolve_article_id(value)
                except DevToFetchError as exc:
                    utils.logger.error(f"[DevToCrawler.get_specified_articles] {exc}")
                    continue
            await self._process_article(article_id)

    async def get_creator_articles(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[DevToCrawler.get_creator_articles] 未提供账号")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                username = parse_username(creator_input)
            except DevToInputError as exc:
                utils.logger.error(f"[DevToCrawler.get_creator_articles] {exc}")
                continue
            utils.logger.info(
                f"[DevToCrawler.get_creator_articles] 账号: {username}, 上限: {limit}"
            )
            await self._collect_articles(
                username=username, limit=limit, label=f"账号 {username}"
            )

    async def _collect_articles(
        self,
        *,
        username: str = "",
        tag: str = "",
        limit: int,
        label: str,
    ) -> None:
        """按页翻取文章列表，逐篇处理，直到取满上限或没有更多。"""
        page = max(1, int(getattr(config, "START_PAGE", 1) or 1))
        collected = 0
        while collected < limit:
            per_page = min(30, limit - collected)
            try:
                articles = await self.client.list_articles(
                    username=username, tag=tag, page=page, per_page=per_page
                )
            except DevToFetchError as exc:
                utils.logger.error(f"[DevToCrawler._collect_articles] {label} 获取文章列表失败: {exc}")
                return
            if not articles:
                utils.logger.info(f"[DevToCrawler._collect_articles] {label} 没有更多文章")
                return
            for article in articles:
                if collected >= limit:
                    break
                article_id = str(article.get("id") or "").strip()
                if not article_id:
                    continue
                await self._process_article(article_id)
                collected += 1
            page += 1
            if len(articles) < per_page:
                return

    async def _process_article(self, article_id: str) -> None:
        utils.logger.info(f"[DevToCrawler._process_article] 抓取文章: {article_id}")
        try:
            article = await self.client.get_article(article_id)
        except DevToFetchError as exc:
            utils.logger.error(f"[DevToCrawler._process_article] 获取文章 {article_id} 失败: {exc}")
            return
        if not article:
            utils.logger.warning(f"[DevToCrawler._process_article] 文章 {article_id} 无数据")
            return

        info = self._build_article_info(article)
        try:
            await devto_store.update_devto_post(info)
            if config.ENABLE_GET_COMMENTS:
                await self._store_comments(article_id)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(f"[DevToCrawler._process_article] 保存文章 {article_id} 数据失败: {exc}")
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_article_info(self, article: Dict) -> Dict:
        user = article.get("user") or {}
        body_markdown = str(article.get("body_markdown") or "")
        description = str(article.get("description") or "")
        if not description:
            description = markdown_to_text(body_markdown)[:500]
        tags = article.get("tags")
        if isinstance(tags, list):
            tags = ",".join(str(tag) for tag in tags)
        return {
            "post_id": str(article.get("id") or ""),
            "post_url": str(article.get("url") or article.get("canonical_url") or ""),
            "post_type": "article",
            "title": str(article.get("title") or "")[:500],
            "desc": description[:500],
            "body_text": markdown_to_text(body_markdown),
            "author": str(user.get("username") or ""),
            "author_name": str(user.get("name") or ""),
            # user_id 是数字主键，用户改名也不会变，匿名哈希用它更稳
            "author_id": str(user.get("user_id") or ""),
            "profile_url": build_profile_url(str(user.get("username") or "")),
            "created_at": iso_to_timestamp(
                article.get("published_timestamp") or article.get("published_at")
            ),
            "liked_count": int(article.get("positive_reactions_count") or 0),
            "comment_count": int(article.get("comments_count") or 0),
            "reading_time": int(article.get("reading_time_minutes") or 0),
            "tags": str(tags or ""),
            "cover_url": str(article.get("cover_image") or article.get("social_image") or ""),
            "body_images": self._extract_body_images(body_markdown),
        }

    @staticmethod
    def _extract_body_images(body_markdown: str) -> List[str]:
        """从正文里取出 dev.to 图床的插图地址。"""
        images: List[str] = []
        for url in _MARKDOWN_IMAGE.findall(body_markdown or ""):
            if not url.startswith("http"):
                continue
            if not any(marker in url for marker in _MEDIA_HOST_MARKERS):
                continue
            if url not in images:
                images.append(url)
            if len(images) >= MAX_BODY_IMAGES:
                break
        return images

    async def _store_comments(self, article_id: str) -> None:
        if not config.ENABLE_GET_COMMENTS:
            return
        try:
            comments = await self.client.get_comments(article_id)
        except DevToFetchError as exc:
            utils.logger.error(f"[DevToCrawler._store_comments] 获取评论失败 {article_id}: {exc}")
            return
        root_limit = max(1, int(config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES))
        max_depth = 2 if config.ENABLE_GET_SUB_COMMENTS else 1
        flattened = flatten_comments(comments[:root_limit], parent_id="0", max_depth=max_depth)
        for comment in flattened:
            await devto_store.update_devto_comment(article_id, comment)

    # ------------------------------------------------------------------ 媒体

    async def download_media(self, info: Dict) -> None:
        """下载封面与正文插图；媒体是旁路能力，失败不打断主流程。"""
        post_id = str(info.get("post_id") or "").strip()
        if not post_id:
            return
        try:
            cover = str(info.get("cover_url") or "")
            if cover.startswith("http"):
                await self._download_image(cover, post_id, "cover")
            for index, url in enumerate(info.get("body_images") or [], start=1):
                await self._download_image(url, post_id, f"img{index:02d}")
        except Exception as exc:
            utils.logger.error(f"[DevToCrawler.download_media] 媒体下载异常: {exc}")

    async def _download_image(self, url: str, post_id: str, stem: str) -> None:
        # dev.to 的图床用 format=auto 按请求头协商格式，实际吐的是 webp。
        # 固定成 jpg，文件后缀才和真实内容一致。
        extension = None
        if "format=auto" in url:
            url = url.replace("format=auto", "format=jpg")
            extension = ".jpg"
        downloader = self._get_media_downloader()
        await downloader.download(
            MediaItem(
                url=url,
                media_type=MediaType.IMAGE,
                content_id=post_id,
                stem=stem,
                extension=extension,
            )
        )

    def _media_base_dir(self) -> Path:
        raw = getattr(config, "SAVE_DATA_PATH", "") or "data"
        return Path(raw)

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
        """Dev.to 采集不启动浏览器。"""
        raise NotImplementedError("Dev.to crawler does not use a browser")
