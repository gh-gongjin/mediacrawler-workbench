# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import importlib
import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import data as data_router
from api.schemas import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
from api.services import run_history
from api.services.crawler_manager import CrawlerManager


def _epoch_ms(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_runs_group_records_into_registered_run_and_legacy_batch(tmp_path, monkeypatch):
    _write_jsonl(
        tmp_path / "douyin" / "jsonl" / "search_contents_2026-10-22.jsonl",
        [
            {
                "aweme_id": "run-note",
                "title": "in run",
                "nickname": "a",
                "last_modify_ts": _epoch_ms("2026-10-22T10:00:03"),
                "source_keyword": "猫",
            },
            {
                "aweme_id": "legacy-note",
                "title": "before run",
                "nickname": "b",
                "last_modify_ts": _epoch_ms("2026-10-22T09:00:00"),
                "source_keyword": "狗",
            },
        ],
    )
    _write_jsonl(
        tmp_path / "douyin" / "jsonl" / "search_comments_2026-10-22.jsonl",
        [
            {
                "comment_id": "run-comment",
                "content": "in run",
                "last_modify_ts": _epoch_ms("2026-10-22T10:00:05"),
            },
            {
                "comment_id": "legacy-comment",
                "content": "before run",
                "last_modify_ts": _epoch_ms("2026-10-22T09:00:05"),
            },
        ],
    )
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    data_router._RECORD_CACHE.clear()
    monkeypatch.setattr(
        data_router.run_history,
        "load_runs",
        lambda: [
            {
                "run_id": "abc123",
                "started_at": "2026-10-22T10:00:00",
                "finished_at": "2026-10-22T10:00:30",
                "platform": "dy",
                "crawler_type": "search",
                "queries": ["猫"],
                "save_option": "jsonl",
                "targets": {
                    "unit": "keyword",
                    "units": 1,
                    "max_contents": 15,
                    "max_comments": 30,
                    "max_contents_per_unit": 15,
                    "max_comments_per_content": 10,
                    "comments_enabled": True,
                    "creator_scope": None,
                    "creator_since_date": None,
                },
            }
        ],
    )

    client = TestClient(app)
    runs = client.get("/api/data/runs").json()["runs"]

    assert [run["id"] for run in runs] == [
        "run:abc123",
        "legacy:dy:2026-10-22:search",
    ]
    assert runs[0]["notes"] == 1
    assert runs[0]["comments"] == 1
    assert runs[0]["queries"] == ["猫"]
    assert runs[0]["targets"]["max_contents_per_unit"] == 15
    assert runs[0]["targets"]["max_comments_per_content"] == 10
    assert runs[0]["targets"]["comments_enabled"] is True
    assert runs[1].get("targets") is None
    assert runs[1]["notes"] == 1
    assert runs[1]["comments"] == 1

    run_notes = client.get(
        "/api/data/records", params={"kind": "note", "run": "run:abc123"}
    ).json()
    legacy_notes = client.get(
        "/api/data/records",
        params={"kind": "note", "run": "legacy:dy:2026-10-22:search"},
    ).json()
    run_comments = client.get(
        "/api/data/records", params={"kind": "comment", "run": "run:abc123"}
    ).json()

    assert [item["id"] for item in run_notes["items"]] == ["run-note"]
    assert [item["id"] for item in legacy_notes["items"]] == ["legacy-note"]
    assert [item["id"] for item in run_comments["items"]] == ["run-comment"]


def test_run_history_upserts_finished_run(tmp_path, monkeypatch):
    runs_path = tmp_path / "crawler_runs.json"
    monkeypatch.setattr(run_history, "RUNS_PATH", runs_path)
    progress = {
        "run_id": "abc123",
        "started_at": "2026-10-22T10:00:00",
        "finished_at": None,
        "platform": "dy",
        "crawler_type": "search",
        "save_option": "jsonl",
        "queries": ["猫"],
        "targets": {},
        "counts": {"contents": 0, "comments": 0},
    }

    run_history.record_run(progress)
    progress["finished_at"] = "2026-10-22T10:01:00"
    run_history.record_run(progress)

    runs = run_history.load_runs()
    assert len(runs) == 1
    assert runs[0]["finished_at"] == "2026-10-22T10:01:00"


def test_progress_from_manager_finds_its_records(tmp_path, monkeypatch):
    progress = CrawlerManager()._build_progress(
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.SEARCH,
            keywords="猫,狗",
        )
    )
    timestamp = int(datetime.fromisoformat(progress["started_at"]).timestamp() * 1000)
    _write_jsonl(
        tmp_path / "douyin" / "jsonl" / "search_contents_2026-10-22.jsonl",
        [
            {
                "aweme_id": "fresh-note",
                "title": "fresh",
                "nickname": "a",
                "last_modify_ts": timestamp,
            }
        ],
    )
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    data_router._RECORD_CACHE.clear()
    monkeypatch.setattr(data_router.run_history, "load_runs", lambda: [progress])

    runs = TestClient(app).get("/api/data/runs").json()["runs"]

    assert len(runs) == 1
    assert runs[0]["id"] == f"run:{progress['run_id']}"
    assert runs[0]["queries"] == ["猫", "狗"]
    assert runs[0]["targets"]["units"] == 2
    assert runs[0]["targets"]["max_contents"] == progress["targets"]["max_contents"]
    assert runs[0]["notes"] == 1


