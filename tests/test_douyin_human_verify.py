# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音人机验证交接：检测 -> 显示窗口 -> 原地等待 -> 重试请求。

账号已登录时被要求过滑块，重新扫码没用；窗口藏在屏幕外则永远没人能过验证。
这些用例锁住三件事：识别验证页、把窗口挪回屏幕并等用户完成、无头模式下把
原因交回上层改用有头重跑。
"""

from types import SimpleNamespace
from importlib import import_module
import time

import pytest

import media_platform.douyin.client as client_module
import media_platform.douyin.human_verify as hv
from api.services.crawler_manager import CrawlerManager
from media_platform.douyin.client import DouYinClient
from media_platform.douyin.exception import (
    DouYinHumanVerificationRequired,
    DouYinSearchBlocked,
)


class FakeFrame:
    def __init__(self, url: str = ""):
        self.url = url


class FakePage:
    """按调用顺序吐标记 / 响应体；取数脚本与 DOM 探测分开记录。"""

    def __init__(self, markers=None, bodies=None, frames=None, headless=False):
        self._markers = list(markers or [])
        self._bodies = list(bodies or [])
        self.frames = list(frames or [])
        self.user_agent = (
            "Mozilla/5.0 (Windows NT 10.0) HeadlessChrome/131.0.0.0 Safari/537.36"
            if headless
            else "Mozilla/5.0 (Windows NT 10.0) Chrome/131.0.0.0 Safari/537.36"
        )
        self.fetch_calls = 0
        self.closed = False

    def is_closed(self):
        return self.closed

    async def bring_to_front(self):
        self.brought_to_front = True

    async def evaluate(self, script, *args):
        if "navigator.userAgent" in str(script):
            return self.user_agent
        if args:
            self.fetch_calls += 1
            return {"status": 200, "body": self._bodies.pop(0)}
        return self._markers.pop(0) if self._markers else ""


class FakeCdpSession:
    def __init__(self):
        self.calls = []
        self.detached = False

    async def send(self, method, params=None):
        self.calls.append((method, params))
        if method == "Browser.getWindowForTarget":
            return {"windowId": 7, "bounds": {"windowState": "normal"}}
        return {}

    async def detach(self):
        self.detached = True


class FakeContext:
    def __init__(self):
        self.session = FakeCdpSession()

    async def new_cdp_session(self, page):
        return self.session


def _client(page, headless=False):
    return DouYinClient(
        headers={"User-Agent": "ua", "Cookie": "a=1", "Origin": "https://www.douyin.com/"},
        playwright_page=page,
        cookie_dict={},
        headless=headless,
    )


@pytest.mark.asyncio
async def test_detect_verification_by_title_or_frame():
    titled = FakePage(markers=["title"])
    assert await hv.detect_human_verification(titled) == "title"

    framed = FakePage(markers=[""], frames=[FakeFrame("https://verify.douyin.com/rc-verifycenter/x")])
    assert await hv.detect_human_verification(framed) == "frame"

    # 无感验证框架是搜索页常驻的静默框架，不弹滑块，不能当成验证页
    nocaptcha = FakePage(
        markers=[""],
        frames=[FakeFrame("https://lf-rc1.example/obj/rc-verifycenter/rmc-nocaptcha/1.0/index.html")],
    )
    assert await hv.detect_human_verification(nocaptcha) == ""

    clean = FakePage(markers=[""])
    assert await hv.detect_human_verification(clean) == ""


@pytest.mark.asyncio
async def test_reveal_window_maximizes_and_focuses():
    # 最大化保证窗口落在工作区内：CDP 的绝对尺寸会被 DPI 放大到屏幕外，
    # 屏幕外的真实鼠标输入会被丢弃（验证码看得见却拖不动）。
    page = FakePage()
    page.context = FakeContext()

    assert await hv.reveal_window(page) is True

    methods = [call[0] for call in page.context.session.calls]
    assert "Browser.setWindowBounds" in methods
    assert getattr(page, "brought_to_front", False) is True
    bounds = [call[1] for call in page.context.session.calls if call[0] == "Browser.setWindowBounds"]
    assert bounds and bounds[-1]["bounds"] == {"windowState": "maximized"}


class _NoMaximizeSession(FakeCdpSession):
    async def send(self, method, params=None):
        if (params or {}).get("bounds", {}).get("windowState") == "maximized":
            raise RuntimeError("该窗口管理器不支持最大化")
        return await super().send(method, params)


@pytest.mark.asyncio
async def test_reveal_window_falls_back_to_bounds_when_maximize_unsupported():
    page = FakePage()
    page.context = FakeContext()
    page.context.session = _NoMaximizeSession()

    assert await hv.reveal_window(page) is True

    bounds = [call[1] for call in page.context.session.calls if call[0] == "Browser.setWindowBounds"]
    assert bounds and bounds[-1]["bounds"] == hv.REVEAL_BOUNDS


@pytest.mark.asyncio
async def test_park_window_sends_it_back_offscreen():
    page = FakePage()
    page.context = FakeContext()

    assert await hv.park_window(page) is True

    sent = [
        call[1] for call in page.context.session.calls if call[0] == "Browser.setWindowBounds"
    ]
    assert sent and sent[-1]["bounds"] == hv.PARK_BOUNDS


@pytest.mark.asyncio
async def test_wait_returns_true_once_user_finishes_slider(monkeypatch):
    # 先看到验证，轮询一次后验证消失 -> 认为用户已通过
    page = FakePage(markers=["title", "title", ""])
    shown = []
    parked = []

    async def fake_reveal(_page):
        shown.append(_page)
        return True

    async def fake_park(_page):
        parked.append(_page)
        return True

    monkeypatch.setattr(hv, "reveal_window", fake_reveal)
    monkeypatch.setattr(hv, "park_window", fake_park)
    monkeypatch.setattr(hv, "POLL_INTERVAL_SECONDS", 0)

    assert await hv.wait_for_human_verification(page) is True
    assert shown == [page]
    # 验证结束后窗口收回屏幕外，别一直挡着桌面
    assert parked == [page]


@pytest.mark.asyncio
async def test_wait_times_out_without_reloading(monkeypatch):
    page = FakePage(markers=["dom"] * 50)

    async def fake_reveal(_page):
        return True

    monkeypatch.setattr(hv, "reveal_window", fake_reveal)
    monkeypatch.setattr(hv, "POLL_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(hv, "wait_seconds", lambda: 0.05)

    assert await hv.wait_for_human_verification(page) is False
    # 等待期间只做探测，不重新导航页面
    assert page.fetch_calls == 0


@pytest.mark.asyncio
async def test_client_retries_page_fetch_after_verification_passes(monkeypatch):
    page = FakePage(
        markers=["dom", ""],
        bodies=[
            "<html>验证码中间页</html>",
            '{"status_code": 0, "aweme_list": []}',
        ],
    )
    client = _client(page, headless=False)
    waited = []

    async def fake_wait(_page):
        waited.append(_page)
        return True

    monkeypatch.setattr(client_module, "wait_for_human_verification", fake_wait)

    payload = await client._get_via_page("/aweme/v1/web/aweme/post/", {"sec_user_id": "x"})

    assert payload == {"status_code": 0, "aweme_list": []}
    assert waited == [page]
    assert page.fetch_calls == 2


@pytest.mark.asyncio
async def test_headless_client_raises_instead_of_waiting_forever():
    page = FakePage(markers=["dom"], bodies=["<html>验证码中间页</html>"])
    client = _client(page, headless=True)

    with pytest.raises(DouYinHumanVerificationRequired) as error:
        await client._get_via_page("/aweme/v1/web/aweme/post/", {"sec_user_id": "x"})

    # 文案要把人引向「弹出窗口」，而不是重新扫码
    assert "人机验证" in str(error.value)
    assert "有头模式" in str(error.value)
    assert "扫码" not in str(error.value)
    assert page.fetch_calls == 1


@pytest.mark.asyncio
async def test_browser_is_headless_reads_real_user_agent():
    # 复用到后台无头实例时，调用方手里的 headless=False 是假的，只能问浏览器自己
    assert await hv.browser_is_headless(FakePage(headless=True)) is True
    assert await hv.browser_is_headless(FakePage(headless=False)) is False


@pytest.mark.asyncio
async def test_wait_refuses_to_park_on_headless_browser(monkeypatch):
    page = FakePage(markers=["dom"], headless=True)
    shown = []

    async def fake_reveal(_page):
        shown.append(_page)
        return True

    monkeypatch.setattr(hv, "reveal_window", fake_reveal)

    # 无头窗口显示不出来也拖不动：立刻交回上层降级有头，不许盲等满 5 分钟
    assert await hv.wait_for_human_verification(page) is False
    assert shown == []


@pytest.mark.asyncio
async def test_client_raises_when_reused_browser_is_headless():
    page = FakePage(markers=["dom"], bodies=["<html>验证码中间页</html>"], headless=True)
    client = _client(page, headless=False)

    with pytest.raises(DouYinHumanVerificationRequired) as error:
        await client._get_via_page("/aweme/v1/web/aweme/post/", {"sec_user_id": "x"})

    assert "有头模式" in str(error.value)
    assert page.fetch_calls == 1


@pytest.mark.asyncio
async def test_plain_empty_body_does_not_trigger_verification_handoff(monkeypatch):
    page = FakePage(markers=[""], bodies=[""])
    client = _client(page, headless=False)

    async def must_not_wait(_page):
        raise AssertionError("没有检测到验证时不该进入人工等待")

    monkeypatch.setattr(client_module, "wait_for_human_verification", must_not_wait)

    assert await client._get_via_page("/aweme/v1/web/aweme/post/", {}) is None
    assert page.fetch_calls == 1


def _manager(monkeypatch):
    manager = CrawlerManager("dy")
    captured = {}
    manager._progress = {
        "run_id": "run-human",
        "platform": "dy",
        "counts": {"contents": 0, "comments": 0},
    }
    monkeypatch.setattr(manager, "_read_progress", lambda: None)
    monkeypatch.setattr(manager, "_write_progress", lambda data: captured.update(data))
    return manager, captured


@pytest.mark.asyncio
async def test_douyin_auto_sync_runs_headed_offscreen(monkeypatch):
    # 抖音对无头一律下发验证码中间页：知识库同步/自动跟踪这种后台任务直接有头离屏
    manager = CrawlerManager("dy")
    logs = []

    async def fake_push(entry):
        logs.append(entry)

    manager._push_log = fake_push
    config = SimpleNamespace(
        platform=SimpleNamespace(value="dy"),
        origin="auto",
        cookies="sessionid=1",
        headless="auto",
    )

    assert await manager._resolve_headless(config, login_source="platform_config") is False
    assert any("有头模式" in str(entry) for entry in logs)


@pytest.mark.asyncio
async def test_manual_douyin_crawl_also_runs_headed_offscreen(monkeypatch):
    # 手动整理与自动追更一致：不再先跑一遍注定被拦的无头、再改有头重跑
    manager = CrawlerManager("dy")

    async def fake_push(entry):
        return None

    manager._push_log = fake_push
    config = SimpleNamespace(
        platform=SimpleNamespace(value="dy"),
        origin="manual",
        cookies="sessionid=1",
        headless="auto",
    )

    assert await manager._resolve_headless(config, login_source="platform_config") is False


@pytest.mark.asyncio
async def test_manual_douyin_crawl_keeps_explicit_headless(monkeypatch):
    # 用户明确选「无头」时不覆盖他的选择
    manager = CrawlerManager("dy")

    async def fake_push(entry):
        return None

    manager._push_log = fake_push
    config = SimpleNamespace(
        platform=SimpleNamespace(value="dy"),
        origin="manual",
        cookies="sessionid=1",
        headless="headless",
    )

    assert await manager._resolve_headless(config, login_source="platform_config") is True


def test_human_verification_triggers_headless_rerun(monkeypatch):
    manager, _ = _manager(monkeypatch)
    manager._last_headless = True
    manager.current_config = SimpleNamespace(headless="auto")

    assert manager._should_fallback_headed("human_verification") is True

    manager._headless_fallback_used = True
    assert manager._should_fallback_headed("human_verification") is False


def test_explicit_headless_choice_is_not_overridden(monkeypatch):
    # 用户明确选了「无头」，就不该偷偷弹出窗口；只提示原因
    manager, _ = _manager(monkeypatch)
    manager._last_headless = True
    manager.current_config = SimpleNamespace(headless="headless")

    assert manager._should_fallback_headed("human_verification") is False


def test_record_exit_keeps_human_verification_reason(monkeypatch):
    manager = CrawlerManager("dy")
    monkeypatch.setattr(
        manager,
        "_read_progress",
        lambda: {"stop_reason": "human_verification", "counts": {}},
    )
    written = []
    monkeypatch.setattr(
        manager, "_set_progress_reason", lambda *args, **kwargs: written.append(args)
    )

    manager._record_exit(1)

    assert written == []


def test_finalize_keeps_human_verification_reason(monkeypatch):
    monkeypatch.setattr("api.services.run_history.record_run", lambda data: None)
    manager, captured = _manager(monkeypatch)
    manager._progress["stop_reason"] = "human_verification"
    manager._progress["stop_detail"] = "抖音要求人机验证（滑块）"
    manager._last_headless = False

    manager._finalize_progress()

    assert captured["stop_reason"] == "human_verification"
    assert "人机验证" in captured["stop_detail"]


def test_human_verify_notification_is_emitted_once(monkeypatch):
    manager, _ = _manager(monkeypatch)
    emitted = []
    notifications_module = import_module("api.services.notifications")
    monkeypatch.setattr(
        notifications_module, "emit", lambda **kwargs: emitted.append(kwargs)
    )

    line = "[DouYinHumanVerify] 抖音要求人机验证：请在刚弹出的浏览器窗口里拖动滑块完成验证"
    manager._note_human_verification(line)
    manager._note_human_verification(line)

    assert len(emitted) == 1
    assert emitted[0]["type"] == "crawl.human_verify"
    assert emitted[0]["toast"] is True
    assert emitted[0]["dedupe_key"] == "crawl:dy:run-human:human_verify"


# 知识库「昵称搜索」走的是另一条浏览器路径（douyin_resolver.open_douyin_search_browser），
# 窗口同样藏在屏幕外；停在验证码中间页时必须把窗口交给人，验证通过后再重发搜索。

_USER_SEARCH_PAYLOAD = {
    "data": [{"user_list": [{"user_info": {"sec_uid": "sec-1", "nickname": "姜胡说"}}]}]
}


@pytest.mark.asyncio
async def test_search_hands_visible_captcha_to_human_and_retries(monkeypatch):
    resolver = import_module("api.services.douyin_resolver")
    captures = []

    async def fake_capture(_page, keyword, timeout=25.0):
        captures.append(keyword)
        return None if len(captures) == 1 else _USER_SEARCH_PAYLOAD

    waited = []

    async def fake_detect(_page):
        return "title"

    async def fake_wait(page):
        waited.append(page)
        return True

    monkeypatch.setattr(resolver, "_capture_user_search_payload", fake_capture)
    monkeypatch.setattr(resolver, "detect_human_verification", fake_detect)
    monkeypatch.setattr(resolver, "wait_for_human_verification", fake_wait)

    candidates = await resolver.search_users_by_page(object(), "姜胡说")

    assert [item["sec_uid"] for item in candidates] == ["sec-1"]
    assert captures == ["姜胡说", "姜胡说"]
    assert len(waited) == 1


@pytest.mark.asyncio
async def test_search_captcha_wait_failure_says_slider_not_rescan(monkeypatch):
    resolver = import_module("api.services.douyin_resolver")
    calls = []

    async def fake_capture(_page, keyword, timeout=25.0):
        calls.append(keyword)
        return None

    async def fake_detect(_page):
        return "dom"

    async def fake_wait(_page):
        return False

    monkeypatch.setattr(resolver, "_capture_user_search_payload", fake_capture)
    monkeypatch.setattr(resolver, "detect_human_verification", fake_detect)
    monkeypatch.setattr(resolver, "wait_for_human_verification", fake_wait)

    with pytest.raises(DouYinSearchBlocked) as error:
        await resolver.search_users_by_page(object(), "姜胡说")

    # 账号是登录的，卡的是滑块；文案必须让人去弹窗拖滑块，别再引导扫码
    assert "滑块" in str(error.value)
    assert "扫码" not in str(error.value)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_search_captcha_wait_failure_mentions_rescan_only_when_session_expired(monkeypatch):
    resolver = import_module("api.services.douyin_resolver")

    async def fake_capture(_page, keyword, timeout=25.0):
        return None

    async def fake_detect(_page):
        return "dom"

    async def fake_wait(_page):
        return False

    async def expired_login(_page):
        return True, "sid_guard"

    monkeypatch.setattr(resolver, "_capture_user_search_payload", fake_capture)
    monkeypatch.setattr(resolver, "detect_human_verification", fake_detect)
    monkeypatch.setattr(resolver, "wait_for_human_verification", fake_wait)
    monkeypatch.setattr(resolver, "_stale_login", expired_login)

    with pytest.raises(DouYinSearchBlocked) as error:
        await resolver.search_users_by_page(object(), "姜胡说")

    # 只有 sid_guard 真的过期才提重新扫码；未过期时说扫码会把人骗去白扫一次
    assert "扫码" in str(error.value)
    assert "滑块" in str(error.value)


@pytest.mark.asyncio
async def test_verify_page_iframe_hands_over_to_human(monkeypatch):
    # 验证页只出现在跨域 iframe 里、主文档标题没变时，也要把窗口交给真人
    resolver = import_module("api.services.douyin_resolver")
    calls = []

    async def fake_capture(_page, keyword, timeout=25.0):
        calls.append(keyword)
        return None

    async def fake_detect(_page):
        return "frame"

    async def fake_wait(_page):
        calls.append("wait")
        return False

    async def not_expired(_page):
        return False, ""

    monkeypatch.setattr(resolver, "_capture_user_search_payload", fake_capture)
    monkeypatch.setattr(resolver, "detect_human_verification", fake_detect)
    monkeypatch.setattr(resolver, "wait_for_human_verification", fake_wait)
    monkeypatch.setattr(resolver, "_stale_login", not_expired)

    with pytest.raises(DouYinSearchBlocked) as error:
        await resolver.search_users_by_page(object(), "姜胡说")

    assert calls == ["姜胡说", "wait"]
    assert "滑块" in str(error.value)
    assert "扫码" not in str(error.value)


class _SearchPage:
    """只够 _capture_user_search_payload 用的页面桩：不会真的发出搜索。"""

    def __init__(self):
        self.frames = []

    async def goto(self, url, **_kwargs):
        self.url = url

    def on(self, *_args):
        return None

    def remove_listener(self, *_args):
        return None

    async def is_closed(self):
        return False

    async def evaluate(self, _script):
        return "title"


@pytest.mark.asyncio
async def test_capture_gives_up_early_once_captcha_page_appears(monkeypatch):
    resolver = import_module("api.services.douyin_resolver")

    async def fake_detect(_page):
        return "title"

    monkeypatch.setattr(resolver, "detect_human_verification", fake_detect)

    started = time.monotonic()
    result = await resolver._capture_user_search_payload(_SearchPage(), "姜胡说", timeout=30)

    assert result is None
    # 验证页一出现就返回，别让用户盯着转圈等满 25 秒
    assert time.monotonic() - started < 5
