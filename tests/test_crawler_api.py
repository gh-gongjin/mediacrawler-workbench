# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""API-level coverage for start/stop/logs/websocket and log persistence."""

import asyncio
import contextlib
import importlib
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import crawler as crawler_router
from api.schemas import CrawlerStartRequest, CrawlerTypeEnum, LogEntry, PlatformEnum
from api.services.crawler_manager import CrawlerManager

manager_module = importlib.import_module("api.services.crawler_manager")


class _FakeProcess:
    def __init__(self):
        self.pid = 4321
        self.returncode = 0
        self.stdout = io.StringIO("")

    def poll(self):
        return None


def _client() -> TestClient:
    return TestClient(app)


def test_start_reports_success(monkeypatch):
    async def fake_start(request):
        return True

    monkeypatch.setattr(crawler_router.crawler_manager, "start", fake_start)

    response = _client().post(
        "/api/crawler/start",
        json={
            "platform": "xhs",
            "crawler_type": "search",
            "keywords": "a",
            "headless": "headless",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_start_rejects_duplicate_run(monkeypatch):
    async def fake_start(request):
        return False

    monkeypatch.setattr(crawler_router.crawler_manager, "start", fake_start)
    monkeypatch.setattr(manager_module.crawler_manager, "process", _FakeProcess())

    response = _client().post(
        "/api/crawler/start",
        json={"platform": "xhs", "crawler_type": "search", "keywords": "a"},
    )

    assert response.status_code == 400
    assert "already running" in response.json()["detail"]


def test_start_failure_without_process_is_500(monkeypatch):
    async def fake_start(request):
        return False

    monkeypatch.setattr(crawler_router.crawler_manager, "start", fake_start)
    monkeypatch.setattr(manager_module.crawler_manager, "process", None)

    response = _client().post(
        "/api/crawler/start",
        json={"platform": "xhs", "crawler_type": "search", "keywords": "a"},
    )

    assert response.status_code == 500


def test_stop_without_process_is_400(monkeypatch):
    async def fake_stop():
        return False

    monkeypatch.setattr(crawler_router.crawler_manager, "stop", fake_stop)
    monkeypatch.setattr(manager_module.crawler_manager, "process", None)

    response = _client().post("/api/crawler/stop")

    assert response.status_code == 400
    assert "No crawler" in response.json()["detail"]


def test_logs_endpoint_returns_latest_entries(monkeypatch):
    manager = crawler_router.crawler_manager
    entries = [
        LogEntry(id=index, timestamp="10:00:00", level="info", message=f"line-{index}")
        for index in range(1, 6)
    ]
    monkeypatch.setattr(manager, "_logs", entries)

    payload = _client().get("/api/crawler/logs", params={"limit": 2}).json()

    assert [item["message"] for item in payload["logs"]] == ["line-4", "line-5"]


def test_status_websocket_pushes_current_status(monkeypatch):
    manager = crawler_router.crawler_manager
    monkeypatch.setattr(manager, "status", "idle")
    monkeypatch.setattr(manager, "current_config", None)
    monkeypatch.setattr(manager, "_progress", None)

    with _client().websocket_connect("/api/ws/status") as websocket:
        payload = websocket.receive_json()

    assert payload["status"] == "idle"
    assert payload["progress"] is None


def test_logs_websocket_replays_existing_entries(monkeypatch):
    manager = crawler_router.crawler_manager
    entries = [LogEntry(id=1, timestamp="10:00:00", level="info", message="hello")]
    monkeypatch.setattr(manager, "_logs", entries)

    with _client().websocket_connect("/api/ws/logs") as websocket:
        payload = websocket.receive_json()

    assert payload["message"] == "hello"


@pytest.mark.asyncio
async def test_start_exports_progress_env_for_database_save(tmp_path, monkeypatch):
    manager = CrawlerManager()
    monkeypatch.setattr(
        CrawlerManager, "progress_path", property(lambda self: tmp_path / "progress.json")
    )
    monkeypatch.setattr(CrawlerManager, "log_dir", property(lambda self: tmp_path / "logs"))
    monkeypatch.setattr(manager_module.run_history, "record_run", lambda progress: None)

    async def noop(self):
        return None

    monkeypatch.setattr(CrawlerManager, "_read_output", noop)

    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs["env"]
        return _FakeProcess()

    monkeypatch.setattr(manager_module.subprocess, "Popen", fake_popen)

    request = CrawlerStartRequest(
        platform=PlatformEnum.XHS,
        crawler_type=CrawlerTypeEnum.SEARCH,
        keywords="a",
        save_option="sqlite",
        headless="headless",
    )

    assert await manager.start(request) is True
    try:
        assert captured["env"]["MEDIA_WORKBENCH_PROGRESS_FILE"] == str(tmp_path / "progress.json")
        assert captured["cmd"][captured["cmd"].index("--save_data_option") + 1] == "sqlite"
        seeded = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
        assert seeded["counting"] is True
        assert seeded["tracking"] is False
    finally:
        if manager._read_task:
            manager._read_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await manager._read_task
        manager.process = None


@pytest.mark.asyncio
async def test_start_keeps_progress_env_for_file_save(tmp_path, monkeypatch):
    manager = CrawlerManager()
    monkeypatch.setattr(
        CrawlerManager, "progress_path", property(lambda self: tmp_path / "progress.json")
    )
    monkeypatch.setattr(CrawlerManager, "log_dir", property(lambda self: tmp_path / "logs"))
    monkeypatch.setattr(manager_module.run_history, "record_run", lambda progress: None)

    async def noop(self):
        return None

    monkeypatch.setattr(CrawlerManager, "_read_output", noop)

    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["env"] = kwargs["env"]
        return _FakeProcess()

    monkeypatch.setattr(manager_module.subprocess, "Popen", fake_popen)

    request = CrawlerStartRequest(
        platform=PlatformEnum.XHS,
        crawler_type=CrawlerTypeEnum.SEARCH,
        keywords="a",
        save_option="jsonl",
        headless="headless",
    )

    assert await manager.start(request) is True
    try:
        assert "MEDIA_WORKBENCH_PROGRESS_FILE" in captured["env"]
    finally:
        if manager._read_task:
            manager._read_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await manager._read_task
        manager.process = None


def test_logs_are_persisted_per_run(tmp_path, monkeypatch):
    monkeypatch.setattr(CrawlerManager, "log_dir", property(lambda self: tmp_path))
    log_path = tmp_path / "run1.log"
    log_path.write_text(
        json.dumps(
            {"id": 1, "timestamp": "10:00:00", "level": "info", "message": "first"},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    manager = CrawlerManager()
    manager.restore_logs()

    assert [entry.message for entry in manager.logs] == ["first"]
    entry = manager._create_log_entry("second")
    assert entry.id == 2
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1])["message"] == "second"


def _write_preview(tmp_path):
    path = tmp_path / "homefeed_preview_dy_abc123.json"
    path.write_text(
        json.dumps(
            {
                "platform": "dy",
                "fetched_at": "2026-11-12T10:00:00",
                "candidates": [
                    {"aweme_id": "a1", "title": "作品 1", "cover": "", "author": "", "liked_count": 3},
                    {"aweme_id": "a2", "title": "作品 2", "cover": "", "author": "", "liked_count": 0},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_homefeed_preview_marks_collected_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    _write_preview(tmp_path)
    monkeypatch.setattr(
        crawler_router, "_run_notes_index", lambda: ({}, {"a1": {"id": "a1"}})
    )
    monkeypatch.setattr(
        crawler_router,
        "_live_states",
        lambda status: {},
    )
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "idle", "platforms": {}},
    )
    monkeypatch.setattr(crawler_router, "_find_run", lambda run_id: {})
    monkeypatch.setattr(crawler_router, "_latest_preview_run", lambda platform: {})

    response = _client().get("/api/crawler/homefeed/preview", params={"platform": "dy"})

    assert response.status_code == 200
    body = response.json()
    assert body["run_id"] == "abc123"
    assert [item["collected"] for item in body["candidates"]] == [True, False]
    assert body["totals"] == {"fetched": 2, "collected": 1, "skipped": 0}


def test_homefeed_preview_proxies_remote_cover_to_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    path = tmp_path / "homefeed_preview_dy_cov123.json"
    path.write_text(
        json.dumps(
            {
                "platform": "dy",
                "candidates": [
                    {
                        "aweme_id": "a1",
                        "title": "one",
                        "cover": "https://p9-pc-sign.douyinpic.com/cover.jpg?x-expires=1",
                    },
                    {"aweme_id": "a2", "title": "two", "cover": ""},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(crawler_router, "_run_notes_index", lambda: ({}, {}))
    monkeypatch.setattr(crawler_router, "_live_states", lambda status: {})
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "idle", "platforms": {}},
    )
    monkeypatch.setattr(crawler_router, "_find_run", lambda run_id: {})
    monkeypatch.setattr(crawler_router, "_latest_preview_run", lambda platform: {})

    response = _client().get("/api/crawler/homefeed/preview", params={"platform": "dy"})
    assert response.status_code == 200
    candidates = response.json()["candidates"]
    assert candidates[0]["cover"].startswith("/api/data/cover-cache/dy/a1?u=")
    assert candidates[1]["cover"] == ""


def test_homefeed_collect_starts_detail_run_with_picked_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    _write_preview(tmp_path)
    monkeypatch.setattr(crawler_router, "_find_run", lambda run_id: {})
    monkeypatch.setattr(crawler_router, "_latest_preview_run", lambda platform: {})
    monkeypatch.setattr(crawler_router.crawler_manager, "is_running", lambda *a: False)
    monkeypatch.setattr(
        crawler_router,
        "check_chrome_available_for_platform",
        lambda platform: {"available": True},
    )

    captured: dict = {}

    async def fake_start(config):
        captured["config"] = config
        return True

    monkeypatch.setattr(crawler_router.crawler_manager, "start", fake_start)
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "running", "platforms": {"dy": {"progress": {"run_id": "newrun1"}}}},
    )

    response = _client().post(
        "/api/crawler/homefeed/collect",
        json={"platform": "dy", "run_id": "abc123", "aweme_ids": ["a2", "a2", "not-exist"]},
    )

    assert response.status_code == 200
    assert response.json()["run_id"] == "newrun1"
    assert response.json()["count"] == 1
    config = captured["config"]
    assert config.crawler_type == CrawlerTypeEnum.DETAIL
    assert config.specified_ids == "a2"
    assert config.preview_only is False
    assert config.max_notes_count == 1


def test_homefeed_collect_rejects_unknown_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    _write_preview(tmp_path)
    monkeypatch.setattr(crawler_router, "_find_run", lambda run_id: {})

    response = _client().post(
        "/api/crawler/homefeed/collect",
        json={"platform": "dy", "run_id": "abc123", "aweme_ids": ["nope"]},
    )

    assert response.status_code == 400
    assert "没有勾选任何有效的作品" in response.json()["detail"]


def test_homefeed_collect_requires_preview_file(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)

    response = _client().post(
        "/api/crawler/homefeed/collect",
        json={"platform": "dy", "run_id": "missing", "aweme_ids": ["a1"]},
    )

    assert response.status_code == 400
    assert "预览结果不存在或已过期" in response.json()["detail"]


def test_preview_only_is_rejected_outside_homefeed_and_search():
    from pydantic import ValidationError

    for crawler_type in (CrawlerTypeEnum.DETAIL, CrawlerTypeEnum.CREATOR):
        with pytest.raises(ValidationError):
            CrawlerStartRequest(
                platform=PlatformEnum.DOUYIN,
                crawler_type=crawler_type,
                keywords="a",
                preview_only=True,
            )

    allowed = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.SEARCH,
        keywords="a",
        preview_only=True,
    )
    assert allowed.preview_only is True


def _write_search_preview(tmp_path):
    path = tmp_path / "search_preview_dy_abc123.json"
    path.write_text(
        json.dumps(
            {
                "platform": "dy",
                "fetched_at": "2026-11-20T10:00:00",
                "candidates": [
                    {
                        "aweme_id": "s1",
                        "title": "露营 1",
                        "cover": "",
                        "author": "作者 A",
                        "liked_count": 12,
                        "play_url": "https://example.com/1.mp4",
                    },
                    {"aweme_id": "s2", "title": "桌搭 2", "cover": "", "author": "", "liked_count": 0},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_search_preview_reads_search_files_only(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    _write_search_preview(tmp_path)
    # 同目录下的 homefeed 预览不能被搜索预览捡走
    _write_preview(tmp_path)
    monkeypatch.setattr(
        crawler_router, "_run_notes_index", lambda: ({}, {"s1": {"id": "s1"}})
    )
    monkeypatch.setattr(crawler_router, "_live_states", lambda status: {})
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "idle", "platforms": {}},
    )
    monkeypatch.setattr(
        crawler_router,
        "_find_run",
        lambda run_id: {"queries": ["露营装备", "桌搭"]},
    )

    response = _client().get("/api/crawler/search/preview", params={"platform": "dy"})

    assert response.status_code == 200
    body = response.json()
    assert body["run_id"] == "abc123"
    assert body["keywords"] == ["露营装备", "桌搭"]
    assert [item["aweme_id"] for item in body["candidates"]] == ["s1", "s2"]
    assert [item["collected"] for item in body["candidates"]] == [True, False]
    assert body["candidates"][0]["play_url"] == "https://example.com/1.mp4"


def test_search_collect_starts_targeted_detail_run(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    _write_search_preview(tmp_path)
    monkeypatch.setattr(crawler_router, "_find_run", lambda run_id: {})
    monkeypatch.setattr(
        crawler_router, "_latest_preview_run", lambda platform, kind="homefeed": {}
    )
    monkeypatch.setattr(crawler_router.crawler_manager, "is_running", lambda *a: False)
    monkeypatch.setattr(
        crawler_router,
        "check_chrome_available_for_platform",
        lambda platform: {"available": True},
    )

    captured: dict = {}

    async def fake_start(config):
        captured["config"] = config
        return True

    monkeypatch.setattr(crawler_router.crawler_manager, "start", fake_start)
    monkeypatch.setattr(
        crawler_router.crawler_manager,
        "get_status",
        lambda: {"status": "running", "platforms": {"dy": {"progress": {"run_id": "newrun2"}}}},
    )

    response = _client().post(
        "/api/crawler/search/collect",
        json={
            "platform": "dy",
            "run_id": "abc123",
            "aweme_ids": ["s2", "s2", "nope"],
            "enable_media": True,
            "enable_comments": False,
        },
    )

    assert response.status_code == 200
    assert response.json()["run_id"] == "newrun2"
    assert response.json()["count"] == 1
    config = captured["config"]
    assert config.crawler_type == CrawlerTypeEnum.DETAIL
    assert config.specified_ids == "s2"
    assert config.enable_comments is False
    assert config.max_notes_count == 1


def test_search_media_rejects_unknown_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    _write_search_preview(tmp_path)

    response = _client().get(
        "/api/crawler/search/media",
        params={"platform": "dy", "run_id": "abc123", "aweme_id": "nope"},
    )

    assert response.status_code == 404
    assert "预览候选不存在" in response.json()["detail"]


def test_search_media_forwards_range_and_headers(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_router, "RUNTIME_DIR", tmp_path)
    _write_search_preview(tmp_path)

    seen: dict = {}

    class FakeUpstream:
        status_code = 206
        headers = {
            "content-type": "video/mp4",
            "content-range": "bytes 0-3/100",
            "accept-ranges": "bytes",
        }

        async def aiter_raw(self):
            yield b"data"

        async def aclose(self):
            return None

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def build_request(self, method, url, headers):
            seen["url"] = url
            seen["headers"] = headers
            return {"method": method, "url": url, "headers": headers}

        async def send(self, request, stream=False):
            return FakeUpstream()

        async def aclose(self):
            return None

    monkeypatch.setattr(crawler_router.httpx, "AsyncClient", FakeClient)

    response = _client().get(
        "/api/crawler/search/media",
        params={"platform": "dy", "run_id": "abc123", "aweme_id": "s1"},
        headers={"Range": "bytes=0-3"},
    )

    assert seen["url"] == "https://example.com/1.mp4"
    assert seen["headers"]["Range"] == "bytes=0-3"
    assert seen["headers"]["Referer"] == "https://www.douyin.com/"
    assert response.status_code == 206
    assert response.content == b"data"
    assert response.headers["content-range"] == "bytes 0-3/100"
    assert response.headers["accept-ranges"] == "bytes"


def test_build_command_passes_preview_flag_and_path():
    manager = CrawlerManager()
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.HOME_FEED,
        preview_only=True,
        max_notes_count=10,
    )
    preview_path = Path("/tmp/homefeed_preview_dy_run9.json")

    progress = manager._build_progress(request, request_account_id="")
    cmd = manager._build_command(request, False, None, preview_path)

    assert progress["settings"]["preview"] is True
    assert "--preview_only" in cmd
    assert cmd[cmd.index("--preview_only") + 1] == "true"
    assert cmd[cmd.index("--homefeed_preview_path") + 1] == str(preview_path)
