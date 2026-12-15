# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""会话中换清晰度（docs/10 §22 续）。

用户口径：看着看着想降档，不该被迫「停止再看一遍」。落地语义：

1. 会话不换：同一条 ``sid``、同一个分片目录、续号接着往后数，成片不断成两段；
2. 换档必须重开一路 ffmpeg（抖音档位码就是流地址 key，平台不给轨道级切换），
   但这次重开**不是断流**：不花重连预算、不动线路游标；
3. 幂等：连点同一个档位不重开流；
4. 平台没给点的档位时如实标 ``quality_unconfirmed``，不把请求值说成实给档位；
5. 终态会话拒绝换档（返回会话/说明码，不静默假装成功）。

全程 fake adapter + fake recorder，不联网、不起真实 ffmpeg。
"""

from __future__ import annotations

import asyncio
import time

import pytest

from api.services.live_session import (
    STATUS_LIVE,
    STATUS_WATCHED,
    LiveRecorder,
    LiveSessionManager,
)
from api.services.live_sites.base import (
    PROTOCOL_FLV,
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    STATUS_LIVE as ROOM_LIVE,
)

# 平台这次真的给了的档位；不在表里的请求按「平台没给」处理
_GIVEN = ("FULL_HD1", "HD1", "SD1")


class _Handle:
    def __init__(self, gate: asyncio.Event):
        self.terminated = False
        self._gate = gate

        class _Stream:
            async def read(self) -> bytes:
                return b""

        self.stderr = _Stream()

    async def wait(self) -> None:
        await self._gate.wait()

    def terminate(self) -> None:
        self.terminated = True
        self._gate.set()


class _Recorder(LiveRecorder):
    """每次 spawn 都留一个可被 terminate 的门闩，模拟「进程一直在拉流」。"""

    def __init__(self, segments: int = 3):
        super().__init__(executable="ffmpeg")
        self._segments = segments
        self.handles: list[_Handle] = []
        self.start_numbers: list[int] = []
        self.merges: list[tuple[str, str]] = []

    def executable(self) -> str:  # noqa: D102 - 测试替身
        return "ffmpeg"

    async def spawn(self, argv, cwd):
        # 续号必须来自 argv：会话重开时用「最大序号 + 1」续写，不从头覆盖。
        # 参数名是 ``-segment_start_number``，只在 >0 时出现（ffmpeg 默认从 0 起）。
        start = 0
        if "-segment_start_number" in argv:
            start = int(argv[argv.index("-segment_start_number") + 1])
        self.start_numbers.append(start)
        for offset in range(self._segments):
            (cwd / f"seg_{start + offset:05d}.ts").write_bytes(b"ts" * 10)
        handle = _Handle(asyncio.Event())
        self.handles.append(handle)
        return handle

    async def merge(self, segment_dir, output_path):
        self.merges.append((str(segment_dir), str(output_path)))
        output_path.write_bytes(b"fake-mp4")
        return True


class _Adapter:
    def __init__(self) -> None:
        self.requested: list[str] = []

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        return LiveRoomDetail(
            platform="douyin",
            room_id=room_id,
            status=ROOM_LIVE,
            title="测试房间",
            anchor_id="42",
            anchor_name="主播",
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        self.requested.append(quality_id)
        if quality_id and quality_id not in _GIVEN:
            # 用户点了平台没给的档位：退回第一条线路，并如实标「未确认」
            applied = "FULL_HD1"
            unconfirmed = True
        else:
            applied = quality_id or "FULL_HD1"
            unconfirmed = False
        return LivePlayInfo(
            platform="douyin",
            room_id=room_id,
            lines=[
                LiveLine(
                    url=f"https://cdn.example/live-{applied}.flv?sign=1",
                    protocol=PROTOCOL_FLV,
                ),
                # 给第二条线：换档不该动线路游标，只有两条线时游标才会露出来
                LiveLine(
                    url=f"https://cdn.example/backup-{applied}.flv?sign=2",
                    protocol=PROTOCOL_FLV,
                ),
            ],
            applied_quality_id=applied,
            quality_unconfirmed=unconfirmed,
        )


def _settings(**overrides):
    base = {
        "max_concurrency": 4,
        "queue_capacity": 20,
        "auto_record": False,
        "prefetch_enabled": False,
        "prefetch_max_mb": 96,
        "reconnect_max": 3,
        "record_max_gb": 50,
    }
    base.update(overrides)
    return base


def _room(room_id: str) -> dict:
    return {"id": room_id, "platform": "douyin", "room_id": room_id, "name": f"房间{room_id}"}


def _manager(tmp_path, recorder, adapter, **settings):
    return LiveSessionManager(
        settings_getter=lambda: _settings(**settings),
        adapter_getter=lambda platform: adapter if platform == "douyin" else None,
        recorder=recorder,
        runtime_dir=tmp_path,
        data_dir=tmp_path / "data",
    )


async def _drain(rounds: int = 24) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


async def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


@pytest.mark.asyncio
async def test_switch_quality_restarts_stream_in_same_session(tmp_path):
    """换档 = 重开一路流，但会话/分片目录不变，实给档位随之更新。"""
    recorder = _Recorder()
    adapter = _Adapter()
    manager = _manager(tmp_path, recorder, adapter)

    session, _ = await manager.start(_room("a"), "FULL_HD1")
    sid = session["sid"]
    await _drain()
    record = manager.session(sid)
    assert record.status == STATUS_LIVE
    assert record.applied_quality_id == "FULL_HD1"
    assert len(recorder.handles) == 1

    ok, code = manager.switch_quality(sid, "SD1")
    assert (ok, code) == (True, "")
    assert await _wait_until(lambda: len(recorder.handles) == 2)

    assert adapter.requested == ["FULL_HD1", "SD1"], "换档必须重新向平台要一次流"
    assert manager.session(sid) is record, "换档不能换掉会话对象"
    assert record.status == STATUS_LIVE
    assert record.quality_id == "SD1"
    assert record.applied_quality_id == "SD1"
    assert record.quality_unconfirmed is False
    assert recorder.handles[0].terminated is True, "旧进程要停掉，否则两路流同时写同一目录"

    manager.stop(sid)
    await _drain()


@pytest.mark.asyncio
async def test_switch_quality_keeps_segment_numbering(tmp_path):
    """同一分片目录续号：重开的那一路从「最大序号 + 1」写，不覆盖前面录到的。"""
    recorder = _Recorder(segments=3)
    manager = _manager(tmp_path, recorder, _Adapter())

    session, _ = await manager.start(_room("a"), "FULL_HD1")
    sid = session["sid"]
    await _drain()
    manager.switch_quality(sid, "SD1")
    assert await _wait_until(lambda: len(recorder.start_numbers) == 2)
    assert recorder.start_numbers == [0, 3]

    manager.stop(sid)
    await _drain()


@pytest.mark.asyncio
async def test_switch_quality_does_not_spend_reconnect_budget(tmp_path):
    """换档是我们自己杀进程，不是断流：重连计数与游标都不许动。"""
    recorder = _Recorder()
    manager = _manager(tmp_path, recorder, _Adapter())

    session, _ = await manager.start(_room("a"), "FULL_HD1")
    sid = session["sid"]
    await _drain()
    record = manager.session(sid)

    manager.switch_quality(sid, "SD1")
    assert await _wait_until(lambda: len(recorder.handles) == 2)

    assert record.reconnects == 0
    assert record.reconnect_streak == 0, "换档被算成一次失败重连就会吃掉后续真断流的预算"
    assert record.line_index == 0, "换档不是换线：游标挪了就等于把好好的线路丢掉"
    assert record.status == STATUS_LIVE

    manager.stop(sid)
    await _drain()


@pytest.mark.asyncio
async def test_switch_quality_same_value_is_idempotent(tmp_path):
    """连点同一个档位不该把流重开一次（每重开一次都是一次断流风险）。"""
    recorder = _Recorder()
    manager = _manager(tmp_path, recorder, _Adapter())

    session, _ = await manager.start(_room("a"), "FULL_HD1")
    sid = session["sid"]
    await _drain()

    ok, code = manager.switch_quality(sid, "FULL_HD1")
    assert (ok, code) == (True, "")
    await _drain()
    assert len(recorder.handles) == 1
    assert recorder.handles[0].terminated is False

    manager.stop(sid)
    await _drain()


@pytest.mark.asyncio
async def test_switch_quality_marks_unconfirmed_when_platform_ignores(tmp_path):
    """点了平台没给的档位：照实标未确认，不把请求值当成实给。"""
    recorder = _Recorder()
    manager = _manager(tmp_path, recorder, _Adapter())

    session, _ = await manager.start(_room("a"), "FULL_HD1")
    sid = session["sid"]
    await _drain()

    manager.switch_quality(sid, "4K_NOT_GIVEN")
    assert await _wait_until(lambda: len(recorder.handles) == 2)
    record = manager.session(sid)
    assert record.quality_id == "4K_NOT_GIVEN"
    assert record.applied_quality_id == "FULL_HD1"
    assert record.quality_unconfirmed is True

    manager.stop(sid)
    await _drain()


@pytest.mark.asyncio
async def test_switch_quality_keeps_recordings(tmp_path):
    """录像会话换档：录像开关不变、切换当场不 concat，停下来才定稿。"""
    recorder = _Recorder()
    manager = _manager(tmp_path, recorder, _Adapter(), reconnect_max=0)

    session, _ = await manager.start(_room("a"), "FULL_HD1", record=True)
    sid = session["sid"]
    await _drain()
    record = manager.session(sid)
    assert record.record is True

    manager.switch_quality(sid, "SD1")
    assert await _wait_until(lambda: len(recorder.handles) == 2)
    assert record.record is True
    assert recorder.merges == [], "换档当场不能定稿，否则一场直播会被切成两个成品"

    manager.stop(sid)
    await _drain()


@pytest.mark.asyncio
async def test_switch_quality_rejects_terminal_and_unknown(tmp_path):
    """结束了的会话不能换档；不存在的 sid 要如实报 not_found。"""
    recorder = _Recorder()
    manager = _manager(tmp_path, recorder, _Adapter(), reconnect_max=0)

    session, _ = await manager.start(_room("a"), "FULL_HD1")
    sid = session["sid"]
    await _drain()
    manager.stop(sid)
    assert await _wait_until(lambda: manager.session(sid).status == STATUS_WATCHED)

    assert manager.switch_quality(sid, "SD1") == (False, "session_not_active")
    assert manager.switch_quality("no-such-sid", "SD1") == (False, "session_not_found")
