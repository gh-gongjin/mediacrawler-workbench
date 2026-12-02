# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Coverage for the task-list endpoint and run-history classification."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from api.main import app
from api.routers import crawler as crawler_router
from api.services import run_history


def _write_runs(tmp_path: Path, runs: list[dict]) -> Path:
    path = tmp_path / "crawler_runs.json"
    path.write_text(json.dumps(runs), encoding="utf-8")
    return path


def _base(run_id: str, **overrides) -> dict:
    data = {
        "run_id": run_id,
        "started_at": "2026-10-25T10:00:00",
        "finished_at": "2026-10-25T10:01:00",
        "platform": "dy",
        "crawler_type": "detail",
        "save_option": "jsonl",
        "queries": ["1"],
        "targets": None,
        "counts": {"contents": 1, "comments": 2},
    }
    data.update(overrides)
    return data


def test_runs_classifies_history(monkeypatch, tmp_path):
    runs = [
        _base("done"),
        _base("risk", stop_reason="risk_control"),
        _base("stop", stopped=True),
        _base("cut", finished_at=None),
    ]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "idle", "progress": None},
    )

    payload = TestClient(app).get("/api/crawler/runs").json()["runs"]
    states = {item["run_id"]: item["state"] for item in payload}

    assert states == {"done": "completed", "risk": "failed", "stop": "stopped", "cut": "failed"}
    cut = next(item for item in payload if item["run_id"] == "cut")
    assert cut["stop_reason"] == "interrupted"


def test_runs_merges_live_progress(monkeypatch, tmp_path):
    runs = [_base("live", finished_at=None, counts={"contents": 0, "comments": 0})]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))
    progress = {
        "run_id": "live",
        "counts": {"contents": 4, "comments": 6},
        "failures": [{"target": "https://v.douyin.com/dead/", "reason": "unresolved", "detail": ""}],
    }
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "stopping", "progress": progress},
    )

    item = TestClient(app).get("/api/crawler/runs").json()["runs"][0]

    assert item["state"] == "running"
    assert item["stopping"] is True
    assert item["counts"] == {"contents": 4, "comments": 6}
    assert item["failures"] == progress["failures"]


def test_runs_merges_live_discovered_total(monkeypatch, tmp_path):
    targets = {
        "unit": "creator",
        "units": 1,
        "max_contents": 0,
        "max_comments": 1,
        "max_contents_per_unit": 0,
        "max_comments_per_content": 1,
        "comments_enabled": True,
        "creator_scope": "all",
    }
    runs = [
        _base(
            "all",
            crawler_type="creator",
            queries=["sec-a"],
            targets=targets,
            finished_at=None,
            counts={"contents": 0, "comments": 0},
        )
    ]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))
    progress = {
        "run_id": "all",
        "counts": {"contents": 3, "comments": 0},
        "targets": dict(
            targets,
            discovered_contents=18,
            discovered_by_creator={"sec-a": 18},
        ),
    }
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "running", "progress": progress},
    )

    item = TestClient(app).get("/api/crawler/runs").json()["runs"][0]

    # The start snapshot cannot know the platform total; it only lands live.
    assert item["targets"]["discovered_contents"] == 18
    assert item["targets"]["discovered_by_creator"] == {"sec-a": 18}
    assert item["counts"] == {"contents": 3, "comments": 0}


def test_record_run_keeps_failures(monkeypatch, tmp_path):
    monkeypatch.setattr(run_history, "RUNS_PATH", tmp_path / "crawler_runs.json")
    failures = [
        {"target": "https://v.douyin.com/dead/", "reason": "unresolved", "detail": ""},
        {
            "target": "https://www.iesdouyin.com/share/note/7700606890900242011/",
            "reason": "unavailable",
            "detail": "因作品权限或已被删除，无法观看",
        },
    ]
    run_history.record_run(
        {
            "run_id": "r-failures",
            "started_at": "2026-10-25T10:00:00",
            "finished_at": "2026-10-25T10:01:00",
            "platform": "dy",
            "crawler_type": "detail",
            "save_option": "jsonl",
            "queries": ["1"],
            "targets": None,
            "counts": {"contents": 2, "comments": 0},
            "failures": failures,
        }
    )
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "idle", "progress": None},
    )

    item = TestClient(app).get("/api/crawler/runs").json()["runs"][0]

    assert item["state"] == "completed"
    assert item["failures"] == failures


