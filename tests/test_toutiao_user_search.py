# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条按昵称搜作者的离线回归。

tests/fixtures/toutiao/search_cards_user.json 为按真实抓包结构手写的合成样本，
账号名、用户 ID、头像地址都是编出来的，不含任何真实账号。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import crawler as crawler_router
from api.services import creator_resolver, toutiao_resolver
from media_platform.toutiao import parser

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "toutiao"

USER_ID = "8800000000000000001"
OTHER_USER_ID = "8800000000000000002"


def _load(name: str):
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _as_script(card: dict) -> str:
    """把卡片包成搜索页里那种内嵌 script 文本。"""
    return json.dumps({"data": card}, ensure_ascii=False)


def _user_scripts() -> list:
    return [_as_script(card) for card in _load("search_cards_user.json")]


# --------------------------------------------------------------------- 卡片提取


def test_extract_search_user_cards_keeps_only_user_cards():
    cards = parser.extract_search_user_cards(_user_scripts())

    assert [card["id"] for card in cards] == [USER_ID, OTHER_USER_ID]


def test_extract_search_cards_does_not_treat_user_cards_as_content():
    cards = parser.extract_search_cards(_user_scripts())

    assert [card.get("group_id") for card in cards] == ["7700000000000000001"]


# --------------------------------------------------------------------- 字段映射


def test_parse_search_user_maps_author_fields():
    user = parser.parse_search_user(_load("search_cards_user.json")[0])

    assert user["creator_id"] == USER_ID
    assert user["nickname"] == "合成作者甲"
    assert user["avatar"] == "https://avatar.example.com/avatar-1.jpg"
    assert user["follower_count"] == 120345
    assert user["media_id"] == "9900000000000000001"
    assert user["source_url"] == f"https://www.toutiao.com/c/user/{USER_ID}/"


def test_parse_search_user_falls_back_to_screen_name():
    card = _load("search_cards_user.json")[1]
    card.pop("name")

    assert parser.parse_search_user(card)["nickname"] == "合成作者甲的专栏"


def test_parse_search_user_drops_cards_without_user_id():
    assert parser.parse_search_user({"template_key": "26-user_cluster"}) is None


# --------------------------------------------------------------------- 候选形状


def test_candidate_shape_matches_the_shared_contract():
    user = parser.parse_search_user(_load("search_cards_user.json")[0])

    candidate = toutiao_resolver._candidate(user)

    assert candidate["creator_id"] == USER_ID
    assert candidate["sec_uid"] == ""
    assert candidate["nickname"] == "合成作者甲"
    assert candidate["unique_id"] == "9900000000000000001"
    assert candidate["follower_count"] == 120345
    assert candidate["aweme_count"] == 0
    assert candidate["avatar"] == "https://avatar.example.com/avatar-1.jpg"


def test_sort_candidates_puts_the_exact_nickname_first():
    candidates = [
        toutiao_resolver._candidate({"creator_id": OTHER_USER_ID, "nickname": "合成作者甲的专栏"}),
        toutiao_resolver._candidate({"creator_id": USER_ID, "nickname": "合成作者甲"}),
    ]

    ordered = toutiao_resolver._sort_candidates(candidates, "合成作者甲")

    assert [item["creator_id"] for item in ordered] == [USER_ID, OTHER_USER_ID]


def test_sort_candidates_prefers_the_busier_account_with_the_same_name():
    candidates = [
        toutiao_resolver._candidate(
            {"creator_id": "1", "nickname": "合成作者甲", "follower_count": 12}
        ),
        toutiao_resolver._candidate(
            {"creator_id": "2", "nickname": "合成作者甲", "follower_count": 3400}
        ),
    ]

    ordered = toutiao_resolver._sort_candidates(candidates, "合成作者甲")

    assert [item["creator_id"] for item in ordered] == ["2", "1"]


def test_remember_keeps_the_query_pointing_at_the_best_candidate(monkeypatch):
    """缓存一个键只存一个账号，查询词只能指向排序后的第一个候选。"""
    recorded = []
    monkeypatch.setattr(
        toutiao_resolver,
        "remember_creator",
        lambda platform, query, creator_id, nickname, aliases=(): recorded.append(
            (platform, query, creator_id)
        ),
    )
    candidates = [
        toutiao_resolver._candidate({"creator_id": USER_ID, "nickname": "合成作者甲"}),
        toutiao_resolver._candidate(
            {"creator_id": OTHER_USER_ID, "nickname": "合成作者甲的专栏"}
        ),
    ]

    toutiao_resolver._remember_candidates("合成作者甲", candidates)

    # 倒序写入：最优候选最后写，最终占用查询词这个键
    assert recorded[-1] == ("tt", "合成作者甲", USER_ID)
    assert ("tt", "合成作者甲的专栏", OTHER_USER_ID) in recorded


