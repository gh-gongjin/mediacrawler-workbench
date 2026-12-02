# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""优酷下载链路：登录态判据与「试看片段当正片」的拦截。

ups 接口地址里的 ``duration`` 是整集时长，游客请求拿到的 m3u8 却只有
前几分钟的试看。这里只验判定逻辑，不发真实请求。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List

import pytest

from api.services import link_download as ld

PAGE_URL = "https://v.youku.com/v_show/id_XNjQwMDAwMDAw.html"
PLAYLIST = (
    "#EXTM3U\n"
    "#EXT-X-VERSION:3\n"
    "#EXTINF:10.0,\nseg0.ts\n"
    "#EXTINF:12.5,\nseg1.ts\n"
)


class _FakeResponse:
    def __init__(self, payload: Any = None, text: str = "", ok: bool = True, headers=None):
        self._payload = payload
        self._text = text
        self.ok = ok
        self.headers = headers or {}

    async def json(self) -> Any:
        return self._payload

    async def text(self) -> str:
        return self._text


class _FakeRequest:
    def __init__(self, payload: Any, playlists: Dict[str, str]):
        self._payload = payload
        self._playlists = playlists

    async def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        if url in self._playlists:
            return _FakeResponse(text=self._playlists[url])
        if "ups.youku.com" in url:
            return _FakeResponse(payload=self._payload)
        return _FakeResponse(headers={"etag": '"cna-test"'})


class _FakeContext:
    def __init__(self, cookies: List[Dict[str, Any]], payload: Any, playlists=None):
        self._cookies = cookies
        self.request = _FakeRequest(payload, playlists or {})

    async def cookies(self) -> List[Dict[str, Any]]:
        return self._cookies


def _payload(streams: List[Dict[str, Any]], error: Dict[str, Any] | None = None) -> Dict[str, Any]:
    data: Dict[str, Any] = {"stream": streams, "video": {"title": "测试剧集"}}
    if error:
        data["error"] = error
    return {"data": data}


def _stream(height: int, duration: int) -> Dict[str, Any]:
    return {
        "height": height,
        "channel_type": "hls",
        "m3u8_url": (
            "https://pl.youku.com/playlist/m3u8?vid=X&type=mp4"
            f"&duration={duration}&hd={height}"
        ),
    }


class _FakeSniffer:
    """``youku_streams`` 只用这几个成员。"""

    def __init__(self, context: _FakeContext, actual_seconds: Dict[str, float]):
        self._lock = asyncio.Lock()
        self._context = context
        self._actual = actual_seconds
        self.idle_scheduled = 0
        self.page_payload: Dict[str, Any] | None = None

    async def ensure_youku_context(self):
        return self._context

    def _schedule_idle_close(self) -> None:
        self.idle_scheduled += 1

    async def _youku_page_payload(self, context, page_url: str):
        return self.page_payload

    async def _playlist_seconds(self, context, media_url: str, referer: str) -> float:
        return self._actual.get(media_url, 0.0)


def test_hls_seconds_sums_segments():
    assert ld._hls_seconds(PLAYLIST) == pytest.approx(22.5)
    assert ld._hls_seconds("#EXTM3U\nno segments") == 0.0
    assert ld._hls_seconds("") == 0.0
    assert ld._hls_seconds("#EXTINF:abc,\n#EXTINF:5,\n") == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_playlist_seconds_reads_context_request():
    context = _FakeContext([], {}, {"https://pl.youku.com/x.m3u8": PLAYLIST})

    seconds = await ld.LinkSniffer._playlist_seconds(
        context, "https://pl.youku.com/x.m3u8", PAGE_URL
    )

    assert seconds == pytest.approx(22.5)
    assert await ld.LinkSniffer._playlist_seconds(
        context, "https://pl.youku.com/missing.m3u8", PAGE_URL
    ) == 0.0


