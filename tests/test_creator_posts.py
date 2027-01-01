# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Douyin creator content-list preview: normalization, pagination and endpoint."""

from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import crawler as crawler_router
from api.services import creator_favorites, douyin_resolver
from api.services.douyin_resolver import ResolverUnavailable
from media_platform.douyin.exception import DataFetchError
from tools.user_hash import anonymize_user_id

SEC_UID = "MS4wLjABAAAAtestcreator"


def _aweme(aweme_id: str, desc: str = "", likes: int = 0) -> dict:
    return {
        "aweme_id": aweme_id,
        "desc": desc,
        "create_time": 1720000000,
        "video": {
            "cover": {"url_list": [f"https://img/{aweme_id}.jpg"]},
        },
        "statistics": {
            "digg_count": likes,
            "comment_count": 2,
            "share_count": 1,
        },
        "author": {"nickname": "测试创作者", "uid": "9876543210"},
    }


def test_normalize_creator_post_flattens_payload():
    post = douyin_resolver.normalize_creator_post(_aweme("7525082444551310602", "标题", 9))

    assert post == {
        "id": "7525082444551310602",
        "title": "标题",
        "cover": "https://img/7525082444551310602.jpg",
        "likes": 9,
        "comments": 2,
        "shares": 1,
        "published_at": 1720000000,
        "url": "https://www.douyin.com/video/7525082444551310602",
    }


def test_normalize_creator_post_skips_missing_id():
    assert douyin_resolver.normalize_creator_post({"desc": "no id"}) is None


class _FakePage:
    """占位页面：真正的页面内请求由 _patch_page_fetch 替换。"""


class _FakePostsClient:
    def __init__(self, pages, profile=None):
        self.pages = list(pages)
        self.cursors = []
        self.counts = []
        self.profile = profile
        self.profile_calls = []
        self.playwright_page = _FakePage()


def _profile(aweme_count: int, status_code: int = 0) -> dict:
    return {"status_code": status_code, "user": {"aweme_count": aweme_count}}


def _patch_page_fetch(monkeypatch, client: _FakePostsClient) -> None:
    """把页面内请求换成预置响应，顺带记录 cursor 与 count。

    抖音的读接口只能从页面上下文里发（secsdk 在那里补签名），所以这里替换的
    是 _page_aweme_json 而不是客户端方法。
    """

    async def fake_page_json(page, uri, params):
        if uri == "/aweme/v1/web/aweme/post/":
            assert page is client.playwright_page
            client.cursors.append(params["max_cursor"])
            client.counts.append(params["count"])
            if not client.pages:
                raise AssertionError("作品列表请求次数超过预置页数")
            return client.pages.pop(0)
        if uri == "/aweme/v1/web/user/profile/other/":
            client.profile_calls.append(params["sec_user_id"])
            if isinstance(client.profile, Exception):
                raise client.profile
            if client.profile is None:
                raise AssertionError("get_user_info 不应被调用")
            return client.profile
        raise AssertionError(f"未预期的接口：{uri}")

    monkeypatch.setattr(douyin_resolver, "_page_aweme_json", fake_page_json)


@pytest.mark.asyncio
async def test_collect_posts_paginates_until_limit(monkeypatch):
    client = _FakePostsClient(
        [
            {
                "aweme_list": [_aweme("1"), _aweme("2")],
                "has_more": 1,
                "max_cursor": "10",
            },
            {
                "aweme_list": [_aweme("3"), _aweme("2")],
                "has_more": 0,
                "max_cursor": "20",
            },
        ]
    )
    _patch_page_fetch(monkeypatch, client)

    posts, cursor, has_more = await douyin_resolver._collect_creator_posts(
        client, SEC_UID, 5
    )

    assert [item["aweme_id"] for item in posts] == ["1", "2", "3"]
    assert client.cursors == ["0", "10"]
    # 每批只请求还差的条数，避免 max_cursor 跨过未消费的条目
    assert client.counts == [5, 3]
    assert cursor == ""
    assert has_more is False


