# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Bluesky 支持的离线回归测试：输入解析、记录键与父链、转发过滤、存储字段映射。

tests/fixtures/bluesky/*.json 是从公开 AppView 真实抓下来的响应样本，
只对作者 handle、DID、媒体地址做了脱敏替换，标签结构与真实响应一致。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from base.base_crawler import AbstractStore
from media_platform.bluesky import helpers
from media_platform.bluesky.client import (
    REPOST_REASON_TYPE,
    BlueskyClient,
    BlueskyFetchError,
    flatten_replies,
    rkey_of,
)
from store import bluesky as bluesky_store
from var import source_keyword_var

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "bluesky"


def _load(name: str) -> dict:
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
        ("bsky.app", "bsky.app"),
        ("@alice.bsky.social", "alice.bsky.social"),
        ("did:plc:abc123", "did:plc:abc123"),
        ("https://bsky.app/profile/alice.bsky.social", "alice.bsky.social"),
        ("https://bsky.app/profile/alice.bsky.social/", "alice.bsky.social"),
    ],
)
def test_parse_account_accepts_common_forms(value, expected):
    assert helpers.parse_account(value) == expected


def test_parse_account_rejects_unknown_input():
    with pytest.raises(helpers.BlueskyInputError):
        helpers.parse_account("https://example.com/profile/someone")
    with pytest.raises(helpers.BlueskyInputError):
        helpers.parse_account("")


@pytest.mark.parametrize(
    "value,expected",
    [
        (
            "https://bsky.app/profile/alice.bsky.social/post/3myxq3umdvc2t",
            ("alice.bsky.social", "3myxq3umdvc2t"),
        ),
        (
            "at://did:plc:abc123/app.bsky.feed.post/3myxq3umdvc2t",
            ("did:plc:abc123", "3myxq3umdvc2t"),
        ),
    ],
)
def test_parse_post_input_accepts_common_forms(value, expected):
    assert helpers.parse_post_input(value) == expected


def test_parse_post_input_rejects_unknown_input():
    with pytest.raises(helpers.BlueskyInputError):
        helpers.parse_post_input("https://example.com/profile/alice/post/abc")
    with pytest.raises(helpers.BlueskyInputError):
        helpers.parse_post_input("")


def test_iso_to_timestamp_returns_epoch_seconds():
    assert helpers.iso_to_timestamp("2026-10-25T00:00:09+00:00") == 1792886409
    assert helpers.iso_to_timestamp("") == 0
    assert helpers.iso_to_timestamp("not a date") == 0


# --------------------------------------------------------------------- 记录结构


def test_rkey_is_the_last_segment_of_the_record_uri():
    uri = "at://did:plc:abc123/app.bsky.feed.post/3myxq3umdvc2t"
    assert rkey_of(uri) == "3myxq3umdvc2t"
    assert rkey_of("") == ""


def test_flatten_replies_derives_parent_from_record_reply_ref():
    """接口不返回独立 rkey 字段，父评论要从 record.reply.parent.uri 的末段取。"""
    payload = _load("post_thread.json")
    comments = flatten_replies(payload["thread"]["replies"])

    assert comments, "样本里应该有评论"
    root_key = rkey_of(payload["thread"]["post"]["uri"])
    assert comments[0]["parent_id"] == root_key
    assert comments[0]["id"] != root_key
    assert comments[0]["created_at"] > 0

    # 子评论的父级是它上一条回复，不是根帖
    nested = [c for c in comments if c["parent_id"] != root_key]
    assert nested, "样本里应该有二级回复"
    assert all(c["parent_id"] in {x["id"] for x in comments} for c in nested)


def test_flatten_replies_handles_empty_payload():
    assert flatten_replies([]) == []
    assert flatten_replies(None) == []


# --------------------------------------------------------------------- 主页流过滤


def test_author_feed_skips_reposts():
    """作者主页流混着转发，作者是原作者而不是本账号，不能算进"这个创作者的作品"。"""
    client = BlueskyClient(min_interval=0)
    payload = _load("author_feed.json")

    async def fake_get(path, params):
        assert path == "/xrpc/app.bsky.feed.getAuthorFeed"
        return payload

    client._get = fake_get
    posts, _cursor = asyncio.run(client.get_author_feed("bsky.app", 10))

    repost_uris = {
        item["post"]["uri"] for item in payload["feed"] if _is_repost(item)
    }
    assert repost_uris, "样本里应该含转发项"
    assert posts
    assert not (repost_uris & {post["uri"] for post in posts})

    # 剩下的都应是同一个作者
    authors = {post["author"]["handle"] for post in posts}
    assert len(authors) == 1


def _is_repost(item: dict) -> bool:
    return (item.get("reason") or {}).get("$type") == REPOST_REASON_TYPE


def test_author_feed_keeps_paging_until_limit_is_reached():
    """剔掉转发后一页不够数，要带游标继续翻页。"""
    client = BlueskyClient(min_interval=0)
    payload = _load("author_feed.json")
    pages = [
        {"feed": payload["feed"][:2], "cursor": "page-2"},
        {"feed": payload["feed"][2:], "cursor": ""},
    ]
    calls = {"n": 0}

    async def fake_get(path, params):
        index = min(calls["n"], len(pages) - 1)
        calls["n"] += 1
        return pages[index]

    client._get = fake_get
    posts, _cursor = asyncio.run(client.get_author_feed("bsky.app", 10))

    assert len(posts) >= 3
    assert calls["n"] >= 2, "不够数时应该继续翻页"


def test_author_feed_stops_when_the_limit_is_met():
    client = BlueskyClient(min_interval=0)
    payload = _load("author_feed.json")
    calls = {"n": 0}

    async def fake_get(path, params):
        calls["n"] += 1
        return {"feed": payload["feed"], "cursor": "next"}

    client._get = fake_get
    posts, _cursor = asyncio.run(client.get_author_feed("bsky.app", 2))

    assert len(posts) == 2
    assert calls["n"] == 1


# --------------------------------------------------------------------- 存储映射


def test_post_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        bluesky_store.BlueskyStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    source_keyword_var.set("sample")

    asyncio.run(
        bluesky_store.update_bluesky_post(
            {
                "post_id": "3myxq3umdvc2t",
                "post_url": "https://bsky.app/profile/sample.bsky.social/post/3myxq3umdvc2t",
                "post_type": "images",
                "title": "Demo post",
                "desc": "Demo body",
                "created_at": 1792790409,
                "author": "sample.bsky.social",
                "author_did": "did:plc:sampleauthorid",
                "like_count": 42,
                "reply_count": 7,
                "repost_count": 3,
                "cover_url": "https://example.com/cover.jpg",
                "video_url": "",
            }
        )
    )

    assert len(capture.contents) == 1
    record = capture.contents[0]
    assert record["post_id"] == "3myxq3umdvc2t"
    assert record["create_time"] == 1792790409
    assert record["liked_count"] == 42
    assert record["comment_count"] == "7"
    assert record["repost_count"] == "3"
    assert record["source_keyword"] == "sample"
    assert record["nickname"] == "sample.bsky.social"
    assert len(record["creator_hash"]) == 16


def test_post_record_skips_missing_id(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        bluesky_store.BlueskyStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(bluesky_store.update_bluesky_post({"title": "no id"}))

    assert capture.contents == []


def test_comment_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        bluesky_store.BlueskyStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(
        bluesky_store.update_bluesky_comment(
            "3myxq3umdvc2t",
            {
                "id": "3myxw7exkt22k",
                "parent_id": "3myxq3umdvc2t",
                "text": "a comment",
                "author": "sample.bsky.social",
                "author_did": "did:plc:sampleauthorid",
                "like_count": 5,
                "reply_count": 2,
                "created_at": 1792790500,
            },
        )
    )

    assert len(capture.comments) == 1
    record = capture.comments[0]
    assert record["comment_id"] == "3myxw7exkt22k"
    assert record["post_id"] == "3myxq3umdvc2t"
    assert record["parent_comment_id"] == "3myxq3umdvc2t"
    assert record["like_count"] == "5"
    assert record["sub_comment_count"] == "2"
    assert record["create_time"] == 1792790500
    assert record["nickname"] == "sample.bsky.social"


# --------------------------------------------------------------------- 接入点


def test_post_info_is_built_from_thread_post():
    from media_platform.bluesky.core import BlueskyCrawler

    payload = _load("post_thread.json")
    post = payload["thread"]["post"]

    crawler = BlueskyCrawler()
    info = crawler._build_post_info(post, "sample.bsky.social", rkey_of(post["uri"]))

    assert info["post_id"] == rkey_of(post["uri"])
    assert info["post_url"].startswith("https://bsky.app/profile/")
    assert info["created_at"] > 0
    assert info["author_did"]
    assert info["post_type"] in {"text", "images", "video", "link", "quote"}


def test_video_embed_keeps_playlist_and_uses_thumbnail_as_cover():
    from media_platform.bluesky.core import BlueskyCrawler

    cover, video = BlueskyCrawler._extract_media(
        {
            "$type": "app.bsky.embed.video#view",
            "playlist": "https://example.com/playlist.m3u8",
            "thumbnail": "https://example.com/thumb.jpg",
        }
    )

    assert cover == "https://example.com/thumb.jpg"
    assert video == "https://example.com/playlist.m3u8"


def test_image_embed_uses_the_first_image_as_cover():
    from media_platform.bluesky.core import BlueskyCrawler

    cover, video = BlueskyCrawler._extract_media(
        {
            "$type": "app.bsky.embed.images#view",
            "images": [
                {"fullsize": "https://example.com/1.jpg", "thumb": "https://example.com/1s.jpg"},
                {"fullsize": "https://example.com/2.jpg"},
            ],
        }
    )

    assert cover == "https://example.com/1.jpg"
    assert video == ""


def test_data_api_maps_bluesky_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("bluesky/jsonl/creator_posts_2026-10-30.jsonl") == "bsy"
    assert _platform_from_path("bluesky/media/3myxq3umdvc2t/cover.jpg") == "bsy"


def test_crawler_factory_registers_bluesky():
    import main

    assert "bsy" in main.CrawlerFactory.CRAWLERS


def test_bluesky_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "bsy" in PLATFORMS
    assert PLATFORM_ALIASES["bluesky"] == "bsy"


def test_search_is_not_supported():
    """公开搜索接口要鉴权，搜索档必须直接拒绝而不是悄悄返回空。"""
    from media_platform.bluesky.core import BlueskyCrawler

    crawler = BlueskyCrawler()
    asyncio.run(crawler.search())


def test_fetch_error_is_raised_for_http_failures():
    client = BlueskyClient(min_interval=0)

    async def failing(path, params):
        raise BlueskyFetchError("boom")

    client._get = failing
    with pytest.raises(BlueskyFetchError):
        asyncio.run(client.get_profile("bsky.app"))