@pytest.mark.asyncio
async def test_all_previews_are_refused_with_reason():
    full, _declared = _stream(1080, 1301), _stream(720, 1301)
    context = _FakeContext([{"name": "P_gck", "domain": ".youku.com"}], _payload([full]))
    sniffer = _FakeSniffer(
        context,
        {full["m3u8_url"]: 184.88, _declared["m3u8_url"]: 184.88},
    )

    items, meta, _cookies, note = await ld.LinkSniffer.youku_streams(sniffer, PAGE_URL)

    assert items == []
    assert meta["title"] == "测试剧集"
    assert note.startswith(ld.YOUKU_PREVIEW_NOTE)
    assert "3:04" in note and "21:41" in note
    assert "平台配置" in note


@pytest.mark.asyncio
async def test_preview_quality_is_dropped_when_full_stream_exists():
    preview = _stream(1080, 1301)
    full = _stream(720, 1301)
    context = _FakeContext([{"name": "P_sck", "domain": ".youku.com"}], _payload([preview, full]))
    sniffer = _FakeSniffer(
        context, {preview["m3u8_url"]: 184.88, full["m3u8_url"]: 1301.0}
    )

    items, _meta, _cookies, note = await ld.LinkSniffer.youku_streams(sniffer, PAGE_URL)

    assert note == ""
    assert [item.url for item in items] == [full["m3u8_url"]]


@pytest.mark.asyncio
async def test_member_stream_is_kept():
    stream = _stream(1080, 1301)
    context = _FakeContext([{"name": "P_sck", "domain": ".youku.com"}], _payload([stream]))
    sniffer = _FakeSniffer(context, {stream["m3u8_url"]: 1301.0})

    items, _meta, _cookies, note = await ld.LinkSniffer.youku_streams(sniffer, PAGE_URL)

    assert note == ""
    assert len(items) == 1
    assert items[0].label.startswith("1080p")


@pytest.mark.asyncio
async def test_unknown_playlist_length_is_not_treated_as_preview():
    stream = _stream(1080, 1301)
    context = _FakeContext([{"name": "P_sck", "domain": ".youku.com"}], _payload([stream]))
    sniffer = _FakeSniffer(context, {})  # 读不到清单 → 0

    items, _meta, _cookies, note = await ld.LinkSniffer.youku_streams(sniffer, PAGE_URL)

    assert note == ""
    assert len(items) == 1


@pytest.mark.asyncio
async def test_ups_restriction_error_is_surfaced():
    context = _FakeContext(
        [{"name": "P_gck", "domain": ".youku.com"}],
        _payload([], {"code": -6004, "note": "该账号检测到有可疑违规、侵权等行为，已限制播放"}),
    )
    sniffer = _FakeSniffer(context, {})

    items, _meta, _cookies, note = await ld.LinkSniffer.youku_streams(sniffer, PAGE_URL)

    assert items == []
    assert "限制播放" in note


@pytest.mark.asyncio
async def test_ups_restriction_falls_back_to_player_payload():
    """直连 ups 被判风控时，用播放页里播放器的签名取流结果继续下载。"""
    stream = _stream(1080, 1301)
    context = _FakeContext(
        [{"name": "P_sck", "domain": ".youku.com"}],
        _payload([], {"code": -6004, "note": "该账号检测到有可疑违规、侵权等行为，已限制播放"}),
    )
    sniffer = _FakeSniffer(context, {stream["m3u8_url"]: 1301.0})
    sniffer.page_payload = {"stream": [stream], "video": {"title": "测试剧集"}}

    items, meta, _cookies, note = await ld.LinkSniffer.youku_streams(sniffer, PAGE_URL)

    assert note == ""
    assert meta["title"] == "测试剧集"
    assert [item.url for item in items] == [stream["m3u8_url"]]


@pytest.mark.asyncio
async def test_embedded_master_text_is_not_offered_as_url():
    stream = _stream(720, 1301)
    embedded = {
        "height": 720,
        "channel_type": "hls",
        "m3u8_url": "#EXTM3U\n#EXT-X-STREAM-INF:PROGRAM-ID=1\nhttps://pl.youku.com/real.m3u8",
    }
    context = _FakeContext(
        [{"name": "P_sck", "domain": ".youku.com"}], _payload([embedded, stream])
    )
    sniffer = _FakeSniffer(context, {stream["m3u8_url"]: 1301.0})

    items, _meta, _cookies, _note = await ld.LinkSniffer.youku_streams(sniffer, PAGE_URL)

    assert [item.url for item in items] == [stream["m3u8_url"]]


