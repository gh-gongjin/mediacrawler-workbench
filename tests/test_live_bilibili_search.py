# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""哔哩哔哩「按昵称搜直播间」离线断言（docs/10 §39）。

响应形状钉的是 2026-12-06 真机：``/x/web-interface/search/type`` +
``search_type=live``，直播间在 ``data.result.live_room``。四个点写成断言：

1. 高亮标签 ``<em class="keyword">`` 必须剥掉，否则前端显示成标签文本；
2. ``cover``/``uface`` 是协议相对地址，必须补 ``https:``；
3. ``attentions`` 是粉丝数（可填），这一支**不给作品数**（必须留 0）；
4. ``code`` 非 0（-352 风控）不能被当成「没搜到」。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from api.services.live_sites import signing
from api.services.live_sites.errors import ApiChanged, NetworkFailure
from api.services.live_sites.sites.bilibili import BilibiliSite


def _room(
    room_id=22174141,
    uid=66556492,
    nick="赵俊日",
    live=1,
    attentions=915834,
    title="大家下午好",
    short_id=0,
):
    return {
        "type": "live_room",
        "roomid": room_id,
        "uid": uid,
        "uname": nick,
        "title": title,
        "cover": f"//i0.hdslb.com/bfs/live-key-frame/{room_id}.jpg",
        "uface": f"//i0.hdslb.com/bfs/face/{uid}.jpg",
        "live_status": live,
        "attentions": attentions,
        "online": 475089,
        "cate_name": "英雄联盟",
        "short_id": short_id,
        "live_time": "2026-12-06 14:43:37",
    }


def _payload(rooms, *, code=0):
    return {"code": code, "data": {"result": {"live_room": rooms, "live_user": []}}}


def test_search_params_use_the_live_branch():
    params = signing.bilibili_search_params("赵俊日")
    assert params["search_type"] == "live"
    assert params["keyword"] == "赵俊日"
    assert params["page"] == 1


def test_parse_search_maps_fields():
    items = signing.parse_bilibili_search(_payload([_room()]), "赵俊日")
    assert len(items) == 1
    item = items[0]
    assert item["web_rid"] == "22174141"
    assert item["live_room_id"] == "22174141"
    # sec_uid 是列表 key：有 uid 就用 uid
    assert item["sec_uid"] == "66556492"
    assert item["unique_id"] == "66556492"
    assert item["nickname"] == "赵俊日"
    assert item["is_live"] is True
    assert item["live_title"] == "大家下午好"
    # 粉丝数可以填；作品数这一支不给，不许编
    assert item["follower_count"] == 915834
    assert item["aweme_count"] == 0


def test_parse_search_restores_scheme_on_protocol_relative_urls():
    item = signing.parse_bilibili_search(_payload([_room()]), "x")[0]
    # https 页面里的 //host/x 会被当混合内容拦掉，必须补全
    assert item["avatar"] == "https://i0.hdslb.com/bfs/face/66556492.jpg"


def test_parse_search_strips_highlight_tags():
    rooms = [_room(nick='<em class="keyword">赵俊</em>日', title='<em class="keyword">英雄</em>联盟 &amp; 排位')]
    item = signing.parse_bilibili_search(_payload(rooms), "赵俊日")[0]
    assert item["nickname"] == "赵俊日"
    assert item["live_title"] == "英雄联盟 & 排位"


def test_parse_search_ranks_exact_then_live():
    # 输入顺序刻意「没开播的在前」：只按在播排序会把 1 排到后面，
    # 只按贴题排序会把 2 顶到 3 前面，两条口径缺一条这里就红。
    rooms = [
        _room(room_id=2, uid=20, nick="小赵俊日", live=0),
        _room(room_id=3, uid=30, nick="赵俊日二世", live=1),
        _room(room_id=1, uid=10, nick="赵俊日", live=0),
    ]
    items = signing.parse_bilibili_search(_payload(rooms), "赵俊日")
    # 精确同名的排第一（哪怕没开播），其余在播优先
    assert [item["web_rid"] for item in items] == ["1", "3", "2"]


def test_parse_search_marks_offline_room():
    item = signing.parse_bilibili_search(_payload([_room(live=0)]), "x")[0]
    assert item["is_live"] is False


def test_parse_search_dedupes_by_room_id():
    rooms = [_room(room_id=9, uid=90), _room(room_id=9, uid=91), _room(room_id="", uid=92)]
    items = signing.parse_bilibili_search(_payload(rooms), "x")
    assert [item["web_rid"] for item in items] == ["9"]


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"code": 0},
        {"code": 0, "data": {}},
        # 完全没命中时 result 是列表，不是「结构变了」
        {"code": 0, "data": {"result": []}},
        {"code": 0, "data": {"result": {}}},
        {"code": 0, "data": {"result": {"live_room": None}}},
    ],
)
def test_parse_search_tolerates_garbage(payload):
    assert signing.parse_bilibili_search(payload, "x") == []


class _Response:
    def __init__(self, payload=None, *, text=None, status_code=200):
        self.status_code = status_code
        self.text = text if text is not None else json.dumps(payload)
        self.content = self.text.encode("utf-8")
        self.headers = {}
        self._payload = payload

    def json(self):
        # BilibiliSite._get_json 直接调 .json()，假响应要跟着实现
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _Transport:
    def __init__(self, response):
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    async def get(self, url, headers=None, timeout=10.0):
        self.calls.append((url, headers or {}))
        return self.response


def _site(transport):
    return BilibiliSite(transport=transport)


def test_search_rooms_hits_search_type_live():
    transport = _Transport(_Response(_payload([_room()])))
    items = asyncio.run(_site(transport).search_rooms("  赵俊日  "))

    assert len(items) == 1
    url, headers = transport.calls[0]
    assert url.startswith(signing.BILIBILI_SEARCH_API)
    assert "search_type=live" in url
    assert "keyword=" in url and "%E8%B5%B5%E4%BF%8A%E6%97%A5" in url  # 首尾空格已剥
    lowered = {key.lower(): value for key, value in headers.items()}
    assert lowered.get("referer") == "https://live.bilibili.com/"


def test_search_rooms_blank_keyword_makes_no_request():
    transport = _Transport(_Response(_payload([_room()])))
    assert asyncio.run(_site(transport).search_rooms("   ")) == []
    assert transport.calls == []


def test_search_rooms_surfaces_risk_control_code():
    """-352 是风控，不是「没搜到」：必须抛出去让上层报 502。"""
    transport = _Transport(_Response({"code": -352, "message": "-352", "data": {}}))
    with pytest.raises(ApiChanged):
        asyncio.run(_site(transport).search_rooms("x"))


def test_search_rooms_classifies_http_failures():
    with pytest.raises(NetworkFailure):
        asyncio.run(_site(_Transport(_Response(_payload([]), status_code=502))).search_rooms("x"))
    with pytest.raises(ApiChanged):
        asyncio.run(_site(_Transport(_Response(_payload([]), status_code=412))).search_rooms("x"))


def test_search_rooms_rejects_non_json():
    with pytest.raises(ApiChanged):
        asyncio.run(_site(_Transport(_Response(text="<html>risk</html>"))).search_rooms("x"))
