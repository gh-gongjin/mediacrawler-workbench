# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 平台字幕轨下载：语言族选择、VTT→SRT 与客户端参数。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from yt_dlp.utils import DownloadError

import config
from api.schemas import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
from api.services import run_history
from api.services.crawler_manager import CrawlerManager
from media_platform.youtube import client as client_mod
from media_platform.youtube import subtitles as sub_mod

_VTT = """WEBVTT
Kind: captions
Language: zh-Hans

00:00:01.000 --> 00:00:03.500 align:start position:0%
你好
世界

00:00:04.000 --> 00:00:05.250
<b>第二句</b>
"""


def test_parse_families_keeps_supported_and_dedupes():
    assert sub_mod.parse_families("zh,en,zh,fr") == ["zh", "en"]
    assert sub_mod.parse_families(" ZH ， JA ") == ["zh", "ja"]
    assert sub_mod.parse_families("") == []


def test_subtitle_opts_uses_family_regex():
    opts = sub_mod.subtitle_opts("zh,en")
    assert opts["writesubtitles"] is True
    assert opts["writeautomaticsub"] is True
    assert opts["subtitlesformat"] == "vtt"
    assert opts["subtitleslangs"] == ["zh.*", "en.*"]
    assert sub_mod.subtitle_opts("") == {}


def test_pick_subtitle_codes_prefers_exact_known_codes():
    info = {
        "subtitles": {},
        "automatic_captions": {
            "zh-Hans": [{"url": "a"}],
            "zh-Hans-ar": [{"url": "b"}],
            "zh-Hant": [{"url": "c"}],
            "en": [{"url": "d"}],
            "en-US": [{"url": "e"}],
        },
    }
    assert sub_mod.pick_subtitle_codes(info, ["zh", "en"]) == {
        "zh": "zh-Hans",
        "en": "en",
    }


def test_pick_subtitle_codes_ignores_translated_variants():
    info = {"automatic_captions": {"zh-Hans-ar": [{"url": "x"}]}}
    assert sub_mod.pick_subtitle_codes(info, ["zh"]) == {}


def test_vtt_to_srt_converts_timestamps_and_strips_tags():
    srt = sub_mod.vtt_to_srt(_VTT)
    assert "1\n00:00:01,000 --> 00:00:03,500\n你好\n世界" in srt
    assert "2\n00:00:04,000 --> 00:00:05,250\n第二句" in srt
    assert "<b>" not in srt
    assert "WEBVTT" not in srt


def test_vtt_to_srt_drops_duplicate_rolling_cues():
    vtt = """WEBVTT

00:00:01.000 --> 00:00:02.000
同一句

00:00:02.000 --> 00:00:03.000
同一句
"""
    srt = sub_mod.vtt_to_srt(vtt)
    assert srt.count("同一句") == 1


def test_convert_prefers_simplified_and_removes_vtt(tmp_path):
    (tmp_path / "video.zh-Hant.vtt").write_text(_VTT, encoding="utf-8")
    (tmp_path / "video.zh-Hans.vtt").write_text(_VTT, encoding="utf-8")

    written = sub_mod.convert_subtitle_files(tmp_path, "video", ["zh"])

    assert written["zh"].name == "video.zh.srt"
    assert "你好" in written["zh"].read_text(encoding="utf-8")
    assert not list(tmp_path.glob("video.*.vtt"))


def test_convert_does_not_overwrite_existing_srt(tmp_path):
    target = tmp_path / "video.zh.srt"
    target.write_text("本地已有字幕", encoding="utf-8")
    (tmp_path / "video.zh-Hans.vtt").write_text(_VTT, encoding="utf-8")

    written = sub_mod.convert_subtitle_files(tmp_path, "video", ["zh"])

    assert written == {}
    assert target.read_text(encoding="utf-8") == "本地已有字幕"


