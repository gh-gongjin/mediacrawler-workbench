# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频站下载任务的暂停/继续：排队中的集别丢、暂停态能扛住重启、继续时复用原下载记录。"""

import asyncio
from types import SimpleNamespace

import pytest

from api.services import video_site


def make_link_job(**overrides):
    job = SimpleNamespace(
        id="dl_1",
        status="paused",
        path="",
        quality="1080P",
        size=100,
        downloaded=40,
        progress=40,
        error=None,
    )
    for key, value in overrides.items():
        setattr(job, key, value)
    return job


def make_task_record(**overrides):
    record = {
        "id": "vs_task",
        "platform": "qq",
        "item_id": "qq:cid:vid",
        "title": "仙逆",
        "status": "running",
        "total": 2,
        "finished": 0,
        "failed": 0,
        "items": [
            video_site.VideoSiteDownloadItem(index=1, title="第01话", status="running"),
            video_site.VideoSiteDownloadItem(index=2, title="第02话", status="pending"),
        ],
        "created_at": "2026-10-29T09:00:00",
        "notice": "",
        "cancel_requested": False,
        "pause_requested": False,
    }
    record.update(overrides)
    return record


def test_pause_keeps_pending_episodes_queued():
    """暂停只停住正在下的那一集，后面排队的集不能被当成取消。"""
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record()
    manager._tasks[record["id"]] = record

    task = manager.pause(record["id"])

    assert task.status == "paused"
    assert record["pause_requested"] is True
    assert [entry.status for entry in task.items] == ["running", "pending"]


def test_pause_rejects_finished_task():
    manager = video_site.VideoSiteManager(storage=None)
    manager._tasks["vs_task"] = make_task_record(status="completed")
    with pytest.raises(video_site.VideoSiteError):
        manager.pause("vs_task")


@pytest.mark.asyncio
async def test_resume_clears_pause_flag():
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record(status="paused", pause_requested=True)
    manager._tasks[record["id"]] = record

    async def fake_run(rec):
        return None

    manager._run_download = fake_run
    task = manager.resume(record["id"])
    await asyncio.sleep(0)

    assert task.status == "running"
    assert record["pause_requested"] is False
    manager._workers.pop(record["id"], None)


def test_resume_rejects_task_that_is_not_paused():
    manager = video_site.VideoSiteManager(storage=None)
    manager._tasks["vs_task"] = make_task_record(status="running")
    with pytest.raises(video_site.VideoSiteError):
        manager.resume("vs_task")


@pytest.mark.asyncio
async def test_resume_starts_worker_for_task_without_one():
    """服务重启后暂停的任务没有工人了，继续时要重新起一个。"""
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record(status="paused", pause_requested=True)
    manager._tasks[record["id"]] = record
    started = []

    async def fake_run(rec):
        started.append(rec["id"])

    monkey_target = manager
    monkey_target._run_download = fake_run

    manager.resume(record["id"])
    await asyncio.sleep(0)

    assert started == [record["id"]]
    assert record["id"] in manager._workers
    manager._workers[record["id"]].cancel()


@pytest.mark.asyncio
async def test_run_download_leaves_task_paused_when_pause_requested():
    """暂停请求还在时任务不能被判成完成，等用户点继续。"""
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record(
        status="running",
        pause_requested=True,
        items=[
            video_site.VideoSiteDownloadItem(index=1, title="第01话", status="running"),
            video_site.VideoSiteDownloadItem(index=2, title="第02话", status="pending"),
        ],
    )
    manager._tasks[record["id"]] = record

    await manager._run_download(record)

    assert record["status"] == "paused"


