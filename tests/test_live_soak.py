# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""长跑 + 并发验收的离线断言（docs/10 §31）。

这里不联网、不起 ffmpeg：把「测量口径」钉死，真机只负责提供数据。

覆盖的口径：
- 只认生产分片命名，且必须非空——否则「开始出流」会被算成 0 秒；
- 卡顿按分片到达间隔判，阈值 = 分片时长 × 3；
- 覆盖率按**墙钟**算，不拿 mp4 的 PTS 时长顶替（源时间戳跳变会虚高）；
- 报告落盘前必须过脱敏闸门，写进去 URL 就当场抛错。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "server") not in sys.path:
    sys.path.insert(0, str(ROOT / "server"))

from tool.soak import live_soak  # noqa: E402
from tool.probes.adapters import redact_report  # noqa: E402


def test_segment_indices_only_accepts_production_names():
    names = [
        "seg_00000.ts",
        "seg_00012.ts",
        "index.m3u8",
        "concat.txt",
        "seg_00003.ts.part",
        "seg_abc.ts",
        "final.mp4",
    ]
    # 外来文件一概不列：清理与回收都按这个形态逐个删，多列一个就会误删别人的文件
    assert live_soak.segment_indices(names) == [0, 12]


def test_ready_segments_skips_zero_byte_files(tmp_path):
    (tmp_path / "seg_00000.ts").write_bytes(b"")
    (tmp_path / "seg_00001.ts").write_bytes(b"x" * 32)
    (tmp_path / "seg_00002.ts").write_bytes(b"")
    (tmp_path / "seg_00003.ts").write_bytes(b"y" * 8)

    ready = live_soak.ready_segments(tmp_path)
    # ffmpeg 一启动就把第一片建出来：只按文件名记账会把起播算成 0 秒
    assert ready == [(1, 32), (3, 8)]


def test_arrival_gaps_ignore_the_startup_wait():
    arrivals = [(10.0, 0), (14.0, 1), (18.0, 2), (33.0, 3)]
    gaps = live_soak.arrival_gaps(arrivals, started_at=0.0)

    # 第一片之前的 10 秒是起播等待，不算卡顿
    assert [item["gap_sec"] for item in gaps] == [4.0, 4.0, 15.0]
    assert gaps[-1]["at_sec"] == 33.0


def test_arrival_gaps_survive_unsorted_input():
    arrivals = [(18.0, 2), (10.0, 0), (14.0, 1)]
    gaps = live_soak.arrival_gaps(arrivals, started_at=0.0)
    assert [item["index"] for item in gaps] == [1, 2]


def test_summarize_gaps_counts_only_real_stalls():
    gaps = [
        {"at_sec": 4.0, "index": 1, "gap_sec": 4.0},
        {"at_sec": 12.0, "index": 2, "gap_sec": 8.0},
        {"at_sec": 30.0, "index": 3, "gap_sec": 18.0},
    ]
    stats = live_soak.summarize_gaps(gaps, segment_seconds=4)

    assert stats["stall_threshold_sec"] == 12.0
    assert stats["stall_count"] == 1
    assert stats["max_gap_sec"] == 18.0
    # 超时的是「间隔减一个正常分片时长」，不是整段间隔
    assert stats["stall_total_sec"] == 14.0
    assert live_soak.summarize_gaps([])["gap_count"] == 0


def test_rate_curve_reports_per_interval_kbps():
    samples = [(0.0, 0), (10.0, 1_250_000), (20.0, 2_500_000)]
    curve = live_soak.rate_curve(samples)

    assert [item["t_sec"] for item in curve] == [10.0, 20.0]
    # 1.25 MB / 10 s = 1000 kbps
    assert [item["kbps"] for item in curve] == [1000.0, 1000.0]


def test_rate_curve_skips_zero_span_samples():
    assert live_soak.rate_curve([(5.0, 10), (5.0, 20), (8.0, 20)])[0]["kbps"] == 0.0


def test_parse_ffprobe_reads_the_fields_we_report():
    payload = {
        "format": {
            "duration": "600.12",
            "size": "90000000",
            "bit_rate": "1200000",
            "format_name": "mov,mp4,m4a",
        },
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    }
    parsed = live_soak.parse_ffprobe(json.dumps(payload))

    assert parsed["duration_sec"] == 600.12
    assert parsed["bit_rate_kbps"] == 1200
    assert (parsed["width"], parsed["height"]) == (1920, 1080)
    assert parsed["video_codec"] == "h264" and parsed["audio_codec"] == "aac"
    assert parsed["stream_count"] == 2


