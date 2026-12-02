# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载记录删除：只删记录与连文件一起删两种口径。"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import link_download as link_router
from api.services import link_download


@pytest.fixture
def download_dir(tmp_path):
    target = tmp_path / "downloads"
    target.mkdir()
    return target


@pytest.fixture
def manager(tmp_path, download_dir, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    current = link_download.LinkDownloadManager()
    monkeypatch.setattr(link_download, "link_download_manager", current)
    monkeypatch.setattr(link_router, "link_download_manager", current)
    for index in (1, 2):
        media = download_dir / f"video-{index}.mp4"
        media.write_bytes(b"x" * 1024)
        current._jobs[f"dl_{index}"] = {
            "id": f"dl_{index}",
            "filename": media.name,
            "status": "completed",
            "path": str(media),
            "size": 1024,
            "created_at": "2026-10-27T10:00:00",
            "finished_at": "2026-10-27T10:01:00",
        }
    current._persist()
    return current


def test_record_only_delete_keeps_the_file(manager, download_dir):
    result = asyncio.run(manager.delete("dl_1", delete_file=False))

    assert result["removed_file"] == ""
    assert result["removed_size"] == 0
    assert (download_dir / "video-1.mp4").is_file()

    # 「仅删记录」= 从任务/最近下载列表摘掉，但记录本身留着给素材库索引（fe63941 的
    # 「任务队列中止与仅删记录分离」）。前端按 task_dismissed 过滤，不是删掉这条。
    jobs = {job.id: job for job in manager.list_jobs().jobs}
    assert jobs["dl_1"].task_dismissed is True
    assert jobs["dl_2"].task_dismissed is False

    saved = {
        item["id"]: item
        for item in json.loads(
            (download_dir.parent / "jobs.json").read_text(encoding="utf-8")
        )
    }
    assert saved["dl_1"]["task_dismissed"] is True
    assert saved["dl_2"].get("task_dismissed") is not True


def test_default_delete_removes_the_file(manager, download_dir):
    result = asyncio.run(manager.delete("dl_2"))

    assert result["removed_file"] == "video-2.mp4"
    assert result["removed_size"] == 1024
    assert not (download_dir / "video-2.mp4").exists()


def test_delete_endpoint_honours_delete_file_param(manager, download_dir):
    client = TestClient(app)

    kept = client.delete("/api/download/jobs/dl_1", params={"delete_file": "false"})
    assert kept.status_code == 200
    assert kept.json()["removed_file"] == ""
    assert (download_dir / "video-1.mp4").is_file()

    removed = client.delete("/api/download/jobs/dl_2")
    assert removed.status_code == 200
    assert removed.json()["removed_file"] == "video-2.mp4"
    assert not (download_dir / "video-2.mp4").exists()

    # dl_1 是「仅删记录」，记录留着但标记为已移除；dl_2 是真删，列表里不再有它。
    jobs = client.get("/api/download/jobs").json()["jobs"]
    assert [job["id"] for job in jobs if not job["task_dismissed"]] == []
    assert [job["id"] for job in jobs] == ["dl_1"]
