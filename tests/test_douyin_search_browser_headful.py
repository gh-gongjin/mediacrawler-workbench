# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音取数浏览器必须是「有头 + 窗口在屏幕外」。

headless 启动时抖音直接下发「验证码中间页」（HTTP 200 + 空 body），
用户搜索页连 discover/search 那条请求都不会发出，收藏创作者就报
「没有发出用户搜索请求」。这里把启动参数钉住，避免再被单独改成无头。
"""

import inspect
from contextlib import asynccontextmanager

import pytest

from api.services import douyin_resolver
from media_platform.douyin.exception import DouYinSearchBlocked


class FakeFrame:
    def __init__(self, url: str):
        self.url = url


class FakeCookieContext:
    def __init__(self, cookies):
        self._cookies = dict(cookies)

    async def cookies(self):
        return [{"name": key, "value": value} for key, value in self._cookies.items()]


class FakePage:
    def __init__(self, title: str = "", url: str = "", frames=(), cookies=None):
        self._title = title
        self.url = url
        self.frames = list(frames)
        self.context = FakeCookieContext(cookies) if cookies is not None else None
        self.closed = False

    async def title(self) -> str:
        return self._title

    async def close(self) -> None:
        self.closed = True


class FakeContext:
    def __init__(self, pages=None, cookies=None):
        self.pages = list(pages or [])
        self.init_scripts = []
        self.closed = False
        self.new_pages = 0
        # 默认给一个登录 cookie：绝大多数用例不关心注入，别让它们意外走到那条分支
        self._cookies = {"sessionid": "s"} if cookies is None else dict(cookies)

    async def cookies(self):
        return [{"name": key, "value": value} for key, value in self._cookies.items()]

    async def add_init_script(self, path=None):
        self.init_scripts.append(path)

    async def new_page(self):
        self.new_pages += 1
        page = FakePage()
        self.pages.append(page)
        return page

    async def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, context=None, fail=None):
        self.context = context
        self.fail = fail
        self.calls = []

    async def launch_persistent_context(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail is not None:
            raise self.fail
        return self.context


class FakePlaywright:
    def __init__(self, chromium):
        self.chromium = chromium


def _install(monkeypatch, tmp_path, chromium, live=None):
    @asynccontextmanager
    async def fake_playwright():
        yield FakePlaywright(chromium)

    async def fake_live(_playwright, _platform):
        return live

    monkeypatch.setattr(douyin_resolver, "async_playwright", fake_playwright)
    monkeypatch.setattr(douyin_resolver, "find_live_profile_context", fake_live)
    monkeypatch.setattr(douyin_resolver, "_profile_dir", lambda: tmp_path)
    monkeypatch.setattr(
        douyin_resolver.BrowserLauncher,
        "detect_browser_paths",
        lambda self: ["/opt/chrome"],
    )


@pytest.mark.asyncio
async def test_search_browser_launches_headful_with_offscreen_window(tmp_path, monkeypatch):
    context = FakeContext([FakePage()])
    chromium = FakeChromium(context)
    _install(monkeypatch, tmp_path, chromium)

    async with douyin_resolver.open_douyin_search_browser() as page:
        assert page is context.pages[0]

    launched = chromium.calls[0]
    assert launched["headless"] is False, "无头会被抖音判成自动化，搜索页不发请求"
    assert list(launched["args"]) == list(douyin_resolver._DOUYIN_HEADFUL_ARGS)
    assert "--window-position=-32000,-32000" in launched["args"], "窗口要挪到屏幕外"
    assert launched["user_data_dir"] == str(tmp_path)
    # viewport 模拟只作用于主框架，验证码跨域 iframe 仍按真实 DPI 渲染（570 vs 380），
    # 父/子度量不一致时指针事件停在 <iframe> 元素上、进不了验证页
    assert launched["no_viewport"] is True
    assert "viewport" not in launched
    assert context.init_scripts and context.init_scripts[0].endswith("stealth.min.js")
    assert context.closed is True, "自己起的浏览器退出时要关掉"


@pytest.mark.asyncio
async def test_search_browser_reuses_running_browser_on_its_own_tab(tmp_path, monkeypatch):
    live_context = FakeContext([FakePage()])
    chromium = FakeChromium(FakeContext([FakePage()]))
    _install(monkeypatch, tmp_path, chromium, live=(object(), live_context))

    async with douyin_resolver.open_douyin_search_browser() as page:
        assert live_context.new_pages == 1, "复用别人的浏览器时只开自己的标签页"
        assert page is live_context.pages[1]

    assert chromium.calls == [], "既然有运行中的浏览器就不该再起一个"
    assert live_context.closed is False, "别人的浏览器不许关"


@pytest.mark.asyncio
async def test_search_browser_falls_back_when_profile_is_taken(tmp_path, monkeypatch):
    live_context = FakeContext([FakePage()])
    chromium = FakeChromium(fail=RuntimeError("Target page, context or browser has been closed"))
    seen = {"calls": 0}

    @asynccontextmanager
    async def fake_playwright():
        yield FakePlaywright(chromium)

    async def fake_live(_playwright, _platform):
        seen["calls"] += 1
        return None if seen["calls"] == 1 else (object(), live_context)

    monkeypatch.setattr(douyin_resolver, "async_playwright", fake_playwright)
    monkeypatch.setattr(douyin_resolver, "find_live_profile_context", fake_live)
    monkeypatch.setattr(douyin_resolver, "_profile_dir", lambda: tmp_path)
    monkeypatch.setattr(
        douyin_resolver.BrowserLauncher,
        "detect_browser_paths",
        lambda self: ["/opt/chrome"],
    )

    async with douyin_resolver.open_douyin_search_browser() as page:
        assert page is live_context.pages[1]

    assert len(chromium.calls) == 1
    assert live_context.closed is False


@pytest.mark.asyncio
async def test_search_browser_reports_busy_when_nothing_is_available(tmp_path, monkeypatch):
    chromium = FakeChromium(fail=RuntimeError("Target page, context or browser has been closed"))
    _install(monkeypatch, tmp_path, chromium)

    with pytest.raises(douyin_resolver.ResolverUnavailable) as exc_info:
        async with douyin_resolver.open_douyin_search_browser():
            pass

    assert exc_info.value.reason == "browser_busy"
    assert "占用" in str(exc_info.value)


def test_headful_args_are_defined_once():
    """三条取数路径共用一份参数——分叉过一次，搜索页被单独改成无头。"""
    source = inspect.getsource(douyin_resolver)
    code = "\n".join(line.split("#", 1)[0] for line in source.splitlines())
    # 参数本体只在 human_verify 定义一次，这里只许引用常量
    assert "--window-position=-32000,-32000" not in source
    assert "HEADFUL_OFFSCREEN_ARGS" in source
    assert code.count("headless=False") == 2
    assert "headless=True" not in code
    # 两条路径都不要 viewport 模拟，否则验证码 iframe 收不到真实输入
    assert code.count("no_viewport=True") == 2
    assert "viewport={" not in code


def test_headful_args_live_in_one_place():
    """采集主流程（core.py）也不许再抄一份离屏参数、不许模拟 viewport。"""
    from media_platform.douyin import core as core_module
    from media_platform.douyin import human_verify as human_verify_module

    hv_source = inspect.getsource(human_verify_module)
    assert hv_source.count("--window-position=-32000,-32000") == 1

    core_source = inspect.getsource(core_module)
    assert "--window-position=-32000,-32000" not in core_source
    assert "HEADFUL_OFFSCREEN_ARGS" in core_source
    assert "HEADFUL_VISIBLE_ARGS" in core_source
    launch_body = core_source.split("async def launch_browser(")[1].split(
        "async def launch_browser_with_cdp"
    )[0]
    # 有头分支必须 no_viewport（否则验证码 iframe 收不到真实鼠标），无头分支保留原视口
    assert '{"no_viewport": True}' in launch_body


@pytest.mark.asyncio
async def test_stall_message_names_the_captcha_page(monkeypatch):
    async def fake_capture(_page, _keyword, timeout=25.0):
        return None

    monkeypatch.setattr(douyin_resolver, "_capture_user_search_payload", fake_capture)

    with pytest.raises(DouYinSearchBlocked) as exc_info:
        await douyin_resolver.search_users_by_page(FakePage("验证码中间页"), "央视新闻")

    text = str(exc_info.value)
    assert "没有发出用户搜索请求" in text
    assert "验证码中间页" in text


@pytest.mark.asyncio
async def test_stall_message_names_the_rendered_page_title(monkeypatch):
    async def fake_capture(_page, _keyword, timeout=25.0):
        return None

    monkeypatch.setattr(douyin_resolver, "_capture_user_search_payload", fake_capture)

    with pytest.raises(DouYinSearchBlocked) as exc_info:
        await douyin_resolver.search_users_by_page(
            FakePage("发现更多精彩视频 - 抖音搜索"), "央视新闻"
        )

    assert "发现更多精彩视频 - 抖音搜索" in str(exc_info.value)


@pytest.mark.asyncio
async def test_stall_message_reports_the_verify_frame(monkeypatch):
    """标题正常、页面也渲染了，但挂着 rc-verifycenter —— 要说「无感验证/频控」。"""
    async def fake_capture(_page, _keyword, timeout=25.0):
        return None

    monkeypatch.setattr(douyin_resolver, "_capture_user_search_payload", fake_capture)
    page = FakePage(
        "发现更多精彩视频 - 抖音搜索",
        url="https://www.douyin.com/search/%E7%86%8Asir?type=user",
        frames=[
            FakeFrame("https://www.douyin.com/"),
            FakeFrame(
                "https://www.douyin.com/obj/rc-verifycenter/rmc-nocaptcha/1.0.0.52/index.html"
            ),
        ],
    )

    with pytest.raises(DouYinSearchBlocked) as exc_info:
        await douyin_resolver.search_users_by_page(page, "熊sir")

    text = str(exc_info.value)
    assert "无感验证" in text
    assert "频控" in text
    assert "rc-verifycenter" in text


@pytest.mark.asyncio
async def test_stall_message_flags_an_expired_login(monkeypatch):
    """sid_guard 已过期时，把「重新扫码」写成第一建议。"""
    async def fake_capture(_page, _keyword, timeout=25.0):
        return None

    monkeypatch.setattr(douyin_resolver, "_capture_user_search_payload", fake_capture)
    page = FakePage(
        "发现更多精彩视频 - 抖音搜索",
        url="https://www.douyin.com/search/%E7%86%8Asir?type=user",
        frames=[
            FakeFrame(
                "https://www.douyin.com/obj/rc-verifycenter/rmc-nocaptcha/1.0.0.52/index.html"
            )
        ],
        cookies={
            "sessionid": "s",
            "sid_guard": "hash|1700000000|60|Sat, 01-Jan-2000",
        },
    )

    with pytest.raises(DouYinSearchBlocked) as exc_info:
        await douyin_resolver.search_users_by_page(page, "熊sir")

    text = str(exc_info.value)
    assert "sid_guard" in text
    assert "有效期" in text
    assert "重新扫码" in text


@pytest.mark.asyncio
async def test_stall_message_does_not_blame_login_without_expiry(monkeypatch):
    """凭证没过期就别乱指；「有效期」这句不许出现。"""
    async def fake_capture(_page, _keyword, timeout=25.0):
        return None

    monkeypatch.setattr(douyin_resolver, "_capture_user_search_payload", fake_capture)
    page = FakePage(
        "发现更多精彩视频 - 抖音搜索",
        url="https://www.douyin.com/search/%E7%86%8Asir?type=user",
        frames=[
            FakeFrame(
                "https://www.douyin.com/obj/rc-verifycenter/rmc-nocaptcha/1.0.0.52/index.html"
            )
        ],
        cookies={"sessionid": "s", "sid_guard": "hash|4102444800|5184000|Thu, 01-Jan-2100"},
    )

    with pytest.raises(DouYinSearchBlocked) as exc_info:
        await douyin_resolver.search_users_by_page(page, "熊sir")

    assert "有效期" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_stall_message_reports_a_redirect(monkeypatch):
    async def fake_capture(_page, _keyword, timeout=25.0):
        return None

    monkeypatch.setattr(douyin_resolver, "_capture_user_search_payload", fake_capture)
    page = FakePage("抖音", url="https://www.douyin.com/")

    with pytest.raises(DouYinSearchBlocked) as exc_info:
        await douyin_resolver.search_users_by_page(page, "熊sir")

    assert "重定向" in str(exc_info.value)
    assert "/" in str(exc_info.value)


def _recorder(monkeypatch, account_id="9e7f157f"):
    seen = []

    async def fake_inject(target, platform, account_id=None):
        seen.append((target, platform, account_id))

    monkeypatch.setattr(douyin_resolver, "inject_configured_cookies", fake_inject)
    monkeypatch.setattr(douyin_resolver, "default_account_id", lambda _p: account_id)
    return seen


@pytest.mark.asyncio
async def test_search_browser_injects_login_cookies_when_profile_has_none(
    tmp_path, monkeypatch
):
    """profile 的 Cookies 库是空的、凭证只在 platform_auth 里时，搜索页也要补。"""
    context = FakeContext([FakePage()], cookies={})
    _install(monkeypatch, tmp_path, FakeChromium(context))
    seen = _recorder(monkeypatch)

    async with douyin_resolver.open_douyin_search_browser():
        pass

    assert [item[1:] for item in seen] == [("dy", "9e7f157f")], "搜索路径必须补登录 cookie"
    assert seen[0][0] is context


@pytest.mark.asyncio
async def test_search_browser_skips_injection_when_login_cookie_exists(
    tmp_path, monkeypatch
):
    """profile 里已经有登录 cookie 就别重复注入（会覆盖用户当下的登录态）。"""
    context = FakeContext([FakePage()], cookies={"sid_guard": "hash|4102444800|5184000|x"})
    _install(monkeypatch, tmp_path, FakeChromium(context))
    seen = _recorder(monkeypatch)

    async with douyin_resolver.open_douyin_search_browser():
        pass

    assert seen == []


@pytest.mark.asyncio
async def test_search_browser_survives_a_failed_cookie_injection(tmp_path, monkeypatch):
    """注入失败不该让取数整个挂掉，后面 `_login_cookies()` 会给出可照做的提示。"""
    context = FakeContext([FakePage()], cookies={})
    _install(monkeypatch, tmp_path, FakeChromium(context))

    async def boom(*_args, **_kwargs):
        raise RuntimeError("platform_auth 读不出来")

    monkeypatch.setattr(douyin_resolver, "inject_configured_cookies", boom)

    async with douyin_resolver.open_douyin_search_browser() as page:
        assert page is context.pages[0]


def test_both_fetch_paths_share_the_cookie_helper():
    """接口路径与搜索路径必须调同一个函数 —— 只补一条就是今天这个 bug。"""
    for name in ("open_douyin_client", "open_douyin_search_browser"):
        source = inspect.getsource(getattr(douyin_resolver, name))
        assert "_ensure_login_cookies(" in source, f"{name} 没走共用的补 cookie 逻辑"


def test_cookie_injection_is_written_once():
    """模块里只允许一处 `inject_configured_cookies(` 调用，避免再出现改一份漏一份。"""
    source = inspect.getsource(douyin_resolver)
    assert source.count("inject_configured_cookies(") == 1


def _recorder(monkeypatch, account_id="9e7f157f"):
    seen = []

    async def fake_inject(target, platform, account_id=None):
        seen.append((target, platform, account_id))

    monkeypatch.setattr(douyin_resolver, "inject_configured_cookies", fake_inject)
    monkeypatch.setattr(douyin_resolver, "default_account_id", lambda _p: account_id)
    return seen


@pytest.mark.asyncio
async def test_search_browser_injects_login_cookies_when_profile_has_none(
    tmp_path, monkeypatch
):
    """profile 的 Cookies 库是空的、凭证只在 platform_auth 里时，搜索页也要补。"""
    context = FakeContext([FakePage()], cookies={})
    _install(monkeypatch, tmp_path, FakeChromium(context))
    seen = _recorder(monkeypatch)

    async with douyin_resolver.open_douyin_search_browser():
        pass

    assert [item[1:] for item in seen] == [("dy", "9e7f157f")], "搜索路径必须补登录 cookie"
    assert seen[0][0] is context


@pytest.mark.asyncio
async def test_search_browser_skips_injection_when_login_cookie_exists(
    tmp_path, monkeypatch
):
    """profile 里已经有登录 cookie 就别重复注入（会覆盖用户当下的登录态）。"""
    context = FakeContext([FakePage()], cookies={"sid_guard": "hash|4102444800|5184000|x"})
    _install(monkeypatch, tmp_path, FakeChromium(context))
    seen = _recorder(monkeypatch)

    async with douyin_resolver.open_douyin_search_browser():
        pass

    assert seen == []


@pytest.mark.asyncio
async def test_search_browser_survives_a_failed_cookie_injection(tmp_path, monkeypatch):
    """注入失败不该让取数整个挂掉，后面 `_login_cookies()` 会给出可照做的提示。"""
    context = FakeContext([FakePage()], cookies={})
    _install(monkeypatch, tmp_path, FakeChromium(context))

    async def boom(*_args, **_kwargs):
        raise RuntimeError("platform_auth 读不出来")

    monkeypatch.setattr(douyin_resolver, "inject_configured_cookies", boom)

    async with douyin_resolver.open_douyin_search_browser() as page:
        assert page is context.pages[0]


def test_both_fetch_paths_share_the_cookie_helper():
    """接口路径与搜索路径必须调同一个函数 —— 只补一条就是今天这个 bug。"""
    for name in ("open_douyin_client", "open_douyin_search_browser"):
        source = inspect.getsource(getattr(douyin_resolver, name))
        assert "_ensure_login_cookies(" in source, f"{name} 没走共用的补 cookie 逻辑"


def test_cookie_injection_is_written_once():
    """模块里只允许一处 `inject_configured_cookies(` 调用，避免再出现改一份漏一份。"""
    source = inspect.getsource(douyin_resolver)
    assert source.count("inject_configured_cookies(") == 1
