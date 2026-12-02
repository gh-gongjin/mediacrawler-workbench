# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条关键词搜索的离线回归：卡片提取、非内容卡过滤、字段映射。

tests/fixtures/toutiao/search_cards_*.json 为按真实抓包结构手写的合成样本，
不含任何真实账号、作品或评论。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from media_platform.toutiao import helpers, parser

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "toutiao"


def _load(name: str):
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _as_script(card: dict) -> str:
    """把卡片包成搜索页里那种内嵌 script 文本。"""
    return json.dumps({"data": card}, ensure_ascii=False)


# --------------------------------------------------------------------- 搜索地址


def test_build_search_url_keeps_captured_parameters():
    url = helpers.build_search_url("编程副业", "information", 0)
    assert url.startswith("https://so.toutiao.com/search/?")
    assert "dvpf=pc" in url
    assert "pd=information" in url
    assert "page_num=0" in url
    assert "from=search_tab" in url
    assert "cur_tab_title=search_tab" in url
    assert "keyword=%E7%BC%96%E7%A8%8B%E5%89%AF%E4%B8%9A" in url


def test_build_search_url_page_num_grows_from_zero():
    assert "page_num=3" in helpers.build_search_url("测试", "video", 3)
    assert "page_num=0" in helpers.build_search_url("测试", "video", -1)


# --------------------------------------------------------------------- 卡片提取


def test_extract_search_cards_keeps_native_content_cards():
    scripts = [_as_script(card) for card in _load("search_cards_information.json")]
    cards = parser.extract_search_cards(scripts)
    assert [card["group_id"] for card in cards] == [
        "7700000000000000001",
        "7700000000000000003",
    ]


def test_extract_search_cards_drops_non_content_cards():
    scripts = [_as_script(card) for card in _load("search_cards_non_content.json")]
    assert parser.extract_search_cards(scripts) == []


@pytest.mark.parametrize(
    "script",
    [
        '{"extraData": {"data": {"template_key": "video-undefined-default", "group_id": "7700000000000000002"}}}',
        '{"extraData": {"template_key": "video-undefined-default", "group_id": "7700000000000000002"}}',
    ],
)
def test_extract_search_cards_accepts_extra_data_prefix(script):
    cards = parser.extract_search_cards([script])
    assert len(cards) == 1
    assert cards[0]["group_id"] == "7700000000000000002"


def test_extract_search_cards_ignores_other_scripts_and_broken_json():
    scripts = [
        "window.__INITIAL_STATE__={}",
        '{"data": not json',
        "",
        '{"other": 1}',
    ]
    assert parser.extract_search_cards(scripts) == []


def test_extract_search_cards_deduplicates_same_post():
    card = _load("search_cards_information.json")[0]
    cards = parser.extract_search_cards([_as_script(card), _as_script(card)])
    assert len(cards) == 1


def test_extract_search_cards_drops_cards_without_post_id():
    script = _as_script({"template_key": "undefined-default", "title": "没有 ID"})
    assert parser.extract_search_cards([script]) == []


# --------------------------------------------------------------------- 字段映射


def test_parse_search_item_maps_information_card_to_article():
    info = parser.parse_search_item(_load("search_cards_information.json")[0])
    assert info["post_id"] == "7700000000000000001"
    assert info["post_type"] == "article"
    assert info["post_url"] == "https://www.toutiao.com/article/7700000000000000001/"
    assert info["title"] == "合成样本：程序员副业的第一桶金"
    assert info["desc"] == "离线回归用的合成摘要，不含真实内容。"
    assert info["body_images"] == ["https://img.example.com/body-1.jpg"]
    assert info["cover_url"] == "https://img.example.com/cover-1.jpg"
    assert info["created_at"] == 1770000000
    assert info["liked_count"] == 12
    assert info["comment_count"] == 3
    assert info["author"] == "合成作者"
    assert info["author_id"] == "80000000001"


def test_parse_search_item_maps_video_card_to_video():
    info = parser.parse_search_item(_load("search_cards_video.json")[0])
    assert info["post_id"] == "7700000000000000002"
    assert info["post_type"] == "video"
    assert info["post_url"] == "https://www.toutiao.com/video/7700000000000000002/"
    assert info["duration"] == 958
    assert info["cover_url"] == "https://img.example.com/video-cover.jpg"
    assert info["body_text"] == ""
    assert info["created_at"] == 1770000100


