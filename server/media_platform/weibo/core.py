# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
# @Time    : 2023/12/23 15:41
# @Desc    : Weibo crawler main workflow code

import asyncio
import os
# import random  # Removed as we now use fixed config.CRAWLER_MAX_SLEEP_SEC intervals
from asyncio import Task
from typing import Dict, List, Optional, Tuple

from playwright.async_api import (
    BrowserContext,
    BrowserType,
    Page,
    Playwright,
    async_playwright,
)

import config
from paths import LIBS_DIR
from tools.account_profile import profile_dir as account_profile_dir
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader
from media_platform.creator_resume import (
    checkpoint_allowed as creator_checkpoint_allowed,
)
from media_platform.creator_resume import creator_resume_settings, creator_scope_settings
from proxy.proxy_ip_pool import IpInfoModel, create_ip_pool
from store import weibo as weibo_store
from tools import utils
from tools.crawl_progress import (
    get_comment_cursor,
    record_comment_cursor,
    record_creator_checkpoint,
    record_detail_checkpoint,
    record_search_checkpoint,
)
from tools.cdp_browser import CDPBrowserManager
from var import crawler_type_var, source_keyword_var

from . import media as weibo_media
from .client import WeiboClient, _mblog_create_time
from .exception import DataFetchError
from .field import SearchType
from .help import filter_search_result_card
from .login import WeiboLogin


