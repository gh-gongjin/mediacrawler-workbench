# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐模块扩展能力单测：并发调度、失败重试、音质降级、导出、补嵌、转码与歌单订阅。"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from music.service import MusicManager
from music.settings import MusicSettings
from music.subscriptions import MusicSubscriptions
from music.types import MusicError


@pytest.fixture()
def isolated_music_env(tmp_path, monkeypatch):
    data_home = tmp_path / "data"
    downloads_dir = data_home / "Downloads"
    runtime_dir = tmp_path / "runtime"
    music_dir = downloads_dir / paths.MUSIC_DIR_NAME
    data_home.mkdir(parents=True, exist_ok=True)
    downloads_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    music_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(paths, "DATA_HOME", data_home)
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime_dir)
    from music.settings import music_settings
    music_settings.reload()
    return data_home, runtime_dir, music_dir


def test_music_settings_extended_normalization(isolated_music_env):
    settings = MusicSettings()
    updated = settings.update({
        "embed_metadata": True,
        "max_concurrency": 99,
        "default_quality": "invalid_q",
        "auto_fallback_quality": False,
        "filename_template": "flat_dash",
    })
    assert updated["embed_metadata"] is True
    assert updated["max_concurrency"] == 6
    assert updated["default_quality"] == "auto"
    assert updated["auto_fallback_quality"] is False
    assert updated["filename_template"] == "flat_dash"

    settings.reload()
    loaded = settings.get()
    assert loaded == updated


def test_music_subscriptions_crud_and_sync(isolated_music_env):
    mgr = MusicManager()

    async def _run():
        sub = await mgr.create_subscription(
            platform="qq",
            url="https://y.qq.com/n/ryqq/playlist/123",
            title="测试歌单",
            quality="mp3_320",
            known_ids=["s1"],
        )
        assert sub["known_count"] == 1
        assert len(mgr.list_subscriptions()["items"]) == 1

        fake_resolved = {
            "kind": "playlist",
            "title": "更新后歌单",
            "tracks": [
                {"id": "s1", "songmid": "s1", "title": "旧歌", "artist": "A", "vip": False},
                {"id": "s2", "songmid": "s2", "title": "新歌", "artist": "B", "vip": False},
            ],
        }
        with (
            patch.object(mgr, "resolve", AsyncMock(return_value=fake_resolved)),
            patch.object(mgr, "enqueue", AsyncMock(return_value={"jobs": [{"id": "j2"}]})),
        ):
            synced = await mgr.sync_subscription(sub["id"])
        assert synced["added"] == 1
        assert len(synced["jobs"]) == 1
        assert synced["subscription"]["title"] == "更新后歌单"
        assert synced["subscription"]["known_count"] == 2

        deleted = mgr.delete_subscription(sub["id"])
        assert deleted["status"] == "ok"
        assert mgr.list_subscriptions()["items"] == []

    asyncio.run(_run())


def test_collection_export_m3u8_and_zip(isolated_music_env):
    data_home, _, music_dir = isolated_music_env
    track_dir = music_dir / "QQ音乐" / "周杰伦"
    track_dir.mkdir(parents=True, exist_ok=True)
    audio = track_dir / "晴天.mp3"
    audio.write_bytes(b"FAKE_MP3_BYTES")
    lrc = track_dir / "晴天.lrc"
    lrc.write_text("[00:00.00]晴天\n", encoding="utf-8")
    rel = audio.relative_to(data_home).as_posix()
    (track_dir / "晴天.json").write_text(
        json.dumps({"id": "q1", "title": "晴天", "artist": "周杰伦", "duration": 269, "path": rel}),
        encoding="utf-8",
    )

    mgr = MusicManager()
    col = mgr.collection_create("我的收藏")["collection"]
    mgr.collection_update(col["collection_id"], add_paths=[rel])

    name_m3u, body_m3u, ctype_m3u = mgr.export_collection(col["collection_id"], fmt="m3u8")
    assert name_m3u.endswith(".m3u8")
    assert "mpegurl" in ctype_m3u
    text_m3u = body_m3u.decode("utf-8")
    assert "#EXTM3U" in text_m3u
    assert "#EXTINF:269,周杰伦 - 晴天" in text_m3u

    name_zip, body_zip, ctype_zip = mgr.export_collection(col["collection_id"], fmt="zip")
    assert name_zip.endswith(".zip")
    assert ctype_zip == "application/zip"
    with zipfile.ZipFile(io.BytesIO(body_zip)) as zf:
        names = set(zf.namelist())
        assert "晴天.mp3" in names
        assert "晴天.lrc" in names
        assert "playlist.m3u8" in names


