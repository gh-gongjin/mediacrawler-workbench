# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Facebook 支持的离线回归测试：输入解析、Cookie 登录、作品归一、存储字段映射与接入点。

这里不连 Facebook：浏览器不启动，页面取数用合成样本代替，
只验证「数据怎么进、怎么归一、怎么落」。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from base.base_crawler import AbstractStore
from media_platform.facebook import helpers
from media_platform.facebook.client import (
    LOGIN_COOKIE_HINT,
    LOGIN_REQUIRED,
    FacebookAuthError,
    FacebookClient,
)
from media_platform.facebook.core import FacebookCrawler
from media_platform.facebook.parser import (
    collect_medias,
    normalize_comment,
    normalize_post,
    parse_count,
    parse_counts,
    parse_created_at,
    post_title,
    post_type_of,
)
from store import facebook as facebook_store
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
        facebook_store.FacebookStoreFactory,
        "create_store",
        staticmethod(lambda: store),
    )
    return store


def _fake_raw(**overrides):
    raw = {
        "domId": "article-1",
        "author": "NASA",
        "authorUrl": "/NASA",
        "text": "Hello from orbit\nsecond line",
        "href": "/NASA/posts/1234567890",
        "timeText": "2 hours ago",
        "timeLabel": "2 hours ago",
        "timeTitle": "",
        "utime": "",
        "images": [
            {"src": "https://cdn.example.com/i1.jpg", "width": 640, "height": 480}
        ],
        "videos": [],
        "labels": ["126 reactions", "36 comments", "8 shares"],
        "lines": ["2 hours ago", "Hello from orbit"],
    }
    raw.update(overrides)
    return raw


# --------------------------------------------------------------------- 输入解析


@pytest.mark.parametrize(
    "value,expected",
    [
        ("NASA", "NASA"),
        ("@NASA", "NASA"),
        ("  NASA  ", "NASA"),
        ("nasa.official", "nasa.official"),
        ("https://www.facebook.com/NASA", "NASA"),
        ("https://facebook.com/NASA/", "NASA"),
        ("https://m.facebook.com/NASA", "NASA"),
        ("https://www.facebook.com/profile.php?id=100012345678901", "100012345678901"),
    ],
)
def test_normalize_page_accepts_common_forms(value, expected):
    assert helpers.normalize_page(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "https://www.facebook.com/login",
        "https://www.facebook.com/search",
        "https://example.com/NASA",
        "bad name!",
        "a" * 81,
    ],
)
def test_normalize_page_rejects_unknown_input(value):
    with pytest.raises(helpers.FacebookInputError):
        helpers.normalize_page(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        (
            "https://www.facebook.com/NASA/posts/1234567890",
            "https://www.facebook.com/NASA/posts/1234567890",
        ),
        (
            "https://www.facebook.com/watch/?v=1234567890",
            "https://www.facebook.com/watch?v=1234567890",
        ),
        (
            "https://www.facebook.com/reel/1234567890",
            "https://www.facebook.com/reel/1234567890",
        ),
        (
            "https://m.facebook.com/NASA/posts/1234567890/",
            "https://www.facebook.com/NASA/posts/1234567890",
        ),
    ],
)
def test_normalize_post_url_accepts_common_forms(value, expected):
    assert helpers.normalize_post_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "1234567890",
        "NASA",
        "https://www.facebook.com/NASA",
        "https://example.com/NASA/posts/1",
    ],
)
def test_normalize_post_url_rejects_non_post_input(value):
    with pytest.raises(helpers.FacebookInputError):
        helpers.normalize_post_url(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://www.facebook.com/NASA/posts/1234567890", "1234567890"),
        ("https://www.facebook.com/watch/?v=1234567890", "1234567890"),
        ("https://www.facebook.com/photo/?fbid=1234567890", "1234567890"),
        (
            "https://www.facebook.com/permalink.php?story_fbid=1234567890&id=1000",
            "1234567890",
        ),
        ("https://www.facebook.com/reel/pfbid0AbCdEf", "pfbid0AbCdEf"),
    ],
)
def test_extract_post_id_reads_id_from_url(value, expected):
    assert helpers.extract_post_id(value) == expected


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("NASA，esa\n@jaxa") == ["NASA", "esa", "@jaxa"]


