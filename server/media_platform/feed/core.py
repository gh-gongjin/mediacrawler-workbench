# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""RSS 采集器：不启动浏览器，直接抓订阅源并把条目存成内容记录。

订阅源没有关键词检索这一说，条目的地址也不是可回查的 ID，
所以这里只认一种输入：订阅源地址（每个源取最新若干条）。
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import feed as feed_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import FeedClient, FeedFetchError
from .helpers import FeedInputError, normalize_feed_url
from .parser import entry_display_title

# 单条内容最多落盘多少个媒体
MAX_MEDIA_PER_POST = 10

PLATFORM_CODE = "feed"


class FeedCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[FeedClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "FEED_PROXY", ""))
        utils.logger.info(f"[FeedCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = FeedClient(
            proxy=proxy,
            socket_timeout=getattr(config, "FEED_TIMEOUT", 20),
            min_interval=getattr(config, "FEED_REQUEST_INTERVAL", 0.5),
            user_agent=getattr(config, "FEED_USER_AGENT", ""),
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            if config.CRAWLER_TYPE == "creator":
                await self.get_creator_feeds(config.FEED_CREATOR_ID_LIST)
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_feeds(config.FEED_SPECIFIED_ID_LIST)
            else:
                utils.logger.error(
                    "[FeedCrawler.start] 订阅源采集没有关键词检索能力，请改用订阅源模式"
                )
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[FeedCrawler.start] RSS Crawler finished ...")

    async def search(self):
        """订阅源没有关键词检索能力。"""
        utils.logger.error("[FeedCrawler.search] 订阅源采集不支持关键词检索")

    async def get_creator_feeds(self, feed_inputs: List[str]):
        """按订阅源地址采集，条目归到订阅源名下。"""
        await self._collect_feeds(feed_inputs)

    async def get_specified_feeds(self, feed_inputs: List[str]):
        """指定订阅源地址的采集入口，与订阅源模式取的是同一批条目。"""
        await self._collect_feeds(feed_inputs)

    # ------------------------------------------------------------------ 采集

    async def _collect_feeds(self, feed_inputs: List[str]) -> None:
        if not feed_inputs:
            utils.logger.warning("[FeedCrawler._collect_feeds] 未提供订阅源地址")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for raw in feed_inputs:
            try:
                url = normalize_feed_url(raw)
            except FeedInputError as exc:
                utils.logger.error(f"[FeedCrawler._collect_feeds] {exc}")
                continue
            source_keyword_var.set(url)
            utils.logger.info(f"[FeedCrawler._collect_feeds] 订阅源: {url}, 上限: {limit}")
            await self._collect_feed(url=url, limit=limit)

    async def _collect_feed(self, *, url: str, limit: int) -> None:
        try:
            document = await self.client.fetch_feed(url)
        except FeedFetchError as exc:
            utils.logger.error(f"[FeedCrawler._collect_feed] 订阅源 {url} 获取失败: {exc}")
            return

        entries = document.get("entries") or []
        feed_title = str(document.get("title") or "").strip()
        utils.logger.info(
            f"[FeedCrawler._collect_feed] 订阅源 {url} 标题: {feed_title or '（无）'}, 条目: {len(entries)}"
        )
        if not entries:
            return

        collected = 0
        for entry in entries:
            if collected >= limit:
                break
            await self._process_entry(entry, document=document, source_url=url)
            collected += 1

    async def _process_entry(self, entry: Dict, *, document: Dict, source_url: str) -> None:
        info = self._build_entry_info(entry, document=document, source_url=source_url)
        try:
            await feed_store.update_feed_post(info)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(f"[FeedCrawler._process_entry] 保存条目数据失败: {exc}")
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_entry_info(self, entry: Dict, *, document: Dict, source_url: str) -> Dict:
        feed_title = str(document.get("title") or "").strip()
        content = str(entry.get("content") or entry.get("summary") or "")
        summary = str(entry.get("summary") or "")
        entry_author = str(entry.get("author") or "").strip()
        # 条目作者缺失时归到订阅源名下：订阅源本身就是发布方
        author = entry_author or feed_title
        creator_key = entry_author or source_url
        medias = self._extract_medias(entry)
        link = str(entry.get("link") or "")
        if not link:
            link = str(entry.get("guid") or "") or source_url
        return {
            "post_id": str(entry.get("id") or ""),
            "post_url": link,
            "post_type": "article",
            "title": entry_display_title(entry, feed_title)[:500],
            "desc": (summary or content)[:500],
            "body_text": content,
            "author": author,
            "author_name": feed_title,
            "author_id": creator_key,
            "created_at": int(entry.get("published_at") or 0),
            "liked_count": 0,
            "comment_count": 0,
            "tags": ",".join(entry.get("categories") or []),
            "cover_url": medias[0][0] if medias else "",
            "body_images": [url for url, kind in medias if kind == "image"],
            "body_videos": [url for url, kind in medias if kind == "video"],
            "feed_url": source_url,
            "feed_title": feed_title,
        }

    @staticmethod
    def _extract_medias(entry: Dict) -> List[tuple]:
        """取条目里的图片与视频，返回 [(地址, 类型)]。"""
        result: List[tuple] = []
        for url, kind in entry.get("media") or []:
            if kind not in ("image", "video"):
                # 音频 enclosure 本地没有对应媒体类型，先跳过
                continue
            result.append((url, kind))
            if len(result) >= MAX_MEDIA_PER_POST:
                break
        return result

    # ------------------------------------------------------------------ 媒体

    async def download_media(self, info: Dict) -> None:
        """下载条目里的图片与视频；媒体是旁路能力，失败不打断主流程。"""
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
            utils.logger.error(f"[FeedCrawler.download_media] 媒体下载异常: {exc}")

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
        """订阅源采集不启动浏览器。"""
        raise NotImplementedError("RSS crawler does not use a browser")