def test_parse_ffprobe_never_invents_numbers():
    assert live_soak.parse_ffprobe("") == {}
    assert live_soak.parse_ffprobe("not json") == {}
    assert live_soak.parse_ffprobe("[]") == {}
    # 缺字段就是 0，不拿文件大小冒充时长
    assert live_soak.parse_ffprobe('{"format": {}}')["duration_sec"] == 0.0


def test_judge_uses_wall_clock_coverage_not_pts_duration():
    # 真机实测：60 秒录出 68.9 秒的 mp4（PTS 跳变）。拿 duration 当覆盖率会盖掉掉流。
    assert live_soak.judge(59.0, 60, stalls=0, readable=True, status_ended=False) == "pass"
    # 覆盖率只有一半，成品时长再长也算不合格
    assert live_soak.judge(30.0, 60, stalls=0, readable=True, status_ended=False) == "fail"


def test_judge_branches():
    # 卡过一次就不是全程无瑕
    assert live_soak.judge(60.0, 60, stalls=1, readable=True, status_ended=False) == "degraded"
    # 录了 80%，能看但不完整
    assert live_soak.judge(48.0, 60, stalls=0, readable=True, status_ended=False) == "degraded"
    # 成品读不出来（concat 失败 / 空壳）就是失败，不看覆盖率
    assert live_soak.judge(60.0, 60, stalls=0, readable=False, status_ended=False) == "fail"
    # 平台侧关播是事实，不混进 FAIL
    assert live_soak.judge(12.0, 3600, stalls=0, readable=True, status_ended=True) == "ended"


def test_judge_treats_reconnect_as_degraded_not_pass():
    """断过又补回来：文件是完整的，但「全程无断」这句话说不出口。"""
    assert (
        live_soak.judge(60.0, 60, stalls=0, readable=True, status_ended=False, interruptions=1)
        == "degraded"
    )
    assert (
        live_soak.judge(60.0, 60, stalls=0, readable=True, status_ended=False, interruptions=0)
        == "pass"
    )


def test_sanitize_lines_redacts_urls_and_caps_output():
    lines = [
        "http://live.example.com/a.flv?sign=abc: Server returned 403 Forbidden",
        "",
        "   ",
        "frame= 100",
    ] + [f"line-{index}" for index in range(50)]
    cleaned = live_soak.sanitize_lines(lines)

    assert "example.com" not in " ".join(cleaned)
    assert cleaned[0].startswith("<redacted-url>")
    # 写死 12，不引用常量：拿 MAX_LOG_LINES 做断言等于自证，把常量改大照样绿
    assert len(cleaned) == 12


def test_report_refuses_to_land_when_a_url_leaks():
    result = live_soak.StreamResult(platform="bilibili", status="recorded")
    result.reason = "拉流失败 http://cdn.example.com/x.flv"
    with pytest.raises(ValueError):
        redact_report({"streams": [result.to_dict()]})

    result.reason = "拉流失败（已脱敏）"
    redact_report({"streams": [result.to_dict()]})


def test_room_ref_is_short_stable_and_not_reversible():
    first = live_soak.room_ref("bilibili", "21452505")
    assert first == live_soak.room_ref("bilibili", "21452505")
    assert len(first) == 8 and first.isalnum()
    # 同号不同平台不能撞成同一个引用
    assert first != live_soak.room_ref("douyu", "21452505")
    assert "21452505" not in first


def test_cdn_host_of_hides_everything_else():
    assert live_soak.cdn_host_of("https://d1--cn-gotcha04.bilivideo.com/live/1.flv?sign=x") == (
        "d1--cn-gotcha04.bilivideo.com"
    )
    assert live_soak.cdn_host_of("not a url") == ""