def test_parse_cookie_string_keeps_equals_in_value():
    cookies = helpers.parse_cookie_string("c_user=1000; xs=ab=cd; broken")
    assert cookies == {"c_user": "1000", "xs": "ab=cd"}


def test_cookies_to_storage_state_uses_facebook_domain():
    state = helpers.cookies_to_storage_state({"c_user": "1000", "xs": "abc"})
    names = {item["name"] for item in state["cookies"]}
    assert names == {"c_user", "xs"}
    for item in state["cookies"]:
        assert item["domain"] == ".facebook.com"
        assert item["path"] == "/"
    assert state["origins"] == []


@pytest.mark.parametrize(
    "cookies,expected",
    [
        ({"c_user": "1000", "xs": "abc"}, True),
        ({"c_user": "1000"}, False),
        ({"xs": "abc"}, False),
        ({"datr": "x"}, False),
        ({}, False),
    ],
)
def test_has_login_cookie_requires_user_and_session(cookies, expected):
    assert helpers.has_login_cookie(cookies) is expected


def test_build_page_and_posts_url():
    assert helpers.build_page_url("NASA") == "https://www.facebook.com/NASA"
    assert helpers.build_posts_url("NASA") == "https://www.facebook.com/NASA/posts"
    assert (
        helpers.build_page_url("100012345678901")
        == "https://www.facebook.com/profile.php?id=100012345678901"
    )


def test_build_search_url_encodes_keyword():
    assert helpers.build_search_url("hello world") == (
        "https://www.facebook.com/search/posts/?q=hello%20world"
    )


def test_parse_creator_input_returns_page_kind():
    assert helpers.parse_creator_input("@NASA") == ("page", "NASA")


# --------------------------------------------------------------------- 展示规则


def test_post_title_uses_first_line_then_author():
    assert post_title("Hello\nsecond", "NASA") == "Hello"
    assert post_title("\n  \n", "NASA") == "NASA 的动态"
    assert post_title("", "") == "Facebook 动态"
    assert len(post_title("x" * 600, "NASA")) == 500


@pytest.mark.parametrize(
    "value,expected",
    [
        ("126", 126),
        ("1,234", 1234),
        ("1.2K", 1200),
        ("3M", 3000000),
        ("2.5B", 2500000000),
        ("", 0),
        ("none", 0),
    ],
)
def test_parse_count_reads_common_formats(value, expected):
    assert parse_count(value) == expected


def test_parse_counts_reads_label_wording():
    counts = parse_counts(
        ["126 reactions", "36 comments", "8 shares"],
        [],
    )
    assert counts == {"liked": 126, "comment": 36, "share": 8}


def test_parse_counts_reads_reversed_wording():
    counts = parse_counts([], ["Likes 12", "Comments 3"])
    assert counts["liked"] == 12
    assert counts["comment"] == 3


def test_parse_counts_defaults_to_zero():
    assert parse_counts([], []) == {"liked": 0, "comment": 0, "share": 0}


def test_parse_created_at_reads_absolute_dates():
    assert parse_created_at(["2026年10月30日"]) == 1793318400
    assert parse_created_at(["2026-10-30 10:20"]) == 1793355600
    assert parse_created_at(["October 30, 2026"]) == 1793318400


def test_parse_created_at_prefers_utime():
    assert parse_created_at(["2026年10月30日"], utime="1790812800") == 1790812800


def test_parse_created_at_reads_relative_time():
    reference = 1790812800
    assert parse_created_at(["2 hours ago"], now=reference) == reference - 7200
    assert parse_created_at(["2小时前"], now=reference) == reference - 7200


def test_parse_created_at_falls_back_to_reference():
    reference = 1790812800
    assert parse_created_at([""], now=reference) == reference


def test_collect_medias_lists_images_then_video():
    medias, cover = collect_medias(_fake_raw())
    assert medias == [("https://cdn.example.com/i1.jpg", "image")]
    assert cover == "https://cdn.example.com/i1.jpg"


def test_collect_medias_prefers_video_cover():
    medias, cover = collect_medias(
        _fake_raw(
            videos=[{"src": "https://cdn.example.com/v.mp4", "poster": "https://cdn.example.com/p.jpg"}]
        )
    )
    assert ("https://cdn.example.com/v.mp4", "video") in medias
    assert cover == "https://cdn.example.com/i1.jpg"


