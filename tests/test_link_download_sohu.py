# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""搜狐下载链路：复用登录态、会员集的报错口径与试看片段的拦截。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pytest

from api.services import link_download


class _FakeSelf:
    """``_download_sohu`` 只用到这两个持久化方法。"""

    def __init__(self) -> None:
        self.persisted = 0

    def _persist(self) -> None:
        self.persisted += 1

    def _persist_throttled(self, job: Dict[str, Any]) -> None:
        return None


class _RunSelf:
    """``_run`` 只需要这几个持久化与产物定位方法。"""

    def __init__(self, job: Dict[str, Any]) -> None:
        self._jobs = {job["id"]: job}
        self._queue: Dict[str, Any] = {}

    def _ensure_base(self, job: Dict[str, Any]) -> None:
        return None

    def _sync_work_group_labels(self) -> None:
        return None

    def _persist(self) -> None:
        return None

    def _persist_throttled(self, job: Dict[str, Any]) -> None:
        return None

    def _remove_partials(self, job: Dict[str, Any]) -> None:
        return None

    def _locate_output(self, job: Dict[str, Any]):
        output = job.get("_output")
        return Path(output) if output else None

    def schedule_cover_warmup(self, job_id: str) -> None:
        return None


def _install_fake_ytdlp(monkeypatch, captured: Dict[str, Any]) -> None:
    class FakeYdl:
        def __init__(self, opts: Dict[str, Any]) -> None:
            captured["opts"] = opts

        def __enter__(self):
            return self

        def __exit__(self, *args: Any) -> bool:
            return False

        def download(self, urls: Any) -> Dict[str, Any]:
            captured["urls"] = list(urls)
            return {"entries": [{"height": 720}]}

    monkeypatch.setattr(link_download.yt_dlp, "YoutubeDL", FakeYdl)


def _make_job(tmp_path) -> Dict[str, Any]:
    return {
        "id": "dl_sohu",
        "_base": str(tmp_path / "base"),
        "quality": "",
        "downloaded": 0,
        "progress": 0,
        "size": 0,
        "status": "downloading",
    }


@pytest.mark.asyncio
async def test_sohu_download_reuses_browser_login(monkeypatch, tmp_path):
    """会员集要带浏览器登录态才拿得到完整分片。"""
    captured: Dict[str, Any] = {}
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    produced = tmp_path / "out.mp4"
    produced.write_bytes(b"0" * 64)

    monkeypatch.setattr(link_download, "_prepare_cookie_file", lambda: cookie_file)
    _install_fake_ytdlp(monkeypatch, captured)
    monkeypatch.setattr(link_download, "_concat_sohu_parts", lambda base: produced)
    monkeypatch.setattr(link_download, "ffmpeg_path", lambda: "")
    monkeypatch.setattr(link_download, "_qq_probe_duration", lambda ffmpeg, path: 0.0)

    await link_download.LinkDownloadManager._download_sohu(
        _FakeSelf(),
        _make_job(tmp_path),
        {"page_url": "https://tv.sohu.com/v/abc.html", "duration": 931},
    )
    assert captured["opts"]["cookiefile"] == str(cookie_file)
    assert captured["urls"] == ["https://tv.sohu.com/v/abc.html"]


@pytest.mark.asyncio
async def test_sohu_download_without_login_still_runs(monkeypatch, tmp_path):
    """没有可用的登录态时照常下，只是拿不到会员全集。"""
    captured: Dict[str, Any] = {}
    produced = tmp_path / "out.mp4"
    produced.write_bytes(b"0" * 64)

    monkeypatch.setattr(link_download, "_prepare_cookie_file", lambda: None)
    _install_fake_ytdlp(monkeypatch, captured)
    monkeypatch.setattr(link_download, "_concat_sohu_parts", lambda base: produced)
    monkeypatch.setattr(link_download, "ffmpeg_path", lambda: "")
    monkeypatch.setattr(link_download, "_qq_probe_duration", lambda ffmpeg, path: 0.0)

    await link_download.LinkDownloadManager._download_sohu(
        _FakeSelf(),
        _make_job(tmp_path),
        {"page_url": "https://tv.sohu.com/v/abc.html", "duration": 931},
    )
    assert "cookiefile" not in captured["opts"]