def test_remember_does_not_let_a_same_nickname_candidate_take_the_query(monkeypatch):
    """同名候选写到同一个昵称键上，最优的那个必须最后写。"""
    recorded = []
    monkeypatch.setattr(
        toutiao_resolver,
        "remember_creator",
        lambda platform, query, creator_id, nickname, aliases=(): recorded.append(
            (platform, query, creator_id)
        ),
    )
    candidates = [
        toutiao_resolver._candidate({"creator_id": USER_ID, "nickname": "合成作者甲"}),
        toutiao_resolver._candidate(
            {"creator_id": OTHER_USER_ID, "nickname": "合成作者甲"}
        ),
    ]

    toutiao_resolver._remember_candidates("合成作者甲", candidates)

    assert recorded[-1] == ("tt", "合成作者甲", USER_ID)
    assert ("tt", "合成作者甲", OTHER_USER_ID) in recorded


# --------------------------------------------------------------------- 搜索取页


class _FakePage:
    """只实现搜索取页用到的那几个 Playwright 方法。"""

    def __init__(self, scripts_per_page, body: str = ""):
        self.scripts_per_page = scripts_per_page
        self.body = body
        self.visited = []

    async def goto(self, url, wait_until=None, timeout=None):
        self.visited.append(url)

    async def wait_for_function(self, expression, timeout=None):
        return True

    async def evaluate(self, expression):
        index = min(len(self.visited) - 1, len(self.scripts_per_page) - 1)
        return self.scripts_per_page[index]

    async def content(self):
        return self.body


@pytest.mark.asyncio
async def test_search_users_by_page_reads_the_user_tab(monkeypatch):
    async def _noop_sleep(*_args, **_kwargs):
        return None

    monkeypatch.setattr(toutiao_resolver.asyncio, "sleep", _noop_sleep)

    page = _FakePage([_user_scripts()])

    users = await toutiao_resolver.search_users_by_page(page, "合成作者甲")

    assert [user["creator_id"] for user in users] == [USER_ID, OTHER_USER_ID]
    assert "pd=user" in page.visited[0]
    assert "keyword=%E5%90%88%E6%88%90%E4%BD%9C%E8%80%85%E7%94%B2" in page.visited[0]


@pytest.mark.asyncio
async def test_search_users_retries_when_the_page_says_no_result(monkeypatch):
    """浏览器里还没有搜索会话时，第一个请求会回「未找到相关结果」，要再请求一次。"""

    async def _noop_sleep(*_args, **_kwargs):
        return None

    monkeypatch.setattr(toutiao_resolver.asyncio, "sleep", _noop_sleep)

    class _SessionPage(_FakePage):
        async def evaluate(self, expression):
            return [] if len(self.visited) == 1 else _user_scripts()

    page = _SessionPage([[]], body="抱歉，未找到相关结果")

    users = await toutiao_resolver.search_users_by_page(page, "合成作者甲")

    assert [user["creator_id"] for user in users] == [USER_ID, OTHER_USER_ID]
    assert page.visited[0] == page.visited[1]


# --------------------------------------------------------------------- 解析服务


@pytest.mark.asyncio
async def test_resolve_reuses_pinned_mapping_without_browser(monkeypatch):
    monkeypatch.setattr(
        toutiao_resolver,
        "lookup_creator",
        lambda platform, query: (
            {"sec_uid": USER_ID, "nickname": "合成作者甲"}
            if (platform, query) == ("tt", "合成作者甲")
            else None
        ),
    )

    async def no_browser():
        raise AssertionError("browser must not launch for a pinned creator")

    monkeypatch.setattr(toutiao_resolver, "open_toutiao_search_browser", no_browser)

    results = await toutiao_resolver.resolve_toutiao_creators(["合成作者甲"])

    assert results[0]["error"] is None
    assert results[0]["candidates"][0]["creator_id"] == USER_ID


