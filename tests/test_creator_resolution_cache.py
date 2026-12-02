# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Local nickname -> sec_uid cache and its use by the Douyin resolver."""

import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import douyin_resolver
from media_platform.douyin.exception import DouYinSearchBlocked
from tools import creator_resolution_cache as cache

SEC_UID = "MS4wLjABAAAAcachedcreator000000000000000000000000"
OTHER_SEC = "MS4wLjABAAAAothercreator0000000000000000000000000"


@pytest.fixture()
def cache_env(tmp_path, monkeypatch):
    cache_path = tmp_path / "creator_resolutions.json"
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    monkeypatch.setattr(cache, "CACHE_PATH", cache_path)
    monkeypatch.setattr(cache, "LOG_DIR", log_dir)
    return cache_path, log_dir


def test_remember_then_lookup_by_nickname_and_alias(cache_env):
    cache.remember("dy", "露露吃饱了", SEC_UID, "露露吃饱了", aliases=["lulu_eat"])

    assert cache.lookup("dy", "露露吃饱了")["sec_uid"] == SEC_UID
    assert cache.lookup("dy", "LULU_EAT")["sec_uid"] == SEC_UID
    assert cache.lookup("xhs", "露露吃饱了") is None


def test_lookup_is_whitespace_and_case_insensitive(cache_env):
    cache.remember("dy", "Lulu Eat", SEC_UID, "Lulu Eat")

    assert cache.lookup("dy", "  lulu eat ")["sec_uid"] == SEC_UID


def test_lookup_backfills_from_crawl_logs(cache_env):
    cache_path, log_dir = cache_env
    line = json.dumps(
        {
            "id": 29,
            "timestamp": "19:00:18",
            "level": "info",
            "message": "2026-10-24 19:00:18 media-workbench INFO (core.py:389) - "
            "[DouYinCrawler.resolve_creator_id] Resolved '露露吃饱了' -> "
            f"露露吃饱了. ({SEC_UID})",
        },
        ensure_ascii=False,
    )
    (log_dir / "run1.log").write_text(line + "\n", encoding="utf-8")

    record = cache.lookup("dy", "露露吃饱了")

    assert record["sec_uid"] == SEC_UID
    assert json.loads(cache_path.read_text(encoding="utf-8"))["dy:露露吃饱了"]["sec_uid"] == SEC_UID


def test_corrupt_cache_is_treated_as_empty(cache_env):
    cache_path, _ = cache_env
    cache_path.write_text("{not json", encoding="utf-8")

    assert cache.lookup("dy", "nobody") is None
    cache.remember("dy", "nobody", OTHER_SEC)
    assert cache.lookup("dy", "nobody")["sec_uid"] == OTHER_SEC


@pytest.mark.asyncio
async def test_resolve_creator_uses_cache_before_search(cache_env, monkeypatch):
    cache.remember("dy", "露露吃饱了", SEC_UID, "露露吃饱了")

    def no_browser():
        raise AssertionError("browser must not open when the cache has the creator")

    monkeypatch.setattr(douyin_resolver, "open_douyin_search_browser", no_browser)

    sec_uid, nickname = await douyin_resolver._resolve_creator("露露吃饱了")

    assert sec_uid == SEC_UID
    assert nickname == "露露吃饱了"


def _candidate(sec_uid: str, nickname: str, unique_id: str = "") -> dict:
    return {
        "sec_uid": sec_uid,
        "nickname": nickname,
        "unique_id": unique_id,
        "short_id": "",
        "follower_count": 0,
        "aweme_count": 0,
        "avatar": "",
    }


@pytest.mark.asyncio
async def test_resolve_creator_searches_the_page_and_keeps_the_exact_match(
    cache_env, monkeypatch
):
    @asynccontextmanager
    async def fake_browser():
        yield object()

    async def fake_search(page, keyword):
        assert keyword == "露露吃饱了"
        return [
            _candidate(OTHER_SEC, "另一个账号"),
            _candidate(SEC_UID, "露露吃饱了", "lulu_eat"),
        ]

    monkeypatch.setattr(douyin_resolver, "open_douyin_search_browser", fake_browser)
    monkeypatch.setattr(douyin_resolver, "search_users_by_page", fake_search)

    sec_uid, nickname = await douyin_resolver._resolve_creator("露露吃饱了")

    assert sec_uid == SEC_UID
    assert nickname == "露露吃饱了"
    assert cache.lookup("dy", "露露吃饱了")["sec_uid"] == SEC_UID
    assert cache.lookup("dy", "lulu_eat")["sec_uid"] == SEC_UID


@pytest.mark.asyncio
async def test_resolve_creator_reports_a_blocked_search(cache_env, monkeypatch):
    @asynccontextmanager
    async def fake_browser():
        yield object()

    async def fake_search(page, keyword):
        raise DouYinSearchBlocked("抖音搜索触发了安全验证，请稍后再试")

    monkeypatch.setattr(douyin_resolver, "open_douyin_search_browser", fake_browser)
    monkeypatch.setattr(douyin_resolver, "search_users_by_page", fake_search)

    with pytest.raises(ValueError) as excinfo:
        await douyin_resolver._resolve_creator("露露吃饱了")

    assert "安全验证" in str(excinfo.value)


def test_creator_alias_endpoint_writes_cache(cache_env):
    response = TestClient(app).post(
        "/api/crawler/creator-aliases",
        json={
            "platform": "dy",
            "query": "露露吃饱了",
            "sec_uid": SEC_UID,
            "nickname": "露露吃饱了",
            "unique_id": "lulu_eat",
            "short_id": "",
        },
    )

    assert response.status_code == 200
    assert response.json()["creator_id"] == SEC_UID
    assert cache.lookup("dy", "露露吃饱了")["sec_uid"] == SEC_UID
    assert cache.lookup("dy", "lulu_eat")["sec_uid"] == SEC_UID


def test_creator_alias_endpoint_rejects_other_platforms(cache_env):
    response = TestClient(app).post(
        "/api/crawler/creator-aliases",
        json={"platform": "xhs", "query": "露露", "sec_uid": SEC_UID},
    )

    assert response.status_code == 400


@pytest.mark.asyncio
async def test_resolve_creators_skips_browser_when_all_cached(cache_env, monkeypatch):
    cache.remember("dy", "露露吃饱了", SEC_UID, "露露吃饱了")

    def no_browser():
        raise AssertionError("browser must not open when every query is cached")

    monkeypatch.setattr(douyin_resolver, "open_douyin_client", no_browser)

    results = await douyin_resolver.resolve_douyin_creators(["露露吃饱了"])

    assert results == [
        {
            "query": "露露吃饱了",
            "candidates": [
                {
                    "sec_uid": SEC_UID,
                    "nickname": "露露吃饱了",
                    "unique_id": "",
                    "short_id": "",
                    "follower_count": 0,
                    "aweme_count": 0,
                    "avatar": "",
                }
            ],
            "error": None,
        }
    ]