@pytest.mark.asyncio
async def test_sohu_download_rejects_preview_of_member_episode(monkeypatch, tmp_path):
    """只下到试看片段时报出来，别把半截文件当成整集。"""
    captured: Dict[str, Any] = {}
    produced = tmp_path / "out.mp4"
    produced.write_bytes(b"0" * 64)

    monkeypatch.setattr(link_download, "_prepare_cookie_file", lambda: None)
    _install_fake_ytdlp(monkeypatch, captured)
    monkeypatch.setattr(link_download, "_concat_sohu_parts", lambda base: produced)
    monkeypatch.setattr(link_download, "ffmpeg_path", lambda: "C:/fake/ffmpeg.exe")
    monkeypatch.setattr(link_download, "_qq_probe_duration", lambda ffmpeg, path: 300.0)

    with pytest.raises(RuntimeError) as excinfo:
        await link_download.LinkDownloadManager._download_sohu(
            _FakeSelf(),
            _make_job(tmp_path),
            {"page_url": "https://tv.sohu.com/v/abc.html", "duration": 747},
        )
    assert "只能试看" in str(excinfo.value)
    assert "12:27" in str(excinfo.value)
    assert not produced.exists()


@pytest.mark.asyncio
async def test_sohu_download_accepts_full_length_episode(monkeypatch, tmp_path):
    """时长与全集对得上就正常收尾。"""
    captured: Dict[str, Any] = {}
    produced = tmp_path / "out.mp4"
    produced.write_bytes(b"0" * 64)
    job = _make_job(tmp_path)

    monkeypatch.setattr(link_download, "_prepare_cookie_file", lambda: None)
    _install_fake_ytdlp(monkeypatch, captured)
    monkeypatch.setattr(link_download, "_concat_sohu_parts", lambda base: produced)
    monkeypatch.setattr(link_download, "ffmpeg_path", lambda: "C:/fake/ffmpeg.exe")
    monkeypatch.setattr(link_download, "_qq_probe_duration", lambda ffmpeg, path: 931.0)

    await link_download.LinkDownloadManager._download_sohu(
        _FakeSelf(), job, {"page_url": "https://tv.sohu.com/v/abc.html", "duration": 931}
    )
    assert job["_output"] == str(produced)
    assert job["quality"] == "720P"
    assert produced.exists()


@pytest.mark.asyncio
async def test_run_labels_quality_from_produced_file(monkeypatch, tmp_path):
    """播放器链路拿不到高度时，量一下成片，任务列表才有清晰度。"""
    produced = tmp_path / "out.mp4"
    produced.write_bytes(b"0" * 64)
    job = {
        "id": "dl_x",
        "title": "t",
        "filename": "out.mp4",
        "path": "",
        "quality": "",
        "source": "搜狐播放器",
        "entry": "video",
        "status": "downloading",
        "size": 0,
        "downloaded": 0,
        "progress": 0,
        "error": None,
        "url": "https://tv.sohu.com/v/a.html",
        "thumbnail": "",
        "created_at": "2026-01-01T00:00:00",
        "finished_at": None,
        "request": {"mode": "sohu", "page_url": "https://tv.sohu.com/v/a.html"},
        "base": str(tmp_path),
        "_base": str(tmp_path / "base"),
        "_output": str(produced),
    }

    async def noop(job, request):
        return None

    monkeypatch.setattr(link_download, "_media_height", lambda path: 720)
    manager = _RunSelf(job)
    manager._download_sohu = noop
    await link_download.LinkDownloadManager._run(manager, "dl_x")
    assert job["quality"] == "720P"
    assert job["status"] == "completed"


def test_quality_label_uses_same_tiers_as_other_platforms():
    assert link_download._quality_label(2160) == "4K"
    assert link_download._quality_label(1080) == "1080P"
    assert link_download._quality_label(720) == "720P"
    assert link_download._quality_label(0) == ""


def test_clean_error_explains_sohu_member_clip():
    """yt-dlp 报「取不到第 N 段」时要说清是会员内容。"""
    message = link_download._clean_error(
        RuntimeError(
            "ERROR: [Sohu] 413832786: Unable to extract url for clip 1; "
            "please report this issue on https://github.com/yt-dlp/yt-dlp/issues"
        )
    )
    assert "会员" in message
    assert "试看" in message
