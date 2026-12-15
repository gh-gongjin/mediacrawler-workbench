# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""只看不录的磁盘兜底（docs/10 §22）。

三种残留各有对应策略，缺一条就会在真机上留垃圾：

1. 播放器占着句柄 → ``clear_watch_dir`` 返回未删数量，收尾排延迟重试；
2. 进程被强杀 → 启动 ``load()`` 时清扫 ``live_segments`` 下的观看残留与无主目录；
3. 中途补录丢前段 → 环形缓冲长度可配（``watch_buffer_seconds``），
   并把升级瞬间缓冲里还剩的秒数记进 ``preroll_seconds``，页面不假装全录到。

清扫的红线：**录制会话的分片整目录保留**——合流失败时那是唯一素材。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from api.services import live_session as mod
from api.services.live_session import (
    CLEANUP_RETRY_DELAYS,
    PLAYLIST_WINDOW,
    SEGMENT_SECONDS,
    STATUS_COMPLETED,
    WATCH_BUFFER_MAX_SECONDS,
    WATCH_KEEP_SEGMENTS,
    LiveRecorder,
    LiveSessionManager,
    LiveSessionRecord,
    clear_watch_dir,
    sweep_orphan_segment_dirs,
    watch_keep_segments,
)


def _write_segments(root: Path, count: int = 3) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        (root / f"seg_{index:05d}.ts").write_bytes(b"ts")
    (root / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")


def _age(root: Path, seconds: float = 600.0) -> None:
    stamp = time.time() - seconds
    for path in [root, *root.iterdir()]:
        try:
            import os

            os.utime(path, (stamp, stamp))
        except OSError:
            continue


def test_clear_watch_dir_reports_locked_files(tmp_path, monkeypatch):
    """删不掉的目标文件必须被数出来，而不是静默当成已清干净。"""
    good = tmp_path / "seg_00000.ts"
    locked = tmp_path / "seg_00001.ts"
    good.write_bytes(b"ts")
    locked.write_bytes(b"ts")
    (tmp_path / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")

    real_unlink = Path.unlink

    def fake_unlink(self, *args, **kwargs):
        if self.name == locked.name:
            raise PermissionError("locked by player")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fake_unlink)

    assert clear_watch_dir(tmp_path) == 1
    assert locked.exists()
    assert not good.exists()
    assert not (tmp_path / "index.m3u8").exists()


def test_sweep_removes_watch_and_orphan_but_keeps_recording(tmp_path):
    """录制会话整目录保留；观看会话与无主目录才回收；太新的目录不动。"""
    root = tmp_path / "live_segments"
    root.mkdir()

    watch = root / "aaaa11112222"
    orphan = root / "bbbb11112222"
    recording = root / "cccc11112222"
    fresh = root / "dddd11112222"
    for item in (watch, orphan, recording, fresh):
        _write_segments(item)

    _age(watch)
    _age(orphan)
    _age(recording)

    removed, freed = sweep_orphan_segment_dirs(
        root, keep_sids={"cccc11112222"}, min_age_seconds=120.0
    )

    assert removed == 2
    assert freed > 0
    assert not watch.exists()
    assert not orphan.exists()
    assert recording.exists(), "录制会话的分片是合流失败时唯一素材，绝不能删"
    assert fresh.exists(), "刚建的目录可能是另一实例正在写的，不能当残留"


def test_sweep_leaves_dir_with_foreign_files(tmp_path):
    """目录里有别人的文件时只删自己的分片，目录本身留着，也不算回收成功。"""
    root = tmp_path / "live_segments"
    target = root / "eeee11112222"
    _write_segments(target)
    (target / "keep.bin").write_bytes(b"\x00")
    _age(target)

    removed, _ = sweep_orphan_segment_dirs(root, keep_sids=set(), min_age_seconds=0)

    assert removed == 0
    assert target.exists()
    assert not (target / "seg_00000.ts").exists()
    assert (target / "keep.bin").exists()


def test_watch_keep_segments_follows_setting_within_bounds():
    """缓冲按秒配置：换算成片、不低于播放列表窗口、不超过上限。"""
    assert watch_keep_segments({}) == WATCH_KEEP_SEGMENTS
    assert watch_keep_segments({"watch_buffer_seconds": 120}) == 120 // SEGMENT_SECONDS
    assert watch_keep_segments({"watch_buffer_seconds": 1}) == PLAYLIST_WINDOW + 1
    assert (
        watch_keep_segments({"watch_buffer_seconds": 9999})
        == WATCH_BUFFER_MAX_SECONDS // SEGMENT_SECONDS
    )
    # 非法值回落默认，不能让 TypeError 把观看会话带崩
    assert watch_keep_segments({"watch_buffer_seconds": "abc"}) == WATCH_KEEP_SEGMENTS


@pytest.mark.asyncio
async def test_cleanup_retry_finishes_after_handle_released(tmp_path, monkeypatch):
    """句柄释放后延迟重试必须把目录清掉，而不是永远留一份 30 MB 缓冲。"""
    monkeypatch.setattr(mod, "CLEANUP_RETRY_DELAYS", (0.01, 0.02, 0.03))

    runtime = tmp_path / "runtime"
    segment_dir = runtime / "live_segments" / "ffff11112222"
    _write_segments(segment_dir)

    locked = segment_dir / "seg_00000.ts"
    state = {"locked": True}
    real_unlink = Path.unlink

    def fake_unlink(self, *args, **kwargs):
        if self is locked and state["locked"]:
            raise PermissionError("locked by player")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fake_unlink)

    manager = LiveSessionManager(runtime_dir=runtime, data_dir=tmp_path / "data")
    manager._schedule_cleanup_retry(segment_dir, "ffff11112222")
    await asyncio.sleep(0.005)
    assert segment_dir.exists(), "第一轮还锁着，不能假装清完了"

    state["locked"] = False
    for _ in range(100):
        if not segment_dir.exists():
            break
        await asyncio.sleep(0.01)
    assert not segment_dir.exists()
    assert not manager._cleanup_retries


