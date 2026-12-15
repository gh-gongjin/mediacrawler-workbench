# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""并发配额与录制状态机（docs/10 §2.4 / §7 / §10 test_live_concurrency）。

四条语义必须全过：

1. 调大配额**立即派发**排队的会话；
2. 调小配额**不打断在跑**、标 over_quota、期间不派新，等在跑的自然结束后收敛；
3. 同一房间多客户端只占 1 槽；
4. ``resolving`` 起就占槽，终态才释放。

外加：重启收编不假装还在录、完成后分片数与入库记录真实。
全程 fake adapter + fake recorder，**不联网、不起真实 ffmpeg**。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from api.services.live_session import (
    REASON_ALREADY_RUNNING,
    REASON_PLATFORM_NOT_IMPLEMENTED,
    REASON_RESTART,
    STATUS_CANCELED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_LIVE,
    STATUS_QUEUED,
    LiveRecorder,
    LiveSessionManager,
    assert_copy_only,
    build_segment_argv,
)
from api.services.live_sites.base import (
    PROTOCOL_FLV,
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    STATUS_LIVE as ROOM_LIVE,
)


class _Handle:
    def __init__(self, gate=None, stderr: bytes = b""):
        self.terminated = False
        self._gate = gate

        class _Stream:
            def __init__(self, data: bytes):
                self._data = data

            async def read(self) -> bytes:
                return self._data

        self.stderr = _Stream(stderr)

    async def wait(self) -> None:
        if self._gate is not None:
            await self._gate.wait()

    def terminate(self) -> None:
        self.terminated = True
        if self._gate is not None:
            self._gate.set()


class _Recorder(LiveRecorder):
    """记录 argv / 合并调用，按需生成假分片。

    ``gate`` 为 True 时**每次 spawn 都新建一个 Event**：否则一个 handle 被 terminate
    会把后面所有会话的 gate 一起打开，测试就看不出「排队会话没被打断」这件事。
    """

    def __init__(self, gate=None, segments: int = 2, stderr: bytes = b"", fresh_gate: bool = False):
        super().__init__(executable="ffmpeg")
        self._gate = gate
        self._segments = segments
        self._stderr = stderr
        self._fresh_gate = fresh_gate
        self.handles: list[_Handle] = []
        self.argvs: list[list[str]] = []
        self.merges: list[tuple[str, str]] = []

    def executable(self) -> str:  # noqa: D102 - 测试替身
        return "ffmpeg"

    async def spawn(self, argv, cwd):
        self.argvs.append(list(argv))
        for index in range(self._segments):
            (cwd / f"seg_{index:05d}.ts").write_bytes(b"ts" * 10)
        gate = asyncio.Event() if self._fresh_gate else self._gate
        handle = _Handle(gate, self._stderr)
        self.handles.append(handle)
        return handle

    async def merge(self, segment_dir, output_path):
        self.merges.append((str(segment_dir), str(output_path)))
        output_path.write_bytes(b"fake-mp4")
        return True


class _Adapter:
    def __init__(self, protocol: str = PROTOCOL_FLV):
        self.protocol = protocol
        # 记录适配器实际收到的房间号：内部 id 混进这里就是真实事故
        self.seen_room_ids: list[str] = []

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        self.seen_room_ids.append(room_id)
        return LiveRoomDetail(
            platform="bilibili",
            room_id=room_id,
            status=ROOM_LIVE,
            title="测试房间",
            anchor_id="42",
            anchor_name="主播",
        )

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        self.seen_room_ids.append(room_id)
        return LivePlayInfo(
            platform="bilibili",
            room_id=room_id,
            lines=[
                LiveLine(
                    url="https://cdn.example/live.flv?sign=secret",
                    protocol=self.protocol,
                    headers={"Referer": "https://live.bilibili.com/"},
                )
            ],
            applied_quality_id="250",
            quality_unconfirmed=True,
        )


def _settings(**overrides):
    base = {
        "max_concurrency": 1,
        "queue_capacity": 20,
        "auto_record": True,
        "prefetch_enabled": False,
        "prefetch_max_mb": 96,
        "reconnect_max": 0,
        "record_max_gb": 50,
    }
    base.update(overrides)
    return base


def _room(room_id: str) -> dict:
    return {"id": room_id, "platform": "bilibili", "room_id": room_id, "name": f"房间{room_id}"}


