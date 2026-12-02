# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Bluesky 采集器：不启动浏览器，直接用公开 AppView 接口拉取作品与回复。"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from media_downloader.ffmpeg import ffmpeg_path
from media_downloader.paths import build_file_path, build_media_dir
from store import bluesky as bluesky_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import BlueskyClient, BlueskyFetchError, rkey_of
from .helpers import (
    BlueskyInputError,
    build_post_url,
    iso_to_timestamp,
    normalize_handle,
    parse_account,
    parse_post_input,
)

HLS_TIMEOUT = 300


class BlueskyCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[BlueskyClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "BLUESKY_PROXY", ""))
        utils.logger.info(f"[BlueskyCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = BlueskyClient(
            proxy=proxy,
            socket_timeout=getattr(config, "BLUESKY_TIMEOUT", 20),
            min_interval=getattr(config, "BLUESKY_REQUEST_INTERVAL", 0.5),
            user_agent=getattr(config, "BLUESKY_USER_AGENT", ""),
            base_url=getattr(config, "BLUESKY_API_BASE", "https://public.api.bsky.app"),
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            if config.CRAWLER_TYPE == "detail":
                await self.get_specified_posts(config.BLUESKY_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_posts(config.BLUESKY_CREATOR_ID_LIST)
            elif config.CRAWLER_TYPE == "search":
                utils.logger.warning(
                    "[BlueskyCrawler.start] 公开 AppView 的搜索接口需要鉴权，"
                    "本次不执行搜索采集，请改用创作者模式或指定作品模式"
                )
            else:
                utils.logger.warning(f"[BlueskyCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}")
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[BlueskyCrawler.start] Bluesky Crawler finished ...")

    async def search(self):
        """公开 AppView 的搜索接口需要鉴权，Bluesky 不支持关键词搜索。"""
        utils.logger.warning(
            "[BlueskyCrawler.search] 公开搜索接口需要鉴权，Bluesky 不支持关键词搜索，"
            "请改用创作者模式或指定作品模式"
        )

    async def get_specified_posts(self, post_inputs: List[str]):
        if not post_inputs:
            utils.logger.warning("[BlueskyCrawler.get_specified_posts] 未提供作品地址")
            return
        for post_input in post_inputs:
            try:
                actor, rkey = parse_post_input(post_input)
            except BlueskyInputError as exc:
                utils.logger.error(f"[BlueskyCrawler.get_specified_posts] {exc}")
                continue
            # 记录地址里的账号段必须是 DID，handle 只用于展示
            did = actor if actor.startswith("did:") else ""
            handle = "" if did else actor
            if not did:
                try:
                    profile = await self.client.get_profile(actor)
                except BlueskyFetchError as exc:
                    utils.logger.error(
                        f"[BlueskyCrawler.get_specified_posts] 读取账号 {actor} 失败: {exc}"
                    )
                    continue
                did = str(profile.get("did") or "")
                handle = normalize_handle(profile.get("handle")) or actor
            if not did:
                utils.logger.error(f"[BlueskyCrawler.get_specified_posts] 无法解析账号: {post_input}")
                continue
            uri = f"at://{did}/app.bsky.feed.post/{rkey}"
            await self._process_post(uri, handle, rkey)

    async def get_creator_posts(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[BlueskyCrawler.get_creator_posts] 未提供账号")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                actor = parse_account(creator_input)
            except BlueskyInputError as exc:
                utils.logger.error(f"[BlueskyCrawler.get_creator_posts] {exc}")
                continue

            try:
                profile = await self.client.get_profile(actor)
            except BlueskyFetchError as exc:
                utils.logger.error(f"[BlueskyCrawler.get_creator_posts] 读取账号 {actor} 失败: {exc}")
                continue
            handle = normalize_handle(profile.get("handle")) or actor

            utils.logger.info(f"[BlueskyCrawler.get_creator_posts] 账号: {handle}, 上限: {limit}")
            try:
                posts, _cursor = await self.client.get_author_feed(actor, limit)
            except BlueskyFetchError as exc:
                utils.logger.error(f"[BlueskyCrawler.get_creator_posts] 获取作品失败: {exc}")
                continue
            if not posts:
                utils.logger.info(f"[BlueskyCrawler.get_creator_posts] 账号 {handle} 没有作品")
                continue
            for post in posts:
                uri = str(post.get("uri") or "")
                await self._process_post(uri, handle, rkey_of(uri))

    async def _process_post(self, uri: str, handle: str, rkey: str) -> None:
        if not uri or not rkey:
            utils.logger.warning("[BlueskyCrawler._process_post] 缺少作品标识，跳过")
            return

        max_comments = (
            config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES if config.ENABLE_GET_COMMENTS else 0
        )
        utils.logger.info(f"[BlueskyCrawler._process_post] 抓取作品: {rkey}")
        try:
            post, comments = await self.client.get_post_thread(
                uri, depth=getattr(config, "BLUESKY_COMMENT_DEPTH", 2)
            )
        except BlueskyFetchError as exc:
            utils.logger.error(f"[BlueskyCrawler._process_post] 获取作品 {rkey} 失败: {exc}")
            return

        if not post:
            utils.logger.warning(f"[BlueskyCrawler._process_post] 作品 {rkey} 无数据")
            return

        info = self._build_post_info(post, handle, rkey)
        try:
            await bluesky_store.update_bluesky_post(info)
            if max_comments:
                await self._store_comments(rkey, comments)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(f"[BlueskyCrawler._process_post] 保存作品 {rkey} 数据失败: {exc}")
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_post_info(self, post: Dict, handle: str, rkey: str) -> Dict:
        record = post.get("record") or {}
        author = post.get("author") or {}
        author_handle = normalize_handle(author.get("handle")) or handle
        embed = post.get("embed") or {}
        cover_url, video_url = self._extract_media(embed)
        return {
            "post_id": rkey,
            "post_url": build_post_url(author_handle, rkey),
            "post_type": self._post_type(embed),
            "title": str(record.get("text") or "")[:500],
            "desc": str(record.get("text") or "")[:500],
            "author": author_handle,
            "author_did": str(author.get("did") or ""),
            "created_at": iso_to_timestamp(record.get("createdAt")),
            "like_count": int(post.get("likeCount") or 0),
            "reply_count": int(post.get("replyCount") or 0),
            "repost_count": int(post.get("repostCount") or 0),
            "cover_url": cover_url,
            "video_url": video_url,
        }

    @staticmethod
    def _post_type(embed: Dict) -> str:
        embed_type = str(embed.get("$type") or "")
        if embed_type.startswith("app.bsky.embed.images"):
            return "images"
        if embed_type.startswith("app.bsky.embed.video"):
            return "video"
        if embed_type.startswith("app.bsky.embed.external"):
            return "link"
        if embed_type.startswith("app.bsky.embed.record"):
            return "quote"
        return "text"

    @staticmethod
    def _extract_media(embed: Dict) -> Tuple[str, str]:
        """从 embed 里取封面图与视频地址。"""
        cover_url = ""
        video_url = ""
        embed_type = str(embed.get("$type") or "")
        if embed_type.startswith("app.bsky.embed.images"):
            images = embed.get("images") or []
            if images:
                first = images[0] or {}
                cover_url = str(first.get("fullsize") or first.get("thumb") or "")
        elif embed_type.startswith("app.bsky.embed.video"):
            # 视频只有 HLS 清单，没有直链 mp4；缩略图当封面，清单地址单独记在 video_url
            cover_url = str(embed.get("thumbnail") or "")
            video_url = str(embed.get("playlist") or "")
        elif embed_type.startswith("app.bsky.embed.external"):
            external = embed.get("external") or {}
            cover_url = str(external.get("thumb") or "")
        return cover_url, video_url

    async def _store_comments(self, post_id: str, comments: List[Dict]) -> None:
        if not config.ENABLE_GET_COMMENTS:
            return
        for comment in comments:
            await bluesky_store.update_bluesky_comment(post_id, comment)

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
            utils.logger.error(f"[BlueskyCrawler.download_media] 媒体下载异常: {exc}")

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
        """Bluesky 的视频只有 HLS 清单，交给 ffmpeg 拉流封装成 mp4。"""
        playlist = info.get("video_url") or ""
        if not playlist.startswith("http"):
            return
        executable = ffmpeg_path()
        if not executable:
            utils.logger.warning("[BlueskyCrawler._download_video] 未检测到 ffmpeg，跳过视频下载")
            return

        directory = build_media_dir(self._media_base_dir(), "bluesky", post_id)
        directory.mkdir(parents=True, exist_ok=True)
        target = build_file_path(directory, "video", ".mp4")
        proxy = self.client.proxy if self.client else ""
        cmd = [executable, "-hide_banner", "-loglevel", "error", "-y"]
        if proxy:
            cmd += ["-http_proxy", proxy]
        cmd += ["-i", playlist, "-c", "copy", str(target)]

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=HLS_TIMEOUT)
        except asyncio.TimeoutError:
            process.kill()
            with contextlib.suppress(BaseException):
                await process.wait()
            utils.logger.error(f"[BlueskyCrawler._download_video] ffmpeg 下载超时: {post_id}")
            return
        except BaseException:
            if process.returncode is None:
                process.kill()
                with contextlib.suppress(BaseException):
                    await process.wait()
            raise

        if process.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            detail = stderr.decode("utf-8", errors="replace")[-300:] if stderr else ""
            utils.logger.error(f"[BlueskyCrawler._download_video] ffmpeg 下载失败: {detail}")
            target.unlink(missing_ok=True)
            return
        utils.logger.info(
            f"[BlueskyCrawler._download_video] 视频下载完成: {target} ({target.stat().st_size} bytes)"
        )

    def _media_base_dir(self) -> Path:
        raw = getattr(config, "SAVE_DATA_PATH", "") or "data"
        return Path(raw)

    def _get_media_downloader(self) -> MediaDownloader:
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform="bluesky",
                proxy=self.client.proxy or None,
            )
        else:
            self._media_downloader.update_credentials(proxy=self.client.proxy or None)
        return self._media_downloader

    async def launch_browser(self, *args, **kwargs):
        """Bluesky 采集不启动浏览器。"""
        raise NotImplementedError("Bluesky crawler does not use a browser")
