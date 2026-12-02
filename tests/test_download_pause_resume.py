# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载暂停/继续：半成品要留住，继续时接着下，腾讯分片可以复用。"""

import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from api.services import link_download


class _RangeHandler(BaseHTTPRequestHandler):
    """支持 Range 的本地媒体源，顺带记下每次请求的头。"""

    payload = b""
    chunk_delay = 0.01
    requests: list = []

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 的命名要求
        range_header = self.headers.get("Range") or ""
        type(self).requests.append(dict(self.headers))
        start = 0
        if range_header.startswith("bytes="):
            start = int(range_header.split("=")[1].split("-")[0])
        body = type(self).payload[start:]
        self.send_response(206 if start else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", '"v1"')
        if start:
            self.send_header(
                "Content-Range",
                f"bytes {start}-{len(type(self).payload) - 1}/{len(type(self).payload)}",
            )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        for index in range(0, len(body), 64 * 1024):
            self.wfile.write(body[index : index + 64 * 1024])
            self.wfile.flush()
            time.sleep(type(self).chunk_delay)

    def log_message(self, *args):  # noqa: ANN002 - 静音默认日志
        pass


@pytest.fixture
def media_server():
    _RangeHandler.payload = bytes(range(256)) * 8192  # 2MB
    _RangeHandler.chunk_delay = 0.012
    _RangeHandler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    try:
        yield f"http://{host}:{port}/movie.mp4"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def manager(tmp_path, monkeypatch):
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(link_download, "resolve_proxy", lambda *args, **kwargs: "")
    current = link_download.LinkDownloadManager()
    monkeypatch.setattr(link_download, "link_download_manager", current)
    return current


def _make_job(manager, base: Path, media_url: str) -> str:
    job_id = "dl_pause"
    manager._jobs[job_id] = {
        "id": job_id,
        "title": "测试视频",
        "filename": "movie.mp4",
        "path": "",
        "quality": "",
        "source": "test",
        "entry": "web",
        "status": "downloading",
        "size": None,
        "downloaded": 0,
        "progress": 0,
        "error": None,
        "url": media_url,
        "thumbnail": "",
        "created_at": "2026-10-29T10:00:00",
        "finished_at": None,
        "request": {
            "mode": "direct",
            "media_url": media_url,
            "page_url": media_url,
            "headers": {},
            "quality": "",
        },
        "_base": str(base),
    }
    return job_id


def test_pause_keeps_partial_file(manager, media_server, tmp_path):
    base = tmp_path / "downloads" / "movie"
    job_id = _make_job(manager, base, media_server)

    async def scenario():
        task = asyncio.create_task(manager._run(job_id))
        await asyncio.sleep(0.35)
        await manager.pause(job_id)
        await task
        return manager._jobs[job_id]

    job = asyncio.run(scenario())
    part = Path(str(base) + ".part")
    assert job["status"] == "paused"
    assert job["error"] is None
    assert part.is_file()
    assert 0 < part.stat().st_size < len(_RangeHandler.payload)
    assert not Path(str(base) + ".mp4").exists()


def test_resume_continues_from_partial(manager, media_server, tmp_path):
    base = tmp_path / "downloads" / "movie"
    job_id = _make_job(manager, base, media_server)

    async def scenario():
        task = asyncio.create_task(manager._run(job_id))
        await asyncio.sleep(0.35)
        await manager.pause(job_id)
        await task
        paused_size = Path(str(base) + ".part").stat().st_size
        # 首轮会先发一次 bytes=0-0 的探测请求（判断能否分段），这里只看续传后的请求
        _RangeHandler.requests = []
        await manager.resume(job_id)
        resumed = manager._tasks.get(job_id)
        assert resumed is not None
        await resumed
        return paused_size, manager._jobs[job_id]

    paused_size, job = asyncio.run(scenario())
    final = Path(str(base) + ".mp4")
    assert job["status"] == "completed"
    assert final.is_file()
    assert final.read_bytes() == _RangeHandler.payload
    # 续传时必须带 Range 头，且从暂停处的字节接着下
    ranged = [item for item in _RangeHandler.requests if item.get("Range")]
    assert ranged, "继续下载没有发出 Range 请求"
    assert ranged[0]["Range"] == f"bytes={paused_size}-"


def test_cancel_removes_partial_file(manager, media_server, tmp_path):
    base = tmp_path / "downloads" / "movie"
    job_id = _make_job(manager, base, media_server)

    async def scenario():
        task = asyncio.create_task(manager._run(job_id))
        await asyncio.sleep(0.35)
        await manager.cancel(job_id)
        await task
        return manager._jobs[job_id]

    job = asyncio.run(scenario())
    assert job["status"] == "canceled"
    assert not Path(str(base) + ".part").exists()


def test_pause_then_cancel_clears_paused_job(manager, tmp_path):
    base = tmp_path / "downloads" / "movie"
    base.parent.mkdir(parents=True, exist_ok=True)
    job_id = _make_job(manager, base, "http://127.0.0.1:1/movie.mp4")
    manager._jobs[job_id]["status"] = "paused"
    Path(str(base) + ".part").write_bytes(b"x" * 100)

    result = asyncio.run(manager.cancel(job_id))

    assert result.status == "canceled"
    assert not Path(str(base) + ".part").exists()


def test_resume_rejects_job_that_is_not_paused(manager, tmp_path):
    base = tmp_path / "downloads" / "movie"
    job_id = _make_job(manager, base, "http://127.0.0.1:1/movie.mp4")

    with pytest.raises(link_download.LinkDownloadError) as excinfo:
        asyncio.run(manager.resume(job_id))

    assert excinfo.value.status_code == 409


def test_range_total_reads_whole_file_size():
    assert link_download._range_total("bytes 100-999/1000") == 1000
    assert link_download._range_total("bytes 0-0/*") == 0
    assert link_download._range_total("") == 0


def test_qq_segment_file_ok_accepts_ts_and_fmp4(tmp_path):
    ts = tmp_path / "00000.ts"
    ts.write_bytes(b"\x47" + b"\x00" * 2000)
    assert link_download._qq_segment_file_ok(ts)

    fmp4 = tmp_path / "00001.ts"
    fmp4.write_bytes(b"\x00\x00\x00\x20ftyp" + b"\x00" * 2000)
    assert link_download._qq_segment_file_ok(fmp4)

    tiny = tmp_path / "00002.ts"
    tiny.write_bytes(b"\x47" * 10)
    assert not link_download._qq_segment_file_ok(tiny)

    error_page = tmp_path / "00003.ts"
    error_page.write_bytes(b"<html>error</html>" + b"\x00" * 2000)
    assert not link_download._qq_segment_file_ok(error_page)


def _qq_manager(manager, tmp_path, playlist, monkeypatch, signature=None):
    base = tmp_path / "downloads" / "movie"
    workdir = Path(str(base) + ".segments")
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "00000.ts").write_bytes(b"\x47" + b"\x00" * 2000)

    async def fake_playlist(page_url):
        return {
            "playlist": playlist,
            "base_url": "http://cdn.example.com",
            "height": 1080,
            "duration": 100,
            "quality": "1080P",
            "size": 4096,
            "page_url": page_url,
            "mirrors": [],
        }

    state = {"existing": None}

    async def fake_fetch(job, target, segments, info):
        state["existing"] = (target / "00000.ts").is_file()

    def fake_concat(target, count):
        return target / "concat.ts"

    async def fake_write(job, source):
        job["_output"] = str(Path(str(job["_base"]) + ".mp4"))

    monkeypatch.setattr(manager, "_qq_playlist", fake_playlist)
    monkeypatch.setattr(manager, "_fetch_qq_segments", fake_fetch)
    monkeypatch.setattr(link_download, "_qq_concat", fake_concat)
    monkeypatch.setattr(manager, "_write_qq_media", fake_write)
    request = {"mode": "qqplayer", "page_url": "https://v.qq.com/x"}
    if signature:
        request["qq_signature"] = signature
    job = {
        "id": "dl_qq",
        "title": "腾讯视频",
        "filename": "movie.mp4",
        "status": "downloading",
        "size": 4096,
        "downloaded": 0,
        "progress": 0,
        "error": None,
        "request": request,
        "_base": str(base),
    }
    manager._jobs["dl_qq"] = job
    return job, state


