# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""「移除记录（保留文件）」之后的条目不能再出现在素材库里。"""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from api.services.link_download import LinkDownloadManager


def _manager(jobs: dict) -> LinkDownloadManager:
    manager = object.__new__(LinkDownloadManager)
    manager._jobs = jobs
    manager._queue = {}
    manager._cover_locks = {}
    manager._groups = {}
    manager._sync_work_group_labels = Mock()
    manager._prune_empty_series_groups = Mock()
    manager._persist = Mock()
    manager._dispatch = Mock()
    manager._remove_partials = Mock()
    manager._resolve_existing_media = Mock(return_value=None)
    return manager


def _job(job_id: str, **extra) -> dict:
    job = {
        "id": job_id,
        "title": job_id,
        "status": "completed",
        "created_at": "2026-11-01T10:00:00",
        "path": f"data/downloads/{job_id}.mp4",
    }
    job.update(extra)
    return job


def test_list_jobs_skips_user_removed_records():
    manager = _manager(
        {
            "dl_keep": _job("dl_keep"),
            "dl_hidden": _job("dl_hidden", hidden=True, task_dismissed=True),
        }
    )

    ids = [job.id for job in manager.list_jobs().jobs]

    assert ids == ["dl_keep"]


def test_list_jobs_still_shows_adopted_disk_files():
    # 从磁盘补录的成品带 adopted：它不是用户主动移除的，素材库要看得到
    manager = _manager(
        {
            "dl_adopted": _job(
                "dl_adopted", adopted=True, task_dismissed=True, source="local"
            )
        }
    )

    ids = [job.id for job in manager.list_jobs().jobs]

    assert ids == ["dl_adopted"]


@pytest.mark.asyncio
async def test_remove_record_without_file_hides_it_from_library():
    job = _job("dl_x")
    manager = _manager({"dl_x": job})

    result = await manager.delete("dl_x", delete_file=False)

    assert result == {"status": "ok", "removed_file": "", "removed_size": 0}
    assert job["task_dismissed"] is True
    assert job["hidden"] is True
    assert manager.list_jobs().jobs == []


@pytest.mark.asyncio
async def test_batch_remove_records_without_file_hides_them():
    jobs = {"dl_a": _job("dl_a"), "dl_b": _job("dl_b")}
    manager = _manager(jobs)

    result = await manager.batch_delete(["dl_a", "dl_b"], delete_file=False)

    assert result["removed"] == 2
    assert all(job.get("hidden") for job in jobs.values())
    assert manager.list_jobs().jobs == []


def test_startup_hides_old_material_watermark_outputs():
    """历史记录：素材源成品 url 为空，曾按视频/网页登记进未分组。"""
    manager = _manager(
        {
            "dl_material": _job(
                "dl_material", source="watermark", url="", entry="video", title="BV1RQ1xzaEs4"
            ),
            "dl_download": _job(
                "dl_download", source="watermark", url="https://v.qq.com/x/1", entry="video"
            ),
            "dl_normal": _job("dl_normal", source="yt-dlp", url="https://x.com/a"),
        }
    )

    manager._hide_material_watermark_outputs()

    assert manager._jobs["dl_material"]["hidden"] is True
    assert manager._jobs["dl_material"]["material_source"] is True
    assert "hidden" not in manager._jobs["dl_download"]
    assert manager._jobs["dl_normal"].get("hidden") is None
    visible = [job.id for job in manager.list_jobs().jobs]
    assert visible == ["dl_download", "dl_normal"]


def test_material_watermark_output_stays_out_of_library(tmp_path, monkeypatch):
    """素材源的去水印成品没有原片归属，不该被塞进视频站/网页库的未分组。"""
    from api.services import link_download

    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", tmp_path)
    output = tmp_path / "去水印" / "video-去水印-a722b4.mp4"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"0" * 32)

    manager = _manager({})
    manager._cover_file = Mock(return_value=None)
    manager._ensure_base = Mock()

    manager.register_watermark_output("", output, entry_hint="video", listable=False)

    record = next(iter(manager._jobs.values()))
    assert record["hidden"] is True
    assert record["material_source"] is True
    assert manager.list_jobs().jobs == []


def test_download_watermark_output_stays_in_library(tmp_path, monkeypatch):
    """下载源的成品继承原片，仍然正常出现在列表里。"""
    from api.services import link_download

    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", tmp_path)
    output = tmp_path / "去水印" / "原片-去水印.mp4"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"0" * 32)

    jobs = {"dl_src": _job("dl_src", entry="video", title="原片")}
    manager = _manager(jobs)
    manager._cover_file = Mock(return_value=None)
    manager._ensure_base = Mock()

    manager.register_watermark_output("dl_src", output)

    watermark_job = [
        job for job in manager._jobs.values() if job.get("source") == "watermark"
    ][0]
    assert not watermark_job.get("hidden")
    assert watermark_job["entry"] == "video"
    assert "dl_src" in [job.id for job in manager.list_jobs().jobs]
