# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""媒体下载代理设置：设置页显式地址优先，留空沿用环境变量 / 系统代理。"""

from __future__ import annotations

from api.services import download_settings, link_download


def test_settings_normalize_keeps_proxy_string():
    raw = {"proxy": " 127.0.0.1:7897 ", "concurrency": 3}
    data = download_settings.download_settings._normalize(raw)
    assert data["proxy"] == "127.0.0.1:7897"


def test_settings_proxy_defaults_to_empty():
    data = download_settings.download_settings._normalize({})
    assert data["proxy"] == ""


def test_media_proxy_prefers_explicit_setting(monkeypatch):
    monkeypatch.setattr(
        download_settings.download_settings,
        "get",
        lambda: {"proxy": "127.0.0.1:7897"},
    )
    # 环境变量里的死地址不该再被用：显式配置优先
    assert link_download._media_proxy() == "http://127.0.0.1:7897"


def test_media_proxy_falls_back_to_resolve_chain(monkeypatch):
    monkeypatch.setattr(
        download_settings.download_settings,
        "get",
        lambda: {"proxy": ""},
    )
    monkeypatch.setattr(
        link_download, "resolve_proxy", lambda _explicit="": "http://127.0.0.1:23064"
    )
    assert link_download._media_proxy() == "http://127.0.0.1:23064"
