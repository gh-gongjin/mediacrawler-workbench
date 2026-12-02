# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# 声明：本代码仅供学习和研究目的使用，详见项目根目录 LICENSE。

"""浏览器窗口：登录页要开在承载登录态的那个浏览器里，取流完不能留空窗口。"""

import asyncio
import contextlib

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import link_download as link_router
from api.services import link_download


class _FakePage:
    def __init__(self, url="about:blank", goto_error=None):
        self.url = url
        self.goto_error = goto_error
        self.goto_calls = []
        self.closed = False

    async def goto(self, target, **kwargs):
        self.goto_calls.append((target, kwargs))
        if self.goto_error is not None:
            raise self.goto_error
        self.url = target

    async def close(self):
        self.closed = True
        self.url = "about:blank"


class _FakeContext:
    def __init__(self, pages, cookies=None):
        self.pages = list(pages)
        self._cookies = cookies or []
        self.closed = False

    async def new_page(self):
        page = _FakePage()
        self.pages.append(page)
        return page

    async def cookies(self):
        return self._cookies

    async def close(self):
        self.closed = True


def make_sniffer(pages, *, owns_context=True, idle=None):
    sniffer = link_download.LinkSniffer()
    sniffer._owns_context = owns_context
    sniffer._idle_task = idle
    context = _FakeContext(pages)

    async def ensure_context():
        return context

    sniffer.ensure_context = ensure_context
    return sniffer, context


@pytest.mark.asyncio
async def test_login_page_reuses_the_blank_tab_and_keeps_the_window():
    async def sleeper():
        await asyncio.sleep(30)

    idle = asyncio.create_task(sleeper())
    await asyncio.sleep(0)
    blank = _FakePage()
    sniffer, context = make_sniffer([blank], idle=idle)

    result = await sniffer.open_login_page("https://v.youku.com/v_show?id=1")
    await asyncio.sleep(0)

    assert result["url"] == "https://v.youku.com/v_show?id=1"
    assert result["status"] == "ok"
    assert result["reused_crawler_browser"] is False
    assert context.pages == [blank]  # 复用已有空白页，不再多开一个
    assert blank.goto_calls[0][0] == "https://v.youku.com/v_show?id=1"
    # 扫码要时间，空闲关闭必须取消掉
    assert idle.cancelled()
    assert sniffer._idle_task is None


@pytest.mark.asyncio
async def test_login_page_opens_new_tab_when_none_is_blank():
    playing = _FakePage(url="https://www.youku.com/")
    sniffer, context = make_sniffer([playing])

    await sniffer.open_login_page("https://v.youku.com/v_show?id=2")

    assert len(context.pages) == 2
    assert context.pages[1].goto_calls[0][0] == "https://v.youku.com/v_show?id=2"


@pytest.mark.asyncio
async def test_login_page_accepts_bare_host_and_ignores_junk():
    bare = _FakePage()
    sniffer, _ = make_sniffer([bare])
    await sniffer.open_login_page("www.youku.com")
    assert bare.url == "https://www.youku.com"

    junk = _FakePage()
    sniffer, _ = make_sniffer([junk])
    await sniffer.open_login_page("javascript:alert(1)")
    assert junk.goto_calls == []
    assert junk.url == "about:blank"


@pytest.mark.asyncio
async def test_login_page_reports_a_failed_navigation_instead_of_a_blank_window():
    """导航失败不能回 ok：否则用户面对 about:blank 窗口扫码，还以为关不掉。"""
    broken = _FakePage(goto_error=RuntimeError("page crashed"))
    sniffer, _ = make_sniffer([broken], owns_context=False)

    with pytest.raises(link_download.LinkSniffError):
        await sniffer.open_login_page("https://v.youku.com/v_show?id=3")
    assert broken.closed is True, "失败要把空白页关掉，不能留在窗口里"