def test_stream_result_dict_keeps_the_measurement_fields():
    result = live_soak.StreamResult(platform="yy", planned_sec=600)
    result.coverage_sec = 598.0
    result.segments = 150
    result.first_data_sec = 4.2
    payload = result.to_dict()

    assert payload["planned_sec"] == 600 and payload["coverage_sec"] == 598.0
    assert payload["first_data_sec"] == 4.2 and payload["segments"] == 150
    # 「被看门狗踢了几次」必须进报告：那种一次分片都没来，gap 统计里看不到
    assert payload["stall_kills"] == 0
    # 线路健康度快照必须进报告，且只放哈希指纹，不放地址 / 签名
    assert payload["line_health"] == {}
    result.line_health = {"a1b2c3d4e5f6": {"failures": 2, "successes": 0}}
    assert result.to_dict()["line_health"]["a1b2c3d4e5f6"]["failures"] == 2
    # 候选池与实际选中的下标必须进报告，才能看出轮换有没有真的生效
    assert payload["discover_candidates"] == 0 and payload["room_candidate_index"] == -1
    result.discover_candidates, result.room_candidate_index = 3, 1
    assert result.to_dict()["discover_candidates"] == 3
    assert result.to_dict()["room_candidate_index"] == 1
    assert "url" not in json.dumps(payload).lower()


def test_soak_line_selection_uses_the_same_health_functions_as_production():
    """验收工具与生产必须调同一对纯函数，不能一个打分一个纯轮转。"""
    from api.services.live_session import choose_line_index, note_line_outcome

    assert live_soak.choose_line_index is choose_line_index
    assert live_soak.note_line_outcome is note_line_outcome
    # 主循环必须按本次长跑的分片时长算阈值，不能拿模块级默认值顶替
    source = (ROOT / "tool" / "soak" / "live_soak.py").read_text(encoding="utf-8")
    assert "stall_kill_sec = stall_timeout(segment_seconds)" in source
    assert "now - last_progress >= stall_kill_sec" in source


def _failure(kind: str, retryable: bool, refresh_lease: bool = False):
    from api.services.live_errors import FfmpegFailure  # 真实分类结果的最小替身

    return FfmpegFailure(kind=kind, retryable=retryable, refresh_lease=refresh_lease, evidence="")


def test_reconnect_summary_counts_kinds_and_never_contradicts_the_total():
    """原因按种类压成「kind×n」：不能写出「重连 1 次（a/a/a）」这种自相矛盾的话。"""
    assert live_soak.summarize_reconnect_kinds([]) == ""
    assert live_soak.summarize_reconnect_kinds(["network"]) == "network×1"
    assert (
        live_soak.summarize_reconnect_kinds(["network", "", "upstream_closed", "network"])
        == "network×2 upstream_closed×1"
    )


def test_retry_decision_keeps_the_three_sources_apart():
    """卡死 / 对端关流 / 日志可分类，三条来源各自可重连且原因不串。"""
    assert live_soak.retry_decision(True, True, _failure("network", True)) == (
        True,
        "stalled_no_data",
    ), "卡死优先记自己的原因，不被「房间还在播」覆盖"
    assert live_soak.retry_decision(False, True, None) == (True, "upstream_closed")
    assert live_soak.retry_decision(False, False, _failure("network", True)) == (True, "network")
    # 不可重连的失败就是不可重连：别把「签名过期」以外的死局也重试
    assert live_soak.retry_decision(False, False, _failure("fatal", False)) == (False, "")
    assert live_soak.retry_decision(False, False, None) == (False, "")


@pytest.mark.asyncio
async def test_room_recheck_only_counts_an_explicit_live_status():
    """只有明确 live 才算「对端关流」；查不到、抛错、没这个接口都当不知道。"""

    class _Detail:
        def __init__(self, status: str) -> None:
            self.status = status

    class _Site:
        def __init__(self, status=None, boom=False):
            self._status = status
            self._boom = boom

        async def get_room_detail(self, room_id):
            if self._boom:
                raise RuntimeError("状态接口抽风")
            return _Detail(self._status)

    assert await live_soak._room_still_live(_Site("live"), "1") is True
    assert await live_soak._room_still_live(_Site("offline"), "1") is False
    # unknown / replay 都不够判据：不猜「在播」，也不猜「下播」
    assert await live_soak._room_still_live(_Site("unknown"), "1") is False
    assert await live_soak._room_still_live(_Site("replay"), "1") is False
    assert await live_soak._room_still_live(_Site("live", boom=True), "1") is False
    assert await live_soak._room_still_live(object(), "1") is False


