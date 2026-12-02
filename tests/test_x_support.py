# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""X（Twitter）支持的离线回归测试：输入解析、Cookie 登录、推文归一、存储字段映射与接入点。

这里不连 X：twscrape 的 Tweet/User 对象用合成样本代替，登录只走到
“写账号池 + 探针”之前的校验分支。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from base.base_crawler import AbstractStore
from media_platform.x import helpers
from media_platform.x.client import XAuthError, XClient, XFetchError, _to_timestamp, _tweet_to_dict
from media_platform.x.core import XCrawler
from media_platform.x.parser import (
    collect_medias,
    expand_text,
    pick_video_url,
    post_type_of,
    quote_url,
    tweet_title,
)
from store import x as x_store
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


@pytest.fixture
def capture_store(monkeypatch):
    store = _CaptureStore()
    monkeypatch.setattr(
        x_store.XStoreFactory,
        "create_store",
        staticmethod(lambda: store),
    )
    return store


# --------------------------------------------------------------------- 输入解析


@pytest.mark.parametrize(
    "value,expected",
    [
        ("nasa", ("username", "nasa")),
        ("@nasa", ("username", "nasa")),
        ("  nasa  ", ("username", "nasa")),
        ("https://x.com/nasa", ("username", "nasa")),
        ("https://twitter.com/nasa/", ("username", "nasa")),
        ("x.com/nasa?lang=zh", ("username", "nasa")),
        ("https://x.com/i/user/1234567890123456789", ("id", "1234567890123456789")),
        ("1234567890123456789", ("id", "1234567890123456789")),
    ],
)
def test_parse_creator_input_accepts_common_forms(value, expected):
    assert helpers.parse_creator_input(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "https://x.com/home",
        "https://x.com/nasa/status/1234567890123456789",
        "https://x.com/nasa/with_replies",
        "https://example.com/nasa",
        "bad name!",
        "a" * 16,
    ],
)
def test_parse_creator_input_rejects_unknown_input(value):
    with pytest.raises(helpers.XInputError):
        helpers.parse_creator_input(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1234567890123456789", "1234567890123456789"),
        ("https://x.com/nasa/status/1234567890123456789", "1234567890123456789"),
        ("https://twitter.com/nasa/status/1234567890123456789?s=20", "1234567890123456789"),
        ("https://x.com/i/status/1234567890123456789", "1234567890123456789"),
        ("https://x.com/i/web/status/1234567890123456789", "1234567890123456789"),
    ],
)
def test_extract_tweet_id_accepts_common_forms(value, expected):
    assert helpers.extract_tweet_id(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "https://x.com/nasa", "https://x.com/search?q=nasa", "abc", "https://example.com/a/status/123456789"],
)
def test_extract_tweet_id_rejects_unknown_input(value):
    with pytest.raises(helpers.XInputError):
        helpers.extract_tweet_id(value)


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("nasa，esa\n@jaxa") == ["nasa", "esa", "@jaxa"]


def test_parse_cookie_string_keeps_equals_in_value():
    cookies = helpers.parse_cookie_string("auth_token=ab=cd; ct0=xyz; broken")
    assert cookies == {"auth_token": "ab=cd", "ct0": "xyz"}


def test_cookie_account_label_prefers_twid():
    assert helpers.cookie_account_label({"twid": "u%3D1234567890"}) == "user_1234567890"
    assert helpers.cookie_account_label({"twid": 'u=42'}) == "user_42"
    assert helpers.cookie_account_label({"twid": "u%3Dabc"}) == "default"
    assert helpers.cookie_account_label({}) == "default"


# --------------------------------------------------------------------- 展示规则


def test_tweet_title_uses_first_line_then_username():
    assert tweet_title("Hello\nsecond", "nasa") == "Hello"
    assert tweet_title("\n  \n", "nasa") == "nasa 的推文"
    assert len(tweet_title("x" * 600, "nasa")) == 500


def test_expand_text_restores_short_links():
    text = "see https://t.co/abc now"
    links = [{"url": "https://example.com/a", "short": "https://t.co/abc"}]
    assert expand_text(text, links) == "see https://example.com/a now"


def test_expand_text_without_links_is_identity():
    assert expand_text("hello", []) == "hello"
    assert expand_text("", [{"url": "x"}]) == ""