def test_record_run_keeps_stop_fields(monkeypatch, tmp_path):
    monkeypatch.setattr(run_history, "RUNS_PATH", tmp_path / "crawler_runs.json")
    run_history.record_run(
        {
            "run_id": "r1",
            "started_at": "2026-10-25T10:00:00",
            "finished_at": "2026-10-25T10:01:00",
            "platform": "dy",
            "crawler_type": "detail",
            "save_option": "jsonl",
            "queries": ["1"],
            "targets": None,
            "counts": {"contents": 0, "comments": 0},
            "stopped": False,
            "stop_reason": "risk_control",
            "stop_detail": "verify_check",
        }
    )

    run = run_history.load_runs()[0]

    assert run_history.classify(run) == "failed"
    assert run["stop_detail"] == "verify_check"


def test_classify_treats_no_results_as_completed_not_failed():
    """0 条结果 = 跑完了但这轮没新增（首页推荐流没新作品、关键词暂无匹配），不是失败。"""
    empty = _base(
        "empty", counts={"contents": 0, "comments": 0}, stop_reason="no_results"
    )
    assert run_history.classify(empty) == "completed"

    # 但真记下了失败条目就还是失败，别把「0 条」一律洗白
    with_failure = _base(
        "with-failure",
        counts={"contents": 0, "comments": 0},
        stop_reason="no_results",
        failures=[{"target": "kw", "reason": "error", "detail": "请求失败"}],
    )
    assert run_history.classify(with_failure) == "failed"

    # 风控/错误仍然是失败
    assert run_history.classify(_base("risk", stop_reason="risk_control")) == "failed"


def test_classify_marks_superseded_headless_attempt_as_retried():
    """无头被拦、已由有头重跑接管的那一次不算失败，单独归一档。"""
    run = _base(
        "retried",
        counts={"contents": 0, "comments": 0},
        stop_reason="human_verification",
        retried_headed=True,
    )
    assert run_history.classify(run) == "retried"


def test_runs_endpoint_surfaces_retried_state(monkeypatch, tmp_path):
    """落盘时要保住 retried_headed，否则读取后又会退化成红色失败。"""
    runs = [
        _base(
            "retried",
            finished_at="2026-10-25T10:00:04",
            counts={"contents": 0, "comments": 0},
            stop_reason="human_verification",
            stop_detail="无头模式被平台拦截，正在自动改用有头模式重跑本次整理",
            retried_headed=True,
        )
    ]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "idle", "progress": None},
    )

    item = TestClient(app).get("/api/crawler/runs").json()["runs"][0]

    assert item["state"] == "retried"
    assert item["retried_headed"] is True
    assert item["finished_at"] == "2026-10-25T10:00:04"
    assert item["stop_detail"]


def test_sweep_drops_manual_headless_attempt_superseded_by_rerun(monkeypatch, tmp_path):
    """旧版手动整理留下的空尝试：后继重跑存在时一并清掉，不再显示成红色失败。"""
    runs = [
        _base(
            "ghost",
            started_at="2026-10-25T10:00:00",
            finished_at=None,
            counts={"contents": 0, "comments": 0},
        ),
        _base("rerun", started_at="2026-10-25T10:00:05"),
    ]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))

    assert run_history.sweep_superseded() == 1
    assert [item["run_id"] for item in run_history.load_runs()] == ["rerun"]


def test_sweep_keeps_lone_interrupted_attempt(monkeypatch, tmp_path):
    """没有后继重跑的「被服务杀掉」记录是真中断，不能顺手删掉。"""
    runs = [
        _base("cut", finished_at=None, counts={"contents": 0, "comments": 0}),
    ]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))

    assert run_history.sweep_superseded() == 0
    assert [item["run_id"] for item in run_history.load_runs()] == ["cut"]


def test_sweep_keeps_attempt_of_another_target(monkeypatch, tmp_path):
    """只有同一目标的后续记录才算接管：别的作品的记录不能顶替。"""
    runs = [
        _base(
            "ghost",
            started_at="2026-10-25T10:00:00",
            finished_at=None,
            counts={"contents": 0, "comments": 0},
        ),
        _base("other", started_at="2026-10-25T10:00:05", queries=["2"]),
    ]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))

    assert run_history.sweep_superseded() == 0
    assert len(run_history.load_runs()) == 2


def test_sweep_leaves_auto_tracking_records_alone(monkeypatch, tmp_path):
    """自动追更要靠 run_id 收尾，空记录也不能删。"""
    runs = [
        _base(
            "ghost",
            started_at="2026-10-25T10:00:00",
            finished_at=None,
            counts={"contents": 0, "comments": 0},
            origin="auto",
        ),
        _base("rerun", started_at="2026-10-25T10:00:05", origin="auto"),
    ]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))

    assert run_history.sweep_superseded() == 0
    assert len(run_history.load_runs()) == 2