def test_soak_watchdog_timeout_comes_from_the_session_module():
    """验收工具的看门狗不能自己抄一份 60.0：必须与生产同一个推导函数。"""
    from api.services.live_session import stall_timeout

    assert live_soak.stall_timeout is stall_timeout
    assert live_soak.STALL_KILL_SEC == stall_timeout(live_soak.SEGMENT_SECONDS)
    # 命令行 --segment-seconds 改成 10 时，工具这次长跑的阈值也得是 150 s
    assert live_soak.stall_timeout(10) == 150.0


class _Play:
    def __init__(self, lines):
        self.lines = lines


class _Site:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls: list[str] = []

    async def get_play_info(self, room):
        self.calls.append(room)
        value = self.mapping[room]
        if isinstance(value, Exception):
            raise value
        return _Play(value)


def test_resolve_first_playable_rotates_past_dead_rooms():
    """首条下播 / 风控时试下一条；空线路不算能拉，不写空壳。"""
    site = _Site({"a": [], "b": RuntimeError("风控 403"), "c": [object()]})
    room, play, note = asyncio.run(
        live_soak.resolve_first_playable(site, ["a", "b", "c"], gap=0)
    )
    assert room == "c" and note == "" and len(play.lines) == 1
    assert site.calls == ["a", "b", "c"], "必须按发现顺序逐个真取线路"


def test_resolve_first_playable_caps_attempts_to_avoid_rate_limits():
    """2026-11-12 真机：候选连发会招来统一验证页，节流 + 上限必须都在。"""
    assert live_soak.DISCOVER_ROOM_GAP > 0
    assert 1 < live_soak.DISCOVER_MAX_ATTEMPTS < 5
    site = _Site({"a": [], "b": [], "c": [], "d": [object()]})
    room, play, note = asyncio.run(
        live_soak.resolve_first_playable(site, ["a", "b", "c", "d"], gap=0)
    )
    assert room == "" and "都没有在播线路" in note
    assert site.calls == ["a", "b", "c"], "超过上限就不该继续刷房间页"


def test_resolve_first_playable_distinguishes_no_room_from_resolve_failure():
    site = _Site({"a": [], "b": []})
    room, play, note = asyncio.run(
        live_soak.resolve_first_playable(site, ["a", "b"], gap=0)
    )
    assert room == "" and play is None and "都没有在播线路" in note

    broken = _Site({"a": RuntimeError("接口挂了")})
    room, play, note = asyncio.run(
        live_soak.resolve_first_playable(broken, ["a"], gap=0)
    )
    assert room == "" and "解析全失败" in note and "RuntimeError" in note

    room, play, note = asyncio.run(live_soak.resolve_first_playable(site, [], gap=0))
    assert room == "" and "没有给出候选" in note


class _NativeSite(_Site):
    def __init__(self, mapping):
        super().__init__(mapping)
        self.native_calls: list[str] = []

    async def get_native_play_info(self, room):
        self.native_calls.append(room)
        return _Play(self.mapping[room])


def test_credential_family_selects_native_and_never_silently_falls_back():
    """native 长录必须真走 WUP 凭据；不支持的平台要炸，不能偷偷录成默认凭据。"""
    site = _NativeSite({"a": [object()]})
    default = live_soak.play_info_call(site, "a")
    assert site.calls == [] and site.native_calls == []  # 只是拿到协程，还没执行
    asyncio.run(_await(default))
    assert site.calls == ["a"] and site.native_calls == []

    native = live_soak.play_info_call(site, "a", live_soak.CREDENTIAL_NATIVE)
    asyncio.run(_await(native))
    assert site.native_calls == ["a"] and site.calls == ["a"]

    with pytest.raises(RuntimeError):
        live_soak.play_info_call(_Site({"a": []}), "a", live_soak.CREDENTIAL_NATIVE)


async def _await(coroutine):
    return await coroutine


def test_credential_family_flows_into_resolve_and_report():
    site = _NativeSite({"a": [object()]})
    room, play, note = asyncio.run(
        live_soak.resolve_first_playable(
            site, ["a"], gap=0, credential_family=live_soak.CREDENTIAL_NATIVE
        )
    )
    assert room == "a" and note == "" and site.native_calls == ["a"]
    report = live_soak.StreamResult(
        platform="huya", credential_family=live_soak.CREDENTIAL_NATIVE
    ).to_dict()
    assert report["credential_family"] == "native"
    assert live_soak.StreamResult(platform="huya").to_dict()["credential_family"] == ""
