# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""按昵称解析头条创作者。

头条的作者搜索没有需要签名的接口：用户页签（``pd=user``）和内容页签一样
是服务端渲染，作者卡以 ``26-user_cluster`` 内嵌在 ``<script>`` 里
（见 docs/头条整理二期方案.md 4.7）。所以这里只要开一个有头浏览器读页面。

浏览器用自己的一份 profile 目录：不跟整理浏览器、也不跟用户日常开的
Chrome 抢 profile，否则两边会互相把对方顶掉。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional

from playwright.async_api import Page, async_playwright

import config
from media_platform.toutiao.client import SEARCH_CARDS_JS, SEARCH_NO_RESULT_TEXT
from media_platform.toutiao.helpers import build_search_url
from media_platform.toutiao.parser import (
    SEARCH_TAB_USER,
    extract_search_user_cards,
    parse_search_user,
)
from paths import BROWSER_DATA_DIR, LIBS_DIR
from tools import utils
from tools.browser_launcher import BrowserLauncher
from tools.creator_resolution_cache import lookup as lookup_creator
from tools.creator_resolution_cache import remember as remember_creator

# 解析专用 profile：和整理用的 cdp_tt_user_data_dir 分开
RESOLVER_PROFILE_DIR = BROWSER_DATA_DIR / "tt_resolver_profile"

# 一个词最多翻几页用户页签
MAX_PAGES = 2
# 最多返回几个候选
CANDIDATE_LIMIT = 8

_RESOLVE_LOCK = asyncio.Lock()


class ResolverUnavailable(RuntimeError):
    """Resolver cannot run (no browser, profile taken, ...)."""

    def __init__(self, message: str, reason: str = "unavailable"):
        super().__init__(message)
        self.reason = reason


def _candidate(user: Dict[str, Any]) -> Dict[str, Any]:
    """把作者卡转成统一的候选形状。"""
    return {
        "creator_id": str(user.get("creator_id") or ""),
        "sec_uid": "",
        "nickname": str(user.get("nickname") or ""),
        # 头条没有「抖音号」这类别名，用头条号 ID 占位，界面上能看出是什么
        "unique_id": str(user.get("media_id") or ""),
        "short_id": "",
        "follower_count": max(int(user.get("follower_count") or 0), 0),
        "aweme_count": 0,
        "avatar": str(user.get("avatar") or ""),
    }


def _sort_candidates(
    candidates: List[Dict[str, Any]], query: str
) -> List[Dict[str, Any]]:
    """昵称与查询词完全一致的排前面；同样匹配时粉丝多的排前面。"""
    key = query.strip().casefold()

    def matches(candidate: Dict[str, Any]) -> bool:
        return any(
            str(candidate.get(field) or "").strip().casefold() == key
            for field in ("nickname", "unique_id")
        )

    exact = [item for item in candidates if matches(item)]
    rest = [item for item in candidates if not matches(item)]
    exact.sort(key=lambda item: -int(item.get("follower_count") or 0))
    return exact + rest


@asynccontextmanager
async def open_toutiao_search_browser() -> AsyncIterator[Page]:
    """开一个有头浏览器，页面自己会把作者卡渲染出来。"""
    browser_paths = BrowserLauncher().detect_browser_paths()
    if not browser_paths:
        raise ResolverUnavailable("未检测到 Chrome / Edge 浏览器，无法搜索头条用户")

    launcher = BrowserLauncher()
    RESOLVER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    port = launcher.find_available_port(config.CDP_DEBUG_PORT)
    launcher.launch_browser(
        browser_paths[0],
        port,
        headless=True,
        user_data_dir=str(RESOLVER_PROFILE_DIR),
    )
    browser = None
    try:
        if not await _wait_for_browser(launcher, port):
            raise ResolverUnavailable(
                "头条浏览器启动失败，可能正被整理任务占用；稍后重试",
                reason="browser_busy",
            )
        browser = await async_playwright().start()
        cdp_browser = await browser.chromium.connect_over_cdp(
            f"http://127.0.0.1:{port}", timeout=20000
        )
        context = (
            cdp_browser.contexts[0] if cdp_browser.contexts else await cdp_browser.new_context()
        )
        with contextlib.suppress(Exception):
            await context.add_init_script(path=str(LIBS_DIR / "stealth.min.js"))
        page = await context.new_page()
        try:
            yield page
        finally:
            with contextlib.suppress(Exception):
                await page.close()
    finally:
        if browser is not None:
            with contextlib.suppress(Exception):
                await browser.close()
        launcher.cleanup()


async def _wait_for_browser(launcher: BrowserLauncher, port: int) -> bool:
    deadline = time.monotonic() + config.BROWSER_LAUNCH_TIMEOUT
    while time.monotonic() < deadline:
        process = launcher.browser_process
        if process is not None and process.poll() is not None:
            return False
        if launcher.wait_for_browser_ready(port, 2):
            return True
    return False


