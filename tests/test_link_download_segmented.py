# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直链多连接分段下载：并发落盘、位点续传与降级单流。

测试全部打本机 ``tests/media_server.py``（真实 socket + httpx），不访问外网。
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from api.services import link_download as ld
from tests.media_server import start_server

PAYLOAD = bytes(range(256)) * 2048  # 512KB，字节值可校验拼接位置


@pytest.fixture(scope="module")
def server():
    srv, _thread = start_server()
    yield srv


@pytest.fixture(autouse=True)
def _clear_requests(server):
    server.reset()


@pytest.fixture
def manager(tmp_path, monkeypatch):
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(ld, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(ld, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(ld, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(ld, "resolve_proxy", lambda *args, **kwargs: "")
    monkeypatch.setattr(ld, "_direct_connections", lambda: 4)
    monkeypatch.setattr(ld, "_SEGMENT_MIN_BYTES", 512)
    current = ld.LinkDownloadManager()
    # 封面预热会在下载结束后调 ffprobe/ffmpeg；本机 pytest 下该子进程创建会挂住
    # 事件循环退出（HEAD 上同样复现，与下载无关），这里只关掉这个旁路。
    monkeypatch.setattr(current, "schedule_cover_warmup", lambda job_id: None)
    monkeypatch.setattr(ld, "link_download_manager", current)
    return current


def _make_job(manager, base: Path, media_url: str) -> str:
    job_id = "dl_segmented"
    manager._jobs[job_id] = {
        "id": job_id,
        "title": "分段视频",
        "filename": "",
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
        "created_at": "2026-11-21T10:00:00",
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


def test_range_span_parses_rfc_content_range():
    assert ld._range_span("bytes 0-127/512") == (0, 127, 512)
    assert ld._range_span("bytes 100-999/1000") == (100, 999, 1000)
    assert ld._range_span("bytes 0-0/*") is None
    assert ld._range_span("items 0-1/2") is None
    assert ld._range_span("bytes 5-4/10") is None


def test_segment_plan_splits_and_caps_chunks():
    spans = ld._segment_plan(9 * 1024 * 1024, 4)
    assert spans[0][0] == 0
    assert spans[-1][1] == 9 * 1024 * 1024 - 1
    assert all(spans[i][1] + 1 == spans[i + 1][0] for i in range(len(spans) - 1))
    # 再大的文件也不会切出超过上限的分片
    assert len(ld._segment_plan(8 * 1024 * 1024 * 1024, 8)) <= ld._SEGMENT_MAX_CHUNKS


def test_segment_record_must_match_total_and_etag(tmp_path):
    part = tmp_path / "movie.part"
    spans = ld._segment_plan(4096, 4)
    record = ld._new_segment_record(4096, spans, '"v1"')

    assert ld._record_matches(record, 4096, '"v1"')
    assert not ld._record_matches(record, 4096, '"v2"')
    assert not ld._record_matches(record, 8192, '"v1"')

    record["positions"] = record["positions"][:-1]
    assert ld._record_spans(record) is None


def test_segmented_download_uses_parallel_closed_ranges(manager, server, tmp_path):
    server.set_content("seg.mp4", PAYLOAD)
    base = tmp_path / "downloads" / "seg"
    url = server.url("/ok/seg.mp4?segdelay=0.08")
    job_id = _make_job(manager, base, url)

    asyncio.run(manager._run(job_id))

    job = manager._jobs[job_id]
    final = Path(str(base) + ".mp4")
    assert job["status"] == "completed", job.get("error")
    assert final.read_bytes() == PAYLOAD
    assert server.max_active >= 2, "分段下载没有并发连接"
    assert not Path(str(base) + ".part").exists()
    assert not ld._segment_record_path(base.with_name("seg.part")).exists()

    ranges = [item.headers.get("range", "") for item in server.requests]
    closed = [value for value in ranges if re.fullmatch(r"bytes=\d+-[1-9]\d*", value)]
    assert closed, "没有发出闭合区间的 Range 请求"


def test_segmented_resume_only_fetches_missing_ranges(manager, server, tmp_path):
    server.set_content("resume.mp4", PAYLOAD)
    base = tmp_path / "downloads" / "resume"
    part = Path(str(base) + ".part")
    total = len(PAYLOAD)
    spans = ld._segment_plan(total, 4)
    record = ld._new_segment_record(total, spans, "")

    # 造一个「第一片已下了一半」的续传现场：文件预分配到总长，位点表只记进度
    half = (spans[0][1] - spans[0][0] + 1) // 2
    record["positions"][0] = spans[0][0] + half
    with open(part, "wb") as handle:
        handle.truncate(total)
        handle.seek(0)
        handle.write(PAYLOAD[:half])
    ld._save_segment_record(part, record)

    job_id = _make_job(manager, base, server.url("/ok/resume.mp4"))
    job = manager._jobs[job_id]
    asyncio.run(manager._stream_direct(job, job["request"]))

    final = Path(str(base) + ".mp4")
    assert final.read_bytes() == PAYLOAD
    requests = [item.headers.get("range", "") for item in server.requests]
    # 只允许一个 0-0 探测请求；正文区间都必须从已写位置之后开始
    assert requests[0] == "bytes=0-0"
    body_ranges = [value for value in requests[1:] if value]
    assert body_ranges
    assert all(value != "bytes=0-" for value in body_ranges)
    assert f"bytes=0-{spans[0][1]}" not in body_ranges
    assert not ld._segment_record_path(part).exists()


def test_segmented_pause_keeps_record_then_resumes(manager, server, tmp_path):
    server.set_content("pause.mp4", PAYLOAD)
    base = tmp_path / "downloads" / "pause"
    part = Path(str(base) + ".part")
    job_id = _make_job(manager, base, server.url("/ok/pause.mp4?segdelay=0.02"))
    job = manager._jobs[job_id]

    job["_pause"] = True

    async def paused_run():
        with pytest.raises(ld.DownloadPaused):
            await manager._stream_direct(job, job["request"])

    asyncio.run(paused_run())
    assert part.is_file()
    assert part.stat().st_size == len(PAYLOAD), "分段文件必须预分配到总长"
    record = ld._load_segment_record(part)
    assert record is not None
    # 一次字节都没下，位点表仍停在各自分片的起点
    spans = ld._record_spans(record)
    assert spans is not None
    assert record["positions"] == [start for start, _ in spans]

    job.pop("_pause")
    asyncio.run(manager._stream_direct(job, job["request"]))

    final = Path(str(base) + ".mp4")
    assert final.read_bytes() == PAYLOAD
    assert not ld._segment_record_path(part).exists()


def test_segmented_falls_back_when_server_ignores_range(manager, server, tmp_path):
    server.set_content("plain.mp4", PAYLOAD)
    base = tmp_path / "downloads" / "plain"
    job_id = _make_job(manager, base, server.url("/no-range/plain.mp4"))

    asyncio.run(manager._run(job_id))

    job = manager._jobs[job_id]
    final = Path(str(base) + ".mp4")
    assert job["status"] == "completed", job.get("error")
    assert final.read_bytes() == PAYLOAD
    assert not ld._segment_record_path(Path(str(base) + ".part")).exists()
