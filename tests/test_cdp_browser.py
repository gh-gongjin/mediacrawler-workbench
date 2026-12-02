# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import config
from tools import cdp_browser as cdp_module
from tools.cdp_browser import CDPBrowserManager


@pytest.mark.asyncio
async def test_existing_browser_connects_directly_to_devtools_browser(monkeypatch):
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", True)
    monkeypatch.setattr(config, "BROWSER_LAUNCH_TIMEOUT", 60)

    manager = CDPBrowserManager()
    manager.debug_port = 9222
    manager._get_browser_websocket_url = AsyncMock(  # type: ignore[method-assign]
        side_effect=AssertionError("existing browser mode must not call /json/version")
    )

    browser = MagicMock()
    browser.is_connected.return_value = True
    browser.contexts = []

    playwright = MagicMock()
    playwright.chromium.connect_over_cdp = AsyncMock(return_value=browser)

    await manager._connect_via_cdp(playwright)

    playwright.chromium.connect_over_cdp.assert_awaited_once_with(
        "ws://127.0.0.1:9222/devtools/browser",
        timeout=60000,
    )


@pytest.mark.asyncio
async def test_existing_browser_falls_back_to_discovered_websocket_url(monkeypatch):
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", True)
    monkeypatch.setattr(config, "BROWSER_LAUNCH_TIMEOUT", 60)

    manager = CDPBrowserManager()
    manager.debug_port = 9222
    manager._get_browser_websocket_url = AsyncMock(  # type: ignore[method-assign]
        return_value="ws://127.0.0.1:9222/devtools/browser/generated-id"
    )

    browser = MagicMock()
    browser.is_connected.return_value = True
    browser.contexts = []

    playwright = MagicMock()
    playwright.chromium.connect_over_cdp = AsyncMock(
        side_effect=[RuntimeError("direct websocket failed"), browser]
    )

    await manager._connect_via_cdp(playwright)

    manager._get_browser_websocket_url.assert_awaited_once_with(9222)
    assert playwright.chromium.connect_over_cdp.await_args_list[0].args == (
        "ws://127.0.0.1:9222/devtools/browser",
    )
    assert playwright.chromium.connect_over_cdp.await_args_list[0].kwargs == {
        "timeout": 60000,
    }
    assert playwright.chromium.connect_over_cdp.await_args_list[1].args == (
        "ws://127.0.0.1:9222/devtools/browser/generated-id",
    )
    assert playwright.chromium.connect_over_cdp.await_args_list[1].kwargs == {
        "timeout": 60000,
    }


@pytest.mark.asyncio
async def test_launched_browser_uses_discovered_websocket_url(monkeypatch):
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", False)

    manager = CDPBrowserManager()
    manager.debug_port = 9223
    manager._get_browser_websocket_url = AsyncMock(  # type: ignore[method-assign]
        return_value="ws://127.0.0.1:9223/devtools/browser/generated-id"
    )

    browser = MagicMock()
    browser.is_connected.return_value = True
    browser.contexts = []

    playwright = MagicMock()
    playwright.chromium.connect_over_cdp = AsyncMock(return_value=browser)

    await manager._connect_via_cdp(playwright)

    manager._get_browser_websocket_url.assert_awaited_once_with(9223)
    playwright.chromium.connect_over_cdp.assert_awaited_once_with(
        "ws://127.0.0.1:9223/devtools/browser/generated-id"
    )


@pytest.mark.asyncio
async def test_tracking_reuse_attaches_to_keepalive_browser(monkeypatch):
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", False)
    monkeypatch.setenv("MW_TRACKING_BROWSER", "reuse")
    monkeypatch.setattr(cdp_module, "_tracking_browser_port", lambda default: 9223)
    monkeypatch.setattr(
        cdp_module, "_browser_headless_on_port", AsyncMock(return_value=False)
    )

    manager = CDPBrowserManager()
    manager._test_cdp_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
    manager._connect_existing_browser = AsyncMock(return_value="ctx")  # type: ignore[method-assign]
    manager._launch_browser = AsyncMock()  # type: ignore[method-assign]

    playwright = MagicMock()

    assert await manager.launch_and_connect(playwright) == "ctx"
    # 复用的是 marker 里记的端口，不是写死的 9222
    manager._connect_existing_browser.assert_awaited_once_with(
        playwright, None, None, port=9223
    )
    manager._launch_browser.assert_not_awaited()
    assert manager.reused_tracking_browser is True


