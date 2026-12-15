# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""只看不录（docs/10 §22）。

用户口径：**要不要录制要打开开关，默认只看不录**。落地语义：

1. ``start(room)`` 不传 ``record`` 就是纯观看，会话 ``record=False``；
2. 纯观看仍拉流切片（播放列表由这一路 ffmpeg 写），但分片只做环形缓冲，
   结束是 ``watched``：不 concat、不写 records、不进素材库、清掉分片目录；
3. ``record=True`` 才是录制，行为与 P1/P2 一致（定稿入库）；
4. 环形回收只删 ``seg_%05d.ts``，删不到播放列表窗口以内；
5. 续号按**最大序号 + 1**，不能按片数（环形缓冲会让序号倒退）。

全程 fake adapter + fake recorder，不联网、不起真实 ffmpeg。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from api.services.live_session import (
    STATUS_COMPLETED,
    STATUS_WATCHED,
    WATCH_KEEP_SEGMENTS,
    LiveRecorder,
    LiveSessionManager,
    clear_watch_dir,
    next_segment_number,
    reclaim_watch_segments,
)
from api.services.live_sites.base import (
    PROTOCOL_FLV,
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    STATUS_LIVE as ROOM_LIVE,
)


class _Handle:
    def __init__(self, gate=None):
        self.terminated = False
        self._gate = gate

        class _Stream:
            async def read(self) -> bytes:
                return b""

        self.stderr = _Stream()

    async def wait(self) -> None:
        if self._gate is not None:
            await self._gate.wait()

    def terminate(self) -> None:
        self.terminated = True
        if self._gate is not None:
            self._gate.set()


class _Recorder(LiveRecorder):
    def __init__(self, gate=None, segments: int = 3):
        super().__init__(executable="ffmpeg")
        self._gate = gate
        self._segments = segments
        self.handles: list[_Handle] = []
        self.merges: list[tuple[str, str]] = []

    def executable(self) -> str:  # noqa: D102 - 测试替身
        return "ffmpeg"

    async def spawn(self, argv, cwd):
        for index in range(self._segments):
            (cwd / f"seg_{index:05d}.ts").write_bytes(b"ts" * 10)
        handle = _Handle(self._gate)
        self.handles.append(handle)
        return handle

    async def merge(self, segment_dir, output_path):
        self.merges.append((str(segment_dir), str(output_path)))
        output_path.write_bytes(b"fake-mp4")
        return True


