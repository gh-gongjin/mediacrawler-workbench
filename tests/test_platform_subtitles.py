# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""已落盘 YouTube 视频的平台原字幕补下载接口。

三条不变式：已有 SRT 不重下、按语言族精确挑码、429 只提示不重试。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from yt_dlp.utils import DownloadError

from api.services import platform_subtitle as svc
from api.services.subtitle import SubtitleError
from media_platform.youtube.client import YoutubeFetchError

_WATCH_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


class _FakeClient:
    instances: list["_FakeClient"] = []
    extracted: list[str] = []
    fetch_calls: list[dict[str, Any]] = []
    info: dict[str, Any] = {}
    extract_error: Exception | None = None
    result: dict[str, Any] = {}

    @classmethod
    def reset(cls) -> None:
        cls.instances = []
        cls.extracted = []
        cls.fetch_calls = []
        cls.info = {}
        cls.extract_error = None
        cls.result = {}

    def __init__(self, proxy: Any = None, cookie_str: str = "") -> None:
        self.proxy = proxy
        self.cookie_str = cookie_str
        self.closed = False
        type(self).instances.append(self)

    async def extract_video(self, video_id: str, max_comments: int = 0) -> dict[str, Any]:
        type(self).extracted.append(video_id)
        if type(self).extract_error is not None:
            raise type(self).extract_error
        return type(self).info

    async def fetch_subtitles(
        self, video_id: str, video_path: Path, families: list[str], info: Any = None
    ) -> dict[str, Any]:
        type(self).fetch_calls.append(
            {"video_id": video_id, "families": list(families), "info": info}
        )
        return type(self).result

    async def close(self) -> None:
        self.closed = True


@pytest.fixture()
def video(monkeypatch, tmp_path) -> Path:
    path = tmp_path / "youtube" / "media" / "abc" / "video [dQw4w9WgXcQ].mp4"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"fake")
    _FakeClient.reset()
    monkeypatch.setattr(svc.subtitle_manager, "resolve_video", lambda ref: path)
    monkeypatch.setattr(svc, "_login_cookie", lambda: "")
    monkeypatch.setattr(svc, "resolve_proxy", lambda raw: None)
    monkeypatch.setattr(svc, "YoutubeClient", _FakeClient)
    return path


def _fetch(url: str, langs: list[str]):
    return asyncio.run(svc.fetch_platform_subtitles("youtube/media/abc/video.mp4", url, langs))


def _srt(video: Path, lang: str) -> Path:
    return video.parent / f"{video.stem}.{lang}.srt"


def test_existing_srt_reports_exists_without_network(video):
    target = _srt(video, "zh")
    target.write_text("本地已有字幕", encoding="utf-8")
    _FakeClient.result = {
        "saved": {},
        "missing": ["en"],
        "picked": {},
        "manual": set(),
        "error": None,
    }

    response = _fetch(_WATCH_URL, ["zh", "en"])

    assert [(item.lang, item.status) for item in response.items] == [
        ("zh", "exists"),
        ("en", "missing"),
    ]
    assert response.items[0].filename == target.name
    assert response.items[0].bytes > 0
    # en 还要去平台取，所以确实起了一个客户端
    assert [call["families"] for call in _FakeClient.fetch_calls] == [["en"]]


def test_all_existing_short_circuits_before_any_client(video):
    _srt(video, "zh").write_text("字幕", encoding="utf-8")
    _srt(video, "ja").write_text("字幕", encoding="utf-8")

    response = _fetch(_WATCH_URL, ["ja", "zh"])

    assert [(item.lang, item.status) for item in response.items] == [
        ("zh", "exists"),
        ("ja", "exists"),
    ]
    assert _FakeClient.instances == []
    assert _FakeClient.extracted == []


def test_saved_and_missing_carry_auto_flag(video):
    zh_srt = _srt(video, "zh")
    zh_srt.write_text("自动生成", encoding="utf-8")
    en_srt = _srt(video, "en")
    en_srt.write_text("manual", encoding="utf-8")
    _FakeClient.info = {
        "subtitles": {"en": [{"url": "a"}]},
        "automatic_captions": {"zh-Hans": [{"url": "b"}]},
    }
    _FakeClient.result = {
        "saved": {"zh": zh_srt, "en": en_srt},
        "missing": ["ja"],
        "picked": {"zh": "zh-Hans", "en": "en"},
        "manual": {"en"},
        "error": None,
    }

    response = _fetch(_WATCH_URL, ["ja", "zh", "en"])

    # 语言按 zh/en/ko/ja 的固定顺序返回
    assert [item.lang for item in response.items] == ["zh", "en", "ja"]
    zh, en, ja = response.items
    assert (zh.status, zh.auto) == ("saved", True)
    assert (en.status, en.auto) == ("saved", False)
    assert ja.status == "missing"
    assert _FakeClient.fetch_calls[0]["video_id"] == "dQw4w9WgXcQ"


def test_empty_url_falls_back_to_video_id_in_stem(video):
    _FakeClient.result = {"saved": {}, "missing": ["zh"], "picked": {}, "manual": set(), "error": None}

    response = _fetch("", ["zh"])

    assert _FakeClient.extracted == ["dQw4w9WgXcQ"]
    assert [item.status for item in response.items] == ["missing"]


def test_missing_video_id_raises_400(monkeypatch, tmp_path):
    path = tmp_path / "plain.mp4"
    path.write_bytes(b"fake")
    monkeypatch.setattr(svc.subtitle_manager, "resolve_video", lambda ref: path)

    with pytest.raises(SubtitleError) as exc:
        _fetch("", ["zh"])

    assert exc.value.status_code == 400


def test_empty_language_set_raises_400(video):
    with pytest.raises(SubtitleError) as exc:
        _fetch(_WATCH_URL, ["fr"])

    assert exc.value.status_code == 400
    assert _FakeClient.instances == []


def test_rate_limit_on_extract_returns_flag_without_retry(video):
    _srt(video, "zh").write_text("已有", encoding="utf-8")
    _FakeClient.extract_error = YoutubeFetchError(
        "ERROR: HTTP Error 429: Too Many Requests"
    )

    response = _fetch(_WATCH_URL, ["zh", "en"])

    assert response.rate_limited is True
    assert [(item.lang, item.status) for item in response.items] == [("zh", "exists")]
    assert _FakeClient.fetch_calls == []
    assert _FakeClient.instances[0].closed is True


def test_non_rate_limit_extract_error_raises_502(video):
    _FakeClient.extract_error = YoutubeFetchError("ERROR: network unreachable")

    with pytest.raises(SubtitleError) as exc:
        _fetch(_WATCH_URL, ["zh"])

    assert exc.value.status_code == 502
    assert _FakeClient.instances[0].closed is True


def test_rate_limit_while_downloading_returns_flag(video):
    _FakeClient.result = {
        "saved": {},
        "missing": ["zh"],
        "picked": {"zh": "zh-Hans"},
        "manual": set(),
        "error": DownloadError("subtitle HTTP Error 429: Too Many Requests"),
    }

    response = _fetch(_WATCH_URL, ["zh"])

    assert response.rate_limited is True
    assert response.error == ""
    assert [item.status for item in response.items] == ["missing"]


def test_download_error_without_saved_surfaces_message(video):
    _FakeClient.result = {
        "saved": {},
        "missing": ["zh"],
        "picked": {"zh": "zh-Hans"},
        "manual": set(),
        "error": DownloadError("ERROR:  no subtitle track \n found"),
    }

    response = _fetch(_WATCH_URL, ["zh"])

    assert response.rate_limited is False
    assert response.error == "ERROR: no subtitle track found"
