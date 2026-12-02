# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐成品删除：离线断言。

不变量：
* 删一首歌 = 删掉它的整套落盘文件（音频、元数据、LRC、统一歌词文档、封面）。
* 只允许删音乐目录内的文件，绝对路径 / 上跳一律拒绝。
* 删完立刻从 ``library()`` 消失，不依赖下一次目录签名刷新。
* 同时从所有本地歌单里摘掉这条路径，不留「文件已丢失」。
* 个别文件失败不拖垮同批其它曲目。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import paths
from music.service import MusicManager
from music.types import MusicError

PLATFORM_LABEL = "QQ音乐"
PLATFORM_ID = "qq"


@pytest.fixture
def data_home(tmp_path, monkeypatch):
    home = tmp_path / "data_home"
    (home / "data" / "downloads" / paths.MUSIC_DIR_NAME).mkdir(parents=True)
    (home / ".runtime").mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", home / "data" / "downloads")
    monkeypatch.setattr(paths, "RUNTIME_DIR", home / ".runtime")
    return home


def _music_root() -> Path:
    return paths.DOWNLOADS_DIR / paths.MUSIC_DIR_NAME


def _write_track(artist: str = "周杰伦", title: str = "兰亭序") -> dict[str, Path]:
    folder = _music_root() / PLATFORM_LABEL / artist
    folder.mkdir(parents=True, exist_ok=True)
    audio = folder / f"{title}.flac"
    audio.write_bytes(b"fake-audio-" + title.encode("utf-8"))
    meta = {
        "platform": PLATFORM_ID,
        "songmid": "mid-1",
        "title": title,
        "artist": artist,
        "album": "魔杰座",
        "duration": 267,
        "quality": "FLAC",
        "bitrate": 900,
        "collected_at": "2026-11-09T10:41:00",
    }
    meta_path = folder / f"{title}.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    lrc = folder / f"{title}.lrc"
    lrc.write_text("[00:00.00]兰亭序", encoding="utf-8")
    lyrics_json = folder / f"{title}.lyrics.json"
    lyrics_json.write_text('{"lines": []}', encoding="utf-8")
    cover = folder / f"{title}-cover.jpg"
    cover.write_bytes(b"fake-cover")
    return {
        "folder": folder,
        "audio": audio,
        "meta": meta_path,
        "lrc": lrc,
        "lyrics_json": lyrics_json,
        "cover": cover,
    }


def _track_path(manager: MusicManager) -> str:
    groups = manager.library()["groups"]
    assert groups and groups[0]["tracks"]
    return groups[0]["tracks"][0]["path"]


def test_delete_removes_audio_sidecars_and_collection_refs(data_home):
    manager = MusicManager()
    files = _write_track()
    track_path = _track_path(manager)

    collection_id = manager.collection_create("开车听")["collection"]["collection_id"]
    manager.collection_update(collection_id, add_paths=[track_path])
    assert manager.collections()["collections"][0]["count"] == 1

    result = manager.delete_tracks([track_path])

    assert result["deleted"] == 1
    assert result["failed"] == []
    assert result["collections_changed"] == 1
    for key in ("audio", "meta", "lrc", "lyrics_json", "cover"):
        assert not files[key].exists(), key
    # 空歌手目录与平台目录一起收掉，只留音乐根目录
    assert not files["folder"].exists()
    assert _music_root().is_dir()

    assert manager.library()["total"] == 0
    collection = manager.collections()["collections"][0]
    assert collection["tracks"] == []
    assert collection["missing_count"] == 0


def test_delete_rejects_paths_outside_music_root(data_home):
    manager = MusicManager()
    outside = paths.DATA_HOME / "data" / "other" / "song.mp3"
    outside.parent.mkdir(parents=True)
    outside.write_bytes(b"x")

    result = manager.delete_tracks(["data/other/song.mp3", "../escape.mp3"])

    assert result["deleted"] == 0
    assert outside.is_file()
    assert [item["reason"] for item in result["failed"]] == [
        "路径不在音乐目录内",
        "路径不在音乐目录内",
    ]


def test_delete_rejects_sidecar_only_paths(data_home):
    manager = MusicManager()
    files = _write_track()
    track_path = _track_path(manager)
    sidecar = str(files["meta"].relative_to(paths.DATA_HOME)).replace("\\", "/")

    result = manager.delete_tracks([sidecar])

    assert result["deleted"] == 0
    assert result["failed"][0]["reason"] == "不是音频文件"
    assert files["meta"].is_file()
    assert files["audio"].is_file()
    assert _track_path(manager) == track_path


