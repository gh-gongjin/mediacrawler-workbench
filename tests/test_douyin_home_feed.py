# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音首页推荐流（homefeed）参数与循环回归测试。不发起网络请求。"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from media_platform.douyin import core as douyin_core
from media_platform.douyin.client import DouYinClient
from media_platform.douyin.core import DouYinCrawler
from media_platform.douyin.exception import DouYinEmptyResponseError


class _StubPage:
    async def evaluate(self, expression):  # noqa: ANN001
        return {}


def _make_client() -> DouYinClient:
    return DouYinClient(
        headers={"User-Agent": "test-user-agent", "Cookie": "a=1"},
        playwright_page=_StubPage(),
        cookie_dict={},
    )


@pytest.mark.asyncio
async def test_home_feed_client_passes_refresh_index(monkeypatch):
    captured: dict = {}

    async def fake_get(uri, params=None, headers=None):  # noqa: ANN001
        captured["uri"] = uri
        captured["params"] = dict(params or {})
        return {"aweme_list": []}

    client = _make_client()
    monkeypatch.setattr(client, "get", fake_get)

    await client.get_home_feed(count=8, refresh_index=3)

    assert captured["uri"] == "/aweme/v1/web/tab/feed/"
    assert captured["params"]["count"] == 8
    assert captured["params"]["refresh_index"] == 3


@pytest.mark.asyncio
async def test_home_feed_dedupes_and_stops_at_limit(monkeypatch):
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 3)
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_SLEEP_SEC", 0)

    batches = [
        {
            "aweme_list": [
                {"aweme_id": "a1", "desc": "作品 1"},
                {"aweme_id": "a2", "desc": "作品 2"},
                {"aweme_id": "a1", "desc": "作品 1"},
            ]
        },
        {"aweme_list": [{"aweme_id": "a3", "desc": "作品 3"}, {"aweme_id": "a4", "desc": "作品 4"}]},
    ]
    calls: list[tuple[int, int]] = []

    async def fake_feed(count=10, refresh_index=1):  # noqa: ANN001
        calls.append((count, refresh_index))
        index = len(calls) - 1
        return batches[index] if index < len(batches) else {"aweme_list": []}

    crawler = DouYinCrawler()
    crawler.dy_client = type("Client", (), {"get_home_feed": staticmethod(fake_feed)})()

    saved: list[str] = []
    downloaded: list[str] = []
    commented: list[list[str]] = []
    skipped: list[int] = []
    stops: list[tuple] = []

    async def fake_update(aweme_item):  # noqa: ANN001
        saved.append(aweme_item["aweme_id"])

    async def fake_download(aweme_item):  # noqa: ANN001
        downloaded.append(aweme_item["aweme_id"])

    async def fake_comments(ids):  # noqa: ANN001
        commented.append(list(ids))

    async def fake_skipped(count):  # noqa: ANN001
        skipped.append(count)

    async def fake_stop(reason, detail=""):  # noqa: ANN001
        stops.append((reason, detail))

    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fake_update)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)
    monkeypatch.setattr(douyin_core, "record_skipped", fake_skipped)
    monkeypatch.setattr(douyin_core, "set_stop_reason", fake_stop)

    await crawler.get_home_feed()

    assert saved == ["a1", "a2", "a3"]
    assert downloaded == ["a1", "a2", "a3"]
    assert commented == [["a1", "a2"], ["a3"]]
    assert skipped == [1]
    assert stops == []
    assert calls == [(10, 1), (10, 2)]