@pytest.mark.asyncio
async def test_tracking_reuse_skips_headless_browser_when_headed_run(monkeypatch):
    # 上一轮是后台无头实例：接上去既没有可操作窗口、也照旧被抖音拦，必须新起有头
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", False)
    monkeypatch.setenv("MW_TRACKING_BROWSER", "reuse")
    monkeypatch.setattr(cdp_module, "_tracking_browser_port", lambda default: 9222)
    monkeypatch.setattr(
        cdp_module, "_browser_headless_on_port", AsyncMock(return_value=True)
    )

    manager = CDPBrowserManager()
    manager._test_cdp_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
    manager._connect_existing_browser = AsyncMock()  # type: ignore[method-assign]
    manager._get_browser_path = AsyncMock(return_value="chrome.exe")  # type: ignore[method-assign]
    manager._launch_browser = AsyncMock()  # type: ignore[method-assign]
    manager._connect_via_cdp = AsyncMock()  # type: ignore[method-assign]
    manager._create_browser_context = AsyncMock(return_value="headed-ctx")  # type: ignore[method-assign]
    manager.launcher.find_available_port = MagicMock(return_value=9223)  # type: ignore[method-assign]

    playwright = MagicMock()

    assert await manager.launch_and_connect(playwright, headless=False) == "headed-ctx"
    manager._connect_existing_browser.assert_not_awaited()
    manager._launch_browser.assert_awaited_once()
    assert manager.reused_tracking_browser is False


@pytest.mark.asyncio
async def test_tracking_reuse_skips_when_agent_unreadable(monkeypatch):
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", False)
    monkeypatch.setenv("MW_TRACKING_BROWSER", "reuse")
    monkeypatch.setattr(cdp_module, "_tracking_browser_port", lambda default: 9222)
    monkeypatch.setattr(
        cdp_module, "_browser_headless_on_port", AsyncMock(return_value=None)
    )

    manager = CDPBrowserManager()
    manager._test_cdp_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
    manager._connect_existing_browser = AsyncMock()  # type: ignore[method-assign]
    manager._get_browser_path = AsyncMock(return_value="chrome.exe")  # type: ignore[method-assign]
    manager._launch_browser = AsyncMock()  # type: ignore[method-assign]
    manager._connect_via_cdp = AsyncMock()  # type: ignore[method-assign]
    manager._create_browser_context = AsyncMock(return_value="new-ctx")  # type: ignore[method-assign]

    playwright = MagicMock()

    assert await manager.launch_and_connect(playwright) == "new-ctx"
    manager._connect_existing_browser.assert_not_awaited()
    manager._launch_browser.assert_awaited_once()


@pytest.mark.asyncio
async def test_tracking_reuse_closes_stale_headless_browser(monkeypatch):
    # 遗留无头实例不会再被复用，按 marker 精确关掉它释放端口；有头遗留不许关
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", False)
    monkeypatch.setenv("MW_TRACKING_BROWSER", "reuse")
    monkeypatch.setattr(cdp_module, "_tracking_browser_port", lambda default: 9222)
    monkeypatch.setattr(
        cdp_module, "_browser_headless_on_port", AsyncMock(return_value=True)
    )
    closer = MagicMock(return_value=True)
    monkeypatch.setattr(cdp_module, "close_tracking_browser", closer)

    manager = CDPBrowserManager()
    manager._test_cdp_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
    manager._get_browser_path = AsyncMock(return_value="chrome.exe")  # type: ignore[method-assign]
    manager._launch_browser = AsyncMock()  # type: ignore[method-assign]
    manager._connect_via_cdp = AsyncMock()  # type: ignore[method-assign]
    manager._create_browser_context = AsyncMock(return_value="headed-ctx")  # type: ignore[method-assign]

    await manager.launch_and_connect(MagicMock(), headless=False)
    closer.assert_called_once_with()


