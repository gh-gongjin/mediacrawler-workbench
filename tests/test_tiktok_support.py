# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TikTok 支持的离线回归测试：输入解析、Cookie 登录、作品归一、存储字段映射与接入点。

这里不连 TikTok：TikTokApi 的会话不启动，接口对象用合成样本代替，
只验证「数据怎么进、怎么归一、怎么落」。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from base.base_crawler import AbstractStore
from media_platform.tiktok import helpers
from media_platform.tiktok import client as client_module
from media_platform.tiktok.client import (
    COMMENTS_NEED_LOGIN,
    SEARCH_NEEDS_LOGIN,
    TikTokAuthError,
    TikTokClient,
    TikTokFetchError,
)
from media_platform.tiktok.core import TikTokCrawler
from media_platform.tiktok.parser import (
    collect_medias,
    cover_url_of,
    image_urls_of,
    item_to_dict,
    pick_video_url,
    post_title,
    post_type_of,
    user_to_dict,
)
from store import tiktok as tiktok_store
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
        tiktok_store.TikTokStoreFactory,
        "create_store",
        staticmethod(lambda: store),
    )
    return store


def _fake_item(**overrides):
    item = {
        "id": "7234567890123456789",
        "desc": "Hello TikTok\nsecond line",
        "createTime": 1790812800,
        "author": {
            "id": "42",
            "uniqueId": "nasa",
            "nickname": "NASA",
            "avatarLarger": {"urlList": ["https://cdn.example.com/avatar.jpg"]},
        },
        "challenges": [{"title": "space"}, {"title": ""}],
        "music": {"title": "Space Song"},
        "statsV2": {
            "diggCount": "5",
            "commentCount": "2",
            "shareCount": "3",
            "playCount": "100",
            "collectCount": "4",
        },
        "video": {
            "downloadAddr": "https://cdn.example.com/v.mp4",
            "playAddr": "https://cdn.example.com/play.mp4",
            "cover": {"urlList": ["https://cdn.example.com/cover.jpg"]},
        },
        "imagePost": {
            "images": [{"imageURL": {"urlList": ["https://cdn.example.com/i1.jpg"]}}]
        },
    }
    item.update(overrides)
    return item


# --------------------------------------------------------------------- 输入解析


@pytest.mark.parametrize(
    "value,expected",
    [
        ("nasa", ("username", "nasa")),
        ("@nasa", ("username", "nasa")),
        ("  nasa  ", ("username", "nasa")),
        ("https://www.tiktok.com/@nasa", ("username", "nasa")),
        ("https://tiktok.com/@nasa/", ("username", "nasa")),
        ("tiktok.com/@nasa", ("username", "nasa")),
        ("nasa.official", ("username", "nasa.official")),
    ],
)
def test_parse_creator_input_accepts_common_forms(value, expected):
    assert helpers.parse_creator_input(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "https://vm.tiktok.com/ZMabc123/",
        "https://vt.tiktok.com/ZSabc123/",
        "https://www.tiktok.com/@nasa/video/7234567890123456789",
        "https://www.tiktok.com/@nasa/live",
        "https://www.tiktok.com/tag/space",
        "https://example.com/nasa",
        "bad name!",
        "a" * 25,
    ],
)
def test_parse_creator_input_rejects_unknown_input(value):
    with pytest.raises(helpers.TikTokInputError):
        helpers.parse_creator_input(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("7234567890123456789", "7234567890123456789"),
        ("https://www.tiktok.com/@nasa/video/7234567890123456789", "7234567890123456789"),
        ("https://www.tiktok.com/@nasa/video/7234567890123456789/", "7234567890123456789"),
        ("https://tiktok.com/video/7234567890123456789", "7234567890123456789"),
        ("  /7234567890123456789/  ", "7234567890123456789"),
    ],
)
def test_extract_video_id_accepts_common_forms(value, expected):
    assert helpers.extract_video_id(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "https://www.tiktok.com/@nasa",
        "https://www.tiktok.com/tag/space",
        "https://vm.tiktok.com/ZMabc123/",
        "https://example.com/@nasa/video/7234567890123456789",
        "nasa",
        "12345",
    ],
)
def test_extract_video_id_rejects_unknown_input(value):
    with pytest.raises(helpers.TikTokInputError):
        helpers.extract_video_id(value)