def test_pick_video_url_takes_highest_mp4_bitrate():
    variants = [
        {"url": "https://cdn.example.com/low.mp4", "bitrate": 320000, "contentType": "video/mp4"},
        {"url": "https://cdn.example.com/high.mp4", "bitrate": 2176000, "contentType": "video/mp4"},
        {"url": "https://cdn.example.com/playlist.m3u8", "bitrate": 0, "contentType": "application/x-mpegURL"},
    ]
    assert pick_video_url(variants) == "https://cdn.example.com/high.mp4"


def test_pick_video_url_returns_empty_without_candidates():
    assert pick_video_url([]) == ""
    assert pick_video_url([{"url": "", "bitrate": 1}]) == ""


def test_collect_medias_photos_then_videos():
    tweet = {
        "media": {
            "photos": [{"url": "https://cdn.example.com/1.jpg"}],
            "videos": [
                {
                    "thumbnailUrl": "https://cdn.example.com/v-thumb.jpg",
                    "variants": [{"url": "https://cdn.example.com/v.mp4", "bitrate": 832000, "contentType": "video/mp4"}],
                }
            ],
            "animated": [{"videoUrl": "https://cdn.example.com/g.mp4", "thumbnailUrl": "https://cdn.example.com/g.jpg"}],
        }
    }
    medias, cover = collect_medias(tweet)
    assert medias == [
        ("https://cdn.example.com/1.jpg", "image"),
        ("https://cdn.example.com/v.mp4", "video"),
        ("https://cdn.example.com/g.mp4", "video"),
    ]
    assert cover == "https://cdn.example.com/1.jpg"


def test_collect_medias_falls_back_to_video_thumbnail():
    medias, cover = collect_medias(
        {
            "media": {
                "videos": [
                    {
                        "thumbnailUrl": "https://cdn.example.com/v-thumb.jpg",
                        "variants": [{"url": "https://cdn.example.com/v.mp4", "bitrate": 1, "contentType": "video/mp4"}],
                    }
                ]
            }
        }
    )
    assert medias == [("https://cdn.example.com/v.mp4", "video")]
    assert cover == "https://cdn.example.com/v-thumb.jpg"


def test_post_type_of_splits_video_image_text():
    assert post_type_of({"media": {"videos": [{}]}}) == "video"
    assert post_type_of({"media": {"animated": [{}]}}) == "video"
    assert post_type_of({"media": {"photos": [{}]}}) == "image"
    assert post_type_of({"media": {}}) == "text"


def test_quote_url_reads_quoted_tweet():
    assert quote_url({"quoted": {"url": "https://x.com/a/status/1"}}) == "https://x.com/a/status/1"
    assert quote_url({}) is None


# --------------------------------------------------------------------- 客户端


def test_to_timestamp_treats_datetime_as_utc():
    assert _to_timestamp(datetime(2026, 10, 1, 0, 0, 0)) == 1790812800
    assert _to_timestamp(None) == 0


def test_cookie_without_ct0_is_rejected():
    client = XClient(cookie="auth_token=abc")
    try:
        with pytest.raises(XAuthError):
            asyncio.run(client.connect())
    finally:
        asyncio.run(client.close())


def test_no_cookie_means_not_logged_in_and_clear_error():
    client = XClient()
    try:
        asyncio.run(client.connect())
        assert client.is_logged_in is False
        with pytest.raises(XAuthError) as info:
            client._require_api()
        assert "auth_token" in str(info.value)
        assert "ct0" in str(info.value)
    finally:
        asyncio.run(client.close())