async def search_users_by_page(page: Page, keyword: str) -> List[Dict[str, Any]]:
    """读用户页签，返回作者候选。"""
    users: List[Dict[str, Any]] = []
    seen = set()
    for page_num in range(MAX_PAGES):
        url = build_search_url(keyword, SEARCH_TAB_USER, page_num)
        cards = await _read_user_cards(page, url)
        if not cards:
            break
        for card in cards:
            user = parse_search_user(card)
            if not user:
                continue
            creator_id = user["creator_id"]
            if creator_id in seen:
                continue
            seen.add(creator_id)
            users.append(_candidate(user))
        if len(users) >= CANDIDATE_LIMIT:
            break
    return _sort_candidates(users, keyword)[:CANDIDATE_LIMIT]


async def _read_user_cards(page: Page, url: str) -> List[Dict[str, Any]]:
    """打开用户页签并取出作者卡。

    头条搜索页在浏览器里还没有搜索会话时，第一个请求会回「未找到相关
    结果」；同一个地址再请求一次就能拿到结果，所以这里自动重试一次。
    """
    cards: List[Dict[str, Any]] = []
    for _attempt in range(2):
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.wait_for_function(
                """() => Array.from(document.querySelectorAll('script')).some((s) => {
                    const t = (s.textContent || '').trim();
                    return t.startsWith('{"data"') || t.startsWith('{"extraData"');
                })""",
                timeout=8000,
            )
        except Exception:  # noqa: BLE001 - 拿不到卡片就按这一页没结果处理
            pass
        await asyncio.sleep(0.4)

        scripts = await page.evaluate(SEARCH_CARDS_JS)
        cards = extract_search_user_cards(scripts or [])
        if cards:
            return cards
        if not await _is_no_result_page(page):
            break
    return cards


async def _is_no_result_page(page: Page) -> bool:
    """页面是否写着「未找到相关结果」。"""
    try:
        content = await page.content()
    except Exception:  # noqa: BLE001
        return False
    return SEARCH_NO_RESULT_TEXT in content


async def resolve_toutiao_creators(queries: List[str]) -> List[Dict[str, Any]]:
    """把昵称解析成头条创作者候选。"""
    unique_queries: List[str] = []
    for query in queries:
        value = query.strip()
        if value and value not in unique_queries:
            unique_queries.append(value)
    if not unique_queries:
        return []

    resolved: Dict[str, Dict[str, Any]] = {}
    pending: List[str] = []
    for query in unique_queries:
        cached = lookup_creator("tt", query)
        creator_id = str((cached or {}).get("sec_uid") or "").strip()
        if cached and creator_id:
            resolved[query] = {
                "query": query,
                "candidates": [
                    _candidate(
                        {
                            "creator_id": creator_id,
                            "nickname": str(cached.get("nickname") or query),
                        }
                    )
                ],
                "error": None,
            }
        else:
            pending.append(query)

    if pending:
        try:
            async with _RESOLVE_LOCK:
                async with open_toutiao_search_browser() as page:
                    for index, query in enumerate(pending):
                        if index:
                            await asyncio.sleep(1)
                        try:
                            candidates = await search_users_by_page(page, query)
                            resolved[query] = {
                                "query": query,
                                "candidates": candidates,
                                "error": None,
                            }
                            _remember_candidates(query, candidates)
                        except ResolverUnavailable:
                            raise
                        except Exception as exc:  # noqa: BLE001 - 一个词失败不拖累其它词
                            resolved[query] = {
                                "query": query,
                                "candidates": [],
                                "error": str(exc)[:300],
                            }
        except ResolverUnavailable as exc:
            for query in pending:
                resolved.setdefault(
                    query, {"query": query, "candidates": [], "error": str(exc)}
                )

    return [resolved[query] for query in unique_queries]


def _remember_candidates(query: str, candidates: List[Dict[str, Any]]) -> None:
    """把昵称与账号的对应关系记下来，下次直接命中缓存。

    缓存里一个键只存一个账号，同名的候选会写到同一个昵称键上，所以从
    最次要的候选开始写，最后写排序后的第一个候选：查询词最终指向最优账号。
    """
    for index, candidate in reversed(list(enumerate(candidates))):
        creator_id = str(candidate.get("creator_id") or "").strip()
        if not creator_id:
            continue
        nickname = str(candidate.get("nickname") or "").strip()
        unique_id = str(candidate.get("unique_id") or "").strip()
        aliases = [nickname, unique_id]
        if index == 0:
            remember_creator("tt", query, creator_id, nickname or query, aliases=aliases)
        else:
            remember_creator(
                "tt", nickname or unique_id, creator_id, nickname or query, aliases=aliases
            )