@pytest.mark.asyncio
async def test_read_mtop_data_unwraps_jsonp():
    body = (
        ' mtopjsonp1({"api":"mtop.youku.play.ups.appinfo.get","data":{"cost":0.03,'
        '"data":{"stream":[{"height":720}],"video":{"title":"T"}}}})'
    )

    class _Resp:
        async def text(self):
            return body

    data = await ld._read_mtop_data(_Resp())

    assert data is not None
    assert data["video"]["title"] == "T"
    assert data["stream"] == [{"height": 720}]


class _JsonpResponse(_FakeResponse):
    url = "https://un-acs.youku.com/h5/mtop.youku.play.ups.appinfo.get/1.1/"

    async def text(self) -> str:
        return (
            'mtopjsonp1({"data":{"data":{"stream":[{"height":720}],'
            '"video":{"title":"T"}}}})'
        )


class _FakePage:
    def __init__(self, owner: "_FakePageContext"):
        self.owner = owner
        self.closed = False
        self._listeners: Dict[str, List[Any]] = {}

    def on(self, event: str, callback) -> None:
        self._listeners.setdefault(event, []).append(callback)

    async def add_init_script(self, script: str) -> None:
        return None

    async def goto(self, url: str, **kwargs: Any) -> None:
        return None

    async def wait_for_timeout(self, ms: int) -> None:
        if self.owner.spawn_popup and not self.owner.popup_spawned:
            self.owner.popup_spawned = True
            await self.owner.new_page()
        for callback in list(self._listeners.get("response", [])):
            callback(_JsonpResponse())

    async def close(self, run_before_unload: bool = False) -> None:
        self.closed = True


class _FakePageContext:
    def __init__(self):
        self.pages: List[_FakePage] = []
        self._page_listeners: List[Any] = []
        self.spawn_popup = True
        self.popup_spawned = False

    def on(self, event: str, callback) -> None:
        if event == "page":
            self._page_listeners.append(callback)

    def remove_listener(self, event: str, callback) -> None:
        if event == "page" and callback in self._page_listeners:
            self._page_listeners.remove(callback)

    async def new_page(self) -> _FakePage:
        page = _FakePage(self)
        self.pages.append(page)
        for callback in list(self._page_listeners):
            callback(page)
        return page

    async def new_cdp_session(self, page):
        raise RuntimeError("no cdp in fake")


@pytest.mark.asyncio
async def test_page_payload_closes_its_page_and_popups():
    """回退会真开标签页：页面自己弹的窗、以及它本身，收尾时都必须关掉。"""
    context = _FakePageContext()
    sniffer = ld.LinkSniffer.__new__(ld.LinkSniffer)

    data = await ld.LinkSniffer._youku_page_payload(sniffer, context, PAGE_URL)

    assert data is not None
    assert data["stream"] == [{"height": 720}]
    assert len(context.pages) == 2
    assert all(page.closed for page in context.pages)


@pytest.mark.asyncio
async def test_page_payload_returns_none_when_close_hangs():
    """页面关不掉也只能等有限时间：卡住的页不能把取流锁一直占着。"""

    class _HangingPage(_FakePage):
        async def close(self, run_before_unload: bool = False) -> None:
            await asyncio.sleep(3600)

    class _Context(_FakePageContext):
        async def new_page(self) -> _FakePage:
            page = _HangingPage(self)
            self.pages.append(page)
            for callback in list(self._page_listeners):
                callback(page)
            return page

    context = _Context()
    context.spawn_popup = False
    sniffer = ld.LinkSniffer.__new__(ld.LinkSniffer)
    started = asyncio.get_event_loop().time()

    data = await ld.LinkSniffer._youku_page_payload(sniffer, context, PAGE_URL)

    elapsed = asyncio.get_event_loop().time() - started
    assert data is not None
    assert elapsed < 8  # 关闭限时 5 秒 + 响应解析，不能被挂死




