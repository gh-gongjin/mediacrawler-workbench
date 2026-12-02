# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""整理端的有头窗口必须留在屏幕外，也不能在缺登录时凭空冒出来。

headless 被平台拦掉后会自动改用有头重跑；如果这时窗口铺满用户屏幕，
用户看到的就是一个自动化控制、自己操作不了、还停在人机验证页的抖音窗口，
而且每重试一次就闪一下。这里把三处钉住：启动参数、CDP 管理器透传、
知识库同步前的登录预检。
"""

import pytest

import config
import tools.browser_launcher as browser_launcher
import tools.cdp_browser as cdp_browser
from api.services import knowledge_sync
from api.services.crawler_manager import CrawlerManager
from tools.browser_launcher import BrowserLauncher
from tools.cdp_browser import CDPBrowserManager


class _FakeProcess:
    pid = 4242

    def poll(self):
        return None


def _capture_popen(monkeypatch):
    seen = {}

    def fake_popen(args, **_kwargs):
        seen["args"] = list(args)
        return _FakeProcess()

    monkeypatch.setattr(browser_launcher.subprocess, "Popen", fake_popen)
    return seen


def test_headed_offscreen_launch_hides_the_window(monkeypatch):
    seen = _capture_popen(monkeypatch)
    BrowserLauncher().launch_browser(
        "/opt/chrome", 9333, headless=False, offscreen=True
    )

    args = seen["args"]
    assert "--window-position=-32000,-32000" in args, "窗口要挪到屏幕外"
    assert "--window-size=1024,760" in args
    assert "--start-maximized" not in args, "铺满屏幕就会挡住用户"
    assert "--headless=new" not in args, "无头会被平台判成自动化"


def test_plain_headed_launch_still_maximizes(monkeypatch):
    seen = _capture_popen(monkeypatch)
    BrowserLauncher().launch_browser("/opt/chrome", 9333, headless=False)

    assert "--start-maximized" in seen["args"]
    assert "--window-position=-32000,-32000" not in seen["args"]


def test_headless_launch_never_moves_the_window(monkeypatch):
    seen = _capture_popen(monkeypatch)
    BrowserLauncher().launch_browser("/opt/chrome", 9333, headless=True, offscreen=True)

    assert "--headless=new" in seen["args"]
    assert "--window-position=-32000,-32000" not in seen["args"]


class _RecordingLauncher:
    def __init__(self):
        self.calls = {}

    def launch_browser(self, **kwargs):
        self.calls.update(kwargs)
        return _FakeProcess()

    def wait_for_browser_ready(self, _port, _timeout):
        return True


async def _launch_via_cdp(monkeypatch, headless: bool):
    monkeypatch.setattr(config, "SAVE_LOGIN_STATE", False)
    monkeypatch.setattr(cdp_browser, "tracking_browser_mode", lambda: "")
    manager = CDPBrowserManager()
    manager.debug_port = 9333
    manager.launcher = _RecordingLauncher()
    await manager._launch_browser("/opt/chrome", headless)
    return manager.launcher.calls


@pytest.mark.asyncio
async def test_cdp_manager_moves_headed_window_offscreen(monkeypatch):
    monkeypatch.setenv("MW_HEADED_OFFSCREEN", "1")
    calls = await _launch_via_cdp(monkeypatch, headless=False)

    assert calls["offscreen"] is True


@pytest.mark.asyncio
async def test_cdp_manager_ignores_offscreen_for_headless(monkeypatch):
    monkeypatch.setenv("MW_HEADED_OFFSCREEN", "1")
    calls = await _launch_via_cdp(monkeypatch, headless=True)

    assert calls["offscreen"] is False


@pytest.mark.asyncio
async def test_cdp_manager_offscreen_defaults_off(monkeypatch):
    monkeypatch.delenv("MW_HEADED_OFFSCREEN", raising=False)
    calls = await _launch_via_cdp(monkeypatch, headless=False)

    assert calls["offscreen"] is False


def test_crawler_process_env_keeps_headed_windows_offscreen():
    assert CrawlerManager._headed_window_env(False) == {"MW_HEADED_OFFSCREEN": "1"}
    assert CrawlerManager._headed_window_env(True) == {}


def test_explicit_show_window_choice_is_not_hidden():
    """用户主动选了「显示窗口」就照办，不能强行藏起来。"""
    assert CrawlerManager._headed_window_env(False, "headed") == {}
    assert CrawlerManager._headed_window_env(False, "auto") == {"MW_HEADED_OFFSCREEN": "1"}


class _IdleManager:
    is_running = False
    pending_queue = []

    def _read_progress(self):
        return {}


@pytest.mark.asyncio
async def test_knowledge_sync_skips_crawl_when_platform_is_not_logged_in(monkeypatch):
    monkeypatch.setattr(knowledge_sync.platform_auth, "get_cookies", lambda *_a, **_k: "")
    monkeypatch.setattr(knowledge_sync, "has_local_profile_login_marker", lambda *_a, **_k: False)

    async def fake_probe(_platform):
        return False

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("未登录时不允许启动整理进程")

    monkeypatch.setattr(knowledge_sync, "probe_login_state", fake_probe)
    monkeypatch.setattr(knowledge_sync.crawler_manager, "enqueue", forbidden)

    warning = await knowledge_sync._fetch_remote(
        "dy", "MS4wLjABAAAA", "latest100", lambda _done, _total: None
    )

    assert "未检测到平台登录态" in warning
    assert "平台配置" in warning


@pytest.mark.asyncio
async def test_knowledge_sync_enqueues_when_login_cookies_exist(monkeypatch):
    monkeypatch.setattr(
        knowledge_sync.platform_auth, "get_cookies", lambda *_a, **_k: "sessionid=abc"
    )
    enqueued = {}

    async def fake_enqueue(config):
        enqueued["config"] = config
        return {"status": "started"}

    async def noop_slot(_platform):
        return None

    async def noop_sleep(_seconds):
        return None

    monkeypatch.setattr(knowledge_sync, "_wait_for_slot", noop_slot)
    monkeypatch.setattr(knowledge_sync.crawler_manager, "enqueue", fake_enqueue)
    monkeypatch.setattr(knowledge_sync.crawler_manager, "get", lambda _p: _IdleManager())
    monkeypatch.setattr(knowledge_sync.asyncio, "sleep", noop_sleep)

    warning = await knowledge_sync._fetch_remote(
        "dy", "MS4wLjABAAAA", "latest100", lambda _done, _total: None
    )

    assert warning == ""
    assert enqueued["config"].creator_ids == "MS4wLjABAAAA"
    assert enqueued["config"].max_notes_count == 100
