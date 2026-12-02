# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Automatic tracking of favorite creators.

Settings, selection and run state live in one file so they survive restarts.
A scheduler task (started with the API, stopped with it) walks the selected
creators in favorites order, running one crawl at a time. Nothing runs while
the app is closed.
"""

import asyncio
import json
import os
import random
import shutil
import threading
import time
import traceback
from pathlib import Path
from typing import Optional

from ..schemas import CrawlerStartRequest
from . import creator_favorites, notifications, platform_auth, run_history
from .crawler_manager import crawler_manager
from .login_probe import probe_login_state
from paths import RUNTIME_DIR

STATE_PATH = RUNTIME_DIR / "auto_tracking.json"

TICK_SECONDS = 15
PROBE_INTERVAL = 300
STUCK_RUN_SECONDS = 60
# 创作者之间留出冷却时间，避免连续新建会话触发平台风控
CREATOR_GAP_SECONDS = 45
INTERVAL_OPTIONS = (3, 6, 12, 24)
STATE_VERSION = 2
# 旧客户端（mac 端对话框）只认抖音一份平铺设置，读写都落在 dy 分片
PLATFORM = "dy"
SUPPORTED_PLATFORMS = ("dy", "xhs", "bili", "wb", "ks", "zhihu", "tt")
# 只有这些平台的创作者列表支持按时间边界续采，其余走 latest + 本地去重
RESUME_PLATFORMS = ("dy", "xhs", "bili", "wb")
RISK_BACKOFF_STRIKES = 2
RISK_BACKOFF_SECONDS = 6 * 3600

PLATFORM_NAMES = {
    "dy": "抖音",
    "xhs": "小红书",
    "bili": "B站",
    "wb": "微博",
    "ks": "快手",
    "zhihu": "知乎",
    "tt": "头条",
}

DEFAULT_PLATFORM_SETTINGS = {
    "interval_hours": 6,
    "per_creator": 15,
    "comments_enabled": False,
    "comments_count": 10,
    "media_enabled": True,
}

DEFAULT_SETTINGS = {
    "enabled": False,
    "per_platform": {
        platform: dict(DEFAULT_PLATFORM_SETTINGS) for platform in SUPPORTED_PLATFORMS
    },
}

FAILURE_REASONS = {
    "risk_control",
    "unavailable",
    "error",
    "login_required",
    "human_verification",
    "interrupted",
}

_STATE_LOCK = threading.RLock()


def _now() -> float:
    return time.time()


def _jittered_interval(hours: float) -> float:
    """±15% 抖动，避免多台机器每天同一时刻一起打平台。"""
    return max(60.0, hours * 3600 * random.uniform(0.85, 1.15))


def _empty_runtime() -> dict:
    return {
        "last_run_at": 0.0,
        # 旧字段镜像：本轮最早到期的平台时间 / 是否有平台因登录暂停
        "next_run_at": 0.0,
        "next_run_at_by_platform": {},
        "cycle_active": False,
        "cycle_started_at": 0.0,
        "cycle_total": 0,
        "last_cycle_at": 0.0,
        "queue": [],
        "current": None,
        "failures": {},
        "login_paused": False,
        "login_checked_at": 0.0,
        "login_checked_at_by_platform": {},
        "platform_paused": {},
        "risk_backoff": {},
    }


def _empty_state() -> dict:
    return {
        "version": STATE_VERSION,
        "settings": {
            "enabled": False,
            "per_platform": {
                platform: dict(DEFAULT_PLATFORM_SETTINGS)
                for platform in SUPPORTED_PLATFORMS
            },
        },
        "creators": [],
        "runtime": _empty_runtime(),
    }


def _number(value, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _platform_name(value) -> str:
    platform = str(value or "").strip().lower()
    return platform if platform in SUPPORTED_PLATFORMS else ""


def _platform_label(platform: str) -> str:
    return PLATFORM_NAMES.get(platform, platform)


def _creator(value) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    platform = _platform_name(value.get("platform") or PLATFORM)
    creator_id = str(value.get("creator_id") or "").strip()
    if not platform or not creator_id:
        return None
    return {"platform": platform, "creator_id": creator_id}


def _creator_list(value) -> list[dict]:
    items: list[dict] = []
    seen: set[tuple[str, str]] = set()
    if not isinstance(value, list):
        return items
    for raw in value:
        entry = _creator(raw)
        if entry is None:
            continue
        key = (entry["platform"], entry["creator_id"])
        if key in seen:
            continue
        seen.add(key)
        items.append(entry)
    return items


def _platform_settings_from_store(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    settings = dict(DEFAULT_PLATFORM_SETTINGS)
    interval = raw.get("interval_hours")
    if isinstance(interval, int) and not isinstance(interval, bool) and interval in INTERVAL_OPTIONS:
        settings["interval_hours"] = interval
    per_creator = raw.get("per_creator")
    if isinstance(per_creator, int) and not isinstance(per_creator, bool) and 1 <= per_creator <= 200:
        settings["per_creator"] = per_creator
    settings["comments_enabled"] = raw.get("comments_enabled") is True
    comments_count = raw.get("comments_count")
    if isinstance(comments_count, int) and not isinstance(comments_count, bool) and 1 <= comments_count <= 1000:
        settings["comments_count"] = comments_count
    settings["media_enabled"] = raw.get("media_enabled") is True
    return settings


def _settings_from_store(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    per_platform = {
        platform: dict(DEFAULT_PLATFORM_SETTINGS)
        for platform in SUPPORTED_PLATFORMS
    }
    raw_platform = raw.get("per_platform")
    has_dy_shard = False
    if isinstance(raw_platform, dict):
        for platform, entry in raw_platform.items():
            name = _platform_name(platform)
            if name:
                per_platform[name] = _platform_settings_from_store(entry)
                has_dy_shard = has_dy_shard or name == PLATFORM
    # v1 文件没有 per_platform，平铺字段整体搬到 dy 分片
    if not has_dy_shard:
        per_platform[PLATFORM] = _platform_settings_from_store(raw)
    return {"enabled": raw.get("enabled") is True, "per_platform": per_platform}


def _platform_settings_from_payload(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    interval = raw.get("interval_hours", DEFAULT_PLATFORM_SETTINGS["interval_hours"])
    if isinstance(interval, bool) or not isinstance(interval, int) or interval not in INTERVAL_OPTIONS:
        raise ValueError("整理间隔只能选择 3、6、12 或 24 小时")
    per_creator = raw.get("per_creator", DEFAULT_PLATFORM_SETTINGS["per_creator"])
    if isinstance(per_creator, bool) or not isinstance(per_creator, int) or not 1 <= per_creator <= 200:
        raise ValueError("每位创作者的数量需要在 1 到 200 之间")
    comments_count = raw.get("comments_count", DEFAULT_PLATFORM_SETTINGS["comments_count"])
    if (
        isinstance(comments_count, bool)
        or not isinstance(comments_count, int)
        or not 1 <= comments_count <= 1000
    ):
        raise ValueError("评论数量需要在 1 到 1000 之间")
    return {
        "interval_hours": interval,
        "per_creator": per_creator,
        "comments_enabled": raw.get("comments_enabled") is True,
        "comments_count": comments_count,
        "media_enabled": raw.get("media_enabled") is True,
    }


def _settings_from_payload(value) -> dict:
    """Parse one save request into an enabled flag plus per-platform settings shards.

    A payload with ``per_platform`` only touches the platforms it names; the old
    flat payload (mac client) is treated as the douyin shard.
    """
    raw = value if isinstance(value, dict) else {}
    updates: dict[str, dict] = {}
    raw_platform = raw.get("per_platform")
    if isinstance(raw_platform, dict) and raw_platform:
        for platform, entry in raw_platform.items():
            name = _platform_name(platform)
            if not name:
                raise ValueError(f"暂不支持自动跟踪该平台：{platform}")
            updates[name] = _platform_settings_from_payload(entry)
    else:
        updates[PLATFORM] = _platform_settings_from_payload(raw)
    return {"enabled": raw.get("enabled") is True, "per_platform": updates}


def _platform_settings(settings: dict, platform: str) -> dict:
    merged = dict(DEFAULT_PLATFORM_SETTINGS)
    entry = (settings.get("per_platform") or {}).get(platform)
    if isinstance(entry, dict):
        for key in DEFAULT_PLATFORM_SETTINGS:
            if key in entry:
                merged[key] = entry[key]
    return merged


def _settings_snapshot(settings: dict) -> dict:
    """Legacy flat fields mirror the douyin shard; new clients read per_platform."""
    flat = _platform_settings(settings, PLATFORM)
    return {
        "enabled": settings.get("enabled") is True,
        **flat,
        "per_platform": {
            platform: _platform_settings(settings, platform)
            for platform in SUPPORTED_PLATFORMS
        },
    }


def _failure(value) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    reason = str(value.get("reason") or "error")
    if reason not in FAILURE_REASONS:
        reason = "error"
    return {
        "reason": reason,
        "detail": str(value.get("detail") or "")[:500],
        "at": _number(value.get("at")),
    }


def _pause_entry(value) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    reason = str(value.get("reason") or "").strip()
    if not reason:
        return None
    if reason not in {"login_required", "risk_control"}:
        reason = "login_required"
    return {
        "reason": reason,
        "detail": str(value.get("detail") or "")[:500],
        "until": _number(value.get("until")),
    }


def _backoff_entry(value) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    strikes = value.get("strikes")
    if isinstance(strikes, bool) or not isinstance(strikes, int) or strikes < 0:
        strikes = 0
    return {"strikes": strikes, "until": _number(value.get("until"))}


def _normalize_epoch_map(value) -> dict[str, float]:
    result: dict[str, float] = {}
    if not isinstance(value, dict):
        return result
    for platform, raw in value.items():
        name = _platform_name(platform)
        if not name:
            continue
        seconds = _number(raw)
        if seconds > 0:
            result[name] = seconds
    return result


def _normalize_state(data) -> dict:
    """Accept both v1 (flat, douyin only) and v2 (per-platform) state files."""
    raw = data if isinstance(data, dict) else {}
    state = _empty_state()
    state["settings"] = _settings_from_store(raw.get("settings"))
    state["creators"] = _creator_list(raw.get("creators"))

    runtime_raw = raw.get("runtime") if isinstance(raw.get("runtime"), dict) else {}
    runtime = state["runtime"]
    for key in ("last_run_at", "cycle_started_at", "last_cycle_at"):
        runtime[key] = _number(runtime_raw.get(key))
    runtime["cycle_active"] = runtime_raw.get("cycle_active") is True
    cycle_total = runtime_raw.get("cycle_total")
    if isinstance(cycle_total, int) and not isinstance(cycle_total, bool) and cycle_total >= 0:
        runtime["cycle_total"] = cycle_total
    runtime["queue"] = _creator_list(runtime_raw.get("queue"))
    current = runtime_raw.get("current")
    if isinstance(current, dict):
        entry = _creator(current)
        if entry is not None:
            entry["run_id"] = str(current.get("run_id") or "")
            entry["started_at"] = _number(current.get("started_at"))
            entry["idle_since"] = _number(current.get("idle_since"))
            runtime["current"] = entry
    failures_raw = runtime_raw.get("failures")
    if isinstance(failures_raw, dict):
        failures = {}
        for key, value in failures_raw.items():
            failure = _failure(value)
            if failure is not None and isinstance(key, str) and key:
                failures[key] = failure
        runtime["failures"] = failures

    next_map = _normalize_epoch_map(runtime_raw.get("next_run_at_by_platform"))
    if next_map:
        runtime["next_run_at_by_platform"] = next_map
    else:
        # v1 的标量 next_run_at 属于抖音分片
        legacy_next = _number(runtime_raw.get("next_run_at"))
        if legacy_next > 0:
            runtime["next_run_at_by_platform"][PLATFORM] = legacy_next

    checked_map = _normalize_epoch_map(
        runtime_raw.get("login_checked_at_by_platform")
    )
    if checked_map:
        runtime["login_checked_at_by_platform"] = checked_map
    else:
        legacy_checked = _number(runtime_raw.get("login_checked_at"))
        if legacy_checked > 0:
            runtime["login_checked_at_by_platform"][PLATFORM] = legacy_checked

    paused_raw = runtime_raw.get("platform_paused")
    if isinstance(paused_raw, dict):
        for platform, entry in paused_raw.items():
            name = _platform_name(platform)
            parsed = _pause_entry(entry)
            if name and parsed is not None:
                runtime["platform_paused"][name] = parsed
    elif runtime_raw.get("login_paused") is True:
        runtime["platform_paused"][PLATFORM] = {
            "reason": "login_required",
            "detail": "",
            "until": 0.0,
        }

    backoff_raw = runtime_raw.get("risk_backoff")
    if isinstance(backoff_raw, dict):
        for platform, entry in backoff_raw.items():
            name = _platform_name(platform)
            parsed = _backoff_entry(entry)
            if name and parsed is not None:
                runtime["risk_backoff"][name] = parsed

    _sync_legacy_runtime(runtime)
    return state


def _sync_legacy_runtime(runtime: dict) -> None:
    """Keep the v1 scalar mirrors populated for old clients and old call sites."""
    next_map = runtime.get("next_run_at_by_platform") or {}
    due = [value for value in next_map.values() if value and value > 0]
    runtime["next_run_at"] = min(due) if due else 0.0
    paused = runtime.get("platform_paused") or {}
    runtime["login_paused"] = any(
        entry.get("reason") == "login_required" for entry in paused.values()
    )
    checked = runtime.get("login_checked_at_by_platform") or {}
    runtime["login_checked_at"] = max(checked.values()) if checked else 0.0


def _backup_state_file() -> None:
    backup = STATE_PATH.with_name(STATE_PATH.name + ".v1.bak")
    if backup.exists() or not STATE_PATH.exists():
        return
    shutil.copy2(STATE_PATH, backup)


def _read_state() -> dict:
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return _empty_state()
    if not isinstance(data, dict):
        return _empty_state()
    legacy = not (
        isinstance(data.get("version"), int)
        and not isinstance(data.get("version"), bool)
        and data.get("version") >= STATE_VERSION
    )
    state = _normalize_state(data)
    if legacy:
        # 迁移幂等：写回 v2 后 version 命中，下次启动不再复制备份
        try:
            _backup_state_file()
            _write_state(state)
        except OSError:
            traceback.print_exc()
    return state


def _write_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, STATE_PATH)


def _mutate(apply_fn):
    """Apply one synchronous change to the freshest state on disk."""
    with _STATE_LOCK:
        state = _read_state()
        result = apply_fn(state)
        _write_state(state)
        return result


def load_state() -> dict:
    with _STATE_LOCK:
        return _read_state()


def _key(entry: dict) -> str:
    return f"{entry['platform']}:{entry['creator_id']}"


def _favorite_meta() -> dict[tuple[str, str], dict]:
    return {
        (str(item.get("platform") or ""), str(item.get("creator_id") or "")): item
        for item in creator_favorites.load_favorites()
        if item.get("platform") in SUPPORTED_PLATFORMS
    }


def _enrich(entry: dict, meta: dict[tuple[str, str], dict]) -> dict:
    favorite = meta.get((entry["platform"], entry["creator_id"])) or {}
    return {
        "platform": entry["platform"],
        "creator_id": entry["creator_id"],
        "nickname": str(favorite.get("nickname") or ""),
        "unique_id": str(favorite.get("unique_id") or ""),
        "avatar": str(favorite.get("avatar") or ""),
    }


def snapshot() -> dict:
    state = load_state()
    meta = _favorite_meta()
    settings = state["settings"]
    runtime = state["runtime"]
    creators = state["creators"]
    selected_keys = {_key(item) for item in creators}

    current = runtime["current"]
    queue = runtime["queue"]
    cycle_total = int(runtime["cycle_total"])
    in_flight = 1 if current else 0
    cycle_done = max(0, cycle_total - len(queue) - in_flight) if cycle_total else 0

    current_payload = None
    if current is not None:
        current_payload = _enrich(current, meta) | {
            "run_id": current["run_id"],
            "started_at": current["started_at"],
        }

    failures = {
        key: value
        for key, value in runtime["failures"].items()
        if key in selected_keys
        # 只有真正因登录失效暂停时才谈得上「重新登录」；恢复或关闭后残留的标记不再展示。
        and (runtime["login_paused"] or value["reason"] != "login_required")
    }

    selected_platforms = {item["platform"] for item in creators}
    paused = {
        platform: dict(entry)
        for platform, entry in runtime["platform_paused"].items()
        if platform in selected_platforms
    }
    backoff = {
        platform: dict(entry)
        for platform, entry in runtime["risk_backoff"].items()
        if platform in selected_platforms and entry.get("strikes")
    }

    return {
        "settings": _settings_snapshot(settings),
        "creators": [_enrich(item, meta) for item in creators],
        "runtime": {
            "last_run_at": runtime["last_run_at"],
            "next_run_at": runtime["next_run_at"],
            "next_run_at_by_platform": {
                platform: value
                for platform, value in runtime["next_run_at_by_platform"].items()
                if platform in selected_platforms and value > 0
            },
            "cycle_active": runtime["cycle_active"],
            "cycle_total": cycle_total,
            "cycle_done": cycle_done,
            "current": current_payload,
            "queue": [_enrich(item, meta) for item in queue],
            "failures": failures,
            "login_paused": runtime["login_paused"],
            "platform_paused": paused,
            "risk_backoff": backoff,
        },
    }


def _resolve_scope(platform_scope, shard_keys: list[str]) -> tuple[str, ...]:
    """Which platform shards a save request replaces.

    Legacy payloads (no ``per_platform``) only replace douyin, so saving from an
    old mac dialog never wipes xiaohongshu / bilibili tracking.
    """
    scope = str(platform_scope or "").strip().lower()
    if scope:
        if scope == "all":
            return SUPPORTED_PLATFORMS
        name = _platform_name(scope)
        if not name:
            raise ValueError(f"暂不支持自动跟踪该平台：{scope}")
        return (name,)
    if shard_keys:
        # 无 scope 时最多替换 payload 点名的分片；只有显式 scope=all 才整体替换
        return tuple(shard_keys)
    return (PLATFORM,)


def update_tracking(
    settings_payload: dict,
    creators_payload: list[tuple[str, str]],
    platform_scope: Optional[str] = None,
) -> dict:
    parsed = _settings_from_payload(settings_payload)
    scope = _resolve_scope(platform_scope, list(parsed["per_platform"]))
    raw_settings = settings_payload if isinstance(settings_payload, dict) else {}
    has_shards = isinstance(raw_settings.get("per_platform"), dict) and bool(
        raw_settings.get("per_platform")
    )
    if len(scope) == 1 and not has_shards and scope[0] != PLATFORM:
        # 显式 scope + 旧平铺设置：平铺值属于被保存的那个平台
        parsed["per_platform"] = {
            scope[0]: parsed["per_platform"].pop(PLATFORM, dict(DEFAULT_PLATFORM_SETTINGS))
        }
    full_replace = scope == SUPPORTED_PLATFORMS

    favorites = {
        (str(item.get("platform") or ""), str(item.get("creator_id") or ""))
        for item in creator_favorites.load_favorites()
    }
    selected: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for platform, creator_id in creators_payload:
        platform = _platform_name(platform) or str(platform or "").strip()
        creator_id = str(creator_id or "").strip()
        if not creator_id:
            continue
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"暂不支持自动跟踪该平台：{platform}")
        if not full_replace and platform not in scope:
            # 分片保存不覆盖其他平台的创作者选择
            continue
        key = (platform, creator_id)
        if key not in favorites:
            raise ValueError(f"有{_platform_label(platform)}创作者不在收藏中，请刷新后重试")
        if key in seen:
            continue
        seen.add(key)
        selected.append({"platform": platform, "creator_id": creator_id})

    def apply(state: dict) -> None:
        was_enabled = state["settings"]["enabled"] is True
        merged_platforms = dict(state["settings"]["per_platform"])
        merged_platforms.update(parsed["per_platform"])
        state["settings"] = {
            "enabled": parsed["enabled"],
            "per_platform": merged_platforms,
        }

        if full_replace:
            merged = selected
        else:
            keep = [item for item in state["creators"] if item["platform"] not in scope]
            merged = keep + selected
        state["creators"] = merged
        if parsed["enabled"] and not merged:
            raise ValueError("至少选择一个创作者后再开启自动跟踪")

        runtime = state["runtime"]
        selected_keys = {_key(item) for item in merged}
        scope_set = set(scope)
        runtime["queue"] = [
            item for item in runtime["queue"] if _key(item) in selected_keys
        ]
        runtime["failures"] = {
            key: value
            for key, value in runtime["failures"].items()
            if key in selected_keys
        }

        if not parsed["enabled"]:
            runtime["queue"] = []
            runtime["cycle_active"] = False
            runtime["cycle_total"] = 0
            runtime["next_run_at_by_platform"] = {}
            runtime["platform_paused"] = {}
            runtime["risk_backoff"] = {}
            runtime["failures"] = {
                key: value
                for key, value in runtime["failures"].items()
                if value["reason"] != "login_required"
            }
            _sync_legacy_runtime(runtime)
            return

        selected_platforms = {item["platform"] for item in merged}
        next_map = {
            platform: value
            for platform, value in runtime["next_run_at_by_platform"].items()
            if platform in selected_platforms
        }
        now = _now()
        checked = runtime["login_checked_at_by_platform"]
        for platform in selected_platforms:
            if not was_enabled or next_map.get(platform, 0.0) <= 0:
                next_map[platform] = now
            if platform in scope_set:
                checked[platform] = 0.0
        runtime["next_run_at_by_platform"] = next_map

        if not was_enabled or runtime["login_paused"]:
            # Re-check the saved login before the first run after enabling or
            # after the user says they logged in again.
            for platform in scope_set:
                checked[platform] = 0.0
        if not runtime["login_paused"]:
            # 重新开启/保存设置时会重新校验登录，旧一轮留下的「需重新登录」标记作废。
            runtime["failures"] = {
                key: value
                for key, value in runtime["failures"].items()
                if value["reason"] != "login_required"
            }
        _sync_legacy_runtime(runtime)

    _mutate(apply)
    return snapshot()


def forget_creator(platform: str, creator_id: str) -> None:
    """Drop a deleted favorite from the tracking selection and runtime state."""
    creator_id = str(creator_id or "").strip()
    if not creator_id:
        return

    def apply(state: dict) -> None:
        state["creators"] = [
            item
            for item in state["creators"]
            if not (item["platform"] == platform and item["creator_id"] == creator_id)
        ]
        runtime = state["runtime"]
        key = f"{platform}:{creator_id}"
        runtime["queue"] = [
            item
            for item in runtime["queue"]
            if not (item["platform"] == platform and item["creator_id"] == creator_id)
        ]
        runtime["failures"].pop(key, None)
        still_selected = {item["platform"] for item in state["creators"]}
        if platform not in still_selected:
            runtime["next_run_at_by_platform"].pop(platform, None)
            runtime["login_checked_at_by_platform"].pop(platform, None)
            runtime["platform_paused"].pop(platform, None)
            runtime["risk_backoff"].pop(platform, None)
        if state["settings"]["enabled"] and not state["creators"]:
            state["settings"]["enabled"] = False
            runtime["queue"] = []
            runtime["cycle_active"] = False
            runtime["cycle_total"] = 0
            runtime["next_run_at_by_platform"] = {}
            runtime["platform_paused"] = {}
            runtime["risk_backoff"] = {}
        _sync_legacy_runtime(runtime)

    _mutate(apply)


def _published_seconds(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    number = int(value)
    return number // 1000 if number > 1_000_000_000_000 else number


def local_boundary(platform: str, creator_id: str) -> Optional[dict]:
    """Newest locally collected post of one creator, as a resume point."""
    creator_hash = creator_favorites.get_creator_hash(platform, creator_id)
    if not creator_hash:
        return None
    from ..routers.data import _collect_records

    notes = _collect_records().get("note") or {}
    best_seconds = 0
    best_id = ""
    for item in notes.values():
        if item.get("platform") != platform:
            continue
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        if str(raw.get("creator_hash") or "").strip().lower() != creator_hash:
            continue
        seconds = _published_seconds(item.get("published_at"))
        if seconds > best_seconds:
            best_seconds = seconds
            best_id = str(item.get("id") or "")
    if best_seconds <= 0:
        return None
    return {"creator_boundary": best_seconds, "creator_boundary_id": best_id}


def build_run_config(
    platform: str,
    creator_id: str,
    settings: dict,
    boundary: Optional[dict] = None,
) -> CrawlerStartRequest:
    payload = {
        "platform": platform,
        "crawler_type": "creator",
        "creator_ids": creator_id,
        "save_option": "jsonl",
        "enable_comments": bool(settings["comments_enabled"]),
        "enable_sub_comments": False,
        "enable_media": bool(settings["media_enabled"]),
        "headless": "headless",
        "max_notes_count": int(settings["per_creator"]),
        "origin": "auto",
    }
    if settings["comments_enabled"]:
        payload["max_comments_count"] = int(settings["comments_count"])
    if boundary and platform in RESUME_PLATFORMS:
        payload["creator_resume"] = "newer"
        payload["creator_boundary"] = int(boundary["creator_boundary"])
        payload["creator_boundary_id"] = str(boundary.get("creator_boundary_id") or "")
    else:
        # 没有续采能力的平台按最新一批采集，重复项靠本地去重
        payload["creator_scope"] = "latest"
    return CrawlerStartRequest(**payload)


def _manager_busy() -> bool:
    """任一平台在跑都算忙：自动跟踪一轮内的创作者可能跨平台。"""
    return crawler_manager.is_running()


def _failure_entry(reason: str, detail: str, now: float) -> dict:
    return {"reason": reason, "detail": detail[:500], "at": now}


def _set_failure(state: dict, key: str, reason: str, detail: str, now: float) -> None:
    state["runtime"]["failures"][key] = _failure_entry(reason, detail, now)


def _pause_platform(
    state: dict,
    now: float,
    platform: str,
    reason: str,
    detail: str,
    until: float = 0.0,
) -> bool:
    """Pause one platform without touching the others.

    Returns True only on the first pause of that incident so callers can emit
    exactly one notification instead of one per probe tick.
    """
    runtime = state["runtime"]
    previous = runtime["platform_paused"].get(platform) or {}
    newly_paused = not (
        previous.get("reason") == reason and float(previous.get("until") or 0) == until
    )
    pending = [
        item for item in runtime["queue"] if item["platform"] == platform
    ]
    runtime["platform_paused"][platform] = {
        "reason": reason,
        "detail": detail[:500],
        "until": until,
    }
    runtime["queue"] = [
        item for item in runtime["queue"] if item["platform"] != platform
    ]
    runtime["next_run_at_by_platform"][platform] = until
    runtime["login_checked_at_by_platform"][platform] = now
    current = runtime["current"]
    if current is not None and current["platform"] == platform:
        _set_failure(state, _key(current), reason, detail, now)
    if reason == "login_required":
        for item in pending:
            _set_failure(state, _key(item), reason, detail, now)
    if not runtime["queue"]:
        runtime["cycle_active"] = False
        runtime["cycle_total"] = 0
    _sync_legacy_runtime(runtime)
    return newly_paused


def _notify_platform_paused(
    platform: str, reason: str, detail: str = "", until: float = 0.0
) -> None:
    label = _platform_label(platform)
    if reason == "risk_control":
        when = (
            time.strftime("%m-%d %H:%M", time.localtime(until))
            if until > 0
            else ""
        )
        notifications.emit(
            type="tracking.risk_paused",
            category="crawl",
            level="warn",
            title_key="notification.trackingRiskPaused.title",
            title_params={"platform": label},
            body_key="notification.trackingRiskPaused.body",
            body_params={"platform": label, "time": when},
            detail=detail,
            dedupe_key=f"tracking:{platform}:risk_paused:{int(until)}",
            origin="auto",
            toast=True,
        )
        return
    notifications.emit(
        type="tracking.login_paused",
        category="account",
        level="warn",
        title_key="notification.trackingLoginPaused.title",
        title_params={"platform": label},
        body_key="notification.trackingLoginPaused.body",
        body_params={"platform": label},
        detail=detail,
        dedupe_key=f"tracking:{platform}:login_paused",
        action={"kind": "platform_login", "ref": platform},
        origin="auto",
        toast=True,
    )


async def _probe_login(platform: str) -> bool:
    # 平台配置里存了 Cookie 就直接复用，不必再探浏览器的登录态
    if platform_auth.get_cookies(platform):
        return True
    try:
        return await probe_login_state(platform)
    except Exception:
        return False


async def _maybe_close_tracking_browser() -> None:
    """Close the Chrome kept alive by the current auto-tracking cycle."""
    from tools.cdp_browser import TRACKING_BROWSER_MARKER, close_tracking_browser

    if not TRACKING_BROWSER_MARKER.exists():
        return
    await asyncio.to_thread(close_tracking_browser)


async def shutdown_browser() -> None:
    await _maybe_close_tracking_browser()


class AutoTrackingScheduler:
    def __init__(self, tick_seconds: float = TICK_SECONDS):
        self.tick_seconds = tick_seconds
        self._task: Optional[asyncio.Task] = None
        self._tick_lock = asyncio.Lock()

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                traceback.print_exc()
            await asyncio.sleep(self.tick_seconds)

    async def tick(self) -> None:
        async with self._tick_lock:
            await self._tick()

    async def _tick(self) -> None:
        state = load_state()
        runtime = state["runtime"]
        current = runtime["current"]

        if current is not None:
            if _manager_busy():
                return
            run = run_history.find_run(current["run_id"]) if current["run_id"] else None
            if run is not None and not run.get("finished_at"):
                idle_since = current.get("idle_since") or 0.0
                now = _now()
                if not idle_since:
                    _mutate(lambda s: self._mark_idle_since(s, current["run_id"]))
                    return
                if now - idle_since < STUCK_RUN_SECONDS:
                    return
            await self._finalize_current(current)
            state = load_state()
            runtime = state["runtime"]
            if not runtime["cycle_active"]:
                await _maybe_close_tracking_browser()
            if not state["settings"]["enabled"]:
                return

        if _manager_busy():
            return

        settings = state["settings"]
        if not settings["enabled"] or not state["creators"]:
            if runtime["current"] is None and not _manager_busy():
                await _maybe_close_tracking_browser()
            return

        now = _now()
        await self._resume_paused_platforms(now)
        state = load_state()
        runtime = state["runtime"]
        settings = state["settings"]

        if not runtime["cycle_active"]:
            if not self._has_due_platform(state, now):
                return
            _mutate(lambda s: self._begin_cycle(s, now))
            state = load_state()
            runtime = state["runtime"]
            if not runtime["cycle_active"]:
                return

        if not runtime["queue"]:
            _mutate(lambda s: self._end_cycle(s, _now()))
            await _maybe_close_tracking_browser()
            return

        creator = None
        for item in runtime["queue"]:
            if not self._platform_blocked(state, item["platform"], now):
                creator = item
                break
        if creator is None:
            _mutate(lambda s: self._end_cycle(s, now))
            await _maybe_close_tracking_browser()
            return

        platform = creator["platform"]
        favorite_ids = {
            item["creator_id"] for item in creator_favorites.load_favorites(platform)
        }
        if creator["creator_id"] not in favorite_ids:
            _mutate(lambda s: self._drop_queue_item(s, creator))
            return

        checked = runtime["login_checked_at_by_platform"].get(platform, 0.0)
        if now - checked >= PROBE_INTERVAL:
            if not await _probe_login(platform):
                detail = (
                    f"{_platform_label(platform)}登录态已失效，"
                    "请在「系统管理 › 平台配置」重新登录，或在整理页扫码登录"
                )
                newly_paused = _mutate(
                    lambda s: _pause_platform(
                        s, now, platform, "login_required", detail
                    )
                )
                if newly_paused:
                    _notify_platform_paused(platform, "login_required", detail)
                if not load_state()["runtime"]["cycle_active"]:
                    await _maybe_close_tracking_browser()
                return

            def mark_checked(state: dict) -> None:
                state["runtime"]["login_checked_at_by_platform"][platform] = now
                _sync_legacy_runtime(state["runtime"])

            _mutate(mark_checked)
            state = load_state()
            runtime = state["runtime"]

        if runtime["last_run_at"] and now - runtime["last_run_at"] < CREATOR_GAP_SECONDS:
            return

        boundary = None
        if platform in RESUME_PLATFORMS:
            try:
                boundary = await asyncio.to_thread(
                    local_boundary, platform, creator["creator_id"]
                )
            except Exception:
                boundary = None

        platform_settings = _platform_settings(settings, platform)
        config = build_run_config(
            platform, creator["creator_id"], platform_settings, boundary
        )
        if not await crawler_manager.start(config):
            return

        # 跨平台并发时全局 primary 未必是本平台，直接读本平台的进度
        progress = crawler_manager.get(config.platform.value).get_status().get("progress") or {}
        run_id = str(progress.get("run_id") or "")
        started_at = _now()
        _mutate(lambda s: self._begin_run(s, creator, run_id, started_at))

    async def _resume_paused_platforms(self, now: float) -> None:
        """Probe / cool down each paused platform independently."""
        state = load_state()
        paused = dict(state["runtime"]["platform_paused"])
        if not paused:
            return
        for platform, entry in paused.items():
            reason = str(entry.get("reason") or "")
            until = _number(entry.get("until"))
            if until > now:
                continue
            if reason == "login_required":
                checked = state["runtime"]["login_checked_at_by_platform"].get(
                    platform, 0.0
                )
                if now - checked < PROBE_INTERVAL:
                    continue
                if not await _probe_login(platform):
                    def mark_failed(state: dict, platform=platform) -> None:
                        state["runtime"]["login_checked_at_by_platform"][platform] = now
                        _sync_legacy_runtime(state["runtime"])

                    _mutate(mark_failed)
                    continue

            def resume(state: dict, platform=platform) -> None:
                runtime = state["runtime"]
                runtime["platform_paused"].pop(platform, None)
                runtime["risk_backoff"].pop(platform, None)
                runtime["next_run_at_by_platform"][platform] = now
                runtime["login_checked_at_by_platform"][platform] = now
                runtime["failures"] = {
                    key: value
                    for key, value in runtime["failures"].items()
                    if not (
                        value.get("reason") == "login_required"
                        and key.startswith(f"{platform}:")
                    )
                }
                _sync_legacy_runtime(runtime)

            _mutate(resume)

    def _has_due_platform(self, state: dict, now: float) -> bool:
        runtime = state["runtime"]
        for platform in {item["platform"] for item in state["creators"]}:
            if self._platform_blocked(state, platform, now):
                continue
            if self._next_run(runtime, platform) <= now:
                return True
        return False

    @staticmethod
    def _next_run(runtime: dict, platform: str) -> float:
        return _number(runtime["next_run_at_by_platform"].get(platform))

    @staticmethod
    def _platform_blocked(state: dict, platform: str, now: float) -> bool:
        runtime = state["runtime"]
        paused = runtime["platform_paused"].get(platform)
        if paused:
            until = _number(paused.get("until"))
            if until <= 0 or until > now:
                return True
        backoff = runtime["risk_backoff"].get(platform)
        if backoff and _number(backoff.get("until")) > now:
            return True
        return False

    def _mark_idle_since(self, state: dict, run_id: str) -> None:
        current = state["runtime"]["current"]
        if current is not None and current["run_id"] == run_id and not current["idle_since"]:
            current["idle_since"] = _now()

    def _begin_cycle(self, state: dict, now: float) -> None:
        runtime = state["runtime"]
        selected = {_key(item) for item in state["creators"]}
        queue: list[dict] = []
        due_platforms: set[str] = set()
        for item in creator_favorites.load_favorites():
            platform = str(item.get("platform") or "")
            if platform not in SUPPORTED_PLATFORMS:
                continue
            entry = {
                "platform": platform,
                "creator_id": str(item.get("creator_id") or ""),
            }
            if _key(entry) not in selected:
                continue
            if self._platform_blocked(state, platform, now):
                continue
            if self._next_run(runtime, platform) > now:
                continue
            queue.append(entry)
            due_platforms.add(platform)
        runtime["queue"] = queue
        runtime["cycle_active"] = bool(queue)
        runtime["cycle_started_at"] = now if queue else 0.0
        runtime["cycle_total"] = len(queue)
        if not queue:
            # 平台到期但收藏里找不到创作者：按正常间隔顺延，避免每个 tick 空转
            for platform in due_platforms:
                self._schedule_platform_next(state, platform, now)
        _sync_legacy_runtime(runtime)

    def _end_cycle(self, state: dict, now: float) -> None:
        runtime = state["runtime"]
        if not runtime["cycle_active"]:
            return
        runtime["cycle_active"] = False
        runtime["last_cycle_at"] = now
        for platform in {item["platform"] for item in state["creators"]}:
            if platform in runtime["platform_paused"]:
                continue
            if self._next_run(runtime, platform) <= now:
                self._schedule_platform_next(state, platform, now)
        _sync_legacy_runtime(runtime)

    def _schedule_platform_next(self, state: dict, platform: str, now: float) -> None:
        runtime = state["runtime"]
        settings = state["settings"]
        enabled_platforms = {item["platform"] for item in state["creators"]}
        if not settings["enabled"] or platform not in enabled_platforms:
            runtime["next_run_at_by_platform"].pop(platform, None)
            return
        platform_settings = _platform_settings(settings, platform)
        runtime["next_run_at_by_platform"][platform] = (
            now + _jittered_interval(platform_settings["interval_hours"])
        )

    def _drop_queue_item(self, state: dict, creator: dict) -> None:
        key = _key(creator)
        state["runtime"]["queue"] = [
            item for item in state["runtime"]["queue"] if _key(item) != key
        ]

    def _begin_run(
        self, state: dict, creator: dict, run_id: str, started_at: float
    ) -> None:
        runtime = state["runtime"]
        key = _key(creator)
        for index, item in enumerate(runtime["queue"]):
            if _key(item) == key:
                runtime["queue"].pop(index)
                break
        runtime["current"] = {
            "platform": creator["platform"],
            "creator_id": creator["creator_id"],
            "run_id": run_id,
            "started_at": started_at,
            "idle_since": 0.0,
        }
        runtime["last_run_at"] = started_at
        runtime["failures"].pop(key, None)
        _sync_legacy_runtime(runtime)

    async def _finalize_current(self, current: dict) -> None:
        run = run_history.find_run(current["run_id"]) if current["run_id"] else None
        platform = str(current.get("platform") or PLATFORM)
        detail = ""
        outcome = "interrupted"
        if run is None:
            detail = "任务记录缺失"
            outcome = "error"
        else:
            state_name = run_history.classify(run)
            if state_name == "completed":
                outcome = "completed"
            elif state_name == "stopped":
                outcome = "stopped"
            elif state_name == "retried":
                # 无头那一次已经被有头重跑接管，不计失败也不再压一次风控背压
                outcome = "retried"
            else:
                stop_reason = str(run.get("stop_reason") or "")
                stop_detail = str(run.get("stop_detail") or "")
                if stop_reason in {"login_required", "blocked"}:
                    outcome = "login_required"
                    detail = stop_detail or f"{_platform_label(platform)}登录态已失效"
                elif stop_reason in {"risk_control", "unavailable"}:
                    outcome = stop_reason
                    detail = stop_detail
                elif not run.get("finished_at"):
                    outcome = "interrupted"
                    detail = stop_detail or "任务未正常结束"
                else:
                    outcome = "error"
                    detail = stop_detail

        now = _now()

        def apply(state: dict) -> Optional[dict]:
            runtime = state["runtime"]
            runtime["current"] = None
            key = _key(current)
            settings = state["settings"]
            notice = None
            if outcome == "completed":
                runtime["failures"].pop(key, None)
                runtime["risk_backoff"].pop(platform, None)
            elif outcome in ("stopped", "retried"):
                pass
            elif outcome == "login_required" and settings["enabled"]:
                pause_detail = detail or (
                    f"{_platform_label(platform)}登录态已失效，"
                    "请在「系统管理 › 平台配置」重新登录"
                )
                if _pause_platform(
                    state, now, platform, "login_required", pause_detail
                ):
                    notice = {
                        "reason": "login_required",
                        "detail": pause_detail,
                        "until": 0.0,
                    }
            elif outcome == "risk_control":
                strikes = int(
                    (runtime["risk_backoff"].get(platform) or {}).get("strikes") or 0
                ) + 1
                runtime["risk_backoff"][platform] = {"strikes": strikes, "until": 0.0}
                if strikes >= RISK_BACKOFF_STRIKES:
                    until = now + RISK_BACKOFF_SECONDS
                    pause_detail = detail or "连续两次触发平台风控，已暂停该平台 6 小时"
                    newly_paused = _pause_platform(
                        state,
                        now,
                        platform,
                        "risk_control",
                        pause_detail,
                        until,
                    )
                    runtime["risk_backoff"][platform] = {
                        "strikes": strikes,
                        "until": until,
                    }
                    if newly_paused:
                        notice = {
                            "reason": "risk_control",
                            "detail": pause_detail,
                            "until": until,
                        }
                else:
                    _set_failure(state, key, outcome, detail, now)
            else:
                _set_failure(state, key, outcome, detail, now)

            still_queued = any(
                item["platform"] == platform for item in runtime["queue"]
            )
            if not still_queued and platform not in runtime["platform_paused"]:
                self._schedule_platform_next(state, platform, now)
            if not runtime["queue"] and runtime["cycle_active"]:
                self._end_cycle(state, now)
            _sync_legacy_runtime(runtime)
            return notice

        notice = _mutate(apply)
        if notice:
            _notify_platform_paused(
                platform,
                notice["reason"],
                notice["detail"],
                notice["until"],
            )


scheduler = AutoTrackingScheduler()


def start_scheduler() -> None:
    scheduler.start()


async def stop_scheduler() -> None:
    await scheduler.stop()
