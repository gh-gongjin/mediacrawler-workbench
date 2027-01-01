# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import asyncio
import contextlib
import io
import json
import os
import re
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from playwright.async_api import Page
from tools.stealth_playwright import async_playwright

import config
from media_platform.douyin import media as douyin_media
from media_platform.douyin.client import (
    DouYinClient,
    douyin_search_block_reason,
    extract_aweme_count,
    extract_douyin_user_candidates,
)
from media_platform.douyin.exception import (
    DataFetchError,
    DouYinAwemeUnavailable,
    DouYinSearchBlocked,
)
from media_platform.douyin.help import parse_creator_info_from_url, parse_video_info_from_url
from media_platform.douyin.human_verify import (
    HEADFUL_OFFSCREEN_ARGS,
    detect_human_verification,
    wait_for_human_verification,
)
from paths import LIBS_DIR
from tools import utils
from tools.browser_launcher import BrowserLauncher
from tools.crawler_util import inject_configured_cookies
from tools.creator_resolution_cache import lookup as lookup_creator
from tools.creator_resolution_cache import remember as remember_creator
from tools.user_hash import anonymize_user_id

from .login_probe import find_live_profile_context, profile_dir
from .platform_auth import default_account_id, sid_guard_expired

_resolve_lock = asyncio.Lock()


class ResolverUnavailable(RuntimeError):
    """Resolver cannot run (browser profile missing, not logged in, browser busy...)."""

    def __init__(self, message: str, reason: str = "unavailable"):
        super().__init__(message)
        self.reason = reason


class CreatorResolveError(RuntimeError):
    """The note could not be turned into a creator the user can favorite."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


class CoverRefreshError(RuntimeError):
    """The cover of one note could not be re-fetched on its own."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def resolver_status_code(exc: ResolverUnavailable) -> int:
    """profile 被占用是「等一会儿/停整理」，不是「要重新扫码登录」。"""
    return 409 if getattr(exc, "reason", "") == "browser_busy" else 503


def _profile_dir() -> Path:
    """取数打开的 profile 必须跟「默认账号」一致。

    扫码登录写进的是账号目录（`cdp_dy__<id>_user_data_dir`），无账号的旧目录
    （`cdp_dy_user_data_dir`）往往一个人都没登录过；这里不带账号就会永远打开旧目录，
    于是明明登录了也报「抖音登录状态不可用，请先扫码登录一次」。
    """
    return profile_dir("dy", default_account_id("dy"))


# 抖音真正的登录证据是这三个 cookie；localStorage.HasUserLogin 只是页面 JS 事后写的标记，
# 浏览器刚拉起来时可能还没写，拿它单独当判据会误报「请先扫码登录」。
_LOGIN_COOKIE_NAMES = ("sessionid", "sid_guard", "sessionid_ss")
_UIFID_COOKIE_NAMES = ("UIFID", "UIFID_TEMP")
_UIFID_WAIT_TIMEOUT = 6.0
_UIFID_POLL_INTERVAL = 0.4


def _has_uifid_cookie(cookie_dict: Dict[str, str]) -> bool:
    return any(cookie_dict.get(name) for name in _UIFID_COOKIE_NAMES)


async def _wait_for_uifid_cookie(
    page: Page,
    context: Any,
    cookie_dict: Dict[str, str],
    cookie_str: str,
    timeout: float = _UIFID_WAIT_TIMEOUT,
) -> Tuple[Dict[str, str], str]:
    """等抖音主页把 UIFID / UIFID_TEMP cookie 写出来，避免首个接口就被 Argus 拦截。"""
    if _has_uifid_cookie(cookie_dict):
        return cookie_dict, cookie_str
    if not hasattr(page, "wait_for_load_state") or context is None:
        return cookie_dict, cookie_str

    with contextlib.suppress(Exception):
        await page.wait_for_load_state("load", timeout=min(4000, int(timeout * 1000)))

    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        with contextlib.suppress(Exception):
            cookies = await context.cookies()
            next_dict = {cookie["name"]: cookie["value"] for cookie in cookies}
            if _has_uifid_cookie(next_dict):
                next_str = "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in cookies)
                return next_dict, next_str
        if asyncio.get_running_loop().time() >= deadline:
            break
        await asyncio.sleep(_UIFID_POLL_INTERVAL)
    return cookie_dict, cookie_str


def _has_login_cookie(cookie_dict: Dict[str, str]) -> bool:
    return any(cookie_dict.get(name) for name in _LOGIN_COOKIE_NAMES)


async def _login_cookies(page: Page, context: Any) -> Tuple[Dict[str, str], str]:
    """取登录 cookie；没有登录证据时先等页面把标记写出来，再判「未登录」。

    登录标记有两处：cookie（可靠，登录态就在里面）与页面 JS 写的
    `localStorage.HasUserLogin`。刚拉起来的浏览器在 domcontentloaded 时 JS 还没跑完，
    立刻读 localStorage 会把「已登录」误判成「请先扫码登录」——先等它写出来，
    等待期间 cookie 也可能落盘，所以等完再取一次。
    """
    cookies = await context.cookies()
    cookie_dict = {cookie["name"]: cookie["value"] for cookie in cookies}
    if not _has_login_cookie(cookie_dict):
        with contextlib.suppress(Exception):
            await page.wait_for_function(
                "() => window.localStorage.getItem('HasUserLogin') === '1'",
                timeout=6000,
            )
        cookies = await context.cookies()
        cookie_dict = {cookie["name"]: cookie["value"] for cookie in cookies}
    has_login = await page.evaluate(
        "() => window.localStorage.getItem('HasUserLogin')"
    )
    if (
        not _has_login_cookie(cookie_dict)
        and has_login != "1"
        and cookie_dict.get("LOGIN_STATUS") != "1"
    ):
        raise ResolverUnavailable(
            "抖音登录状态不可用，请先扫码登录一次；或直接粘贴主页链接 / sec_uid"
        )
    cookie_str = "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in cookies)
    return cookie_dict, cookie_str


