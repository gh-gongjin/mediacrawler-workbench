# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""封面缩略图：缩成 webp、按源文件签名缓存、源图变了自动重建。"""

from __future__ import annotations

import os

import paths
from api.services import thumbnails


def _write_jpeg(path, size=(1200, 800), color=(200, 30, 30)) -> None:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="JPEG", quality=90)


def _thumb_root(tmp_path, monkeypatch):
    runtime = tmp_path / ".runtime"
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    return runtime / thumbnails.THUMBS_DIR_NAME


def test_renders_small_webp_and_reuses_cache(tmp_path, monkeypatch):
    thumb_dir = _thumb_root(tmp_path, monkeypatch)
    source = tmp_path / "data" / "dy" / "media" / "1" / "cover.jpg"
    _write_jpeg(source)

    first = thumbnails.get_thumbnail(source)

    assert first is not None and first.parent == thumb_dir
    assert first.suffix == ".webp"
    assert first.stat().st_size < source.stat().st_size
    from PIL import Image

    with Image.open(first) as image:
        assert max(image.size) == thumbnails.THUMB_MAX_SIDE

    cached_mtime = first.stat().st_mtime_ns
    second = thumbnails.get_thumbnail(source)
    assert second == first
    assert second.stat().st_mtime_ns == cached_mtime


def test_source_change_builds_new_thumbnail_and_prune_drops_old(tmp_path, monkeypatch):
    thumb_dir = _thumb_root(tmp_path, monkeypatch)
    source = tmp_path / "cover.jpg"
    _write_jpeg(source, size=(800, 800))
    old_thumb = thumbnails.get_thumbnail(source)
    assert old_thumb is not None

    _write_jpeg(source, size=(1600, 400), color=(10, 120, 200))
    os.utime(source, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns + 10_000_000))
    new_thumb = thumbnails.get_thumbnail(source)

    assert new_thumb is not None and new_thumb != old_thumb
    assert old_thumb.exists()
    assert thumbnails.prune_stale() == 1
    assert new_thumb.exists()
    assert not old_thumb.exists()
    assert len(list(thumb_dir.glob("*.webp"))) == 1


def test_non_image_has_no_thumbnail(tmp_path, monkeypatch):
    _thumb_root(tmp_path, monkeypatch)
    source = tmp_path / "note.txt"
    source.write_text("hello", encoding="utf-8")

    assert thumbnails.get_thumbnail(source) is None
    assert thumbnails.get_thumbnail(tmp_path / "absent.jpg") is None
