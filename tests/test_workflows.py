# -*- coding: utf-8 -*-
"""自动化流水线（Workflows）单元测试。"""

import asyncio

from api.routers import library as library_router
from api.services import library_extensions, workflows


def test_workflow_crud_and_preset(tmp_path, monkeypatch):
    monkeypatch.setattr(workflows, "RUNTIME_DIR", tmp_path)
    rule = workflows.create_from_preset("video_ai_pipeline")
    assert rule["trigger"] == "crawl_completed"
    assert "extract_subtitle" in rule["actions"]
    assert len(workflows.list_rules()) == 1

    updated = workflows.update_rule(rule["id"], {"enabled": False, "filter_platform": "dy"})
    assert updated is not None
    assert updated["enabled"] is False
    assert updated["filter_platform"] == "dy"

    assert workflows.delete_rule(rule["id"]) is True
    assert workflows.list_rules() == []


def test_workflow_run_rule_executes_actions_and_deduplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(workflows, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(library_extensions, "RUNTIME_DIR", tmp_path)

    rule = workflows.create_rule(
        {
            "name": "测试打标归档",
            "trigger": "crawl_completed",
            "filter_platform": "dy",
            "filter_type": "video",
            "filter_keyword": "AI",
            "actions": ["auto_tag", "archive_knowledge"],
        }
    )

    fake_materials = [
        {
            "id": "social:dy_1",
            "source": "social",
            "platform": "dy",
            "type": "video",
            "title": "AI 自动化剪辑教程",
            "author": "博主A",
            "url": "https://dy.example/1",
            "local": True,
            "local_path": "dy/media/1/video.mp4",
            "collected_at": 1700000100,
        },
        {
            "id": "social:xhs_2",
            "source": "social",
            "platform": "xhs",
            "type": "gallery",
            "title": "小红书图文",
            "collected_at": 1700000200,
        },
    ]
    monkeypatch.setattr(library_router, "collect_materials", lambda: list(fake_materials))
    monkeypatch.setattr(library_router, "invalidate_materials_cache", lambda: None)

    archived = []
    monkeypatch.setattr(
        library_extensions.knowledge_store,
        "upsert_pool",
        lambda item: archived.append(item) or item,
    )

    run1 = asyncio.run(workflows.run_rule(rule["id"]))
    assert run1["matched_count"] == 1
    assert run1["items"][0]["id"] == "social:dy_1"
    assert run1["items"][0]["outcomes"] == {"auto_tag": "ok", "archive_knowledge": "ok"}
    assert len(archived) == 1
    assert "AI" in library_extensions.load_tags_map()["social:dy_1"]

    # 第二次运行不会重复处理同一条素材
    run2 = asyncio.run(workflows.run_rule(rule["id"]))
    assert run2["matched_count"] == 0
    assert len(workflows.list_runs()) == 2
