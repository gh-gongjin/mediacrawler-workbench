# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布：作品本体视频流，发布前的本地播放预览，以及烧录成片并入发布列表。"""

from __future__ import annotations

import base64
import os

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.routers import library as library_router
from api.services import subtitle_burn
from api.services.publish import works


@pytest.fixture
def client():
    return TestClient(app)


def _material(path: str) -> dict:
    return {"id": "web:1", "type": "video", "title": "播放预览", "local_path": path}


def _video_home(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "clip.mp4").write_bytes(b"0123456789")
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")
    monkeypatch.setattr(
        library_router, "collect_materials", lambda: [_material("data/clip.mp4")]
    )


def test_work_file_supports_range(client, tmp_path, monkeypatch):
    _video_home(tmp_path, monkeypatch)

    response = client.get(
        "/api/publish/works/file", params={"ref": "web:1"}, headers={"Range": "bytes=2-5"}
    )

    assert response.status_code == 206
    assert response.content == b"2345"
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.headers["accept-ranges"] == "bytes"


def test_work_file_without_range_returns_full_body(client, tmp_path, monkeypatch):
    _video_home(tmp_path, monkeypatch)

    response = client.get("/api/publish/works/file", params={"ref": "web:1"})

    assert response.status_code == 200
    assert response.content == b"0123456789"
    assert response.headers["content-type"].startswith("video/mp4")


def test_work_file_unknown_ref_returns_404(client, monkeypatch):
    monkeypatch.setattr(library_router, "collect_materials", lambda: [])

    response = client.get("/api/publish/works/file", params={"ref": "missing:1"})

    assert response.status_code == 404


def _burn_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    burn = home / "data" / "youtube" / "media" / "abc" / "burn"
    burn.mkdir(parents=True)
    (burn / "video.zh-en.mp4").write_bytes(b"burned")
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")
    return home


def test_burn_work_file_streams_burned_video(client, tmp_path, monkeypatch):
    _burn_home(tmp_path, monkeypatch)
    ref = works._burn_work_id("data/youtube/media/abc/burn/video.zh-en.mp4")

    response = client.get("/api/publish/works/file", params={"ref": ref})

    assert response.status_code == 200
    assert response.content == b"burned"


def test_burn_work_id_roundtrip_and_rejects_outside_burn():
    rel = "data/youtube/media/abc/burn/video.zh-en.mp4"
    ref = works._burn_work_id(rel)
    assert ref.startswith("bo_")
    assert works._burn_rel_from_id(ref) == rel

    raw = base64.urlsafe_b64encode(b"data/youtube/media/abc/video.mp4").decode().rstrip("=")
    assert works._burn_rel_from_id("bo_" + raw) is None
    raw = base64.urlsafe_b64encode(b"data/../etc/burn/x.mp4").decode().rstrip("=")
    assert works._burn_rel_from_id("bo_" + raw) is None
    assert works._burn_rel_from_id("bo_not-base64!!") is None


def test_burn_title_resolves_old_and_new_source_ref_forms(tmp_path, monkeypatch):
    home = _burn_home(tmp_path, monkeypatch)
    (home / "data" / "youtube" / "media" / "abc" / "video.mp4").write_bytes(b"src")
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {
                "id": "social:yt:abc",
                "type": "video",
                "title": "汜水之战",
                "local_path": "data/youtube/media/abc/video.mp4",
            }
        ],
    )
    monkeypatch.setattr(works, "_highlight_work_pairs", lambda: [])
    monkeypatch.setattr(works, "_published_work_counts", lambda: {})
    base = {
        "path": "youtube/media/abc/burn/video.zh-en.mp4",
        "title": "abc",
        "langs": ["zh", "en"],
        "filename": "video.zh-en.mp4",
        "bytes": 6,
        "created_at": "2026-11-23T16:00:00",
    }
    # 旧任务 source_ref 相对 DATA_DIR（youtube/…），新任务已带 data/ 前缀
    monkeypatch.setattr(
        subtitle_burn.subtitle_burn_manager,
        "completed_outputs",
        lambda: [
            {**base, "source_ref": "youtube/media/abc/video.mp4"},
            {**base, "source_ref": "data/youtube/media/abc/video.mp4"},
        ],
    )

    result = works.list_works(limit=10)

    burn_titles = [item["title"] for item in result["items"] if item["id"].startswith("bo_")]
    assert burn_titles == ["汜水之战 · 中英双语", "汜水之战 · 中英双语"]


def test_list_works_puts_burn_outputs_first(tmp_path, monkeypatch):
    _burn_home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {
                "id": "social:yt:abc",
                "type": "video",
                "title": "汜水之战",
                "local_path": "data/youtube/media/abc/video.mp4",
                "cover": "https://img.youtube.com/vi/abc/hqdefault.jpg",
            }
        ],
    )
    (tmp_path / "home" / "data" / "youtube" / "media" / "abc" / "video.mp4").write_bytes(b"src")
    monkeypatch.setattr(works, "_highlight_work_pairs", lambda: [])
    monkeypatch.setattr(works, "_published_work_counts", lambda: {})
    monkeypatch.setattr(
        subtitle_burn.subtitle_burn_manager,
        "completed_outputs",
        lambda: [
            {
                "path": "youtube/media/abc/burn/video.zh-en.mp4",
                "source_ref": "youtube/media/abc/video.mp4",
                "title": "abc",
                "langs": ["zh", "en"],
                "filename": "video.zh-en.mp4",
                "bytes": 6,
                "created_at": "2026-11-23T16:00:00",
            }
        ],
    )

    result = works.list_works(limit=10)

    first = result["items"][0]
    assert first["id"].startswith("bo_")
    assert first["title"] == "汜水之战 · 中英双语"
    assert first["path"] == "data/youtube/media/abc/burn/video.zh-en.mp4"
    assert first["has_subtitle"] is False
    # 封面沿用源素材，成片不另抽首帧
    assert first["cover"] == "https://img.youtube.com/vi/abc/hqdefault.jpg"


def test_list_works_merges_highlight_burn_and_material_by_time(tmp_path, monkeypatch):
    """新的素材比旧的烧录成片晚，就应该排在前面；不能再按来源整块置顶。"""
    home = _burn_home(tmp_path, monkeypatch)
    source = home / "data" / "youtube" / "media" / "abc" / "video.mp4"
    source.write_bytes(b"src")
    burn = home / "data" / "youtube" / "media" / "abc" / "burn" / "video.zh-en.mp4"
    os.utime(burn, (100, 100))
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {
                "id": "social:yt:abc",
                "type": "video",
                "title": "更新素材",
                "local_path": "data/youtube/media/abc/video.mp4",
                "collected_at": 2_000_000_000.0,
            }
        ],
    )
    monkeypatch.setattr(works, "_highlight_work_pairs", lambda: [])
    monkeypatch.setattr(works, "_published_work_counts", lambda: {})
    monkeypatch.setattr(
        subtitle_burn.subtitle_burn_manager,
        "completed_outputs",
        lambda: [
            {
                "path": "youtube/media/abc/burn/video.zh-en.mp4",
                "source_ref": "youtube/media/abc/video.mp4",
                "title": "abc",
                "langs": ["zh", "en"],
                "filename": "video.zh-en.mp4",
                "bytes": 6,
                "created_at": "2026-11-23T16:00:00",
            }
        ],
    )

    result = works.list_works(limit=10)

    assert result["items"][0]["id"] == "social:yt:abc"
    assert result["items"][0]["title"] == "更新素材"
    assert result["items"][1]["id"].startswith("bo_")
