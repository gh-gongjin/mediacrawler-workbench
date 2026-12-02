# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 标题本地化回归：素材标题应与观看页正文显示的一致。

yt-dlp 只返回 videoDetails.title（原始标题），而观看页正文显示的是创作者
给当前界面语言准备的翻译标题，两者在有色视频上会完全不同。
"""

from __future__ import annotations

import asyncio

import pytest

from media_platform.youtube import client as client_mod

_HTML_TEMPLATE = (
    '<script>var ytInitialData = {{"contents":{{'
    '"videoPrimaryInfoRenderer":{{"title":{{"runs":[{{"text":"{title}"}}]}}}}'
    '}}}};</script>'
)


def test_displayed_title_prefers_page_body_title():
    html = _HTML_TEMPLATE.format(title="汜水之战 公元 191 关公问世 写实 演绎 短片｜英文版")
    assert client_mod.displayed_title_from_html(html) == "汜水之战 公元 191 关公问世 写实 演绎 短片｜英文版"


def test_displayed_title_decodes_json_escapes():
    html = _HTML_TEMPLATE.format(title=r"\u6c5c\u6c34 \u0026")
    assert client_mod.displayed_title_from_html(html) == "汜水 &"


def test_displayed_title_decodes_escaped_quote():
    html = _HTML_TEMPLATE.format(title=r'a\"b')
    assert client_mod.displayed_title_from_html(html) == 'a"b'


def test_displayed_title_returns_empty_without_renderer():
    assert client_mod.displayed_title_from_html("<html><title>demo</title></html>") == ""


@pytest.fixture()
def no_cookie_file(monkeypatch, tmp_path):
    monkeypatch.setattr(client_mod, "RUNTIME_DIR", tmp_path)


def _patch_extract(monkeypatch, info: dict) -> None:
    monkeypatch.setattr(
        client_mod.YoutubeClient,
        "_extract",
        lambda self, url, extra: dict(info),
    )


def test_extract_video_overrides_title_with_displayed_title(no_cookie_file, monkeypatch):
    _patch_extract(monkeypatch, {"id": "lpObbArAol0", "title": "Hua Xiong Falls - original"})
    monkeypatch.setattr(
        client_mod, "fetch_displayed_title", lambda video_id, proxy="": "汜水之战 公元 191 关公问世"
    )

    info = asyncio.run(client_mod.YoutubeClient().extract_video("lpObbArAol0"))

    assert info["title"] == "汜水之战 公元 191 关公问世"


def test_extract_video_keeps_title_when_displayed_title_unavailable(no_cookie_file, monkeypatch):
    _patch_extract(monkeypatch, {"id": "abc", "title": "original title"})

    def boom(video_id, proxy=""):
        raise RuntimeError("network down")

    monkeypatch.setattr(client_mod, "fetch_displayed_title", boom)

    info = asyncio.run(client_mod.YoutubeClient().extract_video("AAAAAAAAAAA"))

    assert info["title"] == "original title"


def test_extract_video_keeps_title_when_displayed_title_empty(no_cookie_file, monkeypatch):
    _patch_extract(monkeypatch, {"id": "abc", "title": "original title"})
    monkeypatch.setattr(client_mod, "fetch_displayed_title", lambda video_id, proxy="": "  ")

    info = asyncio.run(client_mod.YoutubeClient().extract_video("AAAAAAAAAAA"))

    assert info["title"] == "original title"