def test_delete_run_removes_only_history(monkeypatch, tmp_path):
    runs = [_base("keep"), _base("drop")]
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, runs))
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "idle", "progress": None},
    )

    response = TestClient(app).delete("/api/crawler/runs/drop")

    assert response.status_code == 200
    assert [item["run_id"] for item in run_history.load_runs()] == ["keep"]


def test_delete_run_stops_live_task_then_removes_record(monkeypatch, tmp_path):
    """删「正在跑」的任务不再 409：先停掉它，再把记录删掉（fe63941 的任务队列中止）。

    契约变化是有意的 —— 用户点删除就是不想它继续跑，回 409 等于逼人先去别处点停止。
    """
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, [_base("live")]))
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "running", "progress": {"run_id": "live", "platform": "dy"}},
    )
    stopped: list = []

    async def fake_stop(platform=None):
        stopped.append(platform)
        return True

    monkeypatch.setattr(crawler_router.crawler_manager, "stop", fake_stop)

    response = TestClient(app).delete("/api/crawler/runs/live")

    assert response.status_code == 200
    assert stopped == ["dy"], "运行中的任务要先停掉，且要按它自己的平台停"
    assert run_history.load_runs() == []


def test_retry_rebuilds_creator_request(monkeypatch, tmp_path):
    run = _base(
        "failed-run",
        crawler_type="creator",
        queries=["sec-a", "sec-b"],
        targets={
            "unit": "creator",
            "units": 2,
            "max_contents": 30,
            "max_comments": 4,
            "max_contents_per_unit": 15,
            "max_comments_per_content": 2,
            "comments_enabled": True,
            "creator_scope": "since",
            "creator_since_date": "2026-10-01",
        },
        settings={
            "login_type": "cookie",
            "headless": "headless",
            "enable_sub_comments": True,
            "enable_media": False,
            "start_page": 2,
        },
    )
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, [run]))
    captured = {}

    async def fake_start(config, **_kwargs):  # noqa: ANN001, ANN003
        captured["config"] = config
        return True

    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)
    monkeypatch.setattr(crawler_router.crawler_manager, "start", fake_start)
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "running", "progress": {"run_id": "new-run"}},
    )

    response = TestClient(app).post("/api/crawler/runs/failed-run/retry")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "run_id": "new-run", "retried_from": "failed-run"}
    config = captured["config"]
    assert config.creator_ids == "sec-a,sec-b"
    assert config.creator_scope == "since"
    assert config.creator_since_date == "2026-10-01"
    assert config.max_notes_count == 15
    assert config.max_comments_count == 2
    # 重试一律回填 headless=auto，真正用不用无头由启动时按登录态再判
    assert config.headless == "auto"
    assert config.enable_media is False
    assert config.enable_sub_comments is True
    assert config.start_page == 2


def test_retry_reuses_learned_creator_totals():
    run = _base(
        "all-run",
        crawler_type="creator",
        queries=["sec-a"],
        targets={
            "unit": "creator",
            "units": 1,
            "max_contents": 0,
            "max_comments": 0,
            "max_contents_per_unit": 0,
            "max_comments_per_content": 0,
            "comments_enabled": False,
            "creator_scope": "all",
            "discovered_by_creator": {"sec-a": 18},
        },
    )

    config = run_history.build_retry_config(run)

    assert config.creator_scope == "all"
    assert config.creator_totals == {"sec-a": 18}


def test_retry_drops_totals_outside_all_scope():
    run = _base(
        "latest-run",
        crawler_type="creator",
        queries=["sec-a"],
        targets={
            "unit": "creator",
            "units": 1,
            "max_contents": 15,
            "max_comments": 0,
            "max_contents_per_unit": 15,
            "max_comments_per_content": 0,
            "comments_enabled": False,
            "creator_scope": "latest",
            "discovered_by_creator": {"sec-a": 18},
        },
    )

    config = run_history.build_retry_config(run)

    assert config.creator_totals == {}


def test_retry_rejects_run_without_targets(monkeypatch, tmp_path):
    monkeypatch.setattr(
        run_history,
        "RUNS_PATH",
        _write_runs(tmp_path, [_base("empty", queries=[])]),
    )
    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)

    response = TestClient(app).post("/api/crawler/runs/empty/retry")

    assert response.status_code == 400


