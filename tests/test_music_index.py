# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M0 本地音乐索引：离线断言与变异电池。

不变量：``MusicManager.library()`` 无论走索引还是 glob 降级，返回结构必须逐字段一致，
且任何索引异常都不能让接口抛错。测试全部落在 tmp_path，不碰真实数据目录与 8080 服务。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import paths
from music.index import INDEX_DB_NAME, SCHEMA_VERSION, MusicIndex
from music.service import MusicManager

PLATFORM_ID = {"QQ音乐": "qq", "汽水音乐": "soda", "网易云音乐": "netease"}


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


def _write_track(
    platform_label: str, artist: str, title: str, idx: int = 0, **meta_extra
) -> Path:
    folder = _music_root() / platform_label / artist
    folder.mkdir(parents=True, exist_ok=True)
    audio = folder / f"{title}.mp3"
    audio.write_bytes(b"fake-audio-" + title.encode("utf-8"))
    meta = {
        "platform": PLATFORM_ID[platform_label],
        "songmid": f"mid-{idx}",
        "title": title,
        "artist": artist,
        "album": f"专辑{idx}",
        "duration": 240 + idx,
        "quality": "320K" if platform_label == "汽水音乐" else "FLAC",
        "bitrate": 320,
        "cover": f"https://example.com/{idx}.jpg",
        "source_url": f"https://example.com/song/{idx}",
        "collected_at": f"2026-11-08T00:00:{idx:02d}",
    }
    meta.update(meta_extra)
    (folder / f"{title}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (folder / f"{title}.lrc").write_text("[00:00.00]测试歌词\n", encoding="utf-8")
    (folder / f"{title}-cover.jpg").write_bytes(b"\xff\xd8fake-cover")
    return audio


def _seed(count: int = 6) -> None:
    platforms = ["QQ音乐", "汽水音乐", "网易云音乐"]
    artists = ["周杰伦", "林俊杰"]
    for idx in range(count):
        _write_track(platforms[idx % 3], artists[idx % 2], f"测试曲目{idx}", idx)


def _index_db() -> Path:
    return paths.RUNTIME_DIR / INDEX_DB_NAME


# ---------------------------------------------------------------- 离线断言


def test_index_matches_glob_exactly(data_home):
    """索引路径与原有 glob 路径逐字段一致（含 groups / platform_groups 排序）。"""
    _seed(6)
    manager = MusicManager()

    expected = manager._library_uncached()
    actual = manager.library()

    assert actual == expected
    assert actual["total"] == 6
    assert sum(g["count"] for g in actual["platform_groups"]) == 6
    assert _index_db().is_file()

    # 第二次请求走缓存，结果不能漂移
    assert manager.library() == expected


def test_index_rows_use_relative_paths_only(data_home):
    """B5：索引不存绝对路径，切换数据目录也不会串数据。"""
    _seed(4)
    MusicManager().library()

    with sqlite3.connect(_index_db()) as conn:
        rows = conn.execute("SELECT path, dir_key FROM music_tracks").fetchall()
        meta = dict(conn.execute("SELECT key, value FROM music_meta").fetchall())

    assert rows
    for path_value, dir_key in rows:
        assert not Path(path_value).is_absolute()
        assert not Path(dir_key).is_absolute()
        assert str(data_home) not in path_value
        assert str(data_home) not in dir_key
    assert meta["schema_version"] == SCHEMA_VERSION
    # 只存指纹，不存绝对路径
    assert str(data_home) not in meta["data_home_id"]


def test_index_exception_never_breaks_library(data_home, monkeypatch):
    """索引内部抛异常 → library() 回落 glob，接口不 500。"""
    _seed(3)
    manager = MusicManager()
    expected = manager._library_uncached()

    def boom(self):
        raise RuntimeError("模拟索引崩溃")

    monkeypatch.setattr(MusicIndex, "_records", boom)
    assert manager.library() == expected


def test_index_avoids_rescanning_unchanged_dirs(data_home, monkeypatch):
    """目录签名未变时复用缓存，不重新解析 .json。"""
    _seed(3)
    manager = MusicManager()
    manager.library()

    original = MusicIndex._rebuild_dir
    calls = []

    def counting(self, directory, signature):
        calls.append(Path(directory).name)
        return original(self, directory, signature)

    monkeypatch.setattr(MusicIndex, "_rebuild_dir", counting)
    assert manager.library() == manager._library_uncached()
    assert calls == [], "未变化的目录不应被重扫"


# ---------------------------------------------------------------- 变异电池


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda db: db.unlink(), id="索引文件被删除"),
        pytest.param(lambda db: db.write_bytes(b"not a sqlite database"), id="索引文件写坏"),
        pytest.param(
            lambda db: _set_meta(db, "schema_version", "999"),
            id="schema_version 不匹配",
        ),
        pytest.param(
            lambda db: _set_meta(db, "data_home_id", "deadbeef"),
            id="data_home 指纹不匹配",
        ),
    ],
)
def test_corrupted_index_falls_back_to_glob(data_home, mutate):
    """索引缺失/损坏/版本漂移 → 回落 glob，响应不变且不抛异常。"""
    _seed(5)
    manager = MusicManager()
    expected = manager._library_uncached()
    manager.library()

    mutate(_index_db())
    assert manager.library() == expected
    # 降级后后台重建，下一次请求重新走索引
    assert _index_db().is_file()
    assert manager.library() == expected