@pytest.mark.asyncio
async def test_home_feed_skips_content_less_cards(monkeypatch):
    """推荐流里的推荐位/直播卡片（如 aweme_type=101，无文案无媒体）不入库、不下载、不占配额。"""
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 3)
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_SLEEP_SEC", 0)

    batches = [
        {
            "aweme_list": [
                {"aweme_id": "blank1", "aweme_type": 101},
                {"aweme_id": "v1", "desc": "有文案", "aweme_type": 0},
            ]
        },
        {
            "aweme_list": [
                {
                    "aweme_id": "g1",
                    "desc": "",
                    "images": [{"url_list": ["http://x/i.jpg"]}],
                },
                {
                    "aweme_id": "vid1",
                    "desc": "",
                    "video": {"play_addr": {"url_list": ["http://x/v.mp4"]}},
                },
                # 只有封面、没有可下载视频的卡片也算无内容
                {
                    "aweme_id": "cover_only",
                    "video": {"raw_cover": {"url_list": ["http://x/c.jpg"]}},
                },
            ]
        },
    ]
    calls: list[int] = []

    async def fake_feed(count=10, refresh_index=1):  # noqa: ANN001
        calls.append(refresh_index)
        index = len(calls) - 1
        return batches[index] if index < len(batches) else {"aweme_list": []}

    crawler = DouYinCrawler()
    crawler.dy_client = type("Client", (), {"get_home_feed": staticmethod(fake_feed)})()

    saved: list[str] = []
    downloaded: list[str] = []
    skipped: list[int] = []

    async def fake_update(aweme_item):  # noqa: ANN001
        saved.append(aweme_item["aweme_id"])

    async def fake_download(aweme_item):  # noqa: ANN001
        downloaded.append(aweme_item["aweme_id"])

    async def fake_comments(ids):  # noqa: ANN001
        pass

    async def fake_skipped(count):  # noqa: ANN001
        skipped.append(count)

    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fake_update)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)
    monkeypatch.setattr(douyin_core, "record_skipped", fake_skipped)

    await crawler.get_home_feed()

    assert saved == ["v1", "g1", "vid1"]
    assert downloaded == saved
    # 无内容卡片不算「重复跳过」
    assert skipped == []


@pytest.mark.asyncio
async def test_home_feed_preview_writes_candidates_without_storing(monkeypatch, tmp_path):
    """预览模式只落候选文件：不入库、不下载媒体、不取评论，并过滤无内容卡片。"""
    preview_file = tmp_path / "homefeed_preview_dy_run1.json"
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 5)
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_SLEEP_SEC", 0)
    monkeypatch.setattr(douyin_core.config, "PREVIEW_ONLY", True)
    monkeypatch.setattr(douyin_core.config, "HOMEFEED_PREVIEW_PATH", str(preview_file))

    batch = {
        "aweme_list": [
            {"aweme_id": "blank1", "aweme_type": 101},
            {
                "aweme_id": "v1",
                "desc": "视频作品",
                "author": {"nickname": "作者甲"},
                "statistics": {"digg_count": "128"},
                "video": {
                    "duration": 153000,
                    "play_addr": {"url_list": ["http://x/v.mp4"]},
                    "cover": {"url_list": ["http://x/c.jpg"]},
                },
            },
            {
                "aweme_id": "g1",
                "desc": "图集作品",
                "images": [{"url_list": ["http://x/i1.jpg"]}],
            },
        ]
    }
    calls: list[int] = []

    async def fake_feed(count=10, refresh_index=1):  # noqa: ANN001
        calls.append(refresh_index)
        return batch if len(calls) == 1 else {"aweme_list": []}

    crawler = DouYinCrawler()
    crawler.dy_client = type("Client", (), {"get_home_feed": staticmethod(fake_feed)})()

    stored: list[str] = []
    downloaded: list[str] = []
    commented: list[list[str]] = []
    discovered: list[int] = []

    async def fake_update(aweme_item):  # noqa: ANN001
        stored.append(aweme_item["aweme_id"])

    async def fake_download(aweme_item):  # noqa: ANN001
        downloaded.append(aweme_item["aweme_id"])

    async def fake_comments(ids):  # noqa: ANN001
        commented.append(list(ids))

    async def fake_discovered(count, creator_id=""):  # noqa: ANN001
        discovered.append(count)

    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fake_update)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)
    monkeypatch.setattr(douyin_core, "record_discovered_contents", fake_discovered)

    await crawler.get_home_feed()

    assert preview_file.is_file()
    payload = json.loads(preview_file.read_text(encoding="utf-8"))
    assert payload["platform"] == "dy"
    candidates = payload["candidates"]
    assert [item["aweme_id"] for item in candidates] == ["v1", "g1"]

    video = candidates[0]
    assert video["title"] == "视频作品"
    assert video["author"] == "作者甲"
    assert video["cover"] == "http://x/c.jpg"
    assert video["liked_count"] == 128
    assert video["duration_ms"] == 153000
    assert video["kind"] == "video"
    assert video["url"] == "https://www.douyin.com/video/v1"

    gallery = candidates[1]
    assert gallery["cover"] == "http://x/i1.jpg"
    assert gallery["kind"] == "gallery"
    assert gallery["url"] == "https://www.douyin.com/note/g1"

    assert stored == []
    assert downloaded == []
    assert commented == []
    assert discovered == [2]