async def _ensure_login_cookies(context: Any) -> None:
    """取数前补一次登录 cookie：凭证存在 platform_auth 账号记录里，浏览器 profile 的
    Cookies 库却可能是空的。采集任务靠 inject_configured_cookies 注入登录态，取数的
    **两条路径**（接口 `open_douyin_client` / 搜索页 `open_douyin_search_browser`）同样
    要补这一步，否则明明登录了也会因 `context.cookies()` 里没有登录 cookie 而误报
    「请先扫码登录」。profile 已有登录 cookie 时不重复注入。

    只写一份：两个入口都调这里。上次就是只给接口路径补了、搜索路径漏了，
    于是「明明登录了，搜个创作者还让你扫码」。
    """
    try:
        if not any(
            cookie["name"] in _LOGIN_COOKIE_NAMES for cookie in await context.cookies()
        ):
            await inject_configured_cookies(
                context, "dy", account_id=default_account_id("dy")
            )
    except Exception as exc:
        # 注入失败不在这里断：下面 `_login_cookies()` 会给出「请先扫码登录」这种
        # 能照着做的话，比抛一串平台存储的异常有用。但别静默——留一条日志备查。
        utils.logger.warning(f"[DouyinResolver] 补登录 cookie 失败：{_short_error(exc)}")


def _short_error(exc: BaseException) -> str:
    text = str(exc).split("Call log:")[0]
    return " ".join(text.split())[:200]


def _browser_error_message(exc: BaseException) -> Tuple[str, str]:
    """(message, reason)：Chrome 被抢走时给一句能照着做的话，别糊一串启动日志。"""
    text = _short_error(exc)
    if "has been closed" in text or "Target page, context or browser" in text:
        return (
            "抖音登录资料正被另一个浏览器窗口占用（整理或自动跟踪在用），稍后重试即可",
            "browser_busy",
        )
    return f"无法启动浏览器读取抖音数据：{text}", "browser"


# 抖音给无头浏览器下发的是「验证码中间页」（HTTP 200 + 空 body）：拿不到 msToken
# 就签名不全，接口一律空响应，用户搜索页更是压根不会发出那条请求。实测同一 profile
# 下 headless=True 必被拦、有头正常，因此取数只能用有头浏览器；窗口挪到可视区域之外，
# 既不打扰用户也不触发无头检测。参数定义在 human_verify（采集主流程也用它），
# 三条路径共用一份，别再各写各的——分叉过一次，搜索页被单独改成无头，
# 报出来的是「可能触发了安全验证」。
# 细则与取证方法见 docs/平台取数与浏览器启动规范.md（AGENTS.md 第 4 条铁律）。
_DOUYIN_HEADFUL_ARGS = HEADFUL_OFFSCREEN_ARGS


