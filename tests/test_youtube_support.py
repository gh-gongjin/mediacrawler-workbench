# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 支持的离线回归测试：输入解析、Cookie/代理解析、存储字段映射。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from base.base_crawler import AbstractStore
from media_platform.youtube import helpers
from store import youtube as youtube_store
from var import source_keyword_var


class _CaptureStore(AbstractStore):
    def __init__(self):
        self.contents: list[dict] = []
        self.comments: list[dict] = []

    async def store_content(self, content_item):
        self.contents.append(content_item)

    async def store_comment(self, comment_item):
        self.comments.append(comment_item)

    async def store_creator(self, creator):
        pass


@pytest.mark.parametrize(
    "value,expected",
    [
        ("dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ?t=10", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123", "dQw4w9WgXcQ"),
        ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ],
)
def test_parse_video_id_accepts_common_forms(value, expected):
    assert helpers.parse_video_id(value) == expected


def test_parse_video_id_rejects_unknown_input():
    with pytest.raises(helpers.YoutubeInputError):
        helpers.parse_video_id("https://example.com/video/abc")
    with pytest.raises(helpers.YoutubeInputError):
        helpers.parse_video_id("")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("UC1234567890123456789012", "https://www.youtube.com/channel/UC1234567890123456789012/videos"),
        ("@mkbhd", "https://www.youtube.com/@mkbhd/videos"),
        (
            "https://www.youtube.com/@mkbhd",
            "https://www.youtube.com/@mkbhd/videos",
        ),
        (
            "https://www.youtube.com/channel/UC1234567890123456789012/videos",
            "https://www.youtube.com/channel/UC1234567890123456789012/videos",
        ),
    ],
)
def test_parse_channel_url_normalizes_to_videos_tab(value, expected):
    assert helpers.parse_channel_url(value) == expected


def test_parse_channel_url_rejects_other_sites():
    with pytest.raises(helpers.YoutubeInputError):
        helpers.parse_channel_url("https://example.com/channel/abc")


def test_split_inputs_handles_chinese_comma_and_newlines():
    assert helpers.split_inputs("a\nb，c,d") == ["a", "b", "c", "d"]


def test_cookie_file_roundtrip(tmp_path):
    target = tmp_path / "cookies.txt"
    path = helpers.write_netscape_cookie_file("SID=abc; HSID=def", target)

    assert path == str(target)
    content = target.read_text(encoding="utf-8")
    assert "Netscape HTTP Cookie File" in content
    assert "\tSID\tabc" in content
    assert "\tHSID\tdef" in content


def test_cookie_file_skips_empty_cookie(tmp_path):
    assert helpers.write_netscape_cookie_file("", tmp_path / "cookies.txt") is None


def test_resolve_proxy_prefers_explicit_value(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://env-proxy:1111")
    assert helpers.resolve_proxy("127.0.0.1:7897") == "http://127.0.0.1:7897"


def test_describe_proxy_hides_credentials():
    assert helpers.describe_proxy("http://user:pass@127.0.0.1:7897") == "http://127.0.0.1:7897"


def test_video_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        youtube_store.YoutubeStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    source_keyword_var.set("python")
    info = {
        "id": "dQw4w9WgXcQ",
        "title": "Demo video",
        "description": "A description",
        "upload_date": "20240102",
        "timestamp": 1704164645,
        "channel_id": "UC1234567890123456789012",
        "uploader": "Example Channel",
        "like_count": 123,
        "view_count": 4567,
        "comment_count": 89,
        "duration": 212,
        "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
    }

    asyncio.run(youtube_store.update_youtube_video(info))

    assert len(capture.contents) == 1
    record = capture.contents[0]
    assert record["video_id"] == "dQw4w9WgXcQ"
    assert record["video_url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert record["create_time"] == 1704164645
    assert record["liked_count"] == 123
    assert record["video_play_count"] == "4567"
    assert record["video_comment"] == "89"
    assert record["video_duration"] == "212"
    assert record["source_keyword"] == "python"
    assert record["nickname"] == "Example Channel"
    assert len(record["creator_hash"]) == 16


def test_video_record_skips_missing_id(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        youtube_store.YoutubeStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(youtube_store.update_youtube_video({"title": "no id"}))

    assert capture.contents == []


def test_comment_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        youtube_store.YoutubeStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    root = {
        "id": "Ug123",
        "parent": "root",
        "text": "top comment",
        "author_id": "UCaaaaaaaaaaaaaaaaaaaaaa",
        "author": "Alice",
        "like_count": 7,
        "timestamp": 1700000000,
    }
    reply = {
        "id": "Ug456",
        "parent": "Ug123",
        "text": "reply",
        "author": "Bob",
        "like_count": 1,
    }

    asyncio.run(youtube_store.update_youtube_comment("dQw4w9WgXcQ", root))
    asyncio.run(youtube_store.update_youtube_comment("dQw4w9WgXcQ", reply))

    assert capture.comments[0]["parent_comment_id"] == "0"
    assert capture.comments[0]["video_id"] == "dQw4w9WgXcQ"
    assert capture.comments[0]["like_count"] == "7"
    assert capture.comments[0]["nickname"] == "Alice"
    assert capture.comments[1]["parent_comment_id"] == "Ug123"


def test_data_api_maps_youtube_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("youtube/jsonl/search_videos_2026-10-23.jsonl") == "yt"
    assert _platform_from_path("youtube/media/dQw4w9WgXcQ/video.mp4") == "yt"


def test_crawler_factory_registers_youtube():
    import main
    from media_platform.youtube import YoutubeCrawler

    assert main.CrawlerFactory.CRAWLERS["yt"] is YoutubeCrawler
