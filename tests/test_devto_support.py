# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Dev.to 支持的离线回归测试：输入解析、翻页参数、评论父链、存储字段映射。

tests/fixtures/devto/*.json 按真实 Forem 响应的字段结构生成，内容为合成样本，
不含任何真实账号或文章。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from base.base_crawler import AbstractStore
from media_platform.devto import helpers
from media_platform.devto.client import DevToClient, DevToFetchError, flatten_comments
from media_platform.devto.core import DevToCrawler
from store import devto as devto_store
from var import source_keyword_var

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "devto"


def _load(name: str):
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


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


# --------------------------------------------------------------------- 输入解析


@pytest.mark.parametrize(
    "value,expected",
    [
        ("ben", "ben"),
        ("@ben", "ben"),
        ("Ben", "ben"),
        ("https://dev.to/ben", "ben"),
        ("https://dev.to/ben/", "ben"),
    ],
)
def test_parse_username_accepts_common_forms(value, expected):
    assert helpers.parse_username(value) == expected


def test_parse_username_rejects_unknown_input():
    with pytest.raises(helpers.DevToInputError):
        helpers.parse_username("https://example.com/ben")
    with pytest.raises(helpers.DevToInputError):
        helpers.parse_username("")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("4922227", ("id", "4922227")),
        ("https://dev.to/ben/some-slug", ("url", "https://dev.to/ben/some-slug")),
    ],
)
def test_parse_article_input_accepts_common_forms(value, expected):
    assert helpers.parse_article_input(value) == expected


def test_parse_article_input_rejects_unknown_input():
    with pytest.raises(helpers.DevToInputError):
        helpers.parse_article_input("https://example.com/ben/some-slug")
    with pytest.raises(helpers.DevToInputError):
        helpers.parse_article_input("https://dev.to/ben")
    with pytest.raises(helpers.DevToInputError):
        helpers.parse_article_input("")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("python", "python"),
        ("#python", "python"),
        ("web development", "web-development"),
        ("#WebDev", "webdev"),
    ],
)
def test_parse_tag_normalizes_to_devto_tag(value, expected):
    assert helpers.parse_tag(value) == expected


def test_parse_tag_rejects_unknown_input():
    with pytest.raises(helpers.DevToInputError):
        helpers.parse_tag("")
    with pytest.raises(helpers.DevToInputError):
        helpers.parse_tag("a" * 60)


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("a, b，c\nd") == ["a", "b", "c", "d"]


def test_markdown_to_text_drops_markup():
    text = helpers.markdown_to_text(
        "# Title\n\n```python\nprint(1)\n```\n\n![img](https://example.com/a.png)\n\nBody **text**"
    )
    assert "print(1)" not in text
    assert "example.com" not in text
    assert "Title" in text and "Body text" in text


def test_strip_html_keeps_text_only():
    assert helpers.strip_html("<p>hello</p>\n\n") == "hello"


def test_strip_html_keeps_image_alt_text():
    """Dev.to 的评论常是"只有一张图"，剥标签后要留下 alt 文字而不是空串。"""
    payload = _load("comments.json")
    image_only = payload[2]["body_html"]

    assert helpers.strip_html(image_only) == "name a private key"
    assert helpers.strip_html("<img src='x.png' alt=''>") == "[图片]"


def test_iso_to_timestamp_returns_epoch_seconds():
    assert helpers.iso_to_timestamp("2026-10-20T08:00:00Z") == 1792483200
    assert helpers.iso_to_timestamp("") == 0
    assert helpers.iso_to_timestamp("not a date") == 0


# --------------------------------------------------------------------- 客户端


def test_list_articles_sends_tag_and_one_based_page():
    client = DevToClient(min_interval=0)
    captured = {}

    async def fake_request(path, params):
        captured["path"] = path
        captured["params"] = params
        return []

    client._request = fake_request
    asyncio.run(client.list_articles(tag="python", page=1, per_page=30))

    assert captured["path"] == "/api/articles"
    assert captured["params"]["tag"] == "python"
    assert captured["params"]["page"] == 1
    assert captured["params"]["per_page"] == 30
    assert "username" not in captured["params"]


def test_list_articles_never_requests_page_zero():
    """接口把 page=0 当成第一页，页码要自己兜住。"""
    client = DevToClient(min_interval=0)
    captured = {}

    async def fake_request(path, params):
        captured["params"] = params
        return []

    client._request = fake_request
    asyncio.run(client.list_articles(username="ben", page=0))

    assert captured["params"]["page"] == 1


def test_get_comments_uses_article_id_parameter():
    client = DevToClient(min_interval=0)
    captured = {}

    async def fake_request(path, params):
        captured["path"] = path
        captured["params"] = params
        return []

    client._request = fake_request
    asyncio.run(client.get_comments("1000001"))

    assert captured["path"] == "/api/comments"
    assert captured["params"]["a_id"] == "1000001"


def test_resolve_article_id_reads_the_page_html():
    client = DevToClient(min_interval=0)

    async def fake_text(url):
        return '<article data-article-id="4922227" class="crayons-article"></article>'

    client._request_text = fake_text
    assert asyncio.run(client.resolve_article_id("https://dev.to/ben/some-slug")) == "4922227"


def test_resolve_article_id_fails_when_id_is_absent():
    client = DevToClient(min_interval=0)

    async def fake_text(url):
        return "<html><body>nothing here</body></html>"

    client._request_text = fake_text
    with pytest.raises(DevToFetchError):
        asyncio.run(client.resolve_article_id("https://dev.to/ben/some-slug"))


def test_fetch_error_is_raised_for_http_failures():
    client = DevToClient(min_interval=0)

    async def failing(path, params):
        raise DevToFetchError("boom")

    client._request = failing
    with pytest.raises(DevToFetchError):
        asyncio.run(client.get_user("ben"))


# --------------------------------------------------------------------- 评论树


def test_flatten_comments_derives_parent_from_children():
    payload = _load("comments.json")
    comments = flatten_comments(payload, max_depth=3)

    assert comments, "样本里应该有评论"
    roots = [c for c in comments if c["parent_id"] == "0"]
    assert len(roots) == 3
    known = {c["id"] for c in comments}
    assert all(c["parent_id"] == "0" or c["parent_id"] in known for c in comments)
    assert all(c["text"] for c in comments)


def test_flatten_comments_respects_depth_limit():
    payload = _load("comments.json")

    shallow = flatten_comments(payload, max_depth=1)
    deep = flatten_comments(payload, max_depth=3)

    assert len(shallow) < len(deep)
    assert all(c["parent_id"] == "0" for c in shallow)


def test_flatten_comments_handles_empty_payload():
    assert flatten_comments([]) == []
    assert flatten_comments(None) == []


# --------------------------------------------------------------------- 记录映射


def test_post_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        devto_store.DevToStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    source_keyword_var.set("sample")

    asyncio.run(
        devto_store.update_devto_post(
            {
                "post_id": "1000001",
                "post_url": "https://dev.to/sample_author/sample-article-1",
                "post_type": "article",
                "title": "Sample article",
                "desc": "Sample description",
                "body_text": "Sample body",
                "created_at": 1792483200,
                "author": "sample_author",
                "author_id": "100001",
                "liked_count": 12,
                "comment_count": 4,
                "reading_time": 3,
                "tags": "python,tutorial",
                "cover_url": "https://example.com/cover.jpg",
            }
        )
    )

    assert len(capture.contents) == 1
    record = capture.contents[0]
    assert record["post_id"] == "1000001"
    assert record["create_time"] == 1792483200
    assert record["liked_count"] == 12
    assert record["comment_count"] == "4"
    assert record["reading_time"] == 3
    assert record["source_keyword"] == "sample"
    assert record["nickname"] == "sample_author"
    assert len(record["creator_hash"]) == 16


def test_post_record_skips_missing_id(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        devto_store.DevToStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(devto_store.update_devto_post({"title": "no id"}))

    assert capture.contents == []


def test_comment_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        devto_store.DevToStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(
        devto_store.update_devto_comment(
            "1000001",
            {
                "id": "smp001",
                "parent_id": "0",
                "text": "a comment",
                "author": "sample_user1",
                "author_id": "200001",
                "like_count": 0,
                "reply_count": 2,
                "created_at": 1792563600,
            },
        )
    )

    assert len(capture.comments) == 1
    record = capture.comments[0]
    assert record["comment_id"] == "smp001"
    assert record["post_id"] == "1000001"
    assert record["parent_comment_id"] == "0"
    assert record["like_count"] == "0"
    assert record["sub_comment_count"] == "2"
    assert record["create_time"] == 1792563600
    assert record["nickname"] == "sample_user1"


# --------------------------------------------------------------------- 采集器


def test_article_info_is_built_from_api_payload():
    payload = _load("article.json")

    info = DevToCrawler()._build_article_info(payload)

    assert info["post_id"] == str(payload["id"])
    assert info["post_url"].startswith("https://dev.to/")
    assert info["created_at"] > 0
    assert info["author"] == "sample_author"
    assert info["author_id"] == "100001"
    assert info["tags"] == "python,tutorial"
    assert info["cover_url"].startswith("https://media2.dev.to/")


def test_body_images_keep_devto_host_only():
    images = DevToCrawler._extract_body_images(
        "![a](https://media2.dev.to/dynamic/image/x/https%3A%2F%2Fexample.com%2F1.png)\n"
        "![b](https://example.org/other.png)\n"
        "![c](https://media2.dev.to/dynamic/image/x/https%3A%2F%2Fexample.com%2F2.png)"
    )

    assert len(images) == 2
    assert all("media2.dev.to" in url for url in images)


def test_search_mode_browses_by_tag():
    """Dev.to 没有全文搜索，关键词要被当成标签传给接口。"""
    crawler = DevToCrawler()
    calls = []

    async def fake_list_articles(*, username="", tag="", page=1, per_page=30):
        calls.append({"username": username, "tag": tag, "page": page})
        return []

    crawler.client = DevToClient(min_interval=0)
    crawler.client.list_articles = fake_list_articles

    import config

    original_keywords = config.KEYWORDS
    original_max = config.CRAWLER_MAX_NOTES_COUNT
    try:
        config.KEYWORDS = "python"
        config.CRAWLER_MAX_NOTES_COUNT = 5
        asyncio.run(crawler.search())
    finally:
        config.KEYWORDS = original_keywords
        config.CRAWLER_MAX_NOTES_COUNT = original_max

    assert calls and calls[0]["tag"] == "python"
    assert calls[0]["username"] == ""


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_devto():
    import main

    assert "dvt" in main.CrawlerFactory.CRAWLERS


def test_devto_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "dvt" in PLATFORMS
    assert PLATFORM_ALIASES["devto"] == "dvt"
    assert PLATFORM_ALIASES["dev.to"] == "dvt"


def test_data_api_maps_devto_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("devto/jsonl/creator_posts_2026-10-30.jsonl") == "dvt"
    assert _platform_from_path("devto/media/1000001/cover.jpg") == "dvt"


def test_platform_enum_includes_devto():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.DEVTO == "dvt"
    assert CmdPlatformEnum.DEVTO == "dvt"


def test_devto_is_a_no_browser_platform():
    from api.services.crawler_manager import CrawlerManager
    from api.services.platform_auth import NO_BROWSER_PLATFORMS

    assert "dvt" in NO_BROWSER_PLATFORMS
    assert hasattr(CrawlerManager, "_resolve_headless")
