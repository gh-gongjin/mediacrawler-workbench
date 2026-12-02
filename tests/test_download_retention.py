# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载记录不再裁剪：已下载库要显示全部成品，掉过记录的盘上文件要补录回来。"""

import json

import pytest

from api.services import link_download


def make_job(index, status="completed"):
    job_id = f"dl_{index:03d}"
    return {
        "id": job_id,
        "filename": f"{job_id}.mp4",
        "status": status,
        "path": "",
        "created_at": f"2026-10-27T{index // 60:02d}:{index % 60:02d}:00",
        "finished_at": None,
    }


@pytest.fixture
def store(tmp_path, monkeypatch):
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    return download_dir


def seed(manager, count, active=()):
    for index in range(count):
        job = make_job(index, "downloading" if index in active else "completed")
        manager._jobs[job["id"]] = job


def test_persist_keeps_every_record(store):
    manager = link_download.LinkDownloadManager()
    seed(manager, 13)
    for index in range(13):
        (store / f"dl_{index:03d}.mp4").write_bytes(b"x")

    manager._persist()

    ids = [job.id for job in manager.list_jobs().jobs]
    assert len(ids) == 13
    assert ids[0] == "dl_012" and ids[-1] == "dl_000"
    saved = json.loads(link_download.JOBS_PATH.read_text(encoding="utf-8"))
    # 落盘是插入序（旧→新），list_jobs 是新→旧
    assert [item["id"] for item in saved] == ids[::-1]


def test_load_reads_all_records(tmp_path, store):
    payload = [make_job(index) for index in range(13)]
    payload.reverse()  # 落盘顺序与时间顺序无关
    link_download.JOBS_PATH.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    manager = link_download.LinkDownloadManager()

    ids = sorted(job.id for job in manager.list_jobs().jobs)
    assert ids == sorted(f"dl_{index:03d}" for index in range(13))


def test_orphan_files_on_disk_are_adopted(store):
    # 记录只剩 1 条，盘上有 3 个成品 ⇒ 掉了记录的 2 个要补回来
    keep = make_job(0)
    keep["filename"] = "keep.mp4"
    link_download.JOBS_PATH.write_text(
        json.dumps([keep], ensure_ascii=False), encoding="utf-8"
    )
    (store / "keep.mp4").write_bytes(b"a" * 100)
    (store / "lost-old.mp4").write_bytes(b"b" * 200)
    (store / "lost-new.mp4").write_bytes(b"c" * 300)

    manager = link_download.LinkDownloadManager()

    by_name = {job.filename: job for job in manager.list_jobs().jobs}
    assert set(by_name) == {"keep.mp4", "lost-old.mp4", "lost-new.mp4"}
    adopted = by_name["lost-old.mp4"]
    assert adopted.status == "completed"
    assert adopted.size == 200
    assert adopted.title == "lost-old"
    assert adopted.source == "local"
    assert adopted.group_id is None
    # 补录要落盘，重启后不再丢
    saved = json.loads(link_download.JOBS_PATH.read_text(encoding="utf-8"))
    assert {item["filename"] for item in saved} == set(by_name)


def test_adoption_skips_partials_covers_and_junk(store):
    link_download.JOBS_PATH.write_text("[]", encoding="utf-8")
    (store / "half.mp4.part").write_bytes(b"x")
    (store / "half.mp4.ytdl").write_bytes(b"x")
    (store / "clip.mp4").write_bytes(b"x")
    (store / "clip.mp4.cover.jpg").write_bytes(b"x")
    (store / "notes.txt").write_bytes(b"x")
    (store / "empty.mp4").write_bytes(b"")

    manager = link_download.LinkDownloadManager()

    names = [job.filename for job in manager.list_jobs().jobs]
    assert names == ["clip.mp4"]


def test_adoption_is_idempotent(store):
    (store / "only.mp4").write_bytes(b"x" * 50)

    first = link_download.LinkDownloadManager()
    assert len(first.list_jobs().jobs) == 1
    second = link_download.LinkDownloadManager()
    assert len(second.list_jobs().jobs) == 1