@pytest.mark.asyncio
async def test_search_preview_writes_candidates_with_play_url(monkeypatch, tmp_path):
    """关键词预览只写候选：带一条临时播放地址，不入库、不下载、不取评论。"""
    preview_file = tmp_path / "search_preview_dy_run2.json"
    monkeypatch.setattr(douyin_core.config, "KEYWORDS", "露营装备")
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 3)
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_SLEEP_SEC", 0)
    monkeypatch.setattr(douyin_core.config, "PREVIEW_ONLY", True)
    monkeypatch.setattr(douyin_core.config, "HOMEFEED_PREVIEW_PATH", str(preview_file))

    payload = {
        "status_code": 0,
        "extra": {"logid": "log1"},
        "data": [
            {
                "aweme_info": {
                    "aweme_id": "sv1",
                    "desc": "搜索视频",
                    "author": {"nickname": "作者乙"},
                    "statistics": {"digg_count": 66},
                    "video": {
                        "duration": 61000,
                        "play_addr": {"url_list": ["http://x/play.mp4"]},
                        "cover": {"url_list": ["http://x/cover.jpg"]},
                    },
                }
            },
            {
                "aweme_info": {
                    "aweme_id": "sg1",
                    "desc": "搜索图集",
                    "images": [{"url_list": ["http://x/i.jpg"]}],
                }
            },
        ],
    }
    calls: list[dict] = []

    async def fake_search(**kwargs):  # noqa: ANN003
        calls.append(kwargs)
        return payload if len(calls) == 1 else {"status_code": 0, "data": []}

    crawler = DouYinCrawler()
    crawler.dy_client = type(
        "Client", (), {"search_info_by_keyword": staticmethod(fake_search)}
    )()

    async def fail_store(aweme_item):  # noqa: ANN001
        raise AssertionError("预览不得入库")

    async def fail_download(aweme_item):  # noqa: ANN001
        raise AssertionError("预览不得下载")

    async def fail_comments(ids):  # noqa: ANN001
        raise AssertionError("预览不得抓评论")

    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fail_store)
    monkeypatch.setattr(crawler, "download_media", fail_download)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fail_comments)

    discovered: list[int] = []

    async def fake_discovered(count, creator_id=""):  # noqa: ANN001
        discovered.append(count)

    monkeypatch.setattr(douyin_core, "record_discovered_contents", fake_discovered)

    await crawler.search_preview()

    assert preview_file.is_file()
    candidates = json.loads(preview_file.read_text(encoding="utf-8"))["candidates"]
    assert [item["aweme_id"] for item in candidates] == ["sv1", "sg1"]
    assert candidates[0]["play_url"] == "http://x/play.mp4"
    assert candidates[0]["duration_ms"] == 61000
    assert candidates[1]["kind"] == "gallery"
    assert candidates[1]["play_url"] == ""
    assert len(calls) == 2
    assert discovered == [2]