def test_preroll_seconds_counts_retained_buffer(tmp_path):
    """补录只从升级起算，但缓冲里剩下的秒数要如实记下来给页面标注。"""
    segment_dir = tmp_path / "seg"
    segment_dir.mkdir()
    for index in range(9):
        (segment_dir / f"seg_{index:05d}.ts").write_bytes(b"ts")

    manager = LiveSessionManager(runtime_dir=tmp_path, data_dir=tmp_path / "data")
    record = LiveSessionRecord(
        sid="x",
        room_key="r",
        room_id="r",
        platform="bilibili",
        segment_dir=str(segment_dir),
        started_at=time.time() - 600,
    )
    assert manager._preroll_seconds(record) == 9 * SEGMENT_SECONDS

    # 会话刚起几秒：缓冲不可能比实际时长更长
    record.started_at = time.time() - 3
    assert manager._preroll_seconds(record) <= 4.0


def test_cleanup_retry_delays_are_bounded():
    """重试必须有上限：无限重试会让任务表一直挂着，也掩盖真正的权限问题。"""
    assert CLEANUP_RETRY_DELAYS
    assert sum(CLEANUP_RETRY_DELAYS) <= 300


# ---------------------------------------------------------------------------
# 合并后是否保留分片（retain_after_merge 之前是死配置，从未被服务端读取）
# ---------------------------------------------------------------------------


class _Handle:
    terminated = False

    class _Stream:
        async def read(self) -> bytes:
            return b""

    stderr = _Stream()

    async def wait(self) -> None:
        return None

    def terminate(self) -> None:
        _Handle.terminated = True


class _Recorder(LiveRecorder):
    def __init__(self, merge_ok: bool = True):
        super().__init__(executable="ffmpeg")
        self.merge_ok = merge_ok
        self.merges: list[str] = []

    def executable(self) -> str:
        return "ffmpeg"

    async def spawn(self, argv, cwd):
        _write_segments(Path(cwd), 3)
        return _Handle()

    async def merge(self, segment_dir, output_path) -> bool:
        self.merges.append(str(segment_dir))
        if not self.merge_ok:
            return False
        output_path.write_bytes(b"fake-mp4")
        return True