def test_parse_search_item_maps_weitoutiao_card_to_micro():
    info = parser.parse_search_item(_load("search_cards_weitoutiao.json")[0])
    assert info["post_id"] == "1865405456071000"
    assert info["post_type"] == "micro"
    assert info["post_url"] == "https://m.toutiao.com/w/1865405456071000/"
    assert info["title"] == ""
    assert info["body_text"] == "合成样本：一个学生用两周做出第一个小工具。\n第二段合成正文。"
    assert info["body_images"] == ["https://img.example.com/ugc-1.jpg"]
    assert info["comment_count"] == 132
    assert info["liked_count"] == 440


def test_parse_search_item_falls_back_to_thread_base_id():
    card = _load("search_cards_weitoutiao.json")[0]
    card.pop("id")
    info = parser.parse_search_item(card)
    assert info["post_id"] == "1865405456071000"


def test_parse_search_item_rejects_unknown_template():
    assert parser.parse_search_item({"template_key": "67-toutiao_web"}) is None
    assert parser.parse_search_item({}) is None


@pytest.mark.parametrize("name", [
    "search_cards_information.json",
    "search_cards_video.json",
    "search_cards_weitoutiao.json",
])
def test_parse_search_item_output_matches_feed_item_shape(name):
    """搜索卡片与作者作品流的作品字段要同构，下游落库才不用分叉。"""
    info = parser.parse_search_item(_load(name)[0])
    expected = set(parser.parse_feed_item({"group_id": "1", "title": "x"}).keys())
    assert set(info.keys()) == expected


# --------------------------------------------------------------------- 搜索主流程


class _StubClient:
    """按 (页签, 页码) 预备卡片的假客户端。"""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    async def fetch_search_page(self, keyword, tab, page_num=0):
        self.calls.append((keyword, tab, page_num))
        return self.pages.get((tab, page_num), [])


def _card(post_id: str, template: str = "undefined-default") -> dict:
    card = {"template_key": template, "title": f"合成标题 {post_id}"}
    if template == "50-undefined":
        card["id"] = post_id
        card["content"] = "合成正文"
    else:
        card["group_id"] = post_id
    return card


def _run_search(monkeypatch, tmp_path, pages, keywords="副业", limit=20):
    from media_platform.toutiao import core

    monkeypatch.setattr(core, "CURSOR_FILE", tmp_path / "cursors.json")
    monkeypatch.setattr(core.config, "KEYWORDS", keywords)
    monkeypatch.setattr(core.config, "CRAWLER_MAX_NOTES_COUNT", limit)
    monkeypatch.setattr(core.config, "CRAWLER_MAX_SLEEP_SEC", 0)

    crawler = core.ToutiaoCrawler()
    client = _StubClient(pages)
    crawler.client = client

    collected = []

    async def fake_process(self, info):
        collected.append((info["post_id"], info["post_type"]))

    monkeypatch.setattr(core.ToutiaoCrawler, "_process_post", fake_process)
    asyncio.run(crawler.search())
    return client, collected


def test_search_walks_three_tabs_and_dedupes(monkeypatch, tmp_path):
    pages = {
        ("information", 0): [_card("7700000000000000001")],
        ("video", 0): [
            _card("7700000000000000002", "video-undefined-default"),
            # 与资讯页重复的作品要按作品 ID 去重
            _card("7700000000000000001"),
        ],
        ("weitoutiao", 0): [_card("1865405456071000", "50-undefined")],
    }
    client, collected = _run_search(monkeypatch, tmp_path, pages)
    assert collected == [
        ("7700000000000000001", "article"),
        ("7700000000000000002", "video"),
        ("1865405456071000", "micro"),
    ]
    # 三个页签轮流翻页，资讯页翻到底后再换下一个
    assert [(call[1], call[2]) for call in client.calls] == [
        ("information", 0),
        ("video", 0),
        ("weitoutiao", 0),
        ("information", 1),
        ("video", 1),
        ("weitoutiao", 1),
    ]


def test_search_rotates_tabs_so_all_types_appear(monkeypatch, tmp_path):
    """资讯页签自己就能翻几十页，顺序翻会让视频与微头条一条都轮不到。"""
    pages = {
        ("information", page): [_card(f"77000000000000000{page:02d}")] for page in range(5)
    }
    pages[("video", 0)] = [_card("7700000000000000090", "video-undefined-default")]
    pages[("weitoutiao", 0)] = [_card("1865405456071090", "50-undefined")]
    client, collected = _run_search(monkeypatch, tmp_path, pages, limit=6)
    types = [post_type for _, post_type in collected]
    assert types[:3] == ["article", "video", "micro"]
    assert len(collected) == 6