@pytest.mark.asyncio
async def test_search_preview_requires_candidate_path(monkeypatch):
    monkeypatch.setattr(douyin_core.config, "PREVIEW_ONLY", True)
    monkeypatch.setattr(douyin_core.config, "HOMEFEED_PREVIEW_PATH", "")

    async def fake_search(**kwargs):  # noqa: ANN003
        raise AssertionError("缺少落盘路径时不该再去请求搜索接口")

    crawler = DouYinCrawler()
    crawler.dy_client = type(
        "Client", (), {"search_info_by_keyword": staticmethod(fake_search)}
    )()

    await crawler.search_preview()


@pytest.mark.asyncio
async def test_home_feed_preview_requires_candidate_path(monkeypatch):
    monkeypatch.setattr(douyin_core.config, "PREVIEW_ONLY", True)
    monkeypatch.setattr(douyin_core.config, "HOMEFEED_PREVIEW_PATH", "")

    async def fake_feed(count=10, refresh_index=1):  # noqa: ANN001
        raise AssertionError("缺少落盘路径时不该再去请求首页推荐流")

    crawler = DouYinCrawler()
    crawler.dy_client = type("Client", (), {"get_home_feed": staticmethod(fake_feed)})()

    stops: list[tuple] = []

    async def fake_stop(reason, detail=""):  # noqa: ANN001
        stops.append((reason, detail))

    monkeypatch.setattr(douyin_core, "set_stop_reason", fake_stop)

    await crawler.get_home_feed()

    assert stops == [("error", "预览模式缺少候选文件路径")]


@pytest.mark.asyncio
async def test_home_feed_marks_empty_first_batch(monkeypatch):
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 10)

    async def fake_feed(count=10, refresh_index=1):  # noqa: ANN001
        return {"status_code": 0}

    crawler = DouYinCrawler()
    crawler.dy_client = type("Client", (), {"get_home_feed": staticmethod(fake_feed)})()

    stops: list[tuple] = []

    async def fake_stop(reason, detail=""):  # noqa: ANN001
        stops.append((reason, detail))

    monkeypatch.setattr(douyin_core, "set_stop_reason", fake_stop)

    await crawler.get_home_feed()

    assert stops == [("no_results", "status_code=0")]


@pytest.mark.asyncio
async def test_home_feed_empty_response_is_not_reported_as_account_blocked(monkeypatch):
    """空响应只能提示「可能被风控」，不能断言账号被封 —— 文案里要保留不确定性。"""

    async def fake_feed(count=10, refresh_index=1):  # noqa: ANN001
        raise DouYinEmptyResponseError(url="/aweme/v1/web/tab/feed/", attempts=3, status=200)

    crawler = DouYinCrawler()
    crawler.dy_client = type("Client", (), {"get_home_feed": staticmethod(fake_feed)})()

    expired: list[str] = []
    stops: list[tuple] = []

    async def fake_expired(platform=None, detail=""):  # noqa: ANN001
        expired.append(detail)

    async def fake_stop(reason, detail=""):  # noqa: ANN001
        stops.append((reason, detail))

    monkeypatch.setattr(douyin_core.utils, "handle_expired_login", fake_expired)
    monkeypatch.setattr(douyin_core, "set_stop_reason", fake_stop)

    await crawler.get_home_feed()

    assert len(expired) == 1
    assert "空响应" in expired[0]
    assert "account blocked" not in expired[0].lower()
    # 交给整理器按无头/有头去判风险，不在采集端直接落成 error
    assert stops == []


class _FakePage:
    def __init__(self, error: Exception | None = None) -> None:
        self.goto_calls: list[tuple[str, dict]] = []
        self._error = error

    async def goto(self, url, **kwargs):  # noqa: ANN001
        self.goto_calls.append((url, dict(kwargs)))
        if self._error is not None:
            raise self._error


