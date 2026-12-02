# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Auto tracking storage, scheduler and endpoints."""

import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import data as data_router
from api.services import auto_tracking, creator_favorites, platform_auth, run_history


class FakeManager:
    def __init__(self):
        self.process = None
        self.status = "idle"
        self.progress = None
        self.started = []
        self._counter = 0

    def is_running(self, platform=None):
        return self.status in {"running", "stopping"}

    def get(self, platform=None):
        # 与 CrawlerManagerPool.get 对齐：按平台取 worker，fake 只有一个槽
        return self

    async def start(self, config):
        self._counter += 1
        run_id = f"run{self._counter}"
        self.started.append((run_id, config))
        self.status = "running"
        self.progress = {"run_id": run_id, "platform": "dy"}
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
    # 平台配置里存的 Cookie 会让调度器跳过登录探测，用例必须跟本机真实登录态无关
    monkeypatch.setattr(
        platform_auth, "_store_path", lambda: tmp_path / "platform_auth.json"
    )
    # No local hash means the scheduler skips scanning the data directory.
    monkeypatch.setattr(
        creator_favorites, "get_creator_hash", lambda platform, creator_id: ""
    )
    for creator_id in ("sec_a", "sec_b"):
        creator_favorites.save_favorite(
            {
                "platform": "dy",
                "creator_id": creator_id,
                "nickname": creator_id.upper(),
            }
        )
    creator_favorites.reorder_favorites([("dy", "sec_a"), ("dy", "sec_b")])
    # Never touch a real keep-alive browser from the scheduler during tests.
    monkeypatch.setattr(
        auto_tracking, "_maybe_close_tracking_browser", AsyncMock()
    )
    return tmp_path


@pytest.fixture
def manager(monkeypatch):
    fake = FakeManager()
    monkeypatch.setattr(auto_tracking, "crawler_manager", fake)
    return fake


def _settings(**overrides):
    enabled = overrides.pop("enabled", False)
    platform_settings = dict(auto_tracking.DEFAULT_PLATFORM_SETTINGS)
    platform_settings.update(overrides)
    return {"enabled": enabled, "per_platform": {"dy": platform_settings}}


def _select(creators=("sec_a", "sec_b"), **overrides):
    return auto_tracking.update_tracking(
        _settings(**overrides), [("dy", creator_id) for creator_id in creators]
    )


def _probe(monkeypatch, result=True):
    calls = []

    async def fake_probe(platform):
        calls.append(platform)
        value = result() if callable(result) else result
        return value

    monkeypatch.setattr(auto_tracking, "probe_login_state", fake_probe)
    return calls


def _record_finished(run_id, **overrides):
    payload = {
        "run_id": run_id,
        "started_at": "2026-10-26T10:00:00",
        "finished_at": "2026-10-26T10:01:00",
        "platform": "dy",
        "crawler_type": "creator",
        "save_option": "jsonl",
        "origin": "auto",
        "queries": ["sec_a"],
        "counts": {"contents": 2, "comments": 0},
    }
    payload.update(overrides)
    run_history.record_run(payload)


def test_state_defaults_when_file_missing(store):
    state = auto_tracking.load_state()

    assert state["version"] == auto_tracking.STATE_VERSION
    assert state["settings"]["enabled"] is False
    assert (
        state["settings"]["per_platform"]["dy"]
        == auto_tracking.DEFAULT_PLATFORM_SETTINGS
    )
    assert state["creators"] == []
    assert state["runtime"]["login_paused"] is False


def test_update_tracking_persists_selection_and_enables_immediately(store):
    before = time.time()

    state = _select(enabled=True)

    assert state["settings"]["enabled"] is True
    assert [item["creator_id"] for item in state["creators"]] == ["sec_a", "sec_b"]
    assert state["creators"][0]["nickname"] == "SEC_A"
    assert state["runtime"]["next_run_at"] >= before
    persisted = auto_tracking.load_state()
    assert [item["creator_id"] for item in persisted["creators"]] == ["sec_a", "sec_b"]


