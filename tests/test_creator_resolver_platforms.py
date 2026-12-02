# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Platform dispatch for creator resolution: Douyin and Bilibili."""

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import crawler as crawler_router
from api.services import creator_resolver

SEC_UID = "MS4wLjABAAAAcachedcreator000000000000000000000000"
BILI_MID = "546195"
WBI_KEYS = ("0123456789abcdef0123456789abcdef", "fedcba9876543210fedcba9876543210")


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _FakeHttpClient:
    def __init__(self, payload, calls):
        self._payload = payload
        self._calls = calls

    async def get(self, url, timeout=None):
        self._calls.append(url)
        return _FakeResponse(self._payload)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _patch_http(monkeypatch, payload, calls):
    def factory(*args, **kwargs):
        return _FakeHttpClient(payload, calls)

    monkeypatch.setattr(creator_resolver, "make_async_client", factory)


def test_candidate_shape_is_shared_across_platforms():
    item = creator_resolver._candidate(BILI_MID, "老番茄", follower_count=7)

    assert item["creator_id"] == BILI_MID
    assert item["sec_uid"] == ""
    assert item["follower_count"] == 7


def test_sort_candidates_puts_the_exact_name_first():
    items = [
        creator_resolver._candidate("2", "老番茄的小号"),
        creator_resolver._candidate("1", "老番茄"),
    ]

    ordered = creator_resolver._sort_candidates(items, "老番茄")

    assert [item["creator_id"] for item in ordered] == ["1", "2"]


@pytest.mark.asyncio
async def test_bilibili_search_maps_user_fields(monkeypatch):
    payload = {
        "code": 0,
        "data": {
            "result": [
                {
                    "mid": 546195,
                    "uname": "老番茄",
                    "fans": 20861005,
                    "videos": 512,
                    "upic": "//i0.hdslb.com/bfs/face/x.jpg",
                },
                {
                    "mid": 7,
                    "uname": "老番茄的小号",
                    "fans": 10,
                    "videos": 1,
                    "upic": "",
                },
            ]
        },
    }
    calls = []
    _patch_http(monkeypatch, payload, calls)

    candidates = await creator_resolver._search_bilibili_users("老番茄", WBI_KEYS)

    assert [item["creator_id"] for item in candidates] == ["546195", "7"]
    assert candidates[0]["nickname"] == "老番茄"
    assert candidates[0]["follower_count"] == 20861005
    assert candidates[0]["aweme_count"] == 512
    assert candidates[0]["avatar"] == "https://i0.hdslb.com/bfs/face/x.jpg"


@pytest.mark.asyncio
async def test_bilibili_search_rejects_non_zero_code(monkeypatch):
    calls = []
    _patch_http(monkeypatch, {"code": -412, "message": "请求被拦截"}, calls)

    with pytest.raises(RuntimeError, match="请求被拦截"):
        await creator_resolver._search_bilibili_users("老番茄", WBI_KEYS)


@pytest.mark.asyncio
async def test_bilibili_reuses_pinned_mapping_without_searching(monkeypatch):
    monkeypatch.setattr(
        creator_resolver,
        "lookup_creator",
        lambda platform, query: (
            {"sec_uid": BILI_MID, "nickname": "老番茄"}
            if (platform, query) == ("bili", "老番茄")
            else None
        ),
    )

    async def no_keys():
        raise AssertionError("search must not run for a pinned creator")

    monkeypatch.setattr(creator_resolver, "_bilibili_wbi_keys", no_keys)

    results = await creator_resolver.resolve_creators("bili", ["老番茄"])

    assert results[0]["error"] is None
    assert results[0]["candidates"][0]["creator_id"] == BILI_MID


@pytest.mark.asyncio
async def test_dispatch_douyin_backfills_creator_id(monkeypatch):
    seen = []

    async def fake_douyin(queries):
        seen.extend(queries)
        return [
            {
                "query": queries[0],
                "candidates": [{"sec_uid": SEC_UID, "nickname": "露露"}],
                "error": None,
            }
        ]

    monkeypatch.setattr(creator_resolver, "resolve_douyin_creators", fake_douyin)

    results = await creator_resolver.resolve_creators("dy", [" 露露 ", "露露", ""])

    assert seen == ["露露"]
    assert results[0]["candidates"][0]["creator_id"] == SEC_UID
    assert results[0]["candidates"][0]["sec_uid"] == SEC_UID


@pytest.mark.asyncio
async def test_dispatch_rejects_platforms_without_user_search():
    with pytest.raises(ValueError):
        await creator_resolver.resolve_creators("xhs", ["某个人"])


def test_resolve_route_accepts_bilibili(monkeypatch):
    async def fake_resolve(platform, queries):
        assert platform == "bili"
        return [
            {
                "query": query,
                "candidates": [
                    {
                        "creator_id": BILI_MID,
                        "sec_uid": "",
                        "nickname": "老番茄",
                    }
                ],
                "error": None,
            }
            for query in queries
        ]

    monkeypatch.setattr(creator_resolver, "resolve_creators", fake_resolve)
    client = TestClient(app)

    response = client.post(
        "/api/crawler/resolve-creators",
        json={"platform": "bili", "queries": ["老番茄"]},
    )

    assert response.status_code == 200
    candidate = response.json()["results"][0]["candidates"][0]
    assert candidate["creator_id"] == BILI_MID


def test_resolve_route_rejects_platform_without_user_search():
    client = TestClient(app)

    response = client.post(
        "/api/crawler/resolve-creators",
        json={"platform": "xhs", "queries": ["某个人"]},
    )

    assert response.status_code == 400


def test_resolve_route_rejects_zhihu():
    client = TestClient(app)

    response = client.post(
        "/api/crawler/resolve-creators",
        json={"platform": "zhihu", "queries": ["某个人"]},
    )

    assert response.status_code == 400


def test_alias_route_accepts_creator_id_for_bilibili(monkeypatch):
    recorded = []
    monkeypatch.setattr(
        crawler_router,
        "remember_creator",
        lambda platform, query, creator_id, nickname, aliases=(): recorded.append(
            (platform, query, creator_id, nickname, tuple(aliases))
        ),
    )
    client = TestClient(app)

    response = client.post(
        "/api/crawler/creator-aliases",
        json={
            "platform": "bili",
            "query": "老番茄",
            "creator_id": BILI_MID,
            "nickname": "老番茄",
        },
    )

    assert response.status_code == 200
    assert response.json()["creator_id"] == BILI_MID
    assert recorded[0][:3] == ("bili", "老番茄", BILI_MID)


def test_alias_route_still_accepts_douyin_sec_uid(monkeypatch):
    recorded = []
    monkeypatch.setattr(
        crawler_router,
        "remember_creator",
        lambda platform, query, creator_id, nickname, aliases=(): recorded.append(
            (platform, creator_id)
        ),
    )
    client = TestClient(app)

    response = client.post(
        "/api/crawler/creator-aliases",
        json={"platform": "dy", "query": "露露", "sec_uid": SEC_UID},
    )

    assert response.status_code == 200
    assert recorded[0] == ("dy", SEC_UID)