class _FakeBrowserContext:
    def __init__(self, page) -> None:  # noqa: ANN001
        self._page = page
        self.init_scripts: list[str] = []

    async def add_init_script(self, path=None):  # noqa: ANN001
        self.init_scripts.append(str(path))

    async def new_page(self):
        return self._page


class _FakePlaywrightCM:
    async def __aenter__(self):
        return type("FakePlaywright", (), {"chromium": object()})()

    async def __aexit__(self, *exc_info):
        return False


def _prepare_start(monkeypatch, page, feed_calls: list[int]) -> DouYinCrawler:
    monkeypatch.setattr(douyin_core, "async_playwright", lambda: _FakePlaywrightCM())
    for key, value in (
        ("ENABLE_IP_PROXY", False),
        ("ENABLE_CDP_MODE", False),
        ("HEADLESS", True),
        ("LOGIN_TYPE", "cookie"),
        ("CRAWLER_TYPE", "homefeed"),
    ):
        monkeypatch.setattr(douyin_core.config, key, value)
    monkeypatch.setattr(
        douyin_core.utils, "inject_configured_cookies", AsyncMock(return_value=None)
    )

    crawler = DouYinCrawler()
    crawler.launch_browser = AsyncMock(return_value=_FakeBrowserContext(page))

    class _StubClient:
        async def pong(self, browser_context=None):  # noqa: ANN001
            return True

    crawler.create_douyin_client = AsyncMock(return_value=_StubClient())

    async def fake_home_feed():
        feed_calls.append(1)

    crawler.get_home_feed = fake_home_feed
    return crawler


@pytest.mark.asyncio
async def test_start_waits_for_domcontentloaded_instead_of_load(monkeypatch):
    """首页的 load 事件常年不收敛，等它就是 30s 超时；只等 DOM。"""
    page = _FakePage()
    feed_calls: list[int] = []
    crawler = _prepare_start(monkeypatch, page, feed_calls)

    await crawler.start()

    assert len(page.goto_calls) == 1
    url, kwargs = page.goto_calls[0]
    assert url == "https://www.douyin.com"
    assert kwargs.get("wait_until") == "domcontentloaded"
    assert kwargs.get("timeout") == douyin_core.DOUYIN_INDEX_NAV_TIMEOUT_MS
    assert feed_calls == [1]


@pytest.mark.asyncio
async def test_start_survives_index_navigation_timeout(monkeypatch):
    """导航超时只是首页资源没收敛，不该让整轮采集直接作废。"""
    page = _FakePage(error=PlaywrightTimeoutError("Page.goto: Timeout 30000ms exceeded"))
    feed_calls: list[int] = []
    crawler = _prepare_start(monkeypatch, page, feed_calls)

    await crawler.start()

    assert feed_calls == [1]


# ---- 关键词预览：页面自身搜索请求优先，API 仅作兜底 ----


class _StubSearchResponse:
    def __init__(self, url: str, payload: dict) -> None:
        self.url = url
        self._payload = payload

    async def json(self) -> dict:
        return self._payload


class _ListeningPage:
    """模拟打开搜索结果页后，页面自身发出的搜索 XHR。"""

    def __init__(self, payload: dict | None) -> None:
        self._payload = payload
        self._handler = None
        self.navigated: str = ""
        self.listener_removed = False

    def on(self, event: str, handler) -> None:  # noqa: ANN001
        self._handler = handler

    def remove_listener(self, event: str, handler) -> None:  # noqa: ANN001
        self.listener_removed = True

    async def goto(self, url, wait_until="domcontentloaded"):  # noqa: ANN001
        self.navigated = url
        if self._payload is not None and self._handler is not None:
            api_url = (
                "https://www.douyin.com/aweme/v1/web/general/search/single/"
                "?search_channel=aweme_general"
            )
            self._handler(_StubSearchResponse(api_url, self._payload))
        await asyncio.sleep(0.05)

    async def evaluate(self, expression):  # noqa: ANN001
        return {}


