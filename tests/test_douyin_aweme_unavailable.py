# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Douyin detail API: a missing aweme_detail must surface the platform's reason."""

import asyncio

import pytest

from media_platform.douyin.client import DouYinClient
from media_platform.douyin.exception import DouYinAwemeUnavailable


def make_client(response: dict) -> DouYinClient:
    client = object.__new__(DouYinClient)
    client.cookie_dict = {"s_v_web_id": "verify", "UIFID": "uifid"}
    client.headers = {"Origin": "https://www.douyin.com", "Referer": "https://www.douyin.com/"}

    async def fake_get(uri, params, headers):
        return response

    client.get = fake_get
    return client


def test_missing_detail_with_filter_reason_raises_unavailable():
    client = make_client(
        {
            "status_code": 0,
            "aweme_detail": None,
            "filter_detail": {
                "aweme_id": "7700250913924036826",
                "detail_msg": "因作品权限或已被删除，无法观看，去看看其他作品吧",
                "filter_reason": "status_self_see",
            },
        }
    )
    with pytest.raises(DouYinAwemeUnavailable) as exc_info:
        asyncio.run(client.get_video_by_id("7700250913924036826"))
    assert exc_info.value.filter_reason == "status_self_see"
    assert "无法观看" in exc_info.value.detail_msg


def test_missing_detail_without_filter_reason_stays_generic_fetch_error():
    client = make_client({"status_code": 0, "aweme_detail": None})
    with pytest.raises(Exception) as exc_info:
        asyncio.run(client.get_video_by_id("1"))
    assert not isinstance(exc_info.value, DouYinAwemeUnavailable)


def test_detail_payload_is_returned_unchanged():
    client = make_client({"status_code": 0, "aweme_detail": {"aweme_id": "1", "desc": "ok"}})
    assert asyncio.run(client.get_video_by_id("1"))["desc"] == "ok"
