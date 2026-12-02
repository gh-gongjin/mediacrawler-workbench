# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""媒体文件响应的缓存行为：封面可复用，刷新不再重下；视频 Range 不受影响。"""

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import data as data_router


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    app = FastAPI()
    app.include_router(data_router.router, prefix="/api")
    media_dir = tmp_path / "dy" / "media" / "n1"
    media_dir.mkdir(parents=True)
    (media_dir / "cover.jpeg").write_bytes(b"\xff\xd8cover")
    (media_dir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    yield TestClient(app), media_dir
    data_router._invalidate_caches()


def test_cover_response_is_cacheable(client):
    http, _media_dir = client

    response = http.get("/api/data/media/dy/media/n1/cover.jpeg")

    assert response.status_code == 200
    assert response.content == b"\xff\xd8cover"
    assert response.headers["cache-control"] == "private, max-age=300"
    assert response.headers["etag"].startswith('"')
    assert response.headers["last-modified"]


def test_cover_revalidation_returns_304_for_etag(client):
    http, _media_dir = client
    first = http.get("/api/data/media/dy/media/n1/cover.jpeg")

    second = http.get(
        "/api/data/media/dy/media/n1/cover.jpeg",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert second.status_code == 304
    assert second.content == b""
    assert second.headers["etag"] == first.headers["etag"]
    assert second.headers["cache-control"] == "private, max-age=300"


def test_cover_revalidation_returns_304_for_last_modified(client):
    http, _media_dir = client
    first = http.get("/api/data/media/dy/media/n1/cover.jpeg")

    second = http.get(
        "/api/data/media/dy/media/n1/cover.jpeg",
        headers={"If-Modified-Since": first.headers["last-modified"]},
    )

    assert second.status_code == 304


def test_cover_changed_content_gets_new_etag(client):
    http, media_dir = client
    first = http.get("/api/data/media/dy/media/n1/cover.jpeg")
    cover = media_dir / "cover.jpeg"
    cover.write_bytes(b"\xff\xd8new-cover")
    before = os.stat(cover)
    os.utime(cover, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))

    stale = http.get(
        "/api/data/media/dy/media/n1/cover.jpeg",
        headers={"If-None-Match": first.headers["etag"]},
    )
    assert stale.status_code == 200
    assert stale.content == b"\xff\xd8new-cover"
    assert stale.headers["etag"] != first.headers["etag"]


def test_video_range_requests_keep_206_and_skip_image_cache(client):
    http, _media_dir = client

    response = http.get(
        "/api/data/media/dy/media/n1/video.mp4",
        headers={"Range": "bytes=0-3"},
    )

    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 0-3/12"
    assert response.headers["etag"]
    assert "cache-control" not in response.headers
