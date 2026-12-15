# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""平台探针巡检（docs/10 §25，补上原 §3.4 / §3.6 / §3.7 的欠账）。

与 ``live_patrol.py`` 是**两件不同的事**，别混：

- 开播自动录巡检回答「这个房间现在播没播」，服务于无人值守录制，会起停会话；
- 平台探针巡检回答「这个平台的取流链路还能不能用」，服务于可观测性，
  **纯只读**：不起会话、不停会话、不改房间、不碰任何落盘状态。

原 §3.7 要求「每个平台一条 patrol」，结果落在「平台接入状态」面板
（§3.6）：接口挂了要能看见是哪个平台、什么原因、下一步做什么，
而不是等到播放失败才猜。

验证边界（不许过度宣称）：

- 只验证到「房间信息接口可用 + playurl 能解析出至少一条线路」；
- **不校验媒体首字节**。那是 P0 探针 ``tool/probes/live_probe.py`` 的事，
  这里每 5 分钟跑一次，不该去拉 CDN 流量；
- 没有在播样本就明确 ``skipped``：既不算链路正常，也不算链路异常。
  房间没播 ≠ 取流链路坏了，把这两件事混起来只会制造假告警。

样本来自关注列表里该平台的房间（**全部**，不看 ``auto_record``，
因为链路健康与用户有没有开自动录无关）。不写死一个「公开房间号」：
别人的房间随时会关播，写死只会让探针长期假绿或假红。
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Callable, Dict, List, Optional

from .live_sites import registry
from .live_sites.base import STATUS_LIVE, STATUS_UNKNOWN, RoomRefresher
from .live_sites.errors import ApiChanged, public_payload

# 5 分钟一轮：探针只验解析链路，比开播巡检（60s）慢一档，别给平台添风控压力。
PROBE_INTERVAL_SECONDS = 300

STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"
STATUS_NOT_IMPLEMENTED = "not_implemented"

REASON_NO_ROOM = "no_room"
REASON_NO_LIVE_SAMPLE = "no_live_sample"
REASON_NO_LINE = "no_line"
REASON_NOT_IMPLEMENTED = "not_implemented"

SKIP_ALREADY_RUNNING = "already_running"

_OFF_VALUES = {"0", "off", "false", "no"}


def _now() -> float:
    return time.time()


def _blank_result() -> Dict[str, Any]:
    """平台结果的完整字段集合：前端不用猜某个键有没有。"""
    return {
        "status": "",
        "room_id": "",
        "lines": 0,
        "sample_count": 0,
        "checked_at": 0.0,
        "duration_ms": 0,
        "reason": "",
        "error_kind": "",
        "message": "",
        "next_action": "",
        "refresh_mode": "",
    }


