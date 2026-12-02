# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""封面本地缓存：端点命中/404/按需抓取接线，以及缓存 URL 与落盘判定。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import cover_cache


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def temp_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")
    return home / "data"


def test_cache_url_wraps_remote_as_local_endpoint():
    url = cover_cache.cache_url("dy", "7699", "https://p9-pc-sign.douyinpic.com/a.jpg?x=1")
    assert url.startswith("/api/data/cover-cache/dy/7699?u=")
    assert "douyinpic.com" in url

    # 本地端点 / 非 http 不带抓取参数
    assert cover_cache.cache_url("dy", "7699", "") == "/api/data/cover-cache/dy/7699"
    assert cover_cache.cache_url("dy", "7699", "/api/data/media/x.jpg") == (
        "/api/data/cover-cache/dy/7699"
    )


def test_existing_hits_written_cache(temp_home):
    assert cover_cache.existing("dy", "7699") is None

    cover_dir = temp_home / "covers" / "dy"
    cover_dir.mkdir(parents=True)
    (cover_dir / "7699.cover.jpg").write_bytes(b"fake-jpeg")

    hit = cover_cache.existing("dy", "7699")
    assert hit is not None
    assert hit.name == "7699.cover.jpg"


@pytest.mark.asyncio
async def test_fetch_rejects_non_http_and_non_image(temp_home):
    assert await cover_cache.fetch("dy", "1", "ftp://example.com/a.jpg") is None
    assert await cover_cache.fetch("dy", "1", "") is None


def test_endpoint_404_without_cache(client, temp_home):
    response = client.get("/api/data/cover-cache/dy/7699")
    assert response.status_code == 404


def test_endpoint_serves_cached_file(client, temp_home):
    cover_dir = temp_home / "covers" / "dy"
    cover_dir.mkdir(parents=True)
    (cover_dir / "7699.cover.jpg").write_bytes(b"fake-jpeg")

    response = client.get("/api/data/cover-cache/dy/7699")
    assert response.status_code == 200
    assert response.content == b"fake-jpeg"
    assert response.headers["content-type"].startswith("image/jpeg")


async def _stub_fetch(platform: str, note_id: str, remote_url: str):
    cover_dir = paths.DATA_DIR / "covers" / platform
    cover_dir.mkdir(parents=True, exist_ok=True)
    target = cover_dir / f"{note_id}.cover.jpg"
    target.write_bytes(b"fetched-jpeg")
    return target


def test_endpoint_fetches_via_u_param(client, temp_home, monkeypatch):
    monkeypatch.setattr(cover_cache, "fetch", _stub_fetch)

    response = client.get(
        "/api/data/cover-cache/dy/888",
        params={"u": "https://cdn.example.com/888.jpg"},
    )
    assert response.status_code == 200
    assert response.content == b"fetched-jpeg"
    # 抓过一次后落到本地目录
    assert (temp_home / "covers" / "dy" / "888.cover.jpg").exists()
