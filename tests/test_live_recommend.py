# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""直播平台热门推荐加载单元测试与 API 测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from api.routers.live import router as live_router  # noqa: E402
from api.services.live_sites import registry  # noqa: E402
from api.services.live_sites.sites.acfun import AcfunSite  # noqa: E402
from api.services.live_sites.sites.cc import CcSite  # noqa: E402
from api.services.live_sites.sites.douyin import DouyinSite  # noqa: E402


class _FakeHeaders:
    def __init__(self, data: dict) -> None:
        self._data = data

    def get(self, key: str, default: str = "") -> str:
        return str(self._data.get(key.lower(), default))

    def get_list(self, key: str) -> list[str]:
        val = self._data.get(key.lower())
        if isinstance(val, list):
            return val
        return [str(val)] if val else []


class _FakeTransport:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.urls: list[str] = []

    async def get(self, url: str, headers: dict | None = None, **kwargs):
        self.urls.append(url)
        status, text, resp_headers = self._handler(url)
        return SimpleNamespace(
            status_code=status,
            text=text,
            headers=_FakeHeaders(resp_headers or {}),
        )


@pytest.mark.asyncio
async def test_douyin_get_recommend_rooms_and_pagination() -> None:
    def handler(url: str):
        if "from_nav=1" in url:
            return 200, "<html></html>", {"set-cookie": ["ttwid=abc123; Path=/"]}
        payload = {
            "data": {
                "data": [
                    {
                        "web_rid": "123456789",
                        "partition": {"title": "游戏"},
                        "sub_partition": {"title": "王者荣耀"},
                        "room": {
                            "title": "晚间冲分直播",
                            "cover": {"url_list": ["https://img.example.com/dy1.jpg"]},
                            "owner": {"nickname": "测试主播A", "web_rid": "123456789"},
                            "room_view_stats": {"display_value": 12800},
                        },
                    }
                ]
            }
        }
        return 200, json.dumps(payload, ensure_ascii=False), {}

    transport = _FakeTransport(handler)
    site = DouyinSite(transport=transport)
    items_p1 = await site.get_recommend_rooms(page=1)
    assert len(items_p1) == 1
    assert items_p1[0] == {
        "platform": "douyin",
        "room_id": "123456789",
        "anchor_name": "测试主播A",
        "title": "晚间冲分直播",
        "cover": "https://img.example.com/dy1.jpg",
        "online": 12800,
        "area": "王者荣耀",
    }
    assert "offset=0" in transport.urls[-1]

    await site.get_recommend_rooms(page=2, category_id="4:102")
    assert "offset=15" in transport.urls[-1]
    assert "partition_type=4" in transport.urls[-1]
    assert "partition=102" in transport.urls[-1]


@pytest.mark.asyncio
async def test_douyin_get_categories_parses_and_caches() -> None:
    html = (
        r'{\"partition\":{\"id_str\":\"103\",\"type\":4,\"title\":\"游戏\"}}'
        r'{\"partition\":{\"id_str\":\"102\",\"type\":4,\"title\":\"音乐\"}}'
        r'{\"partition\":{\"id_str\":\"1010045\",\"type\":1,\"title\":\"王者荣耀\"}}'
    )
    transport = _FakeTransport(lambda _u: (200, html, {"set-cookie": ["ttwid=abc; Path=/"]}))
    site = DouyinSite(transport=transport)
    cats = await site.get_categories()
    assert cats == [
        {"id": "4:103", "name": "游戏"},
        {"id": "4:102", "name": "音乐"},
        {"id": "1:1010045", "name": "王者荣耀"},
    ]
    cats_again = await site.get_categories()
    assert cats_again == cats
    assert len(transport.urls) == 1


