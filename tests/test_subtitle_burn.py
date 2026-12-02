# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""字幕烧录的纯逻辑测试：ASS 生成、双语合并、产物落点、命令拼装与重启收编。

不启动 ffmpeg：真实编码链路由 tmp/_burn_probe.py 的合成片实测覆盖。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from api.services import subtitle_burn
from api.services.subtitle_burn import (
    SubtitleBurnError,
    SubtitleBurnManager,
    build_ass,
    merge_tracks,
)


def test_ass_time_formats_centiseconds():
    assert subtitle_burn._ass_time(0) == "0:00:00.00"
    assert subtitle_burn._ass_time(3661.239) == "1:01:01.24"


def test_ass_text_escapes_controls_and_strips_tags():
    text = "你好\n{笑} a\\b <i>italic</i>"
    assert subtitle_burn._ass_text(text) == r"你好\N\{笑\} a\\b italic"


def test_build_ass_uses_full_resolution_and_two_line_scale():
    cues = [(0, 2, "你好"), (2.5, 4, "世界\nWorld")]
    single = build_ass(cues, 1920, 1080, two_lines=False)
    double = build_ass(cues, 1920, 1080, two_lines=True)

    assert "PlayResX: 1920" in single
    assert "PlayResY: 1080" in single
    assert "Default,Noto Sans SC,52," in single
    assert "Default,Noto Sans SC,40," in double
    assert "Dialogue: 0,0:00:00.00,0:00:02.00,Default" in single
    assert r"世界\NWorld" in single


def test_build_ass_keeps_short_cues_readable():
    ass = build_ass([(1, 1, "一")], 1280, 720)
    assert "Dialogue: 0,0:00:01.00,0:00:01.20," in ass


def test_merge_tracks_attaches_overlapping_secondary():
    primary = [(0, 2, "你好"), (2, 4, "世界")]
    secondary = [(0.3, 2.2, "Hello"), (2.4, 3.8, "World")]
    assert merge_tracks(primary, secondary) == [
        (0, 2, "你好\nHello"),
        (2, 4, "世界\nWorld"),
    ]


def test_merge_tracks_keeps_orphan_secondary_and_sorts():
    merged = merge_tracks([(10, 12, "无关")], [(0, 2, "Hello")])
    assert merged == [(0, 2, "Hello"), (10, 12, "无关")]


def test_merge_tracks_without_secondary_filters_blank_text():
    assert merge_tracks([(0, 1, "  "), (1, 2, "有")], []) == [(1, 2, "有")]


def test_collect_cues_reads_dual_tracks_and_merges(tmp_path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"")
    (tmp_path / "clip.zh.srt").write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n你好\n", encoding="utf-8"
    )
    (tmp_path / "clip.en.srt").write_text(
        "1\n00:00:00,100 --> 00:00:01,900\nHello\n", encoding="utf-8"
    )
    cues = SubtitleBurnManager()._collect_cues(source, ["zh", "en"])
    assert cues == [(0.0, 2.0, "你好\nHello")]


def test_output_path_and_langs_round_trip():
    source = Path("/tmp/media/clip.mp4")
    output = subtitle_burn.SubtitleBurnManager._output_path(source, ["zh", "en"])
    assert output.as_posix().endswith("/burn/clip.zh-en.mp4")
    assert SubtitleBurnManager._output_langs(source, output) == ["zh", "en"]
    assert SubtitleBurnManager._output_langs(source, Path("/tmp/media/clip.mp4")) == []
    assert (
        SubtitleBurnManager._output_langs(source, Path("/tmp/media/clip.bilingual.mp4"))
        == []
    )


def _command(monkeypatch, probe: dict) -> list[str]:
    monkeypatch.setattr(subtitle_burn, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle_burn, "video_encoder", lambda: "h264_nvenc")
    monkeypatch.setattr(
        subtitle_burn, "encoder_args", lambda name: ["-c:v", name, "-cq", "22"]
    )
    clone = SubtitleBurnManager.__new__(SubtitleBurnManager)
    return clone._command(Path("/tmp/clip.mp4"), Path("/tmp/out.mp4"), probe)


def test_command_keeps_frame_size_and_copies_aac(monkeypatch):
    cmd = _command(monkeypatch, {"audio_codec": "aac"})
    assert "-vf" in cmd
    assert cmd[cmd.index("-vf") + 1] == "ass=filename=subs.ass:fontsdir=."
    assert not any(item.startswith("scale=") for item in cmd)
    assert not any(item == "-s" for item in cmd)
    assert cmd[cmd.index("-c:a") + 1] == "copy"
    assert cmd[cmd.index("-map") + 1] == "0:v:0"
    assert cmd.index("-map", cmd.index("-map") + 1) > 0
    assert "-progress" in cmd and cmd[cmd.index("-progress") + 1] == "pipe:1"


