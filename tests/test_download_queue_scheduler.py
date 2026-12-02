# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载通道调度：并发槽位、排队上限、满载拒绝与排队操作。"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from api.services import link_download
from api.services.download_settings import DEFAULTS, DownloadSettings


class _LiveTask:
    """占住一个并发槽位的最小替身。"""

    def done(self) -> bool:
        return False


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", tmp_path / "downloads")
    monkeypatch.setattr(link_download, "SEED_VIDEO_PLATFORM_GROUPS", False)
    current = link_download.LinkDownloadManager()

    def spawn(job_id: str) -> None:
        current._tasks[job_id] = _LiveTask()

    monkeypatch.setattr(current, "_spawn", spawn)

    settings = link_download.download_settings
    monkeypatch.setattr(settings, "_data", dict(DEFAULTS))
    monkeypatch.setattr(settings, "_loaded", True)
    monkeypatch.setattr(settings, "_paused", False)
    monkeypatch.setattr(settings, "_save", lambda: None)
    return current


def _job(
    job_id: str,
    *,
    entry: str = "video",
    site: str = "v.qq.com",
    status: str = "queued",
) -> Dict[str, Any]:
    return {
        "id": job_id,
        "title": job_id,
        "filename": f"{job_id}.mp4",
        "path": "",
        "quality": "",
        "source": "test",
        "entry": entry,
        "status": status,
        "size": None,
        "downloaded": 0,
        "progress": 0,
        "error": None,
        "url": f"https://{site}/video/{job_id}",
        "thumbnail": "",
        "created_at": "2026-10-31T10:00:00",
        "finished_at": None,
        "queued_at": None,
        "attempts": 0,
        "manual": False,
        "request": {"page_url": f"https://{site}/video/{job_id}"},
    }


def _enqueue(manager, job_id: str, **kwargs: Any) -> Dict[str, Any]:
    job = _job(job_id, **kwargs)
    manager._jobs[job_id] = job
    manager._enqueue(job)
    return job


def _use_settings(manager, **values: Any) -> None:
    merged = {**DEFAULTS, **values}
    link_download.download_settings._data = merged


def test_settings_are_clamped_and_defaulted(monkeypatch):
    settings = DownloadSettings()
    settings._loaded = True
    settings._data = dict(DEFAULTS)
    monkeypatch.setattr(settings, "_save", lambda: None)

    result = settings.update(
        {
            "concurrency": 99,
            "queue_capacity": -5,
            "same_site": "not-a-number",
            "retry": 9,
            "priority_manual": "off",
            "history_limit": 99999,
        }
    )

    assert result["concurrency"] == 8
    assert result["queue_capacity"] == 0
    assert result["same_site"] == DEFAULTS["same_site"]
    assert result["retry"] == 3
    assert result["priority_manual"] is False
    assert result["history_limit"] == 5000
    assert DEFAULTS["history_limit"] == 500


def test_full_slots_queue_then_reject_when_queue_is_full(manager):
    _use_settings(manager, concurrency=1, queue_capacity=2, same_site=0)

    first = _enqueue(manager, "a")
    second = _enqueue(manager, "b")
    third = _enqueue(manager, "c")
    overflow = _enqueue(manager, "d")

    assert first["status"] == "downloading"
    assert second["status"] == "queued"
    assert third["status"] == "queued"
    assert overflow["status"] == "rejected"
    assert "队列已满" in overflow["error"]
    assert list(manager._queue) == ["b", "c"]


def test_closed_queue_rejects_non_manual_jobs(manager):
    _use_settings(manager, concurrency=1, queue_capacity=0)
    _enqueue(manager, "a")

    job = _enqueue(manager, "b")

    assert job["status"] == "rejected"
    assert job["error"] == link_download.QUEUE_CLOSED


def test_manual_job_skips_capacity_and_goes_to_front(manager):
    _use_settings(manager, concurrency=1, queue_capacity=1)
    _enqueue(manager, "a")
    _enqueue(manager, "b")

    web = _enqueue(manager, "w", entry="web")

    assert web["status"] == "queued"
    assert web["manual"] is True
    assert list(manager._queue) == ["w", "b"]


