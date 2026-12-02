# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""标题带 [2] 等字符时，成品仍要能被找到、删除与认领。

glob() 把 [] 当字符集，``foo [2]-720p.*`` 只匹配 ``foo 2-720p.mp4``，
曾导致下载完成却报「下载进程结束但没有生成文件」，重试也一直失败。
"""

import asyncio

import pytest

from api.services import link_download

STEM = "The temptation of fat buttocks of the meat toilet at home [2]-720p"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", tmp_path / "downloads")
    return link_download.LinkDownloadManager()


@pytest.fixture
def folder(tmp_path):
    target = tmp_path / "downloads" / "2026-11-07" / "cn.pornhub.com"
    target.mkdir(parents=True)
    return target


def test_locate_output_finds_bracket_name(manager, folder):
    media = folder / f"{STEM}.mp4"
    media.write_bytes(b"x" * 1024)

    produced = manager._locate_output({"_base": str(folder / STEM)})

    assert produced == media


def test_locate_output_ignores_bracket_part_and_ytdl(manager, folder):
    (folder / f"{STEM}.mp4.part").write_bytes(b"x" * 512)
    (folder / f"{STEM}.mp4.ytdl").write_bytes(b"x" * 16)

    assert manager._locate_output({"_base": str(folder / STEM)}) is None


def test_remove_outputs_deletes_bracket_name_but_keeps_part(manager, folder):
    media = folder / f"{STEM}.mp4"
    media.write_bytes(b"x" * 1024)
    part = folder / f"{STEM}.mp4.part"
    part.write_bytes(b"x" * 512)

    manager._remove_outputs(folder / STEM)

    assert not media.exists()
    assert part.exists()


def test_remove_partials_deletes_bracket_part(manager, folder):
    part = folder / f"{STEM}.mp4.part"
    part.write_bytes(b"x" * 512)

    manager._remove_partials({"_base": str(folder / STEM)})

    assert not part.exists()


def test_unique_base_avoids_existing_bracket_name(folder):
    (folder / f"{STEM}.mp4").write_bytes(b"x" * 1024)

    assert link_download._unique_base(STEM, folder) == f"{STEM} (2)"


def test_resolve_existing_media_finds_bracket_file_by_name(manager, folder):
    # 记录的绝对路径失效时按文件名回找，方括号同样不能当通配符
    media = folder / f"{STEM}.mp4"
    media.write_bytes(b"x" * 1024)
    job = {"path": f"missing/{STEM}.mp4", "filename": media.name}

    assert manager._resolve_existing_media(job) == media


def test_retry_adopts_finished_file_for_failed_job(manager, folder):
    # 下载其实已完成，只是失败前没被认领：重试应直接转正，而不是删掉重下
    media = folder / f"{STEM}.mp4"
    media.write_bytes(b"x" * 1024)
    manager._jobs["dl_test"] = {
        "id": "dl_test",
        "title": STEM,
        "filename": f"{STEM}.mp4",
        "status": "failed",
        "error": "下载进程结束但没有生成文件",
        "request": {"mode": "ytdlp", "page_url": "https://example.com/v/1"},
        "base": str(folder / STEM),
        "created_at": "2026-11-07T18:00:51",
        "downloaded": 1024,
        "size": 0,
        "path": "",
    }

    job = asyncio.run(manager.retry("dl_test"))

    assert job.status == "completed"
    assert job.path.endswith(f"{STEM}.mp4")
    assert job.size == 1024
    assert media.exists()
