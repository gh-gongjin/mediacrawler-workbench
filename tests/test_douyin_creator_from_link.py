# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""作品链接收敛成 aweme_id：素材库的下载成品只有来源链接，没有作品 id。"""

from __future__ import annotations

import asyncio

import pytest

from api.services import douyin_resolver


class _FakeClient:
    def __init__(self, resolved: str) -> None:
        self.resolved = resolved
        self.calls: list[str] = []

    async def resolve_short_url(self, url: str) -> str:
        self.calls.append(url)
        return self.resolved


def test_short_link_expands_to_aweme_id():
    client = _FakeClient("https://www.douyin.com/video/7525082444551310602")

    aweme_id = asyncio.run(
        douyin_resolver._aweme_id_from_input(client, "https://v.douyin.com/z56fhTD_D60/")
    )

    assert aweme_id == "7525082444551310602"
    assert client.calls == ["https://v.douyin.com/z56fhTD_D60/"]


def test_full_url_and_pure_id_need_no_redirect():
    client = _FakeClient("")

    assert (
        asyncio.run(
            douyin_resolver._aweme_id_from_input(
                client, "https://www.douyin.com/note/7525082444551310602"
            )
        )
        == "7525082444551310602"
    )
    assert (
        asyncio.run(douyin_resolver._aweme_id_from_input(client, "7525082444551310602"))
        == "7525082444551310602"
    )
    assert client.calls == []


def test_unrecognized_input_is_rejected():
    with pytest.raises(douyin_resolver.CreatorResolveError) as err:
        asyncio.run(douyin_resolver._aweme_id_from_input(_FakeClient(""), "not-a-note"))

    assert err.value.status_code == 400


def test_unexpanded_short_link_reports_502():
    with pytest.raises(douyin_resolver.CreatorResolveError) as err:
        asyncio.run(
            douyin_resolver._aweme_id_from_input(_FakeClient(""), "https://v.douyin.com/abc/")
        )

    assert err.value.status_code == 502
