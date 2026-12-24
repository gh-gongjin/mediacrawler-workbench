# -*- coding: utf-8 -*-
"""Unit tests for AI Comic Bubble Translator & Typesetter."""

from __future__ import annotations

import base64
import io
import time
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import paths
from api.routers.gallery import router as gallery_router
from api.services import comic_translator


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    return TestClient(app)


def _make_sample_manga_page_bytes(seed_color=(245, 245, 245)) -> bytes:
    img = Image.new("RGB", (600, 840), (220, 224, 232))
    draw = ImageDraw.Draw(img)
    # White vertical speech bubble
    draw.ellipse((380, 60, 560, 360), fill=seed_color, outline=(20, 20, 20), width=4)
    draw.text((430, 150), "TEST\nTEXT", fill=(10, 10, 10))
    # Dark narration box
    draw.rectangle((40, 500, 340, 640), fill=(24, 24, 28), outline=(240, 240, 240), width=3)
    draw.text((90, 550), "DARK BOX", fill=(250, 250, 250))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_comic_translate_config_and_single_page_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / "runtime")
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    paths.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    client = _make_client()

    # Save custom vision config
    put_res = client.put(
        "/api/gallery/translate-config",
        json={
            "use_custom_vision": True,
            "provider": "gemini",
            "base_url": "https://example.invalid/v1",
            "model": "gemini-2.5-flash",
            "api_key": "test-key-123",
            "target_lang": "zh-CN",
            "layout_mode": "auto",
            "style": "natural",
        },
    )
    assert put_res.status_code == 200
    cfg = put_res.json()
    assert cfg["use_custom_vision"] is True
    assert cfg["model"] == "gemini-2.5-flash"

    calls = {"n": 0}

    async def fake_detect(img, *, config, target_lang, style):
        calls["n"] += 1
        return comic_translator._normalize_regions(
            [
                {
                    "box": [80, 640, 420, 920],
                    "source_text": "こんにちは！",
                    "translated_text": "你好！今天天气真不错。",
                    "orientation": "vertical",
                    "bg_type": "white",
                },
                {
                    "box": [600, 70, 760, 560],
                    "source_text": "Meanwhile...",
                    "translated_text": "与此同时，故事开始了。",
                    "orientation": "horizontal",
                    "bg_type": "dark",
                },
            ],
            img.width,
            img.height,
        )

    monkeypatch.setattr(comic_translator, "detect_and_translate_regions", fake_detect)

    raw_png = _make_sample_manga_page_bytes()
    b64 = base64.b64encode(raw_png).decode("ascii")

    res1 = client.post("/api/gallery/translate-page", json={"image_b64": b64})
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["ok"] is True
    assert body1["cached"] is False
    assert body1["region_count"] == 2
    assert calls["n"] == 1

    # Translated PNG must be served via /api/gallery/file and differ from original
    file_res = client.get(body1["translated_url"])
    assert file_res.status_code == 200
    assert file_res.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert file_res.content != raw_png

    # Second identical call hits disk cache
    res2 = client.post("/api/gallery/translate-page", json={"image_b64": b64})
    assert res2.status_code == 200
    assert res2.json()["cached"] is True
    assert calls["n"] == 1

    # force=True bypasses cache
    res3 = client.post("/api/gallery/translate-page", json={"image_b64": b64, "force": True})
    assert res3.status_code == 200
    assert res3.json()["cached"] is False
    assert calls["n"] == 2


def test_comic_translate_full_book_job_creates_offline_gallery(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / "runtime")
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    paths.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    client = _make_client()

    client.put(
        "/api/gallery/translate-config",
        json={
            "use_custom_vision": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen2.5-vl",
        },
    )

    async def fake_detect(img, *, config, target_lang, style):
        return comic_translator._normalize_regions(
            [
                {
                    "box": [100, 650, 400, 910],
                    "source_text": "テスト",
                    "translated_text": "全本测试译文",
                    "orientation": "vertical",
                    "bg_type": "white",
                }
            ],
            img.width,
            img.height,
        )

    monkeypatch.setattr(comic_translator, "detect_and_translate_regions", fake_detect)

    # Import a 2-page CBZ into offline library
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("001.png", _make_sample_manga_page_bytes((250, 250, 250)))
        zf.writestr("002.png", _make_sample_manga_page_bytes((240, 240, 240)))
    imp = client.post(
        "/api/gallery/import-cbz",
        json={"title": "DemoRawManga", "archive_b64": base64.b64encode(zbuf.getvalue()).decode("ascii")},
    )
    assert imp.status_code == 200
    orig_id = imp.json()["item"]["id"]

    start = client.post("/api/gallery/translate-book", json={"offline_item_id": orig_id})
    assert start.status_code == 200
    job_id = start.json()["job"]["id"]

    # Poll until completed
    final_job = None
    for _ in range(40):
        poll = client.get(f"/api/gallery/translate-jobs/{job_id}").json()["job"]
        if poll["status"] in ("completed", "failed"):
            final_job = poll
            break
        time.sleep(0.05)

    assert final_job is not None
    assert final_job["status"] == "completed", final_job
    assert final_job["completed"] == 2
    assert final_job["translated_regions"] == 2

    offline_items = client.get("/api/gallery/offline").json()["items"]
    zh_item = next(it for it in offline_items if it["id"] == final_job["result_item_id"])
    assert zh_item["title"] == "【AI汉化】DemoRawManga"
    assert zh_item["page_count"] == 2

    # Export translated offline gallery as CBZ
    exp = client.post(
        "/api/gallery/export",
        json={"title": zh_item["title"], "image_paths": zh_item["image_paths"], "format": "cbz"},
    )
    assert exp.status_code == 200
    assert exp.content[:2] == b"PK"
