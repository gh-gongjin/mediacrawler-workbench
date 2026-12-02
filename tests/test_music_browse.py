# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2-a 榜单 / 分类歌单入口：静态链接表、白名单、三个只读接口与变异点。

内置链接表是纯数据，测试里不发起任何平台网络请求；链接能不能被
``provider.resolve()`` 消费，改用 provider 自己的链接匹配正则来验证。
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import music as music_routes
from music import browse
from music.providers.netease import _match_target
from music.providers.qq import _URL_PATTERNS
from music.service import MusicManager


# ---------------------------------------------------------------- 链接表契约


def _qq_kind(url: str) -> str:
    for pattern, kind in _URL_PATTERNS:
        if re.search(pattern, url):
            return kind
    return ""


def test_every_entry_has_a_resolvable_platform_url():
    """每个入口的 URL 必须能被对应 provider 的 resolve() 正则识别。"""
    assert browse.ENTRIES
    for entry in browse.ENTRIES:
        assert entry["platform"] in browse.BROWSE_PLATFORMS
        assert entry["entry_id"].startswith(entry["platform"] + "-")
        assert entry["name"].strip()
        assert entry["category"] in dict(browse.CATEGORIES)
        assert entry["kind"] in ("toplist", "playlist")
        url = entry["url"]
        assert url.startswith("https://")
        if entry["platform"] == "qq":
            assert url.startswith("https://y.qq.com/n/ryqq/")
            assert _qq_kind(url) in ("toplist", "playlist")
        else:
            assert url.startswith("https://music.163.com/#/playlist?id=")
            kind, ident = _match_target(url)
            assert kind == "playlist"
            assert ident.isdigit()


def test_entry_ids_are_unique_and_urls_are_whitelisted():
    ids = [item["entry_id"] for item in browse.ENTRIES]
    assert len(ids) == len(set(ids))
    urls = [item["url"] for item in browse.ENTRIES]
    assert len(urls) == len(set(urls))
    for url in urls:
        assert browse.is_whitelisted_url(url)
    # 外部传入的任意地址不能被当成内置入口
    assert not browse.is_whitelisted_url("https://example.com/playlist?id=1")
    assert not browse.is_whitelisted_url("https://y.qq.com/n/ryqq/singer/002J4UUk29y8BY")
    assert not browse.is_whitelisted_url("file:///etc/passwd")


def test_soda_is_never_in_the_browse_table():
    assert "soda" not in browse.BROWSE_PLATFORMS
    assert all(item["platform"] != "soda" for item in browse.ENTRIES)


def test_browse_module_does_not_do_network_io():
    import inspect

    source = inspect.getsource(browse)
    assert "httpx" not in source
    assert "requests" not in source
    assert "aiohttp" not in source


# ---------------------------------------------------------------- 三个纯函数


def test_toplists_only_returns_toplist_entries():
    payload = browse.toplists("all")
    assert payload["platform"] == "all"
    assert payload["total"] == len(payload["items"]) > 0
    assert all(item["kind"] == "toplist" for item in payload["items"])
    assert {item["platform"] for item in payload["items"]} == set(browse.BROWSE_PLATFORMS)


def test_toplists_filters_by_platform():
    qq = browse.toplists("qq")
    ne = browse.toplists("netease")
    assert qq["total"] > 0 and ne["total"] > 0
    assert all(item["platform"] == "qq" for item in qq["items"])
    assert all(item["platform"] == "netease" for item in ne["items"])
    assert qq["total"] + ne["total"] == browse.toplists("all")["total"]


def test_soda_and_unknown_platform_return_empty_with_note():
    for platform in ("soda", "unknown"):
        assert browse.toplists(platform)["items"] == []
        assert browse.toplists(platform)["note"]
        assert browse.playlist_categories(platform)["categories"] == []
        assert browse.playlist_categories(platform)["note"]
        assert browse.category_playlists(platform, "hot")["items"] == []
        assert browse.category_playlists(platform, "hot")["note"]


def test_empty_platform_defaults_to_all():
    assert browse.toplists("") == browse.toplists("all")
    assert browse.playlist_categories("") == browse.playlist_categories("all")
    assert browse.category_playlists("", "hot") == browse.category_playlists("all", "hot")


def test_categories_count_matches_category_playlists():
    for platform in ("all", "qq", "netease"):
        cats = browse.playlist_categories(platform)
        assert cats["total"] == len(cats["categories"])
        for cat in cats["categories"]:
            listed = browse.category_playlists(platform, cat["id"], limit=999)
            assert cat["count"] == listed["total"]
            assert all(item["category"] == cat["id"] for item in listed["items"])


def test_category_playlists_filters_category_and_platform():
    payload = browse.category_playlists("qq", "hot")
    assert payload["platform"] == "qq"
    assert payload["category"] == "hot"
    assert all(item["platform"] == "qq" for item in payload["items"])
    assert all(item["category"] == "hot" for item in payload["items"])
    assert browse.category_playlists("all", "no-such-category")["items"] == []
    assert browse.category_playlists("all", "no-such-category")["note"]


