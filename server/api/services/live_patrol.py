# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""开播自动录巡检（docs/10 §23）。

解决的问题：``record`` 开关只管「你点开始的那一刻录不录」。主播半夜开播，
你不在电脑前，就没人点那个按钮。巡检负责在不点的情况下发现开播并起会话。

设计约束：

- **只处理显式开了自动录的房间**（``live_state.auto_record_rooms()``），
  不看 ``watch``。关注是列表显示意图，自动录是录制意图，两者正交。
- **不编造开播态**：适配器给 ``unknown`` 就不动，绝不当成 ``offline`` 或 ``live``。
- **只停自己起的会话**：关播时只停 ``auto=True`` 的会话，用户手动开的
  会话不动（他可能正在看，或者正在录别的东西）。
- **不霸占队列**：本轮起到并发上限就收手，剩下的留给下一轮；
  自动录不该把用户手动起播的位置全占掉。
- **失败要说出来**：每个平台的错误写进快照，接口能查到，不静默吞掉。
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Tuple

from .live_sites import registry
from .live_sites.base import (
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
    RoomRefresher,
)

# 一轮巡检的间隔。60 秒是权衡：更密会被平台风控，更疏会漏掉短的直播开头。
PATROL_INTERVAL_SECONDS = 60

# 单个平台内逐个查询时的间隔（仅对没实现批量接口的平台生效）。
PER_ROOM_DELAY_SECONDS = 0.6

# 每次刷新状态最多记这么多房间的结果，避免长期运行内存只涨不降。
MAX_ROOM_ENTRIES = 200

# 一轮巡检的跳过原因，接口与页面都直接用这些值
SKIP_GLOBAL_OFF = "global_off"
SKIP_NO_ROOMS = "no_rooms"
SKIP_ALREADY_RUNNING = "already_running"

REASON_ROOM_LIVE = "room_live"
REASON_ROOM_OFFLINE = "room_offline"


def _now() -> float:
    return time.time()


def room_matches_record_rules(
    room: Dict[str, Any], title: str = "", now_dt: Any = None
) -> bool:
    """检查房间是否满足预约时段与标题关键词过滤条件。"""
    from datetime import datetime

    schedule = str(room.get("record_schedule") or "").strip()
    if schedule and "-" in schedule:
        try:
            start_s, end_s = [p.strip() for p in schedule.split("-", 1)]
            sh, sm = [int(x) for x in start_s.split(":", 1)]
            eh, em = [int(x) for x in end_s.split(":", 1)]
            dt = now_dt or datetime.now()
            cur = dt.hour * 60 + dt.minute
            start_m = sh * 60 + sm
            end_m = eh * 60 + em
            if start_m <= end_m:
                if not (start_m <= cur <= end_m):
                    return False
            else:
                if not (cur >= start_m or cur <= end_m):
                    return False
        except (ValueError, TypeError):
            pass

    raw_kw = str(room.get("record_keywords") or "").strip()
    if raw_kw and title:
        kws = [k.strip().lower() for k in raw_kw.replace("，", ",").split(",") if k.strip()]
        if kws and not any(kw in title.lower() for kw in kws):
            return False
    return True


