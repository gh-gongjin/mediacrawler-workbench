# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Douyin empty-body responses are retried before a run is marked blocked."""

from unittest.mock import AsyncMock

import pytest

import media_platform.douyin.client as client_module
from media_platform.douyin.client import DouYinClient
from media_platform.douyin.exception import DataFetchError, DouYinEmptyResponseError


class FakeResponse:
    def __init__(self, text: str):
        self.text = text

    def json(self):
        return {"ok": True}


class FakeHttpClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def request(self, *args, **kwargs):
        self.calls += 1
        return self._responses.pop(0)


def _client(monkeypatch, responses):
    sleeps = []
    http = FakeHttpClient(responses)

    instance = DouYinClient.__new__(DouYinClient)
    instance.proxy = None
    instance.timeout = 5
    instance._refresh_proxy_if_expired = AsyncMock()

    monkeypatch.setattr(
        client_module, "make_async_client", lambda proxy=None: http
    )

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", fake_sleep)
    return instance, http, sleeps


class FakePage:
    def __init__(self, body: str):
        self.body = body
        self.urls: list[str] = []

    async def evaluate(self, script, url):  # noqa: ANN001
        self.urls.append(url)
        return {"status": 200, "body": self.body}


def _page_client(page: FakePage) -> DouYinClient:
    return DouYinClient(
        headers={"User-Agent": "ua", "Cookie": "a=1", "Origin": "https://www.douyin.com/"},
        playwright_page=page,
        cookie_dict={},
    )


@pytest.mark.asyncio
async def test_get_uses_page_context_first(monkeypatch):
    # 抖音只在页面里补签名；页面内能拿到数据时不该再走 httpx。
    page = FakePage('{"aweme_detail": {"aweme_id": "1"}}')
    client = _page_client(page)

    async def must_not_call(*args, **kwargs):  # noqa: ANN001
        raise AssertionError("page fetch succeeded, httpx should not be used")

    monkeypatch.setattr(client, "request", must_not_call)

    result = await client.get(
        "/aweme/v1/web/aweme/detail/",
        {"aweme_id": "1", "uifid": "u", "verifyFp": "fp", "fp": "fp"},
    )

    assert result == {"aweme_detail": {"aweme_id": "1"}}
    assert page.urls and "aweme_id=1" in page.urls[0]
    # 这三个参数只给进程外 httpx 用；页面内带上会被判 403 Sign Invalid
    for dropped in ("uifid=", "verifyFp=", "fp="):
        assert dropped not in page.urls[0]


@pytest.mark.asyncio
async def test_get_falls_back_to_httpx_when_page_is_empty(monkeypatch):
    page = FakePage("")
    client = _page_client(page)
    captured = {}

    async def fake_request(method, url, **kwargs):  # noqa: ANN001
        captured["method"] = method
        return {"ok": True}

    monkeypatch.setattr(client, "request", fake_request)
    monkeypatch.setattr(client, "_DouYinClient__process_req_params", AsyncMock())

    result = await client.get("/aweme/v1/web/aweme/detail/", {"aweme_id": "1"})

    assert result == {"ok": True}
    assert captured["method"] == "GET"


@pytest.mark.asyncio
async def test_empty_body_is_retried_then_succeeds(monkeypatch):
    instance, http, sleeps = _client(
        monkeypatch, [FakeResponse(""), FakeResponse('{"ok": true}')]
    )

    result = await instance.request("GET", "http://localhost/api")

    assert result == {"ok": True}
    assert http.calls == 2
    assert sleeps == [2.0]


