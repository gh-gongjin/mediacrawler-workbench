# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""sqlite-vec 语义检索与 MarkItDown Markdown/Obsidian 导出单元测试。"""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import markdown_export, semantic_index


def test_semantic_index_sqlite_vec_and_search(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)

    items = [
        {
            "id": "101",
            "source": "social",
            "platform": "dy",
            "title": "Python 异步爬虫实战教程",
            "author": "技术老王",
            "desc": "使用 Playwright 与 asyncio 高效采集短视频数据",
            "tags": ["Python", "爬虫"],
        },
        {
            "id": "102",
            "source": "social",
            "platform": "xhs",
            "title": "周末露营咖啡手冲指南",
            "author": "山野日记",
            "desc": "轻量化户外装备与浅烘豆冲煮水温推荐",
            "tags": ["露营", "咖啡"],
        },
    ]

    summary = semantic_index.sync_index(items=items, force=True)
    assert summary["sqlite_vec_available"] is True
    assert summary["indexed_count"] == 2
    assert summary["updated_count"] == 2

    # 增量同步未改动条目时 updated_count 应为 0
    summary_noop = semantic_index.sync_index(items=items, force=False)
    assert summary_noop["updated_count"] == 0
    assert summary_noop["deleted_count"] == 0

    # 中文查询
    zh_hits = semantic_index.search("异步爬虫", auto_sync=False)
    assert zh_hits
    assert zh_hits[0]["doc_id"] == "social:dy:101"

    # 英文查询
    en_hits = semantic_index.search("playwright", auto_sync=False)
    assert en_hits
    assert en_hits[0]["doc_id"] == "social:dy:101"

    # 平台过滤
    filtered = semantic_index.search("咖啡", platform="xhs", auto_sync=False)
    assert len(filtered) == 1
    assert filtered[0]["platform"] == "xhs"

    # 删除过期条目
    summary_del = semantic_index.sync_index(items=[items[0]], force=False)
    assert summary_del["indexed_count"] == 1
    assert summary_del["deleted_count"] == 1


def test_markdown_export_conversion_and_security(tmp_path):
    html_file = tmp_path / "sample.html"
    html_file.write_text("<html><body><h1>Hello MarkItDown</h1><p>Content body.</p></body></html>", encoding="utf-8")

    md = markdown_export.convert_file_to_markdown(html_file, allowed_roots=(tmp_path,))
    assert "Hello MarkItDown" in md
    assert "Content body." in md

    # 路径越界必须拒绝
    outside = tmp_path.parent / "outside_secret.txt"
    with pytest.raises(PermissionError):
        markdown_export.convert_file_to_markdown(outside, allowed_roots=(tmp_path,))

    # Obsidian frontmatter + ZIP 导出
    item = {
        "id": "m1",
        "source": "social",
        "platform": "bili",
        "title": "AI 工具评测",
        "author": "UP主",
        "url": "https://www.bilibili.com/video/BV1test",
        "desc": "这是正文描述。",
        "tags": ["AI", "效率"],
    }
    rendered = markdown_export.render_material_markdown(item)
    assert rendered.startswith("---\n")
    assert 'platform: "bili"' in rendered
    assert "# AI 工具评测" in rendered
    assert "这是正文描述。" in rendered

    zip_bytes = markdown_export.export_materials_zip([item])
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        assert len(names) == 1
        assert names[0].endswith(".md")
        content = zf.read(names[0]).decode("utf-8")
        assert "AI 工具评测" in content


def test_semantic_api_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)
    sample = tmp_path / "note.txt"
    sample.write_text("本地语义测试内容", encoding="utf-8")

    import paths

    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)

    client = TestClient(app)

    status_resp = client.get("/api/semantic/status")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert "sqlite_vec_available" in status_data
    assert status_data["markitdown_available"] is True

    # 导出单个文件为 Markdown
    export_resp = client.post("/api/semantic/export-markdown", json={"file_path": str(sample)})
    assert export_resp.status_code == 200
    assert "本地语义测试内容" in export_resp.text

    # 越界路径返回 403
    bad_resp = client.post("/api/semantic/export-markdown", json={"file_path": str(tmp_path.parent / "nope.txt")})
    assert bad_resp.status_code == 403