class _Adapter:
    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        return LiveRoomDetail(
            platform="bilibili",
            room_id=room_id,
            status=ROOM_LIVE,
            title="测试房间",
            anchor_id="42",
            anchor_name="主播",
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        return LivePlayInfo(
            platform="bilibili",
            room_id=room_id,
            lines=[LiveLine(url="https://cdn.example/live.flv?sign=1", protocol=PROTOCOL_FLV)],
            applied_quality_id="250",
        )


def _settings(**overrides):
    base = {
        "max_concurrency": 4,
        "queue_capacity": 20,
        "auto_record": False,
        "prefetch_enabled": False,
        "prefetch_max_mb": 96,
        "reconnect_max": 0,
        "record_max_gb": 50,
    }
    base.update(overrides)
    return base


def _room(room_id: str) -> dict:
    return {"id": room_id, "platform": "bilibili", "room_id": room_id, "name": f"房间{room_id}"}


def _manager(tmp_path, recorder, **settings):
    return LiveSessionManager(
        settings_getter=lambda: _settings(**settings),
        adapter_getter=lambda platform: _Adapter() if platform == "bilibili" else None,
        recorder=recorder,
        runtime_dir=tmp_path,
        # 成品目录也钉在临时目录：不写真实 data/，影子副本里也不会去找 paths 模块
        data_dir=tmp_path / "data",
    )


async def _drain(rounds: int = 24) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


async def _wait_until(predicate, timeout: float = 2.0) -> bool:
    """清目录走 ``to_thread``，要给线程真时间；只 sleep(0) 会断言得太早。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


@pytest.mark.asyncio
async def test_start_defaults_to_watch_only(tmp_path):
    """不传 record 就是纯观看——默认值必须是 False，不存在「忘了传就默默录」。"""
    manager = _manager(tmp_path, _Recorder(gate=asyncio.Event()))
    session, code = await manager.start(_room("a"))
    await _drain()
    assert code == ""
    assert session["record"] is False

    manager.stop(session["sid"])
    await _drain()


@pytest.mark.asyncio
async def test_watch_only_ends_as_watched_without_merge_or_record(tmp_path):
    """上游关播自然结束：标 watched，不 concat、不写 records、不留分片。"""
    recorder = _Recorder(gate=None, segments=3)
    manager = _manager(tmp_path, recorder)

    session, _ = await manager.start(_room("a"))
    await _drain()

    record = manager.session(session["sid"])
    assert record.status == STATUS_WATCHED
    assert recorder.merges == [], "只看不录绝不能 concat 出成品"
    assert not (tmp_path / "live_recordings.json").exists(), "只看不录不能进入库记录"
    assert record.merged_path == ""
    # 分片目录连同播放列表一起清掉，不留观看残留
    segment_dir = Path(record.segment_dir)
    assert record.segment_dir
    assert await _wait_until(lambda: not segment_dir.exists()), segment_dir


@pytest.mark.asyncio
async def test_watch_only_stop_is_watched_not_canceled(tmp_path):
    """主动停止观看是「看完」，不是「取消」，也不该产空素材。"""
    recorder = _Recorder(gate=asyncio.Event(), segments=3)
    manager = _manager(tmp_path, recorder)

    session, _ = await manager.start(_room("a"))
    await _drain()
    assert manager.stop(session["sid"]) is True
    await _drain(40)

    record = manager.session(session["sid"])
    assert record.status == STATUS_WATCHED
    assert recorder.merges == []
    assert not (tmp_path / "live_recordings.json").exists()


@pytest.mark.asyncio
async def test_record_flag_still_merges_and_records(tmp_path):
    """打开录制开关后行为与 P1/P2 一致：定稿 mp4 + 入库记录，不被本次改动带走。"""
    recorder = _Recorder(gate=None, segments=3)
    manager = _manager(tmp_path, recorder)

    session, _ = await manager.start(_room("a"), record=True)
    await _drain()

    record = manager.session(session["sid"])
    assert record.record is True
    assert record.status == STATUS_COMPLETED
    assert recorder.merges, "录制会话必须 concat 成品"
    records = json.loads((tmp_path / "live_recordings.json").read_text(encoding="utf-8"))
    assert records[0]["session_id"] == record.sid


@pytest.mark.asyncio
async def test_auto_flag_marks_scheduler_started_sessions(tmp_path):
    """``auto=True`` 必须落到会话记录上（重启收编后也要能还原）。

    巡检关播时只停 ``auto`` 会话：这个标记一丢，要么停掉用户手动开的会话，
    要么自己的会话永远停不掉——两种都是线上能直接看到的错。
    """
    recorder = _Recorder(gate=asyncio.Event())
    manager = _manager(tmp_path, recorder)

    auto, _ = await manager.start(_room("a"), record=True, auto=True)
    manual, _ = await manager.start(_room("b"))

    assert manager.session(auto["sid"]).auto is True
    assert manager.session(manual["sid"]).auto is False
    assert manager.session(auto["sid"]).record is True

    # 落盘再收编：重启后仍分得清哪条是巡检起的
    manager._persist()
    reloaded = _manager(tmp_path, _Recorder(gate=None))
    reloaded.load()
    assert reloaded.session(auto["sid"]).auto is True
    assert reloaded.session(manual["sid"]).auto is False


@pytest.mark.asyncio
async def test_counts_split_recording_and_watching(tmp_path):
    """running 同时包含观看与录制，但两者要分开计数，页面才不会把观看算成录制。"""
    manager = _manager(tmp_path, _Recorder(gate=asyncio.Event()))

    watching, _ = await manager.start(_room("a"))
    recording, _ = await manager.start(_room("b"), record=True)
    await _drain()

    counts = manager.counts()
    assert counts["running"] == 2
    assert counts["recording"] == 1
    assert counts["watching"] == 1

    manager.stop(watching["sid"])
    manager.stop(recording["sid"])
    await _drain(40)


@pytest.mark.asyncio
async def test_upgrade_watch_to_record_keeps_writing_and_merges_on_stop(tmp_path):
    """会话内补录：停掉环形回收、把 record 置真，停止时按录制会话定稿入库。

    分片本来就是同一路 ffmpeg 写的，升级不该停流重拉（重拉丢现场）。
    """
    recorder = _Recorder(gate=asyncio.Event(), segments=3)
    manager = _manager(tmp_path, recorder)

    session, _ = await manager.start(_room("a"))
    await _drain()
    assert manager.session(session["sid"]).record is False
    assert manager._reclaim.get(session["sid"]) is not None, "观看会话必须起环形回收"

    upgraded, code = manager.upgrade_to_record(session["sid"])
    assert upgraded is True and code == ""

    record = manager.session(session["sid"])
    assert record.record is True
    assert record.record_upgraded_at > 0
    # 回收任务必须停掉：留着它，补录下来的片还会被当缓冲删掉
    assert manager._reclaim.get(session["sid"]) is None

    manager.stop(session["sid"])
    await _drain(40)

    record = manager.session(session["sid"])
    assert record.status == STATUS_COMPLETED, "补录会话停止后是录制完成，不是 watched"
    assert recorder.merges, "补录会话必须 concat 出成品"
    assert (tmp_path / "live_recordings.json").exists()
    assert len(recorder.handles) == 1, "升级不许重拉流"


@pytest.mark.asyncio
async def test_upgrade_is_idempotent_and_rejects_finished_session(tmp_path):
    recorder = _Recorder(gate=asyncio.Event(), segments=2)
    manager = _manager(tmp_path, recorder)

    session, _ = await manager.start(_room("a"))
    await _drain()
    first, _ = manager.upgrade_to_record(session["sid"])
    started_at = manager.session(session["sid"]).record_upgraded_at
    again, _ = manager.upgrade_to_record(session["sid"])
    assert first is True and again is True
    assert manager.session(session["sid"]).record_upgraded_at == started_at, "幂等不重置起始时间"

    manager.stop(session["sid"])
    await _drain(40)
    ok, code = manager.upgrade_to_record(session["sid"])
    assert ok is False and code == "session_not_active"
    assert manager.upgrade_to_record("nope") == (False, "session_not_found")


@pytest.mark.asyncio
async def test_upgrade_keeps_queued_session_record_flag(tmp_path):
    """排队中的会话也能改：此时还没起 ffmpeg，改的只是「轮到它时录不录」。"""
    manager = _manager(tmp_path, _Recorder(gate=asyncio.Event()), max_concurrency=1)
    running, _ = await manager.start(_room("a"))
    queued, _ = await manager.start(_room("b"))
    await _drain()

    assert manager.session(queued["sid"]).status == "queued"
    ok, _ = manager.upgrade_to_record(queued["sid"])
    assert ok is True and manager.session(queued["sid"]).record is True

    manager.stop(running["sid"])
    manager.stop(queued["sid"])
    await _drain(40)


def test_reclaim_keeps_only_newest_segments(tmp_path):
    """环形回收：留下的必须多于播放列表窗口，且绝不碰非分片文件。"""
    for index in range(12):
        (tmp_path / f"seg_{index:05d}.ts").write_bytes(b"ts")
    (tmp_path / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("不是分片", encoding="utf-8")

    removed = reclaim_watch_segments(tmp_path)

    left = sorted(path.name for path in tmp_path.glob("seg_*.ts"))
    assert removed == 12 - WATCH_KEEP_SEGMENTS
    assert len(left) == WATCH_KEEP_SEGMENTS
    # 最旧的被删，最新的留着；保留数必须大于播放列表窗口（6）
    assert left[0] == f"seg_{12 - WATCH_KEEP_SEGMENTS:05d}.ts"
    assert left[-1] == "seg_00011.ts"
    assert WATCH_KEEP_SEGMENTS > 6
    assert (tmp_path / "index.m3u8").exists() and (tmp_path / "notes.txt").exists()


def test_reclaim_is_noop_below_budget(tmp_path):
    for index in range(3):
        (tmp_path / f"seg_{index:05d}.ts").write_bytes(b"ts")
    assert reclaim_watch_segments(tmp_path) == 0
    assert len(list(tmp_path.glob("seg_*.ts"))) == 3


def test_next_segment_number_uses_max_index_not_count(tmp_path):
    """只看不录删掉旧片后，「片数」会小于最大序号；按片数续号会让序号倒退。"""
    for index in range(40, 49):
        (tmp_path / f"seg_{index:05d}.ts").write_bytes(b"ts")
    assert len(list(tmp_path.glob("seg_*.ts"))) == 9
    assert next_segment_number(tmp_path) == 49

    assert next_segment_number(tmp_path / "empty") == 0


def test_clear_watch_dir_keeps_foreign_files(tmp_path):
    """收尾只删自己写的东西：分片与播放列表删掉，别人的文件留着。"""
    (tmp_path / "seg_00000.ts").write_bytes(b"ts")
    (tmp_path / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
    (tmp_path / "keep.bin").write_bytes(b"\x00")

    clear_watch_dir(tmp_path)

    assert not (tmp_path / "seg_00000.ts").exists()
    assert not (tmp_path / "index.m3u8").exists()
    assert (tmp_path / "keep.bin").exists()
    assert tmp_path.exists()


@pytest.mark.asyncio
async def test_discard_refuses_dirs_outside_runtime(tmp_path):
    """记录里的路径再奇怪也不能删到 live_segments 之外。"""
    runtime = tmp_path / "runtime"
    outside = tmp_path / "someone-else"
    runtime.mkdir()
    outside.mkdir()
    (outside / "seg_00000.ts").write_bytes(b"ts")

    manager = _manager(runtime, _Recorder())

    class _Record:
        segment_dir = str(outside)

    await manager._discard_watch_segments(_Record())
    assert (outside / "seg_00000.ts").exists(), "越界路径必须原样不动"
