# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""H.264 编码器探测与参数映射测试。

``ffmpeg -encoders`` 列出硬件编码器不代表本机能用（无显卡、核显被屏蔽、驱动版本
不够都会在初始化时报错），所以探测必须真编一帧；这里用替身验证回退顺序。
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

import media_downloader.ffmpeg as ffmpeg_module
from media_downloader.ffmpeg import (
    HARDWARE_ENCODERS,
    SOFTWARE_ENCODER,
    SOFTWARE_ENCODERS,
    encoder_args,
    ffmpeg_path,
    is_available,
    video_encoder,
)


@pytest.fixture(autouse=True)
def _clear_encoder_cache():
    video_encoder.cache_clear()
    yield
    video_encoder.cache_clear()


class _Result:
    def __init__(self, returncode: int) -> None:
        self.returncode = returncode


def _fake_run(ok_encoders: set[str], calls: list[str]):
    def run(cmd, **_kwargs):
        name = cmd[cmd.index("-c:v") + 1]
        calls.append(name)
        return _Result(0 if name in ok_encoders else 1)

    return run


def test_encoder_args_keep_quality_target():
    assert encoder_args("h264_nvenc")[:4] == ["-c:v", "h264_nvenc", "-preset", "p4"]
    assert "22" in encoder_args("h264_qsv")
    # 软件编码优先 libx264（crf 22 对齐质量目标）；仓库内置的 macOS ffmpeg 没编
    # libx264，只能退到 libopenh264，那个编码器没有 crf，只能给码率
    assert encoder_args("libx264") == [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
    ]
    assert encoder_args("libopenh264")[:2] == ["-c:v", "libopenh264"]
    assert SOFTWARE_ENCODER in SOFTWARE_ENCODERS


def test_encoder_args_unknown_falls_back_to_software():
    assert encoder_args("h264_unknown") == encoder_args(SOFTWARE_ENCODER)


def test_video_encoder_prefers_first_working_hardware(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(ffmpeg_module, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(ffmpeg_module.subprocess, "run", _fake_run({"h264_qsv"}, calls))

    assert video_encoder() == "h264_qsv"
    assert calls == list(HARDWARE_ENCODERS[:2])


def test_video_encoder_falls_back_when_hardware_fails(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(ffmpeg_module, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(ffmpeg_module.subprocess, "run", _fake_run(set(), calls))

    assert video_encoder() == SOFTWARE_ENCODER
    assert calls == list(HARDWARE_ENCODERS) + list(SOFTWARE_ENCODERS)


def test_video_encoder_without_ffmpeg_is_software(monkeypatch):
    monkeypatch.setattr(ffmpeg_module, "ffmpeg_path", lambda: None)
    assert video_encoder() == SOFTWARE_ENCODER


def test_video_encoder_survives_probe_error(monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("ffmpeg 不存在")

    monkeypatch.setattr(ffmpeg_module, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(ffmpeg_module.subprocess, "run", boom)

    assert video_encoder() == SOFTWARE_ENCODER


@pytest.mark.skipif(not is_available(), reason="本机未安装 ffmpeg")
def test_chosen_encoder_produces_h264(tmp_path):
    probe = shutil.which("ffprobe")
    if not probe:
        pytest.skip("本机未安装 ffprobe")

    encoder = video_encoder()
    output = tmp_path / "out.mp4"
    subprocess.run(
        [
            ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=s=320x240:d=1",
            *encoder_args(encoder), "-pix_fmt", "yuv420p", str(output),
        ],
        check=True,
        capture_output=True,
    )

    codec = subprocess.run(
        [probe, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(output)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert codec == "h264"
