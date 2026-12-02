# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布列表查询优化：目录缓存与封面路径索引。"""

from __future__ import annotations

import pytest

import paths
from api.routers import library as library_router
from api.services.publish import works
from api.services.publish.base import PublishError


def _setup(tmp_path, monkeypatch, counter=None):
    home = tmp_path / "home"
    media = home / "data" / "media"
    media.mkdir(parents=True)
    video = media / "clip.mp4"
    video.write_bytes(b"video")
    material = {
        "id": "social:dy:cache",
        "type": "video",
        "title": "缓存测试片",
        "author": "作者",
        "source": "social",
        "local_path": "data/media/clip.mp4",
        "cover": "",
    }
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")

    calls = {"count": 0}

    def collect():
        calls["count"] += 1
        return [dict(material)]

    monkeypatch.setattr(library_router, "collect_materials", collect)
    monkeypatch.setattr(works, "_highlight_work_pairs", lambda: [])
    monkeypatch.setattr(works, "_burn_work_pairs", lambda *args, **kwargs: [])
    monkeypatch.setattr(works, "_published_work_counts", lambda: {})
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: set())
    monkeypatch.setattr(works, "_probe", lambda path: None)
    works.reset_catalog_cache()
    return video, material, calls


def test_list_works_reuses_catalog_cache_between_keyword_queries(tmp_path, monkeypatch):
    _video, _material, calls = _setup(tmp_path, monkeypatch)

    works.list_works(limit=10)
    works.list_works(keyword="缓存", limit=10)
    works.list_works(keyword="不存在", limit=10)

    assert calls["count"] == 1

    works.reset_catalog_cache()
    works.list_works(keyword="缓存", limit=10)
    assert calls["count"] == 2


def test_work_file_uses_catalog_path_index_after_list(tmp_path, monkeypatch):
    video, material, _calls = _setup(tmp_path, monkeypatch)
    works.list_works(limit=10)

    def explode():
        raise AssertionError("封面接口不该为了找一条作品重扫素材库")

    monkeypatch.setattr(library_router, "collect_materials", explode)

    assert works.work_file(material["id"]) == video


def test_path_index_drops_missing_file_and_falls_back(tmp_path, monkeypatch):
    video, material, _calls = _setup(tmp_path, monkeypatch)
    works.list_works(limit=10)
    video.unlink()
    monkeypatch.setattr(library_router, "collect_materials", lambda: [])

    with pytest.raises(PublishError):
        works.work_file(material["id"])