@pytest.mark.asyncio
async def test_resolve_searches_and_remembers_the_match(monkeypatch):
    monkeypatch.setattr(toutiao_resolver, "lookup_creator", lambda platform, query: None)
    remembered = []
    monkeypatch.setattr(
        toutiao_resolver,
        "remember_creator",
        lambda platform, query, creator_id, nickname, aliases=(): remembered.append(
            (platform, query, creator_id, nickname, tuple(aliases))
        ),
    )

    async def fake_search(page, keyword):
        return [
            toutiao_resolver._candidate(
                {"creator_id": USER_ID, "nickname": "合成作者甲", "media_id": "9900000000000000001"}
            )
        ]

    class _Ctx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(toutiao_resolver, "open_toutiao_search_browser", lambda: _Ctx())
    monkeypatch.setattr(toutiao_resolver, "search_users_by_page", fake_search)

    results = await toutiao_resolver.resolve_toutiao_creators(["合成作者甲"])

    assert results[0]["candidates"][0]["creator_id"] == USER_ID
    assert remembered[0][:4] == ("tt", "合成作者甲", USER_ID, "合成作者甲")


@pytest.mark.asyncio
async def test_resolve_reports_a_browser_failure_per_query(monkeypatch):
    monkeypatch.setattr(toutiao_resolver, "lookup_creator", lambda platform, query: None)

    class _Ctx:
        async def __aenter__(self):
            raise toutiao_resolver.ResolverUnavailable("浏览器被占用")

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(toutiao_resolver, "open_toutiao_search_browser", lambda: _Ctx())

    results = await toutiao_resolver.resolve_toutiao_creators(["合成作者甲"])

    assert results[0]["candidates"] == []
    assert "浏览器被占用" in results[0]["error"]


@pytest.mark.asyncio
async def test_dispatch_routes_toutiao_to_its_own_resolver(monkeypatch):
    seen = []

    async def fake_toutiao(queries):
        seen.extend(queries)
        return [
            {
                "query": queries[0],
                "candidates": [{"creator_id": USER_ID, "nickname": "合成作者甲"}],
                "error": None,
            }
        ]

    monkeypatch.setattr(creator_resolver, "resolve_toutiao_creators", fake_toutiao)

    results = await creator_resolver.resolve_creators("tt", [" 合成作者甲 ", "合成作者甲", ""])

    assert seen == ["合成作者甲"]
    assert results[0]["candidates"][0]["creator_id"] == USER_ID


def test_toutiao_is_a_resolvable_platform():
    assert "tt" in creator_resolver.RESOLVE_PLATFORMS


# --------------------------------------------------------------------- 路由


def test_resolve_route_accepts_toutiao(monkeypatch):
    async def fake_resolve(platform, queries):
        assert platform == "tt"
        return [
            {
                "query": query,
                "candidates": [
                    {
                        "creator_id": USER_ID,
                        "sec_uid": "",
                        "nickname": "合成作者甲",
                        "unique_id": "9900000000000000001",
                        "short_id": "",
                        "follower_count": 120345,
                        "aweme_count": 0,
                        "avatar": "https://avatar.example.com/avatar-1.jpg",
                    }
                ],
                "error": None,
            }
            for query in queries
        ]

    monkeypatch.setattr(creator_resolver, "resolve_creators", fake_resolve)
    client = TestClient(app)

    response = client.post(
        "/api/crawler/resolve-creators",
        json={"platform": "tt", "queries": ["合成作者甲"]},
    )

    assert response.status_code == 200
    candidate = response.json()["results"][0]["candidates"][0]
    assert candidate["creator_id"] == USER_ID


def test_resolve_route_rejects_a_running_crawl_for_toutiao(monkeypatch):
    class _Running:
        def poll(self):
            return None

    monkeypatch.setattr(crawler_router.crawler_manager, "process", _Running())
    client = TestClient(app)

    response = client.post(
        "/api/crawler/resolve-creators",
        json={"platform": "tt", "queries": ["合成作者甲"]},
    )

    assert response.status_code == 409


def test_alias_route_accepts_toutiao_creator_id(monkeypatch):
    recorded = []
    monkeypatch.setattr(
        crawler_router,
        "remember_creator",
        lambda platform, query, creator_id, nickname, aliases=(): recorded.append(
            (platform, query, creator_id, nickname)
        ),
    )
    client = TestClient(app)

    response = client.post(
        "/api/crawler/creator-aliases",
        json={
            "platform": "tt",
            "query": "合成作者甲",
            "creator_id": USER_ID,
            "nickname": "合成作者甲",
        },
    )

    assert response.status_code == 200
    assert response.json()["creator_id"] == USER_ID
    assert recorded[0] == ("tt", "合成作者甲", USER_ID, "合成作者甲")