def test_update_tracking_rejects_enabled_without_creators(store):
    with pytest.raises(ValueError):
        _select(creators=(), enabled=True)


def test_update_tracking_rejects_invalid_interval_and_unknown_creator(store):
    with pytest.raises(ValueError):
        _select(interval_hours=5)
    with pytest.raises(ValueError):
        auto_tracking.update_tracking(
            _settings(enabled=True), [("dy", "not_favorited")]
        )


def test_disabling_clears_queue_and_next_run(store, manager):
    _select(enabled=True)
    auto_tracking.update_tracking(_settings(enabled=False), [("dy", "sec_a")])

    state = auto_tracking.load_state()

    assert state["settings"]["enabled"] is False
    assert state["runtime"]["next_run_at"] == 0
    assert state["runtime"]["queue"] == []
    assert state["runtime"]["cycle_active"] is False


def test_disabling_drops_login_required_failures(store):
    _select(enabled=True)

    def mark(state):
        now = time.time()
        state["runtime"]["failures"]["dy:sec_a"] = {
            "reason": "login_required",
            "detail": "抖音登录态已失效，请先在采集页完成登录",
            "at": now,
        }
        state["runtime"]["failures"]["dy:sec_b"] = {
            "reason": "risk_control",
            "detail": "verify_check",
            "at": now,
        }

    auto_tracking._mutate(mark)

    auto_tracking.update_tracking(_settings(enabled=False), [("dy", "sec_a"), ("dy", "sec_b")])

    assert set(auto_tracking.load_state()["runtime"]["failures"]) == {"dy:sec_b"}


def test_snapshot_hides_stale_login_required_when_not_paused(store):
    _select(enabled=False)

    def mark(state):
        state["runtime"]["failures"]["dy:sec_a"] = {
            "reason": "login_required",
            "detail": "抖音登录态已失效，请先在采集页完成登录",
            "at": time.time(),
        }

    auto_tracking._mutate(mark)

    assert auto_tracking.snapshot()["runtime"]["failures"] == {}
    assert "dy:sec_a" in auto_tracking.load_state()["runtime"]["failures"]


def test_forget_creator_drops_selection_and_disables_when_empty(store):
    _select(creators=("sec_a",), enabled=True)

    auto_tracking.forget_creator("dy", "sec_a")

    state = auto_tracking.load_state()

    assert state["creators"] == []
    assert state["settings"]["enabled"] is False


def test_build_run_config_baseline_uses_latest_scope(store):
    settings = auto_tracking._platform_settings(_settings(), "dy")

    config = auto_tracking.build_run_config("dy", "sec_a", settings)

    assert config.platform.value == "dy"
    assert config.crawler_type.value == "creator"
    assert config.creator_ids == "sec_a"
    assert config.creator_scope == "latest"
    assert config.creator_resume == "none"
    assert config.max_notes_count == 15
    assert config.enable_comments is False
    assert config.enable_media is True
    assert config.headless == "headless"
    assert config.origin == "auto"


def test_build_run_config_resumes_after_local_boundary(store):
    settings = auto_tracking._platform_settings(
        _settings(comments_enabled=True, comments_count=5, media_enabled=True), "dy"
    )

    config = auto_tracking.build_run_config(
        "dy",
        "sec_a",
        settings,
        {"creator_boundary": 1_700_000_000, "creator_boundary_id": "aweme-1"},
    )

    assert config.creator_resume == "newer"
    assert config.creator_boundary == 1_700_000_000
    assert config.creator_boundary_id == "aweme-1"
    assert config.creator_scope == "latest"
    assert config.max_comments_count == 5
    assert config.enable_comments is True
    assert config.enable_media is True


