# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""自适应引擎健康打分与冷却熔断器。

按 ``(domain, engine)`` 维度记录成功率与连续失败次数：
- 连续失败 >= 3 次自动进入冷却窗口（默认 300s），避免反复撞墙；
- 成功请求立刻清零连续失败并恢复权重；
- ``recommend_engine(domain, candidates)`` 返回当前最健康、未冷却的引擎。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Sequence

_LOCK = threading.RLock()
_COOLDOWN_THRESHOLD = 3
_DEFAULT_COOLDOWN_SEC = 300.0

# key: (domain, engine) -> stats dict
_STATS: Dict[tuple[str, str], Dict[str, Any]] = {}


def _norm(value: str) -> str:
    return (value or "").strip().lower()


def record_success(domain: str, engine: str, *, now: Optional[float] = None) -> None:
    key = (_norm(domain), _norm(engine))
    if not key[0] or not key[1]:
        return
    ts = time.time() if now is None else float(now)
    with _LOCK:
        entry = _STATS.setdefault(
            key,
            {
                "success": 0,
                "failure": 0,
                "consecutive_failures": 0,
                "cooldown_until": 0.0,
                "last_error": "",
                "updated_at": ts,
            },
        )
        entry["success"] = int(entry["success"]) + 1
        entry["consecutive_failures"] = 0
        entry["cooldown_until"] = 0.0
        entry["last_error"] = ""
        entry["updated_at"] = ts


def record_failure(
    domain: str,
    engine: str,
    reason: str = "",
    *,
    cooldown_sec: float = _DEFAULT_COOLDOWN_SEC,
    now: Optional[float] = None,
) -> None:
    key = (_norm(domain), _norm(engine))
    if not key[0] or not key[1]:
        return
    ts = time.time() if now is None else float(now)
    with _LOCK:
        entry = _STATS.setdefault(
            key,
            {
                "success": 0,
                "failure": 0,
                "consecutive_failures": 0,
                "cooldown_until": 0.0,
                "last_error": "",
                "updated_at": ts,
            },
        )
        entry["failure"] = int(entry["failure"]) + 1
        streak = int(entry["consecutive_failures"]) + 1
        entry["consecutive_failures"] = streak
        entry["last_error"] = str(reason or "")[:200]
        if streak >= _COOLDOWN_THRESHOLD:
            entry["cooldown_until"] = ts + float(cooldown_sec)
        entry["updated_at"] = ts


def is_cooling_down(domain: str, engine: str, *, now: Optional[float] = None) -> bool:
    key = (_norm(domain), _norm(engine))
    ts = time.time() if now is None else float(now)
    with _LOCK:
        entry = _STATS.get(key)
        if not entry:
            return False
        return float(entry.get("cooldown_until") or 0.0) > ts


def _score(entry: Optional[Dict[str, Any]]) -> float:
    if not entry:
        return 0.5
    ok = int(entry.get("success") or 0)
    bad = int(entry.get("failure") or 0)
    total = ok + bad
    if total == 0:
        return 0.5
    return (ok + 1.0) / (total + 2.0)


def recommend_engine(
    domain: str,
    candidates: Sequence[str],
    *,
    now: Optional[float] = None,
) -> str:
    """从候选列表中挑选未冷却且历史成功率最高的引擎。"""
    items = [_norm(c) for c in candidates if _norm(c)]
    if not items:
        return ""
    ts = time.time() if now is None else float(now)
    with _LOCK:
        healthy: List[tuple[float, int, str]] = []
        for idx, eng in enumerate(items):
            entry = _STATS.get((_norm(domain), eng))
            cooling = bool(entry and float(entry.get("cooldown_until") or 0.0) > ts)
            if not cooling:
                healthy.append((_score(entry), -idx, eng))
        if healthy:
            healthy.sort(reverse=True)
            return healthy[0][2]
        # 全部冷却时按最先解冻的引擎兜底
        items_sorted = sorted(
            items,
            key=lambda eng: float((_STATS.get((_norm(domain), eng)) or {}).get("cooldown_until") or 0.0),
        )
        return items_sorted[0]


def snapshot() -> Dict[str, Any]:
    ts = time.time()
    domains: Dict[str, Dict[str, Any]] = {}
    with _LOCK:
        for (domain, engine), entry in _STATS.items():
            domains.setdefault(domain, {})[engine] = {
                "success": int(entry["success"]),
                "failure": int(entry["failure"]),
                "consecutive_failures": int(entry["consecutive_failures"]),
                "cooling_down": float(entry["cooldown_until"]) > ts,
                "cooldown_remaining_sec": max(0, int(float(entry["cooldown_until"]) - ts)),
                "last_error": str(entry.get("last_error") or ""),
            }
    return {"domains": domains, "tracked_pairs": sum(len(v) for v in domains.values())}


def reset() -> None:
    with _LOCK:
        _STATS.clear()
