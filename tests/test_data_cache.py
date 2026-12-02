# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""数据列表接口的缓存行为：命中、随文件变化失效、分页项不污染缓存。"""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest

from api.routers import data as data_router


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a" if path.exists() else "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    data_router._invalidate_caches()
    yield tmp_path
    data_router._invalidate_caches()


def _epoch_ms(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def _records_options(**overrides):
    options = {
        "kind": "note",
        "platform": None,
        "q": None,
        "run": None,
        "note_id": None,
        "sort": "time",
        "page": 1,
        "page_size": 20,
    }
    options.update(overrides)
    return options


def test_collect_records_reuses_result_until_files_change(data_dir):
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n1", "desc": "第一篇", "last_modify_ts": _epoch_ms("2026-10-01T10:01:00")}],
    )

    first = data_router._collect_records()
    second = data_router._collect_records()
    assert second is first

    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n2", "desc": "第二篇", "last_modify_ts": _epoch_ms("2026-10-01T10:02:00")}],
    )

    refreshed = data_router._collect_records()
    assert refreshed is not first
    ids = {item["id"] for item in refreshed["note"].values()}
    assert ids == {"n1", "n2"}


def test_collect_groups_reuses_result_until_files_change(data_dir):
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n1", "desc": "第一篇", "last_modify_ts": _epoch_ms("2026-10-01T10:01:00")}],
    )

    _first_collected, first_groups = data_router._collect_groups()
    _second_collected, second_groups = data_router._collect_groups()
    assert second_groups is first_groups

    _write_jsonl(
        data_dir / "dy" / "jsonl" / "comment_2026-10-01.jsonl",
        [{"comment_id": "c1", "content": "评论", "aweme_id": "n1", "last_modify_ts": _epoch_ms("2026-10-01T10:03:00")}],
    )

    _refreshed_collected, refreshed_groups = data_router._collect_groups()
    assert refreshed_groups is not first_groups
    totals = sum(group["notes"] + group["comments"] for group in refreshed_groups)
    assert totals == 2


def test_file_info_counts_once_per_file_version(data_dir, monkeypatch):
    path = data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl"
    _write_jsonl(path, [{"aweme_id": "n1"}, {"aweme_id": "n2"}])

    calls: list[Path] = []
    original = data_router._count_records

    def counting(file_path: Path):
        calls.append(file_path)
        return original(file_path)

    monkeypatch.setattr(data_router, "_count_records", counting)

    assert data_router.get_file_info(path)["record_count"] == 2
    assert data_router.get_file_info(path)["record_count"] == 2
    assert len(calls) == 1

    _write_jsonl(path, [{"aweme_id": "n3"}])
    assert data_router.get_file_info(path)["record_count"] == 3
    assert len(calls) == 2


def test_records_page_local_media_does_not_leak_into_cache(data_dir):
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n1", "desc": "第一篇", "last_modify_ts": _epoch_ms("2026-10-01T10:01:00")}],
    )
    media_dir = data_dir / "dy" / "media" / "n1"
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

    response = data_router.list_records(**_records_options())
    assert response["items"][0]["local_media"]["video"]["path"].endswith("video.mp4")

    cached_item = data_router._collect_records()["note"]["dy:n1"]
    assert "local_media" not in cached_item


def test_media_index_rebuilds_after_directory_change(data_dir):
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n1", "desc": "第一篇", "last_modify_ts": _epoch_ms("2026-10-01T10:01:00")}],
    )
    media_dir = data_dir / "dy" / "media" / "n1"
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

    assert ("dy", "n1") in data_router._local_media_index()

    (media_dir / "video.mp4").unlink()
    (media_dir / "clip.webm").write_bytes(b"\x1aE\xdf\xa3")

    index = data_router._local_media_index()
    assert index[("dy", "n1")]["video"]["path"].endswith("clip.webm")


def test_bilibili_media_index_aliases_bvid_dir_to_aid(data_dir):
    """采集记录存 aid、下载目录用 BV 号，索引必须同时认这两个 ID。"""
    media_dir = data_dir / "bili" / "media" / "BV1b7xr6AEhR"
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

    index = data_router._local_media_index()
    assert index[("bili", "BV1b7xr6AEhR")] is index[("bili", "117533910827234")]
    assert index[("bili", "117533910827234")]["video"]["path"].endswith("video.mp4")