def test_post_type_of_splits_video_image_text():
    assert post_type_of([("a.mp4", "video")]) == "video"
    assert post_type_of([("a.jpg", "image")]) == "image"
    assert post_type_of([]) == "text"


def test_normalize_post_maps_fields():
    item = normalize_post(_fake_raw())
    assert item["id"] == "article-1"
    assert item["author"] == "NASA"
    assert item["author_url"] == "/NASA"
    assert item["text"] == "Hello from orbit\nsecond line"
    assert item["liked"] == 126
    assert item["comment_count"] == 36
    assert item["share_count"] == 8
    assert item["post_type"] == "image"
    assert item["cover_url"] == "https://cdn.example.com/i1.jpg"


def test_normalize_comment_maps_fields():
    comment = normalize_comment(
        {
            "id": "c-1",
            "parent_id": "0",
            "text": "nice shot",
            "author": "Someone",
            "author_id": "/someone",
            "likes": "4",
            "created_at": 1790812800,
        }
    )
    assert comment == {
        "id": "c-1",
        "parent_id": "0",
        "text": "nice shot",
        "author": "Someone",
        "author_id": "/someone",
        "likes": 4,
        "created_at": 1790812800,
    }


# --------------------------------------------------------------------- 客户端


def test_client_login_state_is_false_before_browser_starts():
    # 登录态只有在浏览器里拿到 c_user 与 xs 之后才算数
    assert FacebookClient(cookie="c_user=1000; xs=abc").is_logged_in is False
    assert FacebookClient().is_logged_in is False


def test_client_proxy_normalizes_blank():
    assert FacebookClient(proxy="  ").proxy is None
    assert FacebookClient(proxy="http://127.0.0.1:7897").proxy == "http://127.0.0.1:7897"


def test_connect_without_cookie_in_headless_reports_login_required():
    client = FacebookClient(cookie="", headless=True)
    with pytest.raises(FacebookAuthError) as info:
        asyncio.run(client.connect())
    assert str(info.value) == LOGIN_REQUIRED


def test_close_is_safe_without_browser():
    asyncio.run(FacebookClient().close())


def test_absolutize_builds_absolute_urls():
    from media_platform.facebook.client import _absolutize

    assert _absolutize("/NASA/posts/1") == "https://www.facebook.com/NASA/posts/1"
    assert _absolutize("//cdn.example.com/a.jpg") == "https://cdn.example.com/a.jpg"
    assert _absolutize("https://cdn.example.com/a.jpg") == "https://cdn.example.com/a.jpg"
    assert _absolutize("") == ""


def test_post_id_falls_back_to_stable_hash():
    from media_platform.facebook.client import FacebookClient as Client

    first = Client._post_id("", {"text": "hello"})
    second = Client._post_id("", {"text": "hello"})
    assert first == second
    assert len(first) == 16


def test_to_posts_drops_items_without_content():
    client = FacebookClient()
    posts = client._to_posts([{"text": "", "href": "", "author": ""}])
    assert posts == []


def test_to_posts_cleans_post_and_author_urls():
    client = FacebookClient()
    posts = client._to_posts(
        [
            {
                "text": "富士市",
                "href": "https://www.facebook.com/japanbangbang/posts/pfbid0AbC?__cft__[0]=x&__tn__=R",
                "author": "SUGOI JAPAN",
                "authorUrl": "https://www.facebook.com/japanbangbang/?__cft__[0]=x",
            }
        ]
    )

    assert posts[0]["url"] == "https://www.facebook.com/japanbangbang/posts/pfbid0AbC"
    assert posts[0]["author_url"] == "https://www.facebook.com/japanbangbang/"


def test_to_posts_skips_comment_articles():
    client = FacebookClient()
    posts = client._to_posts(
        [
            {"text": "main", "href": "https://www.facebook.com/NASA/posts/1"},
            {
                "text": "a comment",
                "href": "https://www.facebook.com/NASA/posts/1?comment_id=2",
            },
        ]
    )
    assert [item["text"] for item in posts] == ["main"]


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.facebook.com/photo/?fbid=1752342656900875", True),
        ("https://www.facebook.com/photo.php?fbid=1752342656900875", True),
        ("https://www.facebook.com/NASA/photos/a.1/2", True),
        ("https://www.facebook.com/NASA/posts/1234567890", False),
        ("https://www.facebook.com/watch/?v=1234567890", False),
        ("https://www.facebook.com/NASA", False),
    ],
)
def test_is_photo_permalink(url, expected):
    from media_platform.facebook.client import _is_photo_permalink

    assert _is_photo_permalink(url) is expected