def test_split_inputs_accepts_comma_and_newline():
    assert helpers.split_inputs("nasa，esa\n@jaxa") == ["nasa", "esa", "@jaxa"]


def test_parse_cookie_string_keeps_equals_in_value():
    cookies = helpers.parse_cookie_string("sessionid=ab=cd; msToken=xyz; broken")
    assert cookies == {"sessionid": "ab=cd", "msToken": "xyz"}


def test_cookies_to_playwright_uses_tiktok_domain():
    cookies = helpers.cookies_to_playwright({"sessionid": "abc"})
    assert cookies == [
        {"name": "sessionid", "value": "abc", "domain": ".tiktok.com", "path": "/"}
    ]


def test_cookies_to_playwright_skips_cookies_chrome_would_reject():
    # __Host- 不能带 domain、名字带分隔符也会让整批 storage_state 被拒
    cookies = helpers.cookies_to_playwright({
        "sessionid": "abc",
        "__Host-GAPS": "host-only",
        "__Secure-3PSIDTS": "secure-value",
        "bad name": "x",
        "empty": "",
    })

    names = [item["name"] for item in cookies]
    assert names == ["sessionid", "__Secure-3PSIDTS"]
    assert cookies[1]["secure"] is True


def test_ms_token_from_reads_cookie_variants():
    assert helpers.ms_token_from({"msToken": " a "}) == "a"
    assert helpers.ms_token_from({"ms_token": "b"}) == "b"
    assert helpers.ms_token_from({}) == ""


@pytest.mark.parametrize(
    "cookies,expected",
    [
        ({"sessionid": "x"}, True),
        ({"sessionid_ss": "x"}, True),
        ({"sid_tt": "x"}, True),
        ({"msToken": "x"}, False),
        ({}, False),
    ],
)
def test_has_login_cookie_requires_session(cookies, expected):
    assert helpers.has_login_cookie(cookies) is expected


# --------------------------------------------------------------------- 展示规则


def test_post_title_uses_first_line_then_username():
    assert post_title("Hello\nsecond", "nasa") == "Hello"
    assert post_title("\n  \n", "nasa") == "nasa 的作品"
    assert post_title("", "") == "TikTok 作品"
    assert len(post_title("x" * 600, "nasa")) == 500


def test_user_to_dict_reads_user_info():
    profile = user_to_dict(
        {
            "userInfo": {
                "user": {
                    "id": "42",
                    "uniqueId": "nasa",
                    "nickname": "NASA",
                    "signature": "explore",
                    "followerCount": 100,
                    "followingCount": 3,
                    "heartCount": 1000,
                    "videoCount": 10,
                    "privateAccount": False,
                }
            }
        }
    )
    assert profile == {
        "id": "42",
        "username": "nasa",
        "nickname": "NASA",
        "signature": "explore",
        "followers": 100,
        "following": 3,
        "likes": 1000,
        "videos": 10,
        "private": False,
    }


def test_pick_video_url_prefers_download_address():
    item = _fake_item()
    assert pick_video_url(item) == "https://cdn.example.com/v.mp4"
    assert pick_video_url({"video": {"playAddr": "https://cdn.example.com/play.mp4"}}) == (
        "https://cdn.example.com/play.mp4"
    )
    assert pick_video_url({"video": {"downloadAddr": "ftp://nope"}}) == ""


def test_cover_and_images_come_from_url_lists():
    item = _fake_item()
    assert cover_url_of(item) == "https://cdn.example.com/cover.jpg"
    assert image_urls_of(item) == ["https://cdn.example.com/i1.jpg"]
    assert cover_url_of({"imagePost": {"images": [{"imageURL": {"urlList": ["https://cdn.example.com/i.jpg"]}}]}}) == (
        "https://cdn.example.com/i.jpg"
    )


def test_collect_medias_lists_images_then_video():
    medias, cover = collect_medias(_fake_item())
    assert medias == [
        ("https://cdn.example.com/i1.jpg", "image"),
        ("https://cdn.example.com/v.mp4", "video"),
    ]
    assert cover == "https://cdn.example.com/cover.jpg"


def test_post_type_of_splits_video_image_text():
    assert post_type_of(_fake_item()) == "video"
    assert post_type_of({"imagePost": {"images": [{"imageURL": {"urlList": ["a"]}}]}}) == "image"
    assert post_type_of({}) == "text"


