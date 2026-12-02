# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐下载队列：重启重排、去重命中、取消清理与会员入队门禁。"""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import paths
from music.service import MusicManager, _music_root
from music.types import MusicError


@pytest.fixture
def music_env(tmp_path, monkeypatch):
    for name, value in (
        ("DATA_HOME", tmp_path),
        ("DATA_DIR", tmp_path / "data"),
        ("DOWNLOADS_DIR", tmp_path / "data" / "downloads"),
        ("RUNTIME_DIR", tmp_path / ".runtime"),
    ):
        monkeypatch.setattr(paths, name, value)
    (tmp_path / ".runtime").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "downloads").mkdir(parents=True, exist_ok=True)
    return tmp_path


@pytest.fixture
def manager(music_env, monkeypatch):
    instance = MusicManager()
    monkeypatch.setattr(instance, "start", lambda: None)
    return instance


def _job_payload(job_id: str, status: str, **extra):
    payload = {
        "id": job_id,
        "platform": "qq",
        "title": f"曲目{job_id}",
        "artist": "测试歌手",
        "status": status,
        "progress": 0.0,
        "size": 0,
        "downloaded": 0,
        "speed": 0,
        "error": "",
        "path": "",
        "source": {"songmid": job_id, "title": f"曲目{job_id}", "artist": "测试歌手"},
        "dedupe": f"qq:{job_id}",
        "created_at": "2026-11-06T10:00:00",
    }
    payload.update(extra)
    return payload


