# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""N_m3u8DL-RE 流媒体下载封装单元测试。"""

from __future__ import annotations

from media_downloader import m3u8dl


def test_is_stream_manifest_url():
    assert m3u8dl.is_stream_manifest_url("https://cdn.example.com/live/index.m3u8?token=abc") is True
    assert m3u8dl.is_stream_manifest_url("https://cdn.example.com/dash/stream.mpd") is True
    assert m3u8dl.is_stream_manifest_url("https://cdn.example.com/video/clip.mp4") is False
    assert m3u8dl.is_stream_manifest_url("") is False


def test_build_m3u8dl_command(tmp_path):
    cmd = m3u8dl.build_m3u8dl_command(
        "https://cdn.example.com/index.m3u8",
        save_dir=tmp_path,
        save_name="episode_01",
        headers={"Referer": "https://example.com/", "User-Agent": "TestAgent"},
        proxy="http://127.0.0.1:7890",
        thread_count=12,
        ffmpeg_bin="ffmpeg",
        binary_path="/usr/local/bin/N_m3u8DL-RE",
    )
    assert cmd[0] == "/usr/local/bin/N_m3u8DL-RE"
    assert "https://cdn.example.com/index.m3u8" in cmd
    assert "--save-name" in cmd and "episode_01" in cmd
    assert "--custom-proxy" in cmd and "http://127.0.0.1:7890" in cmd
    assert "--ffmpeg-binary-path" in cmd and "ffmpeg" in cmd
    assert "Referer: https://example.com/" in cmd
    assert "User-Agent: TestAgent" in cmd


def test_parse_progress_line():
    parsed = m3u8dl.parse_progress_line("Vid 1920x1080 | 45.2% 12.5MB/s 00:00:15")
    assert parsed is not None
    assert abs(parsed["percent"] - 45.2) < 0.01
    assert parsed["speed_bps"] == 12.5 * 1_000_000

    assert m3u8dl.parse_progress_line("INFO: Parsing manifest...") is None


def test_m3u8dl_path_env_override(tmp_path, monkeypatch):
    m3u8dl.m3u8dl_path.cache_clear()
    fake_bin = tmp_path / ("N_m3u8DL-RE.exe" if m3u8dl.os.name == "nt" else "N_m3u8DL-RE")
    fake_bin.write_bytes(b"fake")
    monkeypatch.setenv("MW_M3U8DL_PATH", str(fake_bin))
    assert m3u8dl.m3u8dl_path() == str(fake_bin)
    m3u8dl.m3u8dl_path.cache_clear()
