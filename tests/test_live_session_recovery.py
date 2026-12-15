# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""会话恢复：线路游标 + 无数据看门狗 + 干净 EOF（docs/10 §32）。

真机三条证据驱动这里的断言：

1. **斗鱼 30 分钟长跑 16 分钟断流**，3 次重连都换到新的 edgesrv 节点仍失败；
   而多线路平台的备线从来没被用过——``line_at(0)`` 写死，第 0 条坏了只能
   原地重试同一条死线。
2. **微博 5 分钟卡 104 秒**、状态仍是 live：ffmpeg 进程活着但一个字节都没
   再写盘，它自己不退出，重连分支就永远不会跑。
3. **斗鱼 5 分 07 秒 rc=0 自行退出**，stderr 一个字没有，而同一时刻该房间
   410 万在线仍在播：干净 EOF 与「主播下播」在日志层面无法区分，只能回查
   房间状态；不区分就会把「还在播」记成「录完了」。

全程 fake adapter + fake recorder，**不联网、不起真实 ffmpeg**；
看门狗阈值由构造参数注入，不真等 60 秒。
"""

from __future__ import annotations

import asyncio

import pytest

from api.services.live_session import (
    PRODUCTIVE_RESET_SEGMENTS,
    REASON_STALLED,
    REASON_UPSTREAM_CLOSED,
    STATUS_LIVE,
    STATUS_WATCHED,
    LiveRecorder,
    LiveSessionManager,
    segment_progress,
)
from api.services.live_sites.base import (
    PROTOCOL_FLV,
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    STATUS_LIVE as ROOM_LIVE,
    STATUS_OFFLINE as ROOM_OFFLINE,
)


class _Handle:
    """ffmpeg 替身：``wait`` 挂在 gate 上，``terminate`` 才放行。"""

    def __init__(self, gate: asyncio.Event, stderr: bytes = b"") -> None:
        self.terminated = False
        self._gate = gate

        class _Stream:
            def __init__(self, data: bytes) -> None:
                self._data = data

            async def read(self) -> bytes:
                return self._data

        self.stderr = _Stream(stderr)

    async def wait(self) -> None:
        await self._gate.wait()

    def terminate(self) -> None:
        self.terminated = True
        self._gate.set()


class _Recorder(LiveRecorder):
    def __init__(
        self,
        stderr: bytes = b"",
        segments=None,
        extra_after=None,
        self_exit_after=None,
        self_exit_limit=None,
        stderr_rounds=None,
    ) -> None:
        super().__init__(executable="ffmpeg")
        self._stderr = stderr
        # 按轮次给不同 stderr：用来模拟「某条线刚连上就断、别的线安稳跑满」。
        # 不传时所有轮次都用 stderr，保持原有用例的行为。
        self._stderr_rounds = stderr_rounds
        # None = 一片都不写（模拟「连上了但没数据」）；默认每次 1 片
        self._segments = segments
        self._extra_after = extra_after
        # 自己退出的替身：真实 ffmpeg 干净 EOF 时就是 rc=0 自行退出，
        # 而不是等谁 terminate。不模拟这个，「干净 EOF」这条路根本走不到。
        self._self_exit_after = self_exit_after
        self._self_exit_limit = self_exit_limit
        self.handles: list[_Handle] = []
        self.argvs: list[list[str]] = []
        self._tasks: list[asyncio.Task] = []

    def executable(self) -> str:  # noqa: D102 - 测试替身
        return "ffmpeg"

    async def spawn(self, argv, cwd):
        self.argvs.append(list(argv))
        spec = self._segments
        if isinstance(spec, (list, tuple)):
            # 按轮次给片数：用来看「这一轮产出了多少」，而不是累计
            index = min(len(self.handles), len(spec) - 1)
            count = spec[index]
        else:
            count = 1 if spec is None else spec
        # 续号而不是每次从 0 写：生产按「最大序号 + 1」续号，替身从 0 重写会把
        # 上一轮的分片覆盖掉，序号差（重连预算清零的判据）就恒为 0。
        start = len(list(cwd.glob("seg_*.ts")))
        for index in range(start, start + count):
            (cwd / f"seg_{index:05d}.ts").write_bytes(b"ts" * 10)
        if self._extra_after is not None:
            async def _later() -> None:
                await asyncio.sleep(self._extra_after)
                existing = sorted(cwd.glob("seg_*.ts"))
                index = len(existing)
                (cwd / f"seg_{index:05d}.ts").write_bytes(b"ts" * 10)

            self._tasks.append(asyncio.get_running_loop().create_task(_later()))
        gate = asyncio.Event()
        stderr = self._stderr
        if self._stderr_rounds is not None:
            round_index = min(len(self.handles), len(self._stderr_rounds) - 1)
            stderr = self._stderr_rounds[round_index]
        handle = _Handle(gate, stderr)
        self.handles.append(handle)
        attempt = len(self.handles)
        if self._self_exit_after is not None and (
            self._self_exit_limit is None or attempt <= self._self_exit_limit
        ):
            async def _self_exit() -> None:
                await asyncio.sleep(self._self_exit_after)
                gate.set()

            self._tasks.append(asyncio.get_running_loop().create_task(_self_exit()))
        return handle

    async def merge(self, segment_dir, output_path):
        output_path.write_bytes(b"fake-mp4")
        return True


class _Adapter:
    """多线路适配器：每次解析都给同一组线路（URL 可辨识）。"""

    def __init__(self, lines: int = 2) -> None:
        self._lines = lines
        self.play_calls = 0

    async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
        return LiveRoomDetail(platform="douyu", room_id=room_id, status=ROOM_LIVE, title="测试房间")

    async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
        self.play_calls += 1
        return LivePlayInfo(
            platform="douyu",
            room_id=room_id,
            lines=[
                LiveLine(url=f"https://cdn{index}.example/live.flv?sig=secret", protocol=PROTOCOL_FLV)
                for index in range(self._lines)
            ],
        )


def _settings(**overrides):
    base = {
        "max_concurrency": 1,
        "queue_capacity": 20,
        "auto_record": True,
        "prefetch_enabled": False,
        "prefetch_max_mb": 96,
        "reconnect_max": 1,
        "record_max_gb": 50,
    }
    base.update(overrides)
    return base


def _manager(tmp_path, settings, recorder, adapter, **kwargs):
    return LiveSessionManager(
        settings_getter=lambda: settings,
        adapter_getter=lambda platform: adapter,
        recorder=recorder,
        runtime_dir=tmp_path,
        **kwargs,
    )


async def _drain(rounds: int = 40) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


async def _until(predicate, rounds: int = 400, delay: float = 0.005) -> bool:
    """轮询到条件成立为止（真的让出时间，替身的定时器才会走）。"""
    for _ in range(rounds):
        if predicate():
            return True
        await asyncio.sleep(delay)
    return bool(predicate())


def test_segment_progress_uses_index_and_size_not_file_count(tmp_path):
    """只看不录会边删边写：片数不变但序号在涨，必须算「有进展」。"""
    assert segment_progress(tmp_path) == (-1, 0)
    (tmp_path / "seg_00007.ts").write_bytes(b"x" * 5)
    assert segment_progress(tmp_path) == (7, 5)
    (tmp_path / "seg_00007.ts").write_bytes(b"x" * 9)
    assert segment_progress(tmp_path) == (7, 9)
    (tmp_path / "seg_00008.ts").write_bytes(b"x" * 2)
    assert segment_progress(tmp_path) == (8, 2)


@pytest.mark.asyncio
async def test_reconnect_advances_the_line_cursor(tmp_path):
    """第 0 条断流后，第二次起来必须换第 1 条，而不是原地重试同一条。"""
    recorder = _Recorder(stderr=b"[in#0] Error during demuxing: End of file\n")
    adapter = _Adapter(lines=2)
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, adapter)

    session, code = await manager.start({"id": "r1", "platform": "douyu", "room_id": "r1"}, record=True)
    assert code == ""
    # 第一轮的进程自己退出（gate 由 terminate 打开，这里手动模拟退出）
    await _drain()
    recorder.handles[0].terminate()
    await _drain(120)

    urls = [argv[argv.index("-i") + 1] for argv in recorder.argvs]
    assert len(urls) == 2, "断流一次应当重新起一次进程"
    assert "cdn0.example" in urls[0]
    assert "cdn1.example" in urls[1], "重连要换下一条线路"
    record = manager.session(session["sid"])
    assert record.reconnects == 1
    assert record.line_index == 1 and record.lines_total == 2


@pytest.mark.asyncio
async def test_signature_failure_keeps_the_current_line(tmp_path):
    """4xx 是凭据问题：重取签名就能好，不该把一条能用的线换掉。"""
    recorder = _Recorder(stderr=b"https://cdn0.example/live.flv: Server returned 403 Forbidden\n")
    adapter = _Adapter(lines=2)
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, adapter)

    session, _ = await manager.start({"id": "r7", "platform": "douyu", "room_id": "r7"}, record=True)
    await _drain()
    recorder.handles[0].terminate()
    await _drain(120)

    urls = [argv[argv.index("-i") + 1] for argv in recorder.argvs]
    assert len(urls) == 2
    assert "cdn0.example" in urls[1], "4xx 只在原线重取签名"
    assert manager.session(session["sid"]).reconnects == 1


@pytest.mark.asyncio
async def test_line_cursor_wraps_when_the_platform_returns_fewer_lines(tmp_path):
    """线路变少时游标回到 0：不能因为越界就把一场好录播判成「无线路」。"""
    recorder = _Recorder(stderr=b"[in#0] Error during demuxing: End of file\n")

    class _Shrinking(_Adapter):
        async def get_play_info(self, room_id, quality_id=""):
            self.play_calls += 1
            count = 3 if self.play_calls == 1 else 1
            return LivePlayInfo(
                platform="douyu",
                room_id=room_id,
                lines=[
                    LiveLine(url=f"https://cdn{index}.example/live.flv", protocol=PROTOCOL_FLV)
                    for index in range(count)
                ],
            )

    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, _Shrinking())
    session, _ = await manager.start({"id": "r2", "platform": "douyu", "room_id": "r2"}, record=True)
    await _drain()
    # 第一次解析给了 3 条，游标在 0；断流后重连会把它推到 1，而这次平台只给 1 条
    # （1 >= 1）——不回绕就会把一场好录播判成「无线路」。
    assert manager.session(session["sid"]).lines_total == 3
    recorder.handles[0].terminate()
    await _drain(120)

    urls = [argv[argv.index("-i") + 1] for argv in recorder.argvs]
    assert len(urls) == 2
    assert "cdn0.example" in urls[1], "只剩一条线路时游标必须回绕到 0 而不是判无线路"
    assert manager.session(session["sid"]).line_index == 0
    recorder.handles[1].terminate()
    await _drain(120)
    assert manager.session(session["sid"]).status in (STATUS_WATCHED, "completed")


@pytest.mark.asyncio
async def test_watchdog_terminates_a_silent_process_and_reports_stalled(tmp_path):
    """进程活着但一个字节都不写：看门狗踢它，最终原因是 stalled_no_data。"""
    recorder = _Recorder(segments=0)
    manager = _manager(
        tmp_path,
        _settings(reconnect_max=0),
        recorder,
        _Adapter(lines=1),
        stall_timeout=0.05,
        stall_poll=0.01,
    )
    session, _ = await manager.start({"id": "r3", "platform": "douyu", "room_id": "r3"}, record=True)
    for _ in range(60):
        await asyncio.sleep(0.01)
        if manager.session(session["sid"]).status != STATUS_LIVE:
            break
    record = manager.session(session["sid"])
    assert recorder.handles[0].terminated is True, "无数据的进程必须被看门狗踢掉"
    # record=True 的会话断流后仍出成品（已落的分片照常定稿），但原因必须是卡死
    assert record.status == "completed"
    assert record.reason == REASON_STALLED


@pytest.mark.asyncio
async def test_watchdog_lets_a_stalled_stream_reconnect_on_another_line(tmp_path):
    """卡死也算可重连：踢掉后按已有的重连回路换线重来。"""
    recorder = _Recorder(segments=0)
    manager = _manager(
        tmp_path,
        _settings(reconnect_max=1),
        recorder,
        _Adapter(lines=2),
        stall_timeout=0.05,
        stall_poll=0.01,
    )
    session, _ = await manager.start({"id": "r4", "platform": "douyu", "room_id": "r4"}, record=True)
    for _ in range(200):
        await asyncio.sleep(0.01)
        if len(recorder.handles) >= 2:
            break
    assert len(recorder.handles) == 2, "卡死后应当换线重起一次"
    urls = [argv[argv.index("-i") + 1] for argv in recorder.argvs]
    assert "cdn1.example" in urls[1]


@pytest.mark.asyncio
async def test_watchdog_does_not_kill_a_stream_that_keeps_writing(tmp_path):
    """还在出新分片就不许踢：看门狗看的是「有没有进展」，不是「跑了多久」。"""
    recorder = _Recorder(extra_after=0.1)
    manager = _manager(
        tmp_path,
        _settings(reconnect_max=0),
        recorder,
        _Adapter(lines=1),
        stall_timeout=0.4,
        stall_poll=0.02,
    )
    session, _ = await manager.start({"id": "r5", "platform": "douyu", "room_id": "r5"}, record=True)
    await asyncio.sleep(0.2)
    handle = recorder.handles[0]
    assert handle.terminated is False
    assert manager.session(session["sid"]).status == STATUS_LIVE
    handle.terminate()  # 收尾：别把任务挂在测试里
    await _drain(80)


@pytest.mark.asyncio
async def test_user_stop_is_not_reported_as_a_stall(tmp_path):
    """用户主动停止不能被看门狗改写成卡死。"""
    recorder = _Recorder(segments=0)
    manager = _manager(
        tmp_path,
        _settings(reconnect_max=0),
        recorder,
        _Adapter(lines=1),
        stall_timeout=0.2,
        stall_poll=0.01,
    )
    session, _ = await manager.start({"id": "r6", "platform": "douyu", "room_id": "r6"}, record=False)
    await _drain(20)
    manager.stop(session["sid"])
    await _drain(60)
    record = manager.session(session["sid"])
    assert record.status == STATUS_WATCHED
    assert record.reason != REASON_STALLED


# ---------------------------------------------------------------- 干净 EOF


@pytest.mark.asyncio
async def test_clean_eof_while_the_room_is_still_live_reconnects(tmp_path):
    """rc=0、stderr 一个字没有，但房间还在播：这是对端关流，必须重连。

    2026-11-11 斗鱼真机：5 分 07 秒 ffmpeg 自行退出，同一时刻该房间 410 万
    在线仍在播。原来的实现把这一态当「流结束了」，录制到此为止。
    """
    recorder = _Recorder(stderr=b"", self_exit_after=0.0, self_exit_limit=1)
    adapter = _Adapter(lines=2)
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, adapter)

    session, _ = await manager.start({"id": "r8", "platform": "douyu", "room_id": "r8"}, record=True)
    assert await _until(lambda: len(recorder.handles) >= 2), "干净 EOF 后必须重连"

    urls = [argv[argv.index("-i") + 1] for argv in recorder.argvs]
    assert "cdn0.example" in urls[0]
    assert "cdn1.example" in urls[1], "重连要换下一条线路"
    record = manager.session(session["sid"])
    assert record.reconnects == 1

    recorder.handles[-1].terminate()
    await _until(lambda: record.status not in (STATUS_LIVE, "reconnecting", "resolving"))
    assert record.status == "completed"
    assert record.reason == REASON_UPSTREAM_CLOSED


@pytest.mark.asyncio
async def test_clean_eof_after_the_host_left_finishes_without_reconnecting(tmp_path):
    """同样的 rc=0，房间真的下播了：不许重连，就是正常结束。"""
    recorder = _Recorder(stderr=b"", self_exit_after=0.0, self_exit_limit=1)

    class _Gone(_Adapter):
        async def get_room_detail(self, room_id):
            return LiveRoomDetail(platform="douyu", room_id=room_id, status=ROOM_OFFLINE)

    manager = _manager(tmp_path, _settings(reconnect_max=3), recorder, _Gone(lines=2))
    session, _ = await manager.start({"id": "r9", "platform": "douyu", "room_id": "r9"}, record=True)
    await _until(lambda: manager.session(session["sid"]).status in ("completed", "watched"))

    assert len(recorder.handles) == 1, "主播真下播了就不能再重连"
    record = manager.session(session["sid"])
    assert record.status == "completed"
    assert record.reason == ""


@pytest.mark.asyncio
async def test_clean_eof_with_an_unreadable_room_status_does_not_reconnect(tmp_path):
    """回查状态失败 = 不知道：不重连（重连预算有限，不能被一次接口抽风刷光）。"""
    recorder = _Recorder(stderr=b"", self_exit_after=0.0, self_exit_limit=1)

    class _Flaky(_Adapter):
        """第一次（解析线路时）正常，第二次（回查时）抽风。"""

        def __init__(self, lines: int = 2) -> None:
            super().__init__(lines)
            self.detail_calls = 0

        async def get_room_detail(self, room_id):
            self.detail_calls += 1
            if self.detail_calls == 1:
                return await super().get_room_detail(room_id)
            raise RuntimeError("状态接口抽风")

    adapter = _Flaky(lines=2)
    manager = _manager(tmp_path, _settings(reconnect_max=3), recorder, adapter)
    session, _ = await manager.start({"id": "r10", "platform": "douyu", "room_id": "r10"}, record=True)
    await _until(lambda: manager.session(session["sid"]).status in ("completed", "watched"))

    assert len(recorder.handles) == 1
    assert manager.session(session["sid"]).reason == ""


@pytest.mark.asyncio
async def test_a_productive_stretch_resets_the_reconnect_budget(tmp_path):
    """跑满一段再断的，不算「连续失败」：预算从 0 数起。

    `reconnect_max=1` 也能撑过两次「跑了 60 秒才被掐」的断流——否则一小时的
    长会话会被三四次正常断流耗光重连资格，后面再也接不上。
    """
    recorder = _Recorder(
        stderr=b"",
        segments=PRODUCTIVE_RESET_SEGMENTS,
        self_exit_after=0.0,
        self_exit_limit=2,
    )
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, _Adapter(lines=2))
    session, _ = await manager.start({"id": "r11", "platform": "douyu", "room_id": "r11"}, record=True)
    assert await _until(lambda: len(recorder.handles) >= 3), "跑满一段后预算应当清零"
    # 第 3 轮不再自退，停在这里；断言恰好 3 轮（第 4 轮不该出现）
    await _drain(60)
    assert len(recorder.handles) == 3

    # 收尾用「用户停止」而不是直接 terminate：后者会被当成又一次断流，
    # 反而多算一次重连，把要断言的计数搅乱。
    manager.stop(session["sid"])
    recorder.handles[-1].terminate()
    await _until(lambda: manager.session(session["sid"]).status in ("completed", "watched", "canceled"))
    # 总次数与预算必须分开：跑过 2 次重连，页面显示 2；预算计数器只在连续失败时涨
    record = manager.session(session["sid"])
    assert record.reconnects == 2, "重连总次数不能被预算清零抹掉"
    assert record.reconnect_streak <= 1


@pytest.mark.asyncio
async def test_quick_eofs_do_not_reset_the_reconnect_budget(tmp_path):
    """一轮只落 4 秒就断的，不许清零预算——否则「每 4 秒断一次」会无限重连。"""
    recorder = _Recorder(
        stderr=b"",
        segments=1,
        self_exit_after=0.0,
        self_exit_limit=5,
    )
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, _Adapter(lines=2))
    session, _ = await manager.start({"id": "r12", "platform": "douyu", "room_id": "r12"}, record=True)
    await _until(lambda: manager.session(session["sid"]).status in ("completed", "watched"))
    await _drain(80)

    assert len(recorder.handles) == 2, "预算 1 就只能重连 1 次"
    record = manager.session(session["sid"])
    assert record.status == "completed"
    assert record.reason == REASON_UPSTREAM_CLOSED


@pytest.mark.asyncio
async def test_a_short_attempt_does_not_borrow_the_previous_attempts_progress(tmp_path):
    """「这一轮产出了多少」不能用累计最大序号：上一轮跑满会把这一轮的短跑也算成满。

    第一轮落 15 片（跑满、预算清零），第二轮只落 1 片就被掐——累计序号已经很大，
    但那不是第二轮的产出，预算必须照扣。
    """
    recorder = _Recorder(
        stderr=b"",
        segments=[PRODUCTIVE_RESET_SEGMENTS, 1],
        self_exit_after=0.0,
        self_exit_limit=9,
    )
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, _Adapter(lines=2))
    session, _ = await manager.start({"id": "r13", "platform": "douyu", "room_id": "r13"}, record=True)
    await _until(lambda: manager.session(session["sid"]).status in ("completed", "watched"))
    await _drain(80)

    assert len(recorder.handles) == 2, "第二轮只落 1 片，不该再拿到预算"
    assert manager.session(session["sid"]).reason == REASON_UPSTREAM_CLOSED


def test_stall_timeout_scales_with_the_segment_length():
    """§32.8 老欠账：看门狗 60 s 曾是写死的，改分片时长就会误杀或迟钝。

    阈值必须由 SEGMENT_SECONDS 推导，且生产常量与推导函数同源。
    """
    from api.services.live_session import (
        SEGMENT_SECONDS,
        STALL_SEGMENTS,
        STALL_TIMEOUT,
        stall_timeout,
    )

    assert STALL_TIMEOUT == stall_timeout(SEGMENT_SECONDS) == 60.0
    # 分片改成 2 s / 10 s 时，看门狗自动变成 30 s / 150 s，不用手抄另一处常量
    assert stall_timeout(2) == 2 * STALL_SEGMENTS
    assert stall_timeout(10) == 10 * STALL_SEGMENTS
    assert stall_timeout(2) < stall_timeout(10)
    with pytest.raises(ValueError):
        stall_timeout(0)
    with pytest.raises(ValueError):
        stall_timeout(-1)


@pytest.mark.asyncio
async def test_line_health_skips_a_line_that_keeps_failing(tmp_path):
    """真机语义：3 条线里 cdn1 刚连上就断，其余都安稳跑满，选线别再轮到它。

    纯 ``(i+1) % 3`` 的第 4 次重连会去 cdn1；按连续失败打分应跳到 cdn2。
    """
    from api.services.live_session import PRODUCTIVE_RESET_SEGMENTS

    err = b"[in#0] Error during demuxing: End of file\n"
    full = PRODUCTIVE_RESET_SEGMENTS
    recorder = _Recorder(
        stderr_rounds=[b"", err, b"", b"", b"", err],
        segments=[full, 0, full, full, full, 0],
    )
    adapter = _Adapter(lines=3)
    manager = _manager(tmp_path, _settings(reconnect_max=6), recorder, adapter)
    session, _ = await manager.start({"id": "r20", "platform": "douyu", "room_id": "r20"}, record=True)

    for round_index in range(5):
        await _until(lambda i=round_index: len(recorder.handles) > i)
        recorder.handles[round_index].terminate()
        await _drain(30)
    await _until(lambda: len(recorder.handles) > 5)
    manager.stop(session["sid"])
    recorder.handles[5].terminate()
    await _drain(80)

    urls = [argv[argv.index("-i") + 1] for argv in recorder.argvs]
    assert len(urls) >= 5
    assert "cdn0.example" in urls[0]
    assert "cdn1.example" in urls[1], "第一轮坏线断在 cdn1 上"
    # 不写死完整序列：打分规则（successes 优先）调整后中间几轮会变，
    # 但「唯一那条刚连上就断的线不许被反复轮到」这条语义不能变。
    assert sum("cdn1.example" in url for url in urls) == 1
    assert sum("cdn2.example" in url for url in urls) >= 1, "备线必须真的被用过"


@pytest.mark.asyncio
async def test_signature_failure_does_not_poison_the_line_health(tmp_path):
    """4xx 是凭据问题：既不换线，也不能给这条线记一次「线路坏了」。"""
    recorder = _Recorder(stderr=b"https://cdn0.example/live.flv: Server returned 403 Forbidden\n")
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, _Adapter(lines=2))
    session, _ = await manager.start({"id": "r21", "platform": "douyu", "room_id": "r21"}, record=True)
    await _drain()
    recorder.handles[0].terminate()
    await _drain(120)

    urls = [argv[argv.index("-i") + 1] for argv in recorder.argvs]
    assert len(urls) == 2 and "cdn0.example" in urls[1]
    assert manager._line_health.get(session["sid"], {}) == {}, "签名失败不该污染线路统计"


@pytest.mark.asyncio
async def test_a_productive_stretch_clears_the_line_failure_count(tmp_path):
    """安稳跑满一段再被掐，线路是好的：不能把它累计到熔断。"""
    from api.services.live_session import PRODUCTIVE_RESET_SEGMENTS, line_fingerprint

    recorder = _Recorder(stderr=b"", segments=PRODUCTIVE_RESET_SEGMENTS)
    adapter = _Adapter(lines=2)
    manager = _manager(tmp_path, _settings(reconnect_max=1), recorder, adapter)
    session, _ = await manager.start({"id": "r22", "platform": "douyu", "room_id": "r22"}, record=True)
    await _drain()
    recorder.handles[0].terminate()
    await _drain(120)

    fp = line_fingerprint(LiveLine(url="https://cdn0.example/live.flv", protocol=PROTOCOL_FLV))
    health = manager._line_health.get(session["sid"], {}).get(fp)
    assert health is not None and health.failures == 0 and health.successes == 1