def test_retry_defaults_when_history_has_no_settings():
    run = _base(
        "legacy",
        crawler_type="search",
        queries=["咖啡", "露营"],
        targets={
            "unit": "keyword",
            "units": 2,
            "max_contents": 10,
            "max_comments": 30,
            "max_contents_per_unit": 5,
            "max_comments_per_content": 3,
            "comments_enabled": False,
        },
    )

    config = run_history.build_retry_config(run)

    assert config.keywords == "咖啡,露营"
    # 历史里没有 settings 时 headless 回退到 auto，由启动时按登录态判定
    assert config.headless == "auto"
    assert config.enable_comments is False
    assert config.enable_media is True
    assert config.max_notes_count == 5
    assert config.max_comments_count == 3


def test_trim_runs_keeps_newest_entries(monkeypatch, tmp_path):
    runs = [
        _base("newest", started_at="2026-10-27T10:00:00"),
        _base("middle", started_at="2026-10-26T10:00:00"),
        _base("oldest", started_at="2026-10-25T10:00:00"),
    ]
    path = _write_runs(tmp_path, runs)
    monkeypatch.setattr(run_history, "RUNS_PATH", path)

    removed = run_history.trim_runs(2)

    assert removed == 1
    remaining = json.loads(path.read_text(encoding="utf-8"))
    assert [item["run_id"] for item in remaining] == ["newest", "middle"]


def test_record_run_applies_configured_history_limit(monkeypatch, tmp_path):
    from api.services.download_settings import DEFAULTS, download_settings

    monkeypatch.setattr(run_history, "RUNS_PATH", tmp_path / "crawler_runs.json")
    monkeypatch.setattr(download_settings, "_data", {**DEFAULTS, "history_limit": 2})
    monkeypatch.setattr(download_settings, "_loaded", True)
    monkeypatch.setattr(download_settings, "_save", lambda: None)

    for index, day in enumerate(["2026-10-25", "2026-10-26", "2026-10-27"]):
        progress = _base(f"run-{index}", started_at=f"{day}T10:00:00")
        run_history.record_run(progress)

    stored = json.loads(run_history.RUNS_PATH.read_text(encoding="utf-8"))
    assert [item["run_id"] for item in stored] == ["run-2", "run-1"]


def test_retry_resumes_from_search_checkpoint(monkeypatch, tmp_path):
    run = _base(
        "cut-run",
        crawler_type="search",
        queries=["咖啡", "露营"],
        settings={
            "login_type": "cookie",
            "headless": "auto",
            "enable_sub_comments": False,
            "enable_media": True,
            "start_page": 1,
        },
        checkpoint={"mode": "search", "keyword_index": 1, "page": 3, "keyword": "露营"},
    )
    monkeypatch.setattr(run_history, "RUNS_PATH", _write_runs(tmp_path, [run]))

    config = run_history.build_retry_config(run)

    assert config.resume_page == 3
    assert config.resume_keyword_index == 1


def test_retry_ignores_checkpoint_for_non_search_runs():
    run = _base(
        "detail-run",
        crawler_type="detail",
        queries=["abc"],
        checkpoint={"mode": "search", "keyword_index": 2, "page": 4, "keyword": "x"},
    )

    config = run_history.build_retry_config(run)

    assert config.resume_page == 0
    assert config.resume_keyword_index == 0


def test_retry_without_checkpoint_starts_over():
    run = _base(
        "fresh-run",
        crawler_type="search",
        queries=["咖啡"],
        checkpoint={},
    )

    config = run_history.build_retry_config(run)

    assert config.resume_page == 0
    assert config.resume_keyword_index == 0


def test_retry_resumes_creator_from_checkpoint():
    run = _base(
        "creator-run",
        crawler_type="creator",
        queries=["sec-user-1"],
        checkpoint={
            "mode": "creator",
            "creator_id": "sec-user-1",
            "boundary_ts": 1_730_000_000,
            "boundary_id": "aweme-9",
            "cursor": "cursor-a",
            "processed": 40,
        },
    )

    config = run_history.build_retry_config(run)

    assert config.creator_resume == "older"
    assert config.creator_boundary == 1_730_000_000
    assert config.creator_boundary_id == "aweme-9"


def test_retry_keeps_auto_tracking_creator_boundary():
    """自动追更没有 checkpoint，「只补新作品」的边界只在 targets 里。

    丢掉它重试会退化成「最新 N 条」，把已整理过的旧作品再采一遍
    （实测重试追更任务一次多出 14 条重复记录）。
    """
    run = _base(
        "auto-run",
        crawler_type="creator",
        queries=["sec-user-1"],
        targets={
            "unit": "creator",
            "units": 1,
            "max_contents_per_unit": 15,
            "creator_resume": "newer",
            "creator_boundary": 1_795_082_700,
        },
        checkpoint={},
    )

    config = run_history.build_retry_config(run)

    assert config.creator_resume == "newer"
    assert config.creator_boundary == 1_795_082_700


