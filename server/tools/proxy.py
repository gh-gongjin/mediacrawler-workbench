# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""代理解析：显式配置 > 环境变量 > Windows 系统代理。"""

from __future__ import annotations

import os
from urllib.parse import urlsplit


def _normalize_proxy_url(value: str) -> str:
    proxy = (value or "").strip()
    if not proxy:
        return ""
    if "://" not in proxy:
        proxy = f"http://{proxy}"
    return proxy


def _system_proxy() -> str:
    """Windows 系统代理（IE/Clash 等设置的那一项）。"""
    if os.name != "nt":
        return ""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
            server = str(winreg.QueryValueEx(key, "ProxyServer")[0] or "")
    except (OSError, ValueError):
        return ""
    if not enabled or not server:
        return ""
    # 形如 "http=127.0.0.1:7897;https=127.0.0.1:7897" 时按协议取一项
    selected = server
    if "=" in server:
        mapping = dict(
            item.split("=", 1) for item in server.split(";") if "=" in item
        )
        selected = mapping.get("https") or mapping.get("http") or ""
    return _normalize_proxy_url(selected)


def resolve_proxy(explicit: str = "") -> str:
    """代理优先级：显式配置 > 环境变量 > Windows 系统代理。"""
    direct = _normalize_proxy_url(explicit)
    if direct:
        return direct
    for key in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        candidate = _normalize_proxy_url(os.environ.get(key, ""))
        if candidate:
            return candidate
    return _system_proxy()


def describe_proxy(proxy: str) -> str:
    """日志安全的代理描述：去掉账号密码。"""
    if not proxy:
        return "直连（未检测到代理）"
    parts = urlsplit(proxy)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}" if parts.scheme else f"{host}{port}"