def test_same_site_limit_keeps_second_job_queued(manager):
    _use_settings(manager, concurrency=3, queue_capacity=5, same_site=1)

    first = _enqueue(manager, "a", site="v.qq.com")
    second = _enqueue(manager, "b", site="v.qq.com")
    other = _enqueue(manager, "c", site="www.iqiyi.com")

    assert first["status"] == "downloading"
    assert second["status"] == "queued"
    assert other["status"] == "downloading"


def test_shrinking_capacity_rejects_overflow(manager):
    _use_settings(manager, concurrency=1, queue_capacity=5)
    _enqueue(manager, "a")
    for job_id in ("b", "c", "d"):
        _enqueue(manager, job_id)

    manager.apply_settings({**DEFAULTS, "concurrency": 1, "queue_capacity": 1})

    assert manager._jobs["b"]["status"] == "queued"
    assert manager._jobs["c"]["status"] == "rejected"
    assert manager._jobs["d"]["status"] == "rejected"
    assert "排队上限已调小" in manager._jobs["c"]["error"]


def test_pause_stops_dispatch_and_resume_restarts(manager):
    _use_settings(manager, concurrency=1, queue_capacity=3)
    manager.set_paused(True)

    waiting = _enqueue(manager, "a", entry="video")
    assert waiting["status"] == "queued"

    manager.set_paused(False)

    assert manager._jobs["a"]["status"] == "downloading"
    assert "a" not in manager._queue


def test_clear_queue_cancels_every_waiting_job(manager):
    _use_settings(manager, concurrency=1, queue_capacity=5)
    _enqueue(manager, "a")
    _enqueue(manager, "b")
    _enqueue(manager, "c")

    canceled = manager.clear_queue()

    assert canceled == 2
    assert manager._queue == {}
    assert manager._jobs["b"]["status"] == "canceled"
    assert manager._jobs["b"]["error"] == link_download.QUEUE_CLEARED
    assert manager._jobs["c"]["status"] == "canceled"


def test_move_to_front_only_accepts_queued_jobs(manager):
    _use_settings(manager, concurrency=1, queue_capacity=5)
    _enqueue(manager, "a")
    _enqueue(manager, "b")
    _enqueue(manager, "c")

    manager.move_to_front("c")
    assert list(manager._queue) == ["c", "b"]

    with pytest.raises(link_download.LinkDownloadError) as excinfo:
        manager.move_to_front("a")
    assert excinfo.value.status_code == 409


def test_requeue_rejected_job_resets_attempts(manager):
    _use_settings(manager, concurrency=1, queue_capacity=1)
    _enqueue(manager, "a")
    _enqueue(manager, "b")
    overflow = _enqueue(manager, "c")
    assert overflow["status"] == "rejected"

    with pytest.raises(link_download.LinkDownloadError):
        manager.requeue("c")

    manager.clear_queue()
    job = manager.requeue("c")

    assert job.status == "queued"
    assert manager._jobs["c"]["attempts"] == 0
    assert list(manager._queue) == ["c"]


def test_queue_snapshot_reports_counts_and_rejections(manager):
    _use_settings(manager, concurrency=2, queue_capacity=3)
    for job_id in ("a", "b", "c", "d", "e", "f"):
        _enqueue(manager, job_id)

    snapshot = manager.queue_snapshot()

    assert [job.id for job in snapshot["running"]] == ["a", "b"]
    assert [job.id for job in snapshot["queued"]] == ["c", "d", "e"]
    assert [job.id for job in snapshot["rejected"]] == ["f"]
    assert snapshot["stats"] == {
        "running": 2,
        "queued": 3,
        "concurrency": 2,
        "capacity": 3,
        "same_site": DEFAULTS["same_site"],
        "rejected_today": 1,
    }


def test_expire_queued_cancels_jobs_past_timeout(manager):
    _use_settings(manager, concurrency=1, queue_capacity=5, queue_timeout_minutes=10)
    _enqueue(manager, "a")
    stale = _enqueue(manager, "b")
    manager._queue["b"]["queued_at"] = "2020-01-01T00:00:00"
    stale["queued_at"] = "2020-01-01T00:00:00"

    manager._expire_queued()

    assert stale["status"] == "canceled"
    assert stale["error"] == link_download.QUEUE_TIMEOUT
    assert stale["queued_at"] is None
    assert "b" not in manager._queue
