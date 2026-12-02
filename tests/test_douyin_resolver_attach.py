# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""附着到已在运行的抖音浏览器，而不是再起一个（profile 已被占用时会启动失败）。"""

import json

import pytest
from fastapi.testclient import TestClient

import config
from api.main import app
from api.routers import crawler as crawler_router
from api.services import douyin_resolver, login_probe
from api.services.douyin_resolver import ResolverUnavailable
from media_platform.douyin.client import DouYinClient

SEC_UID = "MS4wLjABAAAAtestcreator"


class _FakePage:
    def __init__(self):
        self.url = "about:blank"
        self.closed = False
        self.goto_calls = []

    async def goto(self, url, **kwargs):
        self.url = url
        self.goto_calls.append(url)

    async def evaluate(self, script):
        if "HasUserLogin" in script:
            return "1"
        if "navigator.userAgent" in script:
            return "FakeUA/1.0"
        return None

    async def close(self):
        self.closed = True


class _FakeContext:
    def __init__(self, cookies, pages=None):
        self._cookies = cookies
        self.pages = pages or []
        self.created_pages = []
        self.closed = False

    async def cookies(self):
        return self._cookies

    async def new_page(self):
        page = _FakePage()
        self.created_pages.append(page)
        return page

    async def close(self):
        self.closed = True


class _FakeBrowser:
    def __init__(self, contexts):
        self.contexts = contexts


class _FakeChromium:
    def __init__(self, launch_result=None, launch_error=None):
        self.launch_result = launch_result
        self.launch_error = launch_error
        self.launch_calls = []
        self.cdp_calls = []
        self.browser_for_cdp = None

    async def connect_over_cdp(self, url, timeout=None):
        self.cdp_calls.append(url)
        if self.browser_for_cdp is None:
            raise RuntimeError("nothing to attach")
        return self.browser_for_cdp

    async def launch_persistent_context(self, **kwargs):
        self.launch_calls.append(kwargs)
        if self.launch_error is not None:
            raise self.launch_error
        return self.launch_result


class _FakePlaywright:
    def __init__(self, chromium):
        self.chromium = chromium


class _FakePWFactory:
    def __init__(self, playwright):
        self._playwright = playwright

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._playwright

    async def __aexit__(self, *exc_info):
        return False


class _FakeLauncher:
    def detect_browser_paths(self):
        return ["C:/fake/chrome.exe"]


DOUYIN_COOKIES = [
    {"name": "sessionid", "value": "abc", "domain": ".douyin.com"},
    {"name": "UIFID", "value": "u1", "domain": ".douyin.com"},
]


def _use_fake_playwright(monkeypatch, chromium):
    monkeypatch.setattr(
        douyin_resolver, "async_playwright", _FakePWFactory(_FakePlaywright(chromium))
    )
    monkeypatch.setattr(douyin_resolver, "BrowserLauncher", _FakeLauncher)


@pytest.fixture()
def profile_dir(tmp_path, monkeypatch):
    profile = tmp_path / "cdp_dy_user_data_dir"
    profile.mkdir()
    monkeypatch.setattr(douyin_resolver, "_profile_dir", lambda: profile)
    return profile


@pytest.mark.asyncio
async def test_open_client_attaches_instead_of_launching_a_second_browser(
    monkeypatch, profile_dir
):
    context = _FakeContext(DOUYIN_COOKIES)
    browser = _FakeBrowser([context])
    chromium = _FakeChromium()
    _use_fake_playwright(monkeypatch, chromium)

    async def fake_find(playwright, platform):
        assert platform == "dy"
        return browser, context

    monkeypatch.setattr(douyin_resolver, "find_live_profile_context", fake_find)

    async with douyin_resolver.open_douyin_client() as client:
        assert isinstance(client, DouYinClient)
        assert client.headers["User-Agent"] == "FakeUA/1.0"

    assert chromium.launch_calls == []  # 没有另起一个 Chrome
    assert context.closed is False  # 采集任务正在用的浏览器不能被关掉
    assert [page.closed for page in context.created_pages] == [True]  # 只关自己开的标签
    assert context.created_pages[0].goto_calls == ["https://www.douyin.com"]


@pytest.mark.asyncio
async def test_open_client_launches_when_no_browser_holds_the_profile(
    monkeypatch, profile_dir
):
    owned = _FakeContext(DOUYIN_COOKIES, pages=[_FakePage()])
    chromium = _FakeChromium(launch_result=owned)
    _use_fake_playwright(monkeypatch, chromium)

    async def fake_find(playwright, platform):
        return None

    monkeypatch.setattr(douyin_resolver, "find_live_profile_context", fake_find)

    async with douyin_resolver.open_douyin_client() as client:
        assert isinstance(client, DouYinClient)

    assert len(chromium.launch_calls) == 1
    assert chromium.launch_calls[0]["user_data_dir"] == str(profile_dir)
    assert owned.closed is True  # 自己起的浏览器用完要关


