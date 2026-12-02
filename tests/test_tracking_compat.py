# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Tracking state v2 migration and the legacy save contract.

Old desktop clients send a flat douyin-only payload with no ``platform_scope``.
Saving from them must never wipe xiaohongshu / bilibili tracking.
"""

import json
import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import auto_tracking, creator_favorites, platform_auth, run_history


class FakeManager:
    def __init__(self):
        self.status = "idle"
        self.progress = None
        self.started = []
        self._counter = 0

    def is_running(self, platform=None):
        return self.status in {"running", "stopping"}

    def get(self, platform=None):
        return self

    async def start(self, config):
        self._counter += 1
        run_id = f"run{self._counter}"
        self.started.append((run_id, config))
        self.status = "running"
        self.progress = {"run_id": run_id, "platform": config.platform.value}
        return True

    def get_status(self):
        return {"status": self.status, "progress": self.progress}

    def finish(self):
        self.status = "idle"
        self.progress = None


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(auto_tracking, "STATE_PATH", tmp_path / "auto_tracking.json")
    monkeypatch.setattr(
        creator_favorites, "FAVORITES_PATH", tmp_path / "creator_favorites.json"
    )
    monkeypatch.setattr(run_history, "RUNS_PATH", tmp_path / "crawler_runs.json")
    monkeypatch.setattr(
        platform_auth, "_store_path", lambda: tmp_path / "platform_auth.json"
    )
    monkeypatch.setattr(
        creator_favorites, "get_creator_hash", lambda platform, creator_id: ""
    )
    for platform, creator_id in (
        ("dy", "sec_a"),
        ("dy", "sec_b"),
        ("xhs", "xhs_a"),
        ("bili", "bili_a"),
    ):
        creator_favorites.save_favorite(
            {"platform": platform, "creator_id": creator_id, "nickname": creator_id.upper()}
        )
    creator_favorites.reorder_favorites(
        [("dy", "sec_a"), ("xhs", "xhs_a"), ("dy", "sec_b"), ("bili", "bili_a")]
    )
    monkeypatch.setattr(
        auto_tracking, "_maybe_close_tracking_browser", AsyncMock()
    )
    return tmp_path


@pytest.fixture
def manager(monkeypatch):
    fake = FakeManager()
    monkeypatch.setattr(auto_tracking, "crawler_manager", fake)
    return fake


def _platform(**overrides):
    data = dict(auto_tracking.DEFAULT_PLATFORM_SETTINGS)
    data.update(overrides)
    return data


def _record_finished(run_id, platform, query, **overrides):
    payload = {
        "run_id": run_id,
        "started_at": "2026-10-26T10:00:00",
        "finished_at": "2026-10-26T10:01:00",
        "platform": platform,
        "crawler_type": "creator",
        "save_option": "jsonl",
        "origin": "auto",
        "queries": [query],
        "counts": {"contents": 1, "comments": 0},
    }
    payload.update(overrides)
    run_history.record_run(payload)


def _probe(monkeypatch, result_by_platform):
    calls = []

    async def fake_probe(platform):
        calls.append(platform)
        return result_by_platform.get(platform, True)

    monkeypatch.setattr(auto_tracking, "probe_login_state", fake_probe)
    return calls


def test_v1_state_is_migrated_once_and_backed_up(store):
    state_path = auto_tracking.STATE_PATH
    original = {
        "settings": {
            "enabled": True,
            "interval_hours": 12,
            "per_creator": 8,
            "comments_enabled": True,
            "comments_count": 6,
            "media_enabled": False,
        },
        "creators": [{"platform": "dy", "creator_id": "sec_a"}],
        "runtime": {
            "last_run_at": 100.0,
            "next_run_at": 123.0,
            "cycle_active": False,
            "login_paused": True,
            "login_checked_at": 50.0,
        },
    }
    state_path.write_text(json.dumps(original), encoding="utf-8")

    first = auto_tracking.load_state()

    assert first["version"] == 2
    assert first["settings"]["per_platform"]["dy"] == _platform(
        interval_hours=12,
        per_creator=8,
        comments_enabled=True,
        comments_count=6,
        media_enabled=False,
    )
    assert first["runtime"]["next_run_at_by_platform"]["dy"] == 123.0
    assert first["runtime"]["login_checked_at_by_platform"]["dy"] == 50.0
    assert first["runtime"]["platform_paused"]["dy"]["reason"] == "login_required"
    assert first["runtime"]["login_paused"] is True

    backup = state_path.with_name(state_path.name + ".v1.bak")
    assert backup.exists()
    assert json.loads(backup.read_text(encoding="utf-8")) == original

    migrated = state_path.read_text(encoding="utf-8")
    assert json.loads(migrated)["version"] == 2
    # 二次读取不再迁移/改文件，备份也不会重复覆盖
    auto_tracking.load_state()
    assert state_path.read_text(encoding="utf-8") == migrated
    assert json.loads(backup.read_text(encoding="utf-8")) == original


def test_legacy_put_only_replaces_douyin_shard(store, monkeypatch):
    monkeypatch.setattr(auto_tracking, "crawler_manager", FakeManager())
    auto_tracking.update_tracking(
        {"enabled": True, "per_platform": {"xhs": _platform(interval_hours=12, per_creator=20)}},
        [("xhs", "xhs_a")],
        "xhs",
    )
    client = TestClient(app)

    saved = client.put(
        "/api/tracking",
        json={
            "settings": {
                "enabled": True,
                "interval_hours": 3,
                "per_creator": 5,
                "comments_enabled": False,
                "comments_count": 10,
                "media_enabled": True,
            },
            "creators": [{"platform": "dy", "creator_id": "sec_a"}],
        },
    )

    assert saved.status_code == 200
    body = saved.json()
    keys = {(item["platform"], item["creator_id"]) for item in body["creators"]}
    assert keys == {("dy", "sec_a"), ("xhs", "xhs_a")}
    assert body["settings"]["interval_hours"] == 3
    assert body["settings"]["per_platform"]["dy"]["per_creator"] == 5
    assert body["settings"]["per_platform"]["xhs"]["interval_hours"] == 12
    assert body["settings"]["per_platform"]["xhs"]["per_creator"] == 20


def test_platform_scope_all_replaces_every_shard(store, monkeypatch):
    monkeypatch.setattr(auto_tracking, "crawler_manager", FakeManager())
    auto_tracking.update_tracking(
        {"enabled": True, "per_platform": {"xhs": _platform()}}, [("xhs", "xhs_a")], "xhs"
    )
    client = TestClient(app)

    saved = client.put(
        "/api/tracking",
        json={
            "settings": {
                "enabled": True,
                "per_platform": {"bili": _platform(interval_hours=24)},
            },
            "creators": [{"platform": "bili", "creator_id": "bili_a"}],
            "platform_scope": "all",
        },
    )

    assert saved.status_code == 200
    body = saved.json()
    assert [(item["platform"], item["creator_id"]) for item in body["creators"]] == [
        ("bili", "bili_a")
    ]
    assert body["settings"]["per_platform"]["bili"]["interval_hours"] == 24


@pytest.mark.asyncio
async def test_cycle_rotates_platforms_and_schedules_each_next_run(store, manager, monkeypatch):
    _probe(monkeypatch, {})
    monkeypatch.setattr(auto_tracking, "CREATOR_GAP_SECONDS", 0)
    auto_tracking.update_tracking(
        {"enabled": True}, [("dy", "sec_a"), ("xhs", "xhs_a")], "all"
    )
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()
    first_run, first_config = manager.started[0]
    assert first_config.platform.value == "dy"
    state = auto_tracking.load_state()
    assert state["runtime"]["queue"] == [{"platform": "xhs", "creator_id": "xhs_a"}]

    _record_finished(first_run, "dy", "sec_a")
    manager.finish()
    await scheduler.tick()

    second_run, second_config = manager.started[1]
    assert second_config.platform.value == "xhs"
    assert second_config.creator_scope == "latest"

    _record_finished(second_run, "xhs", "xhs_a")
    manager.finish()
    await scheduler.tick()

    state = auto_tracking.load_state()
    assert state["runtime"]["cycle_active"] is False
    assert state["runtime"]["queue"] == []
    next_map = state["runtime"]["next_run_at_by_platform"]
    assert next_map["dy"] > time.time() + 5 * 3600
    assert next_map["xhs"] > time.time() + 5 * 3600


@pytest.mark.asyncio
async def test_login_failure_pauses_only_that_platform(store, manager, monkeypatch):
    _probe(monkeypatch, {"xhs": False})
    monkeypatch.setattr(auto_tracking, "CREATOR_GAP_SECONDS", 0)
    auto_tracking.update_tracking(
        {"enabled": True}, [("dy", "sec_a"), ("xhs", "xhs_a")], "all"
    )
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()
    first_run, first_config = manager.started[0]
    assert first_config.platform.value == "dy"
    _record_finished(first_run, "dy", "sec_a")
    manager.finish()

    await scheduler.tick()

    state = auto_tracking.load_state()
    assert len(manager.started) == 1
    assert set(state["runtime"]["platform_paused"]) == {"xhs"}
    assert state["runtime"]["platform_paused"]["xhs"]["reason"] == "login_required"
    assert state["runtime"]["platform_paused"]["xhs"]["detail"].startswith("小红书")
    assert state["runtime"]["failures"]["xhs:xhs_a"]["reason"] == "login_required"
    # 抖音已经跑完并排到下一轮，不受小红书暂停影响
    assert state["runtime"]["next_run_at_by_platform"]["dy"] > time.time() + 5 * 3600
    assert "dy" not in state["runtime"]["platform_paused"]


@pytest.mark.asyncio
async def test_two_risk_strikes_back_off_one_platform(store, manager, monkeypatch):
    _probe(monkeypatch, {})
    monkeypatch.setattr(auto_tracking, "CREATOR_GAP_SECONDS", 0)
    auto_tracking.update_tracking(
        {"enabled": True}, [("dy", "sec_a"), ("dy", "sec_b")], "dy"
    )
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()
    first_run, _ = manager.started[0]
    _record_finished(first_run, "dy", "sec_a", stop_reason="risk_control")
    manager.finish()

    await scheduler.tick()
    second_run, _ = manager.started[1]
    _record_finished(second_run, "dy", "sec_b", stop_reason="risk_control")
    manager.finish()

    await scheduler.tick()
    before = time.time()

    state = auto_tracking.load_state()
    paused = state["runtime"]["platform_paused"]["dy"]
    assert paused["reason"] == "risk_control"
    assert paused["until"] > before + 5 * 3600
    assert state["runtime"]["risk_backoff"]["dy"]["strikes"] == 2
    assert state["runtime"]["queue"] == []
    assert state["runtime"]["cycle_active"] is False
    assert len(manager.started) == 2


def test_non_resume_platform_uses_latest_scope(store):
    config = auto_tracking.build_run_config(
        "ks",
        "ks_a",
        auto_tracking._platform_settings(
            {"enabled": True, "per_platform": {"ks": _platform()}}, "ks"
        ),
        {"creator_boundary": 1_700_000_000, "creator_boundary_id": "ks-1"},
    )

    assert config.platform.value == "ks"
    assert config.creator_scope == "latest"
    assert config.creator_resume == "none"
