# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""RapidOCR、curl_cffi 反指纹 HTTP 客户端与 MCP 写入权限门禁单元测试。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import paths
from api.main import app
from api.services import image_ocr, mcp_server, semantic_index
from tools import stealth_http


def _make_sample_png(target):
    img = Image.new("RGB", (240, 80), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 28), "HELLO 2026", fill=(0, 0, 0))
    img.save(target, format="PNG")
    return target


def test_image_ocr_execution_cache_and_security(tmp_path, monkeypatch):
    monkeypatch.setattr(image_ocr.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)

    img_path = _make_sample_png(tmp_path / "ocr_test.png")

    assert image_ocr.ocr_available() is True
    first = image_ocr.extract_image_text(img_path, allowed_roots=(tmp_path,))
    assert first["cached"] is False
    assert first["engine"] == "rapidocr-onnxruntime"
    assert isinstance(first["lines"], list)

    second = image_ocr.extract_image_text(img_path, allowed_roots=(tmp_path,))
    assert second["cached"] is True

    with pytest.raises(PermissionError):
        image_ocr.extract_image_text(tmp_path.parent / "secret.png", allowed_roots=(tmp_path,))

    # HTTP 端点测试
    client = TestClient(app)
    resp = client.post("/api/semantic/ocr", json={"file_path": str(img_path)})
    assert resp.status_code == 200
    assert resp.json()["engine"] == "rapidocr-onnxruntime"

    bad = client.post("/api/semantic/ocr", json={"file_path": str(tmp_path.parent / "secret.png")})
    assert bad.status_code == 403


def test_semantic_index_with_include_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(image_ocr.paths, "RUNTIME_DIR", tmp_path)

    img_path = _make_sample_png(tmp_path / "note_img.png")
    monkeypatch.setattr(
        image_ocr,
        "extract_images_text",
        lambda paths_arg, **kw: "露营咖啡手冲温度",
    )

    items = [
        {
            "id": "ocr1",
            "source": "social",
            "platform": "xhs",
            "title": "一张纯图片笔记",
            "image_paths": [str(img_path)],
        }
    ]
    semantic_index.sync_index(items=items, force=True, include_ocr=True)
    hits = semantic_index.search("手冲温度", auto_sync=False)
    assert hits
    assert hits[0]["doc_id"] == "social:xhs:ocr1"


def test_stealth_http_engine_and_fallback(monkeypatch):
    monkeypatch.setenv("MW_HTTP_ENGINE", "auto")
    assert stealth_http.active_http_engine() in ("curl_cffi", "httpx")
    assert stealth_http.curl_cffi_available() is True

    monkeypatch.setenv("MW_HTTP_ENGINE", "httpx")
    assert stealth_http.active_http_engine() == "httpx"
    client = stealth_http.make_stealth_async_client(timeout=5.0)
    assert client is not None


def test_mcp_write_permission_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.delenv("MW_MCP_ALLOW_WRITE", raising=False)

    client = TestClient(app)

    # 默认只读：写入类工具应返回 isError=True
    denied = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "reindex_semantic_library", "arguments": {"force": False}},
        },
    )
    assert denied.status_code == 200
    assert denied.json()["result"]["isError"] is True
    assert "写入权限未开启" in denied.json()["result"]["content"][0]["text"]

    # 开启写入权限后应允许调用
    put_resp = client.put("/api/mcp/settings", json={"allow_write": True})
    assert put_resp.status_code == 200
    assert put_resp.json()["allow_write"] is True

    monkeypatch.setattr(
        semantic_index,
        "sync_index",
        lambda force=False, include_ocr=False: {
            "sqlite_vec_available": True,
            "indexed_count": 0,
            "updated_count": 0,
            "deleted_count": 0,
        },
    )
    allowed = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "reindex_semantic_library", "arguments": {"force": False}},
        },
    )
    assert allowed.status_code == 200
    assert allowed.json()["result"]["isError"] is False