def test_item_to_dict_normalizes_fields():
    item = item_to_dict(_fake_item())
    assert item["id"] == "7234567890123456789"
    assert item["created_at"] == 1790812800
    assert item["author"]["id"] == "42"
    assert item["username"] == "nasa"
    assert item["tags"] == ["space"]
    assert item["music"] == "Space Song"
    assert item["post_type"] == "video"
    assert item["liked"] == 5
    assert item["comment_count"] == 2
    assert item["share_count"] == 3
    assert item["play_count"] == 100
    assert item["collect_count"] == 4
    assert item["cover_url"] == "https://cdn.example.com/cover.jpg"
    assert item["medias"] == [
        ("https://cdn.example.com/i1.jpg", "image"),
        ("https://cdn.example.com/v.mp4", "video"),
    ]


def test_item_to_dict_accepts_string_avatar_from_page_data():
    """视频页内嵌数据里 avatarLarger 是字符串，接口数据里才是对象。"""
    item = item_to_dict(
        _fake_item(
            author={
                "id": "42",
                "uniqueId": "nasa",
                "nickname": "NASA",
                "avatarLarger": "https://cdn.example.com/avatar.jpg",
            }
        )
    )
    assert item["author"]["avatar"] == "https://cdn.example.com/avatar.jpg"


# --------------------------------------------------------------------- 客户端


def test_client_login_state_follows_session_cookie():
    assert TikTokClient(cookie="sessionid=abc").is_logged_in is True
    assert TikTokClient(cookie="msToken=abc").is_logged_in is False
    assert TikTokClient().is_logged_in is False


def test_client_proxy_normalizes_blank():
    assert TikTokClient(proxy="  ").proxy is None
    assert TikTokClient(proxy="http://127.0.0.1:7897").proxy == "http://127.0.0.1:7897"


def test_translate_maps_captcha_and_not_found():
    from TikTokApi.exceptions import CaptchaException, NotFoundException

    client = TikTokClient()
    captcha = client._translate(CaptchaException(None, "captcha"))
    assert isinstance(captcha, TikTokFetchError)
    assert not isinstance(captcha, TikTokAuthError)
    assert "验证码" in str(captcha)

    missing = client._translate(NotFoundException(None, "gone"))
    assert "不存在" in str(missing)


def test_translate_empty_response_asks_for_login_when_logged_out():
    from TikTokApi.exceptions import EmptyResponseException

    client = TikTokClient()
    search_error = client._translate(EmptyResponseException(None, ""), "关键词搜索")
    assert isinstance(search_error, TikTokAuthError)
    assert str(search_error) == SEARCH_NEEDS_LOGIN

    comment_error = client._translate(EmptyResponseException(None, ""), "读取评论")
    assert isinstance(comment_error, TikTokAuthError)
    assert str(comment_error) == COMMENTS_NEED_LOGIN


def test_translate_empty_response_with_login_is_risk_hint():
    from TikTokApi.exceptions import EmptyResponseException

    client = TikTokClient(cookie="sessionid=abc")
    error = client._translate(EmptyResponseException(None, ""), "关键词搜索")
    assert isinstance(error, TikTokFetchError)
    assert not isinstance(error, TikTokAuthError)
    assert "风控" in str(error)


def test_translate_maps_invalid_response_and_generic():
    from TikTokApi.exceptions import InvalidResponseException, TikTokException

    client = TikTokClient()
    assert "结构异常" in str(client._translate(InvalidResponseException(None, "bad")))
    assert "请求失败" in str(client._translate(TikTokException(None, "boom")))
    assert "读取账号失败" in str(client._translate(RuntimeError("boom"), "读取账号"))


def test_translate_empty_user_points_to_risk_control():
    client = TikTokClient()
    error = client._translate(KeyError("id"), "读取账号")
    assert "没有返回账号信息" in str(error)
    assert "风控" in str(error)


class _FakeApi:
    def __init__(self, *, item=None, user=None, videos=(), comments=(), search=()):
        self._item = item
        self._user = user
        self._videos = list(videos)
        self._comments = list(comments)
        self._search = list(search)
        self.requests: list[dict] = []
        self.user = self._user_factory
        self.search = SimpleNamespace(
            search_type=lambda term, kind, count: self._aiter(
                [SimpleNamespace(as_dict=raw) for raw in self._search]
            )
        )
        self.video = self._video_factory

    def _user_factory(self, username):
        return _FakeUser(username, self._user or {}, self._videos)

    def _video_factory(self, id):
        return SimpleNamespace(
            id=id,
            comments=lambda count: self._aiter(
                [SimpleNamespace(as_dict=raw) for raw in self._comments]
            ),
        )

    async def make_request(self, **kwargs):
        self.requests.append(kwargs)
        return self._item

    @staticmethod
    def _aiter(items):
        async def gen():
            for item in items:
                yield item

        return gen()


