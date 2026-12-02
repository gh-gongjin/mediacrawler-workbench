# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""收藏创作者的未读角标：作品发布时间晚于「上次查看」才算新。"""

import time

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import creators as creators_router
from api.services import creator_favorites, creator_read_state

HASH = "d501bd13e40326a1"
CID = "MS4wLjABAAAAtestcreator"
BASE = 1_700_000_000


def _note(
    note_id: str,
    creator_hash: str = HASH,
    platform: str = "dy",
    published_at: int | None = BASE,
) -> dict:
    return {
        "id": note_id,
        "platform": platform,
        "title": f"作品 {note_id}",
        "published_at": published_at,
        "raw": {"creator_hash": creator_hash},
    }


def _favorite(**overrides) -> dict:
    row = {
        "platform": "dy",
        "creator_id": CID,
        "nickname": "测试创作者",
        "creator_hash": HASH,
        "position": 0,
    }
    row.update(overrides)
    return row


def _setup(monkeypatch, tmp_path, notes: dict, favorites: list[dict], hash_lookup: str = HASH):
    monkeypatch.setattr(creator_read_state, "STATE_PATH", tmp_path / "creator_read_state.json")
    monkeypatch.setattr(
        creators_router, "_collect_records", lambda: {"note": notes, "comment": {}}
    )
    monkeypatch.setattr(creator_favorites, "load_favorites", lambda platform=None: list(favorites))
    monkeypatch.setattr(creator_favorites, "get_creator_hash", lambda platform, cid: hash_lookup)


def _list_row() -> dict:
    response = TestClient(app).get("/api/creators/favorites")
    assert response.status_code == 200
    rows = response.json()["favorites"]
    assert len(rows) == 1
    return rows[0]


def _mark_read(platform: str = "dy", creator_id: str = CID):
    return TestClient(app).post(
        "/api/creators/favorites/read",
        json={"platform": platform, "creator_id": creator_id},
    )


def test_all_posts_are_unread_before_first_open(monkeypatch, tmp_path):
    notes = {
        "dy:1": _note("1", published_at=BASE),
        "dy:2": _note("2", published_at=BASE + 100),
        "dy:3": _note("3", published_at=BASE + 200),
        "dy:4": _note("4", creator_hash="ffffffffffffffff"),
    }
    _setup(monkeypatch, tmp_path, notes, [_favorite()])

    row = _list_row()

    assert row["unread_count"] == 3
    assert row["latest_unread_at"] == BASE + 200


def test_opening_the_creator_clears_the_badge(monkeypatch, tmp_path):
    notes = {"dy:1": _note("1"), "dy:2": _note("2", published_at=BASE + 50)}
    _setup(monkeypatch, tmp_path, notes, [_favorite()])
    assert _list_row()["unread_count"] == 2

    response = _mark_read()

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert _list_row()["unread_count"] == 0


def test_only_posts_after_the_mark_are_unread(monkeypatch, tmp_path):
    notes = {"dy:1": _note("1")}
    _setup(monkeypatch, tmp_path, notes, [_favorite()])
    _mark_read()

    future = int(time.time()) + 60
    notes["dy:2"] = _note("2", published_at=future)

    row = _list_row()

    assert row["unread_count"] == 1
    assert row["latest_unread_at"] == future


def test_seen_mark_never_moves_backwards(monkeypatch, tmp_path):
    monkeypatch.setattr(creator_read_state, "STATE_PATH", tmp_path / "creator_read_state.json")

    # 先落一个比现在更晚的水位，再拿小值覆盖：水位只能前进。
    future = int(time.time()) + 3600
    first = creator_read_state.mark_read("dy", CID, future)
    second = creator_read_state.mark_read("dy", CID, 0)

    assert first == future
    assert second == first
    assert creator_read_state.get_seen("dy", CID) == first


def test_favorite_without_hash_shows_no_badge(monkeypatch, tmp_path):
    notes = {"dy:1": _note("1")}
    _setup(
        monkeypatch,
        tmp_path,
        notes,
        [_favorite(creator_hash="")],
        hash_lookup="",
    )

    row = _list_row()

    assert row["unread_count"] == 0
    assert row["latest_unread_at"] == 0


def test_other_platform_posts_do_not_leak_into_the_badge(monkeypatch, tmp_path):
    notes = {
        "dy:1": _note("1", published_at=BASE),
        "xhs:2": _note("2", platform="xhs", published_at=BASE + 900),
    }
    _setup(monkeypatch, tmp_path, notes, [_favorite()])

    row = _list_row()

    assert row["unread_count"] == 1
    assert row["latest_unread_at"] == BASE


def test_posts_without_time_fall_back_to_collect_stamp(monkeypatch, tmp_path):
    note = _note("1", published_at=None)
    note["raw"]["last_modify_ts"] = (BASE + 500) * 1000
    _setup(monkeypatch, tmp_path, {"dy:1": note}, [_favorite()])

    row = _list_row()

    assert row["unread_count"] == 1
    assert row["latest_unread_at"] == BASE + 500
