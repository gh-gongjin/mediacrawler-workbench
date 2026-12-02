# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2-b 本地歌单：离线断言与变异电池。

不变量：
* 歌单只存相对 DATA_HOME 的 posix 路径（M0 索引主键规范化后），绝不存绝对路径；
  切换 MW_DATA_HOME 天然隔离；坏文件 / schema 漂移自愈；写入原子。
* 歌单是 library() 的消费者，不改 library() 响应结构（B7）。
* 成品被删条目标 missing；「换源恢复」只从本地已有成品里找同曲，**不发平台请求**（B2）。
* 素材库对音乐隐藏收藏按钮的现状不动（D2）。

测试全部落在 tmp_path，不碰真实数据目录与 8080 服务。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

import paths
from music.collections import (
    COLLECTIONS_FILE,
    COLLECTIONS_SCHEMA,
    MAX_COLLECTION_NAME,
    MusicCollections,
    _path_key,
)
from music.service import MusicManager
from music.types import MusicError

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


def _runtime_file() -> Path:
    return paths.RUNTIME_DIR / COLLECTIONS_FILE


def _music_root() -> Path:
    return paths.DOWNLOADS_DIR / paths.MUSIC_DIR_NAME


def _write_track(
    platform_label: str, artist: str, title: str, idx: int = 0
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
        "quality": "FLAC",
        "bitrate": 320,
        "collected_at": f"2026-11-08T00:00:{idx:02d}",
    }
    (folder / f"{title}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return audio


def _library_paths(manager: MusicManager) -> list[str]:
    return [
        track["path"]
        for group in manager.library()["groups"]
        for track in group["tracks"]
    ]


def _seed_recovery() -> tuple[Path, Path]:
    """同名同歌手的另一平台成品可作恢复候选，异名 / 异歌手的不该混入。"""
    victim = _write_track("QQ音乐", "周杰伦", "晴天", 0)
    _write_track("网易云音乐", "周杰伦", "晴天", 1)
    _write_track("QQ音乐", "林俊杰", "晴天", 2)
    _write_track("网易云音乐", "周杰伦", "七里香", 3)
    return victim, _music_root() / "网易云音乐" / "周杰伦" / "晴天.mp3"


class _NoNetwork:
    """歌单操作不该触碰任何平台 provider；碰了就立刻炸。"""

    def __getattr__(self, name):
        raise AssertionError(f"歌单操作不应触碰平台 provider：{name}")


def _no_network(manager: MusicManager) -> None:
    manager._providers = {
        key: _NoNetwork() for key in ("qq", "soda", "netease")
    }


# ---------------------------------------------------------------- 路径规范化


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(r"C:\data\downloads\音乐\a.mp3", id="Windows 绝对路径"),
        pytest.param("C:/data/downloads/音乐/a.mp3", id="盘符正斜杠"),
        pytest.param("/data/downloads/a.mp3", id="Unix 绝对路径"),
        pytest.param(r"\\server\share\a.mp3", id="UNC 路径"),
        pytest.param("../a.mp3", id="上级目录"),
        pytest.param("data/../../a.mp3", id="含上跳"),
        pytest.param("   ", id="空白"),
    ],
)
def test_path_key_rejects_absolute_and_traversal(raw):
    assert _path_key(raw) == ""


def test_path_key_normalizes_windows_separator():
    assert _path_key(r"data\downloads\音乐\QQ音乐\周杰伦\晴天.mp3") == (
        "data/downloads/音乐/QQ音乐/周杰伦/晴天.mp3"
    )
    assert _path_key("data//downloads/./音乐/a.mp3") == "data/downloads/音乐/a.mp3"


# ---------------------------------------------------------------- 存储层离线断言


def test_create_list_and_reload(data_home):
    store = MusicCollections()
    first = store.create("开车听")
    store.create("睡前")

    assert [item["name"] for item in store.all()] == ["开车听", "睡前"]
    assert first["collection_id"]
    assert first["created_at"]
    assert first["tracks"] == []

    # 换一个实例（模拟进程重启）仍读得到
    assert [item["name"] for item in MusicCollections().all()] == ["开车听", "睡前"]


