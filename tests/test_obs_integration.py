# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""OBS Studio WebSocket 联动、自动入库、弹幕触发与叠加层接口测试。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from api.main import app
from api.services import library_extensions, obs as obs_module
import paths


@pytest.fixture()
def obs_env(monkeypatch, tmp_path):
    runtime_dir = tmp_path / ".runtime"
    data_dir = tmp_path / "data"
    runtime_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime_dir)
    monkeypatch.setattr(paths, "DATA_DIR", data_dir)
    monkeypatch.setattr(library_extensions, "RUNTIME_DIR", runtime_dir)
    service = obs_module.ObsService()
    monkeypatch.setattr(obs_module, "obs_service", service)
    from api.routers import obs as obs_router

    monkeypatch.setattr(obs_router, "obs_service", service)
    return service, tmp_path


def test_compute_obs_auth_matches_v5_spec():
    salt = "testsalt"
    challenge = "testchallenge"
    password = "secret"
    secret = base64.b64encode(hashlib.sha256(f"{password}{salt}".encode()).digest()).decode()
    expected = base64.b64encode(hashlib.sha256(f"{secret}{challenge}".encode()).digest()).decode()
    assert obs_module.compute_obs_auth(password, salt, challenge) == expected


def test_obs_settings_roundtrip_and_api(obs_env):
    client = TestClient(app)
    resp = client.get("/api/obs/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is False
    assert body["settings"]["port"] == 4455

    put_resp = client.put(
        "/api/obs/settings",
        json={
            "host": "127.0.0.1",
            "port": 4456,
            "auto_import_recordings": True,
            "danmaku_replay_enabled": True,
            "danmaku_replay_threshold": 15,
            "danmaku_replay_keywords": ["高能", "绝杀"],
        },
    )
    assert put_resp.status_code == 200
    saved = put_resp.json()["settings"]
    assert saved["port"] == 4456
    assert saved["danmaku_replay_enabled"] is True
    assert saved["danmaku_replay_threshold"] == 15
    assert saved["danmaku_replay_keywords"] == ["高能", "绝杀"]


def test_import_to_library_registers_obs_record_and_library_item(obs_env, monkeypatch):
    _service, tmp_path = obs_env
    clip = tmp_path / "Replay_2026-12-16.mp4"
    clip.write_bytes(b"fake-mp4-data")

    imported_calls = []
    orig_import = library_extensions.import_local_paths

    def spy_import(paths_list, tags=None):
        imported_calls.append((paths_list, tags))
        return orig_import(paths_list, tags=tags)

    monkeypatch.setattr(library_extensions, "import_local_paths", spy_import)

    rec = obs_module._import_to_library(str(clip), "replay", scene="游戏主场景")
    assert rec["kind"] == "replay"
    assert rec["imported"] is True
    assert imported_calls == [([str(clip)], ["OBS回放"])]

    records = obs_module.load_records()
    assert len(records) == 1
    assert records[0]["id"] == rec["id"]

    client = TestClient(app)
    del_resp = client.delete(f"/api/obs/records/{rec['id']}")
    assert del_resp.status_code == 200
    assert obs_module.load_records() == []


@pytest.mark.asyncio
async def test_danmaku_keyword_and_burst_trigger_replay_with_cooldown(obs_env, monkeypatch):
    service, _tmp = obs_env
    obs_module.save_settings(
        {
            "danmaku_replay_enabled": True,
            "danmaku_replay_threshold": 4,
            "danmaku_replay_keywords": ["名场面"],
            "danmaku_replay_cooldown_sec": 60,
        }
    )
    service._connected = True
    service._replay_buffer_active = True

    triggered: list[str] = []

    async def fake_replay(action: str):
        triggered.append(action)
        return service.get_status()

    monkeypatch.setattr(service, "replay_buffer", fake_replay)

    # 1. 关键词命中应立即触发一次
    service.on_danmaku_event({"text": "刚才这个操作太名场面了！"})
    await asyncio.sleep(0)
    assert triggered == ["save"]

    # 2. 冷却期内再次命中关键词或刷屏不应重复触发
    service.on_danmaku_event({"text": "名场面"})
    await asyncio.sleep(0)
    assert triggered == ["save"]

    # 3. 过冷却期后，连续弹幕达到阈值也应触发
    service._last_auto_replay_at = 0.0
    for i in range(4):
        service.on_danmaku_event({"text": f"普通弹幕 {i}"})
    await asyncio.sleep(0)
    assert triggered == ["save", "save"]


def test_lyrics_overlay_endpoint_roundtrip(obs_env):
    client = TestClient(app)
    post = client.post(
        "/api/obs/overlay/lyrics",
        json={
            "playing": True,
            "title": "晴天",
            "artist": "周杰伦",
            "current_time": 42.5,
            "line_text": "从前从前有个人爱你很久",
            "line_trans": "",
            "next_text": "但偏偏风渐渐把距离吹得好远",
        },
    )
    assert post.status_code == 200
    get_resp = client.get("/api/obs/overlay/lyrics")
    assert get_resp.status_code == 200
    data = get_resp.json()
    assert data["playing"] is True
    assert data["title"] == "晴天"
    assert data["line_text"] == "从前从前有个人爱你很久"