def _set_meta(db: Path, key: str, value: str) -> None:
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO music_meta(key, value) VALUES(?, ?)", (key, value)
        )
        conn.commit()


def test_deleted_audio_removes_track(data_home):
    """手工删掉成品 → 索引与 glob 同步减一。"""
    _seed(4)
    manager = MusicManager()
    manager.library()

    victim = _music_root() / "QQ音乐" / "周杰伦" / "测试曲目0.mp3"
    victim.unlink()

    payload = manager.library()
    assert payload["total"] == 3
    assert payload == manager._library_uncached()


def test_new_track_picked_up_without_restart(data_home):
    """新落盘一首歌 → 目录签名变化，下一次请求即可见。"""
    _seed(2)
    manager = MusicManager()
    assert manager.library()["total"] == 2

    _write_track("网易云音乐", "林俊杰", "新下的歌", 9)
    payload = manager.library()

    assert payload["total"] == 3
    assert payload == manager._library_uncached()


def test_meta_rewrite_refreshes_cached_fields(data_home):
    """重写 .json（size/mtime 变化）→ 缓存字段刷新，不返回陈旧标题。"""
    _seed(2)
    manager = MusicManager()
    manager.library()

    meta_path = _music_root() / "QQ音乐" / "周杰伦" / "测试曲目0.json"
    payload = json.loads(meta_path.read_text(encoding="utf-8"))
    payload["title"] = "改名后的标题"
    meta_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    result = manager.library()
    assert result == manager._library_uncached()
    assert any(t["title"] == "改名后的标题" for g in result["groups"] for t in g["tracks"])


def test_lyrics_and_cover_flags_follow_disk(data_home):
    """删掉 .lrc / 封面 → has_lyrics / has_cover 跟着变。"""
    _seed(2)
    manager = MusicManager()
    manager.library()

    folder = _music_root() / "QQ音乐" / "周杰伦"
    (folder / "测试曲目0.lrc").unlink()
    (folder / "测试曲目0-cover.jpg").unlink()

    result = manager.library()
    assert result == manager._library_uncached()
    track = next(
        t for g in result["groups"] for t in g["tracks"] if t["title"] == "测试曲目0"
    )
    assert track["has_lyrics"] is False
    assert track["has_cover"] is False
    assert track["cover_path"] == ""


def test_switch_data_home_rebuilds_index(data_home, tmp_path, monkeypatch):
    """MW_DATA_HOME 切换 → 新目录重建索引，不含旧目录曲目（B5）。"""
    _seed(4)
    manager = MusicManager()
    assert manager.library()["total"] == 4

    other = tmp_path / "other_home"
    (other / "data" / "downloads" / paths.MUSIC_DIR_NAME).mkdir(parents=True)
    (other / ".runtime").mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", other)
    monkeypatch.setattr(paths, "DATA_DIR", other / "data")
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", other / "data" / "downloads")
    monkeypatch.setattr(paths, "RUNTIME_DIR", other / ".runtime")

    _write_track("QQ音乐", "孙燕姿", "另一套库的歌", 42)
    payload = manager.library()

    assert payload["total"] == 1
    assert payload == manager._library_uncached()
    with sqlite3.connect(_index_db()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM music_tracks").fetchone()[0] == 1


def test_history_jobs_without_meta_still_merged(data_home):
    """无 .json 的历史成品仍由 _jobs 补齐，索引不能把它吃掉。"""
    _seed(1)
    manager = MusicManager()
    orphan = _music_root() / "QQ音乐" / "陈奕迅" / "老歌.mp3"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"legacy-audio")
    manager._jobs["legacy"] = {
        "id": "legacy",
        "status": "completed",
        "platform": "qq",
        "title": "老歌",
        "artist": "陈奕迅",
        "album": "",
        "duration": 210,
        "quality": "mp3_320",
        "bitrate": 320,
        "path": str(orphan.relative_to(paths.DATA_HOME)).replace("\\", "/"),
        "has_lyrics": False,
        "finished_at": "2026-11-07T23:59:59",
    }

    assert manager.library() == manager._library_uncached()
    assert manager.library()["total"] == 2