def test_subtitle_sidecar_is_not_treated_as_video(tmp_path):
    (tmp_path / "video.zh.srt").write_text("字幕", encoding="utf-8")
    assert client_mod._is_video_file(tmp_path / "video.zh.srt") is False

    (tmp_path / "video.mp4").write_bytes(b"fake")
    assert client_mod._is_video_file(tmp_path / "video.mp4") is True


def test_build_command_passes_subtitle_langs_for_youtube_only():
    manager = CrawlerManager()
    youtube = CrawlerStartRequest(
        platform=PlatformEnum.YOUTUBE,
        crawler_type=CrawlerTypeEnum.DETAIL,
        specified_ids="abc",
        subtitle_langs="zh,en",
    )
    cmd = manager._build_command(youtube, False)
    assert cmd[cmd.index("--subtitle_langs") + 1] == "zh,en"

    xhs = CrawlerStartRequest(
        platform=PlatformEnum.XHS,
        crawler_type=CrawlerTypeEnum.SEARCH,
        keywords="测试",
        subtitle_langs="zh",
    )
    assert "--subtitle_langs" not in manager._build_command(xhs, False)


def test_retry_config_keeps_valid_subtitle_choice():
    run = {
        "run_id": "yt-1",
        "platform": "yt",
        "crawler_type": "detail",
        "save_option": "jsonl",
        "queries": ["abc"],
        "targets": {
            "comments_enabled": False,
            "max_contents_per_unit": 0,
            "max_comments_per_content": 0,
        },
        "settings": {"subtitle_langs": "zh"},
    }
    assert run_history.build_retry_config(run).subtitle_langs == "zh"

    run["settings"]["subtitle_langs"] = "fr,zh"
    assert run_history.build_retry_config(run).subtitle_langs == ""


@pytest.mark.asyncio
async def test_parse_cmd_sets_subtitle_langs():
    original = config.SUBTITLE_LANGS
    try:
        from cmd_arg import parse_cmd

        await parse_cmd(
            [
                "--platform", "yt",
                "--type", "search",
                "--keywords", "测试",
                "--subtitle_langs", "zh,en",
            ]
        )
        assert config.SUBTITLE_LANGS == "zh,en"
    finally:
        config.SUBTITLE_LANGS = original


class _FakeYDL:
    handler = staticmethod(lambda opts, ydl: None)

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def download(self, urls):
        type(self).handler(dict(self.opts), self)