@pytest.mark.asyncio
async def test_tracking_reuse_keeps_headed_browser_when_headless_requested(monkeypatch):
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", False)
    monkeypatch.setenv("MW_TRACKING_BROWSER", "reuse")
    monkeypatch.setattr(cdp_module, "_tracking_browser_port", lambda default: 9222)
    monkeypatch.setattr(
        cdp_module, "_browser_headless_on_port", AsyncMock(return_value=False)
    )
    closer = MagicMock(return_value=True)
    monkeypatch.setattr(cdp_module, "close_tracking_browser", closer)

    manager = CDPBrowserManager()
    manager._test_cdp_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
    manager._get_browser_path = AsyncMock(return_value="chrome.exe")  # type: ignore[method-assign]
    manager._launch_browser = AsyncMock()  # type: ignore[method-assign]
    manager._connect_via_cdp = AsyncMock()  # type: ignore[method-assign]
    manager._create_browser_context = AsyncMock(return_value="headless-ctx")  # type: ignore[method-assign]

    await manager.launch_and_connect(MagicMock(), headless=True)
    closer.assert_not_called()


@pytest.mark.asyncio
async def test_tracking_reuse_launches_when_port_is_free(monkeypatch):
    monkeypatch.setattr(config, "CDP_CONNECT_EXISTING", False)
    monkeypatch.setenv("MW_TRACKING_BROWSER", "reuse")
    monkeypatch.setattr(cdp_module, "_tracking_browser_port", lambda default: 9222)

    manager = CDPBrowserManager()
    manager._test_cdp_connection = AsyncMock(return_value=False)  # type: ignore[method-assign]
    manager._connect_existing_browser = AsyncMock()  # type: ignore[method-assign]
    manager._get_browser_path = AsyncMock(return_value="chrome.exe")  # type: ignore[method-assign]
    manager._launch_browser = AsyncMock()  # type: ignore[method-assign]
    manager._connect_via_cdp = AsyncMock()  # type: ignore[method-assign]
    manager._create_browser_context = AsyncMock(return_value="new-ctx")  # type: ignore[method-assign]

    playwright = MagicMock()

    assert await manager.launch_and_connect(playwright) == "new-ctx"
    manager._launch_browser.assert_awaited_once()
    manager._connect_existing_browser.assert_not_awaited()
    assert manager.reused_tracking_browser is False


def test_probe_requests_bypass_env_proxy():
    # NO_PROXY 里出现 [::1] 时 httpx 在发请求前就抛 InvalidURL：本机回环一律 trust_env=False，
    # 并走统一的 make_async_client（它还会摘掉解析不了的 IPv6 方括号条目）
    source = Path(cdp_module.__file__).read_text(encoding="utf-8")
    assert "httpx.AsyncClient()" not in source
    assert source.count("trust_env=False") == 2


def _fake_page(url: str) -> MagicMock:
    page = MagicMock()
    page.url = url
    page.is_closed = MagicMock(return_value=False)
    page.close = AsyncMock()
    return page


@pytest.mark.asyncio
async def test_blank_tab_autoclose_spares_pages_created_later():
    # 启动空白页只在连接时刻快照一次：平台代码先建后导航的 about:blank
    # 页面（如头条接口页）不能被后续 new_page 误杀
    manager = CDPBrowserManager()
    manager.browser = MagicMock()

    startup_blank = _fake_page("about:blank")
    app_blank_page = _fake_page("about:blank")
    next_page = _fake_page("https://www.toutiao.com/")

    context = MagicMock()
    context.pages = [startup_blank]
    context.new_page = AsyncMock(side_effect=[app_blank_page, next_page])
    manager.browser.contexts = [context]

    await manager._create_browser_context()

    await context.new_page()
    await context.new_page()

    startup_blank.close.assert_awaited()
    app_blank_page.close.assert_not_awaited()
    next_page.close.assert_not_awaited()