def test_command_transcodes_unsupported_audio(monkeypatch):
    cmd = _command(monkeypatch, {"audio_codec": "opus"})
    start = cmd.index("-c:a")
    assert cmd[start + 1: start + 4] == ["aac", "-b:a", "192k"]


def test_command_matches_source_bitrate(monkeypatch):
    cmd = _command(monkeypatch, {"audio_codec": "aac", "video_bitrate": 2539527})
    assert cmd[cmd.index("-c:v") + 1] == "h264_nvenc"
    assert cmd[cmd.index("-b:v") + 1] == "2540k"
    assert cmd[cmd.index("-maxrate") + 1] == "4064k"
    assert cmd[cmd.index("-bufsize") + 1] == "5080k"
    assert "-cq" not in cmd


def test_target_video_bitrate_falls_back_to_container_minus_audio():
    assert subtitle_burn.target_video_bitrate({"video_bitrate": 2500000}) == 2500000
    assert (
        subtitle_burn.target_video_bitrate(
            {"format_bitrate": 2675361, "audio_bitrate": 127999}
        )
        == 2547362
    )
    assert subtitle_burn.target_video_bitrate({}) == 0


def test_rate_control_args_fall_back_for_unknown_encoder(monkeypatch):
    monkeypatch.setattr(
        subtitle_burn, "encoder_args", lambda name: ["-c:v", name, "-cq", "22"]
    )
    assert subtitle_burn.rate_control_args("libsvtav1", 2500000) == [
        "-c:v", "libsvtav1", "-cq", "22",
    ]


def test_list_outputs_only_reports_burn_files(monkeypatch, tmp_path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"")
    burn_dir = tmp_path / "burn"
    burn_dir.mkdir()
    (burn_dir / "clip.zh.mp4").write_bytes(b"a" * 10)
    (burn_dir / "clip.zh-en.mp4").write_bytes(b"b" * 20)
    (burn_dir / "other.mp4").write_bytes(b"c")
    (burn_dir / "clip.zh.srt").write_text("x", encoding="utf-8")

    manager = SubtitleBurnManager()
    monkeypatch.setattr(subtitle_burn, "DATA_DIR", tmp_path)
    monkeypatch.setattr(subtitle_burn.subtitle_manager, "resolve_video", lambda ref: source)

    outputs = manager.list_outputs("clip.mp4")
    assert {item.filename for item in outputs} == {"clip.zh.mp4", "clip.zh-en.mp4"}
    assert all(item.path in {"burn/clip.zh.mp4", "burn/clip.zh-en.mp4"} for item in outputs)


def test_start_rejects_missing_subtitle(monkeypatch, tmp_path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"")
    manager = SubtitleBurnManager()
    monkeypatch.setattr(subtitle_burn.subtitle_manager, "resolve_video", lambda ref: source)
    monkeypatch.setattr(subtitle_burn, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(manager, "_probe", lambda path: {"width": 1920, "height": 1080})

    with pytest.raises(SubtitleBurnError) as excinfo:
        asyncio.run(manager.start("clip.mp4", ["zh"]))
    assert excinfo.value.status_code == 404


def test_start_rejects_audio_only(monkeypatch, tmp_path):
    source = tmp_path / "voice.mp3"
    source.write_bytes(b"")
    manager = SubtitleBurnManager()
    monkeypatch.setattr(subtitle_burn.subtitle_manager, "resolve_video", lambda ref: source)
    monkeypatch.setattr(subtitle_burn, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(manager, "_probe", lambda path: {"duration": 12})

    with pytest.raises(SubtitleBurnError) as excinfo:
        asyncio.run(manager.start("voice.mp3", ["zh"]))
    assert excinfo.value.status_code == 400


def test_restart_sweeps_finished_and_interrupted(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "done.mp4").write_bytes(b"video")
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "sb_done",
                    "source_ref": "clip.mp4",
                    "status": "processing",
                    "langs": ["zh"],
                    "output_path": "done.mp4",
                    "created_at": "2026-01-01T00:00:00",
                },
                {
                    "id": "sb_lost",
                    "source_ref": "clip.mp4",
                    "status": "queued",
                    "langs": ["zh"],
                    "output_path": "missing.mp4",
                    "created_at": "2026-01-01T00:00:01",
                },
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(subtitle_burn, "TASKS_PATH", tasks_path)
    monkeypatch.setattr(subtitle_burn, "DATA_DIR", data_dir)

    manager = SubtitleBurnManager()
    assert manager.get_task("sb_done").status == "completed"
    assert manager.get_task("sb_done").output_bytes == 5
    assert manager.get_task("sb_lost").status == "failed"
    assert manager.get_task("sb_lost").error == subtitle_burn.RESTART_INTERRUPTED
