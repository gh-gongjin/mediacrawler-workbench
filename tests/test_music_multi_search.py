# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M1 多源聚合搜索 + 行内换源：离线断言与变异电池。

不变量：单源失败不影响整批；合并打分复用 qishui 的现成函数；汽水音质未知
不参与统一排序；``enqueue`` 的 ``platform + songmid`` 去重口径不变。
测试用假 provider，不发任何网络请求、不碰 8080。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import paths
from music import service as music_service
from music.service import MusicManager

TIMEOUT = music_service.MULTI_SEARCH_TIMEOUT


def _track(
    platform: str,
    title: str,
    artist: str = "周杰伦",
    duration: int = 269,
    *,
    max_quality: str = "",
    vip: bool = False,
    album: str = "叶惠美",
    songmid: str = "",
) -> dict:
    return {
        "id": songmid or f"{platform}-{title}",
        "songmid": songmid or f"{platform}-{title}",
        "platform": platform,
        "title": title,
        "artist": artist,
        "album": album,
        "duration": duration,
        "vip": vip,
        "cover": "",
        "qualities": [],
        "max_quality": max_quality,
        "url": f"https://example.com/{platform}/{title}",
        "size": 0,
    }


class _FakeProvider:
    def __init__(self, tracks=None, *, error: Exception | None = None, delay: float = 0):
        self.tracks = tracks or []
        self.error = error
        self.delay = delay
        self.calls: list[str] = []

    async def search(self, keyword: str, page: int = 1, limit: int = 30) -> dict:
        self.calls.append(keyword)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return {
            "platform": "",
            "keyword": keyword,
            "page": page,
            "total": len(self.tracks),
            "tracks": [dict(track) for track in self.tracks],
            "notice": "",
        }


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    return MusicManager()


def _install(manager: MusicManager, **providers: _FakeProvider) -> None:
    manager._providers = dict(providers)


async def _multi(manager: MusicManager, keyword="晴天", platforms=None):
    return await manager.search_multi(platforms or ["qq", "soda", "netease"], keyword)


# ---------------------------------------------------------------- 离线断言


@pytest.mark.asyncio
async def test_multi_search_merges_sources_and_reports_status(manager):
    q = _FakeProvider([_track("qq", "晴天", max_quality="flac")])
    s = _FakeProvider([_track("soda", "晴天 (Live 版)", max_quality="320K")])
    n = _FakeProvider([_track("netease", "七里香")])
    _install(manager, qq=q, soda=s, netease=n)

    payload = await _multi(manager)

    assert payload["platform"] == "all"
    assert payload["keyword"] == "晴天"
    assert [item["platform"] for item in payload["sources"]] == ["qq", "soda", "netease"]
    assert all(item["status"] == "ok" for item in payload["sources"])
    assert [item["count"] for item in payload["sources"]] == [1, 1, 1]
    assert payload["total"] == len(payload["tracks"])
    assert all(track["group_key"] for track in payload["tracks"])
    assert q.calls == ["晴天"] and s.calls == ["晴天"] and n.calls == ["晴天"]


@pytest.mark.asyncio
async def test_single_source_timeout_is_isolated(manager, monkeypatch):
    monkeypatch.setattr(music_service, "MULTI_SEARCH_TIMEOUT", 0.05)
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天")]),
        soda=_FakeProvider([], delay=0.5),
        netease=_FakeProvider([_track("netease", "七里香")]),
    )

    payload = await _multi(manager)

    assert len(payload["tracks"]) == 2
    by_id = {item["platform"]: item for item in payload["sources"]}
    assert by_id["qq"]["status"] == "ok"
    assert by_id["netease"]["status"] == "ok"
    assert by_id["soda"]["status"] == "error"
    assert by_id["soda"]["error"]
    assert by_id["soda"]["count"] == 0


@pytest.mark.asyncio
async def test_single_source_exception_is_isolated(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天")]),
        soda=_FakeProvider(error=RuntimeError("汽水目录挂了")),
        netease=_FakeProvider([_track("netease", "七里香")]),
    )

    payload = await _multi(manager)

    assert len(payload["tracks"]) == 2
    soda = next(item for item in payload["sources"] if item["platform"] == "soda")
    assert soda["status"] == "error" and "汽水目录挂了" in soda["error"]


@pytest.mark.asyncio
async def test_same_song_folded_into_candidates(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天", max_quality="flac")]),
        soda=_FakeProvider([_track("soda", "晴天", duration=268, max_quality="320K")]),
        netease=_FakeProvider([_track("netease", "晴天", duration=270)]),
    )

    payload = await _multi(manager)

    assert len(payload["tracks"]) == 1
    main = payload["tracks"][0]
    assert main["title"] == "晴天"
    assert {c["platform"] for c in main["candidates"]} == {"soda", "netease"}
    assert all(c["group_key"] == main["group_key"] for c in main["candidates"])


@pytest.mark.asyncio
async def test_duration_gap_over_8s_is_not_folded(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天", duration=269)]),
        soda=_FakeProvider([_track("soda", "晴天", duration=60)]),
        netease=_FakeProvider([]),
    )

    payload = await _multi(manager)

    assert len(payload["tracks"]) == 2
    assert all(len(track["candidates"]) == 0 for track in payload["tracks"])


