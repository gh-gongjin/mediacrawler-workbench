# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import json
import os
from pathlib import Path
from typing import Optional

from ..schemas import CrawlerStartRequest
from paths import RUNTIME_DIR
from .download_settings import download_settings

RUNS_PATH = RUNTIME_DIR / "crawler_runs.json"
DEFAULT_MAX_RUNS = 500

FAILURE_REASONS = {
    "error",
    "risk_control",
    "unavailable",
    "login_required",
    "login_expired",
    "human_verification",
    "blocked",
}


def history_limit() -> int:
    try:
        value = int(download_settings.get().get("history_limit") or DEFAULT_MAX_RUNS)
    except (TypeError, ValueError):
        return DEFAULT_MAX_RUNS
    return value if value > 0 else DEFAULT_MAX_RUNS


def load_runs() -> list[dict]:
    try:
        with open(RUNS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _write_runs(runs: list[dict]) -> None:
    RUNS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = RUNS_PATH.with_name(RUNS_PATH.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(runs, handle, ensure_ascii=False)
    os.replace(temp_path, RUNS_PATH)


def record_run(progress: dict) -> None:
    run_id = str(progress.get("run_id") or "").strip()
    if not run_id:
        return
    entry = {
        "run_id": run_id,
        "started_at": progress.get("started_at"),
        "finished_at": progress.get("finished_at"),
        "platform": progress.get("platform"),
        "crawler_type": progress.get("crawler_type"),
        "save_option": progress.get("save_option"),
        "origin": progress.get("origin") or "manual",
        "account_id": progress.get("account_id") or "",
        "account_name": progress.get("account_name") or "",
        "queries": progress.get("queries") or [],
        "titles": progress.get("titles") or {},
        "targets": progress.get("targets"),
        "counts": progress.get("counts"),
        "failures": progress.get("failures") or [],
        "stopped": bool(progress.get("stopped")),
        "stop_reason": progress.get("stop_reason"),
        "stop_detail": progress.get("stop_detail"),
        "retried_headed": bool(progress.get("retried_headed")),
        "checkpoint": progress.get("checkpoint") or {},
        "settings": progress.get("settings"),
    }
    runs = [item for item in load_runs() if item.get("run_id") != run_id]
    runs.append(entry)
    runs.sort(key=lambda item: str(item.get("started_at") or ""), reverse=True)
    _write_runs(runs[: history_limit()])


def trim_runs(limit: int) -> int:
    """Drop the oldest runs beyond ``limit``; returns how many were removed."""
    runs = load_runs()
    if limit <= 0 or len(runs) <= limit:
        return 0
    _write_runs(runs[:limit])
    return len(runs) - limit


def _is_empty_attempt(run: dict) -> bool:
    """旧版手动整理「无头被拦、有头重跑」被接管的那一次：没有任何信息量。"""
    if run.get("finished_at") or run.get("stopped") or run.get("stop_reason"):
        return False
    if run.get("failures"):
        return False
    counts = run.get("counts") if isinstance(run.get("counts"), dict) else {}
    if int(counts.get("contents") or 0) + int(counts.get("comments") or 0) > 0:
        return False
    targets = run.get("targets") if isinstance(run.get("targets"), dict) else {}
    return int(targets.get("discovered_contents") or 0) == 0


def sweep_superseded() -> int:
    """删掉已被后继重跑接管的空尝试记录，返回删除条数。

    只处理手动任务：自动追更要靠 run_id 收尾，记录被删会变成「任务记录缺失」。
    判定要求同一平台 / 整理方式 / 目标存在更新的一条非空记录，否则可能把
    「服务被杀、没来得及重跑」的真实中断记录一并删掉。
    """
    runs = load_runs()
    groups: dict[tuple, list[dict]] = {}
    for run in runs:
        if str(run.get("origin") or "manual") != "manual":
            continue
        key = (
            run.get("platform"),
            run.get("crawler_type"),
            tuple(run.get("queries") or []),
        )
        groups.setdefault(key, []).append(run)

    superseded: set[str] = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        for run in group:
            if not _is_empty_attempt(run):
                continue
            started = str(run.get("started_at") or "")
            if any(
                str(other.get("started_at") or "") > started
                and not _is_empty_attempt(other)
                for other in group
            ):
                superseded.add(str(run.get("run_id") or ""))

    if not superseded:
        return 0
    _write_runs([run for run in runs if str(run.get("run_id") or "") not in superseded])
    return len(superseded)


def find_run(run_id: str) -> Optional[dict]:
    for run in load_runs():
        if str(run.get("run_id") or "") == run_id:
            return run
    return None


def delete_run(run_id: str) -> bool:
    runs = load_runs()
    remaining = [item for item in runs if item.get("run_id") != run_id]
    if len(remaining) == len(runs):
        return False
    _write_runs(remaining)
    return True


def delete_runs(run_ids: list[str]) -> int:
    target_set = {str(rid).strip() for rid in run_ids if str(rid).strip()}
    if not target_set:
        return 0
    runs = load_runs()
    remaining = [item for item in runs if str(item.get("run_id") or "") not in target_set]
    removed = len(runs) - len(remaining)
    if removed > 0:
        _write_runs(remaining)
    return removed



def build_retry_config(run: dict) -> CrawlerStartRequest:
    """Rebuild the start request of a finished run so it can be sent again."""
    crawler_type = str(run.get("crawler_type") or "").strip()
    platform = str(run.get("platform") or "").strip()
    queries = [str(item).strip() for item in (run.get("queries") or []) if str(item).strip()]
    if crawler_type not in {"search", "detail", "creator"}:
        raise ValueError("该任务缺少整理方式，无法重试")
    if not queries:
        raise ValueError("该任务没有整理目标，无法重试")

    targets = run.get("targets") if isinstance(run.get("targets"), dict) else {}
    settings = run.get("settings") if isinstance(run.get("settings"), dict) else {}

    per_unit = targets.get("max_contents_per_unit")
    max_notes = int(per_unit) if isinstance(per_unit, int) and per_unit > 0 else None
    per_content_comments = targets.get("max_comments_per_content")
    max_comments = (
        int(per_content_comments)
        if isinstance(per_content_comments, int) and per_content_comments > 0
        else None
    )

    payload = {
        "platform": platform,
        "crawler_type": crawler_type,
        "save_option": run.get("save_option") or "jsonl",
        "login_type": settings.get("login_type") or "qrcode",
        "headless": "auto",
        "enable_comments": bool(targets.get("comments_enabled", True)),
        "enable_sub_comments": bool(settings.get("enable_sub_comments", False)),
        "enable_media": bool(settings.get("enable_media", True)),
        "subtitle_langs": (
            settings.get("subtitle_langs")
            if settings.get("subtitle_langs") in ("", "zh", "zh,en", "en")
            else ""
        ),
        "start_page": int(settings.get("start_page") or 1),
        "max_notes_count": max_notes,
        "max_comments_count": max_comments,
    }

    # settings.account_id 是采集请求的原始账号值：'' 表示当时是自动轮换，
    # 重试要保持自动语义重新轮换，不能把上轮轮换出的账号钉死。旧记录没有
    # settings.account_id 字段，才退回 progress 里实际用过的账号。
    if "account_id" in settings:
        account_id = str(settings.get("account_id") or "").strip()
    else:
        account_id = str(run.get("account_id") or "").strip()
    if account_id:
        payload["account_id"] = account_id

    # 断点续爬：按 checkpoint.mode 分派。搜索按页、创作者按时间边界、详情
    # 按已处理 ID 列表，三种模式各有各的语义，不能互相套用。
    checkpoint = run.get("checkpoint") if isinstance(run.get("checkpoint"), dict) else {}
    checkpoint_mode = str(checkpoint.get("mode") or "").strip()
    if crawler_type == "search" and checkpoint_mode in {"", "search"}:
        try:
            resume_page = int(checkpoint.get("page") or 0)
            resume_index = int(checkpoint.get("keyword_index") or 0)
        except (TypeError, ValueError):
            resume_page, resume_index = 0, 0
        if resume_page >= 1:
            payload["resume_page"] = resume_page
            payload["resume_keyword_index"] = max(0, resume_index)
    elif crawler_type == "creator" and checkpoint_mode == "creator":
        try:
            boundary = int(checkpoint.get("boundary_ts") or 0)
        except (TypeError, ValueError):
            boundary = 0
        if boundary > 0:
            # 上一轮已经处理到 boundary_ts 这条作品，重试只补更旧的
            payload["creator_resume"] = "older"
            payload["creator_boundary"] = boundary
            boundary_id = str(checkpoint.get("boundary_id") or "").strip()
            if boundary_id:
                payload["creator_boundary_id"] = boundary_id[:200]
            # latest 档原本只要最新 N 条；已处理 processed 条后，重试的上限
            # 应当是剩余条数，否则会顺着更旧的方向多抓 N 条
            if targets.get("creator_scope") == "latest" and isinstance(max_notes, int) and max_notes > 0:
                try:
                    processed = max(0, int(checkpoint.get("processed") or 0))
                except (TypeError, ValueError):
                    processed = 0
                if processed > 0:
                    payload["max_notes_count"] = max(1, max_notes - processed)
    elif crawler_type == "creator":
        # 自动追更没有 checkpoint，但「只补新于上次边界」的语义记录在
        # targets.creator_resume / creator_boundary 里。重试若把它丢掉，
        # 会退化成默认的「最新 N 条」，把已整理过的旧作品整批再采一遍。
        resume_mode = str(targets.get("creator_resume") or "").strip()
        if resume_mode in {"newer", "older"}:
            try:
                boundary = int(targets.get("creator_boundary") or 0)
            except (TypeError, ValueError):
                boundary = 0
            if boundary > 0:
                payload["creator_resume"] = resume_mode
                payload["creator_boundary"] = boundary
    elif crawler_type == "detail" and checkpoint_mode == "detail":
        processed = checkpoint.get("processed_ids")
        if isinstance(processed, list):
            resume_ids = [
                str(item).strip() for item in processed if str(item).strip()
            ][:5000]
            if resume_ids:
                payload["resume_detail_ids"] = resume_ids

    joined = ",".join(queries)
    if crawler_type == "search":
        payload["keywords"] = joined
    elif crawler_type == "detail":
        payload["specified_ids"] = joined
    else:
        payload["creator_ids"] = joined
        scope = targets.get("creator_scope")
        if scope in {"latest", "all", "since"}:
            since = str(targets.get("creator_since_date") or "")
            if scope != "since" or since:
                payload["creator_scope"] = scope
                if scope == "since":
                    payload["creator_since_date"] = since
        if payload.get("creator_scope") == "all":
            # Reuse the totals the previous attempt learned so the retried run
            # has a denominator before the crawler fetches its own.
            learned = targets.get("discovered_by_creator")
            if isinstance(learned, dict):
                totals = {
                    str(key): int(value)
                    for key, value in learned.items()
                    if str(key).strip() and isinstance(value, int) and value > 0
                }
                if totals:
                    payload["creator_totals"] = totals

    return CrawlerStartRequest(**payload)


def classify(run: dict) -> str:
    """Classify a stored run; a run without finished_at was interrupted."""
    # 无头被平台拦下后自动改用有头重跑的那一次：本身没取到数据，但已经由
    # 紧随其后的新任务接管，不能再算成需要用户处理的「失败」。
    if run.get("retried_headed"):
        return "retried"
    if not run.get("finished_at"):
        return "failed"
    if run.get("stopped"):
        return "stopped"
    stop_reason = str(run.get("stop_reason") or "")
    if stop_reason in FAILURE_REASONS:
        return "failed"
    counts = run.get("counts") or {}
    total = int(counts.get("contents") or 0) + int(counts.get("comments") or 0)
    skipped = int(run.get("skipped") or 0)
    targets = run.get("targets") or {}
    creator_resume = targets.get("creator_resume") if isinstance(targets, dict) else None
    if total == 0 and skipped <= 0 and not creator_resume:
        # no_results 不算失败：平台正常应答、只是这轮没有可采内容（首页推荐流没新作品、
        # 关键词暂时无匹配都属此类）。只有确实记下了失败条目才算失败，
        # 否则「跑完了但没新增」会被染成红的，用户会以为程序挂了。
        if run.get("failures"):
            return "failed"
    return "completed"
