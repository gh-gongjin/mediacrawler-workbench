# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# 声明：本代码仅供学习和研究目的使用，详见项目根目录 LICENSE。

"""下载封面本地化：远端可访问就存下来，访问不了就从成品抽帧。"""

import shutil
import subprocess
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import link_download as link_router
from api.services import link_download

JPEG = bytes.fromhex("ffd8ffe0") + b"jpeg-bytes" * 4


class _FakeClient:
    """替掉 httpx.AsyncClient：既验成功分支，也验连不上时的降级。"""

    response = None
    error = None

    def __init__(self, *args, **kwargs):
        type(self).kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url):
        if type(self).error is not None:
            raise type(self).error("connection reset")
        return type(self).response


def _install_httpx(monkeypatch, *, response=None, error=None):
    _FakeClient.response = response
    _FakeClient.error = error
    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)


@pytest.fixture
def manager(tmp_path, monkeypatch):
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    current = link_download.LinkDownloadManager()
    monkeypatch.setattr(link_router, "link_download_manager", current)
    return current


def add_job(manager, status="completed", filename="movie.mp4", thumbnail="", **extra):
    download_dir = link_download.DOWNLOAD_DIR
    (download_dir / filename).write_bytes(b"payload" * 128)
    job = {
        "id": "dl_1",
        "filename": filename,
        "status": status,
        "path": str(download_dir / filename),
        "created_at": "2026-10-27T10:00:00",
        "finished_at": "2026-10-27T10:01:00",
        "thumbnail": thumbnail,
        "url": "https://site.example/watch?v=1",
        **extra,
    }
    manager._ensure_base(job)
    manager._jobs[job["id"]] = job
    return job


@pytest.mark.asyncio
async def test_remote_cover_is_stored_locally(manager, monkeypatch):
    _install_httpx(
        monkeypatch,
        response=SimpleNamespace(
            content=JPEG, headers={"content-type": "image/jpeg"}, raise_for_status=lambda: None
        ),
    )
    job = add_job(manager, thumbnail="https://cdn.example/a.jpg")

    cover = await manager.cover_path("dl_1")

    assert cover is not None
    assert cover.name == "movie.cover.jpg"
    assert cover.read_bytes() == JPEG
    # 请求带来源站的 Referer 与代理参数，不是把 URL 直接甩给浏览器
    assert _FakeClient.kwargs["headers"]["Referer"] == "https://site.example/"
    assert job["thumbnail"] == "https://cdn.example/a.jpg"


@pytest.mark.asyncio
async def test_unreachable_cover_falls_back_to_an_extracted_frame(manager, monkeypatch):
    _install_httpx(monkeypatch, error=httpx.ConnectError)
    if shutil.which("ffmpeg") is None:
        pytest.skip("本机没有 ffmpeg")
    add_job(manager, thumbnail="https://cdn.example/a.jpg")
    media = link_download.DOWNLOAD_DIR / "movie.mp4"
    subprocess.run(  # 占位文件不是真视频，抽帧要拿 ffmpeg 现造一段
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=10",
            str(media),
        ],
        check=True,
        capture_output=True,
    )

    cover = await manager.cover_path("dl_1")

    assert cover is not None
    assert cover.read_bytes()[:2] == b"\xff\xd8"
    again = await manager.cover_path("dl_1")
    assert again == cover and again.stat().st_mtime_ns == cover.stat().st_mtime_ns


@pytest.mark.asyncio
async def test_cover_offsets_skip_the_head_of_the_video(manager):
    if shutil.which("ffprobe") is None:
        pytest.skip("本机没有 ffprobe")
    media = link_download.DOWNLOAD_DIR / "movie.mp4"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=10",
            str(media),
        ],
        check=True,
        capture_output=True,
    )

    offsets = await manager._cover_offsets(media, 0)

    assert offsets == ["0.60", "0.12", "0.00"]


@pytest.mark.asyncio
async def test_image_downloads_use_their_own_file(manager):
    job = add_job(manager, filename="photo.jpg")

    cover = await manager.cover_path("dl_1")

    assert cover == link_download.DOWNLOAD_DIR / "photo.jpg"
    assert not (link_download.DOWNLOAD_DIR / "photo.cover.jpg").exists()
    assert job["status"] == "completed"


@pytest.mark.asyncio
async def test_running_job_has_no_cover_yet(manager, monkeypatch):
    _install_httpx(monkeypatch, error=httpx.ConnectError)
    add_job(manager, status="downloading", thumbnail="https://cdn.example/a.jpg")

    assert await manager.cover_path("dl_1") is None
    assert not (link_download.DOWNLOAD_DIR / "movie.cover.jpg").exists()


@pytest.mark.asyncio
async def test_missing_media_and_cover_returns_none(manager, monkeypatch):
    _install_httpx(monkeypatch, error=httpx.ConnectError)
    monkeypatch.setattr(link_download, "ffmpeg_path", lambda: None)
    add_job(manager, thumbnail="https://cdn.example/a.jpg")

    assert await manager.cover_path("dl_1") is None


