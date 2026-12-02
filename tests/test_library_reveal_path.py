# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""素材路径解析：素材库的 data/ 写法与采集记录的裸写法都要认，越界一律拒。"""

import pytest
from fastapi import HTTPException

import paths
from api.routers.library import resolve_material_path


@pytest.fixture
def home(tmp_path, monkeypatch):
    """造一个临时数据目录，形状与真实一致：home/data/{platform}/media/{id}/。"""
    media = tmp_path / "data" / "dy" / "media" / "700"
    media.mkdir(parents=True)
    (media / "video.mp4").write_bytes(b"probe")
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "REPO_ROOT", tmp_path)
    return tmp_path


def test_material_style_path_with_data_prefix(home):
    """素材库的 local_path 相对数据根目录，本来就带 data/。"""
    target = resolve_material_path("data/dy/media/700/video.mp4")
    assert target == (home / "data" / "dy" / "media" / "700" / "video.mp4").resolve()
    assert target.exists()


def test_record_style_path_without_data_prefix(home):
    """采集记录的 local_media[].path 相对 DATA_DIR，没有 data/ 前缀。"""
    target = resolve_material_path("dy/media/700/video.mp4")
    assert target == (home / "data" / "dy" / "media" / "700" / "video.mp4").resolve()
    assert target.exists()


def test_missing_file_falls_through_for_caller_to_404(home):
    """都不存在时回数据根目录下的解析结果，让上层照常报「不存在」。"""
    target = resolve_material_path("dy/media/999/video.mp4")
    assert not target.exists()
    assert target == (home / "dy" / "media" / "999" / "video.mp4").resolve()


@pytest.mark.parametrize("bad", ["../secret.txt", "dy/../../secret.txt", "a/../../etc/passwd"])
def test_path_traversal_rejected(home, bad):
    (home / "secret.txt").write_text("nope", encoding="utf-8")
    with pytest.raises(HTTPException) as excinfo:
        resolve_material_path(bad)
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == "路径不在素材目录内"


@pytest.mark.parametrize("empty", ["", "   ", "/"])
def test_empty_path_rejected(home, empty):
    with pytest.raises(HTTPException) as excinfo:
        resolve_material_path(empty)
    assert excinfo.value.status_code == 400
