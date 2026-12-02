# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import time
from importlib import import_module

import pytest

from api.schemas import CrawlerStartRequest, PlatformEnum
from api.services.crawler_manager import CrawlerManager
from api.services.login_probe import has_valid_login

crawler_manager = import_module("api.services.crawler_manager")


def test_has_valid_login_accepts_unexpired_cookie():
    now = time.time()
    # 远程加固后：value 为空的 Cookie 不计入登录态，夹具需带 value
    cookies = [{"name": "web_session", "value": "v", "expires": now + 86400}]
    assert has_valid_login("xhs", cookies, now=now) is True


def test_has_valid_login_rejects_expired_cookie():
    now = time.time()
    cookies = [{"name": "web_session", "value": "v", "expires": now - 10}]
    assert has_valid_login("xhs", cookies, now=now) is False


def test_has_valid_login_rejects_device_only_cookies():
    now = time.time()
    cookies = [
        {"name": "did", "value": "v", "expires": now + 86400},
        {"name": "a1", "value": "v", "expires": now + 86400},
    ]
    assert has_valid_login("ks", cookies, now=now) is False


def test_has_valid_login_accepts_session_cookie():
    cookies = [{"name": "SESSDATA", "value": "v", "expires": -1}]
    assert has_valid_login("bili", cookies, now=time.time()) is True


def test_has_valid_login_unknown_platform_is_false():
    assert has_valid_login("nope", [{"name": "whatever", "expires": -1}]) is False


def test_has_valid_login_x_requires_auth_token_and_ct0():
    now = time.time()
    only_ct0 = [{"name": "ct0", "value": "v", "expires": now + 86400}]
    only_auth_token = [{"name": "auth_token", "value": "v", "expires": now + 86400}]
    both = only_ct0 + only_auth_token

    # 未登录的 X 页面也会下发 ct0 给游客，单独一个不能当作已登录
    assert has_valid_login("x", only_ct0, now=now) is False
    assert has_valid_login("x", only_auth_token, now=now) is False
    assert has_valid_login("x", both, now=now) is True


def test_has_valid_login_x_rejects_expired_auth_token():
    now = time.time()
    cookies = [
        {"name": "ct0", "value": "v", "expires": now + 86400},
        {"name": "auth_token", "value": "v", "expires": now - 10},
    ]
    assert has_valid_login("x", cookies, now=now) is False


def test_has_local_profile_login_marker_x_requires_both_cookies(tmp_path, monkeypatch):
    import sqlite3

    import api.services.login_probe as login_probe

    profile = tmp_path / "cdp_x"
    db_dir = profile / "Default" / "Network"
    db_dir.mkdir(parents=True)
    conn = sqlite3.connect(db_dir / "Cookies")
    conn.execute("CREATE TABLE cookies (name TEXT, value TEXT, encrypted_value BLOB, expires_utc INTEGER)")
    conn.execute("INSERT INTO cookies VALUES ('ct0', 'guest', x'', 0)")
    conn.commit()
    conn.close()

    monkeypatch.setattr(login_probe, "profile_dir", lambda platform, account_id="": profile)
    assert login_probe.has_local_profile_login_marker("x") is False

    conn = sqlite3.connect(db_dir / "Cookies")
    conn.execute("INSERT INTO cookies VALUES ('auth_token', 'token', x'', 0)")
    conn.commit()
    conn.close()
    assert login_probe.has_local_profile_login_marker("x") is True


@pytest.mark.asyncio
async def test_resolve_headless_manual_modes():
    manager = CrawlerManager()
    assert await manager._resolve_headless(
        CrawlerStartRequest(platform=PlatformEnum.XHS, headless="headless")
    ) is True
    assert await manager._resolve_headless(
        CrawlerStartRequest(platform=PlatformEnum.XHS, headless="headed")
    ) is False


@pytest.mark.asyncio
async def test_resolve_headless_auto_uses_saved_credentials_headlessly():
    manager = CrawlerManager()
    request = CrawlerStartRequest(platform=PlatformEnum.XHS, headless="auto")
    assert await manager._resolve_headless(request, "platform_config_profile") is True
    assert await manager._resolve_headless(request, "manual") is True


@pytest.mark.asyncio
async def test_resolve_headless_auto_opens_browser_without_credentials():
    manager = CrawlerManager()
    request = CrawlerStartRequest(platform=PlatformEnum.XHS, headless="auto")
    assert await manager._resolve_headless(request, "none") is False


@pytest.mark.asyncio
async def test_resolve_headless_manual_cookie_runs_headless():
    manager = CrawlerManager()
    request = CrawlerStartRequest(platform=PlatformEnum.XHS, headless="auto", cookies="a=1")
    assert await manager._resolve_headless(request, "none") is True