def test_category_playlists_clamps_limit():
    full = browse.category_playlists("all", "style", limit=999)
    assert 0 < browse.DEFAULT_LIMIT <= 60
    assert browse.category_playlists("all", "style", limit=0)["total"] == min(
        full["total"], browse.DEFAULT_LIMIT
    )
    assert len(browse.category_playlists("all", "style", limit=2)["items"]) == min(
        full["total"], 2
    )
    assert browse.category_playlists("all", "style", limit=-5)["items"]


def test_limit_is_capped_even_with_a_large_table(monkeypatch):
    """表里条目远多于 MAX_LIMIT 时，limit 必须被截断，不能一次吐出整张表。"""
    template = browse.ENTRIES[0]
    big = tuple(
        {**template, "entry_id": f"stress-{i}", "url": f"{template['url']}?x={i}"}
        for i in range(browse.MAX_LIMIT + 25)
    )
    monkeypatch.setattr(browse, "ENTRIES", big)
    assert len(browse.category_playlists("all", template["category"], limit=999)["items"]) == browse.MAX_LIMIT
    assert len(browse.category_playlists("all", template["category"], limit=0)["items"]) == browse.DEFAULT_LIMIT
    assert len(browse.category_playlists("all", template["category"], limit=-5)["items"]) == browse.DEFAULT_LIMIT


def test_all_entries_are_reachable_through_some_category():
    reachable = set()
    for cat in dict(browse.CATEGORIES):
        for item in browse.category_playlists("all", cat, limit=999)["items"]:
            reachable.add(item["entry_id"])
    assert reachable == {item["entry_id"] for item in browse.ENTRIES}


def test_results_are_defensive_copies():
    payload = browse.toplists("all")
    original_name = payload["items"][0]["name"]
    payload["items"].clear()
    payload = browse.toplists("all")
    assert payload["items"]
    # 改一行返回值不能污染静态表：下一次查询必须还是原值
    payload["items"][0]["name"] = "TAMPERED"
    payload["items"][0]["url"] = "https://example.com/tampered"
    fresh = browse.toplists("all")["items"][0]
    assert fresh["name"] == original_name
    assert browse.is_whitelisted_url(fresh["url"])
    assert all(set(item) == set(browse.ENTRY_FIELDS) for item in browse.ENTRIES)


# ---------------------------------------------------------------- Manager / 路由


@pytest.fixture
def manager():
    # 三个浏览方法只读静态表，不需要构造队列 / 索引 / 歌单存储
    return object.__new__(MusicManager)


def test_manager_browse_methods_delegate_to_static_table(manager):
    assert manager.toplists("qq") == browse.toplists("qq")
    assert manager.playlist_categories("all") == browse.playlist_categories("all")
    assert manager.category_playlists("netease", "hot", 3) == browse.category_playlists(
        "netease", "hot", 3
    )


class _BrowseManager:
    def toplists(self, platform):
        return browse.toplists(platform)

    def playlist_categories(self, platform):
        return browse.playlist_categories(platform)

    def category_playlists(self, platform, category, limit):
        return browse.category_playlists(platform, category, limit)

    async def resolve(self, platform, url):
        return {"platform": platform, "url": url, "kind": "toplist", "tracks": []}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(music_routes, "music_manager", _BrowseManager())
    return TestClient(app)


def test_toplists_route(client):
    response = client.get("/api/music/toplists", params={"platform": "qq"})
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "qq"
    assert body["total"] == len(body["items"]) > 0
    assert body["items"][0]["url"].startswith("https://y.qq.com/n/ryqq/toplist/")


def test_playlist_categories_route(client):
    response = client.get("/api/music/playlist-categories", params={"platform": "all"})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == len(body["categories"]) > 0
    assert body["categories"][0]["count"] >= 0


def test_category_playlists_route_passes_params(client):
    response = client.get(
        "/api/music/category-playlists",
        params={"platform": "qq", "category": "hot", "limit": 2},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "qq"
    assert body["category"] == "hot"
    assert len(body["items"]) == 2
    assert body["note"] == ""


def test_soda_routes_are_empty_but_not_errors(client):
    for path in ("/api/music/toplists", "/api/music/playlist-categories"):
        response = client.get(path, params={"platform": "soda"})
        assert response.status_code == 200
        assert response.json()["note"]
    response = client.get(
        "/api/music/category-playlists", params={"platform": "soda", "category": "hot"}
    )
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_browse_url_feeds_resolve_through_the_existing_route(client, monkeypatch):
    """入口点开走的是既有 /music/resolve，provider 收到的就是表里的 URL。"""
    seen: list[tuple[str, str]] = []

    async def _resolve(self, platform, url):
        seen.append((platform, url))
        return {
            "platform": platform,
            "kind": "toplist",
            "title": "榜单",
            "total": 1,
            "tracks": [
                {
                    "id": "x",
                    "songmid": "x",
                    "platform": platform,
                    "title": "晴天",
                    "vip": False,
                }
            ],
        }

    monkeypatch.setattr(_BrowseManager, "resolve", _resolve)
    entry = browse.toplists("qq")["items"][0]
    response = client.post(
        "/api/music/resolve", json={"platform": "qq", "url": entry["url"]}
    )
    assert response.status_code == 200
    assert seen == [("qq", entry["url"])]
    assert response.json()["tracks"][0]["title"] == "晴天"
