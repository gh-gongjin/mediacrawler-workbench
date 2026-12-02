# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-

from unittest.mock import AsyncMock

import pytest

from tools import utils


def test_convert_cookies():
    xhs_cookies = "a1=x000101360; webId=1190c4d3cxxxx125xxx; "
    cookie_dict = utils.convert_str_cookie_to_dict(xhs_cookies)
    assert cookie_dict.get("webId") == "1190c4d3cxxxx125xxx"
    assert cookie_dict.get("a1") == "x000101360"


@pytest.mark.asyncio
async def test_convert_browser_context_cookies_uses_url_filter():
    browser_context = AsyncMock()
    # 远程加固后的调用契约：CDP 总是无参 cookies() 取全量，再本地按 URL 过滤
    # （Chrome 136+ 会拒绝 Storage.getCookies(urls=...)）
    browser_context.cookies.return_value = [
        {"name": "sessionid", "value": "abc", "domain": ".douyin.com"},
        {"name": "other", "value": "x", "domain": ".example.com"},
    ]

    cookie_str, cookie_dict = await utils.convert_browser_context_cookies(
        browser_context,
        urls=["https://www.douyin.com"],
    )

    browser_context.cookies.assert_awaited_once_with()
    assert cookie_str == "sessionid=abc"
    assert cookie_dict == {"sessionid": "abc"}


def test_rfc2822_to_timestamp_converts_utc_offset():
    # 2023-12-23 17:12:54 +0800 == 2023-12-23 09:12:54 UTC == 1703322774
    assert utils.rfc2822_to_timestamp("Sat Dec 23 17:12:54 +0800 2023") == 1703322774


def test_rfc2822_to_timestamp_agrees_with_china_datetime():
    rfc2822_time = "Sat Dec 23 17:12:54 +0800 2023"

    assert utils.rfc2822_to_timestamp(rfc2822_time) == int(
        utils.rfc2822_to_china_datetime(rfc2822_time).timestamp()
    )


def test_sanitize_no_proxy_drops_ipv6_brackets(monkeypatch):
    import os

    from tools.httpx_util import sanitize_no_proxy_env

    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,127.0.0.0/8,[::1],::1")

    sanitize_no_proxy_env()

    assert os.environ["NO_PROXY"] == "localhost,127.0.0.1,127.0.0.0/8,::1"


def test_make_async_client_survives_ipv6_no_proxy(monkeypatch):
    import asyncio

    from tools.httpx_util import make_async_client

    # httpx 0.28 会把 NO_PROXY 的 [::1] 展开成 all://*[::1]，建客户端直接抛 InvalidURL
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,[::1],::1")

    client = make_async_client()
    try:
        assert client is not None
    finally:
        asyncio.run(client.aclose())