@pytest.mark.asyncio
async def test_persistent_empty_body_raises_empty_response_error(monkeypatch):
    attempts = client_module.EMPTY_BODY_RETRIES + 1
    instance, http, sleeps = _client(
        monkeypatch, [FakeResponse("") for _ in range(attempts)]
    )

    with pytest.raises(DouYinEmptyResponseError) as error:
        await instance.request("GET", "http://localhost/api")

    message = str(error.value)
    # 空 body 是现象，不是结论：不许再断言成「account blocked」
    assert "account blocked" not in message
    assert f"连续 {attempts} 次返回空响应" in message
    assert "风控" in message and "网络" in message
    assert error.value.attempts == attempts
    assert error.value.url == "http://localhost/api"
    # 仍然是 DataFetchError，原有的 except 分支不能失效
    assert isinstance(error.value, DataFetchError)
    assert http.calls == attempts
    assert sleeps == [2.0, 4.0]


@pytest.mark.asyncio
async def test_empty_response_error_reports_http_status(monkeypatch):
    attempts = client_module.EMPTY_BODY_RETRIES + 1
    responses = []
    for _ in range(attempts):
        response = FakeResponse("")
        response.status_code = 200
        responses.append(response)
    instance, _, _ = _client(monkeypatch, responses)

    with pytest.raises(DouYinEmptyResponseError) as error:
        await instance.request("GET", "http://localhost/api")

    assert error.value.status == 200
    assert "HTTP 200" in str(error.value)


def test_page_payload_block_reason_accepts_normal_payloads():
    assert client_module.page_payload_block_reason(
        "/aweme/v1/web/aweme/post/", {"status_code": 0, "aweme_list": [{"aweme_id": "1"}]}
    ) == ""
    assert client_module.page_payload_block_reason(
        "/aweme/v1/web/aweme/detail/", {"aweme_detail": {"aweme_id": "1"}}
    ) == ""


def test_page_payload_block_reason_flags_empty_post_list():
    reasons = [
        client_module.page_payload_block_reason(
            "/aweme/v1/web/aweme/post/", {"status_code": 0, "aweme_list": []}
        ),
        client_module.page_payload_block_reason(
            "/aweme/v1/web/aweme/post/", {"status_code": 0}
        ),
        client_module.page_payload_block_reason(
            "/aweme/v1/web/aweme/post/", {"status_code": 8, "status_msg": "verify"}
        ),
    ]
    assert all(reason for reason in reasons)
    assert "aweme_list 为空" in reasons[0]
    assert "aweme_list 缺失" in reasons[1]
    assert "status_code=8" in reasons[2]


@pytest.mark.asyncio
async def test_empty_aweme_list_falls_back_to_signed_request(monkeypatch):
    # 200 + 空 aweme_list 是抖音的静默降级，必须当成「没拿到数据」再走签名请求
    page = FakePage('{"status_code": 0, "aweme_list": [], "has_more": 0}')
    client = _page_client(page)
    monkeypatch.setattr(client, "_wait_for_verification", AsyncMock(return_value=False))
    monkeypatch.setattr(client, "_DouYinClient__process_req_params", AsyncMock())
    signed = {"status_code": 0, "aweme_list": [{"aweme_id": "7713042897831270346"}]}

    async def fake_request(method, url, **kwargs):  # noqa: ANN001
        return signed

    monkeypatch.setattr(client, "request", fake_request)

    result = await client.get("/aweme/v1/web/aweme/post/", {"sec_user_id": "sid"})

    assert result == signed
    assert client.last_post_block == ""


@pytest.mark.asyncio
async def test_empty_aweme_list_keeps_reason_when_signed_request_is_empty(monkeypatch):
    page = FakePage('{"status_code": 0, "aweme_list": [], "has_more": 0}')
    client = _page_client(page)
    monkeypatch.setattr(client, "_wait_for_verification", AsyncMock(return_value=False))
    monkeypatch.setattr(client, "_DouYinClient__process_req_params", AsyncMock())

    async def fake_request(method, url, **kwargs):  # noqa: ANN001
        raise DouYinEmptyResponseError(url=url, attempts=3, status=200)

    monkeypatch.setattr(client, "request", fake_request)

    result = await client.get("/aweme/v1/web/aweme/post/", {"sec_user_id": "sid"})

    assert result == {}
    assert "aweme_list 为空" in client.last_post_block
