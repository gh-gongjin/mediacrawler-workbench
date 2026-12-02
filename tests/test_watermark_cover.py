# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""去水印成品的封面继承。

历史 bug：register_watermark_output 把 thumbnail 存成空串，封面接口拿不到
海报退到 ffmpeg 抽第一帧，去水印条目的封面就和原片的平台海报对不上了。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict

import pytest

from api.services import link_download, watermark


def _make_manager(monkeypatch, tmp_path: Path) -> link_download.LinkDownloadManager:
    """绕过真实构造器（会读用户运行态），用最小状态做单元测试。"""
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", tmp_path / "downloads")
    monkeypatch.setattr(link_download, "DATA_HOME", tmp_path)
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    manager = link_download.LinkDownloadManager.__new__(link_download.LinkDownloadManager)
    manager._jobs = {}
    manager._queue = {}  # _public() 会查排队位置
    return manager


def _cover_path(manager: link_download.LinkDownloadManager, job_id: str):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(manager.cover_path(job_id))
    finally:
        loop.close()


def test_cover_ready_handles_stat_race(monkeypatch, tmp_path):
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(b"cover")
    original_stat = Path.stat
    calls = 0

    def flaky_stat(path, *args, **kwargs):
        nonlocal calls
        if path == cover:
            calls += 1
            if calls > 1:
                raise OSError("cover disappeared")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)

    assert link_download._cover_ready(cover) is False


def test_register_watermark_output_inherits_thumbnail(monkeypatch, tmp_path):
    """登记去水印成品要继承原片的封面地址，不能存空串。"""
    manager = _make_manager(monkeypatch, tmp_path)
    manager._jobs["src1"] = {
        "id": "src1",
        "title": "剧名",
        "thumbnail": "https://img.bilibili.com/poster.jpg",
        "group_id": None,
        "entry": "web",
    }
    output = tmp_path / "downloads" / "剧名-去水印.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"\x00" * 32)

    job = manager.register_watermark_output("src1", output)

    assert job is not None
    assert job.thumbnail == "https://img.bilibili.com/poster.jpg"
    assert job.source == "watermark"


def test_register_watermark_output_drops_stale_frame_cover(monkeypatch, tmp_path):
    """重新登记时要把之前抽错帧的旧封面删掉，让封面接口重拉海报。"""
    manager = _make_manager(monkeypatch, tmp_path)
    manager._jobs["src1"] = {
        "id": "src1",
        "title": "剧名",
        "thumbnail": "https://img.bilibili.com/poster.jpg",
        "group_id": None,
        "entry": "web",
    }
    output = tmp_path / "downloads" / "剧名-去水印.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"\x00" * 32)

    job = manager.register_watermark_output("src1", output)
    base = tmp_path / "downloads" / str(Path(job.path).with_suffix("").name)
    stale = Path(str(base) + link_download.COVER_SUFFIX)
    stale.write_bytes(b"old-frame")
    # 再登记一次（用户重新跑去水印），旧封面应被清掉
    manager.register_watermark_output("src1", output)

    assert not stale.exists()


def test_material_output_reuses_source_cover(monkeypatch, tmp_path):
    manager = _make_manager(monkeypatch, tmp_path)
    monkeypatch.setattr(watermark, "link_download_manager", manager)
    source_dir = tmp_path / "data" / "bili" / "media" / "BV1test"
    source_dir.mkdir(parents=True)
    source = source_dir / "video.mp4"
    source.write_bytes(b"video")
    (source_dir / "aaa-poster.jpg").write_bytes(b"other-image")
    cover = source_dir / "cover.jpg"
    cover.write_bytes(b"original-cover")
    output = tmp_path / "downloads" / "video-去水印.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"output")
    task = {
        "source_kind": "material",
        "source_ref": "data/bili/media/BV1test/video.mp4",
        "source_path": str(source),
        "entry_hint": "video",
        "title": "BV1test",
    }
    runner = watermark.WatermarkManager.__new__(watermark.WatermarkManager)

    runner._register_output(task, output)

    job = next(iter(manager._jobs.values()))
    assert job["cover_path"] == str(cover)
    assert _cover_path(manager, job["id"]) == cover


def test_download_output_does_not_borrow_other_cover(monkeypatch, tmp_path):
    manager = _make_manager(monkeypatch, tmp_path)
    monkeypatch.setattr(watermark, "link_download_manager", manager)
    poster = "https://example.com/source-b.jpg"
    manager._jobs["src-b"] = {
        "id": "src-b",
        "title": "B",
        "thumbnail": poster,
        "group_id": None,
        "entry": "video",
    }
    source_dir = tmp_path / "downloads"
    source_dir.mkdir(parents=True)
    source = source_dir / "B.mp4"
    source.write_bytes(b"video-b")
    (source_dir / "A.cover.jpg").write_bytes(b"cover-a")
    output = source_dir / "B-去水印.mp4"
    output.write_bytes(b"output")
    task = {
        "source_kind": "download",
        "source_ref": "src-b",
        "source_path": str(source),
        "entry_hint": "video",
        "title": "B",
    }
    runner = watermark.WatermarkManager.__new__(watermark.WatermarkManager)

    runner._register_output(task, output)

    job = next(job for job in manager._jobs.values() if job.get("source") == "watermark")
    assert job["thumbnail"] == poster
    assert job["cover_path"] == ""


def test_register_watermark_output_prefers_local_cover(monkeypatch, tmp_path):
    manager = _make_manager(monkeypatch, tmp_path)
    cover = tmp_path / "data" / "bili" / "media" / "BV1test" / "cover.jpg"
    cover.parent.mkdir(parents=True)
    cover.write_bytes(b"original-cover")
    output = tmp_path / "downloads" / "video-去水印.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"output")
    stale = output.with_suffix(link_download.COVER_SUFFIX)
    stale.write_bytes(b"old-frame")

    job = manager.register_watermark_output("", output, cover_path=cover)

    assert job is not None
    assert manager._jobs[job.id]["cover_path"] == str(cover)
    assert _cover_path(manager, job.id) == cover
    assert not stale.exists()


def test_repair_backfills_empty_thumbnail_and_clears_cover(monkeypatch, tmp_path):
    """启动自愈：历史去水印记录按 base 后缀找回原片，继承海报并清旧封面。"""
    manager = _make_manager(monkeypatch, tmp_path)
    poster = "https://img.bilibili.com/poster.jpg"
    manager._jobs["src1"] = {
        "id": "src1",
        "title": "剧名",
        "thumbnail": poster,
        "entry": "web",
        "_base": str(tmp_path / "downloads" / "剧名"),
    }
    wm_job: Dict[str, Any] = {
        "id": "dl_wm1",
        "title": "剧名",
        "thumbnail": "",
        "source": "watermark",
        "entry": "web",
        "_base": str(tmp_path / "downloads" / "剧名-去水印"),
    }
    manager._jobs["dl_wm1"] = wm_job
    stale = Path(str(wm_job["_base"]) + link_download.COVER_SUFFIX)
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"old-frame")
    persisted: list = []
    monkeypatch.setattr(manager, "_persist", lambda: persisted.append(1))

    manager._repair_watermark_covers()

    assert wm_job["thumbnail"] == poster
    assert not stale.exists()
    assert persisted == [1]  # 有改动才落盘
