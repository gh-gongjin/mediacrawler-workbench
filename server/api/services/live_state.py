# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""关注房间与录制会话的本地状态（docs/10 §4 / §6）。

M1 只保存「用户意图」（关注了哪些房间、是否开播自动录），**不伪造开播态，
也不伪造录制**：P0 探针未跑到媒体首字节前，房间状态一律 ``pending_p0``，
``start_session`` 明确返回 ``p0_pending``，不创建假的「录制中」会话。

``watch``（关注）与 ``auto_record``（开播自动录）在 P3 拆成两个字段：旧数据只有
一个 ``auto_record``，前端拿它当关注开关用，名字与行为对不上。迁移规则见
``migrate_room_fields``——旧值一律当**关注**保留，自动录一律置 False。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List

from .live_sites import (
    PLATFORM_NAMES,
    SUPPORTED_PLATFORMS,
    is_retired_platform,
    normalize_room_key,
    registry,
)

STATUS_PENDING_P0 = "pending_p0"
P0_MESSAGE = "P0 探针未完成：尚无真实取流适配器，不创建录制会话"


def migrate_room_fields(item: Dict[str, Any]) -> tuple[bool, bool]:
    """把一条房间记录解析成 ``(watch, auto_record)``。

    旧数据只有 ``auto_record`` 一个字段，且前端一直拿它当「关注」开关用
    （房间行 toggle、列表筛选都读它）。所以：

    - **有 ``watch`` 键** = 新数据，各读各的；
    - **没有 ``watch`` 键** = 旧数据，旧值按关注保留，自动录一律 ``False``。

    迁移必须**偏保守**：字段拆分不能顺手把用户所有关注房间变成自动录制，
    那不是「修 bug」，是替用户决定录满一块盘。
    """
    if "watch" in item:
        return bool(item.get("watch", True)), bool(item.get("auto_record", False))
    return bool(item.get("auto_record", True)), False



@dataclass
class LiveRoom:
    id: str
    platform: str
    room_id: str
    name: str
    # 两个字段是两件事，历史上被混成过一个：
    # - ``watch``：房间在不在「关注列表」里，纯列表语义，不影响录制；
    # - ``auto_record``：开播后要不要**无人值守自动录**，只有巡检调度读它。
    # 默认不自动录：用户开播自动录必须是显式决定，不能因为「加进了关注」就替人录满盘。
    watch: bool = True
    auto_record: bool = False
    status: str = STATUS_PENDING_P0
    note: str = ""
    created_at: float = 0.0
    preferred_quality: str = ""
    record_keywords: str = ""
    record_schedule: str = ""

    def as_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["platform_name"] = PLATFORM_NAMES.get(self.platform, self.platform)
        return data


