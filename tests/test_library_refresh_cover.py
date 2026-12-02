# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""只重采单条作品封面：不重下视频，且列表要能换掉旧图。"""

from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from PIL import Image

from api.routers import library as library_router
from api.routers.library import CoverRefreshRequest
from api.services import douyin_resolver
from media_platform.douyin.exception import DouYinAwemeUnavailable

NOTE_ID = "7707157324145708298"
DIR_REL = f"dy/media/{NOTE_ID}"


def _media_index() -> dict[tuple[str, str], dict[str, Any]]:
    return {
        ("dy", NOTE_ID): {
            "video": {"path": f"{DIR_REL}/video.mp4", "size": 1024},
            "cover": {"path": f"{DIR_REL}/cover.jpg", "version": 1},
        }
    }


def _fake_service(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]) -> list[tuple[str, Any]]:
    calls: list[tuple[str, Any]] = []

    async def fake_refresh(note_id: str, media_dir: Any) -> dict[str, Any]:
        calls.append((note_id, media_dir))
        return result

    monkeypatch.setattr(
        library_router.douyin_resolver, "refresh_douyin_cover", fake_refresh
    )
    return calls


def _call(payload: CoverRefreshRequest):
    return asyncio.run(library_router.refresh_material_cover(payload))


def test_refresh_cover_returns_versioned_thumb_url(tmp_path, monkeypatch):
    monkeypatch.setattr(library_router, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(library_router, "_local_media_index", _media_index)
    monkeypatch.setattr(library_router.crawler_manager, "is_running", lambda _p: False)
    calls = _fake_service(
        monkeypatch,
        {"file": "cover.webp", "size": 321, "version": 1730000000000000000},
    )

    result = _call(CoverRefreshRequest(platform="dy", note_id=NOTE_ID))

    assert result.cover == (
        f"/api/data/thumb/{DIR_REL}/cover.webp?v=1730000000000000000"
    )
    assert result.path == f"{DIR_REL}/cover.webp"
    assert result.version == 1730000000000000000
    assert calls == [(NOTE_ID, tmp_path / "data" / DIR_REL)]


def test_refresh_cover_rejects_unsupported_platform(monkeypatch):
    async def boom(*_a, **_k):
        raise AssertionError("不支持的平台不该开浏览器")

    monkeypatch.setattr(
        library_router.douyin_resolver, "refresh_douyin_cover", boom
    )

    with pytest.raises(HTTPException) as caught:
        _call(CoverRefreshRequest(platform="xhs", note_id=NOTE_ID))

    assert caught.value.status_code == 400


def test_refresh_cover_uses_first_image_for_album_works(tmp_path, monkeypatch):
    """图集作品没有视频和 cover.* 文件，靠首图定位目录也能重采封面。"""
    monkeypatch.setattr(library_router, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(
        library_router,
        "_local_media_index",
        lambda: {
            ("dy", NOTE_ID): {
                "images": [
                    {"path": f"{DIR_REL}/001.jpeg", "size": 2048},
                    {"path": f"{DIR_REL}/002.jpeg", "size": 2048},
                ]
            }
        },
    )
    monkeypatch.setattr(library_router.crawler_manager, "is_running", lambda _p: False)
    calls = _fake_service(
        monkeypatch, {"file": "cover.jpg", "size": 100, "version": 42}
    )

    result = _call(CoverRefreshRequest(platform="dy", note_id=NOTE_ID))

    assert result.path == f"{DIR_REL}/cover.jpg"
    assert calls == [(NOTE_ID, tmp_path / "data" / DIR_REL)]


def test_refresh_cover_requires_local_media_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(library_router, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(library_router, "_local_media_index", dict)

    async def boom(*_a, **_k):
        raise AssertionError("没有本地目录不该开浏览器")

    monkeypatch.setattr(
        library_router.douyin_resolver, "refresh_douyin_cover", boom
    )

    with pytest.raises(HTTPException) as caught:
        _call(CoverRefreshRequest(platform="dy", note_id=NOTE_ID))

    assert caught.value.status_code == 409
    assert "本地媒体目录" in caught.value.detail


def test_refresh_cover_refuses_while_crawler_running(tmp_path, monkeypatch):
    monkeypatch.setattr(library_router, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(library_router, "_local_media_index", _media_index)
    monkeypatch.setattr(library_router.crawler_manager, "is_running", lambda _p: True)

    async def boom(*_a, **_k):
        raise AssertionError("整理任务在跑时不该抢登录态")

    monkeypatch.setattr(
        library_router.douyin_resolver, "refresh_douyin_cover", boom
    )

    with pytest.raises(HTTPException) as caught:
        _call(CoverRefreshRequest(platform="dy", note_id=NOTE_ID))

    assert caught.value.status_code == 409


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (douyin_resolver.CoverRefreshError("作品已删除", 422), 422),
        (
            douyin_resolver.ResolverUnavailable("浏览器正忙", reason="browser_busy"),
            409,
        ),
        (douyin_resolver.ResolverUnavailable("请先扫码登录"), 503),
    ],
)
def test_refresh_cover_maps_service_errors(tmp_path, monkeypatch, error, expected):
    monkeypatch.setattr(library_router, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(library_router, "_local_media_index", _media_index)
    monkeypatch.setattr(library_router.crawler_manager, "is_running", lambda _p: False)

    async def fail(*_a, **_k):
        raise error

    monkeypatch.setattr(library_router.douyin_resolver, "refresh_douyin_cover", fail)

    with pytest.raises(HTTPException) as caught:
        _call(CoverRefreshRequest(platform="dy", note_id=NOTE_ID))

    assert caught.value.status_code == expected
    assert str(error) in caught.value.detail


# --------------------------------------------------------------------- 服务层


class _FakeClient:
    playwright_page = SimpleNamespace()


class _FakeClientCtx:
    async def __aenter__(self) -> _FakeClient:
        return _FakeClient()

    async def __aexit__(self, *_exc) -> bool:
        return False


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (20, 30, 40)).save(buffer, "PNG")
    return buffer.getvalue()


def _detail() -> dict[str, Any]:
    return {
        "aweme_id": NOTE_ID,
        "video": {
            "cover_original_scale": {
                "url_list": ["https://p3.douyinpic.com/poster.webp"]
            }
        },
    }


def _patch_client(monkeypatch, *, detail=None, data: bytes | None = None):
    monkeypatch.setattr(douyin_resolver, "open_douyin_client", lambda: _FakeClientCtx())

    async def fake_detail(_page, _aweme_id):
        if isinstance(detail, Exception):
            raise detail
        return detail if detail is not None else _detail()

    async def fake_download(_page, _url):
        return data if data is not None else _png_bytes()

    monkeypatch.setattr(douyin_resolver, "_read_aweme_detail", fake_detail)
    monkeypatch.setattr(douyin_resolver, "_download_cover_bytes", fake_download)


def test_refresh_cover_replaces_stale_cover_and_keeps_video(tmp_path, monkeypatch):
    media_dir = tmp_path / DIR_REL
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(b"video")
    (media_dir / "cover.jpg").write_bytes(b"\xff\xd8old")
    _patch_client(monkeypatch)

    result = asyncio.run(douyin_resolver.refresh_douyin_cover(NOTE_ID, media_dir))

    assert result["file"] == "cover.png"
    assert result["size"] > 0
    assert result["version"] > 0
    assert (media_dir / "cover.png").read_bytes() == _png_bytes()
    assert not (media_dir / "cover.jpg").exists()
    assert (media_dir / "video.mp4").read_bytes() == b"video"
    assert not list(media_dir.glob(".cover*.tmp"))


def test_refresh_cover_maps_deleted_aweme(tmp_path, monkeypatch):
    media_dir = tmp_path / DIR_REL
    media_dir.mkdir(parents=True)
    _patch_client(
        monkeypatch,
        detail=DouYinAwemeUnavailable(NOTE_ID, "作品权限或已被删除，无法观看"),
    )

    with pytest.raises(douyin_resolver.CoverRefreshError) as caught:
        asyncio.run(douyin_resolver.refresh_douyin_cover(NOTE_ID, media_dir))

    assert caught.value.status_code == 422
    assert "作品权限" in str(caught.value)
    assert not (media_dir / "cover.png").exists()


def test_refresh_cover_rejects_non_image_payload(tmp_path, monkeypatch):
    media_dir = tmp_path / DIR_REL
    media_dir.mkdir(parents=True)
    _patch_client(monkeypatch, data=b"<html>blocked</html>")

    with pytest.raises(douyin_resolver.CoverRefreshError) as caught:
        asyncio.run(douyin_resolver.refresh_douyin_cover(NOTE_ID, media_dir))

    assert caught.value.status_code == 502
    assert not list(media_dir.iterdir())


def test_refresh_cover_requires_existing_media_dir(tmp_path, monkeypatch):
    def boom():
        raise AssertionError("目录都不存在时不该开浏览器")

    monkeypatch.setattr(douyin_resolver, "open_douyin_client", boom)

    with pytest.raises(douyin_resolver.CoverRefreshError) as caught:
        asyncio.run(
            douyin_resolver.refresh_douyin_cover(NOTE_ID, tmp_path / "missing")
        )

    assert caught.value.status_code == 404


def test_cover_image_suffix_sniffs_webp_and_jpeg():
    webp = b"RIFF\x00\x00\x00\x00WEBPVP8 "
    assert douyin_resolver._cover_image_suffix(webp) == ".webp"
    assert douyin_resolver._cover_image_suffix(b"\xff\xd8\xff\xe0rest") == ".jpg"
    assert douyin_resolver._cover_image_suffix(b"<html>") == ""
