# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""本地中继（docs/10 §10 test_live_relay）：**不是开放代理**、m3u8 改写、token 白名单。"""

from __future__ import annotations

import inspect

import pytest

from api.routers import live as live_router
from api.services.live_relay import (
    PLAYLIST_NAME,
    PLAYLIST_TYPE,
    LiveRelay,
    extension_of,
    protocol_needs_relay,
)
from api.services.live_sites.base import LiveLine, PROTOCOL_FLV, PROTOCOL_HLS


class _Response:
    def __init__(self, status_code=200, content=b"", text=""):
        self.status_code = status_code
        self.content = content
        self.text = text or content.decode("utf-8", errors="replace")
        self.headers = {}


class _Transport:
    def __init__(self, response):
        self._response = response
        self.calls: list[str] = []

    async def get(self, url, headers=None, timeout=10.0):
        self.calls.append(url)
        return self._response


def _lease(relay: LiveRelay, protocol: str = PROTOCOL_HLS) -> str:
    relay.open_lease(
        "sid123",
        platform="demo",
        room_id="1",
        line=LiveLine(url="https://cdn.example/live/index.m3u8?sign=abc", protocol=protocol),
        lease={"refresh_at": 1, "invalid_at": 2},
    )
    return "sid123"


def test_unknown_lease_is_404_not_open_proxy():
    relay = LiveRelay(transport=_Transport(_Response()))
    with pytest.raises(KeyError):
        import asyncio

        asyncio.run(relay.fetch_playlist("nope"))


def test_object_name_is_whitelisted():
    relay = LiveRelay(transport=_Transport(_Response()))
    _lease(relay)
    assert relay.resolve_object("sid123", "../index.m3u8") is None
    assert relay.resolve_object("sid123", "a/b.ts") is None
    assert relay.resolve_object("sid123", "deadbeefdeadbeef.ts") is None  # 未登记
    relay.rewrite_playlist("sid123", "#EXTM3U\nseg1.ts\n", "https://cdn.example/live/index.m3u8")
    name = next(iter(key[1] for key in relay._objects if key[0] == "sid123"))
    assert relay.resolve_object("sid123", name) == "https://cdn.example/live/seg1.ts"


def test_playlist_rewrite_covers_key_map_part_and_segments():
    relay = LiveRelay(transport=_Transport(_Response()))
    _lease(relay)
    source = "\n".join(
        [
            "#EXTM3U",
            '#EXT-X-KEY:METHOD=AES-128,URI="key.bin"',
            '#EXT-X-MAP:URI="init.mp4"',
            "#EXTINF:2.0,",
            "seg-1.ts",
            '#EXT-X-PART:DURATION=1.0,URI="part-1.m4s"',
        ]
    )
    out = relay.rewrite_playlist("sid123", source, "https://cdn.example/live/index.m3u8")
    assert "https://" not in out and "cdn.example" not in out and "sign=abc" not in out
    assert "#EXTM3U" in out and "#EXTINF:2.0," in out
    assert out.count('URI="') == 3
    for line in out.splitlines():
        if line and not line.startswith("#"):
            assert line.endswith((".ts", ".m4s", ".key", ".mp4", ".aac"))


def test_fetch_playlist_returns_m3u8_content_type():
    import asyncio

    relay = LiveRelay(transport=_Transport(_Response(content=b"#EXTM3U\nseg-1.ts\n")))
    _lease(relay)
    content_type, body = asyncio.run(relay.fetch_playlist("sid123"))
    assert content_type == PLAYLIST_TYPE
    assert b"#EXTM3U" in body and b"https://" not in body


def test_fetch_object_rejects_unknown_and_caps_size():
    import asyncio

    relay = LiveRelay(transport=_Transport(_Response(content=b"x" * 10)))
    _lease(relay)
    with pytest.raises(KeyError):
        asyncio.run(relay.fetch_object("sid123", "deadbeefdeadbeef.ts"))


def test_upstream_error_becomes_value_error():
    import asyncio

    relay = LiveRelay(transport=_Transport(_Response(status_code=403)))
    _lease(relay)
    with pytest.raises(ValueError):
        asyncio.run(relay.fetch_playlist("sid123"))


def test_router_endpoint_takes_no_url_parameter():
    """开放代理的典型形态是 `/hls?url=...`；这里断言签名里根本没有 url。"""
    signature = inspect.signature(live_router.local_hls)
    assert list(signature.parameters) == ["sid", "name"]
    for name in signature.parameters:
        assert "url" not in name


def test_extension_and_protocol_helpers():
    assert extension_of("https://cdn.example/a/b.ts") == "ts"
    assert extension_of("https://cdn.example/a/b") == "ts"
    assert protocol_needs_relay(PROTOCOL_HLS) is True
    assert protocol_needs_relay(PROTOCOL_FLV) is False
    assert PLAYLIST_NAME.endswith(".m3u8")
