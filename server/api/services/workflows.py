# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""自动化流水线（Workflows）：触发器 -> 过滤条件 -> 动作链。"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from paths import RUNTIME_DIR
from tools import utils

from . import library_extensions

MAX_RULES = 50
MAX_RUNS = 100

VALID_TRIGGERS = {
    "crawl_completed",
    "download_completed",
    "live_recorded",
    "manual_or_library",
}
VALID_ACTIONS = {
    "auto_tag",
    "add_collection",
    "extract_subtitle",
    "ai_summary",
    "extract_audio",
    "archive_knowledge",
}

PRESETS: Dict[str, Dict[str, Any]] = {
    "video_ai_pipeline": {
        "name": "新视频自动提字幕 + AI 摘要 + 入知识库",
        "trigger": "crawl_completed",
        "filter_platform": "all",
        "filter_type": "video",
        "filter_keyword": "",
        "actions": ["auto_tag", "extract_subtitle", "ai_summary", "archive_knowledge"],
    },
    "tag_and_collect": {
        "name": "新入库素材自动智能打标 + 归档知识库",
        "trigger": "manual_or_library",
        "filter_platform": "all",
        "filter_type": "all",
        "filter_keyword": "",
        "actions": ["auto_tag", "archive_knowledge"],
    },
    "live_postprocess": {
        "name": "直播录制完成后自动提取音频 + 提取字幕",
        "trigger": "live_recorded",
        "filter_platform": "all",
        "filter_type": "video",
        "filter_keyword": "",
        "actions": ["extract_audio", "extract_subtitle"],
    },
}


def _rules_path() -> Path:
    return RUNTIME_DIR / "workflows.json"


def _runs_path() -> Path:
    return RUNTIME_DIR / "workflow_runs.json"


def _seen_path() -> Path:
    return RUNTIME_DIR / "workflow_seen.json"


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def list_rules() -> List[Dict[str, Any]]:
    raw = _read_json(_rules_path(), [])
    return [r for r in raw if isinstance(r, dict) and r.get("id")]


def list_runs(limit: int = 30) -> List[Dict[str, Any]]:
    raw = _read_json(_runs_path(), [])
    rows = [r for r in raw if isinstance(r, dict) and r.get("id")]
    return rows[:limit]


