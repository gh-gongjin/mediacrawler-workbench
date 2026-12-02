# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Preflight login-state probe.

Decides whether a crawl can run without showing a browser window: the saved
CDP profile is opened headlessly and its cookies are inspected. Only a missing
or expired login cookie forces a visible window so the user can log in.
"""

import contextlib
import json
import socket
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import config
from paths import RUNTIME_DIR
from tools.account_profile import profile_dir as account_profile_dir
from tools.browser_launcher import BrowserLauncher

# 自动跟踪跨创作者保活的那个 Chrome，会把自己占的端口记在这里
TRACKING_BROWSER_MARKER = RUNTIME_DIR / "tracking_browser.json"

# 用来确认附着到的浏览器确实是这个平台的 profile
SITE_DOMAINS: Dict[str, str] = {
    "xhs": "xiaohongshu.com",
    "dy": "douyin.com",
    "tt": "toutiao.com",
    "ks": "kuaishou.com",
    "bili": "bilibili.com",
    "wb": "weibo.com",
    "tieba": "baidu.com",
    "zhihu": "zhihu.com",
}

# Cookies that only exist after a successful login on each platform.
# Device-only cookies (e.g. kuaishou `did`) are deliberately excluded.
# 头条（tt）没有登记登录 Cookie：匿名 profile 与 SSO/创作平台脚本里都取不到
# 它判登录用的名字，按"不猜契约字符串"的约定留空 —— 它的登录态只能靠实跑验证。
LOGIN_COOKIE_NAMES: Dict[str, Tuple[str, ...]] = {
    "xhs": ("web_session",),
    "dy": ("sessionid", "sid_guard", "sessionid_ss"),
    "tt": ("sessionid", "sid_guard", "sessionid_ss", "tt_webid"),
    "ks": ("kuaishou.server.web_st", "passToken"),
    "bili": ("SESSDATA",),
    "wb": ("SUB", "SSOLoginState"),
    "tieba": ("STOKEN", "BDUSS", "PTOKEN"),
    "zhihu": ("z_c0",),
    "x": ("auth_token", "ct0"),
    "tk": ("sessionid", "sid_tt"),
    "fb": ("c_user", "xs"),
    "ig": ("sessionid",),
    "yt": ("SAPISID", "__Secure-3PAPISID", "LOGIN_INFO"),
    # 夸克 / UC 共用 UC 云盘会话：登录后下发 __puus（签名会话），__pus 是旧版
    # 的等价名字。两者任意一个在就算登录，不进 ALL_REQUIRED 名单。
    "pan_quark": ("__puus", "__pus"),
    "pan_uc": ("__puus", "__pus"),
}

# 这些平台的关键 Cookie 必须整组齐全才算登录（X 只有 ct0 时仍可能是游客）
# YouTube 也在里面：Google 会话（SID / SAPISID）登录完立刻就有，但 YouTube 的
# 第一方会话 LOGIN_INFO 要再走一遍 signin 跳转才下发。只按「有 SAPISID 就算
# 登录」会存下一份半截凭据，随后自动巡检把它判成失效。
ALL_REQUIRED_COOKIE_PLATFORMS = {"x", "fb", "yt"}


def profile_dir(platform: str, account_id: str = "") -> Path:
    return account_profile_dir(platform, account_id, cdp=True)


def has_local_profile_login_marker(platform: str, account_id: str = "") -> bool:
    """Fast disk check for saved browser login cookies in Chromium Cookies SQLite."""
    profile = profile_dir(platform, account_id)
    if not profile.exists():
        return False

    names = LOGIN_COOKIE_NAMES.get(platform)
    if names:
        import sqlite3
        now_chrome_us = int((time.time() + 11644473600) * 1_000_000)
        need_all = platform in ALL_REQUIRED_COOKIE_PLATFORMS
        for rel in ("Default/Network/Cookies", "Default/Cookies"):
            cookie_db = profile / rel
            if not cookie_db.is_file() or cookie_db.stat().st_size == 0:
                continue
            with contextlib.suppress(Exception):
                conn = sqlite3.connect(f"file:{cookie_db}?mode=ro", uri=True, timeout=0.5)
                try:
                    placeholders = ",".join("?" for _ in names)
                    valid = (
                        f"name IN ({placeholders}) "
                        f"AND (length(value) > 0 OR length(encrypted_value) > 0) "
                        f"AND (expires_utc = 0 OR expires_utc > ?)"
                    )
                    if need_all:
                        row = conn.execute(
                            f"SELECT COUNT(DISTINCT name) FROM cookies WHERE {valid}",
                            (*names, now_chrome_us),
                        ).fetchone()
                        if row is not None and int(row[0]) >= len(names):
                            return True
                        continue
                    row = conn.execute(
                        f"SELECT 1 FROM cookies WHERE {valid} LIMIT 1",
                        (*names, now_chrome_us),
                    ).fetchone()
                    if row is not None:
                        return True
                finally:
                    conn.close()
    return False


def has_expired_profile_cookies(platform: str, account_id: str = "") -> bool:
    """Return True if the profile SQLite has login cookies for the platform, but ALL of them have expired."""
    profile = profile_dir(platform, account_id)
    if not profile.exists():
        return False
    names = LOGIN_COOKIE_NAMES.get(platform)
    if not names:
        return False
    import sqlite3
    now_chrome_us = int((time.time() + 11644473600) * 1_000_000)
    need_all = platform in ALL_REQUIRED_COOKIE_PLATFORMS
    saw_any_login_cookie = False
    for rel in ("Default/Network/Cookies", "Default/Cookies"):
        cookie_db = profile / rel
        if not cookie_db.is_file() or cookie_db.stat().st_size == 0:
            continue
        with contextlib.suppress(Exception):
            conn = sqlite3.connect(f"file:{cookie_db}?mode=ro", uri=True, timeout=0.5)
            try:
                placeholders = ",".join("?" for _ in names)
                total_row = conn.execute(
                    f"SELECT 1 FROM cookies WHERE name IN ({placeholders}) "
                    f"AND (length(value) > 0 OR length(encrypted_value) > 0) LIMIT 1",
                    (*names,),
                ).fetchone()
                if total_row is not None:
                    saw_any_login_cookie = True
                    if need_all:
                        valid_row = conn.execute(
                            f"SELECT COUNT(DISTINCT name) FROM cookies WHERE name IN ({placeholders}) "
                            f"AND (length(value) > 0 OR length(encrypted_value) > 0) "
                            f"AND (expires_utc = 0 OR expires_utc > ?)",
                            (*names, now_chrome_us),
                        ).fetchone()
                        if valid_row is not None and int(valid_row[0]) >= len(names):
                            return False
                        continue
                    valid_row = conn.execute(
                        f"SELECT 1 FROM cookies WHERE name IN ({placeholders}) "
                        f"AND (length(value) > 0 OR length(encrypted_value) > 0) "
                        f"AND (expires_utc = 0 OR expires_utc > ?) LIMIT 1",
                        (*names, now_chrome_us),
                    ).fetchone()
                    if valid_row is not None:
                        return False
            finally:
                conn.close()
    return saw_any_login_cookie


def has_valid_login(platform: str, cookies: List[Dict[str, Any]], now: Optional[float] = None) -> bool:
    names = LOGIN_COOKIE_NAMES.get(platform)
    if not names:
        return False
    current = time.time() if now is None else now
    valid_names = set()
    for cookie in cookies:
        cname = str(cookie.get("name") or "").strip()
        cval = str(cookie.get("value") or "").strip()
        if not cname or not cval:
            continue
        if platform == "dy" and cname == "LOGIN_STATUS" and cval == "1":
            expires = cookie.get("expires")
            if expires is None or expires < 0 or expires > current:
                return True
        if cname not in names:
            continue
        expires = cookie.get("expires")
        if expires is None or expires < 0 or expires > current:
            valid_names.add(cname)
    if platform in ALL_REQUIRED_COOKIE_PLATFORMS:
        return all(name in valid_names for name in names)
    return bool(valid_names)


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def candidate_ports() -> List[int]:
    """整理与自动跟踪的 Chrome 都开着 CDP 端口，附着上去就能复用同一份 profile。"""
    ports: List[int] = []
    with contextlib.suppress(OSError, ValueError, TypeError):
        marker = json.loads(TRACKING_BROWSER_MARKER.read_text(encoding="utf-8"))
        port = int(marker.get("port") or 0)
        if port > 0:
            ports.append(port)
    default_port = int(getattr(config, "CDP_DEBUG_PORT", 0) or 0)
    if default_port > 0 and default_port not in ports:
        ports.append(default_port)
    return ports


async def _context_has_site_cookies(context: Any, platform: str) -> bool:
    domain = SITE_DOMAINS.get(platform, "")
    if not domain:
        return False
    try:
        cookies = await context.cookies()
    except Exception:  # noqa: BLE001 - 连不上就当作不是它的 profile
        return False
    return any(domain in str(cookie.get("domain") or "") for cookie in cookies)


async def find_live_profile_context(playwright: Any, platform: str):
    """profile 已被整理或自动跟踪的 Chrome 占着时，附着过去，返回 (browser, context)。

    此时再起一个 persistent context 会被 Chrome 转交给已有实例、自己立刻退出，
    Playwright 只会报 "Target page, context or browser has been closed"。
    """
    for port in candidate_ports():
        if not _port_open(port):
            continue
        try:
            browser = await playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{port}", timeout=5000
            )
        except Exception:  # noqa: BLE001 - 端口活着但连不上，试下一个
            continue
        contexts = browser.contexts
        if contexts and await _context_has_site_cookies(contexts[0], platform):
            return browser, contexts[0]
        # 别的平台的浏览器，断开就好（playwright 退出时也会断）
    return None


async def probe_login_state(
    platform: str, account_id: str = "", ignore_saved_cookie_text: bool = False
) -> bool:
    """True when the saved profile or platform_auth store holds an unexpired login cookie for the platform."""
    if not ignore_saved_cookie_text:
        try:
            from . import platform_auth

            stored_cookie = platform_auth.get_cookies(platform, account_id)
            if stored_cookie:
                parsed = [
                    {"name": k, "value": v, "expires": -1}
                    for k, v in platform_auth.parse_cookie_string(stored_cookie).items()
                ]
                if has_valid_login(platform, parsed):
                    return True
        except Exception:
            pass

    profile = profile_dir(platform, account_id)
    if not profile.exists():
        return False
    if has_expired_profile_cookies(platform, account_id):
        return False
    if has_local_profile_login_marker(platform, account_id):
        return True

    browser_paths = BrowserLauncher().detect_browser_paths()
    if not browser_paths:
        return False

    from playwright.async_api import async_playwright

    try:
        async with async_playwright() as playwright:
            # 采集/自动跟踪占着这份 profile 时直接读它的 cookie，别另起浏览器。
            # 非默认账号的 profile 不会挂 CDP 端口，不能拿别的账号的浏览器顶替。
            live = await find_live_profile_context(playwright, platform) if not account_id else None
            if live is not None:
                _browser, context = live
                cookies = await context.cookies()
                if has_valid_login(platform, cookies):
                    return True
                return False
    except Exception:
        pass
    return has_local_profile_login_marker(platform, account_id)