class _FakeUser:
    def __init__(self, username, info, videos):
        self._username = username
        self._info = info
        self._videos = list(videos)

    async def info(self):
        return self._info

    def videos(self, count):
        async def gen():
            for raw in self._videos:
                yield SimpleNamespace(as_dict=raw)

        return gen()


def test_fetch_video_reads_item_struct():
    client = TikTokClient(cookie="sessionid=abc")
    api = _FakeApi(item={"itemInfo": {"itemStruct": _fake_item()}})
    client._api = api

    item = asyncio.run(client.fetch_video("7234567890123456789"))

    assert item["id"] == "7234567890123456789"
    assert item["author"]["username"] == "nasa"
    assert api.requests == [
        {
            "url": "https://www.tiktok.com/api/item/detail/",
            "params": {"itemId": "7234567890123456789"},
        }
    ]


def test_fetch_video_without_item_is_clear_error():
    client = TikTokClient(cookie="sessionid=abc")
    client._api = _FakeApi(item={"itemInfo": {}})

    with pytest.raises(TikTokFetchError) as info:
        asyncio.run(client.fetch_video("7234567890123456789"))
    assert "不存在" in str(info.value)


def test_fetch_video_without_login_reads_page_embedded_data(monkeypatch):
    """匿名时签名接口必然返回空响应，改用视频页内嵌的 itemStruct。"""
    client = TikTokClient()
    api = _FakeApi(item=None)
    client._api = api
    seen: list[tuple[str, str]] = []

    async def fake_page(video_id, url=""):
        seen.append((video_id, url))
        return _fake_item()

    monkeypatch.setattr(client, "_fetch_video_from_page", fake_page)

    item = asyncio.run(
        client.fetch_video(
            "7234567890123456789", "https://www.tiktok.com/@nasa/video/7234567890123456789"
        )
    )

    assert item["id"] == "7234567890123456789"
    assert api.requests == []
    assert seen == [
        ("7234567890123456789", "https://www.tiktok.com/@nasa/video/7234567890123456789")
    ]


def test_fetch_video_without_login_and_page_data_is_auth_hint(monkeypatch):
    client = TikTokClient()
    client._api = _FakeApi(item=None)

    async def no_page(video_id, url=""):
        return None

    monkeypatch.setattr(client, "_fetch_video_from_page", no_page)

    with pytest.raises(TikTokAuthError) as info:
        asyncio.run(client.fetch_video("7234567890123456789"))
    assert "请登录" in str(info.value)


def test_fetch_user_videos_returns_profile_and_items():
    client = TikTokClient()
    client._api = _FakeApi(
        user={"userInfo": {"user": {"id": "42", "uniqueId": "nasa", "videoCount": 2}}},
        videos=[_fake_item(id="1"), _fake_item(id="2")],
    )

    profile, items = asyncio.run(client.fetch_user_videos("nasa", 5))

    assert profile["id"] == "42"
    assert [item["id"] for item in items] == ["1", "2"]


def test_fetch_comments_maps_fields():
    client = TikTokClient(cookie="sessionid=abc")
    client._api = _FakeApi(
        comments=[
            {
                "cid": "9001",
                "reply_id": "0",
                "text": "nice",
                "user": {"uid": "99", "unique_id": "someone", "nickname": "Some One"},
                "digg_count": 4,
                "reply_comment_total": 1,
                "create_time": 1790812800,
            }
        ]
    )

    comments = asyncio.run(client.fetch_comments("7234567890123456789", 5))

    assert comments == [
        {
            "id": "9001",
            "parent_id": "0",
            "text": "nice",
            "author": "Some One",
            "author_id": "99",
            "username": "someone",
            "likes": 4,
            "reply_count": 1,
            "created_at": 1790812800,
        }
    ]


def test_search_maps_item_structs():
    client = TikTokClient()
    client._api = _FakeApi(search=[_fake_item(id="1"), _fake_item(id="2")])

    items = asyncio.run(client.search("space", 5))

    assert [item["id"] for item in items] == ["1", "2"]