def test_local_boundary_uses_newest_post_of_the_creator(store, monkeypatch):
    monkeypatch.setattr(
        creator_favorites, "get_creator_hash", lambda platform, creator_id: "d501bd13e40326a1"
    )
    monkeypatch.setattr(
        data_router,
        "_collect_records",
        lambda: {
            "note": {
                "dy:1": {
                    "id": "1",
                    "platform": "dy",
                    "published_at": 1_600_000_000_000,
                    "raw": {"creator_hash": "d501bd13e40326a1"},
                },
                "dy:2": {
                    "id": "2",
                    "platform": "dy",
                    "published_at": 1_700_000_000_000,
                    "raw": {"creator_hash": "d501bd13e40326a1"},
                },
                "dy:3": {
                    "id": "3",
                    "platform": "dy",
                    "published_at": 1_800_000_000_000,
                    "raw": {"creator_hash": "otherhash0000000"},
                },
            }
        },
    )

    boundary = auto_tracking.local_boundary("dy", "sec_a")

    assert boundary == {"creator_boundary": 1_700_000_000, "creator_boundary_id": "2"}


def test_local_boundary_ignores_unparseable_timestamps(store, monkeypatch):
    monkeypatch.setattr(
        creator_favorites, "get_creator_hash", lambda platform, creator_id: "d501bd13e40326a1"
    )
    monkeypatch.setattr(
        data_router,
        "_collect_records",
        lambda: {
            "note": {
                "dy:1": {
                    "id": "1",
                    "platform": "dy",
                    "published_at": "2026-10-01",
                    "raw": {"creator_hash": "d501bd13e40326a1"},
                }
            }
        },
    )

    assert auto_tracking.local_boundary("dy", "sec_a") is None


@pytest.mark.asyncio
async def test_tick_runs_creators_in_order_and_ends_cycle(store, manager, monkeypatch):
    _probe(monkeypatch, True)
    monkeypatch.setattr(auto_tracking, "CREATOR_GAP_SECONDS", 0)
    _select(enabled=True)
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()

    assert [config.creator_ids for _, config in manager.started] == ["sec_a"]
    run_id, config = manager.started[0]
    state = auto_tracking.load_state()
    assert state["runtime"]["current"]["run_id"] == run_id
    assert state["runtime"]["queue"] == [{"platform": "dy", "creator_id": "sec_b"}]
    assert state["runtime"]["cycle_total"] == 2
    assert auto_tracking.snapshot()["runtime"]["cycle_done"] == 0

    # While the process is alive the scheduler leaves the run alone.
    await scheduler.tick()
    assert len(manager.started) == 1

    _record_finished(run_id)
    manager.finish()
    await scheduler.tick()

    assert [config.creator_ids for _, config in manager.started] == ["sec_a", "sec_b"]
    second_run, _ = manager.started[1]
    state = auto_tracking.load_state()
    assert state["runtime"]["current"]["run_id"] == second_run
    assert auto_tracking.snapshot()["runtime"]["cycle_done"] == 1

    _record_finished(second_run, queries=["sec_b"])
    manager.finish()
    await scheduler.tick()

    state = auto_tracking.load_state()
    assert state["runtime"]["current"] is None
    assert state["runtime"]["cycle_active"] is False
    assert state["runtime"]["queue"] == []
    assert auto_tracking.snapshot()["runtime"]["cycle_done"] == 2
    assert state["runtime"]["next_run_at"] > time.time() + 5 * 3600
    assert state["runtime"]["failures"] == {}


@pytest.mark.asyncio
async def test_tick_waits_gap_between_creators(store, manager, monkeypatch):
    _probe(monkeypatch, True)
    monkeypatch.setattr(auto_tracking, "CREATOR_GAP_SECONDS", 45)
    _select(enabled=True)
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()
    first_run, _ = manager.started[0]
    _record_finished(first_run)
    manager.finish()

    started_at = auto_tracking.load_state()["runtime"]["last_run_at"]
    monkeypatch.setattr(auto_tracking, "_now", lambda: started_at + 20)
    await scheduler.tick()
    assert len(manager.started) == 1

    monkeypatch.setattr(auto_tracking, "_now", lambda: started_at + 46)
    await scheduler.tick()
    assert [config.creator_ids for _, config in manager.started] == ["sec_a", "sec_b"]