@pytest.mark.asyncio
async def test_collect_posts_stops_at_limit_without_extra_page(monkeypatch):
    client = _FakePostsClient(
        [
            {
                "aweme_list": [_aweme("1"), _aweme("2"), _aweme("3")],
                "has_more": 1,
                "max_cursor": "10",
            },
        ]
    )
    _patch_page_fetch(monkeypatch, client)

    posts, cursor, has_more = await douyin_resolver._collect_creator_posts(
        client, SEC_UID, 2
    )

    assert [item["aweme_id"] for item in posts] == ["1", "2"]
    assert client.cursors == ["0"]
    assert client.counts == [2]
    assert cursor == "10"
    assert has_more is True


@pytest.mark.asyncio
async def test_collect_posts_resumes_from_cursor(monkeypatch):
    client = _FakePostsClient(
        [
            {
                "aweme_list": [_aweme("31"), _aweme("32")],
                "has_more": 1,
                "max_cursor": "40",
            },
        ]
    )
    _patch_page_fetch(monkeypatch, client)

    posts, cursor, has_more = await douyin_resolver._collect_creator_posts(
        client, SEC_UID, 2, "30"
    )

    assert [item["aweme_id"] for item in posts] == ["31", "32"]
    assert client.cursors == ["30"]
    assert client.counts == [2]
    assert cursor == "40"
    assert has_more is True


@pytest.mark.asyncio
async def test_collect_posts_caps_count_at_page_size(monkeypatch):
    """一次最多取 18 条，剩余的靠继续翻页补齐。"""
    client = _FakePostsClient(
        [
            {"aweme_list": [_aweme(str(i)) for i in range(18)], "has_more": 1, "max_cursor": "a"},
            {"aweme_list": [_aweme(str(i)) for i in range(18, 22)], "has_more": 0, "max_cursor": "b"},
        ]
    )
    _patch_page_fetch(monkeypatch, client)

    posts, _cursor, _has_more = await douyin_resolver._collect_creator_posts(
        client, SEC_UID, 20
    )

    assert len(posts) == 20
    assert client.counts == [18, 2]


@pytest.mark.asyncio
async def test_page_json_raises_on_empty_body():
    """抖音静默拒绝时返回 200 + 空 body，必须当成失败而不是空列表。"""

    class _EmptyPage:
        async def evaluate(self, script, arg):
            return {"status": 200, "body": ""}

    with pytest.raises(DataFetchError):
        await douyin_resolver._page_aweme_json(
            _EmptyPage(), "/aweme/v1/web/aweme/post/", {"sec_user_id": SEC_UID}
        )


@pytest.mark.asyncio
async def test_page_json_records_api_result(monkeypatch):
    """读接口的成败要写回平台配置，平台列表才能显示真实可用性。"""
    calls = []
    monkeypatch.setattr(
        douyin_resolver,
        "_mark_api_result",
        lambda ok, reason="": calls.append((ok, reason)),
    )

    class _Page:
        def __init__(self, body):
            self.body = body

        async def evaluate(self, script, arg):
            return {"status": 200, "body": self.body}

    payload = await douyin_resolver._page_aweme_json(
        _Page('{"aweme_list": []}'),
        "/aweme/v1/web/aweme/post/",
        {"sec_user_id": SEC_UID},
    )

    assert payload == {"aweme_list": []}
    assert calls == [(True, "")]

    calls.clear()
    with pytest.raises(DataFetchError):
        await douyin_resolver._page_aweme_json(
            _Page(""), "/aweme/v1/web/aweme/post/", {"sec_user_id": SEC_UID}
        )

    assert calls and calls[0][0] is False
    assert "空响应" in calls[0][1]