class LiveProbePatrol:
    """每平台一条只读探针。依赖全部注入，单测不联网、不启事件循环里的真任务。"""

    def __init__(
        self,
        *,
        platform_ids_getter: Callable[[], Any],
        rooms_getter: Callable[[], List[Dict[str, Any]]],
        adapter_getter: Callable[[str], Any],
        now: Callable[[], float] = _now,
        interval: float = PROBE_INTERVAL_SECONDS,
    ) -> None:
        self._platform_ids_getter = platform_ids_getter
        self._rooms_getter = rooms_getter
        self._adapter_getter = adapter_getter
        self._now = now
        self._interval = interval
        self._task: Optional[asyncio.Task] = None
        self._stopping = False
        self._ticking = False
        self._state: Dict[str, Any] = {
            "last_run_at": 0.0,
            "last_duration_ms": 0,
            "last_error": "",
            "skipped_reason": "",
            "rounds": 0,
            "ok": 0,
            "failed": 0,
            "skipped": 0,
            "not_implemented": 0,
            "platforms": {},
        }

    # ------------------------------------------------------------ 只读快照
    def snapshot(self) -> Dict[str, Any]:
        return {
            "interval_seconds": int(self._interval),
            "running": bool(self._task and not self._task.done()),
            "ticking": self._ticking,
            "last_run_at": self._state["last_run_at"],
            "last_duration_ms": self._state["last_duration_ms"],
            "last_error": self._state["last_error"],
            "skipped_reason": self._state["skipped_reason"],
            "rounds": self._state["rounds"],
            "ok": self._state["ok"],
            "failed": self._state["failed"],
            "skipped": self._state["skipped"],
            "not_implemented": self._state["not_implemented"],
            "platforms": {
                key: dict(info) for key, info in self._state["platforms"].items()
            },
        }

    def platform_result(self, platform_id: str) -> Dict[str, Any]:
        """给 ``GET /live/platforms`` 的单平台摘要；没巡检过返回全空结构。"""
        return dict(self._state["platforms"].get(platform_id) or _blank_result())

    # ------------------------------------------------------------ 一轮巡检
    async def tick(self) -> Dict[str, Any]:
        """跑一轮。永不抛异常：挂在服务生命周期上的后台任务崩了没人重启。"""
        if self._ticking:
            self._state["skipped_reason"] = SKIP_ALREADY_RUNNING
            return self.snapshot()

        started_at = self._now()
        self._ticking = True
        try:
            self._state["skipped_reason"] = ""
            results: Dict[str, Dict[str, Any]] = {}
            # 按注册表顺序，一个平台一条结果；平台差异仍只在适配器里。
            for platform in self._platform_ids_getter():
                key = str(platform or "")
                if not key:
                    continue
                results[key] = await self._probe_one(key)
            self._state["platforms"] = results
            for status, field in (
                (STATUS_OK, "ok"),
                (STATUS_FAILED, "failed"),
                (STATUS_SKIPPED, "skipped"),
                (STATUS_NOT_IMPLEMENTED, "not_implemented"),
            ):
                self._state[field] = sum(
                    1 for info in results.values() if info.get("status") == status
                )
            self._state["rounds"] += 1
            self._state["last_error"] = ""
        except Exception as error:  # noqa: BLE001 巡检不能崩掉事件循环
            self._state["last_error"] = f"{type(error).__name__}: {error}"
        finally:
            self._ticking = False
            self._state["last_run_at"] = started_at
            self._state["last_duration_ms"] = int((self._now() - started_at) * 1000)
        return self.snapshot()

    # ------------------------------------------------------------ 单平台探针
    async def _probe_one(self, platform: str) -> Dict[str, Any]:
        started_at = self._now()

        def finish(info: Dict[str, Any]) -> Dict[str, Any]:
            info["checked_at"] = started_at
            info["duration_ms"] = int((self._now() - started_at) * 1000)
            return info

        adapter = self._adapter_getter(platform)
        if adapter is None:
            # 注册表里列了却取不到适配器：如实报「未接入」，不伪造探针结果
            return finish(
                {
                    **_blank_result(),
                    "status": STATUS_NOT_IMPLEMENTED,
                    "reason": REASON_NOT_IMPLEMENTED,
                }
            )

        rooms = [
            room
            for room in (self._rooms_getter() or [])
            if str(room.get("platform") or "") == platform
            and str(room.get("room_id") or "").strip()
        ]
        if not rooms:
            return finish(
                {
                    **_blank_result(),
                    "status": STATUS_SKIPPED,
                    "reason": REASON_NO_ROOM,
                }
            )

        room_ids: List[str] = []
        for room in rooms:
            rid = str(room.get("room_id") or "").strip()
            if rid and rid not in room_ids:
                room_ids.append(rid)

        try:
            live_ids, mode = await self._live_room_ids(adapter, room_ids)
        except Exception as error:  # noqa: BLE001 房间信息接口异常 = 链路异常证据
            return finish(self._failure(_blank_result(), error, sample_count=len(room_ids)))

        if not live_ids:
            # 房间没播只能说明「这轮没样本」，不能推成链路好或坏。
            # 静默标绿比不检测更坏：用户会以为自动录万无一失。
            return finish(
                {
                    **_blank_result(),
                    "status": STATUS_SKIPPED,
                    "reason": REASON_NO_LIVE_SAMPLE,
                    "sample_count": len(room_ids),
                    "refresh_mode": mode,
                }
            )

        room_id = live_ids[0]
        try:
            play = await adapter.get_play_info(room_id, "")
            lines = len(getattr(play, "lines", None) or [])
        except Exception as error:  # noqa: BLE001 按异常类型分类，不看消息文本
            return finish(
                self._failure(
                    _blank_result(),
                    error,
                    room_id=room_id,
                    sample_count=len(room_ids),
                    mode=mode,
                )
            )

        if lines <= 0:
            return finish(
                {
                    **_blank_result(),
                    "status": STATUS_FAILED,
                    "reason": REASON_NO_LINE,
                    "room_id": room_id,
                    "sample_count": len(room_ids),
                    "refresh_mode": mode,
                    "next_action": "检查平台 playurl 返回结构，不要重试起录制",
                }
            )

        return finish(
            {
                **_blank_result(),
                "status": STATUS_OK,
                "room_id": room_id,
                "lines": lines,
                "sample_count": len(room_ids),
                "refresh_mode": mode,
            }
        )

    async def _live_room_ids(
        self, adapter: Any, room_ids: List[str]
    ) -> tuple[List[str], str]:
        """挑出在播样本，返回 (房间号列表, 刷新模式)。

        实现了批量能力就一次问完；批量失败**不静默降级**：那正是探针要
        暴露的异常。逐个路径里单个房间失败可以跳过，但整体查不到就抛，
        否则「接口全挂」会被伪装成「没有在播样本」。
        """
        if isinstance(adapter, RoomRefresher):
            raw = await adapter.get_room_status_batch(list(room_ids))
            if not isinstance(raw, dict):
                raise ApiChanged("批量开播态返回不是字典")
            statuses = {
                rid: str(raw.get(rid) or STATUS_UNKNOWN) for rid in room_ids
            }
            return [rid for rid in room_ids if statuses.get(rid) == STATUS_LIVE], "batch"

        statuses: Dict[str, str] = {}
        first_error: Optional[BaseException] = None
        succeeded = 0
        for room_id in room_ids:
            try:
                detail = await adapter.get_room_detail(room_id)
                statuses[room_id] = str(
                    getattr(detail, "status", STATUS_UNKNOWN) or STATUS_UNKNOWN
                )
                succeeded += 1
            except Exception as error:  # noqa: BLE001 单个房间失败不拖累别的样本
                if first_error is None:
                    first_error = error
                statuses[room_id] = STATUS_UNKNOWN
        if succeeded == 0 and first_error is not None:
            # 一个都没查成功说明房间信息接口整体挂了。不能返回空的在播列表，
            # 否则会被上层当成「没有在播样本」，把链路故障伪装成 skipped。
            raise first_error
        return [rid for rid in room_ids if statuses.get(rid) == STATUS_LIVE], "per_room"

    @staticmethod
    def _failure(
        base: Dict[str, Any],
        error: BaseException,
        *,
        room_id: str = "",
        sample_count: int = 0,
        mode: str = "",
    ) -> Dict[str, Any]:
        """只带 ``public_payload`` 的公开字段：detail 可能含签名/URL，不能进接口。"""
        payload = public_payload(error)
        return {
            **base,
            "status": STATUS_FAILED,
            "reason": str(payload.get("code") or "unknown"),
            "error_kind": str(payload.get("code") or "unknown"),
            "message": str(payload.get("message") or ""),
            "next_action": str(payload.get("next_action") or ""),
            "room_id": room_id,
            "sample_count": sample_count,
            "refresh_mode": mode,
        }

    # ------------------------------------------------------------ 定时器
    def start(self) -> None:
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