@pytest.mark.asyncio
async def test_delete_file_takes_the_cover_with_it(manager, monkeypatch):
    _install_httpx(
        monkeypatch,
        response=SimpleNamespace(
            content=JPEG, headers={"content-type": "image/jpeg"}, raise_for_status=lambda: None
        ),
    )
    add_job(manager, thumbnail="https://cdn.example/a.jpg")
    cover = await manager.cover_path("dl_1")
    assert cover is not None and cover.is_file()

    await manager.delete("dl_1", delete_file=True)

    assert not cover.exists()
    assert not (link_download.DOWNLOAD_DIR / "movie.mp4").exists()
    assert manager._cover_locks == {}


def test_cover_endpoint_serves_the_local_file(manager, monkeypatch):
    _install_httpx(
        monkeypatch,
        response=SimpleNamespace(
            content=JPEG, headers={"content-type": "image/jpeg"}, raise_for_status=lambda: None
        ),
    )
    add_job(manager, thumbnail="https://cdn.example/a.jpg")
    client = TestClient(app)

    ok = client.get("/api/download/cover/dl_1")
    assert ok.status_code == 200
    assert ok.headers["content-type"] == "image/jpeg"
    assert ok.content == JPEG

    missing = client.get("/api/download/cover/dl_absent")
    assert missing.status_code == 404
    assert missing.json()["detail"]["message"] == "下载不存在或已被删除"


def _real_jpeg(size=(1200, 900)):
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, (10, 120, 200)).save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def _thumb_root(tmp_path, monkeypatch):
    import paths

    runtime = tmp_path / "runtime"
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    return runtime / "thumbs"


def test_thumb_flag_falls_back_to_original_when_not_decodable(manager, monkeypatch):
    """缩不出来（源图其实不是图片）就退回原图，不能让列表封面直接 404。"""
    _install_httpx(
        monkeypatch,
        response=SimpleNamespace(
            content=JPEG, headers={"content-type": "image/jpeg"}, raise_for_status=lambda: None
        ),
    )
    add_job(manager, thumbnail="https://cdn.example/a.jpg")

    response = TestClient(app).get("/api/download/cover/dl_1", params={"thumb": "1"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == JPEG


def test_thumb_flag_serves_small_webp(manager, monkeypatch, tmp_path):
    thumb_dir = _thumb_root(tmp_path, monkeypatch)
    jpeg = _real_jpeg()
    _install_httpx(
        monkeypatch,
        response=SimpleNamespace(
            content=jpeg, headers={"content-type": "image/jpeg"}, raise_for_status=lambda: None
        ),
    )
    add_job(manager, thumbnail="https://cdn.example/a.jpg")
    client = TestClient(app)

    thumb = client.get("/api/download/cover/dl_1", params={"thumb": "1"})

    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/webp"
    assert thumb.headers["cache-control"] == "private, max-age=3600"
    assert len(thumb.content) < len(jpeg)
    assert len(list(thumb_dir.glob("*.webp"))) == 1
    # 不带 thumb 仍然给原图，详情页要的就是清晰那张
    full = client.get("/api/download/cover/dl_1")
    assert full.headers["content-type"] == "image/jpeg"
    assert full.content == jpeg


@pytest.mark.asyncio
async def test_warmup_builds_cover_and_thumbnail(manager, monkeypatch, tmp_path):
    """下载完成的预热：封面落盘 + 缩略图生成，素材库首屏直接命中缓存。"""
    import asyncio

    import paths
    from api.services import thumbnails

    _thumb_root(tmp_path, monkeypatch)
    jpeg = _real_jpeg()
    _install_httpx(
        monkeypatch,
        response=SimpleNamespace(
            content=jpeg, headers={"content-type": "image/jpeg"}, raise_for_status=lambda: None
        ),
    )
    add_job(manager, thumbnail="https://cdn.example/a.jpg")

    manager.schedule_cover_warmup("dl_1")
    assert len(manager._warm_tasks) == 1
    await asyncio.gather(*manager._warm_tasks)

    cover = link_download.DOWNLOAD_DIR / "movie.cover.jpg"
    assert cover.read_bytes() == jpeg
    thumb = thumbnails.get_thumbnail(cover)
    assert thumb is not None and thumb.stat().st_size < cover.stat().st_size
    assert manager._warm_tasks == set()
    assert paths.RUNTIME_DIR.is_dir()


@pytest.mark.asyncio
async def test_warmup_without_cover_stays_silent(manager, monkeypatch):
    _install_httpx(monkeypatch, error=httpx.ConnectError)
    monkeypatch.setattr(link_download, "ffmpeg_path", lambda: None)
    add_job(manager, thumbnail="https://cdn.example/a.jpg")

    await manager._warm_cover("dl_1")

    assert not (link_download.DOWNLOAD_DIR / "movie.cover.jpg").exists()