def _manager(tmp_path, settings, recorder, adapter="bilibili"):
    return LiveSessionManager(
        settings_getter=lambda: settings,
        adapter_getter=lambda platform: _Adapter() if platform == adapter else None,
        recorder=recorder,
        runtime_dir=tmp_path,
    )


async def _drain(rounds: int = 12) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_quota_queues_second_and_dispatches_after_finish(tmp_path):
    settings = _settings(max_concurrency=1)
    recorder = _Recorder(gate=asyncio.Event(), fresh_gate=True)
    manager = _manager(tmp_path, settings, recorder)

    first, code = await manager.start(_room("a"), record=True)
    await _drain()
    assert code == "" and first["status"] in ("resolving", "starting", "live")

    second, code2 = await manager.start(_room("b"))
    await _drain()
    assert code2 == ""
    assert second["status"] == STATUS_QUEUED
    counts = manager.counts()
    assert counts["running"] == 1 and counts["queued"] == 1

    manager.stop(first["sid"])
    await _drain(24)
    assert recorder.handles[0].terminated is True
    # 主动停止时已落的分片要照常定稿入库，不能丢成果
    assert manager.session(first["sid"]).status == STATUS_COMPLETED
    assert recorder.merges, "停止录制也必须把已有分片 concat 成成品"
    assert manager.counts() == {
        "running": 1,
        "recording": 0,
        "watching": 1,
        "queued": 0,
        "effective_limit": 1,
        "over_quota": False,
    }
    assert manager.session(second["sid"]).status in ("resolving", "starting", "live")


@pytest.mark.asyncio
async def test_stop_without_any_segment_cancels_and_skips_merge(tmp_path):
    """一段都没录到就停止：标 canceled，不产空 mp4、不写空素材。"""
    recorder = _Recorder(gate=asyncio.Event(), segments=0)
    manager = _manager(tmp_path, _settings(max_concurrency=1), recorder)

    session, _ = await manager.start(_room("a"), record=True)
    await _drain()
    manager.stop(session["sid"])
    await _drain(24)

    assert manager.session(session["sid"]).status == STATUS_CANCELED
    assert recorder.merges == []


@pytest.mark.asyncio
async def test_increase_quota_dispatches_immediately(tmp_path):
    settings = _settings(max_concurrency=1)
    gate = asyncio.Event()
    recorder = _Recorder(gate=gate)
    manager = _manager(tmp_path, settings, recorder)

    await manager.start(_room("a"))
    second, _ = await manager.start(_room("b"))
    await _drain()
    assert manager.session(second["sid"]).status == STATUS_QUEUED

    settings["max_concurrency"] = 3
    manager.apply_settings(settings)
    await _drain()
    assert manager.session(second["sid"]).status in ("resolving", "starting", "live")
    assert manager.counts()["running"] == 2


@pytest.mark.asyncio
async def test_decrease_quota_never_kills_running_sessions(tmp_path):
    settings = _settings(max_concurrency=4)
    gate = asyncio.Event()
    recorder = _Recorder(gate=gate)
    manager = _manager(tmp_path, settings, recorder)

    one, _ = await manager.start(_room("a"))
    two, _ = await manager.start(_room("b"))
    await _drain()
    assert manager.counts()["running"] == 2

    settings["max_concurrency"] = 1
    manager.apply_settings(settings)
    await _drain()

    assert all(handle.terminated is False for handle in recorder.handles)
    assert manager.counts()["over_quota"] is True
    assert manager.session(one["sid"]).status in ("resolving", "starting", "live")
    assert manager.session(two["sid"]).status in ("resolving", "starting", "live")


@pytest.mark.asyncio
async def test_same_room_is_idempotent_and_takes_one_slot(tmp_path):
    settings = _settings(max_concurrency=4)
    recorder = _Recorder(gate=asyncio.Event())
    manager = _manager(tmp_path, settings, recorder)

    first, _ = await manager.start(_room("a"))
    again, code = await manager.start(_room("a"))
    await _drain()
    assert code == REASON_ALREADY_RUNNING
    assert again["sid"] == first["sid"]
    assert manager.counts()["running"] == 1
    assert len(recorder.argvs) == 1


def test_empty_merge_output_is_not_treated_as_usable(tmp_path):
    """concat 失败时 ffmpeg 会留一个 8 字节空 mp4，不能被当成成品。"""
    from api.services.live_session import MIN_MEDIA_BYTES, is_usable_media

    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"\x00" * 8)
    assert is_usable_media(empty) is False
    assert is_usable_media(tmp_path / "missing.mp4") is False

    real = tmp_path / "real.mp4"
    real.write_bytes(b"\x00" * MIN_MEDIA_BYTES)
    assert is_usable_media(real) is True