class LiveState:
    def __init__(self, runtime_dir: Path | None = None) -> None:
        self._runtime_dir = runtime_dir
        self._rooms: Dict[str, LiveRoom] = {}
        self._loaded = False

    @property
    def path(self) -> Path:
        if self._runtime_dir is not None:
            return self._runtime_dir / "live_rooms.json"
        import paths

        return paths.RUNTIME_DIR / "live_rooms.json"

    def load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        for item in raw.get("rooms", []) if isinstance(raw, dict) else []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            watch, auto_record = migrate_room_fields(item)
            self._rooms[str(item["id"])] = LiveRoom(
                id=str(item["id"]),
                platform=str(item.get("platform", "")),
                room_id=str(item.get("room_id", "")),
                name=str(item.get("name", "")),
                watch=watch,
                auto_record=auto_record,
                status=str(item.get("status", STATUS_PENDING_P0)),
                note=str(item.get("note", "")),
                created_at=float(item.get("created_at", 0.0) or 0.0),
                preferred_quality=str(item.get("preferred_quality", "") or ""),
                record_keywords=str(item.get("record_keywords", "") or ""),
                record_schedule=str(item.get("record_schedule", "") or ""),
            )

    def _save(self) -> None:
        path = self.path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = path.with_name(path.name + ".tmp")
            payload = {
                "rooms": [
                    {
                        "id": room.id,
                        "platform": room.platform,
                        "room_id": room.room_id,
                        "name": room.name,
                        "watch": room.watch,
                        "auto_record": room.auto_record,
                        "status": room.status,
                        "note": room.note,
                        "created_at": room.created_at,
                    }
                    for room in self._rooms.values()
                ]
            }
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            os.replace(temp_path, path)
        except OSError:
            pass

    def rooms(self) -> List[Dict[str, Any]]:
        self.load()
        return [room.as_dict() for room in self._rooms.values()]

    def get_room(self, room_id: str) -> Dict[str, Any] | None:
        self.load()
        room = self._rooms.get(room_id)
        return room.as_dict() if room is not None else None

    def sessions(self) -> List[Dict[str, Any]]:
        """会话状态归 ``live_session.LiveSessionManager`` 管，这里不再持有第二份。"""
        return []

    def add_room(
        self, platform: str, room_id: str, name: str = ""
    ) -> tuple[Dict[str, Any] | None, str]:
        """返回 (房间, 错误码)。错误码为空表示成功。"""
        self.load()
        if is_retired_platform(platform):
            return None, "retired"
        if platform not in SUPPORTED_PLATFORMS:
            return None, "unsupported_platform"
        clean_room_id = (room_id or "").strip()
        if not clean_room_id:
            return None, "empty_room_id"
        key = normalize_room_key(platform, clean_room_id)
        if any(
            normalize_room_key(room.platform, room.room_id) == key
            for room in self._rooms.values()
        ):
            return None, "duplicate_room"
        implemented = registry.is_implemented(platform)
        room = LiveRoom(
            id=uuid.uuid4().hex[:12],
            platform=platform,
            room_id=clean_room_id,
            name=name or f"{PLATFORM_NAMES.get(platform, platform)} · {clean_room_id}",
            watch=True,
            auto_record=False,
            status="unknown" if implemented else STATUS_PENDING_P0,
            note=""
            if implemented
            else "适配器未接入（P0 未跑到媒体首字节）；不判定开播状态",
            created_at=time.time(),
        )
        self._rooms[room.id] = room
        self._save()
        return room.as_dict(), ""

    def remove_room(self, room_id: str) -> bool:
        self.load()
        if room_id not in self._rooms:
            return False
        del self._rooms[room_id]
        self._save()
        return True

    def set_watch(self, room_id: str, enabled: bool) -> Dict[str, Any] | None:
        """只管「在不在关注列表」，**不碰**自动录。"""
        self.load()
        room = self._rooms.get(room_id)
        if room is None:
            return None
        room.watch = bool(enabled)
        self._save()
        return room.as_dict()

    def set_auto_record(
        self, room_id: str, enabled: bool
    ) -> tuple[Dict[str, Any] | None, str]:
        """开播自动录开关。返回 (房间, 错误码)。

        没有取流适配器的平台不允许打开：巡检拿不到 ``live`` 判定，开了也只是
        一个永远不生效的勾，属于对用户撒谎。所以这里直接拒绝并说明原因。

        **不改 ``watch``**：两个字段正交。「关注」是列表显示意图，「自动录」是
        录制意图，替用户把房间塞回关注列表反而抹掉了他的选择。不关注却要自动录
        的房间由界面另行展示（见 ``docs/10 §23``），不靠偷偷改字段藏起来。
        """
        self.load()
        room = self._rooms.get(room_id)
        if room is None:
            return None, "room_not_found"
        if enabled and not registry.is_implemented(room.platform):
            return None, "platform_not_implemented"
        room.auto_record = bool(enabled)
        self._save()
        return room.as_dict(), ""

    def set_preferred_quality(
        self, room_id: str, quality_id: str
    ) -> tuple[Dict[str, Any] | None, str]:
        self.load()
        room = self._rooms.get(room_id)
        if room is None:
            return None, "room_not_found"
        room.preferred_quality = str(quality_id or "").strip()
        self._save()
        return room.as_dict(), ""

    def set_record_rules(
        self, room_id: str, record_keywords: str = "", record_schedule: str = ""
    ) -> tuple[Dict[str, Any] | None, str]:
        self.load()
        room = self._rooms.get(room_id)
        if room is None:
            return None, "room_not_found"
        room.record_keywords = str(record_keywords or "").strip()[:200]
        room.record_schedule = str(record_schedule or "").strip()[:32]
        self._save()
        return room.as_dict(), ""

    def auto_record_rooms(self) -> List[Dict[str, Any]]:
        """巡检调度的输入：所有开了自动录的房间。

        **不看 ``watch``**：用户可以不关注某个房间但继续自动录。调度只认
        录制意图，列表显示是另一回事。
        """
        self.load()
        return [room.as_dict() for room in self._rooms.values() if room.auto_record]

    def start_session(self, room_id: str) -> tuple[Dict[str, Any] | None, str]:
        """已废弃：会话由 ``live_session.LiveSessionManager`` 创建。

        这里只做房间存在性校验，避免调用方以为「返回 None 就是成功」。
        """
        self.load()
        if room_id not in self._rooms:
            return None, "room_not_found"
        return None, "delegate_to_live_session"


live_state = LiveState()


# 模块级便捷函数：路由只依赖这一层，不直接碰全局实例
def rooms() -> List[Dict[str, Any]]:
    return live_state.rooms()


def get_room(room_id: str) -> Dict[str, Any] | None:
    return live_state.get_room(room_id)


def add_room(platform: str, room_id: str, name: str = "") -> tuple[Dict[str, Any] | None, str]:
    return live_state.add_room(platform, room_id, name)


def remove_room(room_id: str) -> bool:
    return live_state.remove_room(room_id)


def set_watch(room_id: str, enabled: bool) -> Dict[str, Any] | None:
    return live_state.set_watch(room_id, enabled)


def set_auto_record(
    room_id: str, enabled: bool
) -> tuple[Dict[str, Any] | None, str]:
    return live_state.set_auto_record(room_id, enabled)


def set_preferred_quality(
    room_id: str, quality_id: str
) -> tuple[Dict[str, Any] | None, str]:
    return live_state.set_preferred_quality(room_id, quality_id)


def set_record_rules(
    room_id: str, record_keywords: str = "", record_schedule: str = ""
) -> tuple[Dict[str, Any] | None, str]:
    return live_state.set_record_rules(room_id, record_keywords, record_schedule)


def auto_record_rooms() -> List[Dict[str, Any]]:
    return live_state.auto_record_rooms()
