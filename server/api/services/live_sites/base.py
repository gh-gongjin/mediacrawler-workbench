# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""适配器最小契约、可选能力协议与数据类（docs/10 §3.3 / §5.1 / §7）。

设计约束（§14 不变量 7 / 19）：

- **平台差异只在适配器**：``live_relay`` / ``live_session`` / ``live_errors`` /
  ``routers/live`` 一律不写按平台 id 的分支判断，能力靠 ``isinstance`` 探。
- **注入式可测**：``transport`` / ``now`` 由调用方注入，解析逻辑写成纯函数，
  单测不联网。
- **多线路而不是单个 stream_url**：``LivePlayInfo`` 带 ``lines[]`` 与租约，
  录制逐线路游标推进，失败才换下一条。
- **清晰度 id 与 label 分离**：``quality_id`` 只用于请求，``quality_label``
  只用于显示；``applied_quality_id`` 记服务端实际给的档位（匿名请求会被静默降档）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Protocol, runtime_checkable

# 线路协议
PROTOCOL_FLV = "flv"
PROTOCOL_HLS = "hls"

# 房间状态：没有平台证据时用 UNKNOWN，**绝不编造 offline**
STATUS_LIVE = "live"
STATUS_OFFLINE = "offline"
STATUS_UNKNOWN = "unknown"


@dataclass
class LiveRoomDetail:
    platform: str
    room_id: str
    status: str = STATUS_UNKNOWN
    title: str = ""
    anchor_id: str = ""
    anchor_name: str = ""
    live_started_at: float = 0.0
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "room_id": self.room_id,
            "status": self.status,
            "title": self.title,
            "anchor_id": self.anchor_id,
            "anchor_name": self.anchor_name,
            "live_started_at": self.live_started_at,
            "reason": self.reason,
        }


@dataclass
class LiveLine:
    """一条可拉的线路。``url`` 是签名地址，**只在内存**流转，不落盘不进日志。"""

    url: str
    protocol: str = PROTOCOL_FLV
    quality_id: str = ""
    quality_label: str = ""
    headers: Dict[str, str] = field(default_factory=dict)


@dataclass
class LivePlayInfo:
    platform: str
    room_id: str
    lines: List[LiveLine] = field(default_factory=list)
    qualities: List[Dict[str, str]] = field(default_factory=list)
    headers: Dict[str, str] = field(default_factory=dict)
    lease: Dict[str, float] = field(default_factory=dict)
    applied_quality_id: str = ""
    quality_unconfirmed: bool = False

    @property
    def protocol(self) -> str:
        return self.lines[0].protocol if self.lines else ""

    def line_at(self, index: int) -> LiveLine | None:
        if 0 <= index < len(self.lines):
            return self.lines[index]
        return None


@runtime_checkable
class LiveSiteAdapter(Protocol):
    """最小契约：任何平台适配器只要实现这两个方法就能被主干调度。"""

    id: str
    name: str

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail: ...

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo: ...


@runtime_checkable
class RoomRefresher(Protocol):
    async def get_room_status_batch(self, room_ids: List[str]) -> Dict[str, str]: ...


@runtime_checkable
class PlayUrlResolver(Protocol):
    async def get_play_info(self, room_id: str, quality_id: str) -> LivePlayInfo: ...


@runtime_checkable
class PlayUrlCursor(Protocol):
    async def get_play_info_at(
        self, room_id: str, quality_id: str, line_index: int
    ) -> LivePlayInfo: ...


@runtime_checkable
class PlayRecovery(Protocol):
    async def refresh_play_info(self, room_id: str, quality_id: str) -> LivePlayInfo: ...


@runtime_checkable
class LeaseMetadata(Protocol):
    def refresh_at(self, url: str) -> Any: ...

    def invalid_at(self, url: str) -> Any: ...


@runtime_checkable
class RecordRoomResolver(Protocol):
    async def get_room_detail_for_recording(self, room_id: str) -> LiveRoomDetail: ...


@runtime_checkable
class LinkResolver(Protocol):
    def parse_room_url(self, url: str) -> Any: ...

    def needs_resolving(self, url: str) -> bool: ...

    def resolve_short_link(self, url: str) -> Any: ...


@runtime_checkable
class DanmakuProvider(Protocol):
    def get_danmaku(self, room_id: str) -> Any: ...


@runtime_checkable
class RoomSearch(Protocol):
    """按主播昵称模糊搜直播间，返回 ``LiveRoomSearchCandidate`` 同形字典。

    统一成抖音那套字段（``sec_uid/web_rid/live_room_id/...``）是为了让前端
    只写一份候选列表；各平台缺的字段留空，**不编造**关注数、作品数。
    """

    async def search_rooms(self, keyword: str) -> List[Dict[str, Any]]: ...


@runtime_checkable
class CategoryProvider(Protocol):
    """直播平台分类/分区列表，返回 ``[{"id": "...", "name": "..."}]``。"""

    async def get_categories(self) -> List[Dict[str, str]]: ...


@runtime_checkable
class RecommendProvider(Protocol):
    """热门/推荐直播间列表，返回统一候选字典。"""

    async def get_recommend_rooms(self, page: int = 1, category_id: str = "") -> List[Dict[str, Any]]: ...


CAPABILITY_PROTOCOLS: Dict[str, type] = {
    "room_search": RoomSearch,
    "room_status_batch": RoomRefresher,
    "play_info": PlayUrlResolver,
    "play_info_cursor": PlayUrlCursor,
    "play_recovery": PlayRecovery,
    "lease_metadata": LeaseMetadata,
    "record_room": RecordRoomResolver,
    "link_resolver": LinkResolver,
    "danmaku": DanmakuProvider,
    "categories": CategoryProvider,
    "recommend": RecommendProvider,
}


def pick_headers(headers: Dict[str, str] | None) -> Dict[str, str]:
    """headers 名小写并剔除 CR/LF/NUL（§8：防 argv/CRLF 注入）。"""
    if not headers:
        return {}
    cleaned: Dict[str, str] = {}
    for key, value in headers.items():
        name = str(key or "").strip().lower()
        if not name or any(ch in name for ch in "\r\n\x00"):
            continue
        text = str(value if value is not None else "")
        text = text.replace("\r", "").replace("\n", "").replace("\x00", "")
        cleaned[name] = text
    return cleaned