@asynccontextmanager
async def open_douyin_client() -> AsyncIterator[DouYinClient]:
    """Open the logged-in Douyin browser profile and yield a signed API client."""
    browser_paths = BrowserLauncher().detect_browser_paths()
    if not browser_paths:
        raise ResolverUnavailable("未检测到 Chrome / Edge 浏览器，无法读取抖音数据")

    profile = _profile_dir()
    if not profile.exists():
        raise ResolverUnavailable(
            "未找到抖音登录浏览器配置，请先扫码登录一次；或直接粘贴主页链接 / sec_uid"
        )

    async with _resolve_lock:
        client_ready = False
        async with async_playwright() as playwright:
            attached = False
            context = None
            page = None
            try:
                live = await find_live_profile_context(playwright, "dy")
                if live is not None:
                    _browser, context = live
                    attached = True
                    utils.logger.info("[DouyinResolver] 已附着运行中的抖音浏览器，复用登录态")
                else:
                    try:
                        context = await playwright.chromium.launch_persistent_context(
                            user_data_dir=str(profile),
                            headless=False,
                            executable_path=browser_paths[0],
                            args=list(_DOUYIN_HEADFUL_ARGS),
                            # 不要用 viewport 模拟：override 只作用于主框架，验证码那种
                            # 跨域 OOPIF 会按真实 DPI 渲染（内部视口 570 vs 元素 380），
                            # 父/子度量不一致时输入事件停在 <iframe> 元素上不进验证页，
                            # 同时抖音更容易判成自动化直接下发拼图。
                            no_viewport=True,
                        )
                    except Exception:
                        # 整理浏览器可能刚好在这一刻起来占住了 profile，再附一次
                        live = await find_live_profile_context(playwright, "dy")
                        if live is None:
                            raise
                        _browser, context = live
                        attached = True
                        utils.logger.info(
                            "[DouyinResolver] 启动被占用后附着到运行中的抖音浏览器"
                        )

                # 扫码凭证在 platform_auth 里，profile 的 Cookies 库可能是空的；
                # 两条取数路径共用 _ensure_login_cookies()，别只补其中一条。
                await _ensure_login_cookies(context)

                page = (
                    await context.new_page()
                    if attached
                    else (context.pages[0] if context.pages else await context.new_page())
                )
                await page.goto(
                    "https://www.douyin.com",
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                cookie_dict, cookie_str = await _login_cookies(page, context)
                cookie_dict, cookie_str = await _wait_for_uifid_cookie(
                    page, context, cookie_dict, cookie_str
                )

                user_agent = await page.evaluate("() => navigator.userAgent")
                client = DouYinClient(
                    headers={
                        "User-Agent": user_agent,
                        "Cookie": cookie_str,
                        "Host": "www.douyin.com",
                        "Origin": "https://www.douyin.com/",
                        "Referer": "https://www.douyin.com/",
                        "Content-Type": "application/json;charset=UTF-8",
                    },
                    playwright_page=page,
                    cookie_dict=cookie_dict,
                )
                client_ready = True
                yield client
            except ResolverUnavailable:
                raise
            except Exception as exc:
                if client_ready:
                    raise
                message, reason = _browser_error_message(exc)
                raise ResolverUnavailable(message, reason) from exc
            finally:
                if attached:
                    # 只关我们自己开的那一个标签页；浏览器留着给整理任务用
                    if page is not None:
                        try:
                            await page.close()
                        except Exception:
                            pass
                elif context is not None:
                    try:
                        await context.close()
                    except Exception:
                        pass


@asynccontextmanager
async def open_douyin_search_browser() -> AsyncIterator[Page]:
    """A visible Douyin browser whose own signed requests can be observed.

    Douyin's user-search endpoint lives behind the signature the web page
    computes for itself, so it only fires in a visible window: a headless one
    gets the 「验证码中间页」(HTTP 200 + empty body) and never issues the request
    at all. The window is parked outside the desktop area so nobody sees it.
    """
    browser_paths = BrowserLauncher().detect_browser_paths()
    if not browser_paths:
        raise ResolverUnavailable("未检测到 Chrome / Edge 浏览器，无法读取抖音数据")

    profile = _profile_dir()
    if not profile.exists():
        raise ResolverUnavailable(
            "未找到抖音登录浏览器配置，请先扫码登录一次；或直接粘贴主页链接 / sec_uid"
        )

    async with async_playwright() as playwright:
        owned = False
        live = await find_live_profile_context(playwright, "dy")
        if live is not None:
            _browser, context = live
        else:
            try:
                context = await playwright.chromium.launch_persistent_context(
                    user_data_dir=str(profile),
                    headless=False,
                    executable_path=browser_paths[0],
                    args=list(_DOUYIN_HEADFUL_ARGS),
                    # 同 open_douyin_client：viewport override 会让验证 iframe 度量失真
                    no_viewport=True,
                )
                owned = True
            except Exception as exc:
                # 整理浏览器可能刚好在这一刻起来占住了 profile，再附一次
                live = await find_live_profile_context(playwright, "dy")
                if live is None:
                    message, reason = _browser_error_message(exc)
                    raise ResolverUnavailable(message, reason) from exc
                _browser, context = live
            with contextlib.suppress(Exception):
                await context.add_init_script(path=str(LIBS_DIR / "stealth.min.js"))

        # 登录 cookie 与接口路径同一口径：profile 空、凭证在 platform_auth 里时补一次。
        # 必须在开页之前补，否则第一个搜索请求就是匿名的。
        await _ensure_login_cookies(context)

        # 附到别人的浏览器上时只开自己的标签页；自己起的浏览器直接用首个空白页
        page = context.pages[0] if owned and context.pages else await context.new_page()
        try:
            yield page
        finally:
            with contextlib.suppress(Exception):
                await page.close()
            if owned:
                with contextlib.suppress(Exception):
                    await context.close()


async def _capture_user_search_payload(
    page: Page, keyword: str, timeout: float = 25.0
) -> Optional[Dict[str, Any]]:
    """Open the Douyin user tab and capture the signed request the page issues."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future = loop.create_future()

    def handler(response) -> None:
        if future.done() or "/aweme/v1/web/discover/search/" not in response.url:
            return
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(response.url).query)
        if (query.get("search_channel") or [""])[0] != "aweme_user_web":
            return

        async def read() -> None:
            try:
                payload = await response.json()
            except Exception:
                return
            if not future.done():
                future.set_result(payload)

        asyncio.ensure_future(read())

    page.on("response", handler)
    try:
        await page.goto(
            f"https://www.douyin.com/search/{urllib.parse.quote(keyword)}?type=user",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        # 每秒看一眼是不是被换成了验证页：是的话立刻交回调用方去显示窗口，
        # 别让用户盯着转圈等满整个超时。
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                return await asyncio.wait_for(asyncio.shield(future), min(1.0, remaining))
            except asyncio.TimeoutError:
                if await detect_human_verification(page):
                    return None
    except asyncio.TimeoutError:
        return None
    finally:
        page.remove_listener("response", handler)


async def _search_page_stall_reason(page: Page) -> str:
    """超时后看一眼页面停在哪儿：别把「被判成自动化」一律说成「安全验证」。"""
    title = ""
    with contextlib.suppress(Exception):
        title = (await page.title()) or ""
    if "验证码" in title:
        return f"页面停在验证码中间页（{title}），这次请求被判成了自动化流量"
    verify_frame = _verify_frame_url(page)
    if verify_frame:
        # 实测：标题正常、页面也渲染了，但搜索请求一条没发、结果区空白，
        # 同时页面里挂着 rc-verifycenter 的无感验证框架。触发源有两个：
        # 短时间反复访问的频控，以及「sessionid 还在但服务端已不认」的失效会话
        # ——后者实测重新扫码一次就恢复，所以过期时把「重新扫码」写在最前面，
        # 没过期则一个字都不提「有效期」，免得把人骗去白扫一次码。
        expired, _reason = await _stale_login(page)
        if expired:
            cause = (
                "当前 sid_guard 显示登录凭证已过有效期，这多半是登录会话失效引起的"
                "（过期的登录态比匿名更容易被拦）；先重新扫码登录一次，仍不行再隔几分钟重试"
            )
        else:
            cause = "这通常是短时间连续访问触发的频控，别连着点重试，隔几分钟再来"
        return (
            f"抖音在搜索页挂起了无感验证（{verify_frame}），搜索请求被拦下、结果区是空的；"
            f"{cause}"
        )
    location = ""
    with contextlib.suppress(Exception):
        location = urllib.parse.urlsplit(page.url).path
    if location and "/search/" not in location:
        return f"搜索页被重定向到了 {location}，这次请求没走到搜索接口"
    if title:
        return f"页面标题是「{title}」，但没有发出用户搜索请求"
    return "页面连标题都没渲染出来"


def _verify_frame_url(page: Page) -> str:
    """页面里是否挂着抖音的验证框架（rc-verifycenter / captcha），返回它的 URL。"""
    with contextlib.suppress(Exception):
        for frame in page.frames:
            url = frame.url or ""
            if "rc-verifycenter" in url or "captcha" in url:
                return url.split("?")[0][-80:]
    return ""


async def _stale_login(page: Page) -> Tuple[bool, str]:
    """页面所在上下文的登录凭证是否已过有效期（`sid_guard` 里带签发时间与 TTL）。"""
    with contextlib.suppress(Exception):
        cookies = await page.context.cookies()
        pairs = {cookie["name"]: cookie["value"] for cookie in cookies}
        if not _has_login_cookie(pairs):
            return False, ""
        return sid_guard_expired(pairs)
    return False, ""


async def _search_captcha_handoff(page: Page) -> str:
    """搜索页停在看得见的验证页时，把窗口交给真人拖滑块。

    返回 ``none`` / ``passed`` / ``failed``。无感验证框架（rmc-nocaptcha）不弹滑块，
    已在 detect 里排除；这里的 ``frame`` 只可能来自真正的验证页 iframe。
    """
    marker = await detect_human_verification(page)
    if not marker:
        return "none"
    return "passed" if await wait_for_human_verification(page) else "failed"


async def search_users_by_page(page: Page, keyword: str) -> List[Dict[str, Any]]:
    """Search creators through the user tab the page itself requests."""
    payload = await _capture_user_search_payload(page, keyword)
    if payload is None:
        # 昵称搜索的窗口同样藏在屏幕外；停在验证码中间页时真人根本没法操作，
        # 先把窗口显示出来原地等验证，通过后再重发一次搜索。
        status = await _search_captcha_handoff(page)
        if status == "passed":
            payload = await _capture_user_search_payload(page, keyword)
        elif status == "failed":
            expired, _reason = await _stale_login(page)
            hint = (
                "当前登录凭证已过有效期，可在「系统管理 › 平台配置」重新扫码一次再试"
                if expired
                else "请重新搜索，并在弹出的窗口里拖动滑块完成验证"
            )
            raise DouYinSearchBlocked(
                "抖音要求人机验证（滑块），浏览器窗口已显示但验证还没完成"
                f"（等待超时或窗口被关闭）；{hint}。"
            )
    if payload is None:
        raise DouYinSearchBlocked(
            f"抖音搜索页没有发出用户搜索请求：{await _search_page_stall_reason(page)}。"
            "可以直接粘贴主页链接 / sec_uid 绕开搜索"
        )
    block_reason = douyin_search_block_reason(payload)
    if block_reason:
        raise DouYinSearchBlocked(
            "抖音搜索触发了安全验证，请稍后再试，或直接粘贴主页链接 / sec_uid"
            f"（{block_reason}）"
        )
    return extract_douyin_user_candidates(payload, limit=20)


def _sort_candidates(candidates: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Put the account whose nickname is the query first."""
    key = query.strip().lower()

    def matches(candidate: Dict[str, Any]) -> bool:
        return any(
            str(candidate.get(field) or "").strip().lower() == key
            for field in ("nickname", "unique_id", "short_id")
        )

    return [item for item in candidates if matches(item)] + [
        item for item in candidates if not matches(item)
    ]


async def resolve_douyin_creators(queries: List[str]) -> List[Dict[str, Any]]:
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
        cached = lookup_creator("dy", query)
        if cached:
            resolved[query] = {
                "query": query,
                "candidates": [
                    {
                        "sec_uid": cached["sec_uid"],
                        "nickname": cached.get("nickname") or query,
                        "unique_id": "",
                        "short_id": "",
                        "follower_count": 0,
                        "aweme_count": 0,
                        "avatar": "",
                    }
                ],
                "error": None,
            }
        else:
            pending.append(query)

    if pending:
        try:
            async with open_douyin_search_browser() as page:
                for index, query in enumerate(pending):
                    if index:
                        await asyncio.sleep(1)
                    try:
                        candidates = await search_users_by_page(page, query)
                        resolved[query] = {
                            "query": query,
                            "candidates": _sort_candidates(candidates, query),
                            "error": None,
                        }
                    except Exception as exc:  # keep other queries alive
                        resolved[query] = {
                            "query": query,
                            "candidates": [],
                            "error": str(exc)[:300],
                        }
        except ResolverUnavailable as exc:
            for query in pending:
                resolved.setdefault(
                    query,
                    {"query": query, "candidates": [], "error": str(exc)},
                )

    return [resolved[query] for query in unique_queries]


async def search_douyin_live_rooms(keyword: str) -> List[Dict[str, Any]]:
    """Search Douyin streamers by nickname and return live-room candidates."""
    query = keyword.strip()
    if not query:
        return []
    async with open_douyin_search_browser() as page:
        candidates = await search_users_by_page(page, query)
    sorted_list = _sort_candidates(candidates, query)
    # 精确匹配且在播的优先，其次是在播主播，最后是未开播用户
    key = query.lower()

    def _rank(item: Dict[str, Any]) -> Tuple[int, int]:
        exact = 0 if any(
            str(item.get(f) or "").strip().lower() == key
            for f in ("nickname", "unique_id", "short_id")
        ) else 1
        live = 0 if item.get("is_live") else 1
        return (exact, live)

    return sorted(sorted_list, key=_rank)


async def _resolve_creator(creator_input: str) -> Tuple[str, str]:
    """Return (sec_uid, nickname) for a homepage URL, sec_uid or nickname."""
    try:
        return parse_creator_info_from_url(creator_input).sec_user_id, ""
    except ValueError:
        pass

    cached = lookup_creator("dy", creator_input)
    if cached:
        return cached["sec_uid"], str(cached.get("nickname") or "").strip()

    try:
        async with open_douyin_search_browser() as page:
            candidates = _sort_candidates(
                await search_users_by_page(page, creator_input), creator_input
            )
    except ResolverUnavailable:
        raise
    except DouYinSearchBlocked as exc:
        raise ValueError(str(exc)) from exc
    except Exception as exc:
        raise ValueError(f"搜索创作者失败：{exc}") from exc
    if not candidates:
        raise ValueError(f"未找到创作者：{creator_input}")

    chosen = candidates[0]
    sec_uid = str(chosen.get("sec_uid") or "").strip()
    if not sec_uid:
        raise ValueError(f"无法确定创作者：{creator_input}")
    nickname = str(chosen.get("nickname") or "").strip()
    remember_creator(
        "dy",
        creator_input,
        sec_uid,
        nickname or creator_input,
        aliases=[str(chosen.get("unique_id") or ""), str(chosen.get("short_id") or "")],
    )
    return sec_uid, nickname


# 抖音对「在页面外自己拼出来的接口请求」会静默拒绝：HTTP 200、content-length 0、
# 响应体为空。原因是 secsdk 在页面里劫持了 XHR/fetch，自动补 x-secsdk-web-signature
# 等签名材料；httpx 从进程外发出的请求没有这层签名，只有 a_bogus 通不过校验。
# 实测同一个 sec_user_id：httpx 请求 body 恒为 0 字节，页面内 fetch 返回 1.1MB 正常数据。
# 因此读接口一律回到页面上下文里发，签名交给抖音自己的 SDK，也不用跟着它改算法。
_PAGE_FETCH_SCRIPT = """
async (url) => {
    const resp = await fetch(url, { credentials: 'include', headers: { Referer: location.href } });
    return { status: resp.status, body: await resp.text() };
}
"""

# 设备指纹类基础参数，取自抖音网页自身的请求；签名参数由 secsdk 补，这里无需出现。
_AWEME_BASE_PARAMS: Dict[str, Any] = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "version_code": "170400",
    "version_name": "17.4.0",
    "cookie_enabled": "true",
    "platform": "PC",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
}