@pytest.fixture()
def fake_env(monkeypatch, tmp_path):
    monkeypatch.setattr(client_mod.yt_dlp, "YoutubeDL", _FakeYDL)
    monkeypatch.setattr(client_mod, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(client_mod.YoutubeClient, "_ensure_h264_mp4", staticmethod(lambda path: None))
    return tmp_path


def test_ensure_subtitles_requests_selected_families(fake_env, monkeypatch):
    seen: list[dict] = []

    def handler(opts, ydl):
        seen.append(opts)
        out = Path(opts["outtmpl"]["default"].replace("%(ext)s", "zh-Hans.vtt"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_VTT, encoding="utf-8")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")

    written = asyncio.run(
        client_mod.YoutubeClient()._ensure_subtitles("abc", target_dir, video_path, "zh")
    )

    assert seen[0]["writesubtitles"] is True
    assert seen[0]["writeautomaticsub"] is True
    assert seen[0]["subtitleslangs"] == ["zh.*"]
    assert written["zh"] == target_dir / "video.zh.srt"
    assert (target_dir / "video.zh.srt").is_file()


def test_ensure_subtitles_uses_exact_codes_from_info(fake_env, monkeypatch):
    seen: list[dict] = []

    def handler(opts, ydl):
        seen.append(opts)
        for code in opts["subtitleslangs"]:
            out = Path(opts["outtmpl"]["default"].replace("%(ext)s", f"{code}.vtt"))
            out.write_text(_VTT, encoding="utf-8")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    info = {
        "automatic_captions": {
            "zh-Hans": [{"url": "a"}],
            "zh-Hans-ar": [{"url": "b"}],
            "en": [{"url": "c"}],
        }
    }

    written = asyncio.run(
        client_mod.YoutubeClient()._ensure_subtitles(
            "abc", target_dir, video_path, "zh,en", info
        )
    )

    assert seen[0]["subtitleslangs"] == ["zh-Hans", "en"]
    assert sorted(written) == ["en", "zh"]
    assert (target_dir / "video.zh.srt").is_file()
    assert (target_dir / "video.en.srt").is_file()


def test_ensure_subtitles_skips_download_when_no_track_matches(fake_env, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        _FakeYDL, "handler", staticmethod(lambda opts, ydl: calls.append(opts))
    )
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    info = {"automatic_captions": {"zh-Hans-ar": [{"url": "x"}]}}

    written = asyncio.run(
        client_mod.YoutubeClient()._ensure_subtitles(
            "abc", target_dir, video_path, "zh", info
        )
    )

    assert written == {}
    assert calls == []


def test_rate_limited_subtitle_skips_anonymous_retry_and_keeps_partial(fake_env, monkeypatch):
    attempts: list[bool] = []

    def handler(opts, ydl):
        attempts.append("cookiefile" in opts)
        out = Path(opts["outtmpl"]["default"].replace("%(ext)s", "zh-Hans.vtt"))
        out.write_text(_VTT, encoding="utf-8")
        raise DownloadError(
            "ERROR: Unable to download video subtitles for 'zh-Hans': HTTP Error 429: Too Many Requests"
        )

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    info = {"automatic_captions": {"zh-Hans": [{"url": "a"}]}}
    client = client_mod.YoutubeClient(cookie_str="SID=abc")

    async def run():
        try:
            return await client._ensure_subtitles(
                "abc", target_dir, video_path, "zh", info
            )
        finally:
            await client.close()

    written = asyncio.run(run())

    assert attempts == [True]
    assert written["zh"].is_file()


def test_ensure_subtitles_skips_when_srt_already_exists(fake_env, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        _FakeYDL,
        "handler",
        staticmethod(lambda opts, ydl: calls.append(opts)),
    )
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    (target_dir / "video.zh.srt").write_text("已有", encoding="utf-8")

    written = asyncio.run(
        client_mod.YoutubeClient()._ensure_subtitles("abc", target_dir, video_path, "zh")
    )

    assert written == {}
    assert calls == []


def test_existing_video_still_fetches_subtitles(fake_env, monkeypatch):
    calls: list[dict] = []

    def handler(opts, ydl):
        calls.append(opts)
        out = Path(opts["outtmpl"]["default"].replace("%(ext)s", "en.vtt"))
        out.write_text(_VTT, encoding="utf-8")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    base = fake_env
    target_dir = base / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    (target_dir / "video.mp4").write_bytes(b"fake")

    path = asyncio.run(
        client_mod.YoutubeClient().download_video("abc", base, subtitle_langs="en")
    )

    assert path == target_dir / "video.mp4"
    assert calls and calls[0]["subtitleslangs"] == ["en.*"]
    assert (target_dir / "video.en.srt").is_file()


def test_subtitle_download_retries_anonymously_on_cookie_error(fake_env, monkeypatch):
    attempts: list[bool] = []

    def handler(opts, ydl):
        has_cookie = "cookiefile" in opts
        attempts.append(has_cookie)
        if has_cookie:
            raise DownloadError("ERROR: subtitle request failed")
        out = Path(opts["outtmpl"]["default"].replace("%(ext)s", "zh.vtt"))
        out.write_text(_VTT, encoding="utf-8")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    client = client_mod.YoutubeClient(cookie_str="SID=abc")

    async def run():
        try:
            return await client._ensure_subtitles("abc", target_dir, video_path, "zh")
        finally:
            await client.close()

    written = asyncio.run(run())

    assert attempts == [True, False]
    assert written["zh"].is_file()


def test_fetch_subtitles_returns_saved_picked_and_manual(fake_env, monkeypatch):
    seen: list[dict] = []

    def handler(opts, ydl):
        seen.append(opts)
        for code in opts["subtitleslangs"]:
            out = Path(opts["outtmpl"]["default"].replace("%(ext)s", f"{code}.vtt"))
            out.write_text(_VTT, encoding="utf-8")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    info = {
        "subtitles": {"en": [{"url": "manual"}]},
        "automatic_captions": {
            "zh-Hans": [{"url": "a"}],
            "zh-Hans-ar": [{"url": "translated"}],
        },
    }

    result = asyncio.run(
        client_mod.YoutubeClient().fetch_subtitles("abc", video_path, ["zh", "en"], info)
    )

    assert seen[0]["subtitleslangs"] == ["zh-Hans", "en"]
    assert sorted(result["saved"]) == ["en", "zh"]
    assert result["picked"] == {"zh": "zh-Hans", "en": "en"}
    assert result["manual"] == {"en"}
    assert result["missing"] == []
    assert result["error"] is None
    assert (target_dir / "video.zh.srt").is_file()
    assert (target_dir / "video.en.srt").is_file()


def test_fetch_subtitles_ignores_unsupported_families(fake_env, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        _FakeYDL, "handler", staticmethod(lambda opts, ydl: calls.append(opts))
    )
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")

    result = asyncio.run(
        client_mod.YoutubeClient().fetch_subtitles("abc", video_path, ["fr"], {})
    )

    assert result["saved"] == {}
    assert result["missing"] == []
    assert calls == []


def test_fetch_subtitles_marks_missing_when_no_exact_code(fake_env, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        _FakeYDL, "handler", staticmethod(lambda opts, ydl: calls.append(opts))
    )
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    info = {"automatic_captions": {"zh-Hans-ar": [{"url": "x"}]}}

    result = asyncio.run(
        client_mod.YoutubeClient().fetch_subtitles("abc", video_path, ["zh"], info)
    )

    assert result["saved"] == {}
    assert result["missing"] == ["zh"]
    assert result["picked"] == {}
    assert calls == []


def test_fetch_subtitles_rate_limited_does_not_retry_anonymously(fake_env, monkeypatch):
    attempts: list[bool] = []

    def handler(opts, ydl):
        attempts.append("cookiefile" in opts)
        raise DownloadError("ERROR: HTTP Error 429: Too Many Requests")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    target_dir = fake_env / "youtube" / "media" / "abc"
    target_dir.mkdir(parents=True)
    video_path = target_dir / "video.mp4"
    video_path.write_bytes(b"fake")
    info = {"automatic_captions": {"zh-Hans": [{"url": "a"}]}}
    client = client_mod.YoutubeClient(cookie_str="SID=abc")

    async def run():
        try:
            return await client.fetch_subtitles("abc", video_path, ["zh"], info)
        finally:
            await client.close()

    result = asyncio.run(run())

    assert attempts == [True]
    assert client_mod.is_rate_limited(result["error"]) is True
    assert result["saved"] == {}
    assert result["missing"] == ["zh"]


def test_subtitle_failure_does_not_break_video_download(fake_env, monkeypatch):
    def handler(opts, ydl):
        if opts.get("outtmpl", {}).get("default", "").endswith("video.%(ext)s"):
            out = Path(opts["outtmpl"]["default"].replace("%(ext)s", "mp4"))
            out.write_bytes(b"fake-mp4")
            return
        raise DownloadError("ERROR: no subtitle track")

    monkeypatch.setattr(_FakeYDL, "handler", staticmethod(handler))
    base = fake_env

    path = asyncio.run(
        client_mod.YoutubeClient().download_video("abc", base, subtitle_langs="zh")
    )

    assert path is not None and path.name == "video.mp4"
    assert not (path.parent / "video.zh.srt").exists()