@pytest.mark.asyncio
async def test_tick_uses_local_boundary_when_present(store, manager, monkeypatch):
    _probe(monkeypatch, True)
    monkeypatch.setattr(
        auto_tracking,
        "local_boundary",
        lambda platform, creator_id: {
            "creator_boundary": 1_700_000_000,
            "creator_boundary_id": "aweme-1",
        },
    )
    _select(creators=("sec_a",), enabled=True)

    await auto_tracking.AutoTrackingScheduler().tick()

    config = manager.started[0][1]
    assert config.creator_resume == "newer"
    assert config.creator_boundary == 1_700_000_000


@pytest.mark.asyncio
async def test_login_failure_pauses_and_marks_remaining_creators(store, manager, monkeypatch):
    _probe(monkeypatch, False)
    _select(enabled=True)

    await auto_tracking.AutoTrackingScheduler().tick()

    state = auto_tracking.load_state()
    assert manager.started == []
    assert state["runtime"]["login_paused"] is True
    assert state["runtime"]["queue"] == []
    assert set(state["runtime"]["failures"]) == {"dy:sec_a", "dy:sec_b"}
    assert {
        item["reason"] for item in state["runtime"]["failures"].values()
    } == {"login_required"}
    snapshot = auto_tracking.snapshot()
    assert snapshot["runtime"]["login_paused"] is True
    assert set(snapshot["runtime"]["failures"]) == {"dy:sec_a", "dy:sec_b"}


@pytest.mark.asyncio
async def test_paused_scheduler_resumes_after_login_returns(store, manager, monkeypatch):
    state = {"ok": False}
    _probe(monkeypatch, lambda: state["ok"])
    monkeypatch.setattr(auto_tracking, "PROBE_INTERVAL", 0)
    _select(enabled=True)
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()
    assert auto_tracking.load_state()["runtime"]["login_paused"] is True

    state["ok"] = True
    await scheduler.tick()

    state_after = auto_tracking.load_state()
    assert state_after["runtime"]["login_paused"] is False
    assert [config.creator_ids for _, config in manager.started] == ["sec_a"]


@pytest.mark.asyncio
async def test_risk_control_failure_is_recorded_and_next_creator_runs(store, manager, monkeypatch):
    _probe(monkeypatch, True)
    monkeypatch.setattr(auto_tracking, "CREATOR_GAP_SECONDS", 0)
    _select(enabled=True)
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()
    run_id, _ = manager.started[0]
    _record_finished(run_id, stop_reason="risk_control", stop_detail="verify_check")
    manager.finish()
    await scheduler.tick()

    state = auto_tracking.load_state()
    assert state["runtime"]["failures"]["dy:sec_a"]["reason"] == "risk_control"
    assert [config.creator_ids for _, config in manager.started] == ["sec_a", "sec_b"]


@pytest.mark.asyncio
async def test_unfinished_run_waits_before_marking_interrupted(store, manager, monkeypatch):
    _probe(monkeypatch, True)
    _select(creators=("sec_a",), enabled=True)
    monkeypatch.setattr(auto_tracking, "STUCK_RUN_SECONDS", 0)
    scheduler = auto_tracking.AutoTrackingScheduler()

    await scheduler.tick()
    run_id, _ = manager.started[0]
    # Start is recorded without finished_at, mirroring a crash.
    run_history.record_run(
        {
            "run_id": run_id,
            "started_at": "2026-10-26T10:00:00",
            "finished_at": None,
            "platform": "dy",
            "crawler_type": "creator",
            "save_option": "jsonl",
            "origin": "auto",
            "queries": ["sec_a"],
            "counts": {"contents": 0, "comments": 0},
        }
    )
    manager.finish()
    await scheduler.tick()

    state = auto_tracking.load_state()
    assert state["runtime"]["current"] is not None
    assert state["runtime"]["failures"] == {}

    await scheduler.tick()

    state = auto_tracking.load_state()
    assert state["runtime"]["current"] is None
    assert state["runtime"]["failures"]["dy:sec_a"]["reason"] == "interrupted"