@pytest.mark.asyncio
async def test_open_client_retries_attach_when_a_crawl_wins_the_race(
    monkeypatch, profile_dir
):
    context = _FakeContext(DOUYIN_COOKIES)
    browser = _FakeBrowser([context])
    chromium = _FakeChromium(
        launch_error=RuntimeError("Target page, context or browser has been closed")
    )
    _use_fake_playwright(monkeypatch, chromium)

    found = []

    async def fake_find(playwright, platform):
        found.append(platform)
        return None if len(found) == 1 else (browser, context)

    monkeypatch.setattr(douyin_resolver, "find_live_profile_context", fake_find)

    async with douyin_resolver.open_douyin_client() as client:
        assert isinstance(client, DouYinClient)

    assert len(found) == 2
    assert len(chromium.launch_calls) == 1
    assert context.closed is False


@pytest.mark.asyncio
async def test_open_client_reports_a_busy_profile_without_a_chrome_dump(
    monkeypatch, profile_dir
):
    chromium = _FakeChromium(
        launch_error=RuntimeError(
            "BrowserType.launch_persistent_context: Target page, context or browser "
            "has been closed\nCall log:\n  - <launching> chrome.exe --user-data-dir=..."
        )
    )
    _use_fake_playwright(monkeypatch, chromium)

    async def fake_find(playwright, platform):
        return None

    monkeypatch.setattr(douyin_resolver, "find_live_profile_context", fake_find)

    with pytest.raises(ResolverUnavailable) as excinfo:
        async with douyin_resolver.open_douyin_client():
            pass

    assert excinfo.value.reason == "browser_busy"
    assert "Call log" not in str(excinfo.value)
    assert "占用" in str(excinfo.value)
    assert douyin_resolver.resolver_status_code(excinfo.value) == 409


def test_resolver_status_code_keeps_login_problems_as_503():
    assert douyin_resolver.resolver_status_code(ResolverUnavailable("登录状态不可用")) == 503
    assert (
        douyin_resolver.resolver_status_code(
            ResolverUnavailable("占用", reason="browser_busy")
        )
        == 409
    )


def test_candidate_ports_put_the_tracking_marker_first(tmp_path, monkeypatch):
    marker = tmp_path / "tracking_browser.json"
    marker.write_text(json.dumps({"pid": 1, "port": 9500}), encoding="utf-8")
    monkeypatch.setattr(login_probe, "TRACKING_BROWSER_MARKER", marker)
    monkeypatch.setattr(config, "CDP_DEBUG_PORT", 9222)

    assert login_probe.candidate_ports() == [9500, 9222]

    marker.write_text(json.dumps({"pid": 1, "port": 9222}), encoding="utf-8")
    assert login_probe.candidate_ports() == [9222]


@pytest.mark.asyncio
async def test_find_live_context_skips_a_foreign_browser(monkeypatch):
    foreign = _FakeContext([{"name": "web_session", "value": "x", "domain": ".xiaohongshu.com"}])
    chromium = _FakeChromium()
    chromium.browser_for_cdp = _FakeBrowser([foreign])
    monkeypatch.setattr(login_probe, "candidate_ports", lambda: [9222])
    monkeypatch.setattr(login_probe, "_port_open", lambda port: True)

    assert await login_probe.find_live_profile_context(_FakePlaywright(chromium), "dy") is None
    assert foreign.closed is False


@pytest.mark.asyncio
async def test_find_live_context_returns_the_douyin_browser(monkeypatch):
    own = _FakeContext(DOUYIN_COOKIES)
    browser = _FakeBrowser([own])
    chromium = _FakeChromium()
    chromium.browser_for_cdp = browser
    monkeypatch.setattr(login_probe, "candidate_ports", lambda: [9222])
    monkeypatch.setattr(login_probe, "_port_open", lambda port: True)

    found = await login_probe.find_live_profile_context(_FakePlaywright(chromium), "dy")

    assert found == (browser, own)


@pytest.mark.asyncio
async def test_probe_reads_cookies_from_the_running_browser(monkeypatch, tmp_path):
    profile = tmp_path / "cdp_dy_user_data_dir"
    profile.mkdir()
    context = _FakeContext(DOUYIN_COOKIES)
    browser = _FakeBrowser([context])
    chromium = _FakeChromium()
    monkeypatch.setattr(login_probe, "profile_dir", lambda platform, account_id="": profile)
    monkeypatch.setattr(login_probe, "BrowserLauncher", _FakeLauncher)
    monkeypatch.setattr(
        "playwright.async_api.async_playwright",
        _FakePWFactory(_FakePlaywright(chromium)),
    )

    async def fake_find(playwright, platform):
        return browser, context

    monkeypatch.setattr(login_probe, "find_live_profile_context", fake_find)

    assert await login_probe.probe_login_state("dy") is True
    assert chromium.launch_calls == []


def _client() -> TestClient:
    return TestClient(app)


def test_creator_posts_maps_a_busy_profile_to_409(monkeypatch):
    async def fake_fetch(creator_id, limit, cursor=""):
        raise ResolverUnavailable("抖音登录资料正被另一个浏览器窗口占用", reason="browser_busy")

    monkeypatch.setattr(crawler_router, "fetch_douyin_creator_posts", fake_fetch)
    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)

    response = _client().post(
        "/api/crawler/creator-posts",
        json={"platform": "dy", "creator_id": SEC_UID},
    )

    assert response.status_code == 409
    assert "占用" in response.json()["detail"]
