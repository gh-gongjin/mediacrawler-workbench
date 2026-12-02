# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Mastodon 采集器：不启动浏览器，直接用公开实例 API 拉取动态与回复。

Mastodon 是去中心化的，每个实例各自提供 API。公开接口没有全文搜索，
关键词只能落到标签维度，所以搜索模式实际是「按标签浏览动态」。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Dict, List, Optional

import config
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader, MediaItem, MediaType
from store import mastodon as mastodon_store
from tools import utils
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import MastodonClient, MastodonFetchError, flatten_replies
from .helpers import (
    MastodonInputError,
    build_status_url,
    first_line,
    iso_to_timestamp,
    normalize_instance,
    parse_account,
    parse_status_input,
    parse_tag,
    split_inputs,
    strip_html,
)

# 单条动态最多落盘多少个媒体
MAX_MEDIA_PER_POST = 10

PLATFORM_CODE = "mastodon"


class MastodonCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[MastodonClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "MASTODON_PROXY", ""))
        utils.logger.info(f"[MastodonCrawler.start] 代理: {describe_proxy(proxy)}")

        self.client = MastodonClient(
            proxy=proxy,
            socket_timeout=getattr(config, "MASTODON_TIMEOUT", 20),
            min_interval=getattr(config, "MASTODON_REQUEST_INTERVAL", 0.5),
            user_agent=getattr(config, "MASTODON_USER_AGENT", ""),
            default_instance=getattr(config, "MASTODON_INSTANCE", "https://mastodon.social"),
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            if config.CRAWLER_TYPE == "search":
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                await self.get_specified_statuses(config.MASTODON_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_statuses(config.MASTODON_CREATOR_ID_LIST)
            else:
                utils.logger.warning(f"[MastodonCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}")
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[MastodonCrawler.start] Mastodon Crawler finished ...")

    async def search(self):
        """公开接口没有全文搜索，关键词被当作标签浏览动态。"""
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for keyword in split_inputs(config.KEYWORDS):
            try:
                tag, instance = parse_tag(keyword)
            except MastodonInputError as exc:
                utils.logger.error(f"[MastodonCrawler.search] {exc}")
                continue
            source_keyword_var.set(keyword)
            utils.logger.info(
                f"[MastodonCrawler.search] 标签: {tag}, 实例: {instance or '默认'}, 上限: {limit}"
            )
            await self._collect_by_tag(tag=tag, instance=instance, limit=limit)

    async def get_specified_statuses(self, status_inputs: List[str]):
        if not status_inputs:
            utils.logger.warning("[MastodonCrawler.get_specified_statuses] 未提供动态地址或 ID")
            return
        for status_input in status_inputs:
            try:
                instance, status_id = parse_status_input(status_input)
            except MastodonInputError as exc:
                utils.logger.error(f"[MastodonCrawler.get_specified_statuses] {exc}")
                continue
            await self._process_status(status_id, instance=instance)

    async def get_creator_statuses(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[MastodonCrawler.get_creator_statuses] 未提供账号")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                username, instance = parse_account(creator_input)
            except MastodonInputError as exc:
                utils.logger.error(f"[MastodonCrawler.get_creator_statuses] {exc}")
                continue
            try:
                account = await self.client.lookup_account(username, instance)
            except MastodonFetchError as exc:
                utils.logger.error(f"[MastodonCrawler.get_creator_statuses] {exc}")
                continue
            if not account:
                utils.logger.error(
                    f"[MastodonCrawler.get_creator_statuses] 账号不存在: {creator_input}"
                )
                continue
            account_id = str(account.get("id") or "").strip()
            if not account_id:
                utils.logger.error(
                    f"[MastodonCrawler.get_creator_statuses] 账号没有 ID: {creator_input}"
                )
                continue
            utils.logger.info(
                f"[MastodonCrawler.get_creator_statuses] 账号: {account.get('acct') or username}, "
                f"实例: {instance or '默认'}, 上限: {limit}"
            )
            await self._collect_by_account(
                account_id=account_id,
                instance=instance,
                limit=limit,
                label=f"账号 {account.get('acct') or username}",
            )

    # ------------------------------------------------------------------ 采集

    async def _collect_by_tag(self, *, tag: str, instance: str, limit: int) -> None:
        """按标签翻动态，标签流是全网联邦的。"""
        collected = 0
        max_id = ""
        while collected < limit:
            per_page = min(40, limit - collected)
            try:
                statuses = await self.client.list_tag_statuses(
                    tag, instance, max_id=max_id, limit=per_page
                )
            except MastodonFetchError as exc:
                utils.logger.error(f"[MastodonCrawler._collect_by_tag] 标签 {tag} 获取失败: {exc}")
                return
            if not statuses:
                utils.logger.info(f"[MastodonCrawler._collect_by_tag] 标签 {tag} 没有更多动态")
                return
            for status in statuses:
                if collected >= limit:
                    break
                await self._process_status(
                    str(status.get("id") or ""), instance=instance, status=status
                )
                collected += 1
            max_id = str(statuses[-1].get("id") or "")
            if not max_id or len(statuses) < per_page:
                return

    async def _collect_by_account(
        self, *, account_id: str, instance: str, limit: int, label: str
    ) -> None:
        """翻账号的动态。"""
        collected = 0
        max_id = ""
        while collected < limit:
            per_page = min(40, limit - collected)
            try:
                statuses = await self.client.list_account_statuses(
                    account_id, instance, max_id=max_id, limit=per_page
                )
            except MastodonFetchError as exc:
                utils.logger.error(f"[MastodonCrawler._collect_by_account] {label} 获取失败: {exc}")
                return
            if not statuses:
                utils.logger.info(f"[MastodonCrawler._collect_by_account] {label} 没有更多动态")
                return
            for status in statuses:
                if collected >= limit:
                    break
                if status.get("reblog"):
                    # 转发不是本人作品
                    continue
                await self._process_status(
                    str(status.get("id") or ""), instance=instance, status=status
                )
                collected += 1
            max_id = str(statuses[-1].get("id") or "")
            if not max_id or len(statuses) < per_page:
                return

    async def _process_status(
        self, status_id: str, *, instance: str = "", status: Optional[Dict] = None
    ) -> None:
        if not status_id:
            return
        utils.logger.info(f"[MastodonCrawler._process_status] 抓取动态: {status_id}")
        if not status:
            try:
                status = await self.client.get_status(status_id, instance)
            except MastodonFetchError as exc:
                utils.logger.error(
                    f"[MastodonCrawler._process_status] 获取动态 {status_id} 失败: {exc}"
                )
                return
        if not status:
            utils.logger.warning(f"[MastodonCrawler._process_status] 动态 {status_id} 无数据")
            return

        info = self._build_status_info(status, instance=instance)
        try:
            await mastodon_store.update_mastodon_post(info)
            if config.ENABLE_GET_COMMENTS:
                await self._store_replies(status_id, instance=instance)
            if config.ENABLE_GET_MEDIA:
                await self.download_media(info)
        except Exception as exc:
            utils.logger.error(
                f"[MastodonCrawler._process_status] 保存动态 {status_id} 数据失败: {exc}"
            )
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    def _build_status_info(self, status: Dict, *, instance: str = "") -> Dict:
        account = status.get("account") or {}
        content = strip_html(str(status.get("content") or ""))
        spoiler = str(status.get("spoiler_text") or "").strip()
        body_text = f"{spoiler}\n{content}".strip() if spoiler else content
        tags = status.get("tags") or []
        tag_names = ",".join(
            str(tag.get("name") or "") for tag in tags if isinstance(tag, dict)
        )
        medias = self._extract_medias(status)
        username = str(account.get("username") or "")
        status_id = str(status.get("id") or "")
        post_url = str(status.get("url") or "")
        if not post_url:
            account_url = str(account.get("url") or "")
            if account_url:
                post_url = f"{account_url.rstrip('/')}/{status_id}"
            else:
                post_url = build_status_url(
                    normalize_instance(instance) or self._instance_of(status),
                    username,
                    status_id,
                )
        return {
            "post_id": status_id,
            "post_url": post_url,
            "post_type": "post",
            "title": first_line(body_text),
            "desc": body_text[:500],
            "body_text": body_text,
            "author": username,
            "author_name": str(account.get("display_name") or ""),
            # acct 带实例，同名不同站是不同的人；账号 ID 是稳定主键
            "author_id": str(account.get("acct") or account.get("id") or ""),
            "author_acct": str(account.get("acct") or ""),
            "profile_url": str(account.get("url") or ""),
            "created_at": iso_to_timestamp(status.get("created_at")),
            "liked_count": int(status.get("favourites_count") or 0),
            "comment_count": int(status.get("replies_count") or 0),
            "reblog_count": int(status.get("reblogs_count") or 0),
            "tags": tag_names,
            "cover_url": medias[0][0] if medias else "",
            "body_images": [url for url, media_type in medias if media_type == "image"],
            "body_videos": [url for url, media_type in medias if media_type == "video"],
            "instance": normalize_instance(instance) or self._instance_of(status),
        }

    @staticmethod
    def _instance_of(status: Dict) -> str:
        """从动态地址（或账号地址）里取实例域名。"""
        url = str(status.get("url") or "")
        if not url:
            account = status.get("account") or {}
            url = str(account.get("url") or "")
        if not url:
            return ""
        host = url.split("/")[2] if url.count("/") >= 2 else ""
        return normalize_instance(host)

    @staticmethod
    def _extract_medias(status: Dict) -> List[tuple]:
        """取动态里的媒体，返回 [(地址, 类型)]。"""
        result: List[tuple] = []
        for media in status.get("media_attachments") or []:
            if not isinstance(media, dict):
                continue
            media_type = str(media.get("type") or "").lower()
            # 实例缓存的地址优先，第三方源站经常防盗链
            url = str(media.get("url") or "")
            if not url:
                continue
            if media_type == "image":
                kind = "image"
            elif media_type in ("video", "gifv"):
                kind = "video"
            else:
                continue
            result.append((url, kind))
            if len(result) >= MAX_MEDIA_PER_POST:
                break
        return result

    async def _store_replies(self, status_id: str, *, instance: str = "") -> None:
        if not config.ENABLE_GET_COMMENTS:
            return
        try:
            context = await self.client.get_context(status_id, instance)
        except MastodonFetchError as exc:
            utils.logger.error(
                f"[MastodonCrawler._store_replies] 获取回复失败 {status_id}: {exc}"
            )
            return
        descendants = context.get("descendants") or []
        root_limit = max(1, int(config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES))
        max_depth = 2 if config.ENABLE_GET_SUB_COMMENTS else 1
        flattened = flatten_replies(descendants[:root_limit], parent_id=status_id, max_depth=max_depth)
        for reply in flattened:
            await mastodon_store.update_mastodon_comment(status_id, reply)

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
            utils.logger.error(f"[MastodonCrawler.download_media] 媒体下载异常: {exc}")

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
        """Mastodon 采集不启动浏览器。"""
        raise NotImplementedError("Mastodon crawler does not use a browser")
