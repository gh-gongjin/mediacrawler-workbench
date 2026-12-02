# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Instagram 支持的离线回归测试：输入解析、Cookie 登录、作品归一、存储字段映射与接入点。

这里不连 Instagram：抓取用的 Post 对象用合成样本代替，Cookie 恢复只走到
本地会话构造这一步。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from base.base_crawler import AbstractStore
from media_platform.instagram import helpers
from media_platform.instagram.client import (
    InstagramAuthError,
    InstagramClient,
    _ProxiedContext,
    _to_timestamp,
)
from media_platform.instagram.core import InstagramCrawler
from store import instagram as instagram_store
from var import source_keyword_var

PROXY = "http://127.0.0.1:7897"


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


@pytest.fixture
def capture_store(monkeypatch):
    store = _CaptureStore()
    monkeypatch.setattr(
        instagram_store.InstagramStoreFactory,
        "create_store",
        staticmethod(lambda: store),
    )
    return store


# --------------------------------------------------------------------- 输入解析


@pytest.mark.parametrize(
    "value,expected",
    [
        ("nasa", "nasa"),
        ("@nasa", "nasa"),
        ("  nasa  ", "nasa"),
        ("https://www.instagram.com/nasa/", "nasa"),
        ("instagram.com/nasa", "nasa"),
        ("https://www.instagram.com/nasa.jpl?hl=zh", "nasa.jpl"),
    ],
)
def test_normalize_username_accepts_common_forms(value, expected):
    assert helpers.normalize_username(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "https://www.instagram.com/p/AbCdEf12345/", "https://www.instagram.com/explore/", "bad name!", "a" * 31],
)
def test_normalize_username_rejects_unknown_input(value):
    with pytest.raises(helpers.InstagramInputError):
        helpers.normalize_username(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("AbCdEf12345", "AbCdEf12345"),
        ("https://www.instagram.com/p/AbCdEf12345/", "AbCdEf12345"),
        ("https://instagram.com/reel/AbCdEf12345", "AbCdEf12345"),
        ("https://www.instagram.com/reels/AbCdEf12345/", "AbCdEf12345"),
        ("https://www.instagram.com/tv/AbCdEf12345/", "AbCdEf12345"),
    ],
)
def test_extract_shortcode_accepts_common_forms(value, expected):
    assert helpers.extract_shortcode(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "https://www.instagram.com/nasa/", "https://www.instagram.com/explore/tags/nasa/", "a b"],
)
def test_extract_shortcode_rejects_unknown_input(value):
    with pytest.raises(helpers.InstagramInputError):
        helpers.extract_shortcode(value)


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("nasa，esa\n@jaxa") == ["nasa", "esa", "@jaxa"]


def test_first_line_skips_blank_lines():
    assert helpers.first_line("\n  \n hello world \nsecond") == "hello world"
    assert helpers.first_line("") == ""


def test_parse_cookie_string_attaches_instagram_domain():
    jar = helpers.parse_cookie_string("csrftoken=abc; sessionid=xyz; ds_user_id=42")
    assert jar.get_dict() == {"csrftoken": "abc", "sessionid": "xyz", "ds_user_id": "42"}
    assert all(cookie.domain == ".instagram.com" for cookie in jar)


# --------------------------------------------------------------------- 客户端


def test_context_puts_proxy_on_both_sessions():
    context = _ProxiedContext(quiet=True, proxy=PROXY)
    try:
        assert context._session.proxies.get("https") == PROXY
        assert context.get_anonymous_session().proxies.get("http") == PROXY
    finally:
        context.close()


def test_context_without_proxy_stays_direct():
    context = _ProxiedContext(quiet=True, proxy="")
    try:
        assert context._session.proxies == {}
    finally:
        context.close()


def test_cookie_without_sessionid_is_rejected():
    client = InstagramClient(cookie="csrftoken=abc")
    try:
        with pytest.raises(InstagramAuthError):
            asyncio.run(client.connect())
    finally:
        asyncio.run(client.close())


