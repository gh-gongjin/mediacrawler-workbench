# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""素材规格索引：下载落盘只排队、不阻塞；列表只读索引。"""

import threading
import time

from api.services import media_specs


def _reset(tmp_path, monkeypatch):
    """把模块级缓存/队列恢复成干净状态，索引落到临时目录。"""
    monkeypatch.setattr(media_specs, "_index_path", lambda: tmp_path / "media_specs.json")
    monkeypatch.setattr(media_specs, "_cache", None)
    monkeypatch.setattr(media_specs, "_pending", set())
    monkeypatch.setattr(media_specs, "_dirty", False)
    monkeypatch.setattr(media_specs, "_last_flush", 0.0)
    monkeypatch.setattr(media_specs, "_queue", __import__("queue").Queue())
    monkeypatch.setattr(media_specs, "_worker_started", False)


def test_schedule_does_not_block_on_probe(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")
    started = threading.Event()

    def slow_probe(path):
        started.set()
        time.sleep(1.2)
        return {"duration": 60, "width": 1080, "height": 1920}

    monkeypatch.setattr(media_specs, "probe_file", slow_probe)

    began = time.monotonic()
    media_specs.schedule(video)
    elapsed = time.monotonic() - began
    # 下载主流程只做入队，绝不等 ffprobe
    assert elapsed < 0.3
    assert started.wait(0.5) is True
    # 探测还没完成时列表拿到的是空规格，而不是被阻塞
    assert media_specs.spec_for(video) == {}


def test_put_is_visible_immediately_and_persists(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    video = tmp_path / "b.mp4"
    video.write_bytes(b"x")
    media_specs.put(
        video,
        {"duration": 12.5, "width": 720, "height": 1280, "fps": 30, "has_audio": True},
    )
    info = media_specs.spec_for(video)
    assert info["duration"] == 12.5
    assert info["width"] == 720
    assert info["height"] == 1280
    assert info["fps"] == 30
    assert info["has_audio"] is True

    media_specs._flush(force=True)
    # 后台线程可能已经领走脏标记正在写盘，这里等一下落地
    index_file = tmp_path / "media_specs.json"
    deadline = time.monotonic() + 3
    while not index_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert index_file.is_file()


def test_schedule_skips_images_and_missing_files(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"x")
    media_specs.schedule(image)
    media_specs.schedule(tmp_path / "gone.mp4")
    assert media_specs.spec_for(image) == {}


def test_downloader_schedules_after_save(tmp_path, monkeypatch):
    """下载器落盘后只是把文件排进索引，不直接探测。"""
    from media_downloader import downloader

    scheduled = []
    monkeypatch.setattr(media_specs, "schedule", lambda path: scheduled.append(path))
    video = tmp_path / "c.mp4"
    video.write_bytes(b"x")
    downloader._index_specs(video)
    assert scheduled == [video]
    downloader._index_specs(None)
    assert scheduled == [video]