@pytest.mark.parametrize(
    "href,expected",
    [
        (
            "https://www.facebook.com/NASA/posts/1234567890?__cft__[0]=abc&__tn__=R",
            "https://www.facebook.com/NASA/posts/1234567890",
        ),
        (
            "/NASA/posts/1234567890?comment_id=2&__tn__=R",
            "https://www.facebook.com/NASA/posts/1234567890",
        ),
        (
            "https://www.facebook.com/permalink.php?story_fbid=123&id=456&__tn__=R",
            "https://www.facebook.com/permalink.php?story_fbid=123&id=456",
        ),
        ("https://www.facebook.com/NASA", ""),
        ("", ""),
    ],
)
def test_canonical_post_link_strips_tracking(href, expected):
    from media_platform.facebook.client import _canonical_post_link

    assert _canonical_post_link(href) == expected


@pytest.mark.parametrize(
    "href,expected",
    [
        (
            "https://www.facebook.com/NASA/?__cft__[0]=abc&__tn__=R",
            "https://www.facebook.com/NASA/",
        ),
        (
            "https://www.facebook.com/profile.php?id=100012345678901&__tn__=R",
            "https://www.facebook.com/profile.php?id=100012345678901",
        ),
        ("https://www.facebook.com/NASA?comment_id=2", "https://www.facebook.com/NASA"),
        ("", ""),
    ],
)
def test_canonical_profile_link_strips_tracking(href, expected):
    from media_platform.facebook.client import _canonical_profile_link

    assert _canonical_profile_link(href) == expected


def test_normalize_post_fills_liked_from_action_bar():
    item = normalize_post(
        _fake_raw(
            labels=["36 comments", "174 shares"],
            statTexts=["3,265", "36", "174"],
        )
    )
    assert item["liked"] == 3265
    assert item["comment_count"] == 36
    assert item["share_count"] == 174


def test_normalize_post_ignores_action_bar_when_it_does_not_match():
    item = normalize_post(
        _fake_raw(
            labels=["36 comments", "8 shares"],
            statTexts=["12", "34", "56"],
        )
    )
    assert item["liked"] == 0


def test_prefer_articles_uses_modal_and_drops_comments():
    from media_platform.facebook.client import _prefer_articles

    feed = {"href": "https://www.facebook.com/someone/posts/9", "text": "feed", "inDialog": False}
    post = {"href": "https://www.facebook.com/NASA/posts/1", "text": "main", "inDialog": True}
    comment = {
        "href": "https://www.facebook.com/NASA/posts/1?comment_id=2",
        "text": "hi",
        "inDialog": True,
    }

    assert _prefer_articles([feed, post, comment], prefer_modal=True) == [post, comment]
    assert _prefer_articles([feed, post, comment], post_only=True) == [feed, post]
    assert _prefer_articles([feed, post, comment], prefer_modal=True, post_only=True) == [post]


def test_prefer_articles_keeps_feed_when_modal_has_only_comments():
    from media_platform.facebook.client import _prefer_articles

    feed = {"href": "https://www.facebook.com/someone/posts/9", "text": "feed", "inDialog": False}
    comment = {
        "href": "https://www.facebook.com/NASA/posts/1?comment_id=2",
        "text": "hi",
        "inDialog": True,
    }

    assert _prefer_articles([feed, comment], prefer_modal=True) == [feed, comment]


def test_fetch_comments_cleans_author_link():
    client = FacebookClient()
    raws = [
        {
            "href": "https://www.facebook.com/someone/posts/1?comment_id=2",
            "author": "Someone",
            "authorUrl": "https://www.facebook.com/someone?comment_id=2&__cft__[0]=x",
            "text": "nice shot",
        }
    ]

    async def fake_collect(url, limit, max_scrolls=8, prefer_modal=False):
        return raws

    client._collect = fake_collect
    comments = asyncio.run(client.fetch_comments("https://www.facebook.com/NASA/posts/1", 5))

    assert comments[0]["author_id"] == "https://www.facebook.com/someone"


