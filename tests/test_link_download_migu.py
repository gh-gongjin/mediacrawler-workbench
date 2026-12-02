# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""咪咕分片流：嗅探到的跳转地址要先换成真正的播放清单，yt-dlp 才认。"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from api.schemas.link_download import SniffedMedia
from api.services import link_download


class _FakeResponse:
    def __init__(self, text: str, status_code: int = 200) -> None:
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise link_download.httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=None, response=None
            )


class _FakeClient:
    """按 URL 返回预设响应体，并记录请求顺序。"""

    def __init__(self, responses: Dict[str, Any]) -> None:
        self.responses = responses
        self.requested: List[str] = []

    async def get(self, url: str) -> _FakeResponse:
        self.requested.append(url)
        body = self.responses.get(url)
        if body is None:
            raise link_download.httpx.ConnectError(f"no route to {url}")
        if isinstance(body, int):
            return _FakeResponse("", body)
        return _FakeResponse(body)

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False


def _install_client(monkeypatch, responses: Dict[str, Any]) -> _FakeClient:
    client = _FakeClient(responses)
    monkeypatch.setattr(link_download, "make_async_client", lambda **kwargs: client)
    return client


def _stream(url: str, ident: str = "s0") -> SniffedMedia:
    return SniffedMedia(
        id=ident,
        url=url,
        name="stream.m3u8",
        kind="stream",
        label="分片流",
        format="HLS",
        merge=True,
    )


@pytest.mark.asyncio
async def test_resolve_playlist_pointer_follows_pointer_body(monkeypatch):
    """响应体里只有真正清单地址那一行时，要顺着跳一层。"""
    pointer = "https://gslb.example.com/a.mp4.m3u8"
    real = "https://cdn.example.com/b.mp4.m3u8"
    client = _install_client(
        monkeypatch,
        {
            pointer: real + "\n",
            real: "#EXTM3U\n#EXTINF:11.6,\n0.ts\n",
        },
    )

    resolved = await link_download._resolve_playlist_pointer(pointer)

    assert resolved == real
    assert client.requested == [pointer, real]


@pytest.mark.asyncio
async def test_resolve_playlist_pointer_keeps_valid_playlist(monkeypatch):
    """本身就是播放清单的地址不用再跳。"""
    real = "https://cdn.example.com/b.mp4.m3u8"
    client = _install_client(monkeypatch, {real: "#EXTM3U\n#EXTINF:11.6,\n0.ts\n"})

    assert await link_download._resolve_playlist_pointer(real) == real
    assert client.requested == [real]


@pytest.mark.asyncio
async def test_resolve_playlist_pointer_raises_when_not_a_playlist(monkeypatch):
    """跳完还不是播放清单就别装懂，直接报错。"""
    pointer = "https://gslb.example.com/a.mp4.m3u8"
    _install_client(monkeypatch, {pointer: "<html>404</html>"})

    with pytest.raises(link_download.LinkDownloadError):
        await link_download._resolve_playlist_pointer(pointer)


@pytest.mark.asyncio
async def test_sniffed_streams_replace_pointer_url(monkeypatch):
    """嗅探到的分片流是跳转地址时，入队前换成真正的清单。"""
    pointer = "https://gslb.example.com/a.mp4.m3u8"
    real = "https://cdn.example.com/b.mp4.m3u8"
    _install_client(
        monkeypatch,
        {pointer: real + "\n", real: "#EXTM3U\n#EXTINF:11.6,\n0.ts\n"},
    )

    items = await link_download.LinkDownloadManager._resolve_sniffed_streams(
        None, [_stream(pointer)], "https://www.miguvideo.com/p/detail/1"
    )

    assert len(items) == 1
    assert items[0].url == real


@pytest.mark.asyncio
async def test_sniffed_streams_keep_direct_items_untouched(monkeypatch):
    """直链不参与清单解析。"""
    client = _install_client(monkeypatch, {})
    direct = SniffedMedia(
        id="d0",
        url="https://ggv.example.com/a.mp4",
        name="a.mp4",
        kind="direct",
        label="直接文件",
        format="MP4",
    )

    items = await link_download.LinkDownloadManager._resolve_sniffed_streams(
        None, [direct], "https://www.miguvideo.com/p/detail/1"
    )

    assert items[0].url == direct.url
    assert client.requested == []


@pytest.mark.asyncio
async def test_sniffed_streams_keep_original_url_when_probe_fails(monkeypatch):
    """探测失败不该把这条地址弄丢，仍按原样交给下载。"""
    pointer = "https://gslb.example.com/a.mp4.m3u8"
    _install_client(monkeypatch, {pointer: 403})

    items = await link_download.LinkDownloadManager._resolve_sniffed_streams(
        None, [_stream(pointer)], "https://www.miguvideo.com/p/detail/1"
    )

    assert items[0].url == pointer
