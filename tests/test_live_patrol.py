# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""开播自动录巡检（docs/10 §23）。

巡检解决的问题不是「这次录不录」（那是起播请求的 record 开关），而是
**没人在电脑前时，主播开播了谁来起会话**。

这些断言守的是几条容易写错的东西：

1. 总闸关就不动（连状态都不刷），不能「关了还在打平台接口」；
2. 适配器给 ``unknown`` 就什么都不做，绝不能当成 offline 或 live；
3. 关播只停 ``auto=True`` 的会话，用户手动开的会话不许被顺手停掉；
4. 一轮起到并发上限就收手，不排队霸占用户手动起播的位置；
5. 任何异常都不许把巡检打崩（它挂在服务生命周期上，崩了没人重启它）。
"""

from __future__ import annotations

import asyncio

import pytest

from api.services.live_patrol import (
    SKIP_GLOBAL_OFF,
    SKIP_NO_ROOMS,
    LivePatrol,
)
from api.services.live_sites.base import (
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
    LivePlayInfo,
    LiveRoomDetail,
)


class FakeAdapter:
    """按 room_id 返回预设开播态；顺便记录被查了哪些房间。"""

    id = "bilibili"
    name = "哔哩哔哩"

    def __init__(self, statuses=None, error_ids=()):
        self.statuses = dict(statuses or {})
        self.error_ids = set(error_ids)
        self.calls = []

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        self.calls.append(room_id)
        if room_id in self.error_ids:
            raise RuntimeError("platform exploded")
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=self.statuses.get(room_id, STATUS_UNKNOWN),
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        return LivePlayInfo(platform=self.id, room_id=room_id)


class BatchAdapter(FakeAdapter):
    """实现了批量刷新能力的平台。

    ``omit_ids`` 模拟真机实测的情况：平台对某些房间（不存在/被封）压根不给结果。
    """

    def __init__(self, statuses=None, fail=False, omit_ids=()):
        super().__init__(statuses)
        self.batch_calls = 0
        self.fail = fail
        self.omit_ids = set(omit_ids)

    async def get_room_status_batch(self, room_ids):
        self.batch_calls += 1
        if self.fail:
            raise RuntimeError("batch blew up")
        return {
            rid: self.statuses.get(rid, STATUS_UNKNOWN)
            for rid in room_ids
            if rid not in self.omit_ids
        }


class Harness:
    """把巡检的五个依赖都收成可断言的假对象。"""

    def __init__(self, rooms, adapters, settings=None, sessions=None):
        self.rooms = list(rooms)
        self.adapters = dict(adapters)
        self.settings = {"auto_record": True, "max_concurrency": 4}
        if settings:
            self.settings.update(settings)
        self.sessions = list(sessions or [])
        self.started = []
        self.stopped = []
        self.start_code = ""

    async def start(self, room, quality_id="", record=False, auto=False):
        self.started.append(
            {"room_key": room.get("id"), "record": record, "auto": auto}
        )
        if self.start_code:
            return None, self.start_code
        sid = "sid-" + str(room.get("id"))
        session = {
            "sid": sid,
            "room_key": room.get("id"),
            "status": "live",
            "record": record,
            "auto": auto,
        }
        self.sessions.append(session)
        return session, ""

    def stop(self, sid):
        self.stopped.append(sid)
        for session in self.sessions:
            if session.get("sid") == sid:
                session["status"] = "completed"
        return True

    def sessions_list(self):
        return list(self.sessions)

    def build(self, **kwargs):
        return LivePatrol(
            rooms_getter=lambda: list(self.rooms),
            adapter_getter=lambda platform: self.adapters.get(platform),
            settings_getter=lambda: dict(self.settings),
            session_start=self.start,
            session_stop=self.stop,
            sessions_getter=self.sessions_list,
            per_room_delay=0,
            now=lambda: 1000.0,
            **kwargs,
        )


def _room(room_id: str, platform: str = "bilibili", enabled: bool = True) -> dict:
    return {
        "id": "room-" + room_id,
        "platform": platform,
        "room_id": room_id,
        "name": "测试房间 " + room_id,
        "watch": True,
        "auto_record": enabled,
    }


@pytest.mark.asyncio
async def test_global_switch_off_skips_everything():
    """总闸关：不起会话，而且**连平台都不查**（省流量也省风控）。"""
    adapter = FakeAdapter({"1": STATUS_LIVE})
    harness = Harness([_room("1")], {"bilibili": adapter}, settings={"auto_record": False})
    snapshot = await harness.build().tick()

    assert snapshot["skipped_reason"] == SKIP_GLOBAL_OFF
    assert adapter.calls == []
    assert harness.started == []
    # 跳过时不能留着上一轮的读数，否则页面出现「已跳过 · 查了 N 间」
    assert snapshot["rooms_checked"] == 0
    assert snapshot["started"] == []


@pytest.mark.asyncio
async def test_no_auto_record_rooms_is_noop():
    adapter = FakeAdapter({"1": STATUS_LIVE})
    harness = Harness([], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    assert snapshot["skipped_reason"] == SKIP_NO_ROOMS
    assert adapter.calls == []


@pytest.mark.asyncio
async def test_live_room_starts_recording_session():
    """开播就起会话，且必须是 record=True + auto=True。"""
    adapter = FakeAdapter({"111": STATUS_LIVE})
    harness = Harness([_room("111")], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    assert harness.started == [{"room_key": "room-111", "record": True, "auto": True}]
    assert snapshot["started"][0]["room_key"] == "room-111"
    assert snapshot["rooms"]["room-111"]["status"] == STATUS_LIVE


@pytest.mark.asyncio
async def test_offline_stops_only_auto_session():
    """关播：只停巡检自己起的会话，用户手动开的不能被动。"""
    auto_session = {
        "sid": "sid-a",
        "room_key": "room-1",
        "status": "live",
        "record": True,
        "auto": True,
    }
    manual_session = {
        "sid": "sid-m",
        "room_key": "room-2",
        "status": "live",
        "record": False,
        "auto": False,
    }
    adapter = FakeAdapter({"1": STATUS_OFFLINE, "2": STATUS_OFFLINE})
    harness = Harness(
        [_room("1"), _room("2")],
        {"bilibili": adapter},
        sessions=[auto_session, manual_session],
    )
    snapshot = await harness.build().tick()

    assert harness.stopped == ["sid-a"], "手动会话不能被关播巡检停掉"
    assert snapshot["stopped"][0]["sid"] == "sid-a"


@pytest.mark.asyncio
async def test_batch_offline_stops_only_auto_session():
    """批量路径是另一条刷新分支，关播停会话的约束要单独守一遍。"""
    auto_session = {
        "sid": "sid-a",
        "room_key": "room-1",
        "status": "live",
        "record": True,
        "auto": True,
    }
    manual_session = {
        "sid": "sid-m",
        "room_key": "room-2",
        "status": "live",
        "record": False,
        "auto": False,
    }
    adapter = BatchAdapter({"1": STATUS_OFFLINE, "2": STATUS_OFFLINE})
    harness = Harness(
        [_room("1"), _room("2")],
        {"bilibili": adapter},
        sessions=[auto_session, manual_session],
    )
    snapshot = await harness.build().tick()

    assert adapter.batch_calls == 1
    assert snapshot["platforms"]["bilibili"]["refresh_mode"] == "batch"
    assert harness.stopped == ["sid-a"], "批量路径也不能碰用户手动开的会话"


@pytest.mark.asyncio
async def test_unknown_status_is_left_alone():
    """没有平台证据就什么都不做：不编造开播，也不编造关播。"""
    adapter = FakeAdapter({"1": STATUS_UNKNOWN})
    harness = Harness([_room("1")], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    assert harness.started == []
    assert harness.stopped == []
    assert snapshot["rooms"]["room-1"]["status"] == STATUS_UNKNOWN


@pytest.mark.asyncio
async def test_live_room_with_existing_session_is_not_duplicated():
    """房间已经在跑（无论是谁起的），巡检不重复起会话。"""
    adapter = FakeAdapter({"1": STATUS_LIVE})
    harness = Harness(
        [_room("1")],
        {"bilibili": adapter},
        sessions=[
            {"sid": "sid-x", "room_key": "room-1", "status": "live", "record": False, "auto": False}
        ],
    )
    await harness.build().tick()
    assert harness.started == []


@pytest.mark.asyncio
async def test_concurrency_limit_does_not_queue_extra_rooms():
    """配额满了就收手：自动录不许把队列塞满，让用户手动起播排不上。"""
    statuses = {str(i): STATUS_LIVE for i in range(1, 4)}
    adapter = FakeAdapter(statuses)
    harness = Harness(
        [_room(str(i)) for i in range(1, 4)],
        {"bilibili": adapter},
        settings={"max_concurrency": 2},
    )
    await harness.build().tick()
    # 两个槽位起两条，第三条留到下一轮（不起，也不排队）
    assert len(harness.started) == 2


@pytest.mark.asyncio
async def test_running_sessions_count_against_slots():
    """已有会话占着槽位时，本轮能起的数量要相应减少。"""
    adapter = FakeAdapter({"1": STATUS_LIVE, "2": STATUS_LIVE})
    harness = Harness(
        [_room("1"), _room("2")],
        {"bilibili": adapter},
        settings={"max_concurrency": 2},
        sessions=[
            {"sid": "sid-o", "room_key": "room-9", "status": "live", "record": False, "auto": False}
        ],
    )
    await harness.build().tick()
    assert len(harness.started) == 1


@pytest.mark.asyncio
async def test_unimplemented_platform_is_reported_not_crashed():
    # 用 bigo 当「没有适配器」的样例
    adapter = None
    harness = Harness([_room("1", platform="bigo")], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    assert snapshot["platforms"]["bigo"]["error"] == "platform_not_implemented"
    assert harness.started == []


@pytest.mark.asyncio
async def test_single_room_failure_degrades_to_unknown():
    """一个房间查挂了不影响同平台其它房间，失败数如实上报。"""
    adapter = FakeAdapter({"2": STATUS_LIVE}, error_ids={"1"})
    harness = Harness([_room("1"), _room("2")], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    assert snapshot["platforms"]["bilibili"]["failed"] == 1
    assert snapshot["rooms"]["room-1"]["status"] == STATUS_UNKNOWN
    assert [item["room_key"] for item in harness.started] == ["room-2"]


@pytest.mark.asyncio
async def test_batch_capable_adapter_uses_batch():
    """实现了批量刷新的平台不该被逐个查（否则风控和耗时都会翻倍）。"""
    adapter = BatchAdapter({"1": STATUS_LIVE, "2": STATUS_OFFLINE})
    harness = Harness([_room("1"), _room("2")], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    assert adapter.batch_calls == 1
    assert adapter.calls == [], "有批量能力时不应退化成逐个查询"
    assert snapshot["platforms"]["bilibili"]["refresh_mode"] == "batch"


@pytest.mark.asyncio
async def test_batch_failure_falls_back_to_single_queries():
    adapter = BatchAdapter({"1": STATUS_LIVE}, fail=True)
    harness = Harness([_room("1")], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    assert adapter.batch_calls == 1
    assert adapter.calls == ["1"]
    assert len(harness.started) == 1
    assert snapshot["platforms"]["bilibili"]["refresh_mode"] == "per_room"


@pytest.mark.asyncio
async def test_batch_mode_is_visible_in_snapshot():
    """走没走批量必须能从接口看出来，否则静默退化成逐个没人发现。"""
    adapter = BatchAdapter({"1": STATUS_LIVE})
    harness = Harness([_room("1")], {"bilibili": adapter})
    snapshot = await harness.build().tick()

    info = snapshot["platforms"]["bilibili"]
    assert info["refresh_mode"] == "batch"
    assert info["unknown"] == 0


@pytest.mark.asyncio
async def test_batch_missing_room_is_unknown_and_never_stops_session():
    """平台不给某个房间的结果时，只能判 unknown。

    判成 offline 会停掉正在录的会话——这是批量接口最容易踩的坑
    （B站对不存在的房间压根不返回，见 §24.2）。
    """
    adapter = BatchAdapter({"1": STATUS_LIVE}, omit_ids={"1"})
    existing = {
        "sid": "sid-old",
        "room_key": "room-1",
        "status": "live",
        "record": True,
        "auto": True,
    }
    harness = Harness([_room("1")], {"bilibili": adapter}, sessions=[existing])
    snapshot = await harness.build().tick()

    assert snapshot["rooms"]["room-1"]["status"] == STATUS_UNKNOWN
    assert snapshot["platforms"]["bilibili"]["unknown"] == 1
    assert snapshot["platforms"]["bilibili"]["failed"] == 0
    assert harness.stopped == [], "unknown 不许停会话"
    assert harness.started == [], "unknown 也不许起会话"


@pytest.mark.asyncio
async def test_start_failure_is_surfaced():
    """起会话失败（队列满等）要把原因留在快照里，不能静默当成功。"""
    adapter = FakeAdapter({"1": STATUS_LIVE})
    harness = Harness([_room("1")], {"bilibili": adapter})
    harness.start_code = "queue_full"
    snapshot = await harness.build().tick()

    assert snapshot["started"] == []
    assert snapshot["platforms"]["bilibili"]["error"] == "queue_full"


@pytest.mark.asyncio
async def test_tick_never_raises_when_adapter_getter_explodes():
    """巡检挂在服务生命周期上，自己崩了没人会重启它。"""

    def boom(_platform):
        raise RuntimeError("registry locked")

    patrol = LivePatrol(
        rooms_getter=lambda: [_room("1")],
        adapter_getter=boom,
        settings_getter=lambda: {"auto_record": True, "max_concurrency": 4},
        session_start=Harness([], {}).start,
        session_stop=lambda sid: True,
        sessions_getter=lambda: [],
        per_room_delay=0,
    )
    snapshot = await patrol.tick()
    assert "RuntimeError" in snapshot["last_error"]


@pytest.mark.asyncio
async def test_tick_skips_when_previous_round_still_running():
    """上一轮没跑完（平台慢）不能叠着打；重叠时直接跳过。"""
    patrol = Harness([_room("1")], {"bilibili": FakeAdapter({"1": STATUS_LIVE})}).build()
    patrol._ticking = True
    snapshot = await patrol.tick()
    assert snapshot["skipped_reason"] == "already_running"
    patrol._ticking = False


@pytest.mark.asyncio
async def test_room_memory_is_capped():
    """长期运行不能让房间状态表无限涨。"""
    statuses = {str(i): STATUS_OFFLINE for i in range(50)}
    adapter = FakeAdapter(statuses)
    harness = Harness([_room(str(i)) for i in range(50)], {"bilibili": adapter})
    patrol = harness.build(max_rooms=10)
    await patrol.tick()
    assert len(patrol.snapshot()["rooms"]) == 10


@pytest.mark.asyncio
async def test_scheduler_can_start_and_stop():
    """定时器要能真的挂上事件循环并干净地停掉。"""
    adapter = FakeAdapter({"1": STATUS_OFFLINE})
    harness = Harness([_room("1")], {"bilibili": adapter})
    patrol = harness.build(interval=0.01)

    patrol.start()
    await asyncio.sleep(0.05)
    await patrol.stop()
    assert patrol.snapshot()["running"] is False


def test_room_matches_record_rules_keywords_and_schedule():
    from datetime import datetime
    from api.services.live_patrol import room_matches_record_rules

    dt_in = datetime(2026, 12, 7, 21, 30)
    dt_out = datetime(2026, 12, 7, 14, 0)
    room = {"record_schedule": "20:00-23:00", "record_keywords": "专场, 赛事"}
    assert room_matches_record_rules(room, title="今晚专场带货", now_dt=dt_in) is True
    assert room_matches_record_rules(room, title="日常闲聊", now_dt=dt_in) is False
    assert room_matches_record_rules(room, title="今晚专场带货", now_dt=dt_out) is False

    overnight = {"record_schedule": "22:00-02:00", "record_keywords": ""}
    assert room_matches_record_rules(overnight, now_dt=datetime(2026, 12, 7, 23, 30)) is True
    assert room_matches_record_rules(overnight, now_dt=datetime(2026, 12, 7, 1, 30)) is True
    assert room_matches_record_rules(overnight, now_dt=datetime(2026, 12, 7, 15, 0)) is False


@pytest.mark.asyncio
async def test_smart_backoff_skips_long_offline_rooms():
    adapter = FakeAdapter({"1": STATUS_OFFLINE})
    harness = Harness([_room("1")], {"bilibili": adapter})
    patrol = harness.build()
    room_key = _room("1")["id"]
    patrol._offline_streak[room_key] = 12
    patrol._round_index = 0  # next round_index = 1 (1 % 3 != 0)
    snap = await patrol.tick()
    assert snap["rooms_checked"] == 0

    patrol._round_index = 2  # next round_index = 3 (3 % 3 == 0)
    snap2 = await patrol.tick()
    assert snap2["rooms_checked"] == 1
