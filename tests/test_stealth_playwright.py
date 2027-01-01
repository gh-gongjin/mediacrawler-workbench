# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""Patchright / Playwright 反检测工厂单元测试。"""

from __future__ import annotations

from api.services import douyin_resolver
from tools import stealth_playwright


def test_engine_selection_env(monkeypatch):
    monkeypatch.setenv("MW_BROWSER_ENGINE", "playwright")
    assert stealth_playwright.get_browser_engine() == "playwright"
    assert stealth_playwright.active_engine_name() == "playwright"

    monkeypatch.setenv("MW_BROWSER_ENGINE", "auto")
    assert stealth_playwright.get_browser_engine() == "auto"
    assert stealth_playwright.active_engine_name() in ("patchright", "playwright")

    monkeypatch.setenv("MW_BROWSER_ENGINE", "invalid_value")
    assert stealth_playwright.get_browser_engine() == "auto"


def test_fallback_when_patchright_unavailable(monkeypatch):
    monkeypatch.setenv("MW_BROWSER_ENGINE", "patchright")
    monkeypatch.setattr(stealth_playwright, "patchright_available", lambda: False)
    assert stealth_playwright.active_engine_name() == "playwright"


def test_douyin_resolver_keeps_async_playwright_symbol():
    # AGENTS.md 守卫测试依赖 douyin_resolver.async_playwright 可被 monkeypatch
    assert callable(getattr(douyin_resolver, "async_playwright", None))