def create_rule(payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("流水线名称不能为空")
    trigger = str(payload.get("trigger") or "crawl_completed").strip()
    if trigger not in VALID_TRIGGERS:
        trigger = "manual_or_library"
    actions = [
        str(a).strip()
        for a in (payload.get("actions") or [])
        if str(a).strip() in VALID_ACTIONS
    ]
    if not actions:
        raise ValueError("请至少选择一个执行动作")

    rule: Dict[str, Any] = {
        "id": f"wf_{uuid.uuid4().hex[:10]}",
        "name": name,
        "trigger": trigger,
        "filter_platform": str(payload.get("filter_platform") or "all").strip() or "all",
        "filter_type": str(payload.get("filter_type") or "all").strip() or "all",
        "filter_keyword": str(payload.get("filter_keyword") or "").strip()[:100],
        "actions": list(dict.fromkeys(actions)),
        "collection_id": str(payload.get("collection_id") or "").strip(),
        "enabled": bool(payload.get("enabled", True)),
        "total_runs": 0,
        "total_processed": 0,
        "last_run_at": "",
        "created_at": _now_text(),
    }
    rules = list_rules()
    rules.insert(0, rule)
    _write_json(_rules_path(), rules[:MAX_RULES])
    return rule


def create_from_preset(preset_id: str) -> Dict[str, Any]:
    tpl = PRESETS.get(preset_id)
    if tpl is None:
        raise ValueError("预设模板不存在")
    return create_rule(dict(tpl))


def update_rule(rule_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rules = list_rules()
    for rule in rules:
        if rule.get("id") != rule_id:
            continue
        if "name" in patch and str(patch["name"] or "").strip():
            rule["name"] = str(patch["name"]).strip()[:80]
        if "trigger" in patch and patch["trigger"] in VALID_TRIGGERS:
            rule["trigger"] = patch["trigger"]
        if "filter_platform" in patch and patch["filter_platform"] is not None:
            rule["filter_platform"] = str(patch["filter_platform"]).strip() or "all"
        if "filter_type" in patch and patch["filter_type"] is not None:
            rule["filter_type"] = str(patch["filter_type"]).strip() or "all"
        if "filter_keyword" in patch and patch["filter_keyword"] is not None:
            rule["filter_keyword"] = str(patch["filter_keyword"]).strip()[:100]
        if "actions" in patch and isinstance(patch["actions"], list):
            cleaned = [a for a in patch["actions"] if a in VALID_ACTIONS]
            if cleaned:
                rule["actions"] = list(dict.fromkeys(cleaned))
        if "collection_id" in patch and patch["collection_id"] is not None:
            rule["collection_id"] = str(patch["collection_id"]).strip()
        if "enabled" in patch and patch["enabled"] is not None:
            rule["enabled"] = bool(patch["enabled"])
        _write_json(_rules_path(), rules)
        return rule
    return None


def delete_rule(rule_id: str) -> bool:
    rules = list_rules()
    remaining = [r for r in rules if r.get("id") != rule_id]
    if len(remaining) == len(rules):
        return False
    _write_json(_rules_path(), remaining)
    return True


def _material_matches_rule(material: Dict[str, Any], rule: Dict[str, Any]) -> bool:
    trigger = rule.get("trigger") or "manual_or_library"
    source = str(material.get("source") or "")
    if trigger == "crawl_completed" and source != "social":
        return False
    if trigger == "download_completed" and source not in ("video", "web"):
        return False
    if trigger == "live_recorded" and source != "live":
        return False

    plat = str(rule.get("filter_platform") or "all")
    if plat != "all" and str(material.get("platform") or "") != plat:
        return False

    mtype = str(rule.get("filter_type") or "all")
    if mtype != "all" and str(material.get("type") or "") != mtype:
        return False

    kw = str(rule.get("filter_keyword") or "").strip().lower()
    if kw:
        hay = " ".join(
            str(material.get(k) or "")
            for k in ("title", "author", "desc", "excerpt")
        ).lower()
        if kw not in hay:
            return False
    return True


async def _execute_actions_on_material(
    material: Dict[str, Any],
    rule: Dict[str, Any],
) -> Dict[str, str]:
    outcomes: Dict[str, str] = {}
    mid = str(material.get("id") or "")
    local_path = str(material.get("local_path") or "").strip()
    has_local = bool(material.get("local") and local_path)

    for action in rule.get("actions") or []:
        try:
            if action == "auto_tag":
                library_extensions.auto_tag_materials([material])
                outcomes[action] = "ok"
            elif action == "add_collection":
                col_id = str(rule.get("collection_id") or "").strip()
                if col_id:
                    library_extensions.update_collection_items(col_id, [mid], "add")
                    outcomes[action] = "ok"
                else:
                    outcomes[action] = "skipped:no_collection"
            elif action == "archive_knowledge":
                library_extensions.archive_to_knowledge_pool([material])
                outcomes[action] = "ok"
            elif action == "extract_subtitle":
                if not has_local or material.get("type") != "video":
                    outcomes[action] = "skipped:not_local_video"
                else:
                    from .subtitle import subtitle_manager

                    await subtitle_manager.generate(local_path, target="zh")
                    outcomes[action] = "queued"
            elif action == "ai_summary":
                if not has_local:
                    outcomes[action] = "skipped:no_local_file"
                else:
                    from .summary import summary_manager

                    await summary_manager.generate(local_path, title=str(material.get("title") or ""))
                    outcomes[action] = "queued"
            elif action == "extract_audio":
                if not has_local or material.get("type") != "video":
                    outcomes[action] = "skipped:not_local_video"
                else:
                    from .audio_extract import audio_extract_manager

                    audio_extract_manager.start("material", local_path, fmt="mp3")
                    outcomes[action] = "queued"
        except Exception as exc:  # noqa: BLE001
            outcomes[action] = f"error:{str(exc)[:80]}"
    return outcomes


async def run_rule(
    rule_id: str,
    *,
    limit: int = 10,
    ignore_seen: bool = False,
) -> Dict[str, Any]:
    rules = list_rules()
    rule = next((r for r in rules if r.get("id") == rule_id), None)
    if rule is None:
        raise ValueError("流水线规则不存在")

    from ..routers.library import collect_materials, invalidate_materials_cache

    materials = collect_materials()
    seen_map = _read_json(_seen_path(), {})
    if not isinstance(seen_map, dict):
        seen_map = {}
    seen_ids = set(seen_map.get(rule_id) or []) if not ignore_seen else set()

    matched = [
        m
        for m in materials
        if str(m.get("id") or "") not in seen_ids and _material_matches_rule(m, rule)
    ]
    matched.sort(key=lambda m: int(m.get("collected_at") or 0), reverse=True)
    batch = matched[:limit]

    processed_items: List[Dict[str, Any]] = []
    for item in batch:
        outcomes = await _execute_actions_on_material(item, rule)
        mid = str(item.get("id") or "")
        seen_ids.add(mid)
        processed_items.append(
            {
                "id": mid,
                "title": str(item.get("title") or ""),
                "outcomes": outcomes,
            }
        )

    seen_map[rule_id] = list(seen_ids)[-2000:]
    _write_json(_seen_path(), seen_map)

    now_text = _now_text()
    rule["total_runs"] = int(rule.get("total_runs") or 0) + 1
    rule["total_processed"] = int(rule.get("total_processed") or 0) + len(processed_items)
    rule["last_run_at"] = now_text
    _write_json(_rules_path(), rules)
    invalidate_materials_cache()

    run_entry = {
        "id": f"wfr_{uuid.uuid4().hex[:10]}",
        "rule_id": rule_id,
        "rule_name": rule["name"],
        "trigger": rule["trigger"],
        "matched_count": len(batch),
        "items": processed_items,
        "ran_at": now_text,
    }
    runs = list_runs(MAX_RUNS)
    runs.insert(0, run_entry)
    _write_json(_runs_path(), runs[:MAX_RUNS])
    return run_entry


def dispatch_event(trigger: str, platform: str = "") -> None:
    """异步触发所有匹配的已启用流水线（不阻塞主任务收尾）。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    rules = [
        r
        for r in list_rules()
        if r.get("enabled", True)
        and r.get("trigger") == trigger
        and (not platform or r.get("filter_platform") in ("all", platform))
    ]
    for rule in rules:
        async def _runner(rid: str = str(rule["id"])) -> None:
            try:
                await run_rule(rid, limit=10)
            except Exception as exc:  # noqa: BLE001
                utils.logger.warning(f"[Workflows] 自动触发失败 {rid}: {exc}")

        loop.create_task(_runner())