def test_cookie_login_sets_the_username():
    client = InstagramClient(cookie="sessionid=abc; ds_user_id=42", username="@tester")
    try:
        asyncio.run(client.connect())
        assert client.is_logged_in is True
        assert client._loader.context.username == "tester"
        assert client._loader.context.user_id == "42"
    finally:
        asyncio.run(client.close())


def test_to_timestamp_treats_datetime_as_utc():
    assert _to_timestamp(datetime(2026, 10, 1, 0, 0, 0)) == 1790812800
    assert _to_timestamp(None) == 0


def _fake_post(**overrides):
    values = {
        "shortcode": "AbCdEf12345",
        "mediaid": 123,
        "typename": "GraphImage",
        "is_video": False,
        "caption": "Hello world\nsecond line",
        "caption_hashtags": ["hello", "world"],
        "likes": 12,
        "comments": 3,
        "video_view_count": 0,
        "date_utc": datetime(2026, 10, 1, 0, 0, 0),
        "owner_username": "nasa",
        "owner_id": 456,
        "location": None,
        "url": "https://cdn.example.com/a.jpg",
        "video_url": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_post_to_dict_keeps_image_media():
    client = InstagramClient()
    try:
        post = client._post_to_dict(_fake_post())
    finally:
        asyncio.run(client.close())

    assert post["shortcode"] == "AbCdEf12345"
    assert post["post_url"] == "https://www.instagram.com/p/AbCdEf12345/"
    assert post["tags"] == ["hello", "world"]
    assert post["media"] == [("https://cdn.example.com/a.jpg", "image")]
    assert post["created_at"] == 1790812800
    assert post["owner_username"] == "nasa"
    assert post["location"] == ""


def test_post_to_dict_keeps_thumbnail_then_video():
    client = InstagramClient()
    try:
        post = client._post_to_dict(
            _fake_post(
                typename="GraphVideo",
                is_video=True,
                video_url="https://cdn.example.com/a.mp4",
            )
        )
    finally:
        asyncio.run(client.close())

    assert post["media"] == [
        ("https://cdn.example.com/a.jpg", "image"),
        ("https://cdn.example.com/a.mp4", "video"),
    ]


def test_post_to_dict_walks_sidecar_nodes():
    nodes = [
        SimpleNamespace(is_video=False, display_url="https://cdn.example.com/1.jpg", video_url=None),
        SimpleNamespace(is_video=True, display_url="https://cdn.example.com/2.jpg", video_url="https://cdn.example.com/2.mp4"),
    ]
    fake = _fake_post(typename="GraphSidecar")
    fake.get_sidecar_nodes = lambda: iter(nodes)

    client = InstagramClient()
    try:
        post = client._post_to_dict(fake)
    finally:
        asyncio.run(client.close())

    assert post["media"] == [
        ("https://cdn.example.com/1.jpg", "image"),
        ("https://cdn.example.com/2.mp4", "video"),
    ]


# --------------------------------------------------------------------- 核心映射


def test_post_info_is_built_from_normalized_post():
    crawler = InstagramCrawler()
    info = crawler._build_post_info(
        {
            "shortcode": "AbCdEf12345",
            "post_url": "https://www.instagram.com/p/AbCdEf12345/",
            "is_video": True,
            "caption": "POV: the Earth sets\nmore text",
            "tags": ["earth", "space"],
            "likes": 5,
            "comment_count": 2,
            "video_view_count": 10,
            "created_at": 1790812800,
            "owner_username": "nasa",
            "owner_id": "456",
            "location": "Earth",
            "media": [
                ("https://cdn.example.com/a.jpg", "image"),
                ("https://cdn.example.com/a.mp4", "video"),
            ],
        }
    )

    assert info["post_id"] == "AbCdEf12345"
    assert info["post_type"] == "video"
    assert info["title"] == "POV: the Earth sets"
    assert info["author"] == "nasa"
    assert info["author_id"] == "456"
    assert info["profile_url"] == "https://www.instagram.com/nasa/"
    assert info["tags"] == "earth,space"
    assert info["cover_url"] == "https://cdn.example.com/a.jpg"
    assert info["body_images"] == ["https://cdn.example.com/a.jpg"]
    assert info["body_videos"] == ["https://cdn.example.com/a.mp4"]


def test_post_info_falls_back_to_owner_in_title():
    crawler = InstagramCrawler()
    info = crawler._build_post_info(
        {"shortcode": "X1", "caption": "", "owner_username": "nasa", "media": []}
    )
    assert info["title"] == "nasa 的作品"
    assert info["cover_url"] == ""


# --------------------------------------------------------------------- 存储映射


def test_post_record_mapping(capture_store):
    source_keyword_var.set("nasa")
    asyncio.run(
        instagram_store.update_instagram_post(
            {
                "post_id": "AbCdEf12345",
                "post_url": "https://www.instagram.com/p/AbCdEf12345/",
                "post_type": "video",
                "title": "POV: the Earth sets",
                "desc": "POV: the Earth sets",
                "body_text": "POV: the Earth sets\nmore text",
                "created_at": 1790812800,
                "author": "nasa",
                "author_id": "456",
                "liked_count": 5,
                "comment_count": 2,
                "view_count": 10,
                "tags": "earth,space",
                "cover_url": "https://cdn.example.com/a.jpg",
            }
        )
    )

    assert len(capture_store.contents) == 1
    item = capture_store.contents[0]
    assert item["post_id"] == "AbCdEf12345"
    assert item["create_time"] == 1790812800
    assert item["comment_count"] == "2"
    assert item["view_count"] == "10"
    assert item["nickname"] == "nasa"
    assert item["creator_hash"] != "456"
    assert len(item["creator_hash"]) == 16
    assert item["source_keyword"] == "nasa"


def test_post_record_skips_missing_id(capture_store):
    asyncio.run(instagram_store.update_instagram_post({"post_id": "", "title": "x"}))
    assert capture_store.contents == []


def test_comment_record_mapping(capture_store):
    asyncio.run(
        instagram_store.update_instagram_comment(
            "AbCdEf12345",
            {
                "id": "9001",
                "parent_id": "0",
                "text": "nice shot",
                "author": "someone",
                "author_id": "99",
                "likes": 4,
                "reply_count": 1,
                "created_at": 1790812800,
            },
        )
    )

    assert len(capture_store.comments) == 1
    item = capture_store.comments[0]
    assert item["comment_id"] == "9001"
    assert item["post_id"] == "AbCdEf12345"
    assert item["parent_comment_id"] == "0"
    assert item["content"] == "nice shot"
    assert item["like_count"] == "4"
    assert item["sub_comment_count"] == "1"
    assert item["nickname"] == "someone"


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_instagram():
    import main

    assert "ig" in main.CrawlerFactory.CRAWLERS


def test_instagram_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "ig" in PLATFORMS
    assert PLATFORM_ALIASES["instagram"] == "ig"
    assert PLATFORM_ALIASES["ig"] == "ig"


def test_data_api_maps_instagram_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("instagram/jsonl/creator_posts_2026-10-30.jsonl") == "ig"
    assert _platform_from_path("instagram/media/AbCdEf12345/cover.jpg") == "ig"


def test_platform_enum_includes_instagram():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.INSTAGRAM == "ig"
    assert CmdPlatformEnum.INSTAGRAM == "ig"


def test_instagram_is_a_no_browser_platform():
    from api.services.platform_auth import NO_BROWSER_PLATFORMS, PLATFORM_CATALOG

    assert "ig" in NO_BROWSER_PLATFORMS
    assert PLATFORM_CATALOG["ig"]["cookie"] is True
    assert PLATFORM_CATALOG["ig"]["group"] == "foreign"
