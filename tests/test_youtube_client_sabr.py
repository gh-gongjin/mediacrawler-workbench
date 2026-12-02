# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 登录态被强制 SABR 的离线回归测试。

登录 cookie 会让 YouTube 把 web 客户端降级成 SABR-only，formats 只剩图片：
详情 / 评论不能因此整条失败，下载必须能退回匿名会话。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from yt_dlp.utils import DownloadError

from media_platform.youtube import client as client_mod

_NO_FORMAT_MSG = "ERROR: [youtube] abc: Requested format is not available. Use --list-formats"


class _FakeYDL:
    """替换 yt_dlp.YoutubeDL：记录 opts 并交给 handler 决定行为。"""

    handler = staticmethod(lambda opts, ydl: None)

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def download(self, urls):
        type(self).handler(dict(self.opts), self)

    def extract_info(self, url, download=False):
        return type(self).handler(dict(self.opts), self)


@pytest.fixture()
def fake_env(monkeypatch, tmp_path):
    monkeypatch.setattr(client_mod.yt_dlp, "YoutubeDL", _FakeYDL)
    monkeypatch.setattr(client_mod, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(client_mod.YoutubeClient, "_ensure_h264_mp4", staticmethod(lambda path: None))
    return tmp_path


def test_is_no_format_error_matches_sabr_signatures():
    for text in (
        _NO_FORMAT_MSG,
        "ERROR: Only images are available for download",
        "ERROR: [youtube] abc: No video formats found",
    ):
        assert client_mod._is_no_format_error(DownloadError(text)) is True


def test_is_no_format_error_ignores_network_errors():
    for text in ("HTTP Error 429: Too Many Requests", "Unable to download webpage: timed out"):
        assert client_mod._is_no_format_error(DownloadError(text)) is False


def test_extract_requests_ignore_no_formats_error(fake_env, monkeypatch):
    seen = {}

    def handler(opts, ydl):
        seen.update(opts)
        return {"id": "abc", "title": "demo"}

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    info = client_mod.YoutubeClient()._extract("https://www.youtube.com/watch?v=abc", {})

    assert info["id"] == "abc"
    assert seen["ignore_no_formats_error"] is True
    assert seen["skip_download"] is True


def test_download_retries_without_cookie_when_login_formats_missing(fake_env, monkeypatch):
    attempts: list[bool] = []

    def handler(opts, ydl):
        has_cookie = "cookiefile" in opts
        attempts.append(has_cookie)
        if has_cookie:
            raise DownloadError(_NO_FORMAT_MSG)
        out = Path(opts["outtmpl"]["default"].replace("%(ext)s", "mp4"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"fake-mp4")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    client = client_mod.YoutubeClient(cookie_str="SID=abc; HSID=def")

    async def run():
        try:
            return await client.download_video("abc", fake_env)
        finally:
            await client.close()

    path = asyncio.run(run())

    assert attempts == [True, False]
    assert path is not None and path.exists()
    assert path.name == "video.mp4"


def test_download_does_not_retry_on_network_error(fake_env, monkeypatch):
    attempts: list[bool] = []

    def handler(opts, ydl):
        attempts.append("cookiefile" in opts)
        raise DownloadError("HTTP Error 429: Too Many Requests")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    client = client_mod.YoutubeClient(cookie_str="SID=abc")

    async def run():
        try:
            return await client.download_video("abc", fake_env)
        finally:
            await client.close()

    with pytest.raises(client_mod.YoutubeFetchError):
        asyncio.run(run())
    assert attempts == [True]


def test_download_anonymous_without_cookie_does_not_retry(fake_env, monkeypatch):
    attempts: list[bool] = []

    def handler(opts, ydl):
        attempts.append("cookiefile" in opts)
        raise DownloadError(_NO_FORMAT_MSG)

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    client = client_mod.YoutubeClient()

    async def run():
        return await client.download_video("abc", fake_env)

    with pytest.raises(client_mod.YoutubeFetchError):
        asyncio.run(run())
    assert attempts == [False]