def test_retry_ignores_creator_checkpoint_without_boundary():
    run = _base(
        "creator-run",
        crawler_type="creator",
        queries=["sec-user-1"],
        checkpoint={"mode": "creator", "creator_id": "sec-user-1", "boundary_ts": 0},
    )

    config = run_history.build_retry_config(run)

    assert config.creator_resume == "none"
    assert config.creator_boundary == 0


def test_retry_creator_latest_limits_to_remaining_count():
    run = _base(
        "creator-run",
        crawler_type="creator",
        queries=["sec-user-1"],
        targets={
            "creator_scope": "latest",
            "max_contents_per_unit": 10,
            "max_comments_per_content": None,
        },
        checkpoint={
            "mode": "creator",
            "creator_id": "sec-user-1",
            "boundary_ts": 1_730_000_000,
            "boundary_id": "aweme-6",
            "processed": 6,
        },
    )

    config = run_history.build_retry_config(run)

    assert config.creator_resume == "older"
    assert config.max_notes_count == 4


def test_retry_creator_all_scope_keeps_no_cap():
    run = _base(
        "creator-run",
        crawler_type="creator",
        queries=["sec-user-1"],
        targets={"creator_scope": "all"},
        checkpoint={
            "mode": "creator",
            "creator_id": "sec-user-1",
            "boundary_ts": 1_730_000_000,
            "boundary_id": "aweme-6",
            "processed": 6,
        },
    )

    config = run_history.build_retry_config(run)

    assert config.creator_resume == "older"
    assert config.max_notes_count is None


def test_retry_resumes_detail_from_processed_ids():
    run = _base(
        "detail-run",
        crawler_type="detail",
        queries=["aweme-1", "aweme-2", "aweme-3"],
        checkpoint={
            "mode": "detail",
            "processed_ids": ["aweme-1", "aweme-2"],
            "total": 3,
        },
    )

    config = run_history.build_retry_config(run)

    assert config.resume_detail_ids == ["aweme-1", "aweme-2"]
    assert config.specified_ids == "aweme-1,aweme-2,aweme-3"


def test_retry_ignores_checkpoint_of_another_mode():
    # 创作者任务的断点里混进搜索页进度：按模式判定后应丢弃
    run = _base(
        "creator-run",
        crawler_type="creator",
        queries=["sec-user-1"],
        checkpoint={"mode": "search", "keyword_index": 1, "page": 2},
    )

    config = run_history.build_retry_config(run)

    assert config.creator_resume == "none"
    assert config.resume_page == 0


def test_retry_keeps_auto_rotation_when_settings_say_auto():
    # settings.account_id='' 表示采集时是自动轮换；重试必须保持自动语义
    # 重新轮换，不能把上一轮轮换出的账号钉死。
    run = _base(
        "auto-run",
        crawler_type="search",
        queries=["咖啡"],
        targets={"unit": "keyword", "units": 1},
        account_id="9e7f157f",
        settings={
            "login_type": "cookie",
            "headless": "auto",
            "enable_sub_comments": False,
            "enable_media": True,
            "start_page": 1,
            "account_id": "",
        },
    )

    config = run_history.build_retry_config(run)

    assert not config.account_id


def test_retry_pins_explicit_account_from_settings():
    run = _base(
        "pinned-run",
        crawler_type="search",
        queries=["咖啡"],
        targets={"unit": "keyword", "units": 1},
        account_id="9e7f157f",
        settings={
            "login_type": "cookie",
            "headless": "auto",
            "enable_sub_comments": False,
            "enable_media": True,
            "start_page": 1,
            "account_id": "9e7f157f",
        },
    )

    config = run_history.build_retry_config(run)

    assert config.account_id == "9e7f157f"


def test_retry_legacy_run_without_settings_account_uses_run_account():
    # 旧记录没有 settings.account_id 字段：退回 progress 里实际用过的账号
    run = _base(
        "legacy-run",
        crawler_type="search",
        queries=["咖啡"],
        targets={"unit": "keyword", "units": 1},
        account_id="9e7f157f",
        settings={
            "login_type": "cookie",
            "headless": "auto",
            "enable_sub_comments": False,
            "enable_media": True,
            "start_page": 1,
        },
    )

    config = run_history.build_retry_config(run)

    assert config.account_id == "9e7f157f"