def test_comments_filter_by_note_id(tmp_path, monkeypatch):
    _write_jsonl(
        tmp_path / "douyin" / "jsonl" / "search_comments_2026-10-22.jsonl",
        [
            {
                "comment_id": "comment-a1",
                "aweme_id": "note-a",
                "content": "a1",
                "last_modify_ts": _epoch_ms("2026-10-22T10:00:05"),
            },
            {
                "comment_id": "comment-a2",
                "aweme_id": "note-a",
                "content": "a2",
                "last_modify_ts": _epoch_ms("2026-10-22T10:00:06"),
            },
            {
                "comment_id": "comment-b1",
                "aweme_id": "note-b",
                "content": "b1",
                "last_modify_ts": _epoch_ms("2026-10-22T10:00:07"),
            },
        ],
    )
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    data_router._RECORD_CACHE.clear()

    client = TestClient(app)
    filtered = client.get(
        "/api/data/records", params={"kind": "comment", "note_id": "note-a"}
    ).json()
    all_comments = client.get(
        "/api/data/records", params={"kind": "comment"}
    ).json()

    assert filtered["total"] == 2
    assert {item["id"] for item in filtered["items"]} == {"comment-a1", "comment-a2"}
    assert all(item["note_id"] == "note-a" for item in filtered["items"])
    assert all_comments["total"] == 3


@pytest.mark.asyncio
async def test_stop_marks_progress_as_stopped(tmp_path, monkeypatch):
    manager = CrawlerManager()
    runtime = tmp_path / ".runtime"
    runtime.mkdir()
    # 进度文件路径由模块级 RUNTIME_DIR 决定，直接替换它来隔离临时目录
    manager_module = importlib.import_module("api.services.crawler_manager")
    monkeypatch.setattr(manager_module, "RUNTIME_DIR", runtime)
    progress = {
        "run_id": "abc123",
        "started_at": "2026-10-22T10:00:00",
        "finished_at": None,
        "platform": "dy",
        "crawler_type": "search",
        "save_option": "jsonl",
        "queries": ["猫"],
        "tracking": True,
        "counts": {"contents": 1, "comments": 0},
        "targets": {},
        "updated_at": None,
    }
    progress_file = runtime / "crawler_progress.json"
    progress_file.write_text(json.dumps(progress), encoding="utf-8")
    manager._progress = progress
    manager.status = "running"

    class FakeProcess:
        pid = 4242

        def __init__(self):
            self.polls = 0

        def poll(self):
            self.polls += 1
            return None if self.polls == 1 else 0

        def kill(self):
            pass

    manager.process = FakeProcess()
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(run_history, "record_run", lambda data: None)

    assert await manager.stop() is True

    saved = json.loads(progress_file.read_text(encoding="utf-8"))
    assert saved["stopped"] is True
    assert saved["finished_at"]
    assert manager.get_status()["progress"]["stopped"] is True


def test_platform_folder_aliases():
    assert data_router._platform_from_path("douyin/jsonl/a.jsonl") == "dy"
    assert data_router._platform_from_path("kuaishou/csv/a.csv") == "ks"
    assert data_router._platform_from_path("weibo/json/a.json") == "wb"
    assert data_router._platform_from_path("bilibili/json/a.json") == "bili"
