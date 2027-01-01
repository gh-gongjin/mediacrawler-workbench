# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报后台定时调度器：仿照 ``keyword_radar.py``，按主题档案设定时间每日自动生成简报。"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime
from typing import Optional

from tools import utils

from . import store
from .pipeline import pipeline_manager

TICK_SECONDS = 60
STARTUP_DELAY_SECONDS = 25.0
RETRY_BACKOFF_SECONDS = 600
MAX_DAILY_ATTEMPTS = 3

_SCHEDULER_TASK: Optional[asyncio.Task] = None
_RETRY_STATE: dict[str, dict] = {}


def _is_due(profile: dict, now: datetime) -> bool:
    if not profile.get("schedule_enabled"):
        return False
    days_mode = str(profile.get("schedule_days") or "daily").strip().lower()
    weekday = now.weekday()  # 0=Mon .. 6=Sun
    if days_mode == "weekdays" and weekday >= 5:
        return False
    if days_mode == "weekly_mon" and weekday != 0:
        return False
    today = now.strftime("%Y-%m-%d")
    if str(profile.get("last_scheduled_date") or "") == today:
        return False
    target_time = str(profile.get("schedule_time") or "").strip()
    if len(target_time) != 5 or ":" not in target_time:
        return False
    try:
        hour, minute = [int(p) for p in target_time.split(":", 1)]
    except ValueError:
        return False
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return False
    return (now.hour, now.minute) >= (hour, minute)


def _seconds_since_iso(iso_ts: str, now: datetime) -> float:
    if not iso_ts:
        return float(RETRY_BACKOFF_SECONDS)
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=now.tzinfo)
        return max(0.0, (now - dt).total_seconds())
    except ValueError:
        return float(RETRY_BACKOFF_SECONDS)


async def _scheduler_loop() -> None:
    await asyncio.sleep(STARTUP_DELAY_SECONDS)
    while True:
        try:
            now = datetime.now().astimezone()
            today = now.strftime("%Y-%m-%d")
            for profile in store.list_profiles():
                pid = str(profile["id"])
                state = _RETRY_STATE.get(pid)
                if state and state.get("date") != today:
                    _RETRY_STATE.pop(pid, None)
                    state = None

                if state and state.get("run_id"):
                    run = store.get_run(str(state["run_id"]))
                    if run is not None:
                        status = str(run.get("status") or "")
                        if status == "completed":
                            store.update_profile(pid, {"last_scheduled_date": today})
                            _RETRY_STATE.pop(pid, None)
                            continue
                        if status == "running":
                            continue
                        # failed
                        attempts = int(state.get("attempts") or 1)
                        if attempts >= MAX_DAILY_ATTEMPTS:
                            store.update_profile(pid, {"last_scheduled_date": today})
                            _RETRY_STATE.pop(pid, None)
                            continue
                        elapsed = _seconds_since_iso(str(run.get("finished_at") or ""), now)
                        if elapsed < RETRY_BACKOFF_SECONDS:
                            continue
                        new_run = pipeline_manager.start_run(pid, trigger="schedule")
                        _RETRY_STATE[pid] = {
                            "date": today,
                            "run_id": new_run["id"],
                            "attempts": attempts + 1,
                        }
                        utils.logger.info(
                            f"[Briefing] 定时简报重试（第 {attempts + 1}/{MAX_DAILY_ATTEMPTS} 次）：{profile.get('name')} ({pid})"
                        )
                        continue

                if not _is_due(profile, now):
                    continue
                new_run = pipeline_manager.start_run(pid, trigger="schedule")
                _RETRY_STATE[pid] = {
                    "date": today,
                    "run_id": new_run["id"],
                    "attempts": 1,
                }
                utils.logger.info(f"[Briefing] 定时触发简报档案：{profile.get('name')} ({pid})")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            utils.logger.warning(f"[Briefing] 调度轮询异常：{exc}")
        await asyncio.sleep(TICK_SECONDS)


def start_scheduler() -> None:
    global _SCHEDULER_TASK
    try:
        recovered = store.recover_stale_runs()
        if recovered > 0:
            utils.logger.info(f"[Briefing] 已自动回收 {recovered} 条服务重启遗留的 running 运行记录")
    except Exception as exc:  # noqa: BLE001
        utils.logger.warning(f"[Briefing] 回收遗留任务状态失败：{exc}")
    if _SCHEDULER_TASK is not None and not _SCHEDULER_TASK.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _SCHEDULER_TASK = loop.create_task(_scheduler_loop(), name="briefing-scheduler")


async def stop_scheduler() -> None:
    global _SCHEDULER_TASK
    task = _SCHEDULER_TASK
    _SCHEDULER_TASK = None
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