class LivePatrol:
    """开播自动录巡检器。

    依赖全部注入：房间来源、适配器、设置、会话起停、会话列表。
    这样单测不需要真网络、真 ffmpeg，也不需要事件循环里跑真实任务。
    """

    def __init__(
        self,
        *,
        rooms_getter: Callable[[], List[Dict[str, Any]]],
        adapter_getter: Callable[[str], Any],
        settings_getter: Callable[[], Dict[str, Any]],
        session_start: Callable[..., Any],
        session_stop: Callable[[str], bool],
        sessions_getter: Callable[[], List[Dict[str, Any]]],
        now: Callable[[], float] = _now,
        interval: float = PATROL_INTERVAL_SECONDS,
        per_room_delay: float = PER_ROOM_DELAY_SECONDS,
        max_rooms: int = MAX_ROOM_ENTRIES,
    ) -> None:
        self._rooms_getter = rooms_getter
        self._adapter_getter = adapter_getter
        self._settings_getter = settings_getter
        self._session_start = session_start
        self._session_stop = session_stop
        self._sessions_getter = sessions_getter
        self._now = now
        self._interval = interval
        self._per_room_delay = per_room_delay
        self._max_rooms = max_rooms
        self._task: Optional[asyncio.Task] = None
        self._stopping = False
        self._ticking = False
        self._state: Dict[str, Any] = {
            "last_run_at": 0.0,
            "last_duration_ms": 0,
            "last_error": "",
            "skipped_reason": "",
            "rooms_checked": 0,
            "rounds": 0,
            "started": [],
            "stopped": [],
            "platforms": {},
            "rooms": {},
        }
        self._offline_streak: Dict[str, int] = {}
        self._round_index: int = 0

    # ------------------------------------------------------------ 只读快照
    def snapshot(self) -> Dict[str, Any]:
        settings = self._settings_getter()
        return {
            "enabled": bool(settings.get("auto_record", False)),
            "interval_seconds": int(self._interval),
            "running": bool(self._task and not self._task.done()),
            "ticking": self._ticking,
            "last_run_at": self._state["last_run_at"],
            "last_duration_ms": self._state["last_duration_ms"],
            "last_error": self._state["last_error"],
            "skipped_reason": self._state["skipped_reason"],
            "rooms_checked": self._state["rooms_checked"],
            "rounds": self._state["rounds"],
            "started": list(self._state["started"]),
            "stopped": list(self._state["stopped"]),
            "platforms": {
                platform: dict(info)
                for platform, info in self._state["platforms"].items()
            },
            "rooms": {
                key: dict(info) for key, info in self._state["rooms"].items()
            },
        }

    def room_state(self, room_key: str) -> Dict[str, Any]:
        return dict(self._state["rooms"].get(room_key) or {})

    # ------------------------------------------------------------ 一轮巡检
    async def tick(self) -> Dict[str, Any]:
        """跑一轮。永不抛异常：巡检挂了不能把整个服务带崩。"""
        if self._ticking:
            # 上一轮还没跑完（平台接口慢），这一轮直接跳过，不叠着打
            self._state["skipped_reason"] = SKIP_ALREADY_RUNNING
            return self.snapshot()

        started_at = self._now()
        self._ticking = True
        self._round_index += 1
        started: List[Dict[str, Any]] = []
        stopped: List[Dict[str, Any]] = []
        try:
            settings = self._settings_getter()
            if not settings.get("auto_record", False):
                # 总闸关：连状态都不刷，省流量也省风控
                self._state["skipped_reason"] = SKIP_GLOBAL_OFF
                # 这一轮什么都没查，就别留着上一轮的数字：
                # 否则页面会出现「已跳过 · 查了 1 间」这种自相矛盾的读数
                self._state["rooms_checked"] = 0
                self._state["started"] = []
                self._state["stopped"] = []
                self._state["last_run_at"] = started_at
                self._state["last_duration_ms"] = 0
                return self.snapshot()

            rooms = self._rooms_getter()
            if not rooms:
                self._state["skipped_reason"] = SKIP_NO_ROOMS
                self._state["rooms_checked"] = 0
                self._state["started"] = []
                self._state["stopped"] = []
                self._state["last_run_at"] = started_at
                self._state["last_duration_ms"] = 0
                return self.snapshot()

            self._state["skipped_reason"] = ""
            limit = max(1, int(settings.get("max_concurrency") or 1))
            # 本轮已经占用的槽位：现有活跃会话 + 本轮新起的
            running = sum(
                1
                for session in self._sessions_getter()
                if session.get("status") in ("resolving", "starting", "live", "reconnecting")
            )
            slots = max(0, limit - running)

            by_platform: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for room in rooms:
                by_platform[str(room.get("platform") or "")].append(room)

            self._state["platforms"] = {}
            checked = 0
            for platform, items in by_platform.items():
                adapter = self._adapter_getter(platform)
                if adapter is None:
                    # 房间开关本来就拒绝开在无适配器平台上，这里是兜底：
                    # 适配器被下掉后残留的开关不能让巡检静默跳过
                    self._state["platforms"][platform] = {
                        "checked": 0,
                        "live": 0,
                        "unknown": len(items),
                        "failed": len(items),
                        "refresh_mode": "",
                        "error": "platform_not_implemented",
                    }
                    continue
                active_items = []
                for room in items:
                    rkey = str(room.get("id") or "")
                    # 连续 10 轮未开播自动降频为每 3 轮巡检一次，降低上游风控压力
                    if (
                        self._offline_streak.get(rkey, 0) >= 10
                        and self._round_index % 3 != 0
                        and self._active_session(rkey) is None
                    ):
                        continue
                    active_items.append(room)
                if not active_items:
                    continue
                statuses, failures, mode = await self._refresh(adapter, active_items)
                info = {
                    "checked": len(statuses),
                    "live": sum(1 for s in statuses.values() if s == STATUS_LIVE),
                    # 批量接口可能不返回某些房间。单独计数，别把它混进 failed
                    # （没查到不是报错），也别让它无声无息。
                    "unknown": sum(1 for s in statuses.values() if s == STATUS_UNKNOWN),
                    "failed": failures,
                    # 让接口和页面能看出这一轮到底走没走批量：
                    # 「20 房间 12 秒」和「一次请求」在快照里必须能分辨。
                    "refresh_mode": mode,
                    "error": "",
                }
                self._state["platforms"][platform] = info
                checked += len(statuses)

                for room in active_items:
                    room_key = str(room.get("id") or "")
                    status = statuses.get(str(room.get("room_id") or ""), STATUS_UNKNOWN)
                    self._remember_room(room_key, status)
                    if status == STATUS_LIVE:
                        self._offline_streak[room_key] = 0
                        if not room_matches_record_rules(
                            room, title=str(room.get("name") or "")
                        ):
                            continue
                        if slots <= 0:
                            # 配额满了就留到下一轮，不排队霸占用户手动起播的位置
                            continue
                        active = self._active_session(room_key)
                        if active is not None:
                            continue
                        session, code = await self._start_auto(room)
                        if session is not None and code in ("", "already_running"):
                            started.append(
                                {
                                    "room_key": room_key,
                                    "room_id": room.get("room_id"),
                                    "sid": session.get("sid"),
                                    "reason": REASON_ROOM_LIVE,
                                }
                            )
                            slots -= 1
                            if code == "":
                                from . import live_settings

                                room_label = str(room.get("name") or room.get("room_id") or "")
                                asyncio.create_task(
                                    live_settings.emit_webhook(
                                        "live.started",
                                        "主播开播自动录制",
                                        f"{room_label}（{platform}）已开播，已自动开始录制",
                                        {
                                            "platform": platform,
                                            "room_id": room.get("room_id"),
                                            "room_key": room_key,
                                            "sid": session.get("sid"),
                                        },
                                    )
                                )
                        else:
                            info["error"] = code or "start_failed"
                    elif status == STATUS_OFFLINE:
                        self._offline_streak[room_key] = self._offline_streak.get(room_key, 0) + 1
                        active = self._active_session(room_key)
                        # 只停自己起的：用户手动开的会话不能因为关播被顺手停掉
                        if active is not None and active.get("auto"):
                            if self._session_stop(str(active.get("sid") or "")):
                                stopped.append(
                                    {
                                        "room_key": room_key,
                                        "sid": active.get("sid"),
                                        "reason": REASON_ROOM_OFFLINE,
                                    }
                                )

            self._state["rooms_checked"] = checked
            self._state["rounds"] += 1
            self._state["started"] = started
            self._state["stopped"] = stopped
            self._state["last_error"] = ""
        except Exception as error:  # noqa: BLE001 巡检不能崩掉事件循环
            self._state["last_error"] = f"{type(error).__name__}: {error}"
            self._state["started"] = started
            self._state["stopped"] = stopped
        finally:
            self._ticking = False
            self._state["last_run_at"] = started_at
            self._state["last_duration_ms"] = int((self._now() - started_at) * 1000)
        return self.snapshot()

    # ------------------------------------------------------------ 内部
    async def _refresh(
        self, adapter: Any, rooms: List[Dict[str, Any]]
    ) -> Tuple[Dict[str, str], int, str]:
        """刷新一批房间的开播态，返回 ({room_id: status}, 失败数, 模式)。

        平台实现了 ``get_room_status_batch`` 就一次问完；没有就逐个问，
        中间加间隔，避免把平台风控触发。**任何异常都退化到 ``unknown``**，
        不猜「大概在播」。模式是 ``batch`` / ``per_room``，进快照便于核对。
        """
        room_ids = [str(room.get("room_id") or "") for room in rooms]
        room_ids = [rid for rid in room_ids if rid]
        result: Dict[str, str] = {}
        failures = 0

        if isinstance(adapter, RoomRefresher):
            try:
                raw = await adapter.get_room_status_batch(room_ids)
                if isinstance(raw, dict):
                    for rid in room_ids:
                        # 批量接口可能不返回某个房间（不存在/平台没给）。
                        # 这里必须填 unknown，绝不能当 offline 去停会话。
                        status = str(raw.get(rid) or STATUS_UNKNOWN)
                        result[rid] = status
                    return result, 0, "batch"
            except Exception:  # noqa: BLE001 批量失败就退回逐个
                result.clear()

        for index, room_id in enumerate(room_ids):
            if index and self._per_room_delay:
                await asyncio.sleep(self._per_room_delay)
            try:
                detail = await adapter.get_room_detail(room_id)
                status = str(getattr(detail, "status", STATUS_UNKNOWN) or STATUS_UNKNOWN)
                result[room_id] = status
            except Exception:  # noqa: BLE001 单个房间失败不拖累其它房间
                result[room_id] = STATUS_UNKNOWN
                failures += 1
        return result, failures, "per_room"

    def _active_session(self, room_key: str) -> Optional[Dict[str, Any]]:
        for session in self._sessions_getter():
            if session.get("room_key") != room_key:
                continue
            if session.get("status") in (
                "resolving",
                "starting",
                "live",
                "reconnecting",
                "queued",
            ):
                return session
        return None

    async def _start_auto(
        self, room: Dict[str, Any]
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """起一个自动录制会话。``record=True`` 是这里唯一允许的取值。"""
        quality_id = str(room.get("preferred_quality") or "")
        return await self._session_start(room, quality_id, True, True)

    def _remember_room(self, room_key: str, status: str) -> None:
        if not room_key:
            return
        self._state["rooms"][room_key] = {"status": status, "checked_at": self._now()}
        if len(self._state["rooms"]) > self._max_rooms:
            # 按时间淘汰最旧的，防止长期运行无限增长
            ordered = sorted(
                self._state["rooms"].items(), key=lambda item: item[1]["checked_at"]
            )
            for key, _ in ordered[: len(self._state["rooms"]) - self._max_rooms]:
                self._state["rooms"].pop(key, None)

    # ------------------------------------------------------------ 定时器
    def start(self) -> None:
        """挂到事件循环。没有运行中的循环就什么都不做（同步上下文调用安全）。"""
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._stopping = False
        self._task = loop.create_task(self._loop())

    async def _loop(self) -> None:
        while not self._stopping:
            await self.tick()
            try:
                await asyncio.sleep(self._interval)
            except asyncio.CancelledError:
                raise

    async def stop(self) -> None:
        self._stopping = True
        task = self._task
        self._task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 停机时不再上抛
            pass


def _build_default() -> LivePatrol:
    """生产实例：只在这里做模块级绑定，避免循环导入。"""
    from . import live_session, live_settings, live_state

    return LivePatrol(
        rooms_getter=live_state.auto_record_rooms,
        adapter_getter=registry.get,
        settings_getter=live_settings.get,
        session_start=live_session.start,
        session_stop=live_session.stop,
        sessions_getter=live_session.sessions,
    )


_patrol: Optional[LivePatrol] = None


def patrol() -> LivePatrol:
    global _patrol
    if _patrol is None:
        _patrol = _build_default()
    return _patrol


def snapshot() -> Dict[str, Any]:
    return patrol().snapshot()


async def tick_once() -> Dict[str, Any]:
    return await patrol().tick()


def _scheduler_disabled() -> bool:
    """测试与非服务进程里不启动后台巡检。

    巡检一旦跑起来会真去打平台接口；测试里必须能关掉，否则「跑单测」变成
    「向 B 站发请求」，既慢又不稳，还会被风控。
    """
    return os.environ.get("MW_LIVE_PATROL", "").strip().lower() in {
        "0",
        "off",
        "false",
        "no",
    }


def start_scheduler() -> None:
    if _scheduler_disabled():
        return
    patrol().start()


async def stop_scheduler() -> None:
    if _patrol is not None:
        await _patrol.stop()