def _mark_api_result(ok: bool, reason: str = "") -> None:
    """把这次读接口的成败记进平台配置，平台列表据此显示真实可用性。"""
    try:
        from . import platform_auth

        platform_auth.mark_api_result(
            "dy", ok, reason, account_id=str(getattr(config, "ACCOUNT_ID", "") or "")
        )
    except Exception:  # noqa: BLE001 - 记录失败不能影响主流程
        pass


# 浏览器刚拉起来的那一下，页面里的 secsdk 往往还没装好，第一次请求会被
# 网关判成 "Blocked by ArgusSecurityPlugin Sign Invalid"；同一个页面隔一秒
# 再发就正常（空响应是静默拒绝，重发无意义，不在重试范围内）。
_ARGUS_BLOCK_MARKER = "ArgusSecurityPlugin"
_ARGUS_RETRY_DELAY = 1.5


async def _page_aweme_json(page: Page, uri: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """在抖音页面上下文里请求接口并解析 JSON。"""
    query = dict(_AWEME_BASE_PARAMS)
    query.update({key: value for key, value in params.items() if value not in (None, "")})
    url = "https://www.douyin.com" + uri + "?" + urllib.parse.urlencode(query)
    result: Dict[str, Any] = {}
    body = ""
    for attempt in range(2):
        result = await page.evaluate(_PAGE_FETCH_SCRIPT, url) or {}
        body = result.get("body") or ""
        if attempt == 0 and body.strip() and _ARGUS_BLOCK_MARKER in body:
            if (
                "Uifid Not Found" in body
                and hasattr(page, "context")
                and hasattr(page, "wait_for_load_state")
            ):
                await _wait_for_uifid_cookie(page, page.context, {}, "", timeout=3.0)
            await asyncio.sleep(_ARGUS_RETRY_DELAY)
            continue
        break
    if not body.strip():
        reason = f"抖音接口返回空响应（status={result.get('status')}）"
        _mark_api_result(False, reason)
        raise DataFetchError(f"{reason}，请稍后重试")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        if _ARGUS_BLOCK_MARKER in body and hasattr(page, "context"):
            try:
                from . import platform_auth

                cookies = await page.context.cookies()
                cookie_dict = (
                    {c["name"]: c["value"] for c in cookies if isinstance(c, dict) and "name" in c}
                    if isinstance(cookies, list)
                    else dict(cookies or {})
                )
                expired_res = platform_auth.sid_guard_expired(cookie_dict)
                is_expired = expired_res[0] if isinstance(expired_res, tuple) else bool(expired_res)
                if is_expired:
                    reason = f"抖音登录态已过期，请重新扫码登录（{body[:100]}）"
                    _mark_api_result(False, reason)
                    raise DataFetchError(reason) from exc
            except DataFetchError:
                raise
            except Exception:
                pass
        _mark_api_result(False, "抖音接口返回的不是 JSON")
        raise DataFetchError(f"抖音接口返回的不是 JSON：{body[:120]}") from exc
    _mark_api_result(True)
    return payload


async def _page_aweme_detail(page: Page, aweme_id: str) -> Dict[str, Any]:
    """读取单条作品详情；页面内请求自带 uifid/verifyFp，不必再手工补齐。"""
    res = await _page_aweme_json(
        page, "/aweme/v1/web/aweme/detail/", {"aweme_id": aweme_id}
    )
    detail = res.get("aweme_detail")
    if detail:
        return detail
    filter_detail = res.get("filter_detail")
    detail_msg = ""
    filter_reason = ""
    if isinstance(filter_detail, dict):
        detail_msg = str(filter_detail.get("detail_msg") or "").strip()
        filter_reason = str(filter_detail.get("filter_reason") or "").strip()
    if detail_msg:
        raise DouYinAwemeUnavailable(aweme_id, detail_msg, filter_reason)
    raise DataFetchError(
        f"aweme_detail missing for {aweme_id} "
        f"(status_code={res.get('status_code')}, status_msg={res.get('status_msg')!r})"
    )


async def _collect_creator_posts(
    client: DouYinClient,
    sec_uid: str,
    limit: int,
    cursor: str = "",
) -> Tuple[List[Dict[str, Any]], str, bool]:
    """Collect one batch and return (items, next_cursor, has_more)."""
    page = client.playwright_page
    collected: List[Dict[str, Any]] = []
    seen_ids = set()
    while len(collected) < limit:
        # 一次只请求还差的条数：抖音返回的 max_cursor 指向「本批最后一条之后」，
        # 若固定取 18 条而只用其中 6 条，剩余 12 条会随 cursor 跳过，前端翻页就会缺内容。
        want = max(1, min(limit - len(collected), 18))
        req_params = {
            "sec_user_id": sec_uid,
            "count": want,
            "max_cursor": cursor or "0",
            "locate_query": "false",
            "publish_video_strategy_type": 2,
        }
        try:
            payload = await asyncio.wait_for(
                _page_aweme_json(page, "/aweme/v1/web/aweme/post/", req_params),
                timeout=30,
            )
        except DataFetchError as exc:
            if _ARGUS_BLOCK_MARKER in str(exc) and hasattr(client, "get"):
                utils.logger.warning(
                    "[DouyinResolver] page fetch blocked by ArgusSecurityPlugin; falling back to signed client.get"
                )
                payload = await asyncio.wait_for(
                    client.get("/aweme/v1/web/aweme/post/", req_params),
                    timeout=30,
                )
                if isinstance(payload, dict) and payload:
                    _mark_api_result(True)
                else:
                    raise
            else:
                raise
        raw_list = payload.get("aweme_list") or []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            aweme_id = str(item.get("aweme_id") or "")
            if not aweme_id or aweme_id in seen_ids:
                continue
            seen_ids.add(aweme_id)
            collected.append(item)
        next_cursor = str(payload.get("max_cursor") or "")
        if not payload.get("has_more") or not next_cursor or next_cursor == cursor:
            return collected[:limit], "", False
        cursor = next_cursor
        if len(collected) >= limit:
            break
        await asyncio.sleep(0.6)
    return collected[:limit], cursor, True


def _first_url(value: Any) -> str:
    if isinstance(value, dict):
        urls = value.get("url_list") or []
        return str(urls[0]) if urls else ""
    return str(value or "")


_DEACTIVATED_NICK_RE = re.compile(r"^\d{8,}$")
_DEACTIVATED_KEYWORDS = ("已注销", "已重置", "违规")


def detect_account_status(
    profile_info: Optional[Dict[str, Any]], *, posts_count: int = 0
) -> str:
    """基于抖音 profile 返回与实际作品数判定账号状态（仅在零作品时判异常）。"""
    if posts_count > 0:
        return "active"
    if not isinstance(profile_info, dict) or not profile_info:
        return ""
    aweme_count = extract_aweme_count(profile_info)
    if aweme_count > 0:
        return "active"
    user = profile_info.get("user")
    if not isinstance(user, dict) or not user:
        return "deactivated" if profile_info.get("status_code") == 0 else ""
    if user.get("is_ban") or user.get("is_blocked"):
        return "deactivated"
    nickname = str(user.get("nickname") or "").strip()
    signature = str(user.get("signature") or "").strip()
    if (
        (_DEACTIVATED_NICK_RE.fullmatch(nickname) or any(k in nickname for k in _DEACTIVATED_KEYWORDS))
        and not signature
    ):
        return "deactivated"
    if int(user.get("secret") or 0) == 1:
        return "private"
    return "active"


async def _fetch_creator_profile(
    page: Page, sec_uid: str, client: Optional[DouYinClient] = None
) -> Dict[str, Any]:
    req_params = {
        "sec_user_id": sec_uid,
        "publish_video_strategy_type": 2,
        "personal_center_strategy": 1,
    }
    try:
        info = await asyncio.wait_for(
            _page_aweme_json(page, "/aweme/v1/web/user/profile/other/", req_params),
            timeout=30,
        )
        if isinstance(info, dict):
            return info
    except Exception:
        if client is not None and hasattr(client, "get"):
            try:
                info = await asyncio.wait_for(
                    client.get("/aweme/v1/web/user/profile/other/", req_params),
                    timeout=30,
                )
                if isinstance(info, dict):
                    return info
            except Exception:
                return {}
    return {}


async def _fetch_aweme_count(
    page: Page, sec_uid: str, client: Optional[DouYinClient] = None
) -> int:
    """The platform's public work count, or 0 when the profile call is refused."""
    info = await _fetch_creator_profile(page, sec_uid, client=client)
    return extract_aweme_count(info)


def normalize_creator_post(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Flatten one Douyin aweme payload into the preview shape."""
    aweme_id = str(item.get("aweme_id") or "").strip()
    if not aweme_id:
        return None
    stats = item.get("statistics") or {}
    video = item.get("video") or {}
    cover = (
        _first_url(video.get("cover"))
        or _first_url(video.get("origin_cover"))
        or _first_url(video.get("dynamic_cover"))
    )
    return {
        "id": aweme_id,
        "title": str(item.get("desc") or "").strip(),
        "cover": cover,
        "likes": int(stats.get("digg_count") or 0),
        "comments": int(stats.get("comment_count") or 0),
        "shares": int(stats.get("share_count") or 0),
        "published_at": int(item.get("create_time") or 0),
        "url": f"https://www.douyin.com/video/{aweme_id}",
    }


async def fetch_douyin_creator_posts(
    creator_input: str, limit: int = 30, cursor: str = ""
) -> Dict[str, Any]:
    """List one batch of a creator's posts without saving them."""
    limit = max(1, min(int(limit or 30), 100))
    # The nickname lookup needs the visible browser, so it has to run before the
    # headless client opens: both use the same profile and only one can hold it.
    sec_uid, nickname = await _resolve_creator(creator_input)
    async with open_douyin_client() as client:
        items, next_cursor, has_more = await _collect_creator_posts(
            client, sec_uid, limit, cursor
        )
        # Only the first batch pays for the profile call; later pages reuse it.
        # It runs after the list call so a refused profile cannot empty the list.
        profile_info: Dict[str, Any] = {}
        if not cursor:
            profile_info = await _fetch_creator_profile(
                client.playwright_page, sec_uid, client=client
            )
        aweme_count = extract_aweme_count(profile_info) if profile_info else 0
        account_status = (
            detect_account_status(profile_info, posts_count=len(items))
            if not cursor
            else ("active" if items else "")
        )
        if account_status:
            try:
                from . import creator_favorites

                creator_favorites.set_account_status("dy", sec_uid, account_status)
            except Exception:  # noqa: BLE001 - 状态打标失败不能阻断主返回
                pass

    posts = []
    avatar = ""
    creator_hash = ""
    for item in items:
        normalized = normalize_creator_post(item)
        if normalized:
            posts.append(normalized)
        author = item.get("author") or {}
        if not creator_hash:
            creator_hash = anonymize_user_id(author.get("uid"))
        if not nickname:
            nickname = str(author.get("nickname") or "").strip()
        if not avatar:
            avatar = (
                _first_url(author.get("avatar_thumb"))
                or _first_url(author.get("avatar_medium"))
                or _first_url(author.get("avatar_larger"))
            )

    return {
        "creator_id": sec_uid,
        "nickname": nickname,
        "avatar": avatar,
        "creator_hash": creator_hash,
        "aweme_count": aweme_count,
        "account_status": account_status,
        "posts": posts,
        "cursor": next_cursor,
        "has_more": has_more,
    }


async def _aweme_id_from_input(client: DouYinClient, raw: str) -> str:
    """作品 ID、完整链接、分享短链都收敛成 aweme_id；素材库的下载成品只留了来源链接。"""
    if raw.isdigit():
        return raw
    try:
        info = parse_video_info_from_url(raw)
    except ValueError as exc:
        raise CreatorResolveError("无法识别作品链接或 ID", 400) from exc
    if info.url_type == "short":
        resolved = await client.resolve_short_url(info.url or raw)
        if not resolved:
            raise CreatorResolveError("短链接解析失败，请改用完整作品链接", 502)
        try:
            info = parse_video_info_from_url(resolved)
        except ValueError as exc:
            raise CreatorResolveError("短链接解析失败，请改用完整作品链接", 502) from exc
    if not info.aweme_id:
        raise CreatorResolveError("无法识别作品链接或 ID", 400)
    return info.aweme_id


async def _read_aweme_detail(
    page: Page, aweme_id: str, client: Optional[DouYinClient] = None
) -> Dict[str, Any]:
    """读单条作品详情，失败重试一次。

    浏览器刚拉起来的那一下，页面里的 secsdk 往往还没装好，第一次 detail 请求会被
    判成签名无效（ArgusSecurityPlugin Sign Invalid）；同一个页面隔一秒再发就正常。
    作品本身不可见（已删除/无权限）不重试，那是确定性结果。
    """
    last_error: BaseException | None = None
    for attempt in (1, 2):
        try:
            return await _page_aweme_detail(page, aweme_id)
        except DouYinAwemeUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - 交给调用方转成可展示的原因
            last_error = exc
            if (
                _ARGUS_BLOCK_MARKER in str(exc)
                and client is not None
                and hasattr(client, "get_video_by_id")
            ):
                try:
                    return await client.get_video_by_id(aweme_id)
                except DouYinAwemeUnavailable:
                    raise
                except Exception as fb_exc:  # noqa: BLE001
                    last_error = fb_exc
            if attempt == 1:
                await asyncio.sleep(1.2)
    raise last_error or DataFetchError(f"读取作品详情失败：{aweme_id}")


async def resolve_douyin_creator_from_note(note_id: str) -> Dict[str, Any]:
    """Read one note's author so a favorited work can lead to its creator."""
    raw = str(note_id or "").strip()
    if not raw:
        raise CreatorResolveError("缺少作品 ID", 400)
    async with open_douyin_client() as client:
        aweme_id = await _aweme_id_from_input(client, raw)
        try:
            detail = await _read_aweme_detail(client.playwright_page, aweme_id, client=client)
        except DouYinAwemeUnavailable as exc:
            raise CreatorResolveError(exc.detail_msg or "作品已删除或无权限观看", 422) from exc
        except Exception as exc:  # noqa: BLE001 - 统一转成可展示的失败原因
            raise CreatorResolveError(f"读取作品详情失败：{exc}", 502) from exc

    author = (detail or {}).get("author") or {}
    sec_uid = str(author.get("sec_uid") or "").strip()
    if not sec_uid:
        raise CreatorResolveError("作品里没有创作者信息", 422)
    unique_id = str(author.get("unique_id") or "").strip()
    if unique_id in ("0", "None"):
        unique_id = ""
    avatar = (
        _first_url(author.get("avatar_thumb"))
        or _first_url(author.get("avatar_medium"))
        or _first_url(author.get("avatar_larger"))
    )
    return {
        "platform": "dy",
        "note_id": aweme_id,
        "creator_id": sec_uid,
        "nickname": str(author.get("nickname") or "").strip(),
        "unique_id": unique_id,
        "short_id": str(author.get("short_id") or "").strip(),
        "avatar": avatar,
        "follower_count": int(author.get("follower_count") or 0),
        "creator_hash": anonymize_user_id(author.get("uid")),
        "source": f"https://www.douyin.com/user/{sec_uid}",
    }


_COVER_MAX_BYTES = 20 * 1024 * 1024
_COVER_IMAGE_SIGNATURES = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
)


def _cover_image_suffix(data: bytes) -> str:
    """按文件头判定封面格式，不信任 URL 后缀（CDN 常把 webp 挂在 .jpeg 上）。"""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    for signature, suffix in _COVER_IMAGE_SIGNATURES:
        if data.startswith(signature):
            return suffix
    return ""


async def _download_cover_bytes(page: Page, url: str) -> bytes:
    """用浏览器的请求上下文取封面，带上登录态与 Referer（CDN 对裸请求返回 403）。"""
    try:
        response = await asyncio.wait_for(
            page.context.request.get(url, headers={"Referer": "https://www.douyin.com/"}),
            timeout=30,
        )
    except asyncio.TimeoutError as exc:
        raise CoverRefreshError("封面下载超时，请稍后重试", 504) from exc
    except Exception as exc:  # noqa: BLE001 - 网络异常统一转成可展示的原因
        raise CoverRefreshError(f"封面下载失败：{exc}", 502) from exc
    if response.status != 200:
        raise CoverRefreshError(f"封面下载失败（HTTP {response.status}）", 502)
    data = await response.body()
    if not data:
        raise CoverRefreshError("封面下载失败：返回空文件", 502)
    if len(data) > _COVER_MAX_BYTES:
        raise CoverRefreshError("封面文件异常偏大，已放弃写入", 502)
    return data


async def refresh_douyin_cover(note_id: str, media_dir: Path) -> Dict[str, Any]:
    """只重取这条作品的封面并原地替换，视频和其它产出文件都不动。"""
    aweme_id = str(note_id or "").strip()
    if not aweme_id.isdigit():
        raise CoverRefreshError("作品 ID 不合法", 400)
    directory = Path(media_dir)
    if not directory.is_dir():
        raise CoverRefreshError("素材目录不存在，可能已被删除或移动", 404)

    async with open_douyin_client() as client:
        try:
            detail = await _read_aweme_detail(client.playwright_page, aweme_id)
        except DouYinAwemeUnavailable as exc:
            raise CoverRefreshError(exc.detail_msg or "作品已删除或无权限观看", 422) from exc
        except Exception as exc:  # noqa: BLE001 - 统一转成可展示的失败原因
            raise CoverRefreshError(f"读取作品详情失败：{exc}", 502) from exc
        cover_url = douyin_media.extract_cover_url(detail)
        if not cover_url:
            raise CoverRefreshError("这条作品没有可用的封面地址", 422)
        data = await _download_cover_bytes(client.playwright_page, cover_url)

    suffix = _cover_image_suffix(data)
    if not suffix:
        raise CoverRefreshError("下载到的文件不是图片", 502)
    try:
        from PIL import Image  # 图片校验不常用，别拖慢接口启动

        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except Exception as exc:  # noqa: BLE001 - PIL 的异常类型随格式变化
        raise CoverRefreshError(f"封面文件无法识别：{exc}", 502) from exc

    target = directory / f"cover{suffix}"
    # 换扩展名时会留下旧的 cover.jpg/webp，索引只认 stem=cover 的第一个，必须清掉
    stale = [
        item
        for item in directory.iterdir()
        if item.is_file()
        and item.name != target.name
        and item.name.lower().startswith("cover.")
        and item.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif")
    ]
    temp = directory / f".cover{suffix}.tmp"
    temp.write_bytes(data)
    os.replace(temp, target)
    for item in stale:
        with contextlib.suppress(OSError):
            item.unlink()
    return {
        "file": target.name,
        "size": len(data),
        "version": target.stat().st_mtime_ns,
    }