def _search_payload() -> dict:
    return {
        "status_code": 0,
        "extra": {"logid": "log1"},
        "data": [
            {
                "aweme_info": {
                    "aweme_id": "sv1",
                    "desc": "搜索视频",
                    "author": {"nickname": "作者乙"},
                    "statistics": {"digg_count": 66},
                    "video": {
                        "duration": 61000,
                        "play_addr": {"url_list": ["http://x/play.mp4"]},
                        "cover": {"url_list": ["http://x/cover.jpg"]},
                    },
                }
            },
            {
                "aweme_info": {
                    "aweme_id": "sg1",
                    "desc": "搜索图集",
                    "images": [{"url_list": ["http://x/i.jpg"]}],
                }
            },
        ],
    }


@pytest.mark.asyncio
async def test_preview_by_page_extracts_candidates(monkeypatch):
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 2)
    page = _ListeningPage(_search_payload())
    crawler = DouYinCrawler()
    crawler.context_page = page

    candidates, saw = await crawler._preview_by_page("露营装备")

    assert saw is True
    assert [item["aweme_id"] for item in candidates] == ["sv1", "sg1"]
    assert candidates[0]["play_url"] == "http://x/play.mp4"
    assert candidates[0]["duration_ms"] == 61000
    assert candidates[1]["kind"] == "gallery"
    expected_path = f"/search/{urllib.parse.quote('露营装备')}?type=general"
    assert expected_path in page.navigated
    assert page.listener_removed is True


@pytest.mark.asyncio
async def test_preview_by_page_without_page_returns_empty():
    crawler = DouYinCrawler()
    candidates, saw = await crawler._preview_by_page("露营装备")
    assert candidates == []
    assert saw is False


@pytest.mark.asyncio
async def test_search_preview_prefers_page_request_and_skips_api(monkeypatch, tmp_path):
    """页面能发出搜索响应时，预览走页面拦截，不应再调搜索 API。"""
    preview_file = tmp_path / "search_preview_dy_run3.json"
    monkeypatch.setattr(douyin_core.config, "KEYWORDS", "露营装备")
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 2)
    monkeypatch.setattr(douyin_core.config, "CRAWLER_MAX_SLEEP_SEC", 0)
    monkeypatch.setattr(douyin_core.config, "PREVIEW_ONLY", True)
    monkeypatch.setattr(douyin_core.config, "HOMEFEED_PREVIEW_PATH", str(preview_file))

    page = _ListeningPage(_search_payload())

    async def fail_api(**kwargs):  # noqa: ANN003
        raise AssertionError("页面已能取到结果，不该再走搜索 API")

    crawler = DouYinCrawler()
    crawler.context_page = page
    crawler.dy_client = type(
        "Client", (), {"search_info_by_keyword": staticmethod(fail_api)}
    )()

    async def fail_store(aweme_item):  # noqa: ANN001
        raise AssertionError("预览不得入库")

    async def fail_download(aweme_item):  # noqa: ANN001
        raise AssertionError("预览不得下载")

    async def fail_comments(ids):  # noqa: ANN001
        raise AssertionError("预览不得抓评论")

    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fail_store)
    monkeypatch.setattr(crawler, "download_media", fail_download)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fail_comments)

    discovered: list[int] = []

    async def fake_discovered(count, creator_id=""):  # noqa: ANN001
        discovered.append(count)

    monkeypatch.setattr(douyin_core, "record_discovered_contents", fake_discovered)

    await crawler.search_preview()

    candidates = json.loads(preview_file.read_text(encoding="utf-8"))["candidates"]
    assert [item["aweme_id"] for item in candidates] == ["sv1", "sg1"]
    assert discovered == [2]


def test_page_fetch_script_has_timeout_abort():
    from media_platform.douyin import client as dy_client_module

    assert "AbortController" in dy_client_module._PAGE_FETCH_SCRIPT
    assert dy_client_module.PAGE_FETCH_TIMEOUT_SEC == 15.0
