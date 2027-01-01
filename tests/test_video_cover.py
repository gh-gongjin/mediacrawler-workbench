# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""封面兜底：纯黑封面识别 + 本地视频抽帧接口。"""

from pathlib import Path

from PIL import Image
from fastapi.testclient import TestClient

from api.main import app
from api.routers import data as data_router
from api.services import video_cover


def _solid(path: Path, color: int) -> Path:
    image = Image.new("RGB", (160, 90), (color, color, color))
    image.save(path, format="JPEG", quality=80)
    return path


def test_is_blank_cover_detects_pure_black(tmp_path):
    black = _solid(tmp_path / "black.jpg", 0)

    assert video_cover.is_blank_cover(black) is True


def test_is_blank_cover_accepts_normal_frame(tmp_path):
    picture = _solid(tmp_path / "picture.jpg", 180)

    assert video_cover.is_blank_cover(picture) is False


def test_is_blank_cover_treats_missing_or_broken_as_visible(tmp_path):
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image")

    assert video_cover.is_blank_cover(tmp_path / "missing.jpg") is False
    assert video_cover.is_blank_cover(broken) is False


def test_video_frame_cover_returns_none_without_ffmpeg(tmp_path, monkeypatch):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"")
    monkeypatch.setattr(video_cover, "ffmpeg_path", lambda: "")

    assert video_cover.video_frame_cover(video) is None


def test_video_cover_endpoint_serves_generated_frame(tmp_path, monkeypatch):
    frame = _solid(tmp_path / "frame.jpg", 120)
    video = tmp_path / "dy" / "media" / "42" / "video.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"")

    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    monkeypatch.setattr(
        data_router,
        "_local_media_index",
        lambda: {("dy", "42"): {"video": {"path": "dy/media/42/video.mp4"}}},
    )
    monkeypatch.setattr(video_cover, "video_frame_cover", lambda source: frame)

    response = TestClient(app).get("/api/data/video-cover/dy/42")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content


def test_video_cover_endpoint_404_without_local_video(tmp_path, monkeypatch):
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    monkeypatch.setattr(data_router, "_local_media_index", lambda: {})

    response = TestClient(app).get("/api/data/video-cover/dy/404")

    assert response.status_code == 404


def test_is_blank_cover_skips_decode_for_large_compressed_file(tmp_path, monkeypatch):
    large = tmp_path / "large.jpg"
    large.write_bytes(b"\xff\xd8" + b"\x00" * (video_cover.BLANK_MAX_BYTES + 1024))
    called = False

    def fail_if_called(source):
        nonlocal called
        called = True
        return True

    monkeypatch.setattr(video_cover, "analyse_blank", fail_if_called)

    assert video_cover.is_blank_cover(large) is False
    assert called is False