def test_client_without_session_reports_not_connected():
    client = TikTokClient()
    with pytest.raises(TikTokFetchError) as info:
        asyncio.run(client.fetch_user("nasa"))
    assert "尚未建立" in str(info.value)


def test_close_is_safe_without_session():
    asyncio.run(TikTokClient().close())


def test_connect_passes_cookies_as_storage_state(monkeypatch):
    captured: dict = {}

    class _FakeApi:
        async def create_sessions(self, **kwargs):
            captured.update(kwargs)

        async def close_sessions(self):
            pass

        async def stop_playwright(self):
            pass

    monkeypatch.setattr("media_platform.tiktok.client.TikTokApi", lambda: _FakeApi())

    client = TikTokClient(cookie="sessionid=abc; msToken=tok")
    asyncio.run(client.connect())

    # 库里那个 cookies 参数会把整串 Cookie 打散成假 Cookie，不能用
    assert "cookies" not in captured
    state = captured["context_options"]["storage_state"]
    assert {"name": "sessionid", "value": "abc", "domain": ".tiktok.com", "path": "/"} in state["cookies"]
    assert captured["ms_tokens"] == ["tok"]
    assert captured["page_factory"].__func__ is TikTokClient._make_page


def test_make_page_navigates_without_waiting_for_load(monkeypatch):
    class _FakePage:
        def __init__(self):
            self.goto_calls: list = []
            self.routes: list = []
            self.timeouts: list = []

        def set_default_navigation_timeout(self, value):
            self.timeouts.append(value)

        def set_default_timeout(self, value):
            self.timeouts.append(value)

        async def route(self, pattern, handler):
            self.routes.append((pattern, handler))

        async def goto(self, url, **kwargs):
            self.goto_calls.append((url, kwargs))
            return None

    class _FakeContext:
        def __init__(self, page):
            self._page = page

        async def new_page(self):
            return self._page

    class _FakeRequest:
        def __init__(self, resource_type):
            self.resource_type = resource_type

    class _FakeRoute:
        def __init__(self):
            self.aborted = False
            self.continued = False

        async def abort(self):
            self.aborted = True

        async def continue_(self):
            self.continued = True

    async def fake_stealth(_page):
        return None

    monkeypatch.setattr("media_platform.tiktok.client.stealth_async", fake_stealth)

    page = _FakePage()
    client = TikTokClient()
    created = asyncio.run(client._make_page(_FakeContext(page)))

    assert created._page is page
    url, kwargs = page.goto_calls[0]
    assert url == "https://www.tiktok.com"
    assert kwargs["wait_until"] == "commit"

    _pattern, handler = page.routes[0]
    heavy = _FakeRoute()
    asyncio.run(handler(heavy, _FakeRequest("image")))
    assert heavy.aborted is True

    light = _FakeRoute()
    asyncio.run(handler(light, _FakeRequest("script")))
    assert light.continued is True


def test_signing_page_does_not_wait_for_network_idle():
    # 登录后的首页一直在轮询，networkidle 永远到不了；改成等签名对象就绪
    class _FakePage:
        def __init__(self):
            self.states = []
            self.waited_js = None

        async def wait_for_load_state(self, state="load", timeout=None):
            self.states.append(state)

        async def wait_for_function(self, expression, timeout=None):
            self.waited_js = (expression, timeout)

    async def run():
        page = _FakePage()
        signing = client_module._SigningPage(page)
        await signing.wait_for_load_state("networkidle")

        await signing.wait_for_load_state("load")
        return page

    page = asyncio.run(run())

    assert page.states == ["load"]
    assert "byted_acrawler" in page.waited_js[0]


# --------------------------------------------------------------------- 核心映射


def test_post_info_is_built_from_normalized_item():
    info = TikTokCrawler()._build_post_info(item_to_dict(_fake_item()))

    assert info["post_id"] == "7234567890123456789"
    assert info["post_url"] == "https://www.tiktok.com/@nasa/video/7234567890123456789"
    assert info["post_type"] == "video"
    assert info["title"] == "Hello TikTok"
    assert info["body_text"] == "Hello TikTok\nsecond line"
    assert info["author"] == "NASA"
    assert info["author_id"] == "42"
    assert info["author_handle"] == "nasa"
    assert info["profile_url"] == "https://www.tiktok.com/@nasa"
    assert info["created_at"] == 1790812800
    assert info["tags"] == "space"
    assert info["cover_url"] == "https://cdn.example.com/cover.jpg"
    assert info["body_images"] == ["https://cdn.example.com/i1.jpg"]
    assert info["body_videos"] == ["https://cdn.example.com/v.mp4"]
    assert info["liked_count"] == 5
    assert info["comment_count"] == 2
    assert info["share_count"] == 3
    assert info["view_count"] == 100
    assert info["collect_count"] == 4