@pytest.mark.asyncio
async def test_fetch_creator_posts_uses_logged_in_client(monkeypatch):
    client = _FakePostsClient(
        [
            {
                "aweme_list": [_aweme("1", "第一条", 3), _aweme("2", "", 1)],
                "has_more": 0,
                "max_cursor": "0",
            }
        ],
        profile=_profile(199),
    )
    _patch_page_fetch(monkeypatch, client)

    @asynccontextmanager
    async def fake_open():
        yield client

    monkeypatch.setattr(douyin_resolver, "open_douyin_client", fake_open)

    result = await douyin_resolver.fetch_douyin_creator_posts(SEC_UID, 2)

    assert result["creator_id"] == SEC_UID
    assert result["nickname"] == "测试创作者"
    assert result["creator_hash"] == anonymize_user_id("9876543210")
    assert [post["id"] for post in result["posts"]] == ["1", "2"]
    assert result["cursor"] == ""
    assert result["has_more"] is False
    assert result["aweme_count"] == 199
    assert client.profile_calls == [SEC_UID]


@pytest.mark.asyncio
async def test_fetch_creator_posts_skips_the_profile_call_when_paging(monkeypatch):
    client = _FakePostsClient(
        [{"aweme_list": [_aweme("31")], "has_more": 1, "max_cursor": "40"}],
        profile=_profile(199),
    )
    _patch_page_fetch(monkeypatch, client)

    @asynccontextmanager
    async def fake_open():
        yield client

    monkeypatch.setattr(douyin_resolver, "open_douyin_client", fake_open)

    result = await douyin_resolver.fetch_douyin_creator_posts(SEC_UID, 1, "30")

    assert result["aweme_count"] == 0
    assert client.profile_calls == []


@pytest.mark.asyncio
async def test_fetch_creator_posts_keeps_the_list_when_the_profile_is_refused(monkeypatch):
    client = _FakePostsClient(
        [{"aweme_list": [_aweme("1")], "has_more": 0, "max_cursor": "0"}],
        profile=_profile(0, status_code=2),
    )
    _patch_page_fetch(monkeypatch, client)

    @asynccontextmanager
    async def fake_open():
        yield client

    monkeypatch.setattr(douyin_resolver, "open_douyin_client", fake_open)

    result = await douyin_resolver.fetch_douyin_creator_posts(SEC_UID, 2)

    assert result["aweme_count"] == 0
    assert [post["id"] for post in result["posts"]] == ["1"]


@pytest.mark.asyncio
async def test_fetch_creator_posts_survives_a_profile_timeout(monkeypatch):
    client = _FakePostsClient(
        [{"aweme_list": [_aweme("1")], "has_more": 0, "max_cursor": "0"}],
        profile=TimeoutError("profile call timed out"),
    )
    _patch_page_fetch(monkeypatch, client)

    @asynccontextmanager
    async def fake_open():
        yield client

    monkeypatch.setattr(douyin_resolver, "open_douyin_client", fake_open)

    result = await douyin_resolver.fetch_douyin_creator_posts(SEC_UID, 2)

    assert result["aweme_count"] == 0
    assert [post["id"] for post in result["posts"]] == ["1"]


class _FakeProcess:
    def poll(self):
        return None


def _client() -> TestClient:
    return TestClient(app)


