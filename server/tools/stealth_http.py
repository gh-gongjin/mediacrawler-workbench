# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TLS/JA3/HTTP2 指纹伪装异步 HTTP 客户端（curl_cffi 优先，平滑回退 httpx）。

通过环境变量 ``MW_HTTP_ENGINE`` 控制：
- ``auto``（默认）：若 ``curl_cffi`` 可用则优先使用，否则回退标准 ``httpx``；
- ``curl_cffi``：偏好 ``curl_cffi``；
- ``httpx``：强制使用标准 ``httpx``。
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

import config
from tools import httpx_util

HTTP_ENGINE_ENV = "MW_HTTP_ENGINE"
_VALID_ENGINES = frozenset({"auto", "curl_cffi", "httpx"})


def get_http_engine_pref() -> str:
    env_val = os.environ.get(HTTP_ENGINE_ENV, "").strip().lower()
    if env_val in _VALID_ENGINES:
        return env_val
    try:
        from api.services import engine_settings

        saved = str(engine_settings.get_settings().get("http_engine") or "auto").strip().lower()
        return saved if saved in _VALID_ENGINES else "auto"
    except Exception:
        return "auto"


def curl_cffi_available() -> bool:
    try:
        from curl_cffi import requests as _cffi_requests  # noqa: F401

        return True
    except Exception:
        return False


def active_http_engine() -> str:
    if get_http_engine_pref() == "httpx":
        return "httpx"
    if curl_cffi_available():
        return "curl_cffi"
    return "httpx"


def make_stealth_async_client(
    *,
    impersonate: str = "chrome",
    timeout: float = 30.0,
    proxy: Optional[str] = None,
    headers: Optional[Dict[str, str]] = None,
    verify: Optional[bool] = None,
) -> Any:
    """创建支持浏览器 TLS 指纹伪装的异步 HTTP 会话（上下文管理器）。"""
    httpx_util.sanitize_no_proxy_env()
    ssl_verify = (not getattr(config, "DISABLE_SSL_VERIFY", False)) if verify is None else verify
    if active_http_engine() == "curl_cffi":
        from curl_cffi.requests import AsyncSession

        kwargs: Dict[str, Any] = {
            "impersonate": impersonate,
            "timeout": timeout,
            "verify": ssl_verify,
        }
        if proxy:
            kwargs["proxy"] = proxy
        if headers:
            kwargs["headers"] = headers
        return AsyncSession(**kwargs)

    httpx_kwargs: Dict[str, Any] = {
        "timeout": timeout,
        "verify": ssl_verify,
    }
    if proxy:
        httpx_kwargs["proxy"] = proxy
    if headers:
        httpx_kwargs["headers"] = headers
    return httpx_util.make_async_client(**httpx_kwargs)


async def stealth_get(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    proxy: Optional[str] = None,
    timeout: float = 30.0,
    impersonate: str = "chrome",
) -> Any:
    """单次反指纹 GET 请求。"""
    async with make_stealth_async_client(
        impersonate=impersonate,
        timeout=timeout,
        proxy=proxy,
        headers=headers,
    ) as client:
        return await client.get(url, params=params)