def test_load_resets_unfinished_jobs_to_waiting(music_env):
    jobs_path = music_env / ".runtime" / "music_jobs.json"
    jobs_path.write_text(
        json.dumps(
            [
                _job_payload(
                    "downloading",
                    "downloading",
                    progress=42.0,
                    downloaded=1024,
                    size=2048,
                    speed=99,
                    error="上次中断",
                ),
                _job_payload("waiting", "waiting"),
                _job_payload("done", "completed", progress=100.0, path="音乐/qq/歌手/曲目.mp3"),
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    manager = MusicManager()

    assert manager._jobs["downloading"]["status"] == "waiting"
    assert manager._jobs["downloading"]["progress"] == 0.0
    assert manager._jobs["downloading"]["downloaded"] == 0
    assert manager._jobs["downloading"]["speed"] == 0
    assert manager._jobs["downloading"]["error"] == ""
    assert manager._jobs["waiting"]["status"] == "waiting"
    assert manager._jobs["done"]["status"] == "completed"
    assert manager._jobs["done"]["progress"] == 100.0


@pytest.mark.asyncio
async def test_enqueue_returns_existing_active_job(manager):
    track = {"songmid": "001abc", "title": "晴天", "artist": "周杰伦"}

    first = await manager.enqueue("qq", "auto", [track])
    second = await manager.enqueue("qq", "auto", [track])

    assert len(manager._jobs) == 1
    assert len(first["jobs"]) == 1
    assert first["jobs"][0]["id"] == second["jobs"][0]["id"]


def test_finish_cancelled_removes_partial_files(manager):
    folder = _music_root() / "QQ音乐" / "周杰伦"
    folder.mkdir(parents=True)
    stem = "晴天"
    for suffix in (".part", ".ytdl", ".temp", ".mp3"):
        (folder / f"{stem}{suffix}").write_bytes(b"x")

    job = manager._new_job(
        "qq", "auto", {"title": stem, "artist": "周杰伦"}, "qq:001abc"
    )
    job["status"] = "downloading"
    manager._jobs[job["id"]] = job

    manager._finish_cancelled(job)

    assert job["status"] == "cancelled"
    for suffix in (".part", ".ytdl", ".temp"):
        assert not (folder / f"{stem}{suffix}").exists()
    assert (folder / f"{stem}.mp3").exists()


@pytest.mark.asyncio
async def test_enqueue_rejects_vip_tracks_when_logged_out(manager, monkeypatch):
    monkeypatch.setattr(
        manager._providers["qq"],
        "login_state",
        AsyncMock(return_value={"logged_in": False, "account": ""}),
    )

    with pytest.raises(MusicError) as info:
        await manager.enqueue(
            "qq", "auto", [{"songmid": "vip1", "title": "会员曲", "vip": True}]
        )

    assert info.value.status_code == 401
    assert manager._jobs == {}


@pytest.mark.asyncio
async def test_enqueue_skips_vip_tracks_but_keeps_free_ones(manager, monkeypatch):
    monkeypatch.setattr(
        manager._providers["qq"],
        "login_state",
        AsyncMock(return_value={"logged_in": False, "account": ""}),
    )

    result = await manager.enqueue(
        "qq",
        "auto",
        [
            {"songmid": "vip1", "title": "会员曲", "vip": True},
            {"songmid": "free1", "title": "普通曲", "vip": False},
        ],
    )

    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["title"] == "普通曲"
    assert len(manager._jobs) == 1


@pytest.mark.asyncio
async def test_process_records_ext_and_bitrate(manager, monkeypatch):
    class _FakeProvider:
        async def download_track(self, track, target_dir, stem, on_progress, cancelled):
            path = target_dir / f"{stem}.m4a"
            path.write_bytes(b"abcd")
            on_progress({"downloaded_bytes": 4, "total_bytes": 4})
            return {
                "path": str(path),
                "ext": "m4a",
                "quality": "unknown",
                "bitrate": 256,
                "lyrics": "",
                "cover": "",
                "title": track["title"],
                "artist": track["artist"],
                "album": "",
                "duration": 201,
            }

    monkeypatch.setitem(manager._providers, "soda", _FakeProvider())
    job = manager._new_job(
        "soda", "auto", {"id": "soda1", "title": "晴天", "artist": "周杰伦"}, "soda:soda1"
    )
    manager._jobs[job["id"]] = job

    await manager._process(job)

    assert job["status"] == "completed"
    assert job["ext"] == "m4a"
    assert job["bitrate"] == 256
    meta_path = _music_root() / "汽水音乐" / "周杰伦" / "晴天.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["ext"] == "m4a"
    assert meta["bitrate"] == 256


def test_library_reads_bitrate_from_metadata(manager):
    folder = _music_root() / "汽水音乐" / "周杰伦"
    folder.mkdir(parents=True)
    (folder / "晴天.m4a").write_bytes(b"abcd")
    (folder / "晴天.json").write_text(
        json.dumps(
            {
                "platform": "soda",
                "title": "晴天",
                "artist": "周杰伦",
                "quality": "mp3_320",
                "bitrate": 256,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    group = manager.library()["groups"][0]
    track = group["tracks"][0]

    assert track["bitrate"] == 256
    assert track["quality"] == "unknown"


def test_library_groups_by_platform_and_artist(manager):
    """音乐库同时给出两种分组：平台分组指向平台目录，歌手分组仍按人合并。"""
    for platform_label, platform_id, artist, title in (
        ("QQ音乐", "qq", "周杰伦", "晴天"),
        ("QQ音乐", "qq", "蔡依林", "倒带"),
        ("汽水音乐", "soda", "周杰伦", "稻香"),
    ):
        folder = _music_root() / platform_label / artist
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{title}.mp3").write_bytes(b"abcd")
        (folder / f"{title}.json").write_text(
            json.dumps(
                {"platform": platform_id, "title": title, "artist": artist},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    data = manager.library()

    platforms = {group["platform_label"]: group for group in data["platform_groups"]}
    assert set(platforms) == {"QQ音乐", "汽水音乐"}
    assert platforms["QQ音乐"]["count"] == 2
    assert platforms["汽水音乐"]["count"] == 1
    qq_path = Path(platforms["QQ音乐"]["path"])
    assert qq_path.name == "QQ音乐" and qq_path.parent.name == "音乐"
    assert {track["title"] for track in platforms["QQ音乐"]["tracks"]} == {"晴天", "倒带"}
    # 周杰伦跨两个平台，按歌手分组仍是两组
    assert len(data["groups"]) == 2
    assert sum(group["count"] for group in data["platform_groups"]) == data["total"]


def test_open_folder_accepts_track_file_path(manager, monkeypatch):
    folder = _music_root() / "QQ音乐" / "周杰伦"
    folder.mkdir(parents=True)
    track = folder / "晴天.mp3"
    track.write_bytes(b"abcd")
    opened = []
    monkeypatch.setattr("subprocess.Popen", lambda args, *a, **kw: opened.append(args))
    monkeypatch.setattr("os.startfile", lambda path: opened.append([path]), raising=False)

    rel = str(track.relative_to(paths.DATA_HOME))
    result = manager.open_folder(rel)

    assert result["status"] == "ok"
    assert opened, "应当调用系统打开命令"


def test_read_lyrics_returns_lrc_beside_track(manager):
    folder = _music_root() / "QQ音乐" / "张雨晴"
    folder.mkdir(parents=True)
    track = folder / "十年.mp3"
    track.write_bytes(b"abcd")
    (folder / "十年.lrc").write_text("[00:15.69]如果那两个字没有颤抖\n", encoding="utf-8")

    result = manager.read_lyrics(str(track.relative_to(paths.DATA_HOME)))

    assert result["filename"] == "十年.lrc"
    assert result["content"].startswith("[00:15.69]")


def test_read_lyrics_missing_returns_404(manager):
    folder = _music_root() / "QQ音乐" / "张雨晴"
    folder.mkdir(parents=True)
    track = folder / "没有歌词.mp3"
    track.write_bytes(b"abcd")

    with pytest.raises(MusicError) as exc:
        manager.read_lyrics(str(track.relative_to(paths.DATA_HOME)))

    assert exc.value.status_code == 404


def test_read_lyrics_rejects_path_outside_music_root(manager, music_env):
    outside = music_env / "data" / "downloads" / "别处.lrc"
    outside.write_text("[00:00.00]不该读到这里\n", encoding="utf-8")

    with pytest.raises(MusicError) as exc:
        manager.read_lyrics(str(outside.relative_to(paths.DATA_HOME)))

    assert exc.value.status_code == 400

