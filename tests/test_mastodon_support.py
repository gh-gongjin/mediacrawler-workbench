# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Mastodon 支持的离线回归测试：输入解析、实例路由、翻页参数、回复父链、存储字段映射。

tests/fixtures/mastodon/*.json 按真实实例响应的字段结构生成，内容为合成样本，
不含任何真实账号或动态。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from base.base_crawler import AbstractStore
from media_platform.mastodon import helpers
from media_platform.mastodon.client import (
    MastodonClient,
    MastodonFetchError,
    flatten_replies,
)
from media_platform.mastodon.core import MastodonCrawler
from store import mastodon as mastodon_store
from var import source_keyword_var

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "mastodon"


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
        ("Gargron", ("Gargron", "")),
        ("@Gargron", ("Gargron", "")),
        ("Gargron@mastodon.social", ("Gargron", "mastodon.social")),
        ("@Gargron@mastodon.social", ("Gargron", "mastodon.social")),
        ("https://mastodon.social/@Gargron", ("Gargron", "mastodon.social")),
        ("https://mastodon.social/@Gargron/", ("Gargron", "mastodon.social")),
        ("https://mastodon.social/users/Gargron", ("Gargron", "mastodon.social")),
    ],
)
def test_parse_account_accepts_common_forms(value, expected):
    assert helpers.parse_account(value) == expected


def test_parse_account_rejects_unknown_input():
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_account("")
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_account("https://example.com/")
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_account("user@not a host")
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_account("bad user name")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("117525141761759792", ("", "117525141761759792")),
        (
            "https://mastodon.social/@Gargron/117525141761759792",
            ("mastodon.social", "117525141761759792"),
        ),
        (
            "https://mastodon.social/users/Gargron/statuses/117525141761759792",
            ("mastodon.social", "117525141761759792"),
        ),
    ],
)
def test_parse_status_input_accepts_common_forms(value, expected):
    assert helpers.parse_status_input(value) == expected


def test_parse_status_input_rejects_unknown_input():
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_status_input("https://mastodon.social/@Gargron")
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_status_input("")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("python", ("python", "")),
        ("#python", ("python", "")),
        ("#Caturday", ("caturday", "")),
        ("python@mastodon.social", ("python", "mastodon.social")),
    ],
)
def test_parse_tag_normalizes_to_mastodon_tag(value, expected):
    assert helpers.parse_tag(value) == expected


def test_parse_tag_rejects_unknown_input():
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_tag("")
    with pytest.raises(helpers.MastodonInputError):
        helpers.parse_tag("a" * 60)


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("a, b，c\nd") == ["a", "b", "c", "d"]


def test_strip_html_keeps_text_only():
    assert helpers.strip_html("<p>hello</p>\n\n") == "hello"


def test_iso_to_timestamp_returns_epoch_seconds():
    assert helpers.iso_to_timestamp("2026-10-29T16:29:07.687Z") == 1793291347
    assert helpers.iso_to_timestamp("") == 0
    assert helpers.iso_to_timestamp("not a date") == 0


# --------------------------------------------------------------------- 客户端


def test_lookup_account_uses_the_instance_of_the_account():
    client = MastodonClient(min_interval=0)
    captured = {}

    async def fake_request(instance, path, params):
        captured["instance"] = instance
        captured["path"] = path
        captured["params"] = params
        return {}

    client._request = fake_request
    asyncio.run(client.lookup_account("Gargron", "fosstodon.org"))

    assert captured["instance"] == "fosstodon.org"
    assert captured["path"] == "/api/v1/accounts/lookup"
    assert captured["params"]["acct"] == "Gargron"


def test_request_without_instance_falls_back_to_the_default():
    client = MastodonClient(min_interval=0, default_instance="https://mastodon.social")
    assert client.resolve_instance("") == "mastodon.social"
    assert client.resolve_instance("Example.Org") == "example.org"


def test_account_statuses_are_paged_with_max_id():
    client = MastodonClient(min_interval=0)
    captured = {}

    async def fake_request(instance, path, params):
        captured["path"] = path
        captured["params"] = params
        return []

    client._request = fake_request
    asyncio.run(
        client.list_account_statuses("100001", "mastodon.social", max_id="99", limit=40)
    )

    assert captured["path"] == "/api/v1/accounts/100001/statuses"
    assert captured["params"]["max_id"] == "99"
    assert captured["params"]["limit"] == 40
    assert captured["params"]["exclude_reblogs"] == "true"


def test_tag_timeline_uses_the_tag_endpoint():
    client = MastodonClient(min_interval=0)
    captured = {}

    async def fake_request(instance, path, params):
        captured["path"] = path
        captured["params"] = params
        return []

    client._request = fake_request
    asyncio.run(client.list_tag_statuses("python", "mastodon.social", limit=20))

    assert captured["path"] == "/api/v1/timelines/tag/python"
    assert captured["params"]["limit"] == 20
    assert "max_id" not in captured["params"]


def test_context_endpoint_returns_ancestors_and_descendants():
    client = MastodonClient(min_interval=0)
    captured = {}

    async def fake_request(instance, path, params=None):
        captured["path"] = path
        return {}

    client._request = fake_request
    asyncio.run(client.get_context("117525141761759792", "mastodon.social"))

    assert captured["path"] == "/api/v1/statuses/117525141761759792/context"


def test_fetch_error_is_raised_for_http_failures():
    client = MastodonClient(min_interval=0)

    async def failing(instance, path, params=None):
        raise MastodonFetchError("boom")

    client._request = failing
    with pytest.raises(MastodonFetchError):
        asyncio.run(client.get_status("117525141761759792", "mastodon.social"))


# --------------------------------------------------------------------- 回复树


def test_flatten_replies_keeps_the_reply_parent_chain():
    payload = _load("context.json")
    replies = flatten_replies(payload["descendants"], parent_id="117525052544496360")

    assert len(replies) == 2
    known = {reply["id"] for reply in replies}
    assert all(reply["parent_id"] in known or reply["parent_id"] == "117525052544496360" for reply in replies)
    assert all(reply["text"] for reply in replies)


def test_flatten_replies_respects_depth_limit():
    """嵌套的 replies 才会触发层数限制，一级层不往下递归。"""
    nested = [
        {
            "id": "root",
            "in_reply_to_id": None,
            "content": "<p>root</p>",
            "account": {"username": "sample_author", "acct": "sample_author", "id": "100001"},
            "replies": [
                {
                    "id": "child",
                    "in_reply_to_id": "root",
                    "content": "<p>child</p>",
                    "account": {
                        "username": "sample_friend",
                        "acct": "sample_friend",
                        "id": "100002",
                    },
                }
            ],
        }
    ]

    shallow = flatten_replies(nested, max_depth=1)
    deep = flatten_replies(nested, max_depth=2)

    assert len(shallow) == 1
    assert len(deep) == 2
    assert deep[1]["parent_id"] == "root"


def test_flatten_replies_handles_empty_payload():
    assert flatten_replies([]) == []
    assert flatten_replies(None) == []


# --------------------------------------------------------------------- 记录映射


def test_post_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        mastodon_store.MastodonStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    source_keyword_var.set("sample")

    asyncio.run(
        mastodon_store.update_mastodon_post(
            {
                "post_id": "117525141761759792",
                "post_url": "https://mastodon.social/@sample_author/117525141761759792",
                "post_type": "post",
                "title": "Sample post",
                "desc": "Sample description",
                "body_text": "Sample body",
                "created_at": 1793305747,
                "author": "sample_author",
                "author_acct": "sample_author",
                "liked_count": 11,
                "comment_count": 2,
                "reblog_count": 5,
                "tags": "sampletag",
                "cover_url": "https://files.mastodon.social/cache/cover.jpg",
            }
        )
    )

    assert len(capture.contents) == 1
    record = capture.contents[0]
    assert record["post_id"] == "117525141761759792"
    assert record["create_time"] == 1793305747
    assert record["liked_count"] == 11
    assert record["comment_count"] == "2"
    assert record["reblog_count"] == "5"
    assert record["source_keyword"] == "sample"
    assert record["nickname"] == "sample_author"
    assert len(record["creator_hash"]) == 16


def test_post_record_skips_missing_id(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        mastodon_store.MastodonStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(mastodon_store.update_mastodon_post({"title": "no id"}))

    assert capture.contents == []


def test_comment_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        mastodon_store.MastodonStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(
        mastodon_store.update_mastodon_comment(
            "117525141761759792",
            {
                "id": "117525160000000001",
                "parent_id": "117525141761759792",
                "text": "a reply",
                "author": "sample_other",
                "author_acct": "sample_other",
                "like_count": 3,
                "reply_count": 0,
                "created_at": 1793305860,
            },
        )
    )

    assert len(capture.comments) == 1
    record = capture.comments[0]
    assert record["comment_id"] == "117525160000000001"
    assert record["post_id"] == "117525141761759792"
    assert record["parent_comment_id"] == "117525141761759792"
    assert record["like_count"] == "3"
    assert record["sub_comment_count"] == "0"
    assert record["create_time"] == 1793305860
    assert record["nickname"] == "sample_other"


# --------------------------------------------------------------------- 采集器


def test_status_info_is_built_from_api_payload():
    payload = _load("status.json")

    info = MastodonCrawler()._build_status_info(payload)

    assert info["post_id"] == "117525141761759792"
    assert info["post_url"].startswith("https://mastodon.social/@")
    assert info["created_at"] > 0
    assert info["author"] == "sample_author"
    assert info["author_acct"] == "sample_author"
    assert info["tags"] == "sampletag"
    assert info["liked_count"] == 11
    assert info["comment_count"] == 2
    assert info["reblog_count"] == 5
    assert info["cover_url"].endswith(".jpg")
    assert info["body_images"] == [info["cover_url"]]


def test_status_info_falls_back_to_the_status_url():
    payload = _load("status.json")
    payload.pop("url")

    info = MastodonCrawler()._build_status_info(payload)

    assert info["post_url"] == "https://mastodon.social/@sample_author/117525141761759792"


def test_status_info_keeps_the_content_warning():
    payload = _load("status.json")
    payload["spoiler_text"] = "Content warning"

    info = MastodonCrawler()._build_status_info(payload)

    assert info["body_text"].startswith("Content warning")
    assert "Sample post body" in info["body_text"]


def test_media_extraction_splits_images_and_videos():
    medias = MastodonCrawler._extract_medias(
        {
            "media_attachments": [
                {"type": "image", "url": "https://example.com/a.jpg"},
                {"type": "video", "url": "https://example.com/b.mp4"},
                {"type": "gifv", "url": "https://example.com/c.mp4"},
                {"type": "audio", "url": "https://example.com/d.mp3"},
            ]
        }
    )

    assert medias == [
        ("https://example.com/a.jpg", "image"),
        ("https://example.com/b.mp4", "video"),
        ("https://example.com/c.mp4", "video"),
    ]


def test_search_mode_browses_by_tag():
    """公开接口没有全文搜索，关键词要被当成标签传给接口。"""
    crawler = MastodonCrawler()
    calls = []

    async def fake_list_tag_statuses(tag, instance="", *, max_id="", limit=40):
        calls.append({"tag": tag, "instance": instance, "max_id": max_id})
        return []

    crawler.client = MastodonClient(min_interval=0)
    crawler.client.list_tag_statuses = fake_list_tag_statuses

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
    assert calls[0]["instance"] == ""


def test_creator_mode_looks_up_the_account_then_lists_statuses():
    crawler = MastodonCrawler()
    calls = []

    async def fake_lookup(username, instance=""):
        calls.append({"kind": "lookup", "username": username, "instance": instance})
        return _load("account.json")

    async def fake_list(account_id, instance="", *, max_id="", limit=40, **kwargs):
        calls.append({"kind": "statuses", "account_id": account_id, "instance": instance})
        return []

    crawler.client = MastodonClient(min_interval=0)
    crawler.client.lookup_account = fake_lookup
    crawler.client.list_account_statuses = fake_list

    import config

    original_creators = config.MASTODON_CREATOR_ID_LIST
    original_max = config.CRAWLER_MAX_NOTES_COUNT
    try:
        config.MASTODON_CREATOR_ID_LIST = ["Gargron@mastodon.social"]
        config.CRAWLER_MAX_NOTES_COUNT = 5
        asyncio.run(crawler.get_creator_statuses(config.MASTODON_CREATOR_ID_LIST))
    finally:
        config.MASTODON_CREATOR_ID_LIST = original_creators
        config.CRAWLER_MAX_NOTES_COUNT = original_max

    assert calls[0]["kind"] == "lookup"
    assert calls[0]["username"] == "Gargron"
    assert calls[0]["instance"] == "mastodon.social"
    assert calls[1]["account_id"] == "100001"


def test_creator_mode_skips_boosted_posts():
    """转发不是本人作品，不该算进创作者的作品里。"""
    crawler = MastodonCrawler()
    statuses = _load("statuses.json")

    async def fake_lookup(username, instance=""):
        return _load("account.json")

    async def fake_list(account_id, instance="", *, max_id="", limit=40, **kwargs):
        return statuses

    processed = []

    async def fake_process(status_id, *, instance="", status=None):
        processed.append(status_id)

    crawler.client = MastodonClient(min_interval=0)
    crawler.client.lookup_account = fake_lookup
    crawler.client.list_account_statuses = fake_list
    crawler._process_status = fake_process

    import config

    original_creators = config.MASTODON_CREATOR_ID_LIST
    original_max = config.CRAWLER_MAX_NOTES_COUNT
    try:
        config.MASTODON_CREATOR_ID_LIST = ["Gargron@mastodon.social"]
        config.CRAWLER_MAX_NOTES_COUNT = 10
        asyncio.run(crawler.get_creator_statuses(config.MASTODON_CREATOR_ID_LIST))
    finally:
        config.MASTODON_CREATOR_ID_LIST = original_creators
        config.CRAWLER_MAX_NOTES_COUNT = original_max

    assert "117524397657515819" not in processed
    assert "117525141761759792" in processed


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_mastodon():
    import main

    assert "mst" in main.CrawlerFactory.CRAWLERS


def test_mastodon_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "mst" in PLATFORMS
    assert PLATFORM_ALIASES["mastodon"] == "mst"
    assert PLATFORM_ALIASES["mst"] == "mst"


def test_data_api_maps_mastodon_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("mastodon/jsonl/creator_posts_2026-10-30.jsonl") == "mst"
    assert _platform_from_path("mastodon/media/117525141761759792/cover.jpg") == "mst"


def test_platform_enum_includes_mastodon():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.MASTODON == "mst"
    assert CmdPlatformEnum.MASTODON == "mst"


def test_mastodon_is_a_no_browser_platform():
    from api.services.platform_auth import NO_BROWSER_PLATFORMS

    assert "mst" in NO_BROWSER_PLATFORMS