@pytest.mark.asyncio
async def test_derivative_versions_ranked_last(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天", max_quality="flac")]),
        soda=_FakeProvider(
            [
                _track("soda", "晴天 伴奏", duration=269),
                _track("soda", "晴天 (Live 版)", duration=292),
                _track("soda", "晴天 (DJ Remix)", duration=240),
            ]
        ),
        netease=_FakeProvider([]),
    )

    payload = await _multi(manager)

    assert payload["tracks"][0]["title"] == "晴天"
    assert payload["tracks"][0]["platform"] == "qq"
    assert "伴奏" in payload["tracks"][-1]["title"] or "Remix" in payload["tracks"][-1]["title"]


@pytest.mark.asyncio
async def test_soda_unknown_quality_is_not_guessed(manager):
    _install(
        manager,
        qq=_FakeProvider([]),
        soda=_FakeProvider([_track("soda", "晴天", max_quality="320K")]),
        netease=_FakeProvider([]),
    )

    payload = await _multi(manager)

    assert payload["tracks"][0]["max_quality"] == "unknown"
    assert payload["tracks"][0]["platform"] == "soda"


@pytest.mark.asyncio
async def test_vip_flag_survives_merge(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "夜曲", vip=True)]),
        soda=_FakeProvider([]),
        netease=_FakeProvider([]),
    )

    payload = await _multi(manager)

    assert payload["tracks"][0]["vip"] is True


@pytest.mark.asyncio
async def test_switch_source_ranks_candidates_from_other_platforms(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天")]),
        soda=_FakeProvider([_track("soda", "晴天 (Live 版)", duration=292)]),
        netease=_FakeProvider(
            [_track("netease", "晴天", duration=269), _track("netease", "七里香")]
        ),
    )

    payload = await manager.switch_source("qq", "晴天", "周杰伦", duration=269)

    assert payload["platform"] == "qq"
    assert [item["platform"] for item in payload["candidates"]] == ["netease"]
    assert payload["candidates"][0]["title"] == "晴天"


@pytest.mark.asyncio
async def test_switch_source_honours_target_and_survives_failure(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天")]),
        soda=_FakeProvider(error=RuntimeError("挂了")),
        netease=_FakeProvider([_track("netease", "晴天", duration=269)]),
    )

    payload = await manager.switch_source(
        "qq", "晴天", "周杰伦", duration=269, target="netease"
    )

    assert len(payload["candidates"]) == 1
    assert payload["candidates"][0]["platform"] == "netease"
    assert payload["sources"][0]["status"] == "ok"


def test_dedupe_key_unchanged(manager):
    """D1：跨平台同曲仍按 platform + songmid 去重，聚合不能悄悄改口径。"""
    assert manager._dedupe_key("qq", {"songmid": "abc"}) == "qq:abc"
    assert manager._dedupe_key("soda", {"url": "https://x/y"}) == "soda:https://x/y"


@pytest.mark.asyncio
async def test_unknown_platform_is_reported_not_crashing(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天")]),
        soda=_FakeProvider([]),
        netease=_FakeProvider([]),
    )

    payload = await _multi(manager, platforms=["qq", "kugou"])

    assert len(payload["tracks"]) == 1
    assert any(item["status"] == "error" for item in payload["sources"])


@pytest.mark.asyncio
async def test_empty_keyword_returns_empty_batch(manager):
    _install(
        manager,
        qq=_FakeProvider([_track("qq", "晴天")]),
        soda=_FakeProvider([]),
        netease=_FakeProvider([]),
    )

    payload = await _multi(manager, keyword="   ")

    assert payload["tracks"] == []
    assert payload["total"] == 0


# ---------------------------------------------------------------- 路由接线


def test_search_route_dispatches_to_multi(monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routers import music as music_routes

    class _RouteManager:
        async def search(self, *args, **kwargs):
            raise AssertionError("带 platforms 时不该走单源搜索")

        async def search_multi(self, ids, keyword, page, limit):
            return {
                "platform": "all",
                "keyword": keyword,
                "page": page,
                "total": 1,
                "tracks": [
                    {
                        **_track("qq", "晴天"),
                        "candidates": [_track("netease", "晴天")],
                        "group_key": "晴天|周杰伦",
                        "match_score": 241.0,
                    }
                ],
                "notice": "",
                "sources": [
                    {"platform": "qq", "status": "ok", "count": 1, "error": ""},
                    {
                        "platform": "netease",
                        "status": "error",
                        "count": 0,
                        "error": "搜索超时（12 秒）",
                    },
                ],
            }

    monkeypatch.setattr(music_routes, "music_manager", _RouteManager())
    response = TestClient(app).get(
        "/api/music/search",
        params={"platform": "qq", "q": "晴天", "platforms": "qq,netease"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["platform"] == "all"
    assert payload["sources"][1]["status"] == "error"
    assert payload["tracks"][0]["candidates"][0]["platform"] == "netease"
    assert payload["tracks"][0]["group_key"] == "晴天|周杰伦"


def test_switch_source_route_returns_candidates(monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routers import music as music_routes

    class _RouteManager:
        async def switch_source(self, platform, name, artist, duration, target):
            return {
                "platform": platform,
                "name": name,
                "artist": artist,
                "target": target,
                "total": 1,
                "candidates": [_track("netease", name, duration=duration)],
                "sources": [],
            }

    monkeypatch.setattr(music_routes, "music_manager", _RouteManager())
    response = TestClient(app).get(
        "/api/music/switch-source",
        params={
            "platform": "qq",
            "name": "晴天",
            "artist": "周杰伦",
            "duration": 269,
            "target": "netease",
        },
    )

    assert response.status_code == 200
    assert response.json()["candidates"][0]["platform"] == "netease"
