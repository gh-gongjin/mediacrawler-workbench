# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import sys
import io

# Force UTF-8 encoding for stdout/stderr to prevent encoding errors
# when outputting Chinese characters in non-UTF-8 terminals
if sys.stdout and hasattr(sys.stdout, 'buffer'):
    if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
if sys.stderr and hasattr(sys.stderr, 'buffer'):
    if sys.stderr.encoding and sys.stderr.encoding.lower() != 'utf-8':
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import asyncio
from typing import Optional, Type

from runtime import bootstrap_runtime_env

bootstrap_runtime_env()

import cmd_arg
import config
from database import db
import importlib
from base.base_crawler import AbstractCrawler
from tools.cdp_browser import tracking_browser_mode

_CRAWLER_SPECS: dict[str, tuple[str, str]] = {
    "xhs": ("media_platform.xhs", "XiaoHongShuCrawler"),
    "dy": ("media_platform.douyin", "DouYinCrawler"),
    "tt": ("media_platform.toutiao", "ToutiaoCrawler"),
    "ks": ("media_platform.kuaishou", "KuaishouCrawler"),
    "bili": ("media_platform.bilibili", "BilibiliCrawler"),
    "wb": ("media_platform.weibo", "WeiboCrawler"),
    "tieba": ("media_platform.tieba", "TieBaCrawler"),
    "zhihu": ("media_platform.zhihu", "ZhihuCrawler"),
    "yt": ("media_platform.youtube", "YoutubeCrawler"),
    "rdt": ("media_platform.reddit", "RedditCrawler"),
    "bsy": ("media_platform.bluesky", "BlueskyCrawler"),
    "dvt": ("media_platform.devto", "DevToCrawler"),
    "mst": ("media_platform.mastodon", "MastodonCrawler"),
    "feed": ("media_platform.feed", "FeedCrawler"),
    "ig": ("media_platform.instagram", "InstagramCrawler"),
    "x": ("media_platform.x", "XCrawler"),
    "tk": ("media_platform.tiktok", "TikTokCrawler"),
    "fb": ("media_platform.facebook", "FacebookCrawler"),
}


class _LazyCrawlerRegistry(dict):
    """按需延迟加载各平台 Crawler，避免单个海外平台三方依赖缺失导致全平台无法启动。"""

    def __init__(self, specs: dict[str, tuple[str, str]]):
        super().__init__()
        self._specs = specs

    def _resolve(self, key: str) -> Optional[Type[AbstractCrawler]]:
        if super().__contains__(key):
            return super().__getitem__(key)
        spec = self._specs.get(key)
        if not spec:
            return None
        mod_name, cls_name = spec
        mod = importlib.import_module(mod_name)
        cls = getattr(mod, cls_name)
        super().__setitem__(key, cls)
        return cls

    def get(self, key: str, default=None):
        try:
            cls = self._resolve(key)
            return cls if cls is not None else default
        except KeyError:
            return default

    def __getitem__(self, key: str) -> Type[AbstractCrawler]:
        cls = self._resolve(key)
        if cls is None:
            raise KeyError(key)
        return cls

    def __contains__(self, key: object) -> bool:
        return key in self._specs or super().__contains__(key)

    def __iter__(self):
        return iter(self._specs)

    def keys(self):
        return self._specs.keys()


class CrawlerFactory:
    CRAWLERS: dict[str, Type[AbstractCrawler]] = _LazyCrawlerRegistry(_CRAWLER_SPECS)

    @staticmethod
    def create_crawler(platform: str) -> AbstractCrawler:
        crawler_class = CrawlerFactory.CRAWLERS.get(platform)
        if not crawler_class:
            supported = ", ".join(sorted(CrawlerFactory.CRAWLERS.keys()))
            raise ValueError(f"Invalid media platform: {platform!r}. Supported: {supported}")
        return crawler_class()


crawler: Optional[AbstractCrawler] = None


def _flush_excel_if_needed() -> None:
    if config.SAVE_DATA_OPTION != "excel":
        return

    try:
        from store.excel_store_base import ExcelStoreBase

        ExcelStoreBase.flush_all()
        print("[Main] Excel files saved successfully")
    except Exception as e:
        print(f"[Main] Error flushing Excel data: {e}")


async def main() -> None:
    global crawler

    args = await cmd_arg.parse_cmd()
    if args.init_db:
        await db.init_db(args.init_db)
        print(f"Database {args.init_db} initialized successfully.")
        return

    # 数据库保存模式下自动建表，避免首次运行时出现 no such table 错误
    if config.SAVE_DATA_OPTION in ("sqlite", "mysql", "db", "postgres"):
        await db.init_db(config.SAVE_DATA_OPTION)

    crawler = CrawlerFactory.create_crawler(platform=config.PLATFORM)
    await crawler.start()

    _flush_excel_if_needed()


async def async_cleanup() -> None:
    global crawler
    if crawler:
        if getattr(crawler, "cdp_manager", None):
            try:
                # 复用的浏览器要留到本轮结束，由自动跟踪调度器关闭
                keep_browser = tracking_browser_mode() == "reuse"
                await crawler.cdp_manager.cleanup(force=not keep_browser)
            except Exception as e:
                error_msg = str(e).lower()
                if "closed" not in error_msg and "disconnected" not in error_msg:
                    print(f"[Main] Error cleaning up CDP browser: {e}")

        elif getattr(crawler, "browser_context", None):
            try:
                await crawler.browser_context.close()
            except Exception as e:
                error_msg = str(e).lower()
                if "closed" not in error_msg and "disconnected" not in error_msg:
                    print(f"[Main] Error closing browser context: {e}")

    if config.SAVE_DATA_OPTION in ("db", "sqlite"):
        await db.close()

if __name__ == "__main__":
    from tools.app_runner import run

    def _force_stop() -> None:
        c = crawler
        if not c:
            return
        cdp_manager = getattr(c, "cdp_manager", None)
        launcher = getattr(cdp_manager, "launcher", None)
        if not launcher:
            return
        try:
            launcher.cleanup()
        except Exception:
            pass

    run(main, async_cleanup, cleanup_timeout_seconds=15.0, on_first_interrupt=_force_stop)