def test_fetch_comments_skips_post_article():
    client = FacebookClient()
    raws = [
        {"href": "https://www.facebook.com/NASA/posts/1", "author": "NASA", "text": "main"},
        {
            "href": "https://www.facebook.com/someone/posts/1?comment_id=2",
            "author": "Someone",
            "text": "nice shot",
        },
        {
            "href": "https://www.facebook.com/other/posts/1?comment_id=3",
            "author": "Other",
            "text": "second",
        },
    ]

    async def fake_collect(url, limit, max_scrolls=8, prefer_modal=False):
        assert url == "https://www.facebook.com/NASA/posts/1"
        assert prefer_modal is True
        return raws

    client._collect = fake_collect
    comments = asyncio.run(
        client.fetch_comments("https://www.facebook.com/NASA/posts/1", 10)
    )

    assert [item["text"] for item in comments] == ["nice shot", "second"]


def test_fetch_post_resolves_photo_permalink_first():
    client = FacebookClient()
    resolved = "https://www.facebook.com/NASA/posts/1234567890"
    calls: list[tuple] = []

    async def fake_resolve(url):
        calls.append(("resolve", url))
        return resolved

    async def fake_collect(url, limit, max_scrolls=15, prefer_modal=False, post_only=False):
        calls.append(("collect", url, prefer_modal, post_only))
        return [
            {
                "href": resolved,
                "author": "SUGOI JAPAN",
                "text": "靜岡縣富士市本市場／本市場町的市區幹道。",
                "images": [{"src": "https://cdn.example.com/main.jpg", "width": 1080, "height": 1440}],
            }
        ]

    client._resolve_post_permalink = fake_resolve
    client._collect = fake_collect
    post = asyncio.run(
        client.fetch_post("https://www.facebook.com/photo/?fbid=1752342656900875")
    )

    assert calls == [
        ("resolve", "https://www.facebook.com/photo/?fbid=1752342656900875"),
        ("collect", resolved, True, True),
    ]
    assert post["author"] == "SUGOI JAPAN"
    assert post["url"] == resolved
    assert post["cover_url"] == "https://cdn.example.com/main.jpg"


def test_fetch_post_reports_unresolved_photo_permalink():
    client = FacebookClient()

    async def fake_resolve(url):
        return ""

    client._resolve_post_permalink = fake_resolve
    with pytest.raises(Exception) as info:
        asyncio.run(
            client.fetch_post("https://www.facebook.com/photo/?fbid=1752342656900875")
        )
    assert "无法定位照片所属的帖子" in str(info.value)


# --------------------------------------------------------------------- 核心映射


def test_post_info_is_built_from_normalized_item():
    item = normalize_post(_fake_raw())
    item["url"] = "https://www.facebook.com/NASA/posts/1234567890"
    info = FacebookCrawler()._build_post_info(item)

    assert info["post_id"] == "article-1"
    assert info["post_url"] == "https://www.facebook.com/NASA/posts/1234567890"
    assert info["post_type"] == "image"
    assert info["title"] == "Hello from orbit"
    assert info["body_text"] == "Hello from orbit\nsecond line"
    assert info["author"] == "NASA"
    assert info["author_id"] == "/NASA"
    assert info["created_at"] > 0
    assert info["liked_count"] == 126
    assert info["comment_count"] == 36
    assert info["share_count"] == 8
    assert info["cover_url"] == "https://cdn.example.com/i1.jpg"
    assert info["body_images"] == ["https://cdn.example.com/i1.jpg"]
    assert info["body_videos"] == []


def test_build_comment_maps_counts():
    comment = FacebookCrawler._build_comment(
        {
            "id": "c-1",
            "parent_id": "0",
            "text": "nice shot",
            "author": "Someone",
            "author_id": "/someone",
            "likes": 4,
            "created_at": 1790812800,
        }
    )
    assert comment == {
        "id": "c-1",
        "parent_id": "0",
        "text": "nice shot",
        "author": "Someone",
        "author_id": "/someone",
        "likes": 4,
        "reply_count": 0,
        "created_at": 1790812800,
    }