def test_post_info_falls_back_to_handle_in_title():
    info = TikTokCrawler()._build_post_info(item_to_dict({"id": "1", "desc": ""}))
    assert info["title"] == "TikTok 作品"
    assert info["post_url"] == "https://www.tiktok.com/video/1"
    assert info["cover_url"] == ""


def test_build_comment_maps_counts():
    comment = TikTokCrawler._build_comment(
        {
            "id": "9001",
            "parent_id": "0",
            "text": "nice",
            "author": "Some One",
            "author_id": "99",
            "likes": 4,
            "reply_count": 1,
            "created_at": 1790812800,
        }
    )
    assert comment == {
        "id": "9001",
        "parent_id": "0",
        "text": "nice",
        "author": "Some One",
        "author_id": "99",
        "likes": 4,
        "reply_count": 1,
        "created_at": 1790812800,
    }


def test_creator_crawl_sets_keyword_and_processes_items(monkeypatch):
    processed: list[str] = []
    keywords: list[str] = []

    class _Client:
        async def fetch_user_videos(self, username, limit):
            assert username == "nasa"
            return {"username": username, "videos": 3}, [
                {"id": "1"},
                {"id": "2"},
                {"id": "3"},
            ]

    crawler = TikTokCrawler()
    crawler.client = _Client()

    async def fake_process(item):
        processed.append(item["id"])
        keywords.append(source_keyword_var.get())

    monkeypatch.setattr(crawler, "_process_item", fake_process)
    asyncio.run(crawler.get_creator_videos(["@nasa"]))

    assert processed == ["1", "2", "3"]
    assert keywords == ["@nasa", "@nasa", "@nasa"]


def test_search_without_keywords_does_nothing(monkeypatch):
    crawler = TikTokCrawler()
    crawler.client = SimpleNamespace()
    monkeypatch.setattr("config.KEYWORDS", "")
    asyncio.run(crawler.search())


def test_specified_videos_parse_then_fetch(monkeypatch):
    fetched: list[str] = []
    keywords: list[str] = []

    class _Client:
        async def fetch_video(self, video_id, url=""):
            fetched.append(video_id)
            return {"id": video_id}

    crawler = TikTokCrawler()
    crawler.client = _Client()

    async def fake_process(item):
        keywords.append(source_keyword_var.get())

    monkeypatch.setattr(crawler, "_process_item", fake_process)
    asyncio.run(
        crawler.get_specified_videos(
            [
                "https://www.tiktok.com/@nasa/video/7234567890123456789",
                "https://vm.tiktok.com/ZMabc123/",
                "nasa",
            ]
        )
    )
    assert fetched == ["7234567890123456789"]
    assert keywords == ["https://www.tiktok.com/video/7234567890123456789"]


def test_comments_skip_when_logged_out(monkeypatch):
    crawler = TikTokCrawler()
    crawler.client = SimpleNamespace(is_logged_in=False)
    monkeypatch.setattr("config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES", 10)
    asyncio.run(crawler._store_comments("7234567890123456789"))


def test_start_search_without_cookie_does_not_start_browser(monkeypatch, caplog):
    monkeypatch.setattr("config.CRAWLER_TYPE", "search")
    monkeypatch.setattr("config.COOKIES", "")
    started: list[str] = []

    async def fake_connect(self):
        started.append("connect")

    monkeypatch.setattr(TikTokClient, "connect", fake_connect)

    with caplog.at_level("ERROR", logger="media-workbench"):
        asyncio.run(TikTokCrawler().start())

    assert started == []
    assert SEARCH_NEEDS_LOGIN in caplog.text


# --------------------------------------------------------------------- 存储映射


