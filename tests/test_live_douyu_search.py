# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""斗鱼「按昵称搜直播间」离线断言（docs/10 §39）。

响应形状钉的是 2026-12-06 真机：``/japi/search/api/searchShow``，
``data.relateShow[]`` 里 ``rid`` 是房间号、``isLive`` 是 1/0。要点：

1. ``hot`` 是热度字符串（``"475.3万"``），不是粉丝数，不能填进
   ``follower_count``；
2. 这一支不给 uid / 作品数，``unique_id``/``aweme_count`` 必须留空；
3. 已下线的 ``searchRoomDetail``/``searchContent`` 不许回头去用。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from api.services.live_sites import signing
from api.services.live_sites.errors import ApiChanged, NetworkFailure
from api.services.live_sites.sites.douyu import DouyuSite


def _show(rid=138243, nick="洞主丨歌神洞庭湖", live=1, hot="475.3万", room="欢乐时光"):
    return {
        "rid": rid,
        "nickName": nick,
        "roomName": room,
        "isLive": live,
        "avatar": f"https://apic.douyucdn.cn/upload/avatar/{rid}.jpg",
        "roomSrc": f"https://rpic.douyucdn.cn/live-cover/{rid}.jpg",
        "hot": hot,
        "cateName": "英雄联盟",
        "cid": 1,
    }


def _payload(rows, *, error=0):
    return {"error": error, "msg": "", "data": {"relateShow": rows, "total": len(rows)}}


def test_search_params_hit_the_show_branch():
    params = signing.douyu_search_params("英雄联盟")
    assert params["kw"] == "英雄联盟"
    assert params["page"] == 1
    assert params["pageSize"] >= 1


def test_parse_search_maps_fields():
    items = signing.parse_douyu_search(_payload([_show()]), "洞主")
    assert len(items) == 1
    item = items[0]
    assert item["web_rid"] == "138243"
    assert item["live_room_id"] == "138243"
    assert item["sec_uid"] == "138243"
    assert item["nickname"] == "洞主丨歌神洞庭湖"
    assert item["is_live"] is True
    assert item["live_title"] == "欢乐时光"
    assert item["avatar"] == "https://apic.douyucdn.cn/upload/avatar/138243.jpg"
    # 热度不是粉丝数：这一支没有关注数就留 0
    assert item["follower_count"] == 0
    assert item["aweme_count"] == 0
    assert item["unique_id"] == ""


def test_parse_search_ranks_exact_then_live():
    # 输入顺序刻意「没开播的在前」：两条排序口径缺一条这里就红
    rows = [
        _show(rid=2, nick="小卡尔", live=0),
        _show(rid=3, nick="卡尔二世", live=1),
        _show(rid=1, nick="卡尔", live=0),
    ]
    items = signing.parse_douyu_search(_payload(rows), "卡尔")
    assert [item["web_rid"] for item in items] == ["1", "3", "2"]


def test_parse_search_marks_offline_room():
    item = signing.parse_douyu_search(_payload([_show(live=0)]), "x")[0]
    assert item["is_live"] is False


def test_parse_search_dedupes_and_skips_blank_rid():
    rows = [_show(rid=9), _show(rid=9), _show(rid="")]
    items = signing.parse_douyu_search(_payload(rows), "x")
    assert [item["web_rid"] for item in items] == ["9"]


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"error": 0},
        {"error": 0, "data": {}},
        {"error": 0, "data": {"relateShow": None}},
    ],
)
def test_parse_search_tolerates_garbage(payload):
    assert signing.parse_douyu_search(payload, "x") == []


class _Response:
    def __init__(self, payload=None, *, text=None, status_code=200):
        self.status_code = status_code
        self.text = text if text is not None else json.dumps(payload)
        self.content = self.text.encode("utf-8")
        self.headers = {}


class _Transport:
    def __init__(self, response):
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    async def get(self, url, headers=None, timeout=10.0):
        self.calls.append((url, headers or {}))
        return self.response


def _site(transport):
    return DouyuSite(transport=transport)


def test_search_rooms_hits_search_show():
    transport = _Transport(_Response(_payload([_show()])))
    items = asyncio.run(_site(transport).search_rooms("  洞主  "))

    assert len(items) == 1
    url, headers = transport.calls[0]
    assert url.startswith(signing.DOUYU_SEARCH_SHOW_API)
    assert "kw=" in url and "%E6%B4%9E%E4%B8%BB" in url  # 首尾空格已剥
    lowered = {key.lower(): value for key, value in headers.items()}
    assert lowered.get("referer") == "https://www.douyu.com/"


def test_search_rooms_blank_keyword_makes_no_request():
    transport = _Transport(_Response(_payload([_show()])))
    assert asyncio.run(_site(transport).search_rooms("   ")) == []
    assert transport.calls == []


def test_search_rooms_surfaces_error_code():
    """``error`` 非 0 时不是「没搜到」，必须抛出去。"""
    transport = _Transport(_Response({"error": 7, "msg": "bad", "data": {}}))
    with pytest.raises(ApiChanged):
        asyncio.run(_site(transport).search_rooms("x"))


def test_search_rooms_classifies_http_failures():
    with pytest.raises(NetworkFailure):
        asyncio.run(_site(_Transport(_Response(_payload([]), status_code=503))).search_rooms("x"))
    with pytest.raises(ApiChanged):
        asyncio.run(_site(_Transport(_Response(_payload([]), status_code=404))).search_rooms("x"))


def test_search_rooms_rejects_non_object():
    with pytest.raises(ApiChanged):
        asyncio.run(_site(_Transport(_Response(text="[]"))).search_rooms("x"))
