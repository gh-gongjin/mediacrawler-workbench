# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""红果搜索被降级时的自动恢复测试。

被红果风控的匿名设备搜索标题时只回同名书籍卡 + 推荐流，没有任何剧集
标题命中关键词；正常设备则直接返回剧集卡片。检测到降级后换一台设备
重试一次，并有冷却期避免正常无结果查询反复注册设备。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from api.services import hongguo_client as hc


def _tab(rows):
    return {
        "code": 0,
        "search_tabs": [{"tab_type": "11", "data": rows, "has_more": True}],
    }


def _video(title, series_id="1"):
    return {
        "video_data": [
            {"series_id": series_id, "video_detail": {"series_title": title}}
        ]
    }


def _book(title):
    return {"book_data": [{"book_name": title}]}


DEGRADED = _tab([_book("持械入宋"), _video("烬九州"), _video("大明军火库第一季")])
HEALTHY = _tab([_video("持械入宋：第一季", "7654579310786776089")])


def test_detects_book_card_without_matching_drama():
    assert hc._search_degraded(DEGRADED, "持械入宋") is True
    assert hc._search_degraded(HEALTHY, "持械入宋") is False


def test_ignores_short_keyword_and_empty_tabs():
    assert hc._search_degraded(DEGRADED, "宋") is False
    assert hc._search_degraded(_tab([]), "持械入宋") is False
    assert hc._search_degraded({"search_tabs": []}, "持械入宋") is False


class _FakeClient(hc.HongguoClient):
    def __init__(self, responses):
        super().__init__(Path("unused.json"))
        self._responses = list(responses)
        self.rotated = 0
        self._fake_profile = {"device_id_str": "7000000000000000001"}

    async def ensure_profile(self):
        return self._fake_profile

    async def _search_once(self, profile, keyword, count, offset):
        return self._responses.pop(0)

    def rotate_device(self):
        self.rotated += 1


@pytest.mark.asyncio
async def test_degraded_search_rotates_once_and_retries():
    client = _FakeClient([DEGRADED, HEALTHY])
    items, _ = await client.search("持械入宋")
    assert client.rotated == 1
    assert [item["title"] for item in items] == ["持械入宋：第一季"]


@pytest.mark.asyncio
async def test_healthy_search_never_rotates():
    client = _FakeClient([HEALTHY])
    items, _ = await client.search("持械入宋")
    assert client.rotated == 0
    assert [item["title"] for item in items] == ["持械入宋：第一季"]


@pytest.mark.asyncio
async def test_recover_respects_cooldown():
    client = _FakeClient([DEGRADED])
    client._last_rotate_at = time.time()
    items, _ = await client.search("持械入宋")
    assert client.rotated == 0
    assert [item["title"] for item in items] == ["烬九州", "大明军火库第一季"]