def test_post_record_mapping(capture_store):
    source_keyword_var.set("@nasa")
    asyncio.run(
        tiktok_store.update_tiktok_post(
            {
                "post_id": "7234567890123456789",
                "post_url": "https://www.tiktok.com/@nasa/video/7234567890123456789",
                "post_type": "video",
                "title": "Hello TikTok",
                "desc": "Hello TikTok",
                "body_text": "Hello TikTok",
                "created_at": 1790812800,
                "author": "NASA",
                "author_id": "42",
                "liked_count": 5,
                "comment_count": 2,
                "share_count": 3,
                "collect_count": 4,
                "view_count": 100,
                "tags": "space",
                "cover_url": "https://cdn.example.com/cover.jpg",
            }
        )
    )

    assert len(capture_store.contents) == 1
    item = capture_store.contents[0]
    assert item["post_id"] == "7234567890123456789"
    assert item["create_time"] == 1790812800
    assert item["comment_count"] == "2"
    assert item["share_count"] == "3"
    assert item["collect_count"] == "4"
    assert item["view_count"] == "100"
    assert item["nickname"] == "NASA"
    assert item["creator_hash"] != "42"
    assert len(item["creator_hash"]) == 16
    assert item["source_keyword"] == "@nasa"


def test_post_record_skips_missing_id(capture_store):
    asyncio.run(tiktok_store.update_tiktok_post({"post_id": "", "title": "x"}))
    assert capture_store.contents == []


def test_comment_record_mapping(capture_store):
    asyncio.run(
        tiktok_store.update_tiktok_comment(
            "7234567890123456789",
            {
                "id": "9001",
                "parent_id": "0",
                "text": "nice shot",
                "author": "someone",
                "author_id": "99",
                "likes": 4,
                "reply_count": 1,
                "created_at": 1790812800,
            },
        )
    )

    assert len(capture_store.comments) == 1
    item = capture_store.comments[0]
    assert item["comment_id"] == "9001"
    assert item["post_id"] == "7234567890123456789"
    assert item["parent_comment_id"] == "0"
    assert item["content"] == "nice shot"
    assert item["like_count"] == "4"
    assert item["sub_comment_count"] == "1"
    assert item["nickname"] == "someone"


# --------------------------------------------------------------------- 接入点


def test_crawler_factory_registers_tiktok():
    import main

    assert main.CrawlerFactory.CRAWLERS["tk"] is TikTokCrawler


def test_tiktok_is_registered_as_foreign_platform():
    from api.routers.data import PLATFORM_ALIASES, PLATFORMS

    assert "tk" in PLATFORMS
    assert PLATFORM_ALIASES["tiktok"] == "tk"
    assert PLATFORM_ALIASES["tk"] == "tk"


def test_data_api_maps_tiktok_folder_to_platform():
    from api.routers.data import _platform_from_path

    assert _platform_from_path("tk/jsonl/posts_2026-10-30.jsonl") == "tk"
    assert _platform_from_path("tk/media/7234567890/cover.jpg") == "tk"


def test_platform_enum_includes_tiktok():
    from api.schemas.crawler import PlatformEnum
    from cmd_arg.arg import PlatformEnum as CmdPlatformEnum

    assert PlatformEnum.TIKTOK == "tk"
    assert CmdPlatformEnum.TIKTOK == "tk"


def test_tiktok_is_a_no_browser_platform():
    from api.services.platform_auth import NO_BROWSER_PLATFORMS, PLATFORM_CATALOG

    assert "tk" in NO_BROWSER_PLATFORMS
    assert PLATFORM_CATALOG["tk"]["cookie"] is True
    assert PLATFORM_CATALOG["tk"]["scan"] is True
    assert PLATFORM_CATALOG["tk"]["domain"] == "tiktok.com"
    assert PLATFORM_CATALOG["tk"]["group"] == "foreign"


def test_tiktok_login_cookie_check():
    from api.services.login_probe import LOGIN_COOKIE_NAMES
    from api.services.platform_auth import ALL_REQUIRED_COOKIE_PLATFORMS, _check_cookie

    # 远程订阅重构后 tk 的登录判据补充了 sid_tt（与 sessionid 任一命中即可）
    assert LOGIN_COOKIE_NAMES["tk"] == ("sessionid", "sid_tt")
    assert "tk" not in ALL_REQUIRED_COOKIE_PLATFORMS
    assert _check_cookie("tk", {}) == "missing"
    assert _check_cookie("tk", {"msToken": "a"}) == "incomplete"
    assert _check_cookie("tk", {"sessionid": "s"}) == "ok"