def test_delete_missing_file_is_reported_without_failing_batch(data_home):
    manager = MusicManager()
    files = _write_track()
    track_path = _track_path(manager)
    assert manager.delete_tracks([track_path])["deleted"] == 1

    again = manager.delete_tracks([track_path])
    assert again["deleted"] == 0
    assert again["failed"][0]["path"] == track_path.replace("\\", "/")
    assert "不存在" in again["failed"][0]["reason"]
    assert not files["audio"].exists()


def test_library_reflects_delete_immediately(data_home):
    manager = MusicManager()
    _write_track(artist="歌手A", title="第一首")
    _write_track(artist="歌手B", title="第二首")
    assert manager.library()["total"] == 2

    target = manager.library()["groups"][0]["tracks"][0]["path"]
    assert manager.delete_tracks([target])["deleted"] == 1

    result = manager.library()
    assert result["total"] == 1
    assert all(
        track["path"] != target
        for group in result["groups"]
        for track in group["tracks"]
    )


def test_delete_route_maps_manager_result(monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routers import music as music_routes

    class _RouteManager:
        def __init__(self):
            self.paths = []

        def delete_tracks(self, paths_value):
            self.paths = list(paths_value)
            return {
                "deleted": 1,
                "failed": [],
                "collections_changed": 1,
            }

    stub = _RouteManager()
    monkeypatch.setattr(music_routes, "music_manager", stub)
    client = TestClient(app)

    response = client.post(
        "/api/music/library/delete",
        json={"paths": ["data/downloads/Music/QQ音乐/周杰伦/兰亭序.flac"]},
    )

    assert response.status_code == 200
    assert response.json()["deleted"] == 1
    assert stub.paths == ["data/downloads/Music/QQ音乐/周杰伦/兰亭序.flac"]


def _locked_error() -> PermissionError:
    error = PermissionError(13, "in use")
    error.winerror = 32
    return error


def test_delete_tracks_retries_transient_file_lock(data_home, monkeypatch):
    """播放器/杀软短暂占用：退避重试一次就够，不该直接判失败。"""
    manager = MusicManager()
    files = _write_track()
    track_path = _track_path(manager)
    real_unlink = Path.unlink
    attempts = {"audio": 0}

    def flaky_unlink(self, *args, **kwargs):
        if self == files["audio"] and attempts["audio"] == 0:
            attempts["audio"] += 1
            raise _locked_error()
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)

    result = manager.delete_tracks([track_path])

    assert result["deleted"] == 1
    assert result["failed"] == []
    assert attempts["audio"] == 1
    assert not files["audio"].exists()


def test_delete_tracks_reports_locked_file_reason(data_home, monkeypatch):
    """句柄一直不释放时给出可操作文案，而不是抛 OSError 变成 500。"""
    manager = MusicManager()
    files = _write_track()
    track_path = _track_path(manager)
    real_unlink = Path.unlink

    def locked_unlink(self, *args, **kwargs):
        if self == files["audio"]:
            raise _locked_error()
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", locked_unlink)

    result = manager.delete_tracks([track_path])

    assert result["deleted"] == 0
    assert "正在被使用" in result["failed"][0]["reason"]
    assert files["audio"].is_file()


def test_library_delete_maps_music_failure_without_500(monkeypatch):
    """素材库删音乐失败时按条返回原因，HTTP 状态仍是 200。"""
    from fastapi.testclient import TestClient

    import music.service as music_service
    from api.main import app

    class _Manager:
        def delete_tracks(self, paths_value):
            return {
                "deleted": 0,
                "failed": [
                    {"path": paths_value[0], "reason": "文件正在被使用，请先停止播放"}
                ],
                "collections_changed": 0,
            }

    monkeypatch.setattr(music_service, "music_manager", _Manager())

    response = TestClient(app).post(
        "/api/library/delete", json={"ids": ["music:data/downloads/Music/a.flac"]}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] == 0
    assert "正在被使用" in body["failed"][0]["reason"]


def test_delete_route_maps_music_error(monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routers import music as music_routes

    class _RouteManager:
        def delete_tracks(self, paths_value):
            raise MusicError("删除请求无效", status_code=400)

    monkeypatch.setattr(music_routes, "music_manager", _RouteManager())
    client = TestClient(app)

    response = client.post("/api/music/library/delete", json={"paths": ["x"]})
    assert response.status_code == 400
    assert response.json()["detail"]["message"] == "删除请求无效"