def _build_default() -> LiveProbePatrol:
    """生产实例：只在这里绑定模块，避免循环导入。"""
    from . import live_state

    return LiveProbePatrol(
        platform_ids_getter=registry.implemented_ids,
        rooms_getter=live_state.rooms,
        adapter_getter=registry.get,
    )


_patrol: Optional[LiveProbePatrol] = None


def patrol() -> LiveProbePatrol:
    global _patrol
    if _patrol is None:
        _patrol = _build_default()
    return _patrol


def snapshot() -> Dict[str, Any]:
    return patrol().snapshot()


def platform_result(platform_id: str) -> Dict[str, Any]:
    return patrol().platform_result(platform_id)


async def tick_once() -> Dict[str, Any]:
    return await patrol().tick()


def _scheduler_disabled() -> bool:
    """测试与非服务进程里不启动后台探针。

    ``MW_LIVE_PROBE_PATROL`` 是本巡检的开关；``MW_LIVE_PATROL`` 是项目里
    既有的「直播巡检一律别联网」总开关（conftest 设的就是它），两者任一
    关掉都不启动，免得新增一个环境变量就漏掉隔离。
    """
    for key in ("MW_LIVE_PROBE_PATROL", "MW_LIVE_PATROL"):
        if os.environ.get(key, "").strip().lower() in _OFF_VALUES:
            return True
    return False


def start_scheduler() -> None:
    if _scheduler_disabled():
        return
    patrol().start()


async def stop_scheduler() -> None:
    if _patrol is not None:
        await _patrol.stop()
