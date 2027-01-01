# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""系统深度优化验收测试：懒加载 jieba、事件总线、SQLite WAL、健康打分、断点续跑与 AI 指挥官。"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import ai_commander, event_bus, semantic_index, task_store, tts_video_dub
from tools import engine_health


def test_jieba_not_imported_at_module_top_level():
    for rel in (
        "server/api/services/highlights_bundle.py",
        "server/api/services/wordcloud_stats.py",
    ):
        tree = ast.parse(Path(rel).read_text(encoding="utf-8"))
        top_imports = [
            node
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        for node in top_imports:
            if isinstance(node, ast.Import):
                assert all(alias.name != "jieba" for alias in node.names), rel
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "jieba", rel


def test_task_store_wal_crud_and_prune(tmp_path, monkeypatch):
    monkeypatch.setattr(task_store.paths, "RUNTIME_DIR", tmp_path)

    for i in range(5):
        task_store.upsert(
            "demo",
            f"t{i}",
            {"id": f"t{i}", "status": "completed", "created_at": f"2027-01-01T10:0{i}:00"},
        )
    assert task_store.get("demo", "t3")["id"] == "t3"
    rows = task_store.list_tasks("demo", limit=10)
    assert len(rows) == 5
    assert rows[0]["id"] == "t4"

    pruned = task_store.prune("demo", keep=2)
    assert pruned == 3
    assert len(task_store.list_tasks("demo", limit=10)) == 2
    assert task_store.delete("demo", "t4") is True
    assert task_store.get("demo", "t4") is None


def test_engine_health_scoring_and_cooldown():
    engine_health.reset()
    domain = "example.com"
    engine_health.record_success(domain, "curl_cffi", now=100.0)
    engine_health.record_failure(domain, "httpx", "403", now=100.0)
    engine_health.record_failure(domain, "httpx", "403", now=101.0)
    engine_health.record_failure(domain, "httpx", "403", now=102.0)

    assert engine_health.is_cooling_down(domain, "httpx", now=150.0) is True
    assert engine_health.is_cooling_down(domain, "httpx", now=500.0) is False
    assert engine_health.recommend_engine(domain, ["httpx", "curl_cffi"], now=150.0) == "curl_cffi"
    snap = engine_health.snapshot()
    assert snap["tracked_pairs"] == 2
    engine_health.reset()


def test_websocket_events_endpoint():
    client = TestClient(app)
    with client.websocket_connect("/api/ws/events") as ws:
        hello = ws.receive_json()
        assert hello["topic"] == "system.connected"
        ws.send_text("ping")
        assert ws.receive_text() == "pong"
        assert event_bus.event_bus.subscriber_count() >= 1


def test_video_dub_retry_task_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(task_store.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(tts_video_dub.paths, "RUNTIME_DIR", tmp_path)
    video_file = tmp_path / "clip.mp4"
    video_file.write_bytes(b"mp4")

    mgr = tts_video_dub.VideoDubManager()
    created = mgr.create_task(media_path=str(video_file), voice_id="v1", target_lang="zh")
    tid = created["id"]
    mgr._update(tid, status="failed", error="network timeout", cues_cache=[[0.0, 1.0, "Hello"]])

    retried = mgr.retry_task(tid)
    assert retried["status"] == "queued"
    assert retried["error"] is None
    assert retried["cues_cache"] == [[0.0, 1.0, "Hello"]]


@pytest.mark.asyncio
async def test_ai_commander_local_intent_and_api(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)
    semantic_index.sync_index(
        items=[
            {
                "id": "s1",
                "source": "social",
                "platform": "dy",
                "title": "AI 效率工作流实战",
                "desc": "自动化整理素材与知识库",
            }
        ],
        force=True,
    )
    monkeypatch.setattr(ai_commander, "_try_plan_with_llm", lambda p, t: None)

    res = await ai_commander.run_command("AI 工作流")
    assert res["mode"] == "local_intent"
    assert res["tool_calls"][0]["tool"] == "search_library"
    assert len(res["hits"]) == 1

    client = TestClient(app)
    resp = client.post("/api/mcp/command", json={"prompt": "统计素材库分布"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["tool_calls"][0]["tool"] == "list_library_stats"