class WeiboCrawler(AbstractCrawler):
    context_page: Page
    wb_client: WeiboClient
    browser_context: BrowserContext
    cdp_manager: Optional[CDPBrowserManager]

    def __init__(self):
        self.index_url = "https://www.weibo.com"
        self.mobile_index_url = "https://m.weibo.cn"
        self.cookie_urls = [self.mobile_index_url]
        self.user_agent = utils.get_user_agent()
        self.mobile_user_agent = utils.get_mobile_user_agent()
        self.cdp_manager = None
        self.ip_proxy_pool = None  # Proxy IP pool for automatic proxy refresh
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        playwright_proxy_format, httpx_proxy_format = None, None
        if config.ENABLE_IP_PROXY:
            self.ip_proxy_pool = await create_ip_pool(config.IP_PROXY_POOL_COUNT, enable_validate_ip=True)
            ip_proxy_info: IpInfoModel = await self.ip_proxy_pool.get_proxy()
            playwright_proxy_format, httpx_proxy_format = utils.format_proxy_info(ip_proxy_info)

        async with async_playwright() as playwright:
            # Select launch mode based on configuration
            if config.ENABLE_CDP_MODE:
                utils.logger.info("[WeiboCrawler] Launching browser with CDP mode")
                self.browser_context = await self.launch_browser_with_cdp(
                    playwright,
                    playwright_proxy_format,
                    self.mobile_user_agent,
                    headless=config.CDP_HEADLESS,
                )
            else:
                utils.logger.info("[WeiboCrawler] Launching browser with standard mode")
                # Launch a browser context.
                chromium = playwright.chromium
                self.browser_context = await self.launch_browser(chromium, None, self.mobile_user_agent, headless=config.HEADLESS)

                # stealth.min.js is a js script to prevent the website from detecting the crawler.
                await self.browser_context.add_init_script(path=str(LIBS_DIR / "stealth.min.js"))


            await utils.inject_configured_cookies(self.browser_context, "wb")
            self.context_page = await self.browser_context.new_page()
            await self.context_page.goto(self.index_url)
            await asyncio.sleep(2)

            # Create a client to interact with the weibo website.
            self.wb_client = await self.create_weibo_client(httpx_proxy_format)
            if not await self.wb_client.pong():
                is_headless = config.CDP_HEADLESS if config.ENABLE_CDP_MODE else config.HEADLESS
                if config.LOGIN_TYPE == "cookie" or is_headless:
                    await utils.handle_expired_login(
                        "wb", "微博登录态已失效或过期，请前往「平台登录配置」更新登录态后再开始采集"
                    )
                    return
                login_obj = WeiboLogin(
                    login_type=config.LOGIN_TYPE,
                    login_phone="",  # your phone number
                    browser_context=self.browser_context,
                    context_page=self.context_page,
                    cookie_str=config.COOKIES,
                )
                await login_obj.begin()

                # After successful login, redirect to mobile website and update mobile cookies
                utils.logger.info("[WeiboCrawler.start] redirect weibo mobile homepage and update cookies on mobile platform")
                await self.context_page.goto(self.mobile_index_url)
                await asyncio.sleep(3)
                # Only get mobile cookies to avoid confusion between PC and mobile cookies
                await self.wb_client.update_cookies(
                    browser_context=self.browser_context,
                    urls=self.cookie_urls,
                )
                if not await self.wb_client.pong():
                    await utils.handle_expired_login(
                        "wb", "微博登录未完成或登录态已失效，请前往「平台登录配置」更新登录态"
                    )
                    return

            crawler_type_var.set(config.CRAWLER_TYPE)
            if config.CRAWLER_TYPE == "search":
                # Search for video and retrieve their comment information.
                await self.search()
            elif config.CRAWLER_TYPE == "detail":
                # Get the information and comments of the specified post
                await self.get_specified_notes()
            elif config.CRAWLER_TYPE == "creator":
                # Get creator's information and their notes and comments
                await self.get_creators_and_notes()
            else:
                pass
            utils.logger.info("[WeiboCrawler.start] Weibo Crawler finished ...")

    async def search(self):
        """
        search weibo note with keywords
        :return:
        """
        utils.logger.info("[WeiboCrawler.search] Begin search weibo keywords")
        max_notes_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        start_page = config.START_PAGE
        resume_index = max(0, int(config.RESUME_KEYWORD_INDEX or 0))
        resume_page = max(0, int(config.RESUME_PAGE or 0))

        # Set the search type based on the configuration for weibo
        if config.WEIBO_SEARCH_TYPE == "default":
            search_type = SearchType.DEFAULT
        elif config.WEIBO_SEARCH_TYPE == "real_time":
            search_type = SearchType.REAL_TIME
        elif config.WEIBO_SEARCH_TYPE == "popular":
            search_type = SearchType.POPULAR
        elif config.WEIBO_SEARCH_TYPE == "video":
            search_type = SearchType.VIDEO
        else:
            utils.logger.error(f"[WeiboCrawler.search] Invalid WEIBO_SEARCH_TYPE: {config.WEIBO_SEARCH_TYPE}")
            return

        for keyword_index, keyword in enumerate(config.KEYWORDS.split(",")):
            keyword = keyword.strip()
            if not keyword:
                continue
            if keyword_index < resume_index:
                utils.logger.info(f"[WeiboCrawler.search] Skip keyword {keyword} (collected in the interrupted run)")
                continue
            # 断点续爬：中断关键词从已完成页的下一页继续，已采条数从 0 重新计
            keyword_start = (
                max(start_page, resume_page + 1)
                if keyword_index == resume_index and resume_page > 0
                else start_page
            )
            source_keyword_var.set(keyword)
            utils.logger.info(f"[WeiboCrawler.search] Current search keyword: {keyword}")
            page = 1
            collected_count = 0
            while collected_count < max_notes_count:
                if page < keyword_start:
                    utils.logger.info(f"[WeiboCrawler.search] Skip page: {page}")
                    page += 1
                    continue
                utils.logger.info(f"[WeiboCrawler.search] search weibo keyword: {keyword}, page: {page}")
                search_res = await self.wb_client.get_note_by_keyword(keyword=keyword, page=page, search_type=search_type)
                note_id_list: List[str] = []
                note_list = filter_search_result_card(search_res.get("cards"))[: max_notes_count - collected_count]
                if not note_list:
                    break
                # If full text fetching is enabled, batch get full text of posts
                note_list = await self.batch_get_notes_full_text(note_list)
                for note_item in note_list:
                    if note_item and collected_count < max_notes_count:
                        mblog: Dict = note_item.get("mblog")
                        if mblog:
                            note_id_list.append(mblog.get("id"))
                            await weibo_store.update_weibo_note(note_item)
                            await self.download_media(mblog)
                            collected_count += 1

                page += 1
                await self.batch_get_notes_comments(note_id_list)
                # 评论也落了库才记断点；page 已自增，完成页是 page-1
                await record_search_checkpoint(keyword_index, page - 1, keyword)
                if collected_count >= max_notes_count:
                    break

                # Sleep after page navigation
                await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)
                utils.logger.info(f"[WeiboCrawler.search] Sleeping for {config.CRAWLER_MAX_SLEEP_SEC} seconds after page {page-1}")
    async def get_specified_notes(self):
        """
        get specified notes info
        :return:
        """
        semaphore = asyncio.Semaphore(config.MAX_CONCURRENCY_NUM)
        total = len(config.WEIBO_SPECIFIED_ID_LIST)
        resume_ids = set(config.RESUME_DETAIL_IDS)
        pending_ids = [
            note_id for note_id in config.WEIBO_SPECIFIED_ID_LIST if note_id not in resume_ids
        ]
        if len(pending_ids) != total:
            utils.logger.info(
                "[WeiboCrawler.get_specified_notes] "
                f"skipping {total - len(pending_ids)} notes already finished by the interrupted run"
            )

        task_list = [self.get_note_info_task(note_id=note_id, semaphore=semaphore) for note_id in pending_ids]
        video_details = await asyncio.gather(*task_list)
        for note_id, note_item in zip(pending_ids, video_details):
            if note_item:
                await weibo_store.update_weibo_note(note_item)
                mblog = note_item.get("mblog")
                if mblog:
                    await self.download_media(mblog)
                if not config.ENABLE_GET_COMMENTS:
                    await record_detail_checkpoint(note_id, total)
        await self.batch_get_notes_comments(pending_ids, checkpoint_total=total)

    async def get_note_info_task(self, note_id: str, semaphore: asyncio.Semaphore) -> Optional[Dict]:
        """
        Get note detail task
        :param note_id:
        :param semaphore:
        :return:
        """
        async with semaphore:
            try:
                result = await self.wb_client.get_note_info_by_id(note_id)

                # Sleep after fetching note details
                await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)
                utils.logger.info(f"[WeiboCrawler.get_note_info_task] Sleeping for {config.CRAWLER_MAX_SLEEP_SEC} seconds after fetching note details {note_id}")

                return result
            except DataFetchError as ex:
                utils.logger.error(f"[WeiboCrawler.get_note_info_task] Get note detail error: {ex}")
                return None
            except KeyError as ex:
                utils.logger.error(f"[WeiboCrawler.get_note_info_task] have not fund note detail note_id:{note_id}, err: {ex}")
                return None

    async def batch_get_notes_comments(
        self, note_id_list: List[str], checkpoint_total: Optional[int] = None
    ):
        """
        batch get notes comments
        :param note_id_list:
        :return:
        """
        if not config.ENABLE_GET_COMMENTS:
            utils.logger.info(f"[WeiboCrawler.batch_get_note_comments] Crawling comment mode is not enabled")
            return

        utils.logger.info(f"[WeiboCrawler.batch_get_notes_comments] note ids:{note_id_list}")
        semaphore = asyncio.Semaphore(config.MAX_CONCURRENCY_NUM)
        task_list: List[Task] = []
        for note_id in note_id_list:
            task = asyncio.create_task(
                self.get_note_comments(note_id, semaphore, checkpoint_total=checkpoint_total),
                name=note_id,
            )
            task_list.append(task)
        await asyncio.gather(*task_list)

    async def get_note_comments(
        self,
        note_id: str,
        semaphore: asyncio.Semaphore,
        checkpoint_total: Optional[int] = None,
    ):
        """
        get comment for note id
        :param note_id:
        :param semaphore:
        :return:
        """
        async with semaphore:
            try:
                utils.logger.info(f"[WeiboCrawler.get_note_comments] begin get note_id: {note_id} comments ...")

                # Sleep before fetching comments
                await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)
                utils.logger.info(f"[WeiboCrawler.get_note_comments] Sleeping for {config.CRAWLER_MAX_SLEEP_SEC} seconds before fetching comments for note {note_id}")

                start_cursor = ""
                on_cursor = None
                if config.CRAWLER_TYPE == "detail":
                    start_cursor = await get_comment_cursor(note_id)

                    async def on_cursor(cursor: str) -> None:
                        await record_comment_cursor(note_id, cursor)

                await self.wb_client.get_note_all_comments(
                    note_id=note_id,
                    crawl_interval=config.CRAWLER_MAX_SLEEP_SEC,  # Use fixed interval instead of random
                    callback=weibo_store.batch_update_weibo_note_comments,
                    max_count=config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES,
                    start_cursor=start_cursor,
                    on_cursor=on_cursor,
                )
                if config.CRAWLER_TYPE == "detail":
                    await record_detail_checkpoint(note_id, checkpoint_total)
            except DataFetchError as ex:
                utils.logger.error(f"[WeiboCrawler.get_note_comments] get note_id: {note_id} comment error: {ex}")
            except Exception as e:
                utils.logger.error(f"[WeiboCrawler.get_note_comments] may be been blocked, err:{e}")

    async def download_media(self, mblog: Dict) -> None:
        """下载微博的媒体资源（配图，或视频 + 封面）

        :param mblog: 微博正文数据
        """
        if not config.ENABLE_GET_MEDIA:
            return
        try:
            items = weibo_media.build_media_items(mblog)
            if items:
                await self._get_media_downloader().download_all(items)
        except Exception as exc:
            # 媒体下载是旁路能力，解析异常/网络异常都不能中断爬取主流程
            utils.logger.error(f"[WeiboCrawler.download_media] 媒体下载异常: {exc}")

    def _get_media_downloader(self) -> MediaDownloader:
        """惰性创建媒体下载器，并同步最新的代理与 UA（代理池是就地刷新的）"""
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform="wb",
                proxy=getattr(self.wb_client, "proxy", None),
                extra_headers=self._media_headers(),
            )
        else:
            self._media_downloader.update_credentials(
                proxy=getattr(self.wb_client, "proxy", None),
                extra_headers=self._media_headers(),
            )
        return self._media_downloader

    def _media_headers(self) -> Dict:
        """媒体请求头：平台 Referer（防盗链）+ UA。

        client.headers 里含 Cookie，不能整体透传到 CDN 请求上，因此只取 UA。
        """
        headers = {"Referer": "https://weibo.com/"}
        client_headers = getattr(self.wb_client, "headers", {}) or {}
        if client_headers.get("User-Agent"):
            headers["User-Agent"] = client_headers["User-Agent"]
        return headers

    async def get_creators_and_notes(self) -> None:
        """
        Get creator's information and their notes and comments
        Returns:

        """
        utils.logger.info("[WeiboCrawler.get_creators_and_notes] Begin get weibo creators")
        try:
            (
                resume,
                boundary,
                boundary_id,
                resume_max_count,
                resume_published_after,
            ) = creator_resume_settings("WeiboCrawler")
            if resume:
                scope, max_count, published_after = (
                    f"resume:{resume}",
                    resume_max_count,
                    resume_published_after,
                )
            else:
                max_count, published_after = creator_scope_settings("WeiboCrawler")[1:]
        except ValueError as e:
            utils.logger.error(f"[WeiboCrawler.get_creators_and_notes] {e}")
            return

        utils.logger.info(
            "[WeiboCrawler.get_creators_and_notes] "
            f"max_count={max_count}, published_after={published_after}, "
            f"resume={resume or '-'}, boundary={boundary}"
        )

        # 与抖音同口径：单创作者且非「向新补采」才落断点
        checkpoint_enabled = creator_checkpoint_allowed(len(config.WEIBO_CREATOR_ID_LIST), resume)
        checkpoint_ctx: Dict = {"user_id": "", "cursor": "", "processed": 0}

        async def record_processed_note(note_item: Dict) -> None:
            if not checkpoint_enabled:
                return
            mblog = (note_item or {}).get("mblog") or {}
            created = _mblog_create_time(note_item)
            note_id = str(mblog.get("id") or "")
            if created <= 0 or not note_id:
                return
            checkpoint_ctx["processed"] += 1
            await record_creator_checkpoint(
                checkpoint_ctx["user_id"],
                created,
                note_id,
                checkpoint_ctx["cursor"],
                checkpoint_ctx["processed"],
            )

        async def remember_scan_cursor(_cards: List[Dict], since_id: str) -> None:
            if checkpoint_enabled:
                checkpoint_ctx["cursor"] = str(since_id or "")

        async def save_notes_with_full_text(note_list: List[Dict]):
            # If full text fetching is enabled, batch get full text first
            updated_note_list = await self.batch_get_notes_full_text(note_list)
            await weibo_store.batch_update_weibo_notes(updated_note_list)
            for note_item in updated_note_list:
                mblog = (note_item or {}).get("mblog")
                if mblog:
                    await self.download_media(mblog)
                if checkpoint_enabled:
                    await record_processed_note(note_item)

        for user_id in config.WEIBO_CREATOR_ID_LIST:
            createor_info_res: Dict = await self.wb_client.get_creator_info_by_id(creator_id=user_id)
            if createor_info_res:
                createor_info: Dict = createor_info_res.get("userInfo", {})
                utils.logger.info(f"[WeiboCrawler.get_creators_and_notes] creator info: {createor_info}")
                if not createor_info:
                    raise DataFetchError("Get creator info error")
                await weibo_store.save_creator(user_id, user_info=createor_info)

                checkpoint_ctx["user_id"] = user_id
                checkpoint_ctx["cursor"] = ""
                checkpoint_ctx["processed"] = 0

                # Get all note information of the creator
                all_notes_list = await self.wb_client.get_all_notes_by_creator_id(
                    creator_id=user_id,
                    container_id=f"107603{user_id}",
                    crawl_interval=0,
                    callback=save_notes_with_full_text,
                    resume=resume,
                    boundary=boundary,
                    boundary_id=boundary_id,
                    published_after=published_after,
                    max_count=max_count,
                    on_page=remember_scan_cursor,
                )

                note_ids = [note_item.get("mblog", {}).get("id") for note_item in all_notes_list if note_item.get("mblog", {}).get("id")]
                await self.batch_get_notes_comments(note_ids)

            else:
                utils.logger.error(f"[WeiboCrawler.get_creators_and_notes] get creator info error, creator_id:{user_id}")

    async def create_weibo_client(self, httpx_proxy: Optional[str]) -> WeiboClient:
        """Create xhs client"""
        utils.logger.info("[WeiboCrawler.create_weibo_client] Begin create weibo API client ...")
        cookie_str, cookie_dict = await utils.convert_browser_context_cookies(
            self.browser_context,
            urls=self.cookie_urls,
        )
        weibo_client_obj = WeiboClient(
            proxy=httpx_proxy,
            headers={
                "User-Agent": utils.get_mobile_user_agent(),
                "Cookie": cookie_str,
                "Origin": "https://m.weibo.cn",
                "Referer": "https://m.weibo.cn",
                "Content-Type": "application/json;charset=UTF-8",
            },
            playwright_page=self.context_page,
            cookie_dict=cookie_dict,
            proxy_ip_pool=self.ip_proxy_pool,  # Pass proxy pool for automatic refresh
        )
        return weibo_client_obj

    async def launch_browser(
        self,
        chromium: BrowserType,
        playwright_proxy: Optional[Dict],
        user_agent: Optional[str],
        headless: bool = True,
    ) -> BrowserContext:
        """Launch browser and create browser context"""
        utils.logger.info("[WeiboCrawler.launch_browser] Begin create browser context ...")
        if config.SAVE_LOGIN_STATE:
            user_data_dir = str(account_profile_dir(config.PLATFORM, config.ACCOUNT_ID))  # type: ignore
            browser_context = await chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                accept_downloads=True,
                headless=headless,
                proxy=playwright_proxy,  # type: ignore
                viewport={
                    "width": 1920,
                    "height": 1080
                },
                user_agent=user_agent,
                channel="chrome",  # Use system's Chrome stable version
            )
            return browser_context
        else:
            browser = await chromium.launch(headless=headless, proxy=playwright_proxy, channel="chrome")  # type: ignore
            browser_context = await browser.new_context(viewport={"width": 1920, "height": 1080}, user_agent=user_agent)
            return browser_context

    async def launch_browser_with_cdp(
        self,
        playwright: Playwright,
        playwright_proxy: Optional[Dict],
        user_agent: Optional[str],
        headless: bool = True,
    ) -> BrowserContext:
        """
        Launch browser with CDP mode
        """
        try:
            self.cdp_manager = CDPBrowserManager()
            browser_context = await self.cdp_manager.launch_and_connect(
                playwright=playwright,
                playwright_proxy=playwright_proxy,
                user_agent=user_agent,
                headless=headless,
            )

            # Display browser information
            browser_info = await self.cdp_manager.get_browser_info()
            utils.logger.info(f"[WeiboCrawler] CDP browser info: {browser_info}")

            return browser_context

        except Exception as e:
            utils.logger.error(f"[WeiboCrawler] CDP mode startup failed, falling back to standard mode: {e}")
            # Fallback to standard mode
            chromium = playwright.chromium
            return await self.launch_browser(chromium, playwright_proxy, user_agent, headless)

    async def get_note_full_text(self, note_item: Dict) -> Dict:
        """
        Get full text content of a post
        If the post content is truncated (isLongText=True), request the detail API to get complete content
        :param note_item: Post data, contains mblog field
        :return: Updated post data
        """
        if not config.ENABLE_WEIBO_FULL_TEXT:
            return note_item

        mblog = note_item.get("mblog", {})
        if not mblog:
            return note_item

        # Check if it's a long text
        is_long_text = mblog.get("isLongText", False)
        if not is_long_text:
            return note_item

        note_id = mblog.get("id")
        if not note_id:
            return note_item

        try:
            utils.logger.info(f"[WeiboCrawler.get_note_full_text] Fetching full text for note: {note_id}")
            full_note = await self.wb_client.get_note_info_by_id(note_id)
            if full_note and full_note.get("mblog"):
                # Replace original content with complete content
                note_item["mblog"] = full_note["mblog"]
                utils.logger.info(f"[WeiboCrawler.get_note_full_text] Successfully fetched full text for note: {note_id}")

            # Sleep after request to avoid rate limiting
            await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)
        except DataFetchError as ex:
            utils.logger.error(f"[WeiboCrawler.get_note_full_text] Failed to fetch full text for note {note_id}: {ex}")
        except Exception as ex:
            utils.logger.error(f"[WeiboCrawler.get_note_full_text] Unexpected error for note {note_id}: {ex}")

        return note_item

    async def batch_get_notes_full_text(self, note_list: List[Dict]) -> List[Dict]:
        """
        Batch get full text content of posts
        :param note_list: List of posts
        :return: Updated list of posts
        """
        if not config.ENABLE_WEIBO_FULL_TEXT:
            return note_list

        result = []
        for note_item in note_list:
            updated_note = await self.get_note_full_text(note_item)
            result.append(updated_note)
        return result

    async def close(self):
        """Close browser context"""
        # Special handling if using CDP mode
        if self.cdp_manager:
            await self.cdp_manager.cleanup()
            self.cdp_manager = None
        else:
            await self.browser_context.close()
        utils.logger.info("[WeiboCrawler.close] Browser context closed ...")