@pytest.mark.asyncio
async def test_youku_login_only_counts_official_cookie():
    official = _FakeContext([{"name": "P_sck", "domain": ".youku.com"}], {})
    guest = _FakeContext(
        [
            {"name": "P_gck", "domain": ".youku.com"},
            {"name": "login_index", "domain": ".youku.com"},
            {"name": "disrd", "domain": ".youku.com"},
            {"name": "__puus", "domain": ".youku.com"},
        ],
        {},
    )

    assert await ld.LinkSniffer._context_has_youku_login(None, official) is True
    assert await ld.LinkSniffer._context_has_youku_login(None, guest) is False


def _bare_manager(note: str):
    """只跑 parse 的优酷分支：yt-dlp 失败后直接拿到 ups 的结论。"""

    class _Sniffer:
        async def youku_streams(self, _url):
            return [], {}, [], note

    async def _no_drama(_url, http_headers=None):
        return None

    manager = ld.LinkDownloadManager.__new__(ld.LinkDownloadManager)
    manager._try_flutter_drama_api = _no_drama
    manager._extract = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        RuntimeError("yt-dlp 没有格式")
    )
    manager._sniffer = _Sniffer()
    return manager


@pytest.mark.asyncio
async def test_parse_refuses_preview_instead_of_page_fallback():
    note = f"{ld.YOUKU_PREVIEW_NOTE}（3:05 / 共 21:41），浏览器里的优酷账号没有登录会员。"
    manager = _bare_manager(note)

    with pytest.raises(ld.LinkDownloadError) as caught:
        await manager.parse(PAGE_URL, allow_gallery=False)

    assert caught.value.status_code == 422
    assert caught.value.message.startswith(ld.YOUKU_PREVIEW_NOTE)


@pytest.mark.asyncio
async def test_parse_surfaces_ups_restriction():
    note = "该账号检测到有可疑违规、侵权等行为，已限制播放"
    manager = _bare_manager(note)

    with pytest.raises(ld.LinkDownloadError) as caught:
        await manager.parse(PAGE_URL, allow_gallery=False)

    assert caught.value.status_code == 422
    assert "限制播放" in caught.value.message


def test_login_marker_matches_official_cookie_only():
    guest = {"name": "P_gck", "domain": ".youku.com"}
    login = {"name": "P_sck", "domain": ".youku.com"}

    assert ld.LinkSniffer._login_marker([guest, login], "youku") == "P_sck"
    assert ld.LinkSniffer._login_marker([guest], "youku") == ""
    assert ld.LinkSniffer._login_marker([login], "unknown") == ""
    # 同名 Cookie 落在别的域上不算
    assert ld.LinkSniffer._login_marker([{**login, "domain": ".example.com"}], "youku") == ""


@pytest.mark.asyncio
async def test_login_watch_records_confirmed_cookie(monkeypatch):
    cookies: List[Dict[str, Any]] = [{"name": "P_gck", "domain": ".youku.com"}]
    calls: List[tuple] = []

    class _Ctx:
        async def cookies(self):
            return list(cookies)

    monkeypatch.setattr(ld, "LOGIN_WATCH_INTERVAL", 0.01)
    monkeypatch.setattr(ld, "LOGIN_WATCH_SECONDS", 5)
    monkeypatch.setattr(
        ld.video_site_login,
        "record_live_login",
        lambda platform, marker: calls.append((platform, marker)),
    )

    async def _login_later():
        await asyncio.sleep(0.03)
        cookies.append({"name": "P_sck", "domain": ".youku.com"})

    task = asyncio.create_task(_login_later())
    sniffer = ld.LinkSniffer.__new__(ld.LinkSniffer)
    await sniffer._watch_login(_Ctx(), "youku")
    await task

    assert calls == [("youku", "P_sck")]
