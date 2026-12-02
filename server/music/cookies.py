# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""复用整理浏览器的登录态。

``link_download`` 登录页落在 ``link_download_user_data_dir``，爬虫浏览器落在
``cdp_*_user_data_dir``，这里按同样的顺序合并，后者同名 cookie 覆盖前者。

浏览器运行期间会独占锁住磁盘上的 Cookies 数据库，此时 yt-dlp 复制数据库会
失败，只能改从运行中的上下文直接取内存 cookie。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import tempfile
from http.cookiejar import Cookie, CookieJar
from pathlib import Path
from typing import Any, Iterable, Optional

from yt_dlp.cookies import YDLLogger, extract_cookies_from_browser

import config
from paths import BROWSER_DATA_DIR


def _profile_targets(roots: Iterable[Path]) -> list[Path]:
    targets: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        candidate = root / "Default" if (root / "Default").is_dir() else root
        if candidate.is_dir():
            targets.append(candidate)
    return targets


def profile_dirs() -> list[Path]:
    roots: list[Path] = [BROWSER_DATA_DIR / "link_download_user_data_dir"]
    roots.extend(sorted(BROWSER_DATA_DIR.glob("cdp_*_user_data_dir")))
    return _profile_targets(roots)


def active_profile_dirs() -> list[Path]:
    """音乐登录窗口与嗅探实际会使用的 profile。

    整理浏览器开着调试端口时嗅探会附着过去，登录态才算数；没开时会用独立
    profile 重新启动，别的平台 profile 里的 cookie 带不进来——所以不能拿
    抖音视频采集那边的登录态当成汽水音乐的登录态。
    """
    port = int(getattr(config, "CDP_DEBUG_PORT", 0) or 0)
    if port and _port_open(port):
        return profile_dirs()
    return _profile_targets([BROWSER_DATA_DIR / "link_download_user_data_dir"])


def _port_open(port: int) -> bool:
    with contextlib.suppress(OSError):
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    return False


def load_cookie_jar(profiles: Optional[list[Path]] = None):
    jar = None
    for profile in profiles if profiles is not None else profile_dirs():
        try:
            current = extract_cookies_from_browser(
                "chrome", profile=str(profile), logger=YDLLogger()
            )
        except Exception:  # noqa: BLE001 - 单个 profile 读失败不影响其他
            continue
        if not len(current):
            continue
        if jar is None:
            jar = current
        else:
            for cookie in current:
                jar.set_cookie(cookie)
    return jar


def cookie_values(
    names: Iterable[str],
    domain_suffix: str = "",
    profiles: Optional[list[Path]] = None,
) -> dict[str, str]:
    jar = load_cookie_jar(profiles)
    if jar is None:
        return {}
    wanted = set(names)
    result: dict[str, str] = {}
    for cookie in jar:
        if cookie.name not in wanted:
            continue
        if domain_suffix and not cookie.domain.lstrip(".").endswith(domain_suffix):
            continue
        result[cookie.name] = cookie.value or ""
    return result


async def _live_cookie_records() -> list[dict[str, Any]]:
    try:
        from api.services.link_download import link_download_manager

        return await link_download_manager.export_cookies()
    except Exception:  # noqa: BLE001 - 浏览器没起来时只走磁盘
        return []


def _matches(name: str, domain: str, wanted: set[str], domain_suffix: str) -> bool:
    if name not in wanted:
        return False
    return not domain_suffix or domain.lstrip(".").endswith(domain_suffix)


async def current_cookie_values(
    names: Iterable[str],
    domain_suffix: str = "",
    *,
    active_browser_only: bool = False,
) -> dict[str, str]:
    """磁盘与运行中浏览器合并后的 cookie，后者优先。

    ``active_browser_only`` 只读音乐功能真正会用的那个 profile：判断登录态时
    必须和「点登录会打开哪个浏览器」保持一致，否则会拿别的平台的登录态冒充。
    """
    wanted = set(names)
    profiles = active_profile_dirs() if active_browser_only else None
    try:
        values = await asyncio.to_thread(cookie_values, wanted, domain_suffix, profiles)
    except Exception:  # noqa: BLE001
        values = {}
    for record in await _live_cookie_records():
        name = str(record.get("name") or "")
        domain = str(record.get("domain") or "")
        if _matches(name, domain, wanted, domain_suffix):
            values[name] = str(record.get("value") or "")
    return values


def _record_cookie(record: dict[str, Any]) -> Optional[Cookie]:
    name = str(record.get("name") or "")
    domain = str(record.get("domain") or "")
    if not name or not domain:
        return None
    expires = record.get("expires")
    try:
        expires_at = int(float(expires)) if expires not in (None, "", -1) else None
    except (TypeError, ValueError):
        expires_at = None
    return Cookie(
        version=0,
        name=name,
        value=str(record.get("value") or ""),
        port=None,
        port_specified=False,
        domain=domain,
        domain_specified=bool(domain),
        domain_initial_dot=domain.startswith("."),
        path=str(record.get("path") or "/"),
        path_specified=True,
        secure=bool(record.get("secure")),
        expires=expires_at,
        discard=expires_at is None,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": ""} if record.get("httpOnly") else {},
        rfc2109=False,
    )


def _save_jar(jar: CookieJar) -> Optional[Path]:
    handle, name = tempfile.mkstemp(prefix="mw-music-cookies-", suffix=".txt")
    os.close(handle)
    path = Path(name)
    try:
        jar.save(str(path), ignore_discard=True, ignore_expires=True)
    except OSError:
        with contextlib.suppress(OSError):
            path.unlink()
        return None
    return path


@contextlib.contextmanager
def cookie_file():
    path = prepare_cookie_file()
    try:
        yield path
    finally:
        if path is not None:
            with contextlib.suppress(OSError):
                path.unlink()


def prepare_cookie_file() -> Optional[Path]:
    jar = load_cookie_jar()
    if jar is None:
        return None
    return _save_jar(jar)


async def prepare_cookie_file_live() -> Optional[Path]:
    """给 yt-dlp 的 cookiefile，磁盘读不到时用运行中浏览器的内存 cookie。"""
    try:
        jar = await asyncio.to_thread(load_cookie_jar)
    except Exception:  # noqa: BLE001
        jar = None
    if jar is None:
        jar = CookieJar()
    for record in await _live_cookie_records():
        cookie = _record_cookie(record)
        if cookie is not None:
            jar.set_cookie(cookie)
    if not len(jar):
        return None
    return _save_jar(jar)