@pytest.mark.asyncio
async def test_login_page_closes_its_own_browser_when_navigation_fails():
    """自己起的登录窗口打不开页面时，整个窗口要收掉，别留个空框。"""
    broken = _FakePage(goto_error=RuntimeError("net::ERR_PROXY_CONNECTION_FAILED"))
    sniffer = link_download.LinkSniffer()
    sniffer._owns_context = True
    context = _FakeContext([broken])

    async def ensure_context():
        sniffer._context = context
        return context

    sniffer.ensure_context = ensure_context

    with pytest.raises(link_download.LinkSniffError):
        await sniffer.open_login_page("https://y.qq.com/")
    assert context.closed is True, "自启的登录窗口留不得"
    assert sniffer._context is None


@pytest.mark.asyncio
async def test_manager_open_browser_forwards_to_sniffer(monkeypatch):
    manager = link_download.LinkDownloadManager()
    seen = {}

    async def spy(url):
        seen["url"] = url
        return {"status": "ok", "url": url, "reused_crawler_browser": False}

    monkeypatch.setattr(manager._sniffer, "open_login_page", spy)
    result = await manager.open_browser("https://v.youku.com/x")

    assert seen["url"] == "https://v.youku.com/x"
    assert result["url"] == "https://v.youku.com/x"


def test_endpoint_accepts_optional_url(monkeypatch):
    calls = []
    manager = link_download.LinkDownloadManager()

    async def spy(url=""):
        calls.append(url)
        return {"status": "ok", "url": url, "reused_crawler_browser": False}

    monkeypatch.setattr(manager._sniffer, "open_login_page", spy)
    monkeypatch.setattr(link_router, "link_download_manager", manager)
    client = TestClient(app)

    assert client.post("/api/download/browser", json={"url": "https://a.example"}).status_code == 200
    assert client.post("/api/download/browser").status_code == 200
    assert client.post("/api/download/browser", json=None).status_code == 200
    assert calls == ["https://a.example", "", ""]


@pytest.mark.asyncio
async def test_youku_context_switches_off_a_login_less_attached_browser():
    """附着到没有优酷登录态的采集浏览器时，优酷解析必须切回专用登录 profile"""
    sniffer = link_download.LinkSniffer()
    attached = _FakeContext([], cookies=[{"name": "cna", "domain": ".mmstat.com"}])
    dedicated = _FakeContext(
        [], cookies=[{"name": "P_sck", "domain": ".youku.com"}]
    )
    sniffer._context = attached
    sniffer._owns_context = False
    switch_calls = []

    async def fake_ensure(prefer_dedicated=False):
        switch_calls.append(prefer_dedicated)
        if prefer_dedicated:
            sniffer._context = dedicated
            sniffer._owns_context = True
        return sniffer._context

    async def fake_close():
        sniffer._context = None

    sniffer.ensure_context = fake_ensure
    sniffer.close = fake_close

    context = await sniffer.ensure_youku_context()

    assert context is dedicated
    assert switch_calls == [False, True]  # 先看附着浏览器，没有登录态才切


@pytest.mark.asyncio
async def test_youku_context_keeps_an_attached_browser_that_has_login():
    sniffer = link_download.LinkSniffer()
    attached = _FakeContext(
        [], cookies=[{"name": "P_sck", "domain": ".youku.com"}]
    )
    sniffer._context = attached
    sniffer._owns_context = False
    closed = []

    async def fake_ensure(prefer_dedicated=False):
        return attached

    async def fake_close():
        closed.append(True)

    sniffer.ensure_context = fake_ensure
    sniffer.close = fake_close

    context = await sniffer.ensure_youku_context()

    assert context is attached
    assert closed == []  # 采集浏览器里有登录态就不必切


@pytest.mark.asyncio
async def test_youku_context_ignores_guest_cookies_on_attached_browser():
    """__puus / P_gck / disrd 游客态也会下发，不能当成登录态。"""
    sniffer = link_download.LinkSniffer()
    attached = _FakeContext(
        [],
        cookies=[
            {"name": "__puus", "domain": ".youku.com"},
            {"name": "P_gck", "domain": ".youku.com"},
            {"name": "disrd", "domain": ".youku.com"},
        ],
    )
    dedicated = _FakeContext(
        [], cookies=[{"name": "P_sck", "domain": ".youku.com"}]
    )
    sniffer._context = attached
    sniffer._owns_context = False
    switch_calls = []

    async def fake_ensure(prefer_dedicated=False):
        switch_calls.append(prefer_dedicated)
        if prefer_dedicated:
            sniffer._context = dedicated
            sniffer._owns_context = True
        return sniffer._context

    async def fake_close():
        sniffer._context = None

    sniffer.ensure_context = fake_ensure
    sniffer.close = fake_close

    context = await sniffer.ensure_youku_context()

    assert context is dedicated
    assert switch_calls == [False, True]