def test_creator_posts_endpoint_returns_posts(monkeypatch):
    seen = {}

    async def fake_fetch(creator_id, limit, cursor=""):
        seen.update(creator_id=creator_id, limit=limit, cursor=cursor)
        return {
            "creator_id": creator_id,
            "nickname": "测试创作者",
            "aweme_count": 199,
            "posts": [douyin_resolver.normalize_creator_post(_aweme("1"))],
            "cursor": "30",
            "has_more": True,
        }

    monkeypatch.setattr(crawler_router, "fetch_douyin_creator_posts", fake_fetch)
    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)

    response = _client().post(
        "/api/crawler/creator-posts",
        json={
            "platform": "dy",
            "creator_id": SEC_UID,
            "limit": 5,
            "cursor": "18",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["posts"][0]["id"] == "1"
    assert body["cursor"] == "30"
    assert body["has_more"] is True
    assert body["aweme_count"] == 199
    assert seen == {"creator_id": SEC_UID, "limit": 5, "cursor": "18"}


def test_creator_posts_rejects_other_platforms(monkeypatch):
    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)

    response = _client().post(
        "/api/crawler/creator-posts",
        json={"platform": "xhs", "creator_id": "abc"},
    )

    assert response.status_code == 400


def test_creator_posts_rejects_while_crawler_runs(monkeypatch):
    monkeypatch.setattr(crawler_router.crawler_manager, "process", _FakeProcess())

    response = _client().post(
        "/api/crawler/creator-posts",
        json={"platform": "dy", "creator_id": SEC_UID},
    )

    assert response.status_code == 409


def test_creator_posts_maps_resolver_unavailable_to_503(monkeypatch):
    async def fake_fetch(creator_id, limit, cursor=""):
        raise ResolverUnavailable("登录状态不可用")

    monkeypatch.setattr(crawler_router, "fetch_douyin_creator_posts", fake_fetch)
    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)

    response = _client().post(
        "/api/crawler/creator-posts",
        json={"platform": "dy", "creator_id": SEC_UID},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "登录状态不可用"


def test_creator_posts_maps_unknown_creator_to_400(monkeypatch):
    async def fake_fetch(creator_id, limit, cursor=""):
        raise ValueError("未找到创作者：nobody")

    monkeypatch.setattr(crawler_router, "fetch_douyin_creator_posts", fake_fetch)
    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)

    response = _client().post(
        "/api/crawler/creator-posts",
        json={"platform": "dy", "creator_id": "nobody"},
    )

    assert response.status_code == 400
    assert "未找到创作者" in response.json()["detail"]


def test_creator_posts_endpoint_persists_hash_on_favorite(monkeypatch, tmp_path):
    hash_value = anonymize_user_id("9876543210")

    async def fake_fetch(creator_id, limit, cursor=""):
        return {
            "creator_id": creator_id,
            "nickname": "测试创作者",
            "creator_hash": hash_value,
            "posts": [],
            "cursor": "",
            "has_more": False,
        }

    monkeypatch.setattr(crawler_router, "fetch_douyin_creator_posts", fake_fetch)
    monkeypatch.setattr(crawler_router.crawler_manager, "process", None)
    monkeypatch.setattr(
        creator_favorites, "FAVORITES_PATH", tmp_path / "creator_favorites.json"
    )
    creator_favorites.save_favorite({"platform": "dy", "creator_id": SEC_UID})

    response = _client().post(
        "/api/crawler/creator-posts",
        json={"platform": "dy", "creator_id": SEC_UID},
    )

    assert response.status_code == 200
    assert response.json()["creator_hash"] == hash_value
    assert creator_favorites.get_creator_hash("dy", SEC_UID) == hash_value


