# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光源素材视频流端点的离线断言。

只验证路由层：素材解析、扩展名 mime、Range 206/全量 200、缺失素材 404；
真实转码与播放由真机验证。
"""

import asyncio

import pytest
from fastapi import HTTPException, Request

from api.routers import highlights as highlights_router
from api.services import highlights as service


def _request(range_header: str | None = None) -> Request:
    headers = []
    if range_header:
        headers.append((b"range", range_header.encode()))
    return Request({"type": "http", "headers": headers})


def test_source_file_range_returns_206(tmp_path, monkeypatch):
    """带 Range 时回 206 分片，浏览器才能边播边拖。"""
    path = tmp_path / "v.mp4"
    path.write_bytes(b"0123456789")

    monkeypatch.setattr(service, "material_index", lambda: {})
    monkeypatch.setattr(
        service, "resolve_material", lambda material_id, index=None: (path, {})
    )

    resp = asyncio.run(highlights_router.source_file(_request("bytes=0-2"), "m1"))
    assert resp.status_code == 206
    assert resp.media_type == "video/mp4"
    assert resp.body == b"012"
    assert resp.headers["Content-Range"] == "bytes 0-2/10"


def test_source_file_full_response_200(tmp_path, monkeypatch):
    """没有 Range 头时回全量 200。"""
    path = tmp_path / "clip.mov"
    path.write_bytes(b"movie-bytes")

    monkeypatch.setattr(service, "material_index", lambda: {})
    monkeypatch.setattr(
        service, "resolve_material", lambda material_id, index=None: (path, {})
    )

    resp = asyncio.run(highlights_router.source_file(_request(), "m1"))
    assert resp.status_code == 200
    # mov 走 quicktime mime，不被默认成 mp4
    assert resp.media_type == "video/quicktime"


def test_source_file_unknown_material_404(monkeypatch):
    """素材不存在或未落盘：按 HighlightsError 的状态码抛 404。"""
    monkeypatch.setattr(service, "material_index", lambda: {})

    def _missing(material_id, index=None):
        raise service.HighlightsError("素材不存在或已被删除", status_code=404)

    monkeypatch.setattr(service, "resolve_material", _missing)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(highlights_router.source_file(_request(), "nope"))
    assert exc.value.status_code == 404


def test_source_file_normalizes_mp4_for_browser(tmp_path, monkeypatch):
    """mp4 出流前走 H.264 归一化，和素材库 /media 口径一致。"""
    from media_platform.youtube.client import YoutubeClient

    called: list = []
    monkeypatch.setattr(YoutubeClient, "_ensure_h264_mp4", lambda path: called.append(path))

    path = tmp_path / "clip.mp4"
    path.write_bytes(b"x")
    monkeypatch.setattr(service, "material_index", lambda: {})
    monkeypatch.setattr(service, "resolve_material", lambda material_id, index=None: (path, {}))

    resp = asyncio.run(highlights_router.source_file(_request(), "m1"))
    assert resp.status_code == 200
    assert called == [path]


def test_source_file_skips_normalize_for_non_mp4(tmp_path, monkeypatch):
    """非 mp4 不调用 mp4 归一化（容器不同，交给浏览器按 mime 处理）。"""
    from media_platform.youtube.client import YoutubeClient

    called: list = []
    monkeypatch.setattr(YoutubeClient, "_ensure_h264_mp4", lambda path: called.append(path))

    path = tmp_path / "clip.webm"
    path.write_bytes(b"x")
    monkeypatch.setattr(service, "material_index", lambda: {})
    monkeypatch.setattr(service, "resolve_material", lambda material_id, index=None: (path, {}))

    resp = asyncio.run(highlights_router.source_file(_request(), "m1"))
    assert resp.status_code == 200
    assert called == []