class _AudioPage(_FakePage):
    """取流用的最小页面桩。

    只要各步骤都不抛异常，`capture_audio` 就能一路走到收尾；用
    `cancelled=lambda: True` 让抓取循环第一轮就退出，测试不必等 18 秒。
    """

    def __init__(self, url="about:blank"):
        super().__init__(url)
        self.events = []

    def on(self, event, handler):
        self.events.append(event)

    def locator(self, _selector):
        raise RuntimeError("没有可点的播放按钮")  # _click_first 会自己吞掉

    async def wait_for_timeout(self, _ms):
        return None

    async def evaluate(self, _script, *_args, **_kwargs):
        return {"duration": 0, "text": "", "title": "", "image": ""}


class _AudioContext(_FakeContext):
    def __init__(self, pages):
        super().__init__(pages)
        self.closed = False
        self.listeners = {}

    async def new_page(self):
        page = _AudioPage()
        self.pages.append(page)
        return page

    def on(self, event, handler):
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event, handler):
        self.listeners[event].remove(handler)

    async def close(self):
        self.closed = True


def make_audio_sniffer(pages, *, owns_context=True):
    sniffer = link_download.LinkSniffer()
    sniffer._owns_context = owns_context
    context = _AudioContext(pages)

    async def ensure_qq_context():
        # 真实实现会把 context 记在 _context 上，close() 靠它关窗口，这里要照做
        sniffer._context = context
        return context

    sniffer.ensure_qq_context = ensure_qq_context
    return sniffer, context


@pytest.mark.asyncio
async def test_capture_audio_closes_its_own_browser_instead_of_leaving_the_window():
    """取流完临时启动的浏览器要关掉，否则窗口里剩一个 about:blank。"""
    blank = _AudioPage()
    sniffer, context = make_audio_sniffer([blank], owns_context=True)

    await sniffer.capture_audio(
        "https://y.qq.com/n/ryqq/songDetail/abc", cancelled=lambda: True
    )

    assert blank.goto_calls[0][0] == "https://y.qq.com/n/ryqq/songDetail/abc"
    assert context.pages == [blank], "自己启动的浏览器要复用自带空白页，别再多开一个标签"
    assert context.closed is True, "取流完要关掉临时浏览器，不能留 about:blank 窗口"
    assert sniffer._idle_task is None, "自启场景是直接关，不是排空闲计时"
    assert sniffer._context is None


@pytest.mark.asyncio
async def test_capture_audio_keeps_the_crawler_browser_the_user_is_using():
    """附着到整理浏览器时不能关人家的窗口，也不抢人家的空白标签。"""
    playing = _AudioPage(url="https://y.qq.com/")
    sniffer, context = make_audio_sniffer([playing], owns_context=False)

    await sniffer.capture_audio(
        "https://y.qq.com/n/ryqq/songDetail/abc", cancelled=lambda: True
    )

    assert context.closed is False, "用户正在用的整理浏览器不能关"
    assert len(context.pages) == 2, "附着时另开一页，不动用户自己的标签"
    assert sniffer._idle_task is not None, "附着场景按空闲计时收尾"

    sniffer._idle_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await sniffer._idle_task


def test_capture_page_never_takes_the_blank_tab_of_the_crawler_browser():
    blank = _AudioPage()
    sniffer, context = make_audio_sniffer([blank], owns_context=False)

    assert sniffer._capture_page(context) is None


def test_capture_page_reuses_the_blank_tab_of_its_own_browser():
    blank = _AudioPage()
    sniffer, context = make_audio_sniffer([blank], owns_context=True)

    assert sniffer._capture_page(context) is blank