def test_creator_crawl_sets_keyword_and_processes_items(monkeypatch):
    processed: list[str] = []
    keywords: list[str] = []

    class _Client:
        async def fetch_page_posts(self, page, limit):
            assert page == "NASA"
            return [{"id": "1"}, {"id": "2"}]

    crawler = FacebookCrawler()
    crawler.client = _Client()

    async def fake_process(item):
        processed.append(item["id"])
        keywords.append(source_keyword_var.get())

    monkeypatch.setattr(crawler, "_process_post", fake_process)
    asyncio.run(crawler.get_creator_posts(["@NASA"]))

    assert processed == ["1", "2"]
    assert keywords == [
        "https://www.facebook.com/NASA",
        "https://www.facebook.com/NASA",
    ]


def test_specified_posts_skip_non_url_input(monkeypatch):
    fetched: list[str] = []

    class _Client:
        async def fetch_post(self, url):
            fetched.append(url)
            return {"id": "1"}

    crawler = FacebookCrawler()
    crawler.client = _Client()

    async def fake_process(item):
        pass

    monkeypatch.setattr(crawler, "_process_post", fake_process)
    asyncio.run(crawler.get_specified_posts(["1234567890", "https://www.facebook.com/NASA/posts/1"]))

    assert fetched == ["https://www.facebook.com/NASA/posts/1"]


def test_start_without_cookie_in_headless_logs_and_stops(monkeypatch, caplog):
    monkeypatch.setattr("config.CRAWLER_TYPE", "search")
    monkeypatch.setattr("config.COOKIES", "")
    monkeypatch.setattr("config.HEADLESS", True)
    stops: list[tuple[str, str]] = []

    async def fake_stop_reason(reason: str, detail: str = "") -> None:
        stops.append((reason, detail))

    monkeypatch.setattr("media_platform.facebook.core.set_stop_reason", fake_stop_reason)

    with caplog.at_level("ERROR", logger="media-workbench"):
        asyncio.run(FacebookCrawler().start())

    assert LOGIN_REQUIRED in caplog.text
    # 登录墙不是「采完了没结果」，要落成失败原因
    assert stops and stops[0][0] == "login_required"
    # 说明只留补救办法，不把整句错误再抄一遍
    assert stops[0][1] == LOGIN_COOKIE_HINT
    assert LOGIN_REQUIRED not in stops[0][1]


def test_creator_page_failure_is_recorded_as_failed_target(monkeypatch):
    failures: list[tuple[str, str, str]] = []

    async def fake_record_failure(target: str, reason: str, detail: str = "") -> None:
        failures.append((target, reason, detail))

    class _Client:
        async def fetch_page_posts(self, page, limit):
            raise FacebookAuthError("登录 Cookie 已失效")

    monkeypatch.setattr(
        "media_platform.facebook.core.record_failure", fake_record_failure
    )
    crawler = FacebookCrawler()
    crawler.client = _Client()

    asyncio.run(crawler.get_creator_posts(["NASA"]))

    assert failures == [("NASA", "login_required", "登录 Cookie 已失效")]


def test_unparsable_post_input_is_recorded_as_unparsed(monkeypatch):
    failures: list[tuple[str, str, str]] = []

    async def fake_record_failure(target: str, reason: str, detail: str = "") -> None:
        failures.append((target, reason, detail))

    monkeypatch.setattr(
        "media_platform.facebook.core.record_failure", fake_record_failure
    )
    crawler = FacebookCrawler()
    crawler.client = SimpleNamespace()

    asyncio.run(crawler.get_specified_posts(["不是链接"]))

    assert failures and failures[0][1] == "unparsed"
    assert failures[0][0] == "不是链接"


def test_resolve_videos_prefers_direct_url(monkeypatch):
    resolved: dict = {}

    async def fake_resolve(url, cookies=None, proxy=""):
        resolved["url"] = url
        return {"url": "https://cdn.example.com/direct.mp4"}

    monkeypatch.setattr("media_platform.facebook.core.resolve_video", fake_resolve)
    crawler = FacebookCrawler()
    crawler.client = SimpleNamespace(proxy=None)

    videos = asyncio.run(
        crawler._resolve_videos(
            {"post_url": "https://www.facebook.com/NASA/posts/1"},
            ["https://cdn.example.com/page.mp4"],
        )
    )

    assert videos == ["https://cdn.example.com/direct.mp4"]
    assert resolved["url"] == "https://www.facebook.com/NASA/posts/1"