def test_media_signature_covers_content_dirs_in_both_layouts(data_dir):
    """签名必须覆盖索引构建器认可的每一种内容目录，漏一个就意味着新增素材不刷新缓存。

    ``_media_scan()`` 为了省掉上千次 ``Path.stat()`` 走独立的 ``os.scandir``
    遍历，这里把它和 ``_iter_media_content_dirs()`` 的结果对账。
    """
    media_root = data_dir / "dy" / "media"
    (media_root / "n1").mkdir(parents=True)
    (media_root / "2026-11-01" / "n2").mkdir(parents=True)
    (media_root / "2026-11-02").mkdir()  # 空日期目录：老逻辑把它本身当内容目录

    signature = data_router._media_signature()
    paths = {path for path, _mtime in signature[1]}

    assert str(media_root) in paths
    content_dirs = data_router._iter_media_content_dirs(media_root)
    assert len(content_dirs) == 3
    for content_dir in content_dirs:
        assert str(content_dir) in paths
    # 有子目录的日期归档目录只是中间层，不是内容目录
    assert str(media_root / "2026-11-01") not in paths
    # 目录没动时签名稳定，缓存才能命中
    assert data_router._media_signature() == signature


def test_media_signature_tracks_media_files_only(data_dir):
    """写字幕 / 文字 / 音频不该改变签名（素材库缓存要能原样命中），
    新增或替换封面 / 视频必须改变签名。

    只看目录 mtime 不行：NTFS 上刚写入文件的目录 mtime 可能整秒延迟甚至不变。
    """
    media_dir = data_dir / "dy" / "media" / "n1"
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(b"\x00" * 16)

    first = data_router._media_signature()
    (media_dir / "video.zh.srt").write_text("1\n", encoding="utf-8")
    (media_dir / "video.txt").write_text("文字", encoding="utf-8")
    (media_dir / "video.m4a").write_bytes(b"\x00" * 8)
    assert data_router._media_signature() == first

    (media_dir / "cover.png").write_bytes(b"\x89PNG")
    assert data_router._media_signature() != first


def test_media_index_rebuilds_when_new_content_dir_appears(data_dir):
    """新落盘一个内容目录后，媒体索引必须能看到它。"""
    media_root = data_dir / "dy" / "media"
    first_dir = media_root / "n1"
    first_dir.mkdir(parents=True)
    (first_dir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    assert ("dy", "n1") in data_router._local_media_index()

    second_dir = media_root / "n2"
    second_dir.mkdir()
    (second_dir / "clip.webm").write_bytes(b"\x1aE\xdf\xa3")
    assert ("dy", "n2") in data_router._local_media_index()


def test_media_index_only_rebuilds_dirs_with_new_media(data_dir, monkeypatch):
    """写成品（字幕 / 文字 / 音频）不重建任何条目；新增封面只重建那一个目录。"""
    media_root = data_dir / "dy" / "media"
    for name in ("n1", "n2"):
        content_dir = media_root / name
        content_dir.mkdir(parents=True)
        (content_dir / "video.mp4").write_bytes(b"\x00" * 16)

    assert ("dy", "n1") in data_router._local_media_index()

    rebuilt: list[str] = []
    original = data_router._media_entry

    def spy(content_dir, videos, images):
        rebuilt.append(content_dir.name)
        return original(content_dir, videos, images)

    monkeypatch.setattr(data_router, "_media_entry", spy)

    (media_root / "n1" / "video.zh.srt").write_text("1\n", encoding="utf-8")
    index = data_router._local_media_index()
    assert rebuilt == []
    assert index[("dy", "n1")]["video"]["path"].endswith("video.mp4")

    (media_root / "n1" / "cover.png").write_bytes(b"\x89PNG")
    index = data_router._local_media_index()
    assert rebuilt == ["n1"]
    assert index[("dy", "n1")]["cover"]["path"].endswith("cover.png")
    assert ("dy", "n2") in index


def test_media_index_rebuild_is_single_flight(data_dir, monkeypatch):
    """刷新时素材库与收藏页会同时要索引，重建必须只跑一遍。"""
    media_root = data_dir / "dy" / "media"
    for name in ("n1", "n2", "n3"):
        content_dir = media_root / name
        content_dir.mkdir(parents=True)
        (content_dir / "cover.jpeg").write_bytes(b"\xff\xd8")

    reads: list[str] = []
    original = data_router._media_entry

    def slow(content_dir, videos, images):
        reads.append(content_dir.name)
        time.sleep(0.02)
        return original(content_dir, videos, images)

    monkeypatch.setattr(data_router, "_media_entry", slow)
    data_router._invalidate_caches()

    with ThreadPoolExecutor(max_workers=4) as pool:
        indexes = list(pool.map(lambda _: data_router._local_media_index(), range(4)))

    assert sorted(reads) == ["n1", "n2", "n3"]
    for index in indexes:
        assert len(index) == 3


def test_media_signature_handles_missing_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path / "not-created")
    assert data_router._media_signature() == ()