@pytest.mark.asyncio
async def test_run_download_reuses_paused_entry_job(monkeypatch):
    """暂停时那一集的下载记录还在，继续时接着下，不要重新排队。"""
    manager = video_site.VideoSiteManager(storage=None)
    episode = video_site.VideoSiteEpisode(
        index=1, title="第01话", name="01", label="第1话", url="https://v.qq.com/x"
    )
    manager._episodes["qq:cid:vid"] = [episode]
    record = make_task_record(
        status="running",
        items=[
            video_site.VideoSiteDownloadItem(
                index=1, title="第01话", status="paused", job_id="dl_1"
            ),
            video_site.VideoSiteDownloadItem(index=2, title="第02话", status="pending"),
        ],
    )
    manager._tasks[record["id"]] = record
    calls = []

    async def fake_download_one(rec, entry, ep, reuse_job_id=""):
        calls.append(reuse_job_id)
        if len(calls) > 1:
            raise video_site.VideoSiteError("第二集没资源")
        return "dl_1", "1080P", "data/downloads/a.mp4"

    monkeypatch.setattr(manager, "_download_one", fake_download_one)
    monkeypatch.setattr(
        video_site,
        "link_download_manager",
        SimpleNamespace(list_jobs=lambda: SimpleNamespace(jobs=[make_link_job()])),
    )

    await manager._run_download(record)

    assert calls[0] == "dl_1"


@pytest.mark.asyncio
async def test_download_one_resumes_the_paused_link_job(monkeypatch):
    """复用的下载记录要先从暂停里续上，再进入进度轮询。"""
    resumed = []
    state = {"status": "paused"}

    class FakeManager:
        async def resume(self, job_id):
            resumed.append(job_id)
            state["status"] = "completed"

        async def cancel(self, job_id):
            return None

        def list_jobs(self):
            return SimpleNamespace(
                jobs=[make_link_job(status=state["status"], path="x.mp4")]
            )

    monkeypatch.setattr(video_site, "link_download_manager", FakeManager())
    manager = video_site.VideoSiteManager(storage=None)
    episode = video_site.VideoSiteEpisode(
        index=1, title="第01话", name="01", label="第1话", url="https://v.qq.com/x"
    )
    record = {"platform": "qq", "title": "仙逆", "id": "vs_1"}
    entry = video_site.VideoSiteDownloadItem(index=1, title="第1话")

    job_id, quality, path = await manager._download_one(
        record, entry, episode, reuse_job_id="dl_1"
    )

    assert resumed == ["dl_1"]
    assert job_id == "dl_1"
    assert quality == "1080P"


def test_cancel_marks_pending_episodes_when_paused():
    """暂停中的任务也可以直接取消，排队中的集照样要标已取消。"""
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record(
        status="paused",
        pause_requested=True,
        items=[
            video_site.VideoSiteDownloadItem(index=1, title="第01话", status="paused"),
            video_site.VideoSiteDownloadItem(index=2, title="第02话", status="pending"),
        ],
    )
    manager._tasks[record["id"]] = record

    task = manager.cancel(record["id"])

    assert record["cancel_requested"] is True
    assert record["pause_requested"] is False
    assert [entry.status for entry in task.items] == ["paused", "canceled"]


def test_restore_keeps_paused_episode_paused(tmp_path, monkeypatch):
    """重启后底层下载还停在暂停态，这一集要留着可继续。"""
    path = tmp_path / "video_site_tasks.json"
    writer = video_site.VideoSiteManager(storage=None)
    record = make_task_record(
        status="running",
        items=[
            video_site.VideoSiteDownloadItem(
                index=1, title="第01话", status="paused", job_id="dl_1"
            ),
            video_site.VideoSiteDownloadItem(index=2, title="第02话", status="pending"),
        ],
    )
    writer._tasks[record["id"]] = record
    writer._storage = path
    writer._persist()

    monkeypatch.setattr(
        video_site,
        "link_download_manager",
        SimpleNamespace(list_jobs=lambda: SimpleNamespace(jobs=[make_link_job()])),
    )
    restored = video_site.VideoSiteManager(storage=path)
    task = restored.list_tasks().tasks[0]

    assert task.status == "paused"
    assert [entry.status for entry in task.items] == ["paused", "canceled"]
