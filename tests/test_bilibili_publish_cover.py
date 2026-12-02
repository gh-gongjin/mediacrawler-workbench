# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""B站投稿封面：素材自带封面优先、无封面抽帧、失败只降级成警示。"""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path

import httpx
import pytest

from api.services.publish.base import PublishError
from api.services.publish.channels import bilibili_studio as bili
from api.services.publish.channels.base import UploadRequest


def _request(tmp_path: Path) -> UploadRequest:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake-video")
    return UploadRequest(
        platform="bilibili",
        channel="bili_studio",
        work_id="w1",
        file_path=str(video),
        title="演示标题",
    )


def test_draft_payload_uses_cover_url(tmp_path):
    payload = bili.draft_payload("f", "123", _request(tmp_path), {}, "https://archive.biliimg.com/a.jpg")
    assert payload["cover"] == "https://archive.biliimg.com/a.jpg"


def test_archive_payload_prefers_uploaded_cover(tmp_path):
    request = _request(tmp_path)
    request.platform_fields = {"cover": "https://old.example/x.jpg"}
    payload = bili.archive_payload("f", request, {}, "https://archive.biliimg.com/a.jpg")
    assert payload["cover"] == "https://archive.biliimg.com/a.jpg"

    plain = bili.archive_payload("f", request, {}, "")
    assert plain["cover"] == "https://old.example/x.jpg"


def test_cover_payload_is_data_url(tmp_path):
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"\xff\xd8fake-jpeg")
    text = bili.cover_payload(image)
    assert text.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(text.split(",", 1)[1]) == b"\xff\xd8fake-jpeg"


def test_upload_cover_posts_data_url_and_reads_url(tmp_path, monkeypatch):
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"\xff\xd8fake-jpeg")
    seen = {}

    def fake_post(url, **kwargs):
        seen.update(kwargs)
        return httpx.Response(200, json={"code": 0, "data": {"url": "https://archive.biliimg.com/ok.jpg"}})

    monkeypatch.setattr(bili.httpx, "post", fake_post)
    url = bili.upload_cover(image, {"bili_jct": "jct"})

    assert url == "https://archive.biliimg.com/ok.jpg"
    assert seen["data"]["csrf"] == "jct"
    assert seen["data"]["cover"].startswith("data:image/jpeg;base64,")


def test_upload_cover_raises_when_url_missing(tmp_path, monkeypatch):
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"\xff\xd8fake-jpeg")
    monkeypatch.setattr(
        bili.httpx, "post", lambda url, **kw: httpx.Response(200, json={"code": 0, "data": {}})
    )
    with pytest.raises(PublishError):
        bili.upload_cover(image, {})


def test_attach_cover_warns_when_generation_fails(tmp_path, monkeypatch):
    request = _request(tmp_path)

    def boom(video_path):
        raise PublishError("缺少音视频处理组件，无法生成封面", "本机没找到 ffmpeg")

    monkeypatch.setattr(bili, "prepare_cover", boom)
    assert bili.attach_cover(request, {}) == ""
    assert len(request.warnings) == 1
    assert "封面没有设置成功" in request.warnings[0]


def test_attach_cover_warns_when_upload_fails(tmp_path, monkeypatch):
    request = _request(tmp_path)
    out_dir = Path(tempfile.mkdtemp(prefix="bili-cover-test-"))
    image = out_dir / "cover.jpg"
    image.write_bytes(b"\xff\xd8x")

    monkeypatch.setattr(bili, "prepare_cover", lambda video_path: image)

    def boom(path, data):
        raise PublishError("B站封面上传接口不可达", "ConnectError")

    monkeypatch.setattr(bili, "upload_cover", boom)
    assert bili.attach_cover(request, {}) == ""
    assert "封面没有设置成功" in request.warnings[0]
    assert not out_dir.exists()


def test_attach_cover_cleans_temp_dir_on_success(tmp_path, monkeypatch):
    request = _request(tmp_path)
    out_dir = Path(tempfile.mkdtemp(prefix="bili-cover-test-"))
    image = out_dir / "cover.jpg"
    image.write_bytes(b"\xff\xd8x")
    monkeypatch.setattr(bili, "prepare_cover", lambda video_path: image)
    monkeypatch.setattr(bili, "upload_cover", lambda path, data: "https://archive.biliimg.com/ok.jpg")

    assert bili.attach_cover(request, {}) == "https://archive.biliimg.com/ok.jpg"
    assert request.warnings == []
    assert not out_dir.exists()


def test_prepare_cover_requires_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(bili, "ffmpeg_path", lambda: None)
    with pytest.raises(PublishError):
        bili.prepare_cover(tmp_path / "video.mp4")