def test_item_cache_only_renormalizes_changed_files(data_dir, monkeypatch):
    """追更写一个文件时，其余文件的条目必须直接复用，不能全库重新归一化。"""
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n1", "desc": "第一篇", "last_modify_ts": _epoch_ms("2026-10-01T10:01:00")}],
    )
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-02.jsonl",
        [{"aweme_id": "n2", "desc": "第二篇", "last_modify_ts": _epoch_ms("2026-10-02T10:01:00")}],
    )

    normalized: list[str] = []
    original = data_router._normalize_note

    def counting(record, platform, source_file):
        normalized.append(str(record.get("aweme_id") or ""))
        return original(record, platform, source_file)

    monkeypatch.setattr(data_router, "_normalize_note", counting)

    data_router._collect_records()
    assert sorted(normalized) == ["n1", "n2"]

    # 签名没变：整轮直接命中收集缓存，一条都不重算
    normalized.clear()
    data_router._collect_records()
    assert normalized == []

    # 只追更 10-02：只有它的记录重新归一化
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-02.jsonl",
        [{"aweme_id": "n3", "desc": "第三篇", "last_modify_ts": _epoch_ms("2026-10-02T11:00:00")}],
    )
    collected = data_router._collect_records()
    assert normalized == ["n2", "n3"]
    assert set(collected["note"]) == {"dy:n1", "dy:n2", "dy:n3"}


def test_item_cache_not_polluted_by_run_id(data_dir):
    """分组会往条目上写 run_id；缓存模板不能被改，否则下次全库都带旧 run_id。"""
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n1", "desc": "第一篇", "last_modify_ts": _epoch_ms("2026-10-01T10:01:00")}],
    )
    data_router._collect_groups()
    cached_kind, items = data_router._cached_items(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl"
    )
    assert cached_kind == "note"
    assert all("run_id" not in item for item in items)


def test_scan_files_reuses_result_within_signature(data_dir):
    _write_jsonl(
        data_dir / "dy" / "jsonl" / "content_2026-10-01.jsonl",
        [{"aweme_id": "n1"}],
    )

    first = data_router._scan_files()
    second = data_router._scan_files()
    assert second is first
    assert len(first) == 1

    _write_jsonl(
        data_dir / "dy" / "jsonl" / "comment_2026-10-01.jsonl",
        [{"comment_id": "c1", "aweme_id": "n1"}],
    )
    refreshed = data_router._scan_files()
    assert refreshed is not first
    assert len(refreshed) == 2


def test_data_routes_run_in_threadpool():
    """全库扫描路由必须是同步 def，交给线程池；async def 会把事件循环卡住。"""
    import inspect

    for handler in (
        data_router.list_data_files,
        data_router.get_data_summary,
        data_router.list_runs,
        data_router.list_records,
        data_router.get_file_content,
        data_router.get_data_stats,
    ):
        assert not inspect.iscoroutinefunction(handler), handler.__name__