@pytest.mark.asyncio
async def test_adapter_receives_platform_room_id_not_internal_key(tmp_path):
    """内部房间主键与平台房间号是两件事，混用会让平台接口返回错误。

    真实踩过：``live_state`` 的 ``id`` 是 uuid，被当成平台房间号发给
    B站 ``Room/get_info``，平台回 ``-400``，会话 0.3 秒就 ``api_changed`` 失败。
    """
    adapter = _Adapter()
    manager = LiveSessionManager(
        settings_getter=lambda: _settings(max_concurrency=4),
        adapter_getter=lambda platform: adapter,
        recorder=_Recorder(gate=asyncio.Event()),
        runtime_dir=tmp_path,
    )
    session, code = await manager.start(
        {
            "id": "internalkey01",
            "platform": "bilibili",
            "room_id": "23121424",
            "name": "房间",
        }
    )
    await _drain()
    assert code == ""
    assert session["room_key"] == "internalkey01"
    assert session["room_id"] == "23121424"
    assert adapter.seen_room_ids, "适配器必须被调用"
    assert all(item == "23121424" for item in adapter.seen_room_ids), adapter.seen_room_ids


@pytest.mark.asyncio
async def test_unimplemented_platform_is_rejected(tmp_path):
    manager = _manager(tmp_path, _settings(), _Recorder())
    _, code = await manager.start({"id": "x", "platform": "huya", "room_id": "1"})
    assert code == REASON_PLATFORM_NOT_IMPLEMENTED
    assert manager.sessions() == []


def test_restart_adoption_marks_failed_instead_of_pretending_live(tmp_path):
    payload = {
        "sessions": [
            {
                "sid": "old1",
                "room_id": "a",
                "platform": "bilibili",
                "status": STATUS_LIVE,
                "started_at": 100.0,
                "created_at": 99.0,
            }
        ]
    }
    (tmp_path / "live_sessions.json").write_text(json.dumps(payload), encoding="utf-8")
    manager = _manager(tmp_path, _settings(), _Recorder())
    manager.load()
    record = manager.session("old1")
    assert record.status == STATUS_FAILED
    assert record.reason == REASON_RESTART
    assert manager.counts()["running"] == 0


@pytest.mark.asyncio
async def test_completed_session_merges_and_records(tmp_path):
    settings = _settings(max_concurrency=2)
    recorder = _Recorder(gate=None, segments=3)
    manager = _manager(tmp_path, settings, recorder)

    session, code = await manager.start(_room("a"), record=True)
    await _drain(24)
    record = manager.session(session["sid"])
    assert code == "" and record.status == STATUS_COMPLETED
    assert record.segments == 3 and record.bytes > 0
    assert recorder.merges and record.merged_path.endswith(".mp4")
    records = json.loads((tmp_path / "live_recordings.json").read_text(encoding="utf-8"))
    assert records[0]["session_id"] == record.sid
    assert records[0]["anchor_name"] == "主播" and records[0]["applied_quality_id"] == "250"


@pytest.mark.asyncio
async def test_stop_before_start_cancels_queued_session(tmp_path):
    settings = _settings(max_concurrency=1)
    recorder = _Recorder(gate=asyncio.Event())
    manager = _manager(tmp_path, settings, recorder)
    await manager.start(_room("a"))
    queued, _ = await manager.start(_room("b"))
    await _drain()
    assert manager.stop(queued["sid"]) is True
    assert manager.session(queued["sid"]).status == STATUS_CANCELED


def test_segment_argv_is_copy_only_and_header_safe():
    line = LiveLine(
        url="https://cdn.example/a.flv?sign=1",
        protocol=PROTOCOL_FLV,
        headers={"Referer": "https://x/", "X-Evil": "a\r\nInjected: 1"},
    )
    argv = build_segment_argv("ffmpeg", line, __import__("pathlib").Path("seg"))
    assert "-c" in argv and "copy" in argv
    assert "-c:v" not in argv and "-crf" not in argv and "-preset" not in argv
    header_index = argv.index("-headers") + 1
    assert "\r\nInjected" not in argv[header_index]
    assert argv[header_index].endswith("\r\n")
    with pytest.raises(ValueError):
        assert_copy_only(["ffmpeg", "-c:v", "libx264"])