def test_qq_reuses_segments_when_playlist_unchanged(manager, tmp_path, monkeypatch):
    job, state = _qq_manager(manager, tmp_path, "1.ts\n2.ts", monkeypatch)
    asyncio.run(manager._download_qqplayer(job, job["request"]))
    signature = job["request"]["qq_signature"]
    assert signature

    job, state = _qq_manager(
        manager, tmp_path, "1.ts\n2.ts", monkeypatch, signature=signature
    )
    asyncio.run(manager._download_qqplayer(job, job["request"]))

    assert state["existing"] is True, "分片清单没变，却把已下好的分片删了"


def test_qq_drops_segments_when_playlist_changed(manager, tmp_path, monkeypatch):
    job, state = _qq_manager(manager, tmp_path, "1.ts\n2.ts", monkeypatch)
    asyncio.run(manager._download_qqplayer(job, job["request"]))
    first_signature = job["request"]["qq_signature"]

    job, state = _qq_manager(
        manager, tmp_path, "3.ts\n4.ts", monkeypatch, signature=first_signature
    )
    asyncio.run(manager._download_qqplayer(job, job["request"]))

    assert state["existing"] is False, "清单变了还在复用旧分片"


def test_qq_keeps_segments_when_paused(manager, tmp_path, monkeypatch):
    job, state = _qq_manager(manager, tmp_path, "1.ts\n2.ts", monkeypatch)
    asyncio.run(manager._download_qqplayer(job, job["request"]))
    signature = job["request"]["qq_signature"]

    job, state = _qq_manager(
        manager, tmp_path, "1.ts\n2.ts", monkeypatch, signature=signature
    )
    job["_pause"] = True

    async def scenario():
        with pytest.raises(link_download.DownloadPaused):
            await manager._download_qqplayer(job, job["request"])

    asyncio.run(scenario())
    workdir = Path(str(job["_base"]) + ".segments")
    assert workdir.is_dir(), "暂停后分片目录被清掉了，继续时得从头下"
    assert (workdir / "00000.ts").is_file()