@pytest.mark.asyncio
async def test_page_json_retries_once_when_argus_blocks_signature(monkeypatch):
    """浏览器首次请求常被判 Sign Invalid，同一页面隔一秒重发即成功。"""
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(douyin_resolver.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(douyin_resolver, "_mark_api_result", lambda *a, **k: None)

    class _Page:
        def __init__(self):
            self.calls = 0

        async def evaluate(self, script, arg):
            self.calls += 1
            if self.calls == 1:
                return {
                    "status": 403,
                    "body": "Blocked by ArgusSecurityPlugin Sign Invalid",
                }
            return {"status": 200, "body": '{"aweme_list": [{"aweme_id": "1"}]}'}

    page = _Page()
    payload = await douyin_resolver._page_aweme_json(
        page, "/aweme/v1/web/aweme/post/", {"sec_user_id": SEC_UID}
    )

    assert page.calls == 2
    assert sleeps == [douyin_resolver._ARGUS_RETRY_DELAY]
    assert payload["aweme_list"][0]["aweme_id"] == "1"


@pytest.mark.asyncio
async def test_page_json_gives_up_after_argus_retry(monkeypatch):
    """两次都被网关拦下时仍按失败上报，不无限重试。"""
    async def fake_sleep(_seconds):
        return None

    monkeypatch.setattr(douyin_resolver.asyncio, "sleep", fake_sleep)
    marked = []
    monkeypatch.setattr(
        douyin_resolver, "_mark_api_result", lambda ok, reason="": marked.append(ok)
    )

    class _Page:
        def __init__(self):
            self.calls = 0

        async def evaluate(self, script, arg):
            self.calls += 1
            return {
                "status": 403,
                "body": "Blocked by ArgusSecurityPlugin Sign Invalid",
            }

    page = _Page()
    with pytest.raises(DataFetchError) as excinfo:
        await douyin_resolver._page_aweme_json(
            page, "/aweme/v1/web/aweme/post/", {"sec_user_id": SEC_UID}
        )

    assert page.calls == 2
    assert "ArgusSecurityPlugin" in str(excinfo.value)
    assert marked == [False]


@pytest.mark.asyncio
async def test_wait_for_uifid_cookie_fast_path_and_polling(monkeypatch):
    async def fake_sleep(_seconds):
        return None

    monkeypatch.setattr(douyin_resolver.asyncio, "sleep", fake_sleep)

    # 已有 UIFID 时直接返回，不调用 wait_for_load_state 或 context.cookies
    class _NoCallPage:
        async def wait_for_load_state(self, *args, **kwargs):
            raise AssertionError("should not wait when UIFID already exists")

    d, s = await douyin_resolver._wait_for_uifid_cookie(
        _NoCallPage(), None, {"UIFID": "abc"}, "UIFID=abc"
    )
    assert d == {"UIFID": "abc"}
    assert s == "UIFID=abc"

    # 缺失 UIFID 时轮询等待页面写入 UIFID_TEMP
    class _Ctx:
        def __init__(self):
            self.calls = 0

        async def cookies(self):
            self.calls += 1
            if self.calls == 1:
                return [{"name": "sessionid", "value": "s1"}]
            return [
                {"name": "sessionid", "value": "s1"},
                {"name": "UIFID_TEMP", "value": "tmp_uifid"},
            ]

    class _Page:
        async def wait_for_load_state(self, *args, **kwargs):
            return None

    ctx = _Ctx()
    d2, s2 = await douyin_resolver._wait_for_uifid_cookie(
        _Page(), ctx, {"sessionid": "s1"}, "sessionid=s1", timeout=2.0
    )
    assert ctx.calls == 2
    assert d2["UIFID_TEMP"] == "tmp_uifid"
    assert "UIFID_TEMP=tmp_uifid" in s2


@pytest.mark.asyncio
async def test_page_json_uifid_expired_vs_valid_session_message(monkeypatch):
    async def fake_sleep(_seconds):
        return None

    monkeypatch.setattr(douyin_resolver.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(douyin_resolver, "_mark_api_result", lambda ok, reason="": None)

    from api.services import platform_auth

    class _Ctx:
        async def cookies(self):
            return [{"name": "sessionid", "value": "s1"}]

    class _Page:
        context = _Ctx()

        async def evaluate(self, script, arg):
            return {
                "status": 403,
                "body": "Blocked by ArgusSecurityPlugin Uifid Not Found",
            }

    # 登录态已过期：明确引导重新扫码（sid_guard_expired 接收 dict 并返回 (bool, str)）
    seen_args = []

    def _expired(cookie_dict):
        seen_args.append(cookie_dict)
        return (True, "expired")

    monkeypatch.setattr(platform_auth, "sid_guard_expired", _expired)
    with pytest.raises(DataFetchError) as exc_expired:
        await douyin_resolver._page_aweme_json(
            _Page(), "/aweme/v1/web/aweme/post/", {"sec_user_id": SEC_UID}
        )
    assert isinstance(seen_args[0], dict) and seen_args[0]["sessionid"] == "s1"
    assert "重新扫码" in str(exc_expired.value)

    # 登录态未过期：保留原始网关错误，不引导白扫码
    monkeypatch.setattr(platform_auth, "sid_guard_expired", lambda cookie_dict: (False, ""))
    with pytest.raises(DataFetchError) as exc_valid:
        await douyin_resolver._page_aweme_json(
            _Page(), "/aweme/v1/web/aweme/post/", {"sec_user_id": SEC_UID}
        )
    assert "重新扫码" not in str(exc_valid.value)
    assert "有效期" not in str(exc_valid.value)
    assert "Uifid Not Found" in str(exc_valid.value)


@pytest.mark.asyncio
async def test_collect_creator_posts_falls_back_to_signed_client_on_argus_block(monkeypatch):
    async def fail_argus(*args, **kwargs):
        raise DataFetchError("抖音接口返回的不是 JSON：Blocked by ArgusSecurityPlugin Uifid Not Found")

    monkeypatch.setattr(douyin_resolver, "_page_aweme_json", fail_argus)
    marked = []
    monkeypatch.setattr(douyin_resolver, "_mark_api_result", lambda ok, reason="": marked.append(ok))

    class _FakeClient:
        playwright_page = object()

        async def get(self, uri, params):
            assert uri == "/aweme/v1/web/aweme/post/"
            assert params["sec_user_id"] == SEC_UID
            return {
                "aweme_list": [{"aweme_id": "999", "desc": "ok"}],
                "max_cursor": "123",
                "has_more": False,
            }

    items, next_cursor, has_more = await douyin_resolver._collect_creator_posts(
        _FakeClient(), SEC_UID, limit=6, cursor=""
    )
    assert [it["aweme_id"] for it in items] == ["999"]
    assert next_cursor == ""
    assert has_more is False
    assert marked == [True]


def test_detect_account_status_deactivated_private_and_active():
    # 实测注销/重置特征：纯数字昵称 + 空简介 + 0 作品
    assert (
        douyin_resolver.detect_account_status(
            {"status_code": 0, "user": {"nickname": "75431736919", "aweme_count": 0, "signature": "", "secret": 0}},
            posts_count=0,
        )
        == "deactivated"
    )
    # 正常有作品的纯数字昵称不能误判为注销
    assert (
        douyin_resolver.detect_account_status(
            {"status_code": 0, "user": {"nickname": "75431736919", "aweme_count": 12, "signature": ""}},
            posts_count=0,
        )
        == "active"
    )
    assert (
        douyin_resolver.detect_account_status(
            {"status_code": 0, "user": {"nickname": "普通昵称", "aweme_count": 0, "secret": 1, "signature": "hi"}},
            posts_count=0,
        )
        == "private"
    )
    assert douyin_resolver.detect_account_status({"status_code": 0}, posts_count=0) == "deactivated"
    assert douyin_resolver.detect_account_status({}, posts_count=3) == "active"


def test_douyin_crawler_sync_account_status_marks_deactivated(tmp_path, monkeypatch):
    from api.services import creator_favorites
    from media_platform.douyin.core import DouYinCrawler

    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", tmp_path / "favs.json")
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": SEC_UID, "nickname": "抑郁鱼"}
    )
    DouYinCrawler._sync_creator_account_status(
        SEC_UID,
        {"status_code": 0, "user": {"nickname": "75431736919", "aweme_count": 0, "signature": ""}},
        posts_count=0,
    )
    loaded = creator_favorites.load_favorites("dy")
    assert loaded[0]["account_status"] == "deactivated"
