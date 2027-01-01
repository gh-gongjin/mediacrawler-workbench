# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""反检测浏览器驱动工厂（Patchright 优先，平滑回退 Playwright）。

通过环境变量 ``MW_BROWSER_ENGINE`` 控制：
- ``auto``（默认）：若 ``patchright`` 可用则优先使用，否则回退标准 ``playwright``；
- ``patchright``：强制偏好 ``patchright``（缺失时仍回退 ``playwright`` 并记录警告）；
- ``playwright``：强制使用标准 ``playwright``。

注意：本模块只负责返回 ``async_playwright()`` 上下文管理器，绝不修改
``headless`` / 离屏参数 / cookie 注入等上层语义。
"""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger("media-workbench.stealth_playwright")

BROWSER_ENGINE_ENV = "MW_BROWSER_ENGINE"
_VALID_ENGINES = frozenset({"auto", "patchright", "camoufox", "playwright"})


def get_browser_engine() -> str:
    env_val = os.environ.get(BROWSER_ENGINE_ENV, "").strip().lower()
    if env_val in _VALID_ENGINES:
        return env_val
    try:
        from api.services import engine_settings

        saved = str(engine_settings.get_settings().get("browser_engine") or "auto").strip().lower()
        return saved if saved in _VALID_ENGINES else "auto"
    except Exception:
        return "auto"


def patchright_available() -> bool:
    try:
        import patchright.async_api  # noqa: F401

        return True
    except Exception:
        return False


def camoufox_available() -> bool:
    try:
        import camoufox  # noqa: F401

        return True
    except Exception:
        return False


def active_engine_name() -> str:
    engine = get_browser_engine()
    if engine == "playwright":
        return "playwright"
    if engine == "camoufox" and camoufox_available():
        return "camoufox"
    if patchright_available():
        return "patchright"
    if camoufox_available():
        return "camoufox"
    return "playwright"


def open_camoufox_browser(**kwargs: Any) -> Any:
    """打开 Camoufox 防指纹 Firefox 浏览器上下文（需单独安装 ``camoufox``）。"""
    from camoufox.async_api import AsyncCamoufox  # type: ignore[import-untyped]

    return AsyncCamoufox(**kwargs)


def async_playwright() -> Any:
    """返回 Patchright 或标准 Playwright 的 ``async_playwright()`` 上下文管理器。"""
    engine = get_browser_engine()
    if engine in ("auto", "patchright"):
        try:
            from patchright.async_api import async_playwright as _patchright_async_playwright

            return _patchright_async_playwright()
        except Exception as exc:  # noqa: BLE001
            if engine == "patchright":
                logger.warning(
                    "MW_BROWSER_ENGINE=patchright 但加载失败 (%s)，回退到标准 playwright",
                    exc,
                )
    from playwright.async_api import async_playwright as _playwright_async_playwright

    return _playwright_async_playwright()
