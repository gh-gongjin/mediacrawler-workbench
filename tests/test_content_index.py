# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""内容 SQLite 索引与按作品定向媒体扫描。"""

from api.routers import data as data_router
from api.services import content_index
import paths


def _note(note_id: str, creator_hash: str = "d501bd13e40326a1", **raw) -> dict:
    return {
        "id": note_id,
        "platform": "dy",
        "title": f"作品 {note_id}",
        "author": "熊sir",
        "likes": 5,
        "comments": 2,
        "url": "",
        "published_at": 1_700_000_000_000,
        "source_file": "douyin/jsonl/creator_contents.jsonl",
        "media": ["https://img/cover.jpg"],
        "raw": {"creator_hash": creator_hash, **raw},
    }


def _records(*notes: dict) -> dict:
    return {"note": {f"dy:{note['id']}": note for note in notes}, "comment": {}}


def test_index_queries_by_hash_and_rebuilds_on_change(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    content_index.reset_cache()
    records = _records(_note("1"), _note("2"), _note("3", "ffffffffffffffff"))

    rows = content_index.query(records, "dy", creator_hash="d501bd13e40326a1")

    assert [row["id"] for row in rows] == ["2", "1"]
    assert rows[0]["url"] == "https://www.douyin.com/video/2"
    assert rows[0]["published_at"] == 1_700_000_000

    db = content_index.ensure_index(records)
    assert db.is_file()
    first_size = db.stat().st_size

    # 记录变了必须重建，不能拿旧索引返回旧结果
    changed = _records(_note("1"), _note("2"), _note("3"), _note("4"))
    rows = content_index.query(changed, "dy", creator_hash="d501bd13e40326a1")
    assert {row["id"] for row in rows} == {"1", "2", "3", "4"}
    assert db.stat().st_size >= first_size


def test_index_matches_uid_and_nickname_without_hash(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    content_index.reset_cache()
    records = _records(
        _note("1", creator_hash="", user_id="sec_a", nickname="熊sir"),
        _note("2", creator_hash="", user_id="sec_b", nickname="别人"),
    )
    records["note"]["dy:2"]["author"] = "别人"

    by_uid = content_index.query(records, "dy", creator_id="sec_a")
    by_nickname = content_index.query(records, "dy", nickname="熊sir")

    assert [row["id"] for row in by_uid] == ["1"]
    assert [row["id"] for row in by_nickname] == ["1"]


def test_targeted_media_scan_only_reads_requested_notes(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    note_dir = data_dir / "dy" / "media" / "9"
    note_dir.mkdir(parents=True)
    (note_dir / "cover.jpeg").write_bytes(b"cover")
    (note_dir / "video.mp4").write_bytes(b"video")
    monkeypatch.setattr(data_router, "DATA_DIR", data_dir)

    entries = data_router._local_media_entries("dy", ["9", "missing"])

    assert ("dy", "9") in entries
    assert entries[("dy", "9")]["cover"]["path"] == "dy/media/9/cover.jpeg"
    assert entries[("dy", "9")]["video"]["path"] == "dy/media/9/video.mp4"
    assert ("dy", "missing") not in entries


def test_sync_from_disk_is_incremental_and_direct_queries_skip_full_scan(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    jsonl_dir = data_dir / "douyin" / "jsonl"
    jsonl_dir.mkdir(parents=True)
    file_a = jsonl_dir / "creator_contents_a.jsonl"
    file_b = jsonl_dir / "creator_contents_b.jsonl"
    file_a.write_text(
        '{"aweme_id":"101","title":"旧作品","creator_hash":"hash_a","create_time":1700000100}\n',
        encoding="utf-8",
    )
    file_b.write_text(
        '{"aweme_id":"102","title":"新作品","creator_hash":"hash_a","create_time":1700000200}\n',
        encoding="utf-8",
    )

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    monkeypatch.setattr(data_router, "DATA_DIR", data_dir)
    data_router._invalidate_caches()
    content_index.reset_cache()

    parsed_files: list[str] = []
    orig_cached_items = data_router._cached_items

    def spy_cached_items(file_path):
        parsed_files.append(file_path.name)
        return orig_cached_items(file_path)

    monkeypatch.setattr(data_router, "_cached_items", spy_cached_items)

    # 首次同步会解析 creator_contents_a.jsonl 与 creator_contents_b.jsonl
    assert content_index.get_collected_note_ids("dy", {"hash_a"}) == {"101", "102"}
    assert sorted(parsed_files) == ["creator_contents_a.jsonl", "creator_contents_b.jsonl"]

    # 未变动时再次查询：0 文件解析
    parsed_files.clear()
    boundary = content_index.get_latest_creator_boundary("dy", "hash_a")
    assert boundary == {"creator_boundary": 1700000200, "creator_boundary_id": "102"}
    assert parsed_files == []

    # 删除 creator_contents_a.jsonl、更新 creator_contents_b.jsonl：只重新解析 b，并清理 a 的旧记录
    file_a.unlink()
    file_b.write_text(
        '{"aweme_id":"102","title":"新作品","creator_hash":"hash_a","create_time":1700000200}\n'
        '{"aweme_id":"103","title":"最新作品","creator_hash":"hash_a","create_time":1700000300}\n',
        encoding="utf-8",
    )
    assert content_index.get_collected_note_ids("dy", {"hash_a"}) == {"102", "103"}
    assert parsed_files == ["creator_contents_b.jsonl"]
    assert content_index.get_latest_creator_boundary("dy", "hash_a") == {
        "creator_boundary": 1700000300,
        "creator_boundary_id": "103",
    }

    # query_from_disk 与 get_creator_published_seconds 均复用增量索引、零文件解析
    parsed_files.clear()
    rows = content_index.query_from_disk("dy", creator_hash="hash_a")
    assert [r["id"] for r in rows] == ["103", "102"]
    timeline = content_index.get_creator_published_seconds()
    assert timeline[("dy", "hash_a")] == [1700000200.0, 1700000300.0]
    assert parsed_files == []

    # extra_hashes 合并旧号与新号作品
    file_b.write_text(
        '{"aweme_id":"102","title":"新作品","creator_hash":"hash_a","create_time":1700000200}\n'
        '{"aweme_id":"103","title":"最新作品","creator_hash":"hash_a","create_time":1700000300}\n'
        '{"aweme_id":"201","title":"新号作品","creator_hash":"hash_new","create_time":1700000400}\n',
        encoding="utf-8",
    )
    merged = content_index.query_from_disk("dy", creator_hash="hash_new", extra_hashes=["hash_a"])
    assert [r["id"] for r in merged] == ["201", "103", "102"]
