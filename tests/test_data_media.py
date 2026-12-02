# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import json
from pathlib import Path

from fastapi.testclient import TestClient

from api.main import app
from api.routers import data as data_router


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_note_media_is_attached_and_served_with_range(tmp_path, monkeypatch):
    payload = b"0123456789" * 20
    media_dir = tmp_path / "dy" / "media" / "note-a"
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(payload)
    (media_dir / "cover.jpg").write_bytes(b"cover-bytes")
    _write_jsonl(
        tmp_path / "douyin" / "jsonl" / "search_contents_2026-10-22.jsonl",
        [
            {
                "aweme_id": "note-a",
                "title": "video note",
                "nickname": "a",
                "last_modify_ts": 1792682059798,
            }
        ],
    )
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    data_router._RECORD_CACHE.clear()

    client = TestClient(app)
    notes = client.get("/api/data/records", params={"kind": "note"}).json()

    assert notes["total"] == 1
    local_media = notes["items"][0]["local_media"]
    assert local_media["video"]["size"] == len(payload)
    assert local_media["video"]["mime"] == "video/mp4"
    assert local_media["cover"]["url"].endswith("cover.jpg")

    full = client.get(local_media["video"]["url"])
    assert full.status_code == 200
    assert full.headers["content-type"].startswith("video/mp4")
    assert full.headers["accept-ranges"] == "bytes"
    assert full.content == payload

    partial = client.get(local_media["video"]["url"], headers={"Range": "bytes=10-19"})
    assert partial.status_code == 206
    assert partial.headers["content-range"] == f"bytes 10-19/{len(payload)}"
    assert partial.content == payload[10:20]

    suffix = client.get(local_media["video"]["url"], headers={"Range": "bytes=-5"})
    assert suffix.status_code == 206
    assert suffix.content == payload[-5:]

    invalid = client.get(local_media["video"]["url"], headers={"Range": "bytes=9999-"})
    assert invalid.status_code == 416
    assert invalid.headers["content-range"] == f"bytes */{len(payload)}"

    download = client.get(local_media["video"]["download_url"])
    assert "attachment" in download.headers["content-disposition"]

    cover = client.get(local_media["cover"]["url"])
    assert cover.status_code == 200
    assert cover.headers["content-type"].startswith("image/jpeg")

    blocked = client.get("/api/data/media/douyin/jsonl/search_contents_2026-10-22.jsonl")
    assert blocked.status_code == 404


def test_thumb_endpoint_serves_small_webp_and_revalidates(tmp_path, monkeypatch):
    """素材库列表走 /thumb：小 webp + ETag 304，原图端点保持不变。"""
    from PIL import Image

    import paths

    media_dir = tmp_path / "dy" / "media" / "note-b"
    media_dir.mkdir(parents=True)
    source = media_dir / "cover.jpg"
    Image.new("RGB", (1200, 900), (20, 160, 90)).save(source, format="JPEG", quality=92)
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")

    client = TestClient(app)
    thumb = client.get("/api/data/thumb/dy/media/note-b/cover.jpg")

    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/webp"
    assert thumb.headers["cache-control"].startswith("private")
    assert len(thumb.content) < source.stat().st_size

    fresh = client.get(
        "/api/data/thumb/dy/media/note-b/cover.jpg",
        headers={"If-None-Match": thumb.headers["etag"]},
    )
    assert fresh.status_code == 304
    assert fresh.content == b""

    original = client.get("/api/data/media/dy/media/note-b/cover.jpg")
    assert original.status_code == 200
    assert original.headers["content-type"].startswith("image/jpeg")

    (media_dir / "cover.txt").write_text("not an image", encoding="utf-8")
    assert client.get("/api/data/thumb/dy/media/note-b/cover.txt").status_code == 404
    assert client.get("/api/data/thumb/dy/media/note-b/absent.jpg").status_code == 404
