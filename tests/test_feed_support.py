# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""RSS 订阅源支持的离线回归测试：地址规整、XML 解析、重试策略、存储字段映射、接入点。

tests/fixtures/feed/*.xml 为按 RSS 2.0 / RSS 1.0 / Atom 结构手写的合成样本，
不含任何真实站点、账号或文章。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from base.base_crawler import AbstractStore
from media_platform.feed import helpers, parser
from media_platform.feed.client import FeedClient, FeedFetchError
from media_platform.feed.core import FeedCrawler
from store import feed as feed_store
from var import source_keyword_var

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "feed"


def _load(name: str) -> str:
    return (FIXTURE_DIR / name).read_text(encoding="utf-8")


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


class _FakeResponse:
    def __init__(self, status_code: int, content: bytes = b""):
        self.status_code = status_code
        self.content = content


# --------------------------------------------------------------------- 输入解析


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://example.com/feed.xml", "https://example.com/feed.xml"),
        ("example.com/feed.xml", "https://example.com/feed.xml"),
        ("HTTP://Example.com/Feed", "http://example.com/Feed"),
        ("https://example.com", "https://example.com/"),
        ("https://example.com/feed.xml#frag", "https://example.com/feed.xml"),
        ("<https://example.com/feed.xml>", "https://example.com/feed.xml"),
    ],
)
def test_normalize_feed_url_accepts_common_forms(value, expected):
    assert helpers.normalize_feed_url(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "   ", "ftp://example.com/feed.xml", "file:///etc/passwd", "https://"],
)
def test_normalize_feed_url_rejects_unsupported_input(value):
    with pytest.raises(helpers.FeedInputError):
        helpers.normalize_feed_url(value)


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("a, b，c\nd") == ["a", "b", "c", "d"]


def test_strip_html_keeps_text_only():
    assert helpers.strip_html("<p>hello</p>\n\n") == "hello"
    assert helpers.strip_html("<script>bad()</script><p>ok</p>") == "ok"


def test_parse_datetime_accepts_rfc822_and_iso8601():
    assert helpers.parse_datetime("Tue, 29 Oct 2026 08:30:00 +0000") == 1793262600
    assert helpers.parse_datetime("2026-10-27T10:15:00Z") == 1793096100
    assert helpers.parse_datetime("not a date") == 0
    assert helpers.parse_datetime("") == 0


def test_clean_author_strips_the_mail_form():
    assert helpers.clean_author("someone@example.com (Sample Author)") == "Sample Author"
    assert helpers.clean_author("someone@example.com") == ""
    assert helpers.clean_author("Sample Author") == "Sample Author"


# --------------------------------------------------------------------- 解析器


def test_parse_rss2_document():
    document = parser.parse_feed_document(_load("rss2.xml"), source_url="https://example.com/feed")

    assert document["title"] == "示例工程通讯"
    assert document["link"] == "https://example.com/feed"
    assert document["cover_url"] == "https://example.com/cover.png"
    assert len(document["entries"]) == 2

    first = document["entries"][0]
    assert first["title"] == "第一条示例条目"
    assert first["link"] == "https://example.com/posts/1"
    assert first["guid"] == "urn:example:post:1"
    assert first["author"] == "sample_writer"
    assert first["published_at"] == 1793262600
    assert first["categories"] == ["工程", "测试"]
    assert "加粗" in first["summary"]
    assert "正文第一段。" in first["content"]
    assert ("https://example.com/media/1.png", "image") in first["media"]
    assert ("https://example.com/media/1-clip.mp4", "video") in first["media"]


def test_rss2_entry_without_content_falls_back_to_summary():
    document = parser.parse_feed_document(_load("rss2.xml"))

    second = document["entries"][1]
    assert second["author"] == "Sample Author"
    assert second["content"] == second["summary"] == "只有摘要，没有正文"


def test_parse_atom_document():
    document = parser.parse_feed_document(_load("atom.xml"), source_url="https://example.org/atom")

    assert document["title"] == "示例 Atom 订阅"
    assert document["link"] == "https://example.org/atom"
    assert len(document["entries"]) == 2

    first = document["entries"][0]
    assert first["title"] == "Atom 条目一"
    assert first["link"] == "https://example.org/entries/1"
    assert first["author"] == "sample_atom_writer"
    assert first["published_at"] == 1793096100
    assert first["categories"] == ["atom"]
    assert first["content"] == "Atom 正文"
    assert ("https://example.org/media/entry-1.jpg", "image") in first["media"]


def test_parse_rss1_rdf_document():
    document = parser.parse_feed_document(_load("rdf.xml"), source_url="https://example.net/feed")

    assert document["title"] == "示例 RSS 1.0 订阅"
    assert len(document["entries"]) == 1

    entry = document["entries"][0]
    assert entry["title"] == "RDF 条目一"
    assert entry["link"] == "https://example.net/posts/1"
    assert entry["author"] == "sample_rdf_writer"
    assert entry["published_at"] == 1792929600
    assert entry["categories"] == ["rdf"]


def test_entry_id_is_stable_across_parses():
    first = parser.parse_feed_document(_load("rss2.xml"))["entries"]
    second = parser.parse_feed_document(_load("rss2.xml"))["entries"]

    assert [entry["id"] for entry in first] == [entry["id"] for entry in second]
    assert all(len(entry["id"]) == 40 for entry in first)
    assert first[0]["id"] != first[1]["id"]


def test_parse_rejects_non_feed_documents():
    with pytest.raises(parser.FeedParseError):
        parser.parse_feed_document(_load("not_a_feed.html"))
    with pytest.raises(parser.FeedParseError):
        parser.parse_feed_document("<rss><channel><title>未闭合")
    with pytest.raises(parser.FeedParseError):
        parser.parse_feed_document("")


def test_entry_display_title_falls_back_to_body_then_feed_title():
    assert parser.entry_display_title({"title": "标题"}, "频道") == "标题"
    assert parser.entry_display_title({"content": "正文第一行\n第二行"}, "频道") == "正文第一行"
    assert parser.entry_display_title({}, "频道") == "频道"


# --------------------------------------------------------------------- 客户端


def test_fetch_error_is_raised_for_client_errors():
    client = FeedClient(min_interval=0)

    async def fake_get(url):
        return _FakeResponse(404)

    client._client.get = fake_get
    with pytest.raises(FeedFetchError):
        asyncio.run(client.fetch_feed("https://example.com/missing.xml"))


def test_server_errors_are_retried_then_reported():
    client = FeedClient(min_interval=0)
    calls = []

    async def fake_get(url):
        calls.append(url)
        return _FakeResponse(503)

    client._client.get = fake_get

    async def no_sleep(_seconds):
        return None

    import media_platform.feed.client as client_module

    original_sleep = client_module.asyncio.sleep
    client_module.asyncio.sleep = no_sleep
    try:
        with pytest.raises(FeedFetchError):
            asyncio.run(client.fetch_feed("https://example.com/feed.xml"))
    finally:
        client_module.asyncio.sleep = original_sleep

    assert len(calls) == 3


def test_fetch_feed_parses_the_response_body():
    client = FeedClient(min_interval=0)

    async def fake_get(url):
        return _FakeResponse(200, _load("rss2.xml").encode("utf-8"))

    client._client.get = fake_get
    document = asyncio.run(client.fetch_feed("https://example.com/feed"))

    assert document["url"] == "https://example.com/feed"
    assert document["title"] == "示例工程通讯"
    assert len(document["entries"]) == 2


def test_invalid_xml_surfaces_as_fetch_error():
    client = FeedClient(min_interval=0)

    async def fake_get(url):
        return _FakeResponse(200, b"<html>not a feed</html>")

    client._client.get = fake_get
    with pytest.raises(FeedFetchError):
        asyncio.run(client.fetch_feed("https://example.com/feed"))


# --------------------------------------------------------------------- 采集器


def test_entry_info_is_built_from_the_parsed_document():
    document = parser.parse_feed_document(_load("rss2.xml"), source_url="https://example.com/feed")

    info = FeedCrawler()._build_entry_info(
        document["entries"][0], document=document, source_url="https://example.com/feed"
    )

    assert len(info["post_id"]) == 40
    assert info["post_url"] == "https://example.com/posts/1"
    assert info["post_type"] == "article"
    assert info["title"] == "第一条示例条目"
    assert info["author"] == "sample_writer"
    assert info["author_id"] == "sample_writer"
    assert info["created_at"] == 1793262600
    assert info["tags"] == "工程,测试"
    assert info["cover_url"] == "https://example.com/media/1.png"
    assert info["body_images"] == ["https://example.com/media/1.png"]
    assert info["body_videos"] == ["https://example.com/media/1-clip.mp4"]
    assert info["feed_url"] == "https://example.com/feed"


def test_entry_without_author_falls_back_to_the_feed():
    document = parser.parse_feed_document(_load("atom.xml"), source_url="https://example.org/atom")
    entry = document["entries"][1]
    entry["author"] = ""

    info = FeedCrawler()._build_entry_info(
        entry, document=document, source_url="https://example.org/atom"
    )

    assert info["author"] == "示例 Atom 订阅"
    assert info["author_id"] == "https://example.org/atom"


def test_audio_enclosures_are_skipped():
    entry = {
        "id": "x" * 40,
        "title": "带音频的条目",
        "link": "https://example.com/posts/9",
        "summary": "",
        "content": "",
        "author": "sample_writer",
        "published_at": 0,
        "categories": [],
        "media": [
            ("https://example.com/media/a.mp3", "audio"),
            ("https://example.com/media/b.png", "image"),
        ],
    }

    assert FeedCrawler._extract_medias(entry) == [("https://example.com/media/b.png", "image")]


def test_creator_mode_collects_every_feed(monkeypatch):
    crawler = FeedCrawler()
    collected = []

    async def fake_collect_feed(*, url, limit):
        collected.append({"url": url, "limit": limit})

    crawler._collect_feed = fake_collect_feed

    import config

    original_max = config.CRAWLER_MAX_NOTES_COUNT
    try:
        config.CRAWLER_MAX_NOTES_COUNT = 5
        asyncio.run(crawler.get_creator_feeds(["example.com/feed.xml", "https://example.net/rss"]))
    finally:
        config.CRAWLER_MAX_NOTES_COUNT = original_max

    assert collected == [
        {"url": "https://example.com/feed.xml", "limit": 5},
        {"url": "https://example.net/rss", "limit": 5},
    ]


def test_invalid_feed_url_is_skipped(monkeypatch):
    crawler = FeedCrawler()
    collected = []

    async def fake_collect_feed(*, url, limit):
        collected.append(url)

    crawler._collect_feed = fake_collect_feed

    asyncio.run(crawler.get_creator_feeds(["ftp://example.com/feed.xml", "https://example.com/ok.xml"]))

    assert collected == ["https://example.com/ok.xml"]


def test_collect_feed_stops_at_the_limit(monkeypatch):
    crawler = FeedCrawler()
    document = parser.parse_feed_document(_load("rss2.xml"), source_url="https://example.com/feed")

    async def fake_fetch_feed(url):
        return document

    processed = []

    async def fake_process_entry(entry, *, document, source_url):
        processed.append(entry["id"])

    crawler.client = FeedClient(min_interval=0)
    crawler.client.fetch_feed = fake_fetch_feed
    crawler._process_entry = fake_process_entry

    import config

    original_max = config.CRAWLER_MAX_NOTES_COUNT
    try:
        config.CRAWLER_MAX_NOTES_COUNT = 1
        asyncio.run(crawler._collect_feed(url="https://example.com/feed", limit=1))
    finally:
        config.CRAWLER_MAX_NOTES_COUNT = original_max

    assert len(processed) == 1


def test_launch_browser_is_not_supported():
    with pytest.raises(NotImplementedError):
        asyncio.run(FeedCrawler().launch_browser())


# --------------------------------------------------------------------- 存储


def test_post_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        feed_store.FeedStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    source_keyword_var.set("https://example.com/feed")

    asyncio.run(
        feed_store.update_feed_post(
            {
                "post_id": "a" * 40,
                "post_url": "https://example.com/posts/1",
                "post_type": "article",
                "title": "示例条目",
                "desc": "示例摘要",
                "body_text": "示例正文",
                "created_at": 1793262600,
                "author": "sample_writer",
                "author_id": "sample_writer",
                "liked_count": 0,
                "comment_count": 0,
                "tags": "工程,测试",
                "cover_url": "https://example.com/media/1.png",
                "feed_url": "https://example.com/feed",
            }
        )
    )

    assert len(capture.contents) == 1
    record = capture.contents[0]
    assert record["post_id"] == "a" * 40
    assert record["post_type"] == "article"
    assert record["create_time"] == 1793262600
    assert record["comment_count"] == "0"
    assert record["source_keyword"] == "https://example.com/feed"
    assert record["nickname"] == "sample_writer"
    assert len(record["creator_hash"]) == 16


def test_post_record_uses_the_feed_url_when_the_author_is_missing(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        feed_store.FeedStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(
        feed_store.update_feed_post(
            {
                "post_id": "b" * 40,
                "post_url": "https://example.com/posts/2",
                "author": "",
                "author_id": "",
                "feed_url": "https://example.com/feed",
            }
        )
    )

    assert len(capture.contents) == 1
    assert len(capture.contents[0]["creator_hash"]) == 16


def test_post_record_skips_missing_id(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        feed_store.FeedStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(feed_store.update_feed_post({"title": "no id"}))

    assert capture.contents == []


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_feed():
    import main

    assert "feed" in main.CrawlerFactory.CRAWLERS


def test_feed_is_registered_as_a_data_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "feed" in PLATFORMS
    assert PLATFORM_ALIASES["feed"] == "feed"
    assert PLATFORM_ALIASES["rss"] == "feed"


def test_platform_enum_includes_feed():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.FEED == "feed"
    assert CmdPlatformEnum.FEED == "feed"


def test_feed_is_a_no_browser_platform():
    from api.services.platform_auth import NO_BROWSER_PLATFORMS

    assert "feed" in NO_BROWSER_PLATFORMS


def test_feed_runs_are_recorded_without_comments():
    """订阅源没有评论区，运行记录不能承诺评论数。"""
    from api.schemas.crawler import (
        CrawlerStartRequest,
        CrawlerTypeEnum,
        LoginTypeEnum,
        PlatformEnum,
    )
    from api.services.crawler_manager import CrawlerManager

    request = CrawlerStartRequest(
        platform=PlatformEnum.FEED,
        login_type=LoginTypeEnum.QRCODE,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="https://example.com/feed.xml",
        enable_comments=True,
        max_comments_count=10,
    )

    progress = CrawlerManager()._build_progress(request)

    assert progress["targets"]["comments_enabled"] is False
    assert progress["targets"]["max_comments"] == 0
    assert progress["targets"]["max_comments_per_content"] == 0


def test_feed_crawler_command_disables_comments():
    from api.schemas.crawler import (
        CrawlerStartRequest,
        CrawlerTypeEnum,
        LoginTypeEnum,
        PlatformEnum,
    )
    from api.services.crawler_manager import CrawlerManager

    request = CrawlerStartRequest(
        platform=PlatformEnum.FEED,
        login_type=LoginTypeEnum.QRCODE,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="https://example.com/feed.xml",
        enable_comments=True,
    )

    command = CrawlerManager()._build_command(request, False)

    index = command.index("--get_comment")
    assert command[index + 1] == "false"