def test_resolve_videos_falls_back_to_page_url(monkeypatch):
    async def fake_resolve(url, cookies=None, proxy=""):
        return {}

    monkeypatch.setattr("media_platform.facebook.core.resolve_video", fake_resolve)
    crawler = FacebookCrawler()
    crawler.client = SimpleNamespace(proxy=None)

    videos = asyncio.run(
        crawler._resolve_videos(
            {"post_url": "https://www.facebook.com/NASA/posts/1"},
            ["https://cdn.example.com/page.mp4"],
        )
    )

    assert videos == ["https://cdn.example.com/page.mp4"]


# --------------------------------------------------------------------- 存储映射


def test_post_record_mapping(capture_store):
    source_keyword_var.set("https://www.facebook.com/NASA")
    asyncio.run(
        facebook_store.update_facebook_post(
            {
                "post_id": "1234567890",
                "post_url": "https://www.facebook.com/NASA/posts/1234567890",
                "post_type": "video",
                "title": "Hello from orbit",
                "desc": "Hello from orbit",
                "body_text": "Hello from orbit",
                "created_at": 1790812800,
                "author": "NASA",
                "author_id": "/NASA",
                "liked_count": 126,
                "comment_count": 36,
                "share_count": 8,
                "view_count": 0,
                "tags": "",
                "cover_url": "https://cdn.example.com/i1.jpg",
            }
        )
    )

    assert len(capture_store.contents) == 1
    item = capture_store.contents[0]
    assert item["post_id"] == "1234567890"
    assert item["create_time"] == 1790812800
    assert item["comment_count"] == "36"
    assert item["share_count"] == "8"
    assert item["nickname"] == "NASA"
    assert item["creator_hash"] != "/NASA"
    assert len(item["creator_hash"]) == 16
    assert item["source_keyword"] == "https://www.facebook.com/NASA"


def test_post_record_skips_missing_id(capture_store):
    asyncio.run(facebook_store.update_facebook_post({"post_id": "", "title": "x"}))
    assert capture_store.contents == []


def test_comment_record_mapping(capture_store):
    asyncio.run(
        facebook_store.update_facebook_comment(
            "1234567890",
            {
                "id": "c-1",
                "parent_id": "0",
                "text": "nice shot",
                "author": "someone",
                "author_id": "/someone",
                "likes": 4,
                "reply_count": 1,
                "created_at": 1790812800,
            },
        )
    )

    assert len(capture_store.comments) == 1
    item = capture_store.comments[0]
    assert item["comment_id"] == "c-1"
    assert item["post_id"] == "1234567890"
    assert item["parent_comment_id"] == "0"
    assert item["content"] == "nice shot"
    assert item["like_count"] == "4"
    assert item["sub_comment_count"] == "1"
    assert item["nickname"] == "someone"


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_facebook():
    import main

    assert main.CrawlerFactory.CRAWLERS["fb"] is FacebookCrawler


def test_facebook_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "fb" in PLATFORMS
    assert PLATFORM_ALIASES["facebook"] == "fb"
    assert PLATFORM_ALIASES["fb"] == "fb"


def test_data_api_maps_facebook_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("fb/jsonl/posts_2026-10-30.jsonl") == "fb"
    assert _platform_from_path("facebook/media/1234567890/cover.jpg") == "fb"


def test_platform_enum_includes_facebook():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.FACEBOOK == "fb"
    assert CmdPlatformEnum.FACEBOOK == "fb"


def test_facebook_platform_auth_entry():
    from api.services.platform_auth import ALL_REQUIRED_COOKIE_PLATFORMS, PLATFORM_CATALOG

    assert PLATFORM_CATALOG["fb"]["cookie"] is True
    assert PLATFORM_CATALOG["fb"]["scan"] is True
    assert PLATFORM_CATALOG["fb"]["domain"] == "facebook.com"
    assert PLATFORM_CATALOG["fb"]["group"] == "foreign"
    assert "fb" in ALL_REQUIRED_COOKIE_PLATFORMS


def test_facebook_login_cookie_check():
    from api.services.login_probe import LOGIN_COOKIE_NAMES
    from api.services.platform_auth import _check_cookie

    assert LOGIN_COOKIE_NAMES["fb"] == ("c_user", "xs")
    assert _check_cookie("fb", {}) == "missing"
    assert _check_cookie("fb", {"c_user": "1000"}) == "incomplete"
    assert _check_cookie("fb", {"c_user": "1000", "xs": "abc"}) == "ok"
