# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import asyncio
import json
import os
import random
import urllib.parse
from asyncio import Task
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from playwright.async_api import (
    BrowserContext,
    BrowserType,
    Page,
    Playwright,
    async_playwright,
)
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

import config
from paths import LIBS_DIR
from tools.account_profile import profile_dir as account_profile_dir
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader
from media_platform.creator_resume import (
    checkpoint_allowed as _creator_checkpoint_allowed,
)
from media_platform.creator_resume import (
    creator_resume_settings as _shared_creator_resume_settings,
)
from media_platform.creator_resume import (
    creator_scope_settings as _shared_creator_scope_settings,
)
from media_platform.creator_resume import within_resume as _shared_within_resume
from media_platform.douyin.human_verify import (
    HEADFUL_OFFSCREEN_ARGS,
    HEADFUL_VISIBLE_ARGS,
)
from proxy.proxy_ip_pool import IpInfoModel, create_ip_pool
from store import douyin as douyin_store
from tools import utils
from tools.crawl_progress import (
    get_comment_cursor,
    record_comment_cursor,
    record_creator_checkpoint,
    record_detail_checkpoint,
    record_discovered_contents,
    record_failure,
    record_search_checkpoint,
    record_skipped,
    record_target_title,
    set_stop_reason,
)
from tools.creator_hash_map import remember as remember_creator_hash
from tools.creator_resolution_cache import lookup as lookup_creator
from tools.creator_resolution_cache import remember as remember_creator
from tools.cdp_browser import CDPBrowserManager
from tools.user_hash import anonymize_user_id, mask_nickname
from var import crawler_type_var, source_keyword_var

from . import media as douyin_media
from .client import (
    DouYinClient,
    _aweme_create_time,
    douyin_search_block_reason,
    extract_aweme_count,
    extract_douyin_user_candidates,
)
from .exception import (
    DataFetchError,
    DouYinAwemeUnavailable,
    DouYinEmptyResponseError,
    DouYinHumanVerificationRequired,
    DouYinSearchBlocked,
)
from .field import PublishTimeType
from .help import parse_video_info_from_url, parse_creator_info_from_url
from .login import DouYinLogin

# 抖音首页的 `load` 事件要等完视频预加载与埋点，经常超过 Playwright 默认的 30s；
# 2026-11-05 那次首页推荐流就是这么以「Page.goto: Timeout 30000ms exceeded」直接失败的。
# 后续真正干活的是「在页面上下文里发请求」，只依赖 DOM 可用，所以等 domcontentloaded 就够，
# 超时上限给到 60s，再把超时降级成警告而不是整轮采集直接挂掉。
DOUYIN_INDEX_NAV_TIMEOUT_MS = 60_000


def _creator_scope_settings() -> Tuple[str, int, int]:
    """Return (scope, latest max_count, since epoch) for Douyin creator mode."""
    return _shared_creator_scope_settings("DouYinCrawler")


def _creator_skip_ids() -> frozenset[str]:
    """Aweme IDs a previous run already collected locally (set for favorites "all" runs)."""
    path = str(getattr(config, "CRAWLER_CREATOR_SKIP_IDS_PATH", "") or "").strip()
    if not path:
        return frozenset()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        utils.logger.warning(f"[DouYinCrawler] Failed to load creator skip list {path!r}: {exc}")
        return frozenset()

    ids = payload.get("ids") if isinstance(payload, dict) else payload
    if not isinstance(ids, list):
        return frozenset()
    return frozenset(str(item).strip() for item in ids if str(item).strip())


def _creator_resume_settings() -> Tuple[str, int, str, int, int]:
    """Return (resume, boundary, boundary_id, max_count, published_after) for Douyin resume mode."""
    return _shared_creator_resume_settings("DouYinCrawler")


def has_collectable_content(aweme_item: Dict) -> bool:
    """首页推荐流夹着推荐位/直播卡片（如 aweme_type=101），既无文案也无媒体。

    这类卡片入库只会得到一张空白素材（标题、封面、作者全空），在采集阶段直接丢弃；
    真正有作品内容的卡片至少有文案或可下载的视频/图集。
    """
    if str(aweme_item.get("desc") or "").strip():
        return True
    if douyin_media.extract_video_urls(aweme_item):
        return True
    if douyin_media.extract_image_urls(aweme_item):
        return True
    return False


def _to_positive_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def build_preview_candidate(
    aweme_item: Dict, aweme_id: str, *, include_play_url: bool = False
) -> Dict:
    """预览卡片只用轻量字段：封面、标题、作者、点赞、时长。

    签名 CDN 地址会过期，候选文件里不保存可下载地址；勾选后按 id 重新拉详情，
    才能拿到当次有效的新地址。搜索预览额外带一条 play_url，只用于当场试看
    （不进库、不下载），过期后播放失败不影响勾选采集。
    """
    author = aweme_item.get("author")
    if not isinstance(author, dict):
        author = {}
    statistics = aweme_item.get("statistics")
    if not isinstance(statistics, dict):
        statistics = {}
    video = aweme_item.get("video")
    if not isinstance(video, dict):
        video = {}

    is_video = bool(douyin_media.extract_video_urls(aweme_item))
    cover = douyin_media.extract_cover_url(aweme_item)
    if not cover and not is_video:
        images = douyin_media.extract_image_urls(aweme_item)
        cover = images[0] if images else ""

    return {
        "aweme_id": aweme_id,
        "title": str(aweme_item.get("desc") or "").strip(),
        "cover": cover,
        "author": mask_nickname(str(author.get("nickname") or "")),
        "liked_count": _to_positive_int(statistics.get("digg_count")),
        "duration_ms": _to_positive_int(video.get("duration")) if is_video else 0,
        "aweme_type": str(aweme_item.get("aweme_type") or ""),
        "kind": "video" if is_video else "gallery",
        "url": (
            f"https://www.douyin.com/video/{aweme_id}"
            if is_video
            else f"https://www.douyin.com/note/{aweme_id}"
        ),
        "play_url": (
            (douyin_media.extract_video_urls(aweme_item) or [""])[0]
            if include_play_url and is_video
            else ""
        ),
    }


def write_homefeed_preview(path: str, candidates: List[Dict]) -> None:
    """原子写候选文件：先写 .tmp 再 replace，前端不会读到半截 JSON。"""
    target = Path(path)
    payload = {
        "platform": "dy",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "candidates": candidates,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)