def test_persisted_json_shape_and_no_absolute_path(data_home):
    store = MusicCollections()
    created = store.create("我的歌单")
    store.add(
        created["collection_id"],
        [r"data\downloads\音乐\QQ音乐\周杰伦\晴天.mp3"],
    )

    payload = json.loads(_runtime_file().read_text(encoding="utf-8"))
    assert payload["schema_version"] == COLLECTIONS_SCHEMA
    assert payload["collections"][0]["tracks"] == [
        "data/downloads/音乐/QQ音乐/周杰伦/晴天.mp3"
    ]
    raw = _runtime_file().read_text(encoding="utf-8")
    assert str(data_home) not in raw
    assert r"\\" not in raw
    assert "C:" not in raw


def test_atomic_write_leaves_no_tmp(data_home):
    store = MusicCollections()
    created = store.create("A")
    store.add(created["collection_id"], ["data/downloads/a.mp3"])
    store.rename(created["collection_id"], "B")

    assert not (paths.RUNTIME_DIR / "music_collections.tmp").exists()
    assert list(paths.RUNTIME_DIR.glob("*.tmp")) == []
    assert MusicCollections().all()[0]["name"] == "B"


def test_corrupted_file_self_heals(data_home):
    _runtime_file().write_bytes(b"not json at all")
    store = MusicCollections()
    assert store.all() == []

    created = store.create("重建后")
    assert json.loads(_runtime_file().read_text(encoding="utf-8"))["schema_version"] == COLLECTIONS_SCHEMA
    assert [item["name"] for item in MusicCollections().all()] == ["重建后"]


