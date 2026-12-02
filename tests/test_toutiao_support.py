# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条采集的离线回归测试：输入解析、三种作品形态、详情页、评论与回复。

tests/fixtures/toutiao/* 为按真实抓包结构手写的合成样本，
不含任何真实账号、作品或评论。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from base.base_crawler import AbstractStore
from media_platform.toutiao import helpers, parser
from media_platform.toutiao.client import ToutiaoClient

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "toutiao"


def _load(name: str):
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


# --------------------------------------------------------------------- 输入解析


@pytest.mark.parametrize(
    "value,expected",
    [
        ("MS4wLjABAAAAexampleauthor0000000000000000000000000000000", ("token", "MS4wLjABAAAAexampleauthor0000000000000000000000000000000")),
        ("https://www.toutiao.com/c/user/token/MS4wLjABAAAAexample/", ("token", "MS4wLjABAAAAexample")),
        ("www.toutiao.com/c/user/token/MS4wLjABAAAAexample/?tab=article", ("token", "MS4wLjABAAAAexample")),
        ("https://www.toutiao.com/c/user/12345678901/", ("id", "12345678901")),
        ("12345678901", ("id", "12345678901")),
    ],
)
def test_parse_author_input_accepts_common_forms(value, expected):
    assert helpers.parse_author_input(value) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        # token 尾部带 base64 补位的 =，少一个字符接口就会把作品流降级成空列表
        ("MS4wLjABAAAAexampleauthor0000000000000000000000000000==", ("token", "MS4wLjABAAAAexampleauthor0000000000000000000000000000==")),
        ("https://www.toutiao.com/c/user/token/MS4wLjABAAAAexample==/", ("token", "MS4wLjABAAAAexample==")),
        ("https://www.toutiao.com/c/user/token/MS4wLjABAAAAexample%3D%3D/", ("token", "MS4wLjABAAAAexample==")),
        ("https://www.toutiao.com/c/user/token/MS4wLjABAAAAexample==/?tab=article", ("token", "MS4wLjABAAAAexample==")),
    ],
)
def test_parse_author_input_keeps_trailing_padding(value, expected):
    assert helpers.parse_author_input(value) == expected


def test_extract_author_token_takes_whole_segment():
    assert helpers.extract_author_token(
        "https://www.toutiao.com/c/user/token/MS4wLjABAAAAexample==/?tab=article"
    ) == "MS4wLjABAAAAexample=="
    assert helpers.extract_author_token("https://www.toutiao.com/c/user/12345678901/") == ""


def test_current_author_token_keeps_trailing_padding():
    class _Page:
        url = "https://www.toutiao.com/c/user/token/MS4wLjABAAAAexample==/?tab=article"

    client = ToutiaoClient()
    client._page = _Page()

    assert client.current_author_token() == "MS4wLjABAAAAexample=="


@pytest.mark.parametrize(
    "value",
    ["", "   ", "https://example.com/c/user/token/abc/", "https://www.toutiao.com/search/?keyword=x"],
)
def test_parse_author_input_rejects_unknown_input(value):
    with pytest.raises(helpers.ToutiaoInputError):
        helpers.parse_author_input(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("7000000000000000001", ("article", "7000000000000000001")),
        ("https://www.toutiao.com/article/7000000000000000001/", ("article", "7000000000000000001")),
        ("https://toutiao.com/group/7000000000000000001/", ("article", "7000000000000000001")),
        ("https://www.toutiao.com/video/7000000000000000002/", ("video", "7000000000000000002")),
        ("https://m.toutiao.com/w/1852623192373260/", ("micro", "1852623192373260")),
    ],
)
def test_parse_post_input_accepts_common_forms(value, expected):
    assert helpers.parse_post_input(value) == expected


def test_parse_post_input_rejects_unknown_input():
    with pytest.raises(helpers.ToutiaoInputError):
        helpers.parse_post_input("https://example.com/article/123/")
    with pytest.raises(helpers.ToutiaoInputError):
        helpers.parse_post_input("https://www.toutiao.com/")


# 分享按钮生成的是 /is/<share_code>/ 短链，链接里没有作品 ID。
# 解析器应当先拒绝（由上层解链后重试），而不是把 share code 当成 ID 硬拼。
@pytest.mark.parametrize(
    "value",
    [
        "https://m.toutiao.com/is/FjWB6EKSvCc/",
        "m.toutiao.com/is/FjWB6EKSvCc/",
        "https://m.toutiao.com/is/FjWB6EKSvCc",
    ],
)
def test_parse_post_input_rejects_share_short_link(value):
    assert helpers.is_short_post_link(value) is True
    with pytest.raises(helpers.ToutiaoInputError):
        helpers.parse_post_input(value)


@pytest.mark.parametrize(
    "value",
    [
        # 已经是真实作品页 / 作者页 / 裸 ID，都不该走解链
        "https://www.toutiao.com/article/7705043924557120042/",
        "https://m.toutiao.com/w/1852623192373260/",
        "https://www.toutiao.com/video/7700000000000000002/",
        "https://www.toutiao.com/group/7700000000000000001/",
        "https://www.toutiao.com/c/user/token/MS4wLjABAAAAexample/",
        "7705043924557120042",
        # 非头条域名即便路径像短链也不认
        "https://example.com/is/FjWB6EKSvCc/",
        "",
    ],
)
def test_is_short_post_link_ignores_other_forms(value):
    assert helpers.is_short_post_link(value) is False


class _FakeResponse:
    def __init__(self, status_code: int, headers=None, text: str = ""):
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text


class _FakeHttpClient:
    def __init__(self, response: _FakeResponse):
        self._response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def get(self, url, timeout=None):
        return self._response


def _resolve_with(monkeypatch, response: _FakeResponse) -> str:
    from media_platform.toutiao import client as client_module

    monkeypatch.setattr(
        client_module,
        "make_async_client",
        lambda **kwargs: _FakeHttpClient(response),
    )
    return asyncio.run(
        client_module.ToutiaoClient().resolve_short_url("https://m.toutiao.com/is/FjWB6EKSvCc/")
    )


def test_resolve_short_url_follows_redirect(monkeypatch):
    location = "https://m.toutiao.com/article/7705043924557120042/?app=news_article&tt_from=copy_link"
    resolved = _resolve_with(monkeypatch, _FakeResponse(302, {"Location": location}))
    assert resolved == location
    # 解链后必须能被正常解析，否则上层重试仍然失败
    assert helpers.parse_post_input(resolved) == ("article", "7705043924557120042")


def test_resolve_short_url_falls_back_to_href(monkeypatch):
    body = (
        '<a href="https://m.toutiao.com/article/7705043924557120042/'
        '?app=news_article&amp;tt_from=copy_link">点击查看</a>'
    )
    resolved = _resolve_with(monkeypatch, _FakeResponse(200, text=body))
    assert resolved == (
        "https://m.toutiao.com/article/7705043924557120042/?app=news_article&tt_from=copy_link"
    )


def test_resolve_short_url_returns_empty_when_unresolvable(monkeypatch):
    assert _resolve_with(monkeypatch, _FakeResponse(200, text="<html></html>")) == ""
    assert _resolve_with(monkeypatch, _FakeResponse(404, text="")) == ""


def test_build_urls():
    token = "MS4wLjABAAAAexample"
    assert helpers.build_author_url(token) == f"https://www.toutiao.com/c/user/token/{token}/"
    assert helpers.build_author_url_by_id("123") == "https://www.toutiao.com/c/user/123/"
    assert helpers.build_post_url("article", "1") == "https://www.toutiao.com/article/1/"
    assert helpers.build_post_url("video", "1") == "https://www.toutiao.com/video/1/"
    assert helpers.build_post_url("micro", "1") == "https://m.toutiao.com/w/1/"


def test_parse_beijing_time():
    assert helpers.parse_beijing_time("2026-10-30 10:12·示例来源") == 1793326320
    assert helpers.parse_beijing_time("2026-10-30T10:12") == 1793326320
    assert helpers.parse_beijing_time("昨天") == 0


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("a, b，c\nd") == ["a", "b", "c", "d"]


def test_parse_cookie_string_keeps_equals_in_value():
    assert helpers.parse_cookie_string("a=1; b=x=y ; bad; =3") == {"a": "1", "b": "x=y"}


def test_strip_html_keeps_image_alt():
    assert helpers.strip_html("<p>正文</p>") == "正文"
    assert helpers.strip_html('<p><img alt="配图说明"></p>') == "配图说明"


# --------------------------------------------------------------------- 列表条目


def test_parse_article_item():
    body = _load("feed_page_article.json")
    info = parser.parse_feed_item(body["data"][0])

    assert info["post_id"] == "7000000000000000001"
    assert info["post_type"] == "article"
    assert info["post_url"] == "https://www.toutiao.com/article/7000000000000000001/"
    assert info["title"] == "示例图文标题"
    assert info["desc"] == "示例图文摘要"
    assert info["created_at"] == 1793262600
    assert info["liked_count"] == 34
    assert info["comment_count"] == 12
    assert info["cover_url"] == "https://example.com/large-1.jpg"
    assert info["body_images"] == [
        "https://example.com/image-1.jpg",
        "https://example.com/image-2.jpg",
    ]
    assert info["author"] == "示例作者"
    assert info["author_id"].startswith("MS4wLjABAAAA")
    assert parser.next_cursor(body) == 1793260000
    assert parser.has_more(body) is True


def test_parse_video_item():
    body = _load("feed_page_video.json")
    info = parser.parse_feed_item(body["data"][0])

    assert info["post_type"] == "video"
    assert info["post_url"] == "https://www.toutiao.com/video/7000000000000000002/"
    assert info["cover_url"] == "https://example.com/video-cover.jpg"
    assert info["duration"] == 79
    assert info["created_at"] == 1793096100
    assert info["liked_count"] == 8
    assert info["video_url"] == ""
    assert parser.next_cursor(body) == 0


def test_parse_micro_item():
    body = _load("feed_page_micro.json")
    info = parser.parse_feed_item(body["data"][0])

    assert info["post_type"] == "micro"
    assert info["post_id"] == "1852623192373260"
    assert info["post_url"] == "https://m.toutiao.com/w/1852623192373260/"
    assert info["desc"] == "示例微头条正文"
    assert info["body_text"] == "示例微头条正文"
    assert info["body_images"][0] == "https://example.com/micro-origin.jpg"
    assert info["liked_count"] == 1256


def test_feed_item_without_id_is_dropped():
    assert parser.parse_feed_item({"cell_type": 60, "title": "无 ID"}) is None


def test_article_with_embedded_video_stays_article():
    # 图文里嵌视频时 video_duration 非空，详情页仍会 302 回 /article/
    assert parser.post_type_of(
        {"cell_type": 60, "has_video": False, "video_duration": 164}
    ) == "article"
    assert parser.post_type_of({"cell_type": 0, "has_video": True}) == "video"
    assert parser.post_type_of({"video_duration": 45}) == "video"
    assert parser.post_type_of({"cell_type": 32}) == "micro"


# --------------------------------------------------------------------- 详情页


def test_parse_article_snapshot():
    info = parser.parse_article_snapshot(_load("article_snapshot.json"))

    assert info["post_id"] == "7000000000000000001"
    assert info["post_type"] == "article"
    assert info["title"] == "示例图文标题"
    assert info["author"] == "示例作者"
    assert info["created_at"] == 1793326320
    assert info["body_text"].startswith("第一段正文。")
    # 占位 gif 被丢弃，重复图片只留一份
    assert info["body_images"] == [
        "https://example.com/body-1.jpg",
        "https://example.com/body-2.jpg",
    ]


def test_parse_article_snapshot_prefers_lazy_image_url():
    """头条正文图懒加载：src 是 data: 占位、current 为空，真地址只在 data-src / srcset 里。

    只读 current/src 会把整篇的配图全丢掉，只剩正文文字。
    """
    snapshot = {
        "url": "https://www.toutiao.com/article/7000000000000000009/",
        "title": "懒加载配图",
        "body_text": "正文",
        "images": [
            # 典型形态：src 占位、current 空、真地址在 data-src
            {
                "src": "data:image/svg+xml,%3Csvg%3E",
                "current": "",
                "dataSrc": "https://p3-sign.toutiaoimg.com/a.jpg",
            },
            # 只有 data-src
            {"src": "", "current": "", "dataSrc": "https://p3-sign.toutiaoimg.com/b.jpg"},
            # data-original 与 srcset 兜底
            {"src": "", "current": "", "dataOriginal": "https://p3-sign.toutiaoimg.com/c.jpg"},
            {
                "src": "",
                "current": "",
                "srcset": "https://p3-sign.toutiaoimg.com/d-640.jpg 640w, "
                "https://p3-sign.toutiaoimg.com/d-1280.jpg 1280w",
            },
            # current 有值时要优先用它（真实加载出来的那张）
            {
                "src": "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7",
                "current": "https://p3-sign.toutiaoimg.com/e.jpg",
                "dataSrc": "https://p3-sign.toutiaoimg.com/e-old.jpg",
            },
        ],
    }

    info = parser.parse_article_snapshot(snapshot)

    assert info["body_images"] == [
        "https://p3-sign.toutiaoimg.com/a.jpg",
        "https://p3-sign.toutiaoimg.com/b.jpg",
        "https://p3-sign.toutiaoimg.com/c.jpg",
        "https://p3-sign.toutiaoimg.com/d-640.jpg",
        "https://p3-sign.toutiaoimg.com/e.jpg",
    ]
    assert info["cover_url"] == "https://p3-sign.toutiaoimg.com/a.jpg"


def test_parse_article_snapshot_keeps_block_order():
    """图文混排顺序要保住：配图夹在两段正文之间，不能只剩一个图片数组。"""
    snapshot = {
        "url": "https://www.toutiao.com/article/7000000000000000012/",
        "title": "图文混排",
        "body_text": "第一段\n第二段\n第三段",
        "blocks": [
            {"kind": "text", "text": "第一段"},
            {"kind": "text", "text": "第二段"},
            {
                "kind": "image",
                "src": "data:image/gif;base64,R0lGODlh",
                "current": "",
                "dataSrc": "https://p3-sign.toutiaoimg.com/a.jpg?sig=1",
            },
            {"kind": "text", "text": "第三段"},
            {
                "kind": "image",
                "src": "",
                "current": "",
                "dataSrc": "https://p3-sign.toutiaoimg.com/b.jpg?sig=2",
            },
        ],
    }

    info = parser.parse_article_snapshot(snapshot)

    assert info["body_blocks"] == [
        {"kind": "text", "text": "第一段"},
        {"kind": "text", "text": "第二段"},
        {"kind": "image", "url": "https://p3-sign.toutiaoimg.com/a.jpg?sig=1"},
        {"kind": "text", "text": "第三段"},
        {"kind": "image", "url": "https://p3-sign.toutiaoimg.com/b.jpg?sig=2"},
    ]
    # 图片列表仍按出现顺序去重给出，下载逻辑继续可用
    assert info["body_images"] == [
        "https://p3-sign.toutiaoimg.com/a.jpg?sig=1",
        "https://p3-sign.toutiaoimg.com/b.jpg?sig=2",
    ]
    assert info["cover_url"] == "https://p3-sign.toutiaoimg.com/a.jpg?sig=1"


def test_parse_article_snapshot_without_blocks_still_collects_images():
    """老页面脚本不返回 blocks 时，图片列表不能因此变空。"""
    info = parser.parse_article_snapshot(_load("article_snapshot.json"))

    assert info["body_blocks"] == []
    assert len(info["body_images"]) == 2


def test_parse_article_snapshot_drops_all_placeholders():
    """全是占位图时不能编出假地址。"""
    info = parser.parse_article_snapshot(
        {
            "url": "https://www.toutiao.com/article/7000000000000000010/",
            "title": "无图",
            "body_text": "正文",
            "images": [
                {"src": "data:image/gif;base64,R0lGODlhAQABAIAAAP", "current": ""},
                {"src": "", "current": "", "dataSrc": ""},
            ],
        }
    )

    assert info["body_images"] == []
    assert info["cover_url"] == ""


def test_parse_article_snapshot_skips_loading_skeleton():
    """src 是 loading 骨架图（真实 URL 但不是配图）时，不能把它当作品配图。"""
    info = parser.parse_article_snapshot(
        {
            "url": "https://www.toutiao.com/article/7000000000000000011/",
            "title": "骨架图",
            "body_text": "正文",
            "images": [
                {
                    "src": "https://lf-dw.toutiaostatic.com/obj/toutiao-duanwai/"
                    "resources/toutiaoicon_loading_textpage.png",
                    "current": "",
                    "dataSrc": "https://p3-sign.toutiaoimg.com/real.jpg"
                    "?_iz=30575&x-expires=1794583048&x-signature=abc%3D",
                }
            ],
        }
    )

    # data-src 排在裸 src 前面，且签名参数要原样保留
    assert info["body_images"] == [
        "https://p3-sign.toutiaoimg.com/real.jpg"
        "?_iz=30575&x-expires=1794583048&x-signature=abc%3D"
    ]


def test_media_items_normalize_protocol_relative_images():
    """协议相对地址（//host/path）补成 https，否则下载器拿不到。"""
    from media_platform.toutiao import media as toutiao_media

    items = toutiao_media.build_media_items(
        {
            "post_id": "7700000000000000009",
            "post_type": "article",
            "cover_url": "",
            "body_images": [
                "//p3-sign.toutiaoimg.com/body-1.jpg",
                "https://p3-sign.toutiaoimg.com/body-2.jpg",
                "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP",
            ],
            "video_url": "",
        }
    )

    assert [item.url for item in items] == [
        "https://p3-sign.toutiaoimg.com/body-1.jpg",
        "https://p3-sign.toutiaoimg.com/body-2.jpg",
    ]


def test_extract_render_data():
    html = (FIXTURE_DIR / "render_data_page.html").read_text(encoding="utf-8")
    data = parser.extract_render_data(html)

    assert data["data"]["initialVideo"]["groupId"] == "7000000000000000002"
    assert parser.extract_render_data("<html></html>") is None


def test_parse_video_detail():
    info = parser.parse_video_detail(_load("video_render_data.json"))

    assert info["post_id"] == "7000000000000000002"
    assert info["post_type"] == "video"
    assert info["title"] == "示例视频标题"
    assert info["author"] == "示例作者"
    assert info["created_at"] == 1793330335
    assert info["duration"] == 79
    assert info["cover_url"] == "https://example.com/video-cover.jpg"
    assert info["video_url"].startswith("https://v26-web.toutiaovod.com/")
    assert info["video_url_expire"] == 1793334719


def test_parse_micro_detail():
    info = parser.parse_micro_detail(_load("micro_render_data.json"))

    assert info["post_id"] == "7700000000000000093"
    assert info["post_type"] == "micro"
    assert info["post_url"] == "https://m.toutiao.com/w/7700000000000000093/"
    assert info["title"] == ""
    assert info["body_text"].startswith("#示例话题#")
    assert "正文内容" in info["body_text"]
    assert info["desc"] == info["body_text"][:500]
    assert info["created_at"] == 1793288920
    assert info["author"] == "示例作者"
    assert info["author_id"] == "101939673001"
    # 只取大图，缩略图不重复进正文配图
    assert info["body_images"] == [
        "https://p3-sign.toutiaoimg.com/example/large.jpg?x-expires=1801094400&x-signature=FlAWFMAVtnvqYuyNtbVaYHnFWvw%3D"
    ]
    assert info["cover_url"] == info["body_images"][0]
    # 页面不带回赞与评论数，留给评论接口
    assert info["liked_count"] == 0
    assert info["comment_count"] == 0


def test_parse_micro_detail_without_thread_is_safe():
    info = parser.parse_micro_detail({"sessionConfig": {}, "articleInfo": {}})

    assert info["post_id"] == ""
    assert info["body_text"] == ""


def test_enrich_routes_micro_to_m_site_detail():
    from media_platform.toutiao import core as toutiao_core

    crawler = toutiao_core.ToutiaoCrawler()

    class _Client:
        async def fetch_micro_detail(self, url):
            assert url == "https://m.toutiao.com/w/7700000000000000093/"
            return {
                "post_id": "7700000000000000093",
                "body_text": "微头条全文",
                "body_images": ["https://example.com/micro.jpg"],
                "created_at": 1793288920,
                "author": "示例作者",
                "author_id": "101939673001",
            }

    crawler.client = _Client()
    info = asyncio.run(
        crawler._enrich(
            {
                "post_id": "7700000000000000093",
                "post_type": "micro",
                "post_url": "https://m.toutiao.com/w/7700000000000000093/",
                "title": "",
                "desc": "",
                "body_text": "",
            }
        )
    )

    assert info["body_text"] == "微头条全文"
    assert info["cover_url"] == "https://example.com/micro.jpg"
    assert info["author"] == "示例作者"
    assert info["created_at"] == 1793288920


# --------------------------------------------------------------------- 评论与回复


def test_parse_comment_page():
    comments, next_offset, more = parser.parse_comment_page(_load("comments_page.json"))

    assert len(comments) == 2
    assert next_offset == 2
    assert more is True

    first = comments[0]
    assert first["id"] == "7700000000000000001"
    assert first["content"] == "示例一级评论"
    assert first["author"] == "示例评论者甲"
    assert first["author_id"] == "1591738983525052"
    assert first["like_count"] == 4
    assert first["sub_comment_count"] == 2
    assert first["parent_comment_id"] == "0"
    assert first["reply_list"][0]["parent_comment_id"] == "7700000000000000001"
    assert first["reply_list"][0]["author"] == "示例评论者乙"


def test_parse_reply_page():
    replies, next_offset, more = parser.parse_reply_page(
        _load("replies_page.json"), "7700000000000000001"
    )

    assert len(replies) == 1
    assert next_offset == 1
    assert more is False
    assert replies[0]["id"] == "7700000000000000004"
    assert replies[0]["content"] == "示例二级回复"
    assert replies[0]["author"] == "示例评论者丁"
    assert replies[0]["parent_comment_id"] == "7700000000000000001"


def test_flatten_comments_keeps_parent_link():
    comments, _, _ = parser.parse_comment_page(_load("comments_page.json"))
    flat = parser.flatten_comments(comments)

    assert [item["id"] for item in flat] == [
        "7700000000000000001",
        "7700000000000000002",
        "7700000000000000003",
    ]
    assert "reply_list" not in flat[0]


# --------------------------------------------------------------------- 存储映射


class _CaptureStore(AbstractStore):
    def __init__(self):
        self.contents = []
        self.comments = []

    async def store_content(self, content_item):
        self.contents.append(content_item)

    async def store_comment(self, comment_item):
        self.comments.append(comment_item)

    async def store_creator(self, creator):
        pass


def test_post_record_mapping(monkeypatch):
    from base.base_crawler import AbstractStore as _AbstractStore
    from store import toutiao as toutiao_store
    from var import source_keyword_var

    capture = _CaptureStore()
    monkeypatch.setattr(
        toutiao_store.ToutiaoStoreFactory, "create_store", staticmethod(lambda: capture)
    )
    source_keyword_var.set("MS4wLjABAAAAexample")

    asyncio.run(
        toutiao_store.update_toutiao_post(
            {
                "post_id": "7000000000000000001",
                "post_url": "https://www.toutiao.com/article/7000000000000000001/",
                "post_type": "article",
                "title": "示例图文标题",
                "desc": "示例摘要",
                "body_text": "示例正文",
                "created_at": 1793262600,
                "author": "示例作者",
                "author_id": "MS4wLjABAAAAexampleauthor",
                "liked_count": 34,
                "comment_count": 12,
                "cover_url": "https://example.com/cover.jpg",
            }
        )
    )

    assert len(capture.contents) == 1
    record = capture.contents[0]
    assert record["post_type"] == "article"
    assert record["create_time"] == 1793262600
    assert record["comment_count"] == "12"
    assert record["source_keyword"] == "MS4wLjABAAAAexample"
    assert record["nickname"] == "示例作者"
    assert len(record["creator_hash"]) == 16


def test_body_blocks_survive_merge_and_store(monkeypatch):
    """解析 → _merge_article → 落库整条链路都要保住图文顺序。

    事故复盘：body_blocks 一开始只加到 parse_article_snapshot 和 store，
    _merge_article 的字段白名单没放行，结果落库恒为空、详情页照样把图堆文末。
    只测「解析」和「渲染」两头发现不了，必须穿透中间这一层。
    """
    from media_platform.toutiao.core import ToutiaoCrawler
    from store import toutiao as toutiao_store

    capture = _CaptureStore()
    monkeypatch.setattr(
        toutiao_store.ToutiaoStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    snapshot = {
        "url": "https://www.toutiao.com/article/7000000000000000013/",
        "title": "图文混排",
        "body_text": "第一段\n第二段",
        "blocks": [
            {"kind": "text", "text": "第一段"},
            {
                "kind": "image",
                "src": "data:image/gif;base64,R0lGODlh",
                "current": "",
                "dataSrc": "https://p3-sign.toutiaoimg.com/a.jpg?sig=1",
            },
            {"kind": "text", "text": "第二段"},
        ],
    }
    detail = parser.parse_article_snapshot(snapshot)
    info = {
        "post_id": "7000000000000000013",
        "post_url": snapshot["url"],
        "post_type": "article",
        "title": "",
        "body_text": "",
    }

    merged = ToutiaoCrawler._merge_article(info, detail)
    asyncio.run(toutiao_store.update_toutiao_post(merged))

    assert len(capture.contents) == 1
    assert capture.contents[0]["body_blocks"] == [
        {"kind": "text", "text": "第一段"},
        {"kind": "image", "url": "https://p3-sign.toutiaoimg.com/a.jpg?sig=1"},
        {"kind": "text", "text": "第二段"},
    ]


def test_comment_record_mapping(monkeypatch):
    from store import toutiao as toutiao_store

    capture = _CaptureStore()
    monkeypatch.setattr(
        toutiao_store.ToutiaoStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(
        toutiao_store.update_toutiao_comment(
            "7700000000000000002",
            {
                "id": "7700000000000000004",
                "parent_comment_id": "7700000000000000002",
                "content": "示例二级回复",
                "author": "示例评论者丁",
                "author_id": "1591738983525055",
                "like_count": 2,
                "sub_comment_count": 0,
                "create_time": 1793329700,
            },
        )
    )

    assert len(capture.comments) == 1
    record = capture.comments[0]
    assert record["post_id"] == "7700000000000000002"
    assert record["parent_comment_id"] == "7700000000000000002"
    assert record["like_count"] == "2"
    assert len(record["creator_hash"]) == 16


def test_post_record_skips_missing_id(monkeypatch):
    from store import toutiao as toutiao_store

    capture = _CaptureStore()
    monkeypatch.setattr(
        toutiao_store.ToutiaoStoreFactory, "create_store", staticmethod(lambda: capture)
    )

    asyncio.run(toutiao_store.update_toutiao_post({"title": "无 ID"}))

    assert capture.contents == []


# --------------------------------------------------------------------- 媒体下载


def test_media_items_for_video_post():
    from media_platform.toutiao import media as toutiao_media

    items = toutiao_media.build_media_items(
        {
            "post_id": "7700000000000000002",
            "post_type": "video",
            "cover_url": "https://example.com/cover.jpg",
            "body_images": ["https://example.com/cover.jpg"],
            "video_url": "https://example.com/video.mp4",
        }
    )

    assert [(item.media_type.value, item.stem) for item in items] == [
        ("image", "cover"),
        ("video", "video"),
    ]
    assert all(item.content_id == "7700000000000000002" for item in items)


def test_media_items_for_article_with_embedded_video():
    from media_platform.toutiao import media as toutiao_media

    items = toutiao_media.build_media_items(
        {
            "post_id": "7700000000000000001",
            "post_type": "article",
            "cover_url": "https://example.com/image-1.jpg",
            "body_images": [
                "https://example.com/image-1.jpg",
                "https://example.com/image-2.jpg",
                "data:image/gif;base64,R0lGOD",
            ],
            "video_url": "https://example.com/video.mp4",
        }
    )

    assert [(item.media_type.value, item.stem) for item in items] == [
        ("image", "001"),
        ("image", "002"),
        ("video", "video"),
    ]
    assert items[0].url == "https://example.com/image-1.jpg"


def test_media_items_for_micro_and_missing_id():
    from media_platform.toutiao import media as toutiao_media

    items = toutiao_media.build_media_items(
        {
            "post_id": "1852623192373260",
            "post_type": "micro",
            "cover_url": "",
            "body_images": ["https://example.com/micro.jpg"],
        }
    )
    assert [(item.media_type.value, item.stem) for item in items] == [("image", "001")]
    assert toutiao_media.build_media_items({"post_type": "micro"}) == []


# --------------------------------------------------------------------- 采集主流程


def test_cursor_roundtrip(tmp_path, monkeypatch):
    from media_platform.toutiao import core

    monkeypatch.setattr(core, "CURSOR_FILE", tmp_path / "cursors.json")
    assert core.resume_cursor("tok", "profile_all") == 0

    core.save_cursor("tok", "profile_all", 1793326523481)
    assert core.resume_cursor("tok", "profile_all") == 1793326523481
    assert core.resume_cursor("tok", "pc_profile_ugc") == 0

    core.clear_cursor("tok", "profile_all")
    assert core.resume_cursor("tok", "profile_all") == 0


class _StubReplyClient:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    async def fetch_replies(self, comment_id, offset=0, count=20):
        self.calls.append((comment_id, offset, count))
        if self.pages:
            return self.pages.pop(0)
        return {"data": {"data": [], "offset": offset, "has_more": False}}


def _reply_page(ids, offset, more):
    return {
        "data": {
            "data": [
                {"id": rid, "text": f"回复{rid}", "create_time": 1793329700}
                for rid in ids
            ],
            "offset": offset,
            "has_more": more,
            "total_count": len(ids),
        }
    }


def test_collect_replies_prefers_inline_and_dedupes():
    from media_platform.toutiao import core

    stub = _StubReplyClient([_reply_page(["r1", "r2", "r3"], 3, False)])
    crawler = core.ToutiaoCrawler()
    crawler.client = stub

    comment = {"id": "c1", "sub_comment_count": 4}
    replies = asyncio.run(
        crawler._collect_replies(comment, [{"id": "r1"}], allowance=3)
    )

    assert [r["id"] for r in replies] == ["r1", "r2", "r3"]
    assert stub.calls == [("c1", 0, 2)]


def test_collect_replies_skips_api_when_inline_is_enough():
    from media_platform.toutiao import core

    stub = _StubReplyClient([])
    crawler = core.ToutiaoCrawler()
    crawler.client = stub

    comment = {"id": "c1", "sub_comment_count": 1}
    replies = asyncio.run(
        crawler._collect_replies(comment, [{"id": "r1"}], allowance=5)
    )

    assert [r["id"] for r in replies] == ["r1"]
    assert stub.calls == []


def test_collect_replies_keeps_inline_when_api_fails():
    from media_platform.toutiao import core
    from media_platform.toutiao.exception import ToutiaoFetchError

    class _BrokenClient(_StubReplyClient):
        async def fetch_replies(self, comment_id, offset=0, count=20):
            raise ToutiaoFetchError("示例失败")

    crawler = core.ToutiaoCrawler()
    crawler.client = _BrokenClient([])

    comment = {"id": "c1", "sub_comment_count": 3}
    replies = asyncio.run(
        crawler._collect_replies(comment, [{"id": "r1"}], allowance=5)
    )

    assert [r["id"] for r in replies] == ["r1"]


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_toutiao():
    import main
    from media_platform.toutiao import ToutiaoCrawler

    assert main.CrawlerFactory.CRAWLERS["tt"] is ToutiaoCrawler


def test_toutiao_is_registered_for_data_api():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS, _platform_from_path

    assert "tt" in PLATFORMS
    assert PLATFORM_ALIASES["tt"] == "tt"
    assert PLATFORM_ALIASES["toutiao"] == "tt"
    assert _platform_from_path("toutiao/jsonl/posts_2026-10-30.jsonl") == "tt"


def test_platform_enums_include_toutiao():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.TOUTIAO == "tt"
    assert CmdPlatformEnum.TOUTIAO == "tt"


def test_toutiao_platform_auth_entry():
    from api.services.platform_auth import PLATFORM_CATALOG

    meta = PLATFORM_CATALOG["tt"]
    assert meta["cookie"] is True
    assert meta["scan"] is False
    assert meta["domain"] == "toutiao.com"
    assert meta["group"] == "domestic"


def test_toutiao_cookie_check_partial_cookies_report_incomplete():
    """头条已取证到登录 Cookie 名：缺登录凭据判 incomplete，不能凭空判"有效"。"""
    from api.services.platform_auth import _check_cookie

    assert _check_cookie("tt", {}) == "missing"
    assert _check_cookie("tt", {"ttwid": "x"}) == "incomplete"