def test_retry_and_quality_fallback(isolated_music_env):
    _, _, music_dir = isolated_music_env
    mgr = MusicManager()
    mgr._jobs["job_fail"] = {
        "id": "job_fail",
        "key": "qq:s1",
        "platform": "qq",
        "requested_quality": "flac",
        "quality": "flac",
        "ext": "",
        "bitrate": 0,
        "title": "Test Song",
        "artist": "Singer",
        "album": "",
        "duration": 200,
        "size": 0,
        "downloaded": 0,
        "progress": 0.0,
        "speed": 0,
        "status": "failed",
        "path": "",
        "cover": "",
        "has_lyrics": False,
        "error": "无损不可用",
        "detail": "",
        "created_at": 1.0,
        "started_at": 1.0,
        "finished_at": 2.0,
        "source": {"id": "s1", "songmid": "s1", "title": "Test Song", "artist": "Singer"},
    }
    with patch.object(mgr, "start"):
        res = mgr.retry_failed()
    assert len(res["jobs"]) == 1
    assert mgr._jobs["job_fail"]["status"] == "waiting"

    # 测试音质自动降级：flac 失败 -> mp3_320 成功
    attempted: list[str] = []

    async def fake_download(track, q_try, target_dir, stem, cookie_path, on_progress, cancelled):
        attempted.append(q_try)
        if q_try == "flac":
            raise MusicError("flac unavailable")
        target_dir.mkdir(parents=True, exist_ok=True)
        out_file = target_dir / f"{stem}.mp3"
        out_file.write_bytes(b"MP3")
        return {"path": str(out_file), "quality": "320K", "ext": "mp3", "bitrate": 320}

    async def _run():
        with (
            patch("music.service.prepare_cookie_file_live", AsyncMock(return_value=None)),
            patch.object(mgr._providers["qq"], "download_track_async", side_effect=fake_download),
        ):
            await mgr._process(mgr._jobs["job_fail"])

    asyncio.run(_run())
    assert attempted == ["flac", "mp3_320"]
    assert mgr._jobs["job_fail"]["status"] == "completed"
    assert mgr._jobs["job_fail"]["quality"] == "320K"


def test_batch_embed_and_transcode_routes(isolated_music_env):
    data_home, _, music_dir = isolated_music_env
    track_dir = music_dir / "网易云音乐" / "陈奕迅"
    track_dir.mkdir(parents=True, exist_ok=True)
    flac = track_dir / "富士山下.flac"
    flac.write_bytes(b"FAKE_FLAC")
    rel = flac.relative_to(data_home).as_posix()
    (track_dir / "富士山下.json").write_text(
        json.dumps({"id": "n1", "title": "富士山下", "artist": "陈奕迅", "path": rel}),
        encoding="utf-8",
    )

    from music import embed as embed_lib
    from music import service as music_service

    client = TestClient(app)

    def fake_transcode(cmd, capture_output=True, timeout=120):
        Path(cmd[-1]).write_bytes(b"FAKE_MP3")

        class _Proc:
            returncode = 0

        return _Proc()

    with (
        patch.object(music_service.embed_lib, "_detect", return_value="ffmpeg"),
        patch.object(
            music_service.embed_lib,
            "apply",
            return_value={"applied": True, "reason": "ok", "size": 10},
        ) as mock_embed,
        patch.object(music_service.subprocess, "run", side_effect=fake_transcode),
    ):
        r_embed = client.post("/api/music/library/embed", json={"paths": [rel]})
        assert r_embed.status_code == 200
        assert r_embed.json()["updated"] == 1
        assert mock_embed.call_args.kwargs.get("force") is True

        r_trans = client.post(
            "/api/music/library/transcode",
            json={"paths": [rel], "target_format": "mp3", "bitrate": "320k"},
        )
        assert r_trans.status_code == 200
        assert r_trans.json()["converted"] == 1
        assert (track_dir / "富士山下.mp3").is_file()
