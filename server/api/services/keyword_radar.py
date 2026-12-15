# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""关键词定时雷达监控：按周期巡检指定关键词与平台，自动去重排队采集。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from paths import RUNTIME_DIR
from tools import utils

from ..schemas import CrawlerStartRequest, CrawlerTypeEnum, LoginTypeEnum, PlatformEnum
from .crawler_manager import crawler_manager

RADAR_PATH = RUNTIME_DIR / "keyword_radar.json"
TICK_SECONDS = 60
STARTUP_DELAY_SECONDS = 20.0
MAX_RULES = 50

_SCHEDULER_TASK: Optional[asyncio.Task] = None


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_rules(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    target = path or RADAR_PATH
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and item.get("id")]


def _write_rules(rules: List[Dict[str, Any]], path: Optional[Path] = None) -> None:
    target = path or RADAR_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(rules[:MAX_RULES], handle, ensure_ascii=False, indent=2)
    os.replace(tmp, target)


def list_rules(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    return _read_rules(path)


def create_rule(
    *,
    keyword: str,
    platforms: List[str],
    interval_hours: int = 6,
    max_notes: int = 20,
    min_likes: int = 0,
    enable_media: bool = True,
    enable_comments: bool = False,
    enabled: bool = True,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    kw = (keyword or "").strip()
    if not kw:
        raise ValueError("关键词不能为空")
    plats = [str(p).strip().lower() for p in platforms if str(p).strip()]
    if not plats:
        raise ValueError("请至少选择一个监控平台")

    rules = _read_rules(path)
    rule: Dict[str, Any] = {
        "id": f"radar_{uuid.uuid4().hex[:10]}",
        "keyword": kw[:100],
        "platforms": plats,
        "interval_hours": max(1, min(168, int(interval_hours or 6))),
        "max_notes": max(1, min(100, int(max_notes or 20))),
        "min_likes": max(0, int(min_likes or 0)),
        "enable_media": bool(enable_media),
        "enable_comments": bool(enable_comments),
        "enabled": bool(enabled),
        "last_run_at": 0.0,
        "last_run_text": "",
        "created_at": _now_text(),
    }
    rules.insert(0, rule)
    _write_rules(rules, path)
    return rule


def update_rule(
    rule_id: str,
    patch: Dict[str, Any],
    path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    rules = _read_rules(path)
    for rule in rules:
        if rule.get("id") != rule_id:
            continue
        if "keyword" in patch and str(patch["keyword"] or "").strip():
            rule["keyword"] = str(patch["keyword"]).strip()[:100]
        if "platforms" in patch and isinstance(patch["platforms"], list):
            plats = [str(p).strip().lower() for p in patch["platforms"] if str(p).strip()]
            if plats:
                rule["platforms"] = plats
        if "interval_hours" in patch and patch["interval_hours"] is not None:
            rule["interval_hours"] = max(1, min(168, int(patch["interval_hours"])))
        if "max_notes" in patch and patch["max_notes"] is not None:
            rule["max_notes"] = max(1, min(100, int(patch["max_notes"])))
        if "min_likes" in patch and patch["min_likes"] is not None:
            rule["min_likes"] = max(0, int(patch["min_likes"]))
        if "enable_media" in patch and patch["enable_media"] is not None:
            rule["enable_media"] = bool(patch["enable_media"])
        if "enable_comments" in patch and patch["enable_comments"] is not None:
            rule["enable_comments"] = bool(patch["enable_comments"])
        if "enabled" in patch and patch["enabled"] is not None:
            rule["enabled"] = bool(patch["enabled"])
        _write_rules(rules, path)
        return rule
    return None


def delete_rule(rule_id: str, path: Optional[Path] = None) -> bool:
    rules = _read_rules(path)
    remaining = [r for r in rules if r.get("id") != rule_id]
    if len(remaining) == len(rules):
        return False
    _write_rules(remaining, path)
    return True


async def run_rule_now(rule_id: str, path: Optional[Path] = None) -> Dict[str, Any]:
    rules = _read_rules(path)
    target = next((r for r in rules if r.get("id") == rule_id), None)
    if target is None:
        raise ValueError("雷达规则不存在")

    enqueued: List[Dict[str, Any]] = []
    for plat in target.get("platforms") or []:
        try:
            plat_enum = PlatformEnum(plat)
            cfg = CrawlerStartRequest(
                platform=plat_enum,
                crawler_type=CrawlerTypeEnum.SEARCH,
                keywords=target["keyword"],
                login_type=LoginTypeEnum.COOKIE,
                headless="auto",
                enable_media=bool(target.get("enable_media", True)),
                enable_comments=bool(target.get("enable_comments", False)),
                max_notes_count=int(target.get("max_notes") or 20),
            )
            res = await crawler_manager.enqueue(cfg)
            enqueued.append({"platform": plat, "ok": True, "detail": res})
        except Exception as exc:  # noqa: BLE001
            enqueued.append({"platform": plat, "ok": False, "error": str(exc)[:120]})

    target["last_run_at"] = time.time()
    target["last_run_text"] = _now_text()
    _write_rules(rules, path)
    return {"rule": target, "enqueued": enqueued}


async def tick_due_rules(path: Optional[Path] = None) -> List[str]:
    """检查并触发所有到期的雷达监控规则。"""
    now = time.time()
    triggered: List[str] = []
    for rule in _read_rules(path):
        if not rule.get("enabled", True):
            continue
        interval_sec = max(1, int(rule.get("interval_hours") or 6)) * 3600
        last_run = float(rule.get("last_run_at") or 0.0)
        if last_run <= 0 or (now - last_run) >= interval_sec:
            try:
                await run_rule_now(str(rule["id"]), path=path)
                triggered.append(str(rule["id"]))
            except Exception as exc:  # noqa: BLE001
                utils.logger.warning(f"[KeywordRadar] 执行规则失败 {rule.get('id')}: {exc}")
    return triggered


async def _scheduler_loop() -> None:
    await asyncio.sleep(STARTUP_DELAY_SECONDS)
    while True:
        try:
            await tick_due_rules()
        except Exception as exc:  # noqa: BLE001
            utils.logger.warning(f"[KeywordRadar] 调度循环异常: {exc}")
        await asyncio.sleep(TICK_SECONDS)


def start_scheduler() -> None:
    global _SCHEDULER_TASK
    if _SCHEDULER_TASK is not None and not _SCHEDULER_TASK.done():
        return
    _SCHEDULER_TASK = asyncio.create_task(_scheduler_loop(), name="keyword-radar")


async def stop_scheduler() -> None:
    global _SCHEDULER_TASK
    if _SCHEDULER_TASK is None:
        return
    _SCHEDULER_TASK.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await _SCHEDULER_TASK
    _SCHEDULER_TASK = None
