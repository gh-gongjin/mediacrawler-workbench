# -*- coding: utf-8 -*-
"""系统运维、配置备份迁移、全局检索与素材二创单元测试。"""

import json

import paths
from api.routers import library as library_router
from api.services import content_extract, creator_favorites, ebook_store, knowledge_store, system_ops


def test_backup_export_and_restore(tmp_path, monkeypatch):
    rt = tmp_path / "runtime"
    rt.mkdir()
    monkeypatch.setattr(paths, "RUNTIME_DIR", rt)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")

    (rt / "workflows.json").write_text(json.dumps([{"id": "wf_1", "name": "规则A"}]), encoding="utf-8")
    (rt / "library_tags.json").write_text(json.dumps({"social:1": ["AI"]}), encoding="utf-8")

    fname, zip_bytes = system_ops.export_backup_zip()
    assert fname.endswith(".zip")

    # 清空后从备份包恢复
    (rt / "workflows.json").unlink()
    (rt / "library_tags.json").unlink()
    res = system_ops.restore_backup_zip(zip_bytes)
    assert set(res["restored"]) == {"workflows.json", "library_tags.json"}
    assert json.loads((rt / "workflows.json").read_text(encoding="utf-8"))[0]["id"] == "wf_1"


def test_system_health_and_cleanup(tmp_path, monkeypatch):
    rt = tmp_path / "runtime"
    data = tmp_path / "data"
    rt.mkdir()
    data.mkdir()
    monkeypatch.setattr(paths, "RUNTIME_DIR", rt)
    monkeypatch.setattr(paths, "DATA_DIR", data)
    monkeypatch.setattr(
        "api.services.cdp_browser_detector.detect_sidecar_binaries",
        lambda: {"ffmpeg": {"available": True}},
    )

    tmp_preview = rt / "search_preview_dy_123.json"
    tmp_preview.write_bytes(b"12345678")
    keep_file = rt / "workflows.json"
    keep_file.write_text("[]", encoding="utf-8")

    health = system_ops.get_system_health()
    assert health["storage"]["cleanable_files"] == 1
    assert health["storage"]["cleanable_bytes"] == 8

    cleaned = system_ops.cleanup_temp_files()
    assert cleaned["removed_files"] == 1
    assert cleaned["freed_bytes"] == 8
    assert not tmp_preview.exists()
    assert keep_file.exists()


def test_global_search_hits_multiple_sources(monkeypatch):
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [{"id": "social:1", "title": "DeepSeek 实战", "source": "social", "platform_label": "抖音"}],
    )
    monkeypatch.setattr(
        content_extract,
        "list_saved",
        lambda limit=100: {"items": [{"article_id": "web-1", "title": "DeepSeek 论文精读", "host": "arxiv.org"}]},
    )
    monkeypatch.setattr(creator_favorites, "load_favorites", lambda: [])
    monkeypatch.setattr(knowledge_store, "list_pool", lambda: [])
    monkeypatch.setattr(ebook_store, "list_books", lambda page=1, page_size=200: {"items": []})

    res = system_ops.global_search("deepseek")
    assert res["total"] == 2
    assert {item["kind"] for item in res["items"]} == {"material", "article"}


def test_generate_recreate_script_offline_fallback(monkeypatch):
    monkeypatch.setattr(
        "api.services.model_settings.resolve_settings",
        lambda: {},
    )
    res = system_ops.generate_recreate_script(
        {"id": "social:1", "title": "短视频自动化", "excerpt": "用规则串联采集与字幕。"},
        style="spoken",
    )
    assert res["used_llm"] is False
    assert "短视频自动化" in res["script"]
    assert res["char_count"] > 0
