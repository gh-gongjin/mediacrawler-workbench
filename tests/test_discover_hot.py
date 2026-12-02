# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""热榜域的聚合行为：正常、缓存、上游失败降级、排名变化与路由错误。"""

import asyncio

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.schemas.discover import HotItem, HotSourceStatus
from api.services.discover import hot
from api.services.discover.common import HotAdapterError, now_ts


def _item(item_id: str, rank: int, platform: str = "wb") -> HotItem:
    return HotItem(
        id=f"{platform}:{item_id}",
        platform=platform,
        rank=rank,
        title=f"title-{item_id}",
        fetched_at=now_ts(),
    )


@pytest.fixture(autouse=True)
def _clean_cache():
    hot.reset_cache()
    yield
    hot.reset_cache()


def test_get_hot_returns_items_and_ok_source(monkeypatch):
    async def fake_fetch(limit):
        return [_item("a", 1), _item("b", 2)]

    monkeypatch.setitem(hot.ADAPTERS, "wb", fake_fetch)

    result = asyncio.run(hot.get_hot("wb", 10))

    assert [item.id for item in result.items] == ["wb:a", "wb:b"]
    assert result.sources[0].status is HotSourceStatus.OK
    assert result.cached is False


def test_get_hot_uses_cache_within_ttl(monkeypatch):
    calls = {"count": 0}

    async def fake_fetch(limit):
        calls["count"] += 1
        return [_item("a", 1)]

    monkeypatch.setitem(hot.ADAPTERS, "wb", fake_fetch)

    first = asyncio.run(hot.get_hot("wb", 10))
    second = asyncio.run(hot.get_hot("wb", 10))

    assert calls["count"] == 1
    assert first.cached is False
    assert second.cached is True


def test_upstream_error_degrades_and_keeps_last_snapshot(monkeypatch):
    async def ok_fetch(limit):
        return [_item("a", 1), _item("b", 2)]

    monkeypatch.setitem(hot.ADAPTERS, "wb", ok_fetch)
    first = asyncio.run(hot.get_hot("wb", 10))
    assert len(first.items) == 2

    async def broken_fetch(limit):
        raise HotAdapterError(HotSourceStatus.ERROR, "上游 500")

    monkeypatch.setitem(hot.ADAPTERS, "wb", broken_fetch)
    hot._cache.clear()

    degraded = asyncio.run(hot.get_hot("wb", 10))

    assert [item.id for item in degraded.items] == ["wb:a", "wb:b"]
    assert degraded.sources[0].status is HotSourceStatus.ERROR
    assert degraded.sources[0].error == "上游 500"


def test_unknown_platform_is_unsupported_without_upstream(monkeypatch):
    async def fail_fetch(limit):
        raise AssertionError("不该调用上游")

    monkeypatch.setitem(hot.ADAPTERS, "ks", fail_fetch)

    result = asyncio.run(hot.get_hot("ks", 10))

    assert result.items == []
    assert result.sources[0].status is HotSourceStatus.UNSUPPORTED


def test_trend_marks_rank_changes(monkeypatch):
    async def first_fetch(limit):
        return [_item("a", 1), _item("b", 2), _item("c", 3)]

    monkeypatch.setitem(hot.ADAPTERS, "wb", first_fetch)
    asyncio.run(hot.get_hot("wb", 10))

    async def second_fetch(limit):
        return [_item("b", 1), _item("a", 2), _item("d", 3)]

    monkeypatch.setitem(hot.ADAPTERS, "wb", second_fetch)
    hot._cache.clear()

    result = asyncio.run(hot.get_hot("wb", 10))
    by_id = {item.id: item for item in result.items}

    assert by_id["wb:b"].trend == "up"
    assert by_id["wb:b"].trend_delta == 1
    assert by_id["wb:a"].trend == "down"
    assert by_id["wb:d"].trend == "new"


def test_api_rejects_unknown_platform():
    client = TestClient(app)
    response = client.get("/api/discover/hot", params={"platform": "nope"})
    assert response.status_code == 400


def test_api_returns_200_when_upstream_fails(monkeypatch):
    async def broken_fetch(limit):
        raise HotAdapterError(HotSourceStatus.ERROR, "上游超时")

    monkeypatch.setitem(hot.ADAPTERS, "wb", broken_fetch)

    client = TestClient(app)
    response = client.get("/api/discover/hot", params={"platform": "wb", "limit": 20})

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["sources"][0]["status"] == "error"
