# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Reddit 支持的离线回归测试：输入解析、RSS 解析、通道降级、存储字段映射。

tests/fixtures/reddit/*.rss 是从 Reddit 真实抓下来的 Atom 订阅样本，
只对作者名与正文做了脱敏/截断，标签结构与真实响应一致。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from base.base_crawler import AbstractStore
from media_platform.reddit import helpers
from media_platform.reddit.client import (
    RedditBlockedError,
    RedditClient,
    RedditFetchError,
)
from media_platform.reddit.rss import parse_atom_entries
from store import reddit as reddit_store
from var import source_keyword_var

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "reddit"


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
        ("1xennpj", "1xennpj"),
        (
            "https://www.reddit.com/r/Python/comments/1xennpj/sunday_daily_thread/",
            "1xennpj",
        ),
        ("https://old.reddit.com/comments/1xennpj", "1xennpj"),
        ("https://redd.it/1xennpj", "1xennpj"),
    ],
)
def test_parse_post_id_accepts_common_forms(value, expected):
    assert helpers.parse_post_id(value) == expected


def test_parse_post_id_rejects_unknown_input():
    with pytest.raises(helpers.RedditInputError):
        helpers.parse_post_id("https://example.com/post/abc")
    with pytest.raises(helpers.RedditInputError):
        helpers.parse_post_id("")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("r/python", ("subreddit", "python")),
        ("python", ("subreddit", "python")),
        ("https://www.reddit.com/r/python/", ("subreddit", "python")),
        ("u/spez", ("user", "spez")),
        ("spez", ("subreddit", "spez")),
        ("https://www.reddit.com/user/spez/", ("user", "spez")),
    ],
)
def test_parse_creator_input_distinguishes_subreddit_and_user(value, expected):
    assert helpers.parse_creator_input(value) == expected


def test_parse_creator_input_rejects_unknown_input():
    with pytest.raises(helpers.RedditInputError):
        helpers.parse_creator_input("https://example.com/user/spez")


def test_split_inputs_handles_newlines_and_commas():
    assert helpers.split_inputs("a\nb, c") == ["a", "b", "c"]


def test_resolve_proxy_prefers_explicit_value(monkeypatch):
    from tools.proxy import describe_proxy, resolve_proxy

    monkeypatch.setenv("HTTPS_PROXY", "http://env-proxy:1111")
    assert resolve_proxy("127.0.0.1:7897") == "http://127.0.0.1:7897"
    assert describe_proxy("http://user:pass@127.0.0.1:7897") == "http://127.0.0.1:7897"


# --------------------------------------------------------------------- RSS 解析


def test_parse_atom_entries_splits_post_and_comment_entries():
    xml_text = (FIXTURE_DIR / "post_comments.rss").read_text(encoding="utf-8")
    entries = parse_atom_entries(xml_text)

    assert [entry["kind"] for entry in entries] == ["t3", "t1", "t1", "t1"]
    assert entries[0]["id"] == "1xennpj"
    assert entries[1]["id"] == "19rm09y57pmao"
    assert entries[0]["subreddit"] == "Python"
    assert entries[0]["author"] == "sample_user"
    assert entries[0]["created_utc"] > 0
    assert entries[0]["permalink"].startswith("https://www.reddit.com/")
    assert "sample body" in entries[0]["text"]
    assert "<" not in entries[0]["text"]


def test_parse_atom_entries_keeps_subreddit_entry_out_of_post_ids():
    from media_platform.reddit.rss import RedditRssClient

    xml_text = (FIXTURE_DIR / "search.rss").read_text(encoding="utf-8")
    entries = parse_atom_entries(xml_text)

    # 搜索订阅第一条是版块条目（t5_），不能被当成帖子
    assert entries[0]["kind"] == "t5"
    post_ids = RedditRssClient._post_ids(entries, 2)
    assert len(post_ids) == 2
    assert all(post_id and not post_id.startswith("t5_") for post_id in post_ids)


def test_parse_atom_entries_strips_author_prefix_without_eating_name():
    template = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><author><name>{author}</name></author>"
        "<id>t3_1xennpj</id><updated>2026-10-25T00:00:09+00:00</updated>"
        "<title>t</title></entry></feed>"
    )
    cases = {
        "/u/sample_user": "sample_user",
        "/u/username": "username",
        "/user/username": "username",
        "plain_name": "plain_name",
    }
    for raw, expected in cases.items():
        entries = parse_atom_entries(template.format(author=raw))
        assert entries[0]["author"] == expected, raw


def test_rss_post_and_comment_are_shaped_like_json_api():
    from media_platform.reddit.rss import _to_comment, _to_post

    xml_text = (FIXTURE_DIR / "post_comments.rss").read_text(encoding="utf-8")
    entries = parse_atom_entries(xml_text)
    post = _to_post(entries[0])
    comment = _to_comment(entries[1])

    assert post["id"] == "1xennpj"
    assert post["selftext"]
    assert post["is_self"] is True
    assert post["permalink"].startswith("https://www.reddit.com/")
    assert comment["id"] == "19rm09y57pmao"
    assert comment["parent_id"] == "0"
    assert comment["body"]


# --------------------------------------------------------------------- 通道切换


def test_client_falls_back_to_rss_when_json_is_blocked():
    client = RedditClient(min_interval=0)
    calls = {"json": 0, "rss": 0}

    async def blocked(path, params):
        calls["json"] += 1
        raise RedditBlockedError("HTTP 403")

    class _StubRss:
        async def search_posts(self, keyword, limit, sort="relevance", time_range="week", page=1):
            calls["rss"] += 1
            return ["1xennpj"]

        async def close(self):
            pass

    client._request_json = blocked
    client._rss_client = _StubRss()

    result = asyncio.run(client.search_posts("python", 5))

    assert result == ["1xennpj"]
    assert calls == {"json": 1, "rss": 1}
    assert client._transport == "rss"


def test_client_uses_oauth_host_when_token_is_available():
    client = RedditClient(min_interval=0, client_id="cid", client_secret="secret")

    async def fake_post(url, data=None, auth=None):
        assert url == "https://www.reddit.com/api/v1/access_token"
        assert data["grant_type"] == "client_credentials"
        assert auth == ("cid", "secret")

        class _Response:
            status_code = 200

            @staticmethod
            def json():
                return {"access_token": "token-123", "token_type": "bearer"}

        return _Response()

    client._client.post = fake_post

    token = asyncio.run(client._ensure_token())

    assert token == "token-123"
    assert client.base_url == "https://oauth.reddit.com"


def test_client_without_credentials_stays_on_public_json_host():
    client = RedditClient(min_interval=0)
    assert client.base_url == "https://www.reddit.com"
    assert client.has_oauth is False


# --------------------------------------------------------------------- 存储映射


def test_post_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        reddit_store.RedditStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    source_keyword_var.set("python")

    asyncio.run(
        reddit_store.update_reddit_post(
            {
                "post_id": "1xennpj",
                "post_url": "https://www.reddit.com/r/Python/comments/1xennpj/title/",
                "title": "Demo post",
                "desc": "Demo body",
                "created_utc": 1792825741,
                "author": "sample_user",
                "score": 42,
                "num_comments": 7,
                "upvote_ratio": 0.93,
                "subreddit": "Python",
                "domain": "reddit.com",
                "cover_url": "https://example.com/cover.jpg",
                "video_url": "",
            }
        )
    )

    assert len(capture.contents) == 1
    record = capture.contents[0]
    assert record["post_id"] == "1xennpj"
    assert record["post_url"].startswith("https://www.reddit.com/")
    assert record["create_time"] == 1792825741
    assert record["liked_count"] == 42
    assert record["comment_count"] == "7"
    assert record["upvote_ratio"] == "0.93"
    assert record["subreddit"] == "Python"
    assert record["source_keyword"] == "python"
    assert record["nickname"] == "sample_user"
    assert len(record["creator_hash"]) == 16


def test_post_record_skips_missing_id(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        reddit_store.RedditStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(reddit_store.update_reddit_post({"title": "no id"}))

    assert capture.contents == []


def test_comment_record_mapping(monkeypatch):
    capture = _CaptureStore()
    monkeypatch.setattr(
        reddit_store.RedditStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(
        reddit_store.update_reddit_comment(
            "1xennpj",
            {
                "id": "19rm09y57pmao",
                "parent_id": "0",
                "body": "a comment",
                "author": "sample_user",
                "score": 5,
                "reply_count": 2,
                "created_utc": 1792827428,
            },
        )
    )

    assert len(capture.comments) == 1
    record = capture.comments[0]
    assert record["comment_id"] == "19rm09y57pmao"
    assert record["post_id"] == "1xennpj"
    assert record["parent_comment_id"] == "0"
    assert record["like_count"] == "5"
    assert record["sub_comment_count"] == "2"
    assert record["nickname"] == "sample_user"


# --------------------------------------------------------------------- 接入点


def test_post_url_is_not_prefixed_twice():
    from media_platform.reddit.core import RedditCrawler

    crawler = RedditCrawler()
    info = crawler._build_post_info(
        {
            "permalink": "https://www.reddit.com/r/Python/comments/1xennpj/title/",
            "title": "Demo",
        },
        "1xennpj",
    )
    assert info["post_url"] == "https://www.reddit.com/r/Python/comments/1xennpj/title/"

    info = crawler._build_post_info({"permalink": "/r/Python/comments/1xennpj/"}, "1xennpj")
    assert info["post_url"] == "https://www.reddit.com/r/Python/comments/1xennpj/"


def test_data_api_maps_reddit_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("reddit/jsonl/search_posts_2026-10-29.jsonl") == "rdt"
    assert _platform_from_path("reddit/media/1xennpj/cover.jpg") == "rdt"


def test_crawler_factory_registers_reddit():
    import main

    assert "rdt" in main.CrawlerFactory.CRAWLERS


def test_reddit_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "rdt" in PLATFORMS
    assert PLATFORM_ALIASES["reddit"] == "rdt"


def test_reddit_fetch_error_is_raised_for_non_blocked_failures():
    client = RedditClient(min_interval=0)

    async def failing(path, params):
        raise RedditFetchError("boom")

    client._request_json = failing
    with pytest.raises(RedditFetchError):
        asyncio.run(client.post_detail("1xennpj"))


def test_rate_limit_reset_header_drives_next_request_delay():
    """Reddit 用 x-ratelimit-reset 告知下一次请求允许的时间，要按它来排期。"""
    from media_platform.reddit.client import RedditClient
    from media_platform.reddit.rss import RedditRssClient

    class FakeResponse:
        def __init__(self, headers):
            self.headers = headers

    for client in (RedditClient(min_interval=0), RedditRssClient(min_interval=0)):
        reset = client._apply_rate_limit(FakeResponse({"x-ratelimit-reset": "34"}))
        assert reset == 34
        assert client._next_allowed_at > 0

        # 没有这个头就不做额外排期
        before = client._next_allowed_at
        assert client._apply_rate_limit(FakeResponse({})) == 0
        assert client._next_allowed_at == before

        # 非法值也不能把排期搞坏
        assert client._apply_rate_limit(FakeResponse({"x-ratelimit-reset": "abc"})) == 0