def test_search_stops_when_limit_reached(monkeypatch, tmp_path):
    pages = {
        ("information", 0): [_card("7700000000000000001")],
        ("information", 1): [_card("7700000000000000002")],
        ("video", 0): [_card("7700000000000000003", "video-undefined-default")],
    }
    client, collected = _run_search(monkeypatch, tmp_path, pages, limit=2)
    # 轮转着来：资讯页第 0 页拿一条，视频页第 0 页拿一条就到上限了
    assert [post_id for post_id, _ in collected] == [
        "7700000000000000001",
        "7700000000000000003",
    ]
    assert ("information", 1) not in [(call[1], call[2]) for call in client.calls]


def test_search_flips_pages_until_no_result(monkeypatch, tmp_path):
    pages = {
        ("information", 0): [_card("7700000000000000001")],
        ("information", 1): [_card("7700000000000000002")],
    }
    client, collected = _run_search(monkeypatch, tmp_path, pages)
    assert ("information", 2) in [(call[1], call[2]) for call in client.calls]
    assert len(collected) == 2


def test_search_records_and_clears_breakpoint(monkeypatch, tmp_path):
    pages = {("information", 0): [_card("7700000000000000001")]}
    _run_search(monkeypatch, tmp_path, pages)
    cursor_file = tmp_path / "cursors.json"
    assert cursor_file.exists()
    cursors = json.loads(cursor_file.read_text(encoding="utf-8"))
    assert all(key.startswith("search:") for key in cursors)


def test_search_without_keywords_does_nothing(monkeypatch, tmp_path):
    client, collected = _run_search(monkeypatch, tmp_path, {}, keywords="")
    assert collected == []
    assert client.calls == []


# --------------------------------------------------------------------- 客户端取页


class _FakePage:
    def __init__(self, scripts):
        self.scripts = scripts

    async def evaluate(self, _js):
        return self.scripts


def test_fetch_search_page_ignores_title_state_check(monkeypatch):
    """关键词里带 404 时，搜索页标题不能被当成 404 错误页。"""
    from media_platform.toutiao import client as client_mod

    card = _load("search_cards_information.json")[0]
    captured = {}

    async def fake_goto(self, url, page=None, check_state=True):
        captured["url"] = url
        captured["check_state"] = check_state

    async def fake_wait(self, page):
        return None

    monkeypatch.setattr(client_mod.ToutiaoClient, "_goto", fake_goto)
    monkeypatch.setattr(client_mod.ToutiaoClient, "_wait_search_cards", fake_wait)

    crawler = client_mod.ToutiaoClient()
    crawler._page = _FakePage([json.dumps({"data": card}, ensure_ascii=False)])
    cards = asyncio.run(crawler.fetch_search_page("404 报错", "information", 0))

    assert captured["check_state"] is False
    assert len(cards) == 1
    assert cards[0]["group_id"] == "7700000000000000001"


def test_fetch_search_page_returns_empty_when_only_decoration_cards(monkeypatch):
    """只剩页脚、搜索框这类装饰卡时，这一页就是没有结果。"""
    from media_platform.toutiao import client as client_mod

    decoration = {"template_key": "SearchBar", "keyword": "副业"}
    captured = {}

    async def fake_goto(self, url, page=None, check_state=True):
        return None

    async def fake_wait(self, page):
        return None

    monkeypatch.setattr(client_mod.ToutiaoClient, "_goto", fake_goto)
    monkeypatch.setattr(client_mod.ToutiaoClient, "_wait_search_cards", fake_wait)

    crawler = client_mod.ToutiaoClient()
    crawler._page = _FakePage([json.dumps({"data": decoration}, ensure_ascii=False)])
    cards = asyncio.run(crawler.fetch_search_page("副业", "information", 0))
    assert cards == []


def test_fetch_search_page_reports_verify_page(monkeypatch):
    from media_platform.toutiao import client as client_mod
    from media_platform.toutiao.exception import ToutiaoFetchError

    async def fake_goto(self, url, page=None, check_state=True):
        return None

    async def fake_wait(self, page):
        return None

    async def fake_is_verify(self, page):
        return True

    monkeypatch.setattr(client_mod.ToutiaoClient, "_goto", fake_goto)
    monkeypatch.setattr(client_mod.ToutiaoClient, "_wait_search_cards", fake_wait)
    monkeypatch.setattr(client_mod.ToutiaoClient, "_is_verify_page", fake_is_verify)

    crawler = client_mod.ToutiaoClient()
    crawler._page = _FakePage([])
    with pytest.raises(ToutiaoFetchError) as excinfo:
        asyncio.run(crawler.fetch_search_page("副业", "information", 0))
    assert "人机验证" in str(excinfo.value)