@pytest.mark.asyncio
async def test_acfun_and_cc_get_recommend_rooms() -> None:
    acfun_payload = {
        "liveList": [
            {
                "authorId": 8888,
                "title": "AcFun 动画杂谈",
                "coverUrls": ["https://img.example.com/ac1.jpg"],
                "onlineCount": 3210,
                "user": {"id": 8888, "name": "AC主播"},
                "type": {"name": "二次元"},
            }
        ]
    }
    acfun = AcfunSite(transport=_FakeTransport(lambda _u: (200, json.dumps(acfun_payload), {})))
    ac_items = await acfun.get_recommend_rooms(page=1)
    assert len(ac_items) == 1
    assert ac_items[0]["platform"] == "acfun"
    assert ac_items[0]["room_id"] == "8888"
    assert ac_items[0]["anchor_name"] == "AC主播"
    assert ac_items[0]["online"] == 3210

    cc_payload = {
        "lives": [
            {
                "ccid": "9999",
                "nickname": "CC主播",
                "title": "CC 赛事解说",
                "cover": "https://img.example.com/cc1.jpg",
                "visitor": 45600,
                "gamename": "梦幻西游",
            }
        ]
    }
    cc = CcSite(transport=_FakeTransport(lambda _u: (200, json.dumps(cc_payload), {})))
    cc_items = await cc.get_recommend_rooms(page=1)
    assert len(cc_items) == 1
    assert cc_items[0]["platform"] == "cc"
    assert cc_items[0]["room_id"] == "9999"
    assert cc_items[0]["area"] == "梦幻西游"
    assert cc_items[0]["online"] == 45600


def test_registry_recommend_capabilities_and_router(monkeypatch: pytest.MonkeyPatch) -> None:
    for pid in ("douyin", "bilibili", "douyu", "huya", "acfun", "cc"):
        caps = registry.capabilities(pid)
        assert "recommend" in caps, f"{pid} should support recommend capability"

    fake_items = [
        {
            "platform": "douyin",
            "room_id": "1001",
            "anchor_name": "主播",
            "title": "热门标题",
            "cover": "https://img.example.com/c.jpg",
            "online": 5000,
            "area": "聊天",
        }
    ]
    adapter = registry.get("douyin")
    assert adapter is not None

    async def fake_rec(page: int = 1):
        return fake_items

    monkeypatch.setattr(adapter, "get_recommend_rooms", fake_rec)

    app = FastAPI()
    app.include_router(live_router, prefix="/api")
    client = TestClient(app)

    ok_resp = client.get("/api/live/platforms/douyin/recommend?page=1")
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["platform"] == "douyin"
    assert body["page"] == 1
    assert body["has_more"] is True
    assert body["items"] == fake_items

    bad_resp = client.get("/api/live/platforms/unknown_site/recommend")
    assert bad_resp.status_code == 400
    assert bad_resp.json()["detail"]["code"] == "platform_not_implemented"

    for pid in ("douyin", "bilibili", "douyu", "huya", "acfun", "cc"):
        caps = registry.capabilities(pid)
        assert "categories" in caps, f"{pid} should support categories capability"

    seen_calls: list[tuple[int, str]] = []

    async def fake_rec_cat(page: int = 1, category_id: str = ""):
        seen_calls.append((page, category_id))
        return fake_items

    async def fake_cats():
        return [{"id": "4:102", "name": "音乐"}]

    monkeypatch.setattr(adapter, "get_recommend_rooms", fake_rec_cat)
    monkeypatch.setattr(adapter, "get_categories", fake_cats)

    cat_resp = client.get("/api/live/platforms/douyin/categories")
    assert cat_resp.status_code == 200
    assert cat_resp.json() == {"platform": "douyin", "items": [{"id": "4:102", "name": "音乐"}]}

    rec_cat_resp = client.get("/api/live/platforms/douyin/recommend?page=2&category=4:102")
    assert rec_cat_resp.status_code == 200
    assert rec_cat_resp.json()["category"] == "4:102"
    assert seen_calls == [(2, "4:102")]