def test_origin_is_written_to_progress_and_run_history(store, monkeypatch):
    from api.services.crawler_manager import crawler_manager

    config = auto_tracking.build_run_config(
        "dy", "sec_a", auto_tracking._platform_settings(_settings(), "dy")
    )
    progress = crawler_manager._build_progress(config)

    assert progress["origin"] == "auto"
    run_history.record_run(progress)
    run = run_history.find_run(progress["run_id"])
    assert run["origin"] == "auto"


def test_legacy_run_defaults_to_manual_origin(store):
    _record_finished("legacy", origin=None)

    assert run_history.find_run("legacy")["origin"] == "manual"


def test_tracking_endpoint_round_trip(store, monkeypatch):
    monkeypatch.setattr(auto_tracking, "crawler_manager", FakeManager())
    client = TestClient(app)

    defaults = client.get("/api/tracking")
    assert defaults.status_code == 200
    payload = defaults.json()
    assert payload["settings"]["enabled"] is False
    assert payload["settings"]["interval_hours"] == 6
    assert payload["settings"]["per_platform"]["dy"]["per_creator"] == 15
    assert payload["creators"] == []

    saved = client.put(
        "/api/tracking",
        json={
            "settings": {
                "enabled": True,
                "interval_hours": 12,
                "per_creator": 8,
                "comments_enabled": True,
                "comments_count": 6,
                "media_enabled": False,
            },
            "creators": [
                {"platform": "dy", "creator_id": "sec_b"},
                {"platform": "dy", "creator_id": "sec_a"},
            ],
        },
    )

    assert saved.status_code == 200
    body = saved.json()
    assert body["settings"]["interval_hours"] == 12
    assert body["settings"]["per_creator"] == 8
    assert [item["creator_id"] for item in body["creators"]] == ["sec_b", "sec_a"]
    assert body["creators"][0]["nickname"] == "SEC_B"
    assert body["runtime"]["next_run_at"] > 0


def test_tracking_endpoint_rejects_invalid_payload(store, monkeypatch):
    monkeypatch.setattr(auto_tracking, "crawler_manager", FakeManager())
    client = TestClient(app)

    empty = client.put(
        "/api/tracking",
        json={"settings": _settings(enabled=True), "creators": []},
    )
    assert empty.status_code == 400
    assert "至少选择一个创作者" in empty.json()["detail"]

    unknown = client.put(
        "/api/tracking",
        json={
            "settings": _settings(enabled=True),
            "creators": [{"platform": "dy", "creator_id": "sec_missing"}],
        },
    )
    assert unknown.status_code == 400

    bad_interval = client.put(
        "/api/tracking",
        json={
            "settings": _settings(interval_hours=5),
            "creators": [{"platform": "dy", "creator_id": "sec_a"}],
        },
    )
    assert bad_interval.status_code == 422


def test_deleting_favorite_removes_it_from_tracking(store, monkeypatch):
    monkeypatch.setattr(auto_tracking, "crawler_manager", FakeManager())
    _select(enabled=True)
    client = TestClient(app)

    deleted = client.delete(
        "/api/creators/favorites", params={"platform": "dy", "creator_id": "sec_a"}
    )

    assert deleted.status_code == 200
    creators = client.get("/api/tracking").json()["creators"]
    assert [item["creator_id"] for item in creators] == ["sec_b"]
