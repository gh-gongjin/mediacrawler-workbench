# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网页解析：把浏览器语言转给 yt-dlp，标题才与用户看到的页面同语言。"""

import asyncio
from types import SimpleNamespace

from api.routers import link_download as link_router
from api.schemas.link_download import LinkParseRequest


class _FakeManager:
    def __init__(self):
        self.calls = []

    async def parse(self, url, allow_gallery=True, title="", timeout=70, http_headers=None):
        self.calls.append(http_headers)
        return {"ok": True}


def _parse(monkeypatch, headers):
    manager = _FakeManager()
    monkeypatch.setattr(link_router, "link_download_manager", manager)
    request = SimpleNamespace(headers=headers)
    asyncio.run(
        link_router.parse_link(
            LinkParseRequest(url="https://cn.pornhub.com/view_video.php?viewkey=x"),
            request,
        )
    )
    return manager.calls


def test_parse_forwards_browser_language(monkeypatch):
    calls = _parse(monkeypatch, {"accept-language": "zh-CN,zh;q=0.9"})

    assert calls == [{"Accept-Language": "zh-CN,zh;q=0.9"}]


def test_parse_without_browser_language_keeps_ytdlp_default(monkeypatch):
    calls = _parse(monkeypatch, {})

    assert calls == [None]