class DouYinCrawler(AbstractCrawler):
    context_page: Page
    dy_client: DouYinClient
    browser_context: BrowserContext
    cdp_manager: Optional[CDPBrowserManager]

    def __init__(self) -> None:
        self.index_url = "https://www.douyin.com"
        self.cookie_urls = [
            "https://douyin.com",
            self.index_url,
            "https://creator.douyin.com",
            "https://douhot.douyin.com",
            "https://live.douyin.com",
        ]
        self.cdp_manager = None
        self.ip_proxy_pool = None  # Proxy IP pool for automatic proxy refresh
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self) -> None:
        playwright_proxy_format, httpx_proxy_format = None, None
        if config.ENABLE_IP_PROXY:
            self.ip_proxy_pool = await create_ip_pool(config.IP_PROXY_POOL_COUNT, enable_validate_ip=True)
            ip_proxy_info: IpInfoModel = await self.ip_proxy_pool.get_proxy()
            playwright_proxy_format, httpx_proxy_format = utils.format_proxy_info(ip_proxy_info)

        async with async_playwright() as playwright:
            # Select startup mode based on configuration
            if config.ENABLE_CDP_MODE:
                utils.logger.info("[DouYinCrawler] 使用CDP模式启动浏览器")
                self.browser_context = await self.launch_browser_with_cdp(
                    playwright,
                    playwright_proxy_format,
                    None,
                    headless=config.CDP_HEADLESS,
                )
            else:
                utils.logger.info("[DouYinCrawler] 使用标准模式启动浏览器")
                # Launch a browser context.
                chromium = playwright.chromium
                self.browser_context = await self.launch_browser(
                    chromium,
                    playwright_proxy_format,
                    user_agent=None,
                    headless=config.HEADLESS,
                )
                # stealth.min.js is a js script to prevent the website from detecting the crawler.
                await self.browser_context.add_init_script(path=str(LIBS_DIR / "stealth.min.js"))

            await utils.inject_configured_cookies(self.browser_context, "dy")
            self.context_page = await self.browser_context.new_page()
            try:
                await self.context_page.goto(
                    self.index_url,
                    wait_until="domcontentloaded",
                    timeout=DOUYIN_INDEX_NAV_TIMEOUT_MS,
                )
            except PlaywrightTimeoutError as ex:
                # 首页资源长期不收敛，但 DOM 已经可用；cookie 也已注入，
                # 后面 pong()（读 cookie）与页面内取数都还能正常走，不该整轮作废。
                utils.logger.warning(
                    f"[DouYinCrawler] 首页导航超时，改用当前已加载的页面继续: {ex}"
                )

            self.dy_client = await self.create_douyin_client(httpx_proxy_format)
            if not await self.dy_client.pong(browser_context=self.browser_context):
                if config.LOGIN_TYPE == "cookie" or self._is_headless():
                    await utils.handle_expired_login(
                        "dy", "抖音登录态已失效或过期，请前往「平台登录配置」更新登录态后再开始采集"
                    )
                    return
                login_obj = DouYinLogin(
                    login_type=config.LOGIN_TYPE,
                    login_phone="",  # you phone number
                    browser_context=self.browser_context,
                    context_page=self.context_page,
                    cookie_str=config.COOKIES,
                )
                await login_obj.begin()
                await self.dy_client.update_cookies(
                    browser_context=self.browser_context,
                    urls=self.cookie_urls,
                )
                if not await self.dy_client.pong(browser_context=self.browser_context):
                    await utils.handle_expired_login(
                        "dy", "抖音扫码登录未完成或登录态未生效，请前往「平台登录配置」更新登录态"
                    )
                    return
            crawler_type_var.set(config.CRAWLER_TYPE)
            try:
                if config.CRAWLER_TYPE == "search":
                    # Search for notes and retrieve their comment information.
                    await self.search()
                elif config.CRAWLER_TYPE == "detail":
                    # Get the information and comments of the specified post
                    await self.get_specified_awemes()
                elif config.CRAWLER_TYPE == "creator":
                    # Get the information and comments of the specified creator
                    await self.get_creators_and_videos()
                elif config.CRAWLER_TYPE == "homefeed":
                    # Get the logged-in home recommendation feed
                    await self.get_home_feed()
            except DouYinHumanVerificationRequired as exc:
                # 账号通常并没有掉线，只是这一次会话被要求过滑块；不要再引导重新扫码
                utils.logger.error(f"[DouYinCrawler.start] {exc}")
                await set_stop_reason("human_verification", str(exc))

            utils.logger.info("[DouYinCrawler.start] Douyin Crawler finished ...")

    async def search(self) -> None:
        if bool(getattr(config, "PREVIEW_ONLY", False)):
            await self.search_preview()
            return
        utils.logger.info("[DouYinCrawler.start] Begin search douyin keywords")
        dy_limit_count = 10  # douyin limit page fixed value
        max_notes_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        start_page = config.START_PAGE  # start page number
        resume_index = max(0, int(config.RESUME_KEYWORD_INDEX or 0))
        resume_page = max(0, int(config.RESUME_PAGE or 0))
        for keyword_index, keyword in enumerate(config.KEYWORDS.split(",")):
            keyword = keyword.strip()
            if not keyword:
                continue
            if keyword_index < resume_index:
                utils.logger.info(f"[DouYinCrawler.search] Skip keyword {keyword} (collected in the interrupted run)")
                continue
            # 断点续爬：中断关键词从已完成页的下一页继续
            keyword_start = (
                max(start_page, resume_page + 1)
                if keyword_index == resume_index and resume_page > 0
                else start_page
            )
            source_keyword_var.set(keyword)
            utils.logger.info(f"[DouYinCrawler.search] Current keyword: {keyword}")
            aweme_list: List[str] = []
            page_ids = await self._search_by_page(keyword)
            if page_ids:
                aweme_list.extend(page_ids)
                utils.logger.info(
                    f"[DouYinCrawler.search] keyword:{keyword}, aweme_list:{aweme_list} (页面搜索)"
                )
                continue
            page = 0
            dy_search_id = ""
            while len(aweme_list) < max_notes_count:
                if page < keyword_start:
                    utils.logger.info(f"[DouYinCrawler.search] Skip {page}")
                    page += 1
                    continue
                try:
                    utils.logger.info(f"[DouYinCrawler.search] search douyin keyword: {keyword}, page: {page}")
                    posts_res = await self.dy_client.search_info_by_keyword(
                        keyword=keyword,
                        offset=page * dy_limit_count - dy_limit_count,
                        publish_time=PublishTimeType(config.PUBLISH_TIME_TYPE),
                        search_id=dy_search_id,
                    )
                    if posts_res.get("data") is None or posts_res.get("data") == []:
                        block_reason = douyin_search_block_reason(posts_res)
                        if block_reason:
                            utils.logger.error(
                                f"[DouYinCrawler.search] keyword: {keyword}, page: {page} blocked by douyin "
                                f"({block_reason}), search_nil_info={posts_res.get('search_nil_info')}. "
                                "稍后重试或更换网络/账号"
                            )
                            await set_stop_reason("risk_control", block_reason)
                        else:
                            utils.logger.warning(
                                f"[DouYinCrawler.search] keyword: {keyword}, page: {page} returned no results, "
                                f"status_code={posts_res.get('status_code')}, "
                                f"search_nil_info={posts_res.get('search_nil_info')}"
                            )
                            await set_stop_reason(
                                "no_results", f"status_code={posts_res.get('status_code')}"
                            )
                        break
                except DouYinEmptyResponseError as ex:
                    # 空响应不等于「账号被封」，文案里保留不确定性，别让用户白折腾重新扫码
                    utils.logger.error(
                        f"[DouYinCrawler.search] keyword: {keyword}, page: {page} 接口空响应: {ex}"
                    )
                    await utils.handle_expired_login(
                        "dy", "抖音接口连续返回空响应（多为风控拦截），请稍后重试或更新登录态"
                    )
                    break
                except DataFetchError as ex:
                    utils.logger.error(f"[DouYinCrawler.search] search douyin keyword: {keyword} failed: {ex}")
                    if "blocked" in str(ex).lower():
                        await utils.handle_expired_login(
                            "dy", "抖音登录凭证已失效或触发风控拦截，请重新扫码登录更新凭证"
                        )
                    else:
                        await set_stop_reason("error", "搜索请求失败")
                    break

                page += 1
                if "data" not in posts_res:
                    utils.logger.error(f"[DouYinCrawler.search] search douyin keyword: {keyword} failed，账号也许被风控了。")
                    await set_stop_reason("risk_control", "missing_data")
                    break
                dy_search_id = posts_res.get("extra", {}).get("logid", "")
                page_aweme_list = []
                for post_item in posts_res.get("data"):
                    if len(aweme_list) >= max_notes_count:
                        break
                    try:
                        aweme_info: Dict = (post_item.get("aweme_info") or post_item.get("aweme_mix_info", {}).get("mix_items")[0])
                    except TypeError:
                        continue
                    aweme_id = aweme_info.get("aweme_id", "")
                    if not aweme_id or aweme_id in aweme_list:
                        continue
                    aweme_list.append(aweme_id)
                    page_aweme_list.append(aweme_id)
                    await douyin_store.update_douyin_aweme(aweme_item=aweme_info)
                    await self.download_media(aweme_item=aweme_info)
                
                if not page_aweme_list:
                    break

                # Batch get note comments for the current page
                await self.batch_get_note_comments(page_aweme_list)
                # 抖音循环先自增 page 再处理，处理完的页号是 page-1
                await record_search_checkpoint(keyword_index, page - 1, keyword)

                if len(aweme_list) >= max_notes_count:
                    break

                # Sleep after each page navigation
                await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)
                utils.logger.info(f"[DouYinCrawler.search] Sleeping for {config.CRAWLER_MAX_SLEEP_SEC} seconds after page {page-1}")
            utils.logger.info(f"[DouYinCrawler.search] keyword:{keyword}, aweme_list:{aweme_list}")

    async def _preview_by_page(self, keyword: str) -> Tuple[List[Dict], bool]:
        """像正式采集那样先打开搜索结果页，收集页面自身发出的签名搜索响应。

        返回 (候选列表, 是否收到过匹配的搜索响应)。预览不入库、不下载、不取评论。
        页面不可用，或页面压根没发出搜索请求时返回 ([], False)，交给 API 兜底。
        """
        page = getattr(self, "context_page", None)
        if page is None:
            return [], False

        payloads: List[Dict] = []
        wake = asyncio.Event()
        path = "/aweme/v1/web/general/search/single/"

        def handler(response) -> None:
            if path not in response.url:
                return
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(response.url).query)
            if (query.get("search_channel") or [""])[0] != "aweme_general":
                return

            async def read() -> None:
                try:
                    payload = await response.json()
                except Exception:
                    return
                if isinstance(payload, dict):
                    payloads.append(payload)
                    wake.set()

            asyncio.ensure_future(read())

        max_notes_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        collected: List[Dict] = []
        seen: set[str] = set()
        saw_response = False
        blocked_reason = None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30.0
        processed = 0
        page.on("response", handler)
        try:
            url = f"https://www.douyin.com/search/{urllib.parse.quote(keyword)}?type=general"
            try:
                await page.goto(url, wait_until="domcontentloaded")
            except PlaywrightTimeoutError as ex:
                utils.logger.warning(
                    f"[DouYinCrawler.search_preview] 搜索页导航超时，继续监听已加载页面: {ex}"
                )
            while len(collected) < max_notes_count:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                try:
                    await asyncio.wait_for(wake.wait(), timeout=min(6.0, remaining))
                except asyncio.TimeoutError:
                    if payloads or remaining <= 6.0:
                        break
                wake.clear()
                while processed < len(payloads) and len(collected) < max_notes_count:
                    payload = payloads[processed]
                    processed += 1
                    saw_response = True
                    block_reason = douyin_search_block_reason(payload)
                    if block_reason:
                        blocked_reason = block_reason
                        break
                    for post_item in payload.get("data") or []:
                        if len(collected) >= max_notes_count:
                            break
                        if not isinstance(post_item, dict):
                            continue
                        try:
                            aweme_info = post_item.get("aweme_info") or post_item.get(
                                "aweme_mix_info", {}
                            ).get("mix_items")[0]
                        except (TypeError, IndexError, AttributeError):
                            continue
                        if not isinstance(aweme_info, dict):
                            continue
                        aweme_id = str(aweme_info.get("aweme_id") or "").strip()
                        if not aweme_id or aweme_id in seen:
                            continue
                        if not has_collectable_content(aweme_info):
                            continue
                        seen.add(aweme_id)
                        collected.append(
                            build_preview_candidate(aweme_info, aweme_id, include_play_url=True)
                        )
                if blocked_reason:
                    break
                if len(collected) < max_notes_count:
                    await page.evaluate("window.scrollBy(0, window.innerHeight * 2)")
        finally:
            page.remove_listener("response", handler)

        if blocked_reason:
            utils.logger.error(
                f"[DouYinCrawler.search_preview] 页面搜索被风控拦截 ({blocked_reason}): {keyword}"
            )
        elif not saw_response:
            utils.logger.warning(
                f"[DouYinCrawler.search_preview] 页面没有发出搜索请求（可能未登录或页面被限制）: {keyword}"
            )
        return collected, saw_response or bool(blocked_reason)

    async def search_preview(self) -> None:
        """关键词搜索预览：只抓候选卡片交给用户勾选，不入库、不下载、不取评论。"""
        utils.logger.info("[DouYinCrawler.search_preview] Begin search preview")
        preview_path = str(getattr(config, "HOMEFEED_PREVIEW_PATH", "") or "").strip()
        if not preview_path:
            await set_stop_reason("error", "预览模式缺少候选文件路径")
            return

        max_notes_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        limit_per_page = 10
        keywords = [item.strip() for item in config.KEYWORDS.split(",") if item.strip()]
        if not keywords:
            await set_stop_reason("no_results", "没有关键词")
            return

        candidates: List[Dict] = []
        seen: set[str] = set()
        for keyword in keywords:
            if len(candidates) >= max_notes_count:
                break
            source_keyword_var.set(keyword)
            utils.logger.info(f"[DouYinCrawler.search_preview] keyword: {keyword}")
            # 1) 页面搜索优先：先打开搜索结果页，收页面自身带签名的搜索响应（对齐正式采集）
            fetched_before = len(candidates)
            page_candidates, saw_page = await self._preview_by_page(keyword)
            for cand in page_candidates:
                if len(candidates) >= max_notes_count:
                    break
                if cand["aweme_id"] in seen:
                    continue
                seen.add(cand["aweme_id"])
                candidates.append(cand)
            new_count = len(candidates) - fetched_before
            if new_count:
                await record_discovered_contents(new_count)
            if len(candidates) >= max_notes_count:
                break

            # 2) 页面没发出搜索响应（页面不可用 / 未登录 / 被限制）时，再走 API 兜底
            if not saw_page:
                page = 0
                search_id = ""
                while len(candidates) < max_notes_count:
                    try:
                        payload = await self.dy_client.search_info_by_keyword(
                            keyword=keyword,
                            offset=page * limit_per_page,
                            publish_time=PublishTimeType(config.PUBLISH_TIME_TYPE),
                            search_id=search_id,
                        )
                    except DouYinEmptyResponseError as ex:
                        utils.logger.error(
                            f"[DouYinCrawler.search_preview] 接口空响应: {ex}"
                        )
                        await utils.handle_expired_login(
                            "dy", "抖音接口连续返回空响应（多为风控拦截），请稍后重试或更新登录态"
                        )
                        break
                    except DataFetchError as ex:
                        utils.logger.error(
                            f"[DouYinCrawler.search_preview] search failed: {ex}"
                        )
                        if "blocked" in str(ex).lower():
                            await utils.handle_expired_login(
                                "dy", "抖音登录凭证已失效或触发风控拦截，请重新扫码登录更新凭证"
                            )
                        else:
                            await set_stop_reason("error", "搜索请求失败")
                        break

                    block_reason = douyin_search_block_reason(payload)
                    if block_reason:
                        utils.logger.error(
                            f"[DouYinCrawler.search_preview] blocked by douyin ({block_reason})"
                        )
                        await set_stop_reason("risk_control", block_reason)
                        break

                    page += 1
                    search_id = (payload.get("extra") or {}).get("logid", "") or search_id
                    items = payload.get("data")
                    if not isinstance(items, list) or not items:
                        if not candidates:
                            await set_stop_reason(
                                "no_results", f"status_code={payload.get('status_code')}"
                            )
                        break

                    fetched_before = len(candidates)
                    for post_item in items:
                        if len(candidates) >= max_notes_count:
                            break
                        if not isinstance(post_item, dict):
                            continue
                        try:
                            aweme_info = post_item.get("aweme_info") or post_item.get(
                                "aweme_mix_info", {}
                            ).get("mix_items")[0]
                        except (TypeError, IndexError, AttributeError):
                            continue
                        if not isinstance(aweme_info, dict):
                            continue
                        aweme_id = str(aweme_info.get("aweme_id") or "").strip()
                        if not aweme_id or aweme_id in seen:
                            continue
                        if not has_collectable_content(aweme_info):
                            continue
                        seen.add(aweme_id)
                        candidates.append(
                            build_preview_candidate(
                                aweme_info, aweme_id, include_play_url=True
                            )
                        )

                    new_count = len(candidates) - fetched_before
                    if new_count:
                        await record_discovered_contents(new_count)
                    if not new_count:
                        utils.logger.warning(
                            f"[DouYinCrawler.search_preview] keyword {keyword} page {page - 1} 无新增候选"
                        )
                        break
                    if len(candidates) < max_notes_count:
                        # 预览只需要卡片，翻页间隔比正式采集短，60 条约 6 页
                        await asyncio.sleep(min(1.2, max(0.4, float(config.CRAWLER_MAX_SLEEP_SEC))))

        try:
            write_homefeed_preview(preview_path, candidates)
            utils.logger.info(
                f"[DouYinCrawler.search_preview] 预览完成，候选 {len(candidates)} 条 → {preview_path}"
            )
        except OSError as exc:
            utils.logger.error(
                f"[DouYinCrawler.search_preview] 候选文件写入失败 {preview_path!r}: {exc}"
            )
            await set_stop_reason("error", "候选文件写入失败")
        if not candidates:
            await set_stop_reason("no_results", "没有可采集的内容")
        utils.logger.info(
            f"[DouYinCrawler.search_preview] finished, candidates={len(candidates)}"
        )

    async def get_home_feed(self) -> None:
        """登录态首页推荐流：按刷新批次拉取，去重后入库。"""
        utils.logger.info("[DouYinCrawler.get_home_feed] Begin home feed")
        preview_only = bool(getattr(config, "PREVIEW_ONLY", False))
        preview_path = str(getattr(config, "HOMEFEED_PREVIEW_PATH", "") or "").strip()
        if preview_only and not preview_path:
            utils.logger.error(
                "[DouYinCrawler.get_home_feed] 预览模式缺少候选文件路径，无法交付勾选列表"
            )
            await set_stop_reason("error", "预览模式缺少候选文件路径")
            return
        max_notes_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        page_size = 10
        max_rounds = max(4, ((max_notes_count + page_size - 1) // page_size) * 3)
        source_keyword_var.set("首页推荐")
        collected: List[str] = []
        candidates: List[Dict] = []
        seen = set()
        skipped_total = 0
        blank_total = 0
        refresh_index = 1
        for _ in range(max_rounds):
            if len(collected) >= max_notes_count:
                break
            try:
                payload = await self.dy_client.get_home_feed(
                    count=page_size, refresh_index=refresh_index
                )
            except DouYinEmptyResponseError as ex:
                utils.logger.error(f"[DouYinCrawler.get_home_feed] 接口空响应: {ex}")
                await utils.handle_expired_login(
                    "dy", "抖音接口连续返回空响应（多为风控拦截），请稍后重试或更新登录态"
                )
                break
            except DataFetchError as ex:
                utils.logger.error(f"[DouYinCrawler.get_home_feed] feed request failed: {ex}")
                if "blocked" in str(ex).lower():
                    await utils.handle_expired_login(
                        "dy", "抖音登录凭证已失效或触发风控拦截，请前往「平台登录配置」更新登录态后重试"
                    )
                else:
                    await set_stop_reason("error", "首页推荐请求失败")
                break
            refresh_index += 1

            block_reason = douyin_search_block_reason(payload)
            if block_reason:
                utils.logger.error(
                    f"[DouYinCrawler.get_home_feed] blocked by douyin ({block_reason})"
                )
                await set_stop_reason("risk_control", block_reason)
                break

            items = payload.get("aweme_list")
            if not isinstance(items, list):
                items = payload.get("data") if isinstance(payload.get("data"), list) else []
            if not items:
                utils.logger.warning(
                    f"[DouYinCrawler.get_home_feed] empty batch, status_code={payload.get('status_code')}"
                )
                if not collected:
                    await set_stop_reason(
                        "no_results", f"status_code={payload.get('status_code')}"
                    )
                break

            page_ids: List[str] = []
            fetched_before = len(candidates)
            for item in items:
                if not isinstance(item, dict):
                    continue
                aweme_info = item.get("aweme_info") if isinstance(item.get("aweme_info"), dict) else item
                aweme_id = str(aweme_info.get("aweme_id") or "").strip()
                if not aweme_id:
                    continue
                if aweme_id in seen:
                    skipped_total += 1
                    continue
                seen.add(aweme_id)
                if not has_collectable_content(aweme_info):
                    blank_total += 1
                    utils.logger.warning(
                        f"[DouYinCrawler.get_home_feed] 跳过无内容卡片 aweme_id={aweme_id}, "
                        f"aweme_type={aweme_info.get('aweme_type')}"
                    )
                    continue
                if len(collected) >= max_notes_count:
                    break
                collected.append(aweme_id)
                if preview_only:
                    candidates.append(build_preview_candidate(aweme_info, aweme_id))
                    continue
                page_ids.append(aweme_id)
                await douyin_store.update_douyin_aweme(aweme_item=aweme_info)
                await self.download_media(aweme_item=aweme_info)

            if preview_only:
                fetched = len(candidates) - fetched_before
                if fetched:
                    await record_discovered_contents(fetched)
            elif page_ids:
                await self.batch_get_note_comments(page_ids)
            if len(collected) < max_notes_count:
                await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

        if skipped_total:
            await record_skipped(skipped_total)
        if blank_total:
            utils.logger.warning(
                f"[DouYinCrawler.get_home_feed] 已跳过 {blank_total} 条无内容卡片（无文案/媒体）"
            )
        if preview_only:
            try:
                write_homefeed_preview(preview_path, candidates)
                utils.logger.info(
                    f"[DouYinCrawler.get_home_feed] 预览完成，候选 {len(candidates)} 条 → {preview_path}"
                )
            except OSError as exc:
                utils.logger.error(
                    f"[DouYinCrawler.get_home_feed] 候选文件写入失败 {preview_path!r}: {exc}"
                )
                await set_stop_reason("error", "候选文件写入失败")
            if not candidates:
                await set_stop_reason("no_results", "没有可采集的内容")
        utils.logger.info(
            f"[DouYinCrawler.get_home_feed] finished, collected={len(collected)}, "
            f"skipped={skipped_total}, blank={blank_total}"
        )

    def _is_headless(self) -> bool:
        return config.CDP_HEADLESS if config.ENABLE_CDP_MODE else config.HEADLESS

    async def _capture_page_search_payload(
        self, url: str, path: str, channel: str, timeout: float = 12.0
    ) -> Optional[Dict]:
        """Load a Douyin search page and capture the response of its own signed search request."""
        if self.context_page is None:
            return None
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()

        def handler(response) -> None:
            if future.done() or path not in response.url:
                return
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(response.url).query)
            if (query.get("search_channel") or [""])[0] != channel:
                return

            async def read() -> None:
                try:
                    payload = await response.json()
                except Exception:
                    return
                if not future.done():
                    future.set_result(payload)

            asyncio.ensure_future(read())

        self.context_page.on("response", handler)
        try:
            await self.context_page.goto(url, wait_until="domcontentloaded")
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self.context_page.remove_listener("response", handler)

    async def _search_users_by_page(self, keyword: str) -> List[Dict]:
        """Resolve creator candidates from the page's own signed user-search request."""
        url = f"https://www.douyin.com/search/{urllib.parse.quote(keyword)}?type=user"
        last_block = None
        for attempt in range(2):
            if attempt:
                await asyncio.sleep(2.0)
            payload = await self._capture_page_search_payload(
                url, "/aweme/v1/web/discover/search/", "aweme_user_web"
            )
            if not payload:
                utils.logger.warning(
                    f"[DouYinCrawler.resolve_creator_id] 页面没有发出用户搜索请求（第 {attempt + 1} 次）: {keyword}"
                )
                continue
            last_block = douyin_search_block_reason(payload)
            if last_block:
                utils.logger.warning(
                    f"[DouYinCrawler.resolve_creator_id] 页面搜索被风控 ({last_block})（第 {attempt + 1} 次）: {keyword}"
                )
                continue
            candidates = extract_douyin_user_candidates(payload)
            utils.logger.info(
                f"[DouYinCrawler.resolve_creator_id] 页面搜索返回 {len(candidates)} 个候选: {keyword}"
            )
            return candidates
        if last_block:
            utils.logger.error(
                f"[DouYinCrawler.resolve_creator_id] 页面搜索同样被风控拦截 ({last_block}): {keyword}"
            )
        return []

    async def _search_by_page(self, keyword: str) -> List[str]:
        """Collect keyword results from the page's own signed search requests."""
        utils.logger.info(
            f"[DouYinCrawler.search] 使用页面自身的搜索请求采集: {keyword}"
        )
        for attempt in range(2):
            if attempt:
                await asyncio.sleep(2.0)
            ids, saw_response = await self._search_by_page_once(keyword)
            if ids:
                return ids
            if not saw_response:
                break
        return []

    async def _search_by_page_once(self, keyword: str) -> Tuple[List[str], bool]:
        """One page visit: parse every search payload the page itself issues."""
        page = self.context_page
        payloads: List[Dict] = []
        wake = asyncio.Event()
        path = "/aweme/v1/web/general/search/single/"

        def handler(response) -> None:
            if path not in response.url:
                return
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(response.url).query)
            if (query.get("search_channel") or [""])[0] != "aweme_general":
                return

            async def read() -> None:
                try:
                    payload = await response.json()
                except Exception:
                    return
                if isinstance(payload, dict):
                    payloads.append(payload)
                    wake.set()

            asyncio.ensure_future(read())

        max_notes_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        collected: List[str] = []
        seen = set()
        processed = 0
        saw_response = False
        blocked_reason = None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30.0
        page.on("response", handler)
        try:
            url = f"https://www.douyin.com/search/{urllib.parse.quote(keyword)}?type=general"
            await page.goto(url, wait_until="domcontentloaded")
            while len(collected) < max_notes_count:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                try:
                    await asyncio.wait_for(wake.wait(), timeout=min(6.0, remaining))
                except asyncio.TimeoutError:
                    if payloads or remaining <= 6.0:
                        break
                    # The first search request can lag behind domcontentloaded; keep the page busy.
                    await page.evaluate("window.scrollBy(0, window.innerHeight * 2)")
                    continue
                wake.clear()
                while processed < len(payloads) and len(collected) < max_notes_count:
                    payload = payloads[processed]
                    processed += 1
                    saw_response = True
                    block_reason = douyin_search_block_reason(payload)
                    if block_reason:
                        blocked_reason = block_reason
                        utils.logger.error(
                            f"[DouYinCrawler.search] 页面搜索同样被风控拦截 ({block_reason})"
                        )
                        break
                    page_ids = []
                    for post_item in payload.get("data") or []:
                        if len(collected) >= max_notes_count:
                            break
                        try:
                            aweme_info: Dict = post_item.get("aweme_info") or post_item.get(
                                "aweme_mix_info", {}
                            ).get("mix_items")[0]
                        except (TypeError, IndexError):
                            continue
                        aweme_id = aweme_info.get("aweme_id", "")
                        if not aweme_id or aweme_id in seen:
                            continue
                        seen.add(aweme_id)
                        collected.append(aweme_id)
                        page_ids.append(aweme_id)
                        await douyin_store.update_douyin_aweme(aweme_item=aweme_info)
                        await self.download_media(aweme_item=aweme_info)
                    if page_ids:
                        await self.batch_get_note_comments(page_ids)
                if blocked_reason:
                    break
                if len(collected) < max_notes_count:
                    await page.evaluate("window.scrollBy(0, window.innerHeight * 2)")
        finally:
            page.remove_listener("response", handler)
        if not saw_response and not blocked_reason:
            utils.logger.warning(
                f"[DouYinCrawler.search] 页面没有发出搜索请求（可能未登录或页面被限制）: {keyword}"
            )
        utils.logger.info(
            f"[DouYinCrawler.search] 页面搜索采集完成: keyword={keyword}, aweme_count={len(collected)}"
        )
        return collected, saw_response

    async def get_specified_awemes(self):
        """Get the information and comments of the specified post from URLs or IDs"""
        utils.logger.info("[DouYinCrawler.get_specified_awemes] Parsing video URLs...")
        aweme_id_list = []
        targets: Dict[str, str] = {}
        for video_url in config.DY_SPECIFIED_ID_LIST:
            try:
                video_info = parse_video_info_from_url(video_url)

                # Handling short links
                if video_info.url_type == "short":
                    short_url = video_info.url or video_url
                    utils.logger.info(f"[DouYinCrawler.get_specified_awemes] Resolving short link: {short_url}")
                    resolved_url = await self.dy_client.resolve_short_url(short_url)
                    if resolved_url:
                        # Extract video ID from parsed URL
                        video_info = parse_video_info_from_url(resolved_url)
                        utils.logger.info(f"[DouYinCrawler.get_specified_awemes] Short link resolved to aweme ID: {video_info.aweme_id}")
                    else:
                        utils.logger.error(f"[DouYinCrawler.get_specified_awemes] Failed to resolve short link: {short_url}")
                        await record_failure(video_url, "unresolved")
                        continue

                aweme_id_list.append(video_info.aweme_id)
                targets.setdefault(video_info.aweme_id, video_url)
                utils.logger.info(f"[DouYinCrawler.get_specified_awemes] Parsed aweme ID: {video_info.aweme_id} from {video_url}")
            except ValueError as e:
                utils.logger.error(f"[DouYinCrawler.get_specified_awemes] Failed to parse video URL: {e}")
                await record_failure(video_url, "unparsed", str(e))
                continue

        total = len(aweme_id_list)
        resume_ids = set(config.RESUME_DETAIL_IDS)
        pending_ids = [aweme_id for aweme_id in aweme_id_list if aweme_id not in resume_ids]
        if len(pending_ids) != total:
            utils.logger.info(
                "[DouYinCrawler.get_specified_awemes] "
                f"skipping {total - len(pending_ids)} works already finished by the interrupted run"
            )

        semaphore = asyncio.Semaphore(config.MAX_CONCURRENCY_NUM)
        task_list = [
            self.get_aweme_detail(
                aweme_id=aweme_id,
                semaphore=semaphore,
                target=targets.get(aweme_id),
            )
            for aweme_id in pending_ids
        ]
        aweme_details = await asyncio.gather(*task_list)
        for aweme_detail in aweme_details:
            if aweme_detail is not None:
                # 任务列表要显示作品文案，而不是用户贴进来的短链；
                # 这里能同时拿到原始输入与详情，顺手记下「链接 -> 标题」。
                await record_target_title(
                    targets.get(str(aweme_detail.get("aweme_id") or ""), ""),
                    str(aweme_detail.get("desc") or ""),
                )
                await douyin_store.update_douyin_aweme(aweme_item=aweme_detail)
                await self.download_media(aweme_item=aweme_detail)
                if not config.ENABLE_GET_COMMENTS:
                    await record_detail_checkpoint(str(aweme_detail.get("aweme_id") or ""), total)
        await self.batch_get_note_comments(pending_ids, checkpoint_total=total)

    async def get_aweme_detail(
        self,
        aweme_id: str,
        semaphore: asyncio.Semaphore,
        target: Optional[str] = None,
    ) -> Any:
        """Get note detail; ``target`` is the detail-mode input a failure is reported against."""
        async with semaphore:
            try:
                result = await self.dy_client.get_video_by_id(aweme_id)
                # Sleep after fetching aweme detail
                await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)
                utils.logger.info(f"[DouYinCrawler.get_aweme_detail] Sleeping for {config.CRAWLER_MAX_SLEEP_SEC} seconds after fetching aweme {aweme_id}")
                return result
            except DouYinAwemeUnavailable as ex:
                utils.logger.error(f"[DouYinCrawler.get_aweme_detail] aweme {aweme_id} unavailable: {ex.detail_msg}")
                await set_stop_reason("unavailable", ex.detail_msg)
                if target:
                    await record_failure(target, "unavailable", ex.detail_msg)
                return None
            except DouYinEmptyResponseError as ex:
                # 空响应由 client 单独抛出（多为风控，未必是登录态失效），文案别写死「账号被封」
                utils.logger.error(f"[DouYinCrawler.get_aweme_detail] aweme {aweme_id} 接口空响应: {ex}")
                await utils.handle_expired_login(
                    "dy", "抖音接口连续返回空响应（多为风控拦截），请稍后重试或更新登录态"
                )
                if target:
                    await record_failure(target, "error", str(ex))
                return None
            except DataFetchError as ex:
                utils.logger.error(f"[DouYinCrawler.get_aweme_detail] Get aweme detail error: {ex}")
                if "blocked" in str(ex).lower():
                    await utils.handle_expired_login(
                        "dy", "抖音登录态已失效或触发风控拦截，请前往「平台登录配置」更新登录态后再试"
                    )
                if target:
                    await record_failure(target, "error", str(ex))
                return None
            except KeyError as ex:
                utils.logger.error(f"[DouYinCrawler.get_aweme_detail] have not fund note detail aweme_id:{aweme_id}, err: {ex}")
                if target:
                    await record_failure(target, "error", str(ex))
                return None

    async def batch_get_note_comments(
        self, aweme_list: List[str], checkpoint_total: Optional[int] = None
    ) -> None:
        """
        Batch get note comments
        """
        if not config.ENABLE_GET_COMMENTS:
            utils.logger.info(f"[DouYinCrawler.batch_get_note_comments] Crawling comment mode is not enabled")
            return

        task_list: List[Task] = []
        semaphore = asyncio.Semaphore(config.MAX_CONCURRENCY_NUM)
        for aweme_id in aweme_list:
            task = asyncio.create_task(
                self.get_comments(aweme_id, semaphore, checkpoint_total=checkpoint_total),
                name=aweme_id,
            )
            task_list.append(task)
        if len(task_list) > 0:
            await asyncio.wait(task_list)

    async def get_comments(
        self,
        aweme_id: str,
        semaphore: asyncio.Semaphore,
        checkpoint_total: Optional[int] = None,
    ) -> None:
        async with semaphore:
            try:
                # Pass the list of keywords to the get_aweme_all_comments method
                # Use fixed crawling interval
                crawl_interval = config.CRAWLER_MAX_SLEEP_SEC
                start_cursor = ""
                on_cursor = None
                if config.CRAWLER_TYPE == "detail":
                    start_cursor = await get_comment_cursor(aweme_id)

                    async def on_cursor(cursor: str) -> None:
                        await record_comment_cursor(aweme_id, cursor)

                await self.dy_client.get_aweme_all_comments(
                    aweme_id=aweme_id,
                    crawl_interval=crawl_interval,
                    is_fetch_sub_comments=config.ENABLE_GET_SUB_COMMENTS,
                    callback=douyin_store.batch_update_dy_aweme_comments,
                    max_count=config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES,
                    start_cursor=start_cursor,
                    on_cursor=on_cursor,
                )
                # Sleep after fetching comments
                await asyncio.sleep(crawl_interval)
                utils.logger.info(f"[DouYinCrawler.get_comments] Sleeping for {crawl_interval} seconds after fetching comments for aweme {aweme_id}")
                utils.logger.info(f"[DouYinCrawler.get_comments] aweme_id: {aweme_id} comments have all been obtained and filtered ...")
                if config.CRAWLER_TYPE == "detail":
                    await record_detail_checkpoint(aweme_id, checkpoint_total)
            except DataFetchError as e:
                utils.logger.error(f"[DouYinCrawler.get_comments] aweme_id: {aweme_id} get comments failed, error: {e}")

    async def get_creators_and_videos(self) -> None:
        """
        Get the information and videos of the specified creator from URLs or IDs
        """
        utils.logger.info("[DouYinCrawler.get_creators_and_videos] Begin get douyin creators")

        try:
            (
                resume,
                boundary,
                boundary_id,
                resume_max_count,
                resume_published_after,
            ) = _creator_resume_settings()
            if resume:
                scope, max_count, published_after = (
                    f"resume:{resume}",
                    resume_max_count,
                    resume_published_after,
                )
            else:
                scope, max_count, published_after = _creator_scope_settings()
        except ValueError as e:
            utils.logger.error(f"[DouYinCrawler.get_creators_and_videos] {e}")
            return

        utils.logger.info(
            "[DouYinCrawler.get_creators_and_videos] "
            f"scope={scope}, max_count={max_count}, published_after={published_after}, "
            f"resume={resume or '-'}, boundary={boundary}"
        )

        skip_ids = _creator_skip_ids()
        if skip_ids:
            utils.logger.info(
                "[DouYinCrawler.get_creators_and_videos] "
                f"{len(skip_ids)} works already collected locally will be skipped"
            )
        skipped_total = 0

        # 只有单创作者、且不是自动跟踪那种「向新补采」时才落断点：
        # 多创作者共用一个 boundary 会误伤其他人；向新补采的重试方向是「更旧」，
        # 语义对不上，直接等下轮自动跟踪即可。
        checkpoint_enabled = _creator_checkpoint_allowed(
            len(config.DY_CREATOR_ID_LIST), resume
        )
        checkpoint_ctx: Dict[str, Any] = {"user_id": "", "cursor": "", "processed": 0}

        async def record_processed_item(item: Dict) -> None:
            if not checkpoint_enabled or item.get("is_top"):
                return
            created = _aweme_create_time(item)
            aweme_id = str(item.get("aweme_id") or "")
            if created <= 0 or not aweme_id:
                return
            checkpoint_ctx["processed"] += 1
            await record_creator_checkpoint(
                checkpoint_ctx["user_id"],
                created,
                aweme_id,
                checkpoint_ctx["cursor"],
                checkpoint_ctx["processed"],
            )

        async def remember_scan_cursor(_page_items: List[Dict], max_cursor: str) -> None:
            if checkpoint_enabled:
                checkpoint_ctx["cursor"] = str(max_cursor or "")

        blocked_reasons: Dict[str, str] = {}
        delivered_total = 0

        async def fetch_new_creator_videos(video_list: List[Dict]) -> None:
            nonlocal skipped_total, delivered_total
            fresh = video_list
            if skip_ids:
                fresh = [
                    item
                    for item in video_list
                    if str(item.get("aweme_id") or "") not in skip_ids
                ]
                skipped_total += len(video_list) - len(fresh)
            if fresh:
                delivered_total += len(fresh)
                await self.fetch_creator_video_detail(
                    fresh, on_item=record_processed_item if checkpoint_enabled else None
                )

        for creator_url in config.DY_CREATOR_ID_LIST:
            user_id = await self.resolve_creator_id(creator_url)
            if not user_id:
                continue

            checkpoint_ctx["user_id"] = user_id
            checkpoint_ctx["cursor"] = ""
            checkpoint_ctx["processed"] = 0

            creator_info: Dict = await self.dy_client.get_user_info(user_id)
            if creator_info:
                await douyin_store.save_creator(user_id, creator=creator_info)

            # Only an "everything" run may use the platform's own count as the
            # progress denominator; a capped or date-scoped run expects fewer items.
            if not resume and max_count <= 0 and published_after <= 0:
                await record_discovered_contents(extract_aweme_count(creator_info), user_id)

            skipped_before = skipped_total
            # Fetch only the posts selected by the configured scope.
            self.dy_client.last_post_block = ""
            all_video_list = await self.dy_client.get_all_user_aweme_posts(
                sec_user_id=user_id,
                callback=fetch_new_creator_videos,
                max_count=max_count,
                published_after=published_after,
                resume=resume,
                boundary=boundary,
                boundary_id=boundary_id,
                on_page=remember_scan_cursor,
            )
            if self.dy_client.last_post_block and not all_video_list:
                blocked_reasons[user_id] = self.dy_client.last_post_block
                utils.logger.warning(
                    "[DouYinCrawler.get_creators_and_videos] "
                    f"作品列表没有返回数据 {user_id}：{self.dy_client.last_post_block}"
                )
            if skipped_total > skipped_before:
                utils.logger.info(
                    "[DouYinCrawler.get_creators_and_videos] "
                    f"{skipped_total - skipped_before} works already collected for "
                    f"{creator_url} were skipped"
                )
            utils.logger.info(
                "[DouYinCrawler.get_creators_and_videos] "
                f"selected {len(all_video_list)} videos for {creator_url} (scope={scope})"
            )
            self._remember_creator_hash(user_id, all_video_list, creator_info)
            self._sync_creator_account_status(user_id, creator_info, len(all_video_list))

            if skip_ids:
                all_video_list = [
                    item
                    for item in all_video_list
                    if str(item.get("aweme_id") or "") not in skip_ids
                ]

            video_ids = [
                video_item.get("aweme_id")
                for video_item in all_video_list
                if video_item.get("aweme_id")
            ]
            await self.batch_get_note_comments(video_ids)

        if skipped_total:
            await record_skipped(skipped_total)
        if blocked_reasons and delivered_total == 0:
            # 一条都没拿到，且原因来自接口本身（空列表 / status_code 非 0）：
            # 写进 stop_detail，界面上别再把这种情况说成「没有新作品」。
            sample = next(iter(blocked_reasons.values()))
            await set_stop_reason(
                "no_results",
                f"{len(blocked_reasons)} 个创作者的作品列表没返回数据：{sample}",
            )

    async def resolve_creator_id(self, creator_input: str) -> Optional[str]:
        """Accept a homepage URL, a sec_uid, or a nickname / Douyin ID resolved via user search."""
        try:
            sec_user_id = parse_creator_info_from_url(creator_input).sec_user_id
            utils.logger.info(
                f"[DouYinCrawler.resolve_creator_id] Parsed sec_user_id: {sec_user_id} from {creator_input}"
            )
            return sec_user_id
        except ValueError:
            pass

        cached = lookup_creator("dy", creator_input)
        if cached:
            utils.logger.info(
                f"[DouYinCrawler.resolve_creator_id] Resolved {creator_input!r} -> "
                f"{cached.get('nickname')} ({cached.get('sec_uid')}) from local cache"
            )
            return cached["sec_uid"]

        utils.logger.info(
            f"[DouYinCrawler.resolve_creator_id] Searching creator by nickname / Douyin ID: {creator_input}"
        )
        # A blocked API search also blocks the page search for the same session,
        # so in headed mode the page's own signed request goes first.
        candidates = await self._search_users_by_page(creator_input)
        if not candidates:
            try:
                candidates = await self.dy_client.search_users(creator_input)
            except DouYinSearchBlocked as e:
                await set_stop_reason("risk_control", "verify_check")
                utils.logger.error(
                    f"[DouYinCrawler.resolve_creator_id] User search failed for {creator_input!r}: {e}"
                )
                return None
            except Exception as e:
                await set_stop_reason("error", "搜索请求失败")
                utils.logger.error(
                    f"[DouYinCrawler.resolve_creator_id] User search failed for {creator_input!r}: {e}"
                )
                return None

        if not candidates:
            utils.logger.error(
                f"[DouYinCrawler.resolve_creator_id] No creator matched {creator_input!r}. "
                "Use a homepage URL or sec_uid instead."
            )
            return None

        key = creator_input.strip().lower()
        exact = [
            item
            for item in candidates
            if item.get("nickname", "").strip().lower() == key
            or item.get("unique_id", "").strip().lower() == key
            or item.get("short_id", "").strip() == key
        ]
        chosen = exact[0] if exact else candidates[0]
        if not exact:
            alternatives = ", ".join(
                f"{item.get('nickname')}({item.get('unique_id') or item.get('short_id')})"
                for item in candidates[:3]
            )
            utils.logger.warning(
                f"[DouYinCrawler.resolve_creator_id] No exact match for {creator_input!r}; "
                f"using {chosen.get('nickname')}. Candidates: {alternatives}"
            )
        utils.logger.info(
            f"[DouYinCrawler.resolve_creator_id] Resolved {creator_input!r} -> "
            f"{chosen.get('nickname')} ({chosen.get('sec_uid')})"
        )
        remember_creator(
            "dy",
            creator_input,
            str(chosen.get("sec_uid") or ""),
            str(chosen.get("nickname") or ""),
            aliases=[str(chosen.get("unique_id") or ""), str(chosen.get("short_id") or "")],
        )
        return chosen.get("sec_uid")

    @staticmethod
    def _remember_creator_hash(
        user_id: str, videos: List[Dict], creator_info: Optional[Dict] = None
    ) -> None:
        """Record uid -> creator_hash so favorites can find these local works."""
        uid = ""
        for item in videos:
            author = item.get("author") if isinstance(item, dict) else None
            uid = str((author or {}).get("uid") or "").strip()
            if uid:
                break
        if not uid:
            uid = str((creator_info or {}).get("uid") or "").strip()
        if uid:
            remember_creator_hash("dy", user_id, anonymize_user_id(uid))

    @staticmethod
    def _sync_creator_account_status(
        user_id: str, creator_info: Optional[Dict], posts_count: int
    ) -> None:
        """在采集/自动追更时顺手同步创作者账号状态（如已注销/清空），零额外请求。"""
        if not user_id:
            return
        try:
            from api.services import creator_favorites
            from api.services.douyin_resolver import detect_account_status

            status = detect_account_status(creator_info, posts_count=posts_count)
            if not status:
                return
            creator_favorites.set_account_status("dy", user_id, status)
            if status == "deactivated":
                utils.logger.info(
                    f"[DouYinCrawler] 检测到创作者账号已注销/清空，已自动标记：{user_id}"
                )
        except Exception:  # noqa: BLE001 - 状态打标失败不能阻断采集主流程
            pass

    async def fetch_creator_video_detail(
        self, video_list: List[Dict], on_item: Optional[Callable[[Dict], Any]] = None
    ):
        """
        Concurrently obtain the specified post list and save the data
        """
        semaphore = asyncio.Semaphore(config.MAX_CONCURRENCY_NUM)
        task_list = [self.get_aweme_detail(post_item.get("aweme_id"), semaphore) for post_item in video_list]

        note_details = await asyncio.gather(*task_list)
        for aweme_item in note_details:
            if aweme_item is not None:
                await douyin_store.update_douyin_aweme(aweme_item=aweme_item)
                await self.download_media(aweme_item=aweme_item)
                if on_item is not None:
                    await on_item(aweme_item)

    async def create_douyin_client(self, httpx_proxy: Optional[str]) -> DouYinClient:
        """Create douyin client"""
        cookie_str, cookie_dict = await utils.convert_browser_context_cookies(
            self.browser_context,
            urls=self.cookie_urls,
        )  # type: ignore
        douyin_client = DouYinClient(
            proxy=httpx_proxy,
            headers={
                "User-Agent": await self.context_page.evaluate("() => navigator.userAgent"),
                "Cookie": cookie_str,
                "Host": "www.douyin.com",
                "Origin": "https://www.douyin.com/",
                "Referer": "https://www.douyin.com/",
                "Content-Type": "application/json;charset=UTF-8",
            },
            playwright_page=self.context_page,
            cookie_dict=cookie_dict,
            proxy_ip_pool=self.ip_proxy_pool,  # Pass proxy pool for automatic refresh
            headless=self._is_headless(),
        )
        return douyin_client

    async def launch_browser(
        self,
        chromium: BrowserType,
        playwright_proxy: Optional[Dict],
        user_agent: Optional[str],
        headless: bool = True,
    ) -> BrowserContext:
        """Launch browser and create browser context"""
        if config.SAVE_LOGIN_STATE:
            user_data_dir = str(account_profile_dir(config.PLATFORM, config.ACCOUNT_ID))  # type: ignore
            # 自动降级重跑时才把有头窗口挪出屏幕；用户主动选有头是为了扫码登录，
            # 那种情况必须留在可见区域，否则没法操作
            offscreen = (
                not headless
                and os.environ.get("MW_HEADED_OFFSCREEN") == "1"
            )
            # 有头时不模拟 viewport：override 只作用于主框架，验证码那种跨域 OOPIF
            # 仍按真实窗口渲染，父/子度量不一致时鼠标事件停在 <iframe> 上、拖不动滑块。
            # 无头不需要人操作，保持原视口不动。
            viewport_kwargs: Dict[str, Any] = (
                {"viewport": {"width": 1920, "height": 1080}}
                if headless
                else {"no_viewport": True}
            )
            browser_context = await chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                accept_downloads=True,
                headless=headless,
                proxy=playwright_proxy,  # type: ignore
                args=(
                    None
                    if headless
                    else (
                        list(HEADFUL_OFFSCREEN_ARGS)
                        if offscreen
                        else list(HEADFUL_VISIBLE_ARGS)
                    )
                ),
                user_agent=user_agent,
                **viewport_kwargs,
            )  # type: ignore
            return browser_context
        else:
            browser = await chromium.launch(headless=headless, proxy=playwright_proxy)  # type: ignore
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
        使用CDP模式启动浏览器
        """
        try:
            self.cdp_manager = CDPBrowserManager()
            browser_context = await self.cdp_manager.launch_and_connect(
                playwright=playwright,
                playwright_proxy=playwright_proxy,
                user_agent=user_agent,
                headless=headless,
            )

            # Add anti-detection script
            await self.cdp_manager.add_stealth_script()

            # Show browser information
            browser_info = await self.cdp_manager.get_browser_info()
            utils.logger.info(f"[DouYinCrawler] CDP浏览器信息: {browser_info}")

            return browser_context

        except Exception as e:
            utils.logger.error(f"[DouYinCrawler] CDP模式启动失败，回退到标准模式: {e}")
            # Fall back to standard mode
            chromium = playwright.chromium
            return await self.launch_browser(chromium, playwright_proxy, user_agent, headless)

    async def close(self) -> None:
        """Close browser context"""
        # If you use CDP mode, special processing is required
        if self.cdp_manager:
            await self.cdp_manager.cleanup()
            self.cdp_manager = None
        else:
            await self.browser_context.close()
        utils.logger.info("[DouYinCrawler.close] Browser context closed ...")

    async def download_media(self, aweme_item: Dict) -> None:
        """下载抖音作品的媒体资源（图集图片，或视频 + 封面）

        Args:
            aweme_item (Dict): 抖音作品详情
        """
        if not config.ENABLE_GET_MEDIA:
            return
        try:
            items = douyin_media.build_media_items(aweme_item)
            if items:
                await self._get_media_downloader().download_all(items)
        except Exception as exc:
            # 媒体下载是旁路能力，解析异常/网络异常都不能中断爬取主流程
            utils.logger.error(f"[DouYinCrawler.download_media] 媒体下载异常: {exc}")

    def _get_media_downloader(self) -> MediaDownloader:
        """惰性创建媒体下载器，并同步最新的代理与 UA（代理池是就地刷新的）"""
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform="dy",
                proxy=getattr(self.dy_client, "proxy", None),
                extra_headers=self._media_headers(),
            )
        else:
            self._media_downloader.update_credentials(
                proxy=getattr(self.dy_client, "proxy", None),
                extra_headers=self._media_headers(),
            )
        return self._media_downloader

    def _media_headers(self) -> Dict:
        """媒体请求头：平台 Referer（防盗链）+ UA。

        client.headers 里含 Cookie，不能整体透传到 CDN 请求上，因此只取 UA。
        """
        headers = {"Referer": "https://www.douyin.com/"}
        client_headers = getattr(self.dy_client, "headers", {}) or {}
        if client_headers.get("User-Agent"):
            headers["User-Agent"] = client_headers["User-Agent"]
        return headers