class _Adapter:
    async def get_room_detail(self, room_id: str):
        from api.services.live_sites.base import LiveRoomDetail

        return LiveRoomDetail(platform="bilibili", room_id=room_id, status="live", title="测试")

    async def get_play_info(self, room_id: str, quality_id: str = ""):
        from api.services.live_sites.base import PROTOCOL_FLV, LiveLine, LivePlayInfo

        return LivePlayInfo(
            platform="bilibili",
            room_id=room_id,
            lines=[LiveLine(url="https://cdn.example/live.flv", protocol=PROTOCOL_FLV)],
        )


def _manager(tmp_path, recorder, **overrides):
    from api.services import live_settings

    settings = {
        **live_settings.DEFAULTS,
        "max_concurrency": 4,
        "queue_capacity": 20,
        "record_max_gb": 50,
    }
    settings.update(overrides)
    return LiveSessionManager(
        settings_getter=lambda: settings,
        adapter_getter=lambda platform: _Adapter() if platform == "bilibili" else None,
        recorder=recorder,
        runtime_dir=tmp_path,
        data_dir=tmp_path / "data",
    )


def _room(room_id: str) -> dict:
    return {"id": room_id, "platform": "bilibili", "room_id": room_id, "name": f"房间{room_id}"}


async def _drain(rounds: int = 24) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_merge_success_drops_segments_by_default(tmp_path):
    """合流成功即删分片：TS 是过程产物，留着就是整场录像的十几 GB。
    成品已经落在 data/live/records，分片没有任何保留价值。"""
    recorder = _Recorder(merge_ok=True)
    manager = _manager(tmp_path, recorder)

    session, _ = await manager.start(_room("a"), record=True)
    await _drain()
    record = manager.session(session["sid"])

    assert record.status == STATUS_COMPLETED
    assert record.merged_path and Path(record.merged_path).exists()
    for _ in range(100):
        if not Path(record.segment_dir).exists():
            break
        await asyncio.sleep(0.01)
    assert not Path(record.segment_dir).exists()


@pytest.mark.asyncio
async def test_merge_failure_keeps_segments(tmp_path):
    """合流失败时分片是唯一可救的素材：这时绝不能跟着「成功即删」一起清掉。"""
    recorder = _Recorder(merge_ok=False)
    manager = _manager(tmp_path, recorder)

    session, _ = await manager.start(_room("a"), record=True)
    await _drain()
    record = manager.session(session["sid"])

    assert record.status == STATUS_COMPLETED
    assert record.merged_path == ""
    assert Path(record.segment_dir).exists()
    assert len(list(Path(record.segment_dir).glob("seg_*.ts"))) == 3


def test_sweep_drops_merged_recording_but_keeps_failed(tmp_path):
    """启动清扫的保留规则：合并成功 = 冗余副本可删，合并失败 = 唯一素材必须留。"""
    manager = LiveSessionManager(runtime_dir=tmp_path, data_dir=tmp_path / "data")
    merged_dir = tmp_path / "live_segments" / "aaaa11112222"
    failed_dir = tmp_path / "live_segments" / "bbbb11112222"
    _write_segments(merged_dir)
    _write_segments(failed_dir)
    _age(merged_dir)
    _age(failed_dir)

    manager._sessions = {
        "aaaa11112222": LiveSessionRecord(
            sid="aaaa11112222",
            room_key="r1",
            room_id="r1",
            platform="bilibili",
            record=True,
            status=STATUS_COMPLETED,
            merged_path="data/live/records/aaaa11112222.mp4",
            segment_dir=str(merged_dir),
        ),
        "bbbb11112222": LiveSessionRecord(
            sid="bbbb11112222",
            room_key="r2",
            room_id="r2",
            platform="bilibili",
            record=True,
            status=STATUS_COMPLETED,
            merged_path="",
            segment_dir=str(failed_dir),
        ),
    }

    removed, _ = manager.sweep_orphans()

    assert removed == 1
    assert not merged_dir.exists()
    assert failed_dir.exists()


