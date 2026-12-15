# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""虎牙「按昵称搜直播间」离线断言（docs/10 §38）。

响应形状钉的是 2026-12-04 真机：``search.cdn.huya.com`` + ``getSearchContent``
+ ``typ=-5``，直播间在 ``response.1.docs``。三个容易踩的点都写成断言：

1. ``typ`` 必须是 ``-5``——``-7`` 是联想词，``response.122`` 是视频、``3`` 是分类；
2. 房间号在 ``room_id``，不是 ``profileRoom``（后者在这一支恒为 null）；
3. 别名（``game_liveLink`` 尾段）只能显示，不能当房间号去请求。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from api.services.live_sites import signing
from api.services.live_sites.errors import ApiChanged, NetworkFailure
from api.services.live_sites.sites.huya import HuyaSite


def _doc(room_id=10188, nick="DANK1NG", live=True, heat=4816853, alias="dank1ng"):
    return {
        "room_id": room_id,
        "game_nick": nick,
        "gameLiveOn": live,
        "game_activityCount": heat,
        "game_liveLink": f"http://www.huya.com/{alias}" if alias else "",
        "game_avatarUrl180": f"https://avatar/{room_id}.jpg",
        "live_intro": "够爷们",
        "uid": 333393123,
        "yyid": 244905860,
    }


def _payload(docs, *, key="1"):
    return {"response": {key: {"docs": docs}}}


def test_search_params_pin_the_live_room_branch():
    params = signing.huya_search_params("卡尔")
    assert params["do"] == "getSearchContent"
    # -5 才是直播间；-7 是联想词、其它数字是视频/分类
    assert params["typ"] == -5
    assert params["q"] == "卡尔"
    assert params["rows"] >= 1


def test_parse_search_maps_room_id_not_profile_room():
    items = signing.parse_huya_search(_payload([_doc()]), "dank1ng")
    assert len(items) == 1
    item = items[0]
    # 候选里的房间号必须来自 room_id：profileRoom 在这一支是 null
    assert item["web_rid"] == "10188"
    assert item["live_room_id"] == "10188"
    assert item["sec_uid"] == "10188"
    assert item["nickname"] == "DANK1NG"
    assert item["is_live"] is True
    assert item["live_title"] == "够爷们"
    assert item["avatar"].endswith("10188.jpg")
    # 别名只用于显示
    assert item["unique_id"] == "dank1ng"
    # 这一支不给关注数/作品数，不许编
    assert item["follower_count"] == 0
    assert item["aweme_count"] == 0


def test_parse_search_ranks_exact_then_live():
    docs = [
        _doc(room_id=3, nick="卡尔二世", live=True, heat=999),
        _doc(room_id=1, nick="卡尔", live=False, heat=10),
        _doc(room_id=2, nick="小卡尔", live=True, heat=500),
    ]
    items = signing.parse_huya_search(_payload(docs), "卡尔")
    # 精确同名的排第一（哪怕没开播），其余按在播优先
    assert [item["web_rid"] for item in items] == ["1", "3", "2"]


def test_parse_search_dedupes_and_ignores_other_branches():
    docs = [_doc(room_id=9, nick="A"), _doc(room_id=9, nick="A"), _doc(room_id="", nick="空号")]
    items = signing.parse_huya_search(_payload(docs), "A")
    assert [item["web_rid"] for item in items] == ["9"]
    # 视频分支（122）与分类分支（3）不是直播间
    assert signing.parse_huya_search(_payload([_doc()], key="122"), "x") == []
    assert signing.parse_huya_search(_payload([_doc()], key="3"), "x") == []


@pytest.mark.parametrize(
    "payload",
    [None, [], {}, {"response": None}, {"response": {}}, {"response": {"1": {}}}],
)
def test_parse_search_tolerates_garbage(payload):
    assert signing.parse_huya_search(payload, "x") == []


def test_alias_strips_scheme_and_host():
    assert signing._huya_alias("http://www.huya.com/dank1ng") == "dank1ng"
    assert signing._huya_alias("https://www.huya.com/abc/?from=1") == "abc"
    assert signing._huya_alias("") == ""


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
    return HuyaSite(transport=transport)


def test_search_rooms_hits_search_host_with_typ_minus_five():
    transport = _Transport(_Response(_payload([_doc()])))
    items = asyncio.run(_site(transport).search_rooms("  dank1ng  "))

    assert len(items) == 1
    url, headers = transport.calls[0]
    assert url.startswith(signing.HUYA_SEARCH_API)
    assert "typ=-5" in url
    assert "q=dank1ng" in url  # 首尾空格已剥
    assert "Referer" in headers or "referer" in headers


def test_search_rooms_blank_keyword_makes_no_request():
    transport = _Transport(_Response(_payload([_doc()])))
    assert asyncio.run(_site(transport).search_rooms("   ")) == []
    assert transport.calls == []


def test_search_rooms_classifies_http_failures():
    with pytest.raises(NetworkFailure):
        asyncio.run(_site(_Transport(_Response(_payload([]), status_code=502))).search_rooms("x"))
    with pytest.raises(ApiChanged):
        asyncio.run(_site(_Transport(_Response(_payload([]), status_code=418))).search_rooms("x"))


def test_search_rooms_rejects_non_json():
    with pytest.raises(ApiChanged):
        asyncio.run(
            _site(_Transport(_Response(text="<html>风控</html>"))).search_rooms("x")
        )
