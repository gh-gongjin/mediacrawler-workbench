# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""平台探针巡检（docs/10 §25）：只读验证取流链路，不开播巡检的会。

这些断言守的是几条最容易写歪的地方：

1. **没在播样本 ≠ 链路正常**：必须 skipped，且不许调 playurl；
2. **异常按类型暴露**：接口改版/需登录/网络错各归各位，不许静默降级；
3. **纯只读**：不起会话、不停会话、不改房间，一轮挂了也不许崩掉事件循环；
4. **不泄漏 detail**：公开字段来自 public_payload，签名/URL 不进接口。
"""

from __future__ import annotations

import pytest

from api.services import live_probe_patrol
from api.services.live_probe_patrol import (
    REASON_NO_LINE,
    REASON_NO_LIVE_SAMPLE,
    REASON_NO_ROOM,
    STATUS_FAILED,
    STATUS_NOT_IMPLEMENTED,
    STATUS_OK,
    STATUS_SKIPPED,
    LiveProbePatrol,
)
from api.services.live_sites.base import (
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
)
from api.services.live_sites.errors import (
    ApiChanged,
    NeedsLogin,
    NetworkFailure,
)


class FakeAdapter:
    """无批量能力：逐个返回开播态。记录调用，便于断言「没打 playurl」。"""

    id = "bilibili"

    def __init__(
        self,
        statuses=None,
        *,
        lines=2,
        play_error=None,
        detail_error_ids=(),
    ):
        self.statuses = dict(statuses or {})
        self.lines = lines
        self.play_error = play_error
        self.detail_error_ids = set(detail_error_ids)
        self.detail_calls: list[str] = []
        self.play_calls: list[str] = []

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        self.detail_calls.append(room_id)
        if room_id in self.detail_error_ids:
            raise NetworkFailure("upstream exploded", detail="secret-cookie=abc")
        return LiveRoomDetail(
            platform=self.id,
            room_id=room_id,
            status=self.statuses.get(room_id, STATUS_UNKNOWN),
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        self.play_calls.append(room_id)
        if self.play_error is not None:
            raise self.play_error
        return LivePlayInfo(
            platform=self.id,
            room_id=room_id,
            lines=[
                LiveLine(url=f"https://cdn.example/{room_id}/{i}", protocol="flv")
                for i in range(self.lines)
            ],
        )


class BatchAdapter(FakeAdapter):
    """实现 RoomRefresher：一次问完所有房间的开播态。"""

    def __init__(self, statuses=None, *, batch_error=None, **kwargs):
        super().__init__(statuses, **kwargs)
        self.batch_error = batch_error
        self.batch_calls: list[list[str]] = []

    async def get_room_status_batch(self, room_ids):
        self.batch_calls.append(list(room_ids))
        if self.batch_error is not None:
            raise self.batch_error
        return {
            rid: self.statuses.get(rid, STATUS_UNKNOWN)
            for rid in room_ids
            if rid in self.statuses
        }


class Harness:
    def __init__(self, platforms, rooms, adapters):
        self.platforms = list(platforms)
        self.rooms = list(rooms)
        self.adapters = dict(adapters)
        self.tick_count = 0

    def build(self, **kwargs):
        return LiveProbePatrol(
            platform_ids_getter=lambda: list(self.platforms),
            rooms_getter=lambda: list(self.rooms),
            adapter_getter=lambda platform: self.adapters.get(platform),
            now=lambda: 1000.0,
            **kwargs,
        )


def _room(room_id: str, platform: str = "bilibili", auto_record: bool = False) -> dict:
    return {
        "id": "room-" + room_id,
        "platform": platform,
        "room_id": room_id,
        "name": "测试房间 " + room_id,
        "watch": True,
        "auto_record": auto_record,
    }


@pytest.mark.asyncio
async def test_live_sample_resolves_lines_is_ok():
    adapter = BatchAdapter({"1": STATUS_LIVE, "2": STATUS_OFFLINE})
    harness = Harness(["bilibili"], [_room("2"), _room("1")], {"bilibili": adapter})
    snap = await harness.build().tick()

    result = snap["platforms"]["bilibili"]
    assert result["status"] == STATUS_OK
    assert result["room_id"] == "1"  # 保序，挑第一个在播样本
    assert result["lines"] == 2
    assert result["sample_count"] == 2
    assert result["refresh_mode"] == "batch"
    assert result["checked_at"] == 1000.0
    assert adapter.play_calls == ["1"]
    assert snap["ok"] == 1 and snap["failed"] == 0 and snap["skipped"] == 0
    assert snap["rounds"] == 1


@pytest.mark.asyncio
async def test_no_live_sample_is_skipped_and_never_calls_playurl():
    """房间没播只能说明「这轮没样本」，不能推成链路好或坏。"""
    adapter = BatchAdapter({"1": STATUS_OFFLINE})
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": adapter})
    snap = await harness.build().tick()

    result = snap["platforms"]["bilibili"]
    assert result["status"] == STATUS_SKIPPED
    assert result["reason"] == REASON_NO_LIVE_SAMPLE
    assert result["sample_count"] == 1
    assert adapter.play_calls == []
    assert snap["ok"] == 0
    assert snap["skipped"] == 1


@pytest.mark.asyncio
async def test_unknown_from_batch_is_not_a_live_sample():
    """平台不返回某房间 → unknown，不猜 live，也不猜 offline。"""
    adapter = BatchAdapter({})  # 两个房间都「平台没给」
    harness = Harness(["bilibili"], [_room("1"), _room("2")], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]

    assert result["status"] == STATUS_SKIPPED
    assert result["reason"] == REASON_NO_LIVE_SAMPLE
    assert adapter.play_calls == []


@pytest.mark.asyncio
async def test_no_room_is_skipped_without_hitting_platform():
    adapter = BatchAdapter({"1": STATUS_LIVE})
    harness = Harness(["bilibili"], [], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]

    assert result["status"] == STATUS_SKIPPED
    assert result["reason"] == REASON_NO_ROOM
    assert adapter.batch_calls == []
    assert adapter.play_calls == []


@pytest.mark.asyncio
async def test_missing_adapter_is_reported_not_implemented():
    harness = Harness(["douyu"], [_room("1", "douyu")], {})
    snap = await harness.build().tick()

    result = snap["platforms"]["douyu"]
    assert result["status"] == STATUS_NOT_IMPLEMENTED
    assert snap["not_implemented"] == 1
    assert snap["failed"] == 0


@pytest.mark.asyncio
async def test_batch_failure_is_exposed_not_silently_downgraded():
    """批量接口挂了正是探针要报的事，不许伪装成「没有在播样本」。"""
    adapter = BatchAdapter(
        {"1": STATUS_LIVE},
        batch_error=ApiChanged("接口改版", detail="secret-token=xyz"),
    )
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]

    assert result["status"] == STATUS_FAILED
    assert result["error_kind"] == "api_changed"
    assert "适配器修复" in result["next_action"]
    assert "secret-token" not in str(result)
    assert adapter.play_calls == []


@pytest.mark.asyncio
async def test_batch_result_not_dict_is_failure():
    class WeirdBatch(BatchAdapter):
        async def get_room_status_batch(self, room_ids):
            return []

    adapter = WeirdBatch({"1": STATUS_LIVE})
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]
    assert result["status"] == STATUS_FAILED
    assert result["error_kind"] == "api_changed"


@pytest.mark.asyncio
async def test_play_info_error_is_classified_by_type():
    adapter = BatchAdapter(
        {"1": STATUS_LIVE}, play_error=NeedsLogin("要登录", detail="cookie=secret")
    )
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]

    assert result["status"] == STATUS_FAILED
    assert result["error_kind"] == "needs_login"
    assert "扫码登录" in result["next_action"]
    assert result["room_id"] == "1"
    assert "cookie=secret" not in str(result)


@pytest.mark.asyncio
async def test_empty_lines_is_failed_no_line():
    adapter = BatchAdapter({"1": STATUS_LIVE}, lines=0)
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]

    assert result["status"] == STATUS_FAILED
    assert result["reason"] == REASON_NO_LINE
    assert result["lines"] == 0


@pytest.mark.asyncio
async def test_per_room_path_skips_one_bad_room():
    """逐个路径里单个房间失败不拖累其它样本。"""
    adapter = FakeAdapter(
        {"1": STATUS_UNKNOWN, "2": STATUS_LIVE}, detail_error_ids=("1",)
    )
    harness = Harness(["bilibili"], [_room("1"), _room("2")], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]

    assert result["status"] == STATUS_OK
    assert result["room_id"] == "2"
    assert result["refresh_mode"] == "per_room"
    assert adapter.detail_calls == ["1", "2"]


@pytest.mark.asyncio
async def test_all_detail_calls_fail_is_failure_not_no_live_sample():
    adapter = FakeAdapter({}, detail_error_ids=("1",))
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": adapter})
    result = (await harness.build().tick())["platforms"]["bilibili"]

    assert result["status"] == STATUS_FAILED
    assert result["error_kind"] == "network_failure"
    assert result["reason"] != REASON_NO_LIVE_SAMPLE
    assert "secret-cookie" not in str(result)


@pytest.mark.asyncio
async def test_probe_ignores_auto_record_flag():
    """链路健康与用户有没有开自动录无关：所有关注房间都是样本。"""
    adapter = BatchAdapter({"7": STATUS_LIVE})
    harness = Harness(
        ["bilibili"], [_room("7", auto_record=False)], {"bilibili": adapter}
    )
    result = (await harness.build().tick())["platforms"]["bilibili"]
    assert result["status"] == STATUS_OK


@pytest.mark.asyncio
async def test_probe_is_read_only_over_rooms():
    rooms = [_room("1"), _room("2")]
    before = [dict(room) for room in rooms]
    adapter = BatchAdapter({"1": STATUS_LIVE})
    harness = Harness(["bilibili"], rooms, {"bilibili": adapter})
    await harness.build().tick()
    assert rooms == before


@pytest.mark.asyncio
async def test_tick_never_raises_when_dependency_blows_up():
    def explode():
        raise RuntimeError("rooms source exploded")

    patrol = LiveProbePatrol(
        platform_ids_getter=lambda: ["bilibili"],
        rooms_getter=explode,
        adapter_getter=lambda _: BatchAdapter({}),
        now=lambda: 1000.0,
    )
    snap = await patrol.tick()
    assert snap["last_error"].startswith("RuntimeError:")
    assert snap["ticking"] is False
    assert snap["rounds"] == 0


@pytest.mark.asyncio
async def test_reentrant_tick_is_skipped():
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": BatchAdapter({})})
    patrol = harness.build()
    patrol._ticking = True
    snap = await patrol.tick()

    assert snap["skipped_reason"] == "already_running"
    assert snap["rounds"] == 0
    assert snap["platforms"] == {}


@pytest.mark.asyncio
async def test_snapshot_is_a_copy():
    harness = Harness(["bilibili"], [_room("1")], {"bilibili": BatchAdapter({})})
    patrol = harness.build()
    await patrol.tick()
    snap = patrol.snapshot()
    snap["platforms"]["bilibili"]["status"] = "tampered"
    assert patrol.platform_result("bilibili")["status"] != "tampered"


@pytest.mark.asyncio
async def test_blank_result_before_first_run():
    harness = Harness(["bilibili"], [], {})
    patrol = harness.build()
    result = patrol.platform_result("bilibili")
    assert result["status"] == ""
    assert result["room_id"] == ""
    assert "checked_at" in result


@pytest.mark.asyncio
async def test_multi_platform_counts():
    harness = Harness(
        ["bilibili", "kuaishou", "douyu"],
        [_room("1"), _room("2", "kuaishou")],
        {
            "bilibili": BatchAdapter({"1": STATUS_LIVE}),
            "kuaishou": BatchAdapter({"2": STATUS_OFFLINE}),
            "douyu": None,
        },
    )
    snap = await harness.build().tick()
    assert snap["ok"] == 1
    assert snap["skipped"] == 1
    assert snap["not_implemented"] == 1
    assert snap["failed"] == 0
    assert set(snap["platforms"]) == {"bilibili", "kuaishou", "douyu"}


def test_scheduler_disabled_by_either_switch(monkeypatch):
    monkeypatch.delenv("MW_LIVE_PROBE_PATROL", raising=False)
    monkeypatch.delenv("MW_LIVE_PATROL", raising=False)
    assert live_probe_patrol._scheduler_disabled() is False
    monkeypatch.setenv("MW_LIVE_PROBE_PATROL", "0")
    assert live_probe_patrol._scheduler_disabled() is True
    monkeypatch.setenv("MW_LIVE_PROBE_PATROL", "on")
    monkeypatch.setenv("MW_LIVE_PATROL", "0")
    assert live_probe_patrol._scheduler_disabled() is True


def test_start_scheduler_respects_disable(monkeypatch):
    monkeypatch.setenv("MW_LIVE_PROBE_PATROL", "0")
    monkeypatch.setattr(live_probe_patrol, "_patrol", None)
    live_probe_patrol.start_scheduler()
    assert live_probe_patrol._patrol is None


@pytest.mark.asyncio
async def test_stop_scheduler_without_task_does_not_raise(monkeypatch):
    monkeypatch.setattr(live_probe_patrol, "_patrol", None)
    await live_probe_patrol.stop_scheduler()