def _fake_user(**overrides):
    values = {
        "id": 42,
        "username": "nasa",
        "displayname": "NASA",
        "rawDescription": "explore the universe",
        "followersCount": 100,
        "statusesCount": 10,
        "protected": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _fake_tweet(**overrides):
    media = SimpleNamespace(
        photos=[SimpleNamespace(url="https://cdn.example.com/a.jpg")],
        videos=[
            SimpleNamespace(
                thumbnailUrl="https://cdn.example.com/v-thumb.jpg",
                variants=[
                    SimpleNamespace(url="https://cdn.example.com/v.mp4", bitrate=832000, contentType="video/mp4"),
                    SimpleNamespace(url="https://cdn.example.com/v.m3u8", bitrate=0, contentType="application/x-mpegURL"),
                ],
            )
        ],
        animated=[],
    )
    values = {
        "id": 1234567890123456789,
        "id_str": "1234567890123456789",
        "url": "https://x.com/nasa/status/1234567890123456789",
        "date": datetime(2026, 10, 1, 0, 0, 0),
        "lang": "en",
        "rawContent": "Hello https://t.co/abc",
        "hashtags": ["space"],
        "links": [SimpleNamespace(url="https://example.com/a", tcourl="https://t.co/abc")],
        "likeCount": 5,
        "replyCount": 2,
        "retweetCount": 3,
        "quoteCount": 1,
        "viewCount": 100,
        "inReplyToTweetId": None,
        "retweetedTweet": None,
        "quotedTweet": None,
        "user": _fake_user(),
        "media": media,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_tweet_to_dict_normalizes_fields():
    post = _tweet_to_dict(_fake_tweet())

    assert post["id"] == "1234567890123456789"
    assert post["created_at"] == 1790812800
    assert post["text"] == "Hello https://t.co/abc"
    assert post["hashtags"] == ["space"]
    assert post["liked"] == 5
    assert post["replies"] == 2
    assert post["retweets"] == 3
    assert post["views"] == 100
    assert post["is_retweet"] is False
    assert post["quoted"] is None
    assert post["links"] == [{"url": "https://example.com/a", "short": "https://t.co/abc"}]
    assert post["user"]["username"] == "nasa"
    assert post["media"]["photos"] == [{"url": "https://cdn.example.com/a.jpg"}]
    assert post["media"]["videos"][0]["variants"][0]["bitrate"] == 832000


def test_tweet_to_dict_marks_retweets_and_quotes():
    post = _tweet_to_dict(
        _fake_tweet(
            retweetedTweet=_fake_tweet(),
            quotedTweet=SimpleNamespace(url="https://x.com/esa/status/9"),
        )
    )
    assert post["is_retweet"] is True
    assert post["quoted"] == {"url": "https://x.com/esa/status/9"}


def test_error_translation_maps_auth_errors():
    from twscrape import NoAccountError

    client = XClient()

    async def failing():
        raise NoAccountError()

    with pytest.raises(XAuthError) as info:
        asyncio.run(client._translate(failing()))
    assert "X 没有可用账号" in str(info.value)


def test_error_translation_maps_rate_limit(monkeypatch):
    from twscrape.http import HttpStatusError

    client = XClient()
    response = SimpleNamespace(status_code=429, request=SimpleNamespace(url="https://x.com"))

    async def failing():
        raise HttpStatusError("HTTP 429", response=response)

    with pytest.raises(XFetchError) as info:
        asyncio.run(client._translate(failing()))
    assert not isinstance(info.value, XAuthError)
    assert "429" in str(info.value)


def test_error_translation_maps_rejected_login():
    from twscrape.http import HttpStatusError

    client = XClient()
    response = SimpleNamespace(status_code=403, request=SimpleNamespace(url="https://x.com"))

    async def failing():
        raise HttpStatusError("HTTP 403", response=response)

    with pytest.raises(XAuthError):
        asyncio.run(client._translate(failing()))


class _FakeAsyncGenApi:
    """twscrape 的 search / tweet_replies / user_tweets 都是异步生成器。"""

    def __init__(self, tweets, seen=None):
        self._tweets = list(tweets)
        self._seen = seen if seen is not None else []
        self.closed = False

    def tweet_replies(self, tweet_id, limit):
        return self._generator()

    def search(self, keyword, limit):
        return self._generator()

    def _generator(self):
        async def gen():
            try:
                for tweet in self._tweets:
                    self._seen.append(tweet)
                    yield tweet
            finally:
                self.closed = True

        return gen()


def test_fetch_replies_reads_twscrape_async_generator():
    api = _FakeAsyncGenApi([_fake_tweet(), _fake_tweet(id=99, id_str="99")])
    client = XClient()
    client._api = api

    replies = asyncio.run(client.fetch_replies("123", 10))

    assert [item["id"] for item in replies] == ["1234567890123456789", "99"]
    assert api.closed is True


def test_fetch_replies_stops_at_limit_and_closes_generator():
    seen = []
    api = _FakeAsyncGenApi([_fake_tweet(id=i, id_str=str(i)) for i in range(5)], seen=seen)
    client = XClient()
    client._api = api

    replies = asyncio.run(client.fetch_replies("123", 2))

    assert [item["id"] for item in replies] == ["0", "1"]
    assert len(seen) == 2
    assert api.closed is True


def test_search_reads_twscrape_async_generator():
    api = _FakeAsyncGenApi([_fake_tweet()])
    client = XClient()
    client._api = api

    tweets = asyncio.run(client.search("nasa", 10))

    assert [item["id"] for item in tweets] == ["1234567890123456789"]


# --------------------------------------------------------------------- 核心映射


def test_post_info_is_built_from_normalized_tweet():
    crawler = XCrawler()
    info = crawler._build_post_info(
        {
            "id": "1234567890123456789",
            "url": "https://x.com/nasa/status/1234567890123456789",
            "created_at": 1790812800,
            "text": "POV: Earth sets https://t.co/abc",
            "links": [{"url": "https://example.com/a", "short": "https://t.co/abc"}],
            "hashtags": ["earth", "space"],
            "liked": 5,
            "replies": 2,
            "retweets": 3,
            "views": 100,
            "user": {
                "id": "42",
                "username": "nasa",
                "displayname": "NASA",
                "profile_url": "https://x.com/nasa",
            },
            "media": {
                "photos": [{"url": "https://cdn.example.com/a.jpg"}],
                "videos": [
                    {
                        "thumbnailUrl": "https://cdn.example.com/v-thumb.jpg",
                        "variants": [{"url": "https://cdn.example.com/a.mp4", "bitrate": 1, "contentType": "video/mp4"}],
                    }
                ],
            },
        }
    )

    assert info["post_id"] == "1234567890123456789"
    assert info["post_type"] == "video"
    assert info["title"] == "POV: Earth sets https://example.com/a"
    assert info["body_text"] == "POV: Earth sets https://example.com/a"
    assert info["author"] == "NASA"
    assert info["author_id"] == "42"
    assert info["author_handle"] == "nasa"
    assert info["profile_url"] == "https://x.com/nasa"
    assert info["tags"] == "earth,space"
    assert info["cover_url"] == "https://cdn.example.com/a.jpg"
    assert info["body_images"] == ["https://cdn.example.com/a.jpg"]
    assert info["body_videos"] == ["https://cdn.example.com/a.mp4"]


def test_post_info_falls_back_to_handle_in_title():
    info = XCrawler()._build_post_info(
        {"id": "1", "text": "", "user": {"username": "nasa", "displayname": ""}}
    )
    assert info["title"] == "nasa 的推文"
    assert info["post_url"] == "https://x.com/i/status/1"
    assert info["cover_url"] == ""


def test_build_reply_maps_counts():
    reply = XCrawler._build_reply(
        {
            "id": "9001",
            "text": "nice",
            "liked": 4,
            "replies": 1,
            "created_at": 1790812800,
            "user": {"id": "99", "username": "someone", "displayname": "Someone"},
        }
    )
    assert reply == {
        "id": "9001",
        "parent_id": "0",
        "text": "nice",
        "author": "Someone",
        "author_id": "99",
        "likes": 4,
        "reply_count": 1,
        "created_at": 1790812800,
    }


def test_creator_crawl_skips_retweets(monkeypatch):
    processed: list[str] = []
    keywords: list[str] = []

    class _Client:
        async def fetch_user(self, username):
            return {"id": "42", "username": "nasa", "statuses": 10}

        async def fetch_user_tweets(self, user_id, limit):
            return [
                {"id": "1", "is_retweet": False},
                {"id": "2", "is_retweet": True},
                {"id": "3", "is_retweet": False},
            ]

    crawler = XCrawler()
    crawler.client = _Client()

    async def fake_process(tweet):
        processed.append(tweet["id"])
        keywords.append(source_keyword_var.get())

    monkeypatch.setattr(crawler, "_process_tweet", fake_process)
    asyncio.run(crawler.get_creator_tweets(["@nasa"]))

    assert processed == ["1", "3"]
    assert keywords == ["@nasa", "@nasa"]


def test_search_without_keywords_does_nothing(monkeypatch):
    crawler = XCrawler()
    crawler.client = SimpleNamespace()
    monkeypatch.setattr("config.KEYWORDS", "")
    asyncio.run(crawler.search())


def test_specified_tweets_parse_then_fetch(monkeypatch):
    fetched: list[str] = []

    class _Client:
        async def fetch_tweet(self, tweet_id):
            fetched.append(tweet_id)
            return {"id": tweet_id}

    crawler = XCrawler()
    crawler.client = _Client()

    async def fake_process(tweet):
        pass

    monkeypatch.setattr(crawler, "_process_tweet", fake_process)
    asyncio.run(
        crawler.get_specified_tweets(
            ["https://x.com/nasa/status/1234567890123456789", "https://x.com/home"]
        )
    )
    assert fetched == ["1234567890123456789"]


# --------------------------------------------------------------------- 存储映射


def test_post_record_mapping(capture_store):
    source_keyword_var.set("@nasa")
    asyncio.run(
        x_store.update_x_post(
            {
                "post_id": "1234567890123456789",
                "post_url": "https://x.com/nasa/status/1234567890123456789",
                "post_type": "video",
                "title": "POV: Earth sets",
                "desc": "POV: Earth sets",
                "body_text": "POV: Earth sets",
                "created_at": 1790812800,
                "author": "NASA",
                "author_id": "42",
                "liked_count": 5,
                "comment_count": 2,
                "retweet_count": 3,
                "view_count": 100,
                "tags": "earth,space",
                "cover_url": "https://cdn.example.com/a.jpg",
            }
        )
    )

    assert len(capture_store.contents) == 1
    item = capture_store.contents[0]
    assert item["post_id"] == "1234567890123456789"
    assert item["create_time"] == 1790812800
    assert item["comment_count"] == "2"
    assert item["retweet_count"] == "3"
    assert item["view_count"] == "100"
    assert item["nickname"] == "NASA"
    assert item["creator_hash"] != "42"
    assert len(item["creator_hash"]) == 16
    assert item["source_keyword"] == "@nasa"


def test_post_record_skips_missing_id(capture_store):
    asyncio.run(x_store.update_x_post({"post_id": "", "title": "x"}))
    assert capture_store.contents == []


def test_comment_record_mapping(capture_store):
    asyncio.run(
        x_store.update_x_comment(
            "1234567890123456789",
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
    assert item["post_id"] == "1234567890123456789"
    assert item["parent_comment_id"] == "0"
    assert item["content"] == "nice shot"
    assert item["like_count"] == "4"
    assert item["sub_comment_count"] == "1"
    assert item["nickname"] == "someone"


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_x():
    import main

    assert main.CrawlerFactory.CRAWLERS["x"] is XCrawler


def test_x_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "x" in PLATFORMS
    assert PLATFORM_ALIASES["twitter"] == "x"
    assert PLATFORM_ALIASES["x"] == "x"


def test_data_api_maps_x_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("x/jsonl/posts_2026-10-30.jsonl") == "x"
    assert _platform_from_path("x/media/123/cover.jpg") == "x"


def test_platform_enum_includes_x():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.X == "x"
    assert CmdPlatformEnum.X == "x"


def test_x_is_a_no_browser_platform():
    from api.services.platform_auth import NO_BROWSER_PLATFORMS, PLATFORM_CATALOG

    assert "x" in NO_BROWSER_PLATFORMS
    assert PLATFORM_CATALOG["x"]["cookie"] is True
    assert PLATFORM_CATALOG["x"]["group"] == "foreign"


def test_x_login_cookies_are_all_required():
    from api.services.login_probe import LOGIN_COOKIE_NAMES
    from api.services.platform_auth import ALL_REQUIRED_COOKIE_PLATFORMS, _check_cookie

    assert LOGIN_COOKIE_NAMES["x"] == ("auth_token", "ct0")
    assert "x" in ALL_REQUIRED_COOKIE_PLATFORMS
    assert _check_cookie("x", {}) == "missing"
    assert _check_cookie("x", {"auth_token": "a"}) == "incomplete"
    assert _check_cookie("x", {"ct0": "c"}) == "incomplete"
    assert _check_cookie("x", {"auth_token": "a", "ct0": "c"}) == "ok"