def test_schema_drift_resets(data_home):
    _runtime_file().write_text(
        json.dumps(
            {
                "schema_version": "999",
                "collections": [
                    {
                        "collection_id": "old",
                        "name": "旧格式",
                        "tracks": [],
                        "created_at": "2026-01-01T00:00:00",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    assert MusicCollections().all() == []


def test_malformed_entries_are_skipped(data_home):
    _runtime_file().write_text(
        json.dumps(
            {
                "schema_version": COLLECTIONS_SCHEMA,
                "collections": [
                    None,
                    "oops",
                    {"name": "缺 id"},
                    {
                        "collection_id": "ok",
                        "name": "可用",
                        "tracks": ["data/a.mp3", None, "../evil.mp3", "data/a.mp3"],
                        "created_at": "2026-11-08T00:00:00",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    items = MusicCollections().all()
    assert len(items) == 1
    assert items[0]["collection_id"] == "ok"
    assert items[0]["tracks"] == ["data/a.mp3"]


@pytest.mark.parametrize("name", ["", "   ", "x" * (MAX_COLLECTION_NAME + 1)])
def test_name_validation(data_home, name):
    with pytest.raises(MusicError):
        MusicCollections().create(name)
    with pytest.raises(MusicError):
        MusicCollections().rename("missing", name)


def test_unknown_collection_raises(data_home):
    store = MusicCollections()
    with pytest.raises(MusicError) as info:
        store.add("nope", ["data/a.mp3"])
    assert info.value.status_code == 404


def test_add_remove_replace_and_rename_persist(data_home):
    store = MusicCollections()
    created = store.create("初始")
    cid = created["collection_id"]
    p1, p2 = "data/downloads/a.mp3", "data/downloads/b.mp3"

    store.add(cid, [p1, p2, p1])
    assert store.all()[0]["tracks"] == [p1, p2], "同路径应去重"

    store.remove(cid, [p1])
    assert store.all()[0]["tracks"] == [p2]

    store.replace(cid, p2, p1)
    store.rename(cid, "改名后")
    item = store.all()[0]
    assert item["tracks"] == [p1]
    assert item["name"] == "改名后"

    assert store.delete(cid) == {"status": "ok", "collection_id": cid}
    assert MusicCollections().all() == []


def test_switch_data_home_isolates(data_home, tmp_path, monkeypatch):
    MusicCollections().create("A 库的歌单")

    other = tmp_path / "other_home"
    (other / ".runtime").mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", other)
    monkeypatch.setattr(paths, "RUNTIME_DIR", other / ".runtime")
    assert MusicCollections().all() == []
    assert not (other / ".runtime" / COLLECTIONS_FILE).exists()


def test_thread_safe_writes(data_home):
    store = MusicCollections()
    errors: list[Exception] = []

    def worker(index: int) -> None:
        try:
            store.create(f"歌单{index}")
        except Exception as exc:  # noqa: BLE001 - 汇总线程异常
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    items = MusicCollections().all()
    assert len(items) == 8
    assert len({item["collection_id"] for item in items}) == 8
    assert json.loads(_runtime_file().read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 服务层离线断言


def test_library_contract_unchanged_after_collections(data_home):
    """B7：接入歌单不能改变 library() 的响应结构。"""
    _write_track("QQ音乐", "周杰伦", "晴天", 0)
    manager = MusicManager()
    before = manager.library()

    cid = manager.collection_create("开车听")["collection"]["collection_id"]
    manager.collection_update(cid, add_paths=_library_paths(manager))

    after = manager.library()
    assert before == after
    assert set(after.keys()) == {"total", "size", "groups", "platform_groups"}


def test_view_marks_missing_when_audio_deleted(data_home):
    victim, _ = _seed_recovery()
    manager = MusicManager()
    all_paths = _library_paths(manager)
    cid = manager.collection_create("开车听")["collection"]["collection_id"]
    manager.collection_update(cid, add_paths=[_path_key(str(victim.relative_to(paths.DATA_HOME)))])

    victim.unlink()
    _no_network(manager)
    payload = manager.collections()

    collection = payload["collections"][0]
    assert payload["total"] == 1
    assert collection["count"] == 1
    assert collection["missing_count"] == 1
    entry = collection["tracks"][0]
    assert entry["missing"] is True
    assert entry["path"] == _path_key(str(victim.relative_to(paths.DATA_HOME)))
    assert entry["title"] == "晴天"
    assert all_paths  # 前置：删除前曲库里确实有成品


def test_found_tracks_carry_full_library_fields(data_home):
    _write_track("QQ音乐", "周杰伦", "晴天", 0)
    manager = MusicManager()
    cid = manager.collection_create("开车听")["collection"]["collection_id"]
    manager.collection_update(cid, add_paths=_library_paths(manager))

    payload = manager.collections()
    entry = payload["collections"][0]["tracks"][0]

    assert entry["missing"] is False
    assert entry["recovery"] == []
    assert entry["title"] == "晴天"
    assert entry["artist"] == "周杰伦"
    assert entry["media_path"].endswith("晴天.mp3")
    assert entry["platform"] == "qq"
    assert entry["duration"] > 0


def test_recovery_candidates_come_from_local_library_only(data_home):
    victim, twin = _seed_recovery()
    manager = MusicManager()
    cid = manager.collection_create("开车听")["collection"]["collection_id"]
    manager.collection_update(
        cid, add_paths=[_path_key(str(victim.relative_to(paths.DATA_HOME)))]
    )
    victim.unlink()

    _no_network(manager)
    entry = manager.collections()["collections"][0]["tracks"][0]

    recovered = [item["path"] for item in entry["recovery"]]
    assert recovered == [_path_key(str(twin.relative_to(paths.DATA_HOME)))]
    # 候选必须是曲库里真实可播放的成品，不能是 missing 占位行
    assert all(item.get("missing") is not True for item in entry["recovery"])
    assert all(item["media_path"] for item in entry["recovery"])
    # 换源恢复只认本地成品，不能凭空造曲目
    assert set(recovered) <= {_path_key(p) for p in _library_paths(manager)}


def test_replace_only_accepts_real_local_track(data_home):
    _write_track("QQ音乐", "周杰伦", "晴天", 0)
    manager = MusicManager()
    cid = manager.collection_create("开车听")["collection"]["collection_id"]

    with pytest.raises(MusicError) as info:
        manager.collection_update(
            cid,
            replace={"from": "data/downloads/gone.mp3", "to": "data/downloads/不存在.mp3"},
        )
    assert info.value.status_code == 400
    assert "音乐库" in info.value.message


def test_add_only_accepts_library_paths(data_home):
    _write_track("QQ音乐", "周杰伦", "晴天", 0)
    manager = MusicManager()
    cid = manager.collection_create("开车听")["collection"]["collection_id"]

    with pytest.raises(MusicError):
        manager.collection_update(cid, add_paths=["data/downloads/凭空.mp3"])
    with pytest.raises(MusicError):
        manager.collection_update(cid, add_paths=[r"C:\绝对\路径.mp3"])
    assert manager.collections()["collections"][0]["count"] == 0


def test_service_name_validation_and_not_found(data_home):
    manager = MusicManager()
    with pytest.raises(MusicError):
        manager.collection_create("  ")
    with pytest.raises(MusicError) as info:
        manager.collection_update("nope", name="x")
    assert info.value.status_code == 404


def test_bad_collections_file_never_breaks_service(data_home):
    _write_track("QQ音乐", "周杰伦", "晴天", 0)
    _runtime_file().write_bytes(b"broken")
    manager = MusicManager()

    assert manager.collections() == {"collections": [], "total": 0}
    assert manager.library()["total"] == 1
    cid = manager.collection_create("自愈后")["collection"]["collection_id"]
    assert manager.collections()["total"] == 1
    assert json.loads(_runtime_file().read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 路由接线


def test_collections_routes_crud(monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routers import music as music_routes

    class _RouteManager:
        def __init__(self):
            self.calls = []

        def collections(self):
            return {"collections": [], "total": 0}

        def collection_create(self, name):
            self.calls.append(("create", name))
            return {
                "collection": {
                    "collection_id": "c1",
                    "name": name,
                    "created_at": "2026-11-08T00:00:00",
                    "count": 0,
                    "missing_count": 0,
                    "tracks": [],
                }
            }

        def collection_update(self, cid, **kwargs):
            self.calls.append(("update", cid, kwargs))
            return {
                "collection": {
                    "collection_id": cid,
                    "name": "改名后",
                    "created_at": "2026-11-08T00:00:00",
                    "count": 0,
                    "missing_count": 0,
                    "tracks": [],
                }
            }

        def collection_delete(self, cid):
            self.calls.append(("delete", cid))
            return {"status": "ok", "collection_id": cid}

    stub = _RouteManager()
    monkeypatch.setattr(music_routes, "music_manager", stub)
    client = TestClient(app)

    assert client.get("/api/music/collections").json() == {
        "collections": [],
        "total": 0,
    }
    created = client.post("/api/music/collections", json={"name": "开车听"})
    assert created.status_code == 200
    assert created.json()["collection"]["name"] == "开车听"

    updated = client.patch(
        "/api/music/collections/c1",
        json={
            "name": "改名后",
            "add_paths": ["data/downloads/a.mp3"],
            "remove_paths": [],
            "replace": {"from": "data/old.mp3", "to": "data/downloads/a.mp3"},
        },
    )
    assert updated.status_code == 200
    assert updated.json()["collection"]["collection_id"] == "c1"
    assert stub.calls[1][2]["replace"]["to"] == "data/downloads/a.mp3"

    deleted = client.delete("/api/music/collections/c1")
    assert deleted.status_code == 200
    assert deleted.json()["collection_id"] == "c1"


def test_collections_route_maps_errors(monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routers import music as music_routes

    class _RouteManager:
        def collection_create(self, name):
            raise MusicError("歌单名称不能为空", status_code=400)

        def collection_update(self, cid, **kwargs):
            raise MusicError("歌单不存在或已被删除", status_code=404)

        def collection_delete(self, cid):
            raise MusicError("歌单不存在或已被删除", status_code=404)

    monkeypatch.setattr(music_routes, "music_manager", _RouteManager())
    client = TestClient(app)

    create = client.post("/api/music/collections", json={"name": "x"})
    assert create.status_code == 400
    assert create.json()["detail"]["message"] == "歌单名称不能为空"

    update = client.patch("/api/music/collections/nope", json={})
    assert update.status_code == 404
    delete = client.delete("/api/music/collections/nope")
    assert delete.status_code == 404
