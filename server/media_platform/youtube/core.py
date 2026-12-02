# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 采集器：不启动浏览器，直接用 yt-dlp 拉取数据。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import youtube as youtube_store
from tools import utils
from var import crawler_type_var, source_keyword_var

from .client import YoutubeClient, YoutubeFetchError
from .helpers import describe_proxy, parse_video_id, resolve_proxy, split_inputs


class YoutubeCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[YoutubeClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "YT_PROXY", ""))
        cookie = config.COOKIES or getattr(config, "YT_COOKIE", "")
        utils.logger.info(f"[YoutubeCrawler.start] 代理: {describe_proxy(proxy)}")
        if not proxy:
            utils.logger.warning(
                "[YoutubeCrawler.start] 未检测到代理，直连 YouTube 在部分网络环境下不可达；"
                "可在 config/youtube_config.py 设置 YT_PROXY"
            )
        if config.LOGIN_TYPE == "cookie" and not cookie.strip():
            utils.logger.info("[YoutubeCrawler.start] 未填写 Cookie，按未登录状态采集公开内容")

        self.client = YoutubeClient(proxy=proxy, cookie_str=cookie)
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            if config.CRAWLER_TYPE == "search":
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_videos(config.YT_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_videos(config.YT_CREATOR_ID_LIST)
            else:
                utils.logger.warning(f"[YoutubeCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}")
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[YoutubeCrawler.start] YouTube Crawler finished ...")

    async def search(self):
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for keyword in split_inputs(config.KEYWORDS):
            source_keyword_var.set(keyword)
            utils.logger.info(f"[YoutubeCrawler.search] 关键词: {keyword}, 上限: {limit}")
            try:
                video_ids = await self.client.search_video_ids(keyword, limit, config.START_PAGE)
            except YoutubeFetchError as exc:
                utils.logger.error(f"[YoutubeCrawler.search] 搜索失败 '{keyword}': {exc}")
                continue
            if not video_ids:
                utils.logger.info(f"[YoutubeCrawler.search] 关键词 '{keyword}' 无搜索结果")
                continue
            for video_id in video_ids:
                await self._process_video(video_id)

    async def get_specified_videos(self, video_inputs: List[str]):
        if not video_inputs:
            utils.logger.warning("[YoutubeCrawler.get_specified_videos] 未提供视频地址或 ID")
            return
        for video_input in video_inputs:
            await self._process_video(video_input)

    async def get_creator_videos(self, channel_inputs: List[str]):
        if not channel_inputs:
            utils.logger.warning("[YoutubeCrawler.get_creator_videos] 未提供频道地址")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for channel_input in channel_inputs:
            utils.logger.info(f"[YoutubeCrawler.get_creator_videos] 频道: {channel_input}, 上限: {limit}")
            try:
                video_ids = await self.client.channel_video_ids(channel_input, limit, config.START_PAGE)
            except YoutubeFetchError as exc:
                utils.logger.error(f"[YoutubeCrawler.get_creator_videos] 获取频道视频失败: {exc}")
                continue
            if not video_ids:
                utils.logger.warning(f"[YoutubeCrawler.get_creator_videos] 频道无可用视频: {channel_input}")
                continue
            for video_id in video_ids:
                await self._process_video(video_id)

    async def _process_video(self, video_input: str) -> None:
        try:
            video_id = parse_video_id(video_input)
        except ValueError as exc:
            utils.logger.error(f"[YoutubeCrawler._process_video] {exc}")
            return

        max_comments = config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES if config.ENABLE_GET_COMMENTS else 0
        utils.logger.info(f"[YoutubeCrawler._process_video] 抓取视频: {video_id}")
        try:
            info = await self.client.extract_video(video_id, max_comments=max_comments)
        except YoutubeFetchError as exc:
            utils.logger.error(f"[YoutubeCrawler._process_video] 获取视频 {video_id} 失败: {exc}")
            return

        try:
            await youtube_store.update_youtube_video(info)
            await self._store_comments(video_id, info)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(f"[YoutubeCrawler._process_video] 保存视频 {video_id} 数据失败: {exc}")
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    async def _store_comments(self, video_id: str, info: Dict) -> None:
        if not config.ENABLE_GET_COMMENTS:
            return
        comments = info.get("comments") or []
        if config.ENABLE_GET_SUB_COMMENTS:
            for comment in comments:
                await youtube_store.update_youtube_comment(video_id, comment)
                for reply in comment.get("comments") or []:
                    await youtube_store.update_youtube_comment(video_id, reply)
        else:
            for comment in comments:
                await youtube_store.update_youtube_comment(video_id, comment)

    # ------------------------------------------------------------------ 媒体

    async def download_media(self, info: Dict) -> None:
        """下载视频与封面；媒体是旁路能力，失败不打断主流程。"""
        video_id = str(info.get("id") or "").strip()
        if not video_id:
            return
        try:
            await self._download_cover(info, video_id)
            await self.client.download_video(
                video_id,
                self._media_base_dir(),
                subtitle_langs=getattr(config, "SUBTITLE_LANGS", ""),
                subtitle_info=info,
            )
        except Exception as exc:
            utils.logger.error(f"[YoutubeCrawler.download_media] 媒体下载异常: {exc}")

    async def _download_cover(self, info: Dict, video_id: str) -> None:
        thumbnail = info.get("thumbnail") or ""
        if not thumbnail.startswith("http"):
            return
        downloader = self._get_media_downloader()
        await downloader.download(
            MediaItem(
                url=thumbnail,
                media_type=MediaType.IMAGE,
                content_id=video_id,
                stem="cover",
                extension=".jpg",
            )
        )

    def _media_base_dir(self) -> Path:
        raw = getattr(config, "SAVE_DATA_PATH", "") or "data"
        return Path(raw)

    def _get_media_downloader(self) -> MediaDownloader:
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform="youtube",
                proxy=self.client.proxy or None,
            )
        else:
            self._media_downloader.update_credentials(proxy=self.client.proxy or None)
        return self._media_downloader

    async def launch_browser(self, *args, **kwargs):
        """YouTube 采集不启动浏览器。"""
        raise NotImplementedError("YouTube crawler does not use a browser")
