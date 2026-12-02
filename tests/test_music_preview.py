# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐试听的离线断言。

硬约束（都是实测撞出来的，改坏会直接骗到用户）：

* 试听**不落盘**：只解析直链，不能顺手写文件、进队列或建索引。
* 平台只给片段时必须能看出来：网易云看 ``freeTrialInfo``、汽水看分享页试听区间、
  酷我按 ``vip`` 标；平台都不说时用 ``Range: bytes=0-0`` 问出总字节数再和
  「按时长算出来的最小可能字节数」比一次，只有确定更短才标片段。
* 平台没权限时要抛「需要会员 / 需要登录」这种明确错误，不能报成网络失败，
  也不能返回一个空播放器让用户以为是自己网络的问题。
* 代理必须透传 Range：不透传的话进度条拖不动，只剩从头播。
"""

from __future__ import annotations

from collections import OrderedDict

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import music as music_router
from music import service as music_service
from music.providers import kugou, kuwo, netease, qishui, qq
from music.service import MusicManager
from music.types import MusicError

HASH = "377482556856cad7cccc94df32f9d939"


# ------------------------------------------------------------------ 取流桩


def _manager(platform: str, provider) -> MusicManager:
    """只装一个 provider 的 manager：不读磁盘、不建索引。"""
    manager = MusicManager.__new__(MusicManager)
    manager._providers = {platform: provider}
    manager._preview_cache = OrderedDict()
    return manager


class _Provider:
    """最小 provider 桩：只需要 preview_url，记录被调用次数。"""

    def __init__(self, payload=None, error: Exception | None = None):
        self.payload = payload or {
            "url": "http://fs.example.com/a.mp3",
            "headers": {"User-Agent": "ua"},
            "clip": False,
            "seconds": 0,
            "quality": "mp3_128",
        }
        self.error = error
        self.calls = 0

    async def preview_url(self, track):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return dict(self.payload)


# ------------------------------------------------------------------ 酷狗


@pytest.mark.asyncio
async def test_kugou_preview_is_honest_about_bitrate(monkeypatch):
    async def fake_stream_info(self, hash_):
        assert hash_ == HASH
        return {"status": 1, "url": ["http://fs.example.com/a.mp3"], "bitRate": 320000}

    monkeypatch.setattr(kugou.KugouProvider, "_stream_info", fake_stream_info)
    result = await kugou.KugouProvider().preview_url({"id": HASH})
    assert result["quality"] == "mp3_128", "接口申报 320000 但匿名实际只有 128K，不许虚标"
    assert result["clip"] is False
    assert result["url"] == "http://fs.example.com/a.mp3"
    assert "kugou.com" in result["headers"]["Referer"]


@pytest.mark.asyncio
async def test_kugou_preview_paid_track_needs_membership(monkeypatch):
    async def fake_stream_info(self, hash_):
        return {"status": 0, "error": "The Resource Needs to be Paid"}

    monkeypatch.setattr(kugou.KugouProvider, "_stream_info", fake_stream_info)
    with pytest.raises(MusicError) as caught:
        await kugou.KugouProvider().preview_url({"id": HASH, "vip": True})
    assert caught.value.status_code == 403
    assert "会员" in caught.value.message


@pytest.mark.asyncio
async def test_kugou_preview_without_hash_is_rejected():
    with pytest.raises(MusicError) as caught:
        await kugou.KugouProvider().preview_url({"id": ""})
    assert "标识" in caught.value.message


# ------------------------------------------------------------------ 酷我


@pytest.mark.asyncio
async def test_kuwo_preview_marks_vip_as_clip(monkeypatch):
    async def fake_play_url(self, rid):
        return "http://kw.example.com/a.mp3"

    monkeypatch.setattr(kuwo.KuwoProvider, "_play_url", fake_play_url)
    vip = await kuwo.KuwoProvider().preview_url({"id": "26445261", "vip": True})
    assert vip["clip"] is True, "会员曲匿名只给十几秒，不能标成整首"
    free = await kuwo.KuwoProvider().preview_url({"id": "26445261", "vip": False})
    assert free["clip"] is False
    assert free["quality"] == "mp3_128"


@pytest.mark.asyncio
async def test_kuwo_preview_without_rid_is_rejected():
    with pytest.raises(MusicError) as caught:
        await kuwo.KuwoProvider().preview_url({"id": ""})
    assert "标识" in caught.value.message


# ------------------------------------------------------------------ 网易云


def _netease_login(values: dict[str, str]):
    async def fake_values(names, domain_suffix="", **_kwargs):
        return dict(values)

    return fake_values


@pytest.mark.asyncio
async def test_netease_preview_null_url_reports_permission(monkeypatch):
    async def fake_get_json(self, url, **kwargs):
        return {"data": [{"id": 1, "url": None, "code": -110, "fee": 1}]}

    monkeypatch.setattr(netease.NeteaseProvider, "_get_json", fake_get_json)
    monkeypatch.setattr(netease, "current_cookie_values", _netease_login({}))
    with pytest.raises(MusicError) as caught:
        await netease.NeteaseProvider().preview_url({"id": "1"})
    assert caught.value.status_code == 403
    assert "会员" in caught.value.detail


@pytest.mark.asyncio
async def test_netease_preview_null_url_when_logged_in_does_not_ask_login_again(monkeypatch):
    async def fake_get_json(self, url, **kwargs):
        return {"data": [{"id": 1, "url": None, "code": -110, "fee": 1}]}

    monkeypatch.setattr(netease.NeteaseProvider, "_get_json", fake_get_json)
    monkeypatch.setattr(netease, "current_cookie_values", _netease_login({"MUSIC_U": "abc"}))
    with pytest.raises(MusicError) as caught:
        await netease.NeteaseProvider().preview_url({"id": "1"})
    assert caught.value.status_code == 403
    assert "已登录" in caught.value.detail, "账号区显示已登录时不能再喊用户去登录"


@pytest.mark.asyncio
async def test_netease_preview_sends_login_cookie(monkeypatch):
    captured: dict = {}

    async def fake_get_json(self, url, **kwargs):
        captured.update(kwargs)
        return {
            "data": [{"id": 1, "url": "http://m801.example.com/a.mp3", "br": 320000}]
        }

    monkeypatch.setattr(netease.NeteaseProvider, "_get_json", fake_get_json)
    monkeypatch.setattr(
        netease, "current_cookie_values", _netease_login({"MUSIC_U": "abc", "__csrf": "c1"})
    )
    await netease.NeteaseProvider().preview_url({"id": "1"})
    extra = captured.get("extra_cookie") or ""
    assert "MUSIC_U=abc" in extra, "匿名连试听流都不给，登录态必须带上"
    assert "__csrf=c1" in extra


@pytest.mark.asyncio
async def test_netease_preview_trial_clip_reports_seconds(monkeypatch):
    async def fake_get_json(self, url, **kwargs):
        return {
            "data": [
                {
                    "id": 1,
                    "url": "http://m801.example.com/a.mp3",
                    "code": 200,
                    "fee": 0,
                    "br": 128000,
                    "freeTrialInfo": {"start": 0, "end": 45},
                }
            ]
        }

    monkeypatch.setattr(netease.NeteaseProvider, "_get_json", fake_get_json)
    monkeypatch.setattr(netease, "current_cookie_values", _netease_login({"MUSIC_U": "abc"}))
    result = await netease.NeteaseProvider().preview_url({"id": "1"})
    assert result["clip"] is True
    assert result["seconds"] == 45, "试听区间长度要如实给出来"
    assert result["quality"] == "mp3_128"


@pytest.mark.asyncio
async def test_netease_preview_full_track_is_not_clip(monkeypatch):
    async def fake_get_json(self, url, **kwargs):
        return {
            "data": [
                {
                    "id": 1,
                    "url": "http://m801.example.com/a.mp3",
                    "code": 200,
                    "fee": 8,
                    "br": 320000,
                    "freeTrialInfo": None,
                }
            ]
        }

    monkeypatch.setattr(netease.NeteaseProvider, "_get_json", fake_get_json)
    monkeypatch.setattr(netease, "current_cookie_values", _netease_login({}))
    result = await netease.NeteaseProvider().preview_url({"id": "1"})
    assert result["clip"] is False
    assert result["seconds"] == 0
    assert result["quality"] == "mp3_320"


# ------------------------------------------------------------------ 汽水


@pytest.mark.asyncio
async def test_qishui_preview_uses_share_window(monkeypatch):
    async def fake_share(self, url):
        assert "track_id=" in url, "搜索结果的 url 为空时要能自己拼出分享页地址"
        return {
            "media_url": "http://v5.example.com/a.mp4",
            "full": False,
            "preview_seconds": 30,
            "headers": {"Referer": "https://music.douyin.com/"},
        }

    monkeypatch.setattr(qishui.QishuiProvider, "fetch_share_track", fake_share)
    result = await qishui.QishuiProvider().preview_url({"songmid": "7649216965722327078"})
    assert result["clip"] is True
    assert result["seconds"] == 30
    assert result["url"] == "http://v5.example.com/a.mp4"


@pytest.mark.asyncio
async def test_qishui_preview_without_media_url_is_502(monkeypatch):
    async def fake_share(self, url):
        return None

    monkeypatch.setattr(qishui.QishuiProvider, "fetch_share_track", fake_share)
    with pytest.raises(MusicError) as caught:
        await qishui.QishuiProvider().preview_url({"songmid": "1"})
    assert caught.value.status_code == 502


# ------------------------------------------------------------------ QQ


class _VkeyResponse:
    def __init__(self, payload: dict):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


class _VkeyClient:
    """vkey / 歌曲详情接口的假客户端：记下 vkey 请求体与请求头，回可控的 midurlinfo。"""

    def __init__(
        self,
        urls: dict[str, str],
        captured: dict,
        host: str = "http://aq.example.com/",
        media_mids: dict[str, str] | None = None,
        detail_calls: list[str] | None = None,
    ):
        self._urls = urls
        self._captured = captured
        self._host = host
        self._media_mids = media_mids or {}
        self._detail_calls = detail_calls if detail_calls is not None else []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def post(self, url, json=None, headers=None):
        body = json or {}
        if "detail" in body:
            mid = str(((body.get("detail") or {}).get("param") or {}).get("song_mid") or "")
            self._detail_calls.append(mid)
            file_mid = self._media_mids.get(mid, "")
            track_info = {"mid": mid, "file": {"media_mid": file_mid}} if file_mid else {}
            return _VkeyResponse({"detail": {"code": 0, "data": {"track_info": track_info}}})
        self._captured.setdefault("url", url)
        self._captured.setdefault("body", body)
        self._captured.setdefault("headers", dict(headers or {}))
        names = list(((body.get("req_0") or {}).get("param", {}).get("filename") or []))
        rows = [
            {
                "filename": name,
                "result": 0 if _prefix_of(name) in self._urls else 104003,
                "purl": self._urls.get(_prefix_of(name), ""),
            }
            for name in names
        ]
        return _VkeyResponse({"req_0": {"code": 0, "data": {"sip": [self._host], "midurlinfo": rows}}})


def _prefix_of(filename: str) -> str:
    return filename[:4]


def _install_vkey(
    monkeypatch,
    urls: dict[str, str],
    captured: dict | None = None,
    *,
    media_mids: dict[str, str] | None = None,
    detail_calls: list[str] | None = None,
) -> dict:
    captured = {} if captured is None else captured
    monkeypatch.setattr(
        qq.QQMusicProvider,
        "_client",
        staticmethod(lambda: _VkeyClient(urls, captured, media_mids=media_mids, detail_calls=detail_calls)),
    )
    return captured


def _login(values: dict[str, str]):
    async def fake_values(names, domain_suffix="", **_kwargs):
        return dict(values)

    return fake_values


@pytest.mark.asyncio
async def test_qq_preview_asks_all_tiers_once_with_login_cookie(monkeypatch):
    captured = _install_vkey(monkeypatch, {"M500": "th/1", "RS02": "rs/9"})
    monkeypatch.setattr(
        qq, "current_cookie_values", _login({"uin": "0597345445", "qqmusic_key": "KEY"})
    )
    result = await qq.QQMusicProvider().preview_url({"songmid": "000BpoSl3AFlj5"})
    param = captured["body"]["req_0"]["param"]
    assert captured["body"]["comm"]["uin"] == "597345445", "uin 要去掉前导 0"
    assert param["filename"][0].startswith("F000"), "整曲档位从最高往下问"
    assert param["filename"][-1].startswith("RS02"), "试听流放最后当兜底"
    assert "qqmusic_key=KEY" in captured["headers"]["Cookie"], "已登录就必须带登录态"
    assert param["loginflag"] == 1
    assert result["quality"] == "mp3_128", "M500 就是 128K"
    assert result["url"] == "http://aq.example.com/th/1", "有整曲就不许退回试听流"
    assert result["clip"] is False, "能听整首就别标片段"


@pytest.mark.asyncio
async def test_qq_preview_builds_filename_with_media_mid(monkeypatch):
    """会员曲的 songmid 与音频文件名 mid 不同：vkey 参数留 songmid，filename 必须换 mid。"""
    detail_calls: list[str] = []
    captured = _install_vkey(
        monkeypatch,
        {"F000": "fl/1"},
        media_mids={"00128N3r2SYKMF": "003VLsik0ztbIb"},
        detail_calls=detail_calls,
    )
    monkeypatch.setattr(
        qq, "current_cookie_values", _login({"uin": "0597345445", "qqmusic_key": "KEY"})
    )
    result = await qq.QQMusicProvider().preview_url({"songmid": "00128N3r2SYKMF"})
    param = captured["body"]["req_0"]["param"]
    assert param["songmid"] == ["00128N3r2SYKMF"] * 5, "songmid 参数必须是真实 songmid"
    assert [name[:4] for name in param["filename"]] == ["F000", "M800", "M500", "C400", "RS02"]
    assert all("003VLsik0ztbIb" in name for name in param["filename"]), (
        "filename 必须用音频文件名 mid，否则 CDN 会 404 file not exist"
    )
    assert detail_calls == ["00128N3r2SYKMF"]
    assert result["url"] == "http://aq.example.com/fl/1"
    assert result["quality"] == "flac"


@pytest.mark.asyncio
async def test_qq_preview_falls_back_to_songmid_when_media_mid_missing(monkeypatch):
    captured = _install_vkey(monkeypatch, {"M500": "th/1"})
    monkeypatch.setattr(
        qq, "current_cookie_values", _login({"uin": "0597345445", "qqmusic_key": "KEY"})
    )
    await qq.QQMusicProvider().preview_url({"songmid": "000BpoSl3AFlj5"})
    names = captured["body"]["req_0"]["param"]["filename"]
    assert names[0] == "F000000BpoSl3AFlj5.flac", "详情查不到 mid 就退回 songmid，不能拼出空 mid"


@pytest.mark.asyncio
async def test_qq_preview_caches_media_mid_lookup(monkeypatch):
    detail_calls: list[str] = []
    _install_vkey(
        monkeypatch,
        {"M500": "th/1"},
        media_mids={"00128N3r2SYKMF": "003VLsik0ztbIb"},
        detail_calls=detail_calls,
    )
    monkeypatch.setattr(
        qq, "current_cookie_values", _login({"uin": "0597345445", "qqmusic_key": "KEY"})
    )
    provider = qq.QQMusicProvider()
    await provider.preview_url({"songmid": "00128N3r2SYKMF"})
    await provider.preview_url({"songmid": "00128N3r2SYKMF"})
    assert detail_calls == ["00128N3r2SYKMF"], "同一首连点播放不能每次都多问一次详情"


@pytest.mark.asyncio
async def test_qq_preview_vip_track_falls_back_to_60s_trial(monkeypatch):
    _install_vkey(monkeypatch, {"RS02": "rs/1"})
    monkeypatch.setattr(
        qq, "current_cookie_values", _login({"uin": "0597345445", "qqmusic_key": "KEY"})
    )

    async def fake_probe(url, headers=None):
        assert url == "http://aq.example.com/rs/1"
        return 960_887

    monkeypatch.setattr(qq, "probe_stream_size", fake_probe)
    result = await qq.QQMusicProvider().preview_url(
        {"songmid": "0039MnYb0qxYhV", "vip": True}
    )
    assert result["clip"] is True, "只有 RS02 时就是试听流，必须如实标片段"
    assert result["seconds"] == 60, "60 秒要按字节数算出来，不写死"
    assert result["quality"] == "mp3_128"


@pytest.mark.asyncio
async def test_qq_preview_anonymous_sends_no_cookie(monkeypatch):
    captured = _install_vkey(monkeypatch, {"RS02": "rs/1"})
    monkeypatch.setattr(qq, "current_cookie_values", _login({}))

    async def fake_probe(url, headers=None):
        return 0

    monkeypatch.setattr(qq, "probe_stream_size", fake_probe)
    result = await qq.QQMusicProvider().preview_url({"songmid": "0039MnYb0qxYhV"})
    assert "Cookie" not in captured["headers"]
    assert captured["body"]["req_0"]["param"]["loginflag"] == 0
    assert result["clip"] is True
    assert result["seconds"] == 0, "问不出字节数就只标「试听片段」，不瞎猜秒数"


@pytest.mark.asyncio
async def test_qq_preview_without_any_url_when_logged_in_says_no_permission(monkeypatch):
    _install_vkey(monkeypatch, {})
    monkeypatch.setattr(
        qq, "current_cookie_values", _login({"uin": "0597345445", "qqmusic_key": "KEY"})
    )
    with pytest.raises(MusicError) as caught:
        await qq.QQMusicProvider().preview_url({"songmid": "0039MnYb0qxYhV", "vip": True})
    assert caught.value.status_code == 403
    assert "已登录" in caught.value.detail, "已登录就别再让用户去登录"
    assert "登录" not in caught.value.message, "标题不能是「需要登录」"


@pytest.mark.asyncio
async def test_qq_preview_without_any_url_and_not_logged_in_asks_login(monkeypatch):
    _install_vkey(monkeypatch, {})
    monkeypatch.setattr(qq, "current_cookie_values", _login({}))
    with pytest.raises(MusicError) as caught:
        await qq.QQMusicProvider().preview_url({"songmid": "0039MnYb0qxYhV", "vip": True})
    assert caught.value.status_code == 403
    assert "登录" in caught.value.message
    assert caught.value.allow_official_player is True


# ------------------------------------------------------------------ manager


@pytest.mark.asyncio
async def test_preview_caches_resolution(monkeypatch):
    async def fake_probe(url, headers=None):
        return 5_000_000

    monkeypatch.setattr(music_service, "probe_stream_size", fake_probe)
    provider = _Provider()
    manager = _manager("kugou", provider)
    first = await manager.preview("kugou", HASH, duration=280)
    second = await manager.preview("kugou", HASH, duration=280)
    assert provider.calls == 1, "点播放会连打两次（元数据 + 音频），不能各解析一遍"
    assert first == second


@pytest.mark.asyncio
async def test_preview_ttl_expiry_re_resolves(monkeypatch):
    async def fake_probe(url, headers=None):
        return 5_000_000

    monkeypatch.setattr(music_service, "probe_stream_size", fake_probe)
    monkeypatch.setattr(music_service, "PREVIEW_TTL", 0.0)
    provider = _Provider()
    manager = _manager("kugou", provider)
    await manager.preview("kugou", HASH, duration=280)
    await manager.preview("kugou", HASH, duration=280)
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_preview_size_probe_catches_hidden_clip(monkeypatch):
    """平台没说只给片段，但字节数明显不够 → 必须标成片段。"""

    async def fake_probe(url, headers=None):
        return 181_521  # 十几秒的片段

    monkeypatch.setattr(music_service, "probe_stream_size", fake_probe)
    manager = _manager("kuwo", _Provider())
    result = await manager.preview("kuwo", "26445261", duration=313)
    assert result["clip"] is True
    assert result["size"] == 181_521


@pytest.mark.asyncio
async def test_preview_size_probe_does_not_flag_full_track(monkeypatch):
    async def fake_probe(url, headers=None):
        return 4_894_847

    monkeypatch.setattr(music_service, "probe_stream_size", fake_probe)
    manager = _manager("kuwo", _Provider())
    result = await manager.preview("kuwo", "329627175", duration=300)
    assert result["clip"] is False


@pytest.mark.asyncio
async def test_preview_skips_probe_when_platform_already_says_clip(monkeypatch):
    calls: list[str] = []

    async def fake_probe(url, headers=None):
        calls.append(url)
        return 0

    monkeypatch.setattr(music_service, "probe_stream_size", fake_probe)
    provider = _Provider(
        {"url": "http://x/a.mp3", "headers": {}, "clip": True, "seconds": 45, "quality": ""}
    )
    manager = _manager("netease", provider)
    result = await manager.preview("netease", "1", duration=238)
    assert calls == [], "平台已经说了是片段，不必再问一次长度"
    assert result["clip"] is True
    assert result["seconds"] == 45


@pytest.mark.asyncio
async def test_forget_preview_drops_cache(monkeypatch):
    async def fake_probe(url, headers=None):
        return 5_000_000

    monkeypatch.setattr(music_service, "probe_stream_size", fake_probe)
    provider = _Provider()
    manager = _manager("kugou", provider)
    await manager.preview("kugou", HASH, duration=280)
    manager.forget_preview("kugou", HASH)
    await manager.preview("kugou", HASH, duration=280)
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_preview_rejects_empty_id():
    manager = _manager("kugou", _Provider())
    with pytest.raises(MusicError):
        await manager.preview("kugou", "  ")


# ------------------------------------------------------------------ 长度探测


@pytest.mark.asyncio
async def test_probe_stream_size_reads_content_range(monkeypatch):
    from music.providers import _stream

    class FakeResponse:
        status_code = 206
        headers = {"content-range": "bytes 0-0/4761609", "content-length": "1"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_bytes(self, size):
            raise AssertionError("只问长度，不许读 body")
            yield b""  # pragma: no cover

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(_stream.httpx, "AsyncClient", FakeClient)
    assert await _stream.probe_stream_size("http://x/a.mp3") == 4_761_609


@pytest.mark.asyncio
async def test_probe_stream_size_returns_zero_for_bad_url():
    from music.providers import _stream

    assert await _stream.probe_stream_size("not-a-url") == 0


# ------------------------------------------------------------------ HTTP 接口


@pytest.fixture
def client():
    return TestClient(app)


def test_preview_info_returns_metadata(client, monkeypatch):
    async def fake_preview(self, platform, track_id, *, vip=False, duration=0):
        assert (platform, track_id, vip, duration) == ("kugou", HASH, False, 280)
        return {
            "url": "http://x/a.mp3",
            "headers": {},
            "clip": True,
            "seconds": 30,
            "quality": "mp3_128",
            "size": 123,
        }

    monkeypatch.setattr(MusicManager, "preview", fake_preview)
    response = client.get(
        "/api/music/preview",
        params={"platform": "kugou", "id": HASH, "duration": 280, "info": 1},
    )
    assert response.status_code == 200
    assert response.json() == {
        "clip": True,
        "seconds": 30,
        "quality": "mp3_128",
        "size": 123,
    }


def test_preview_proxy_forwards_range_and_keeps_206(client, monkeypatch):
    async def fake_preview(self, platform, track_id, *, vip=False, duration=0):
        return {
            "url": "http://upstream.example.com/a.mp3",
            "headers": {"User-Agent": "ua"},
            "clip": False,
            "seconds": 0,
            "quality": "",
            "size": 4_894_847,
        }

    seen: dict = {}

    class FakeUpstream:
        status_code = 206
        headers = {
            "content-type": "audio/mpeg",
            "content-range": "bytes 0-1023/4894847",
            "content-length": "1024",
        }

        async def aiter_bytes(self, size):
            yield b"x" * 1024

        async def aclose(self):
            seen["closed"] = True

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def build_request(self, method, url, headers=None):
            seen["method"] = method
            seen["url"] = url
            seen["headers"] = dict(headers or {})
            return object()

        async def send(self, request, stream=False):
            return FakeUpstream()

        async def aclose(self):
            seen["client_closed"] = True

    monkeypatch.setattr(MusicManager, "preview", fake_preview)
    monkeypatch.setattr(music_router.httpx, "AsyncClient", FakeClient)
    response = client.get(
        "/api/music/preview",
        params={"platform": "kuwo", "id": "329627175", "duration": 300},
        headers={"Range": "bytes=0-1023"},
    )
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 0-1023/4894847"
    assert response.headers["accept-ranges"] == "bytes"
    assert len(response.content) == 1024
    assert seen["headers"]["Range"] == "bytes=0-1023", "不透传 Range 的话进度条拖不动"
    assert seen["headers"]["User-Agent"] == "ua", "平台的防盗链头必须一起转发"


def test_preview_proxy_upstream_error_is_502_and_drops_cache(client, monkeypatch):
    async def fake_preview(self, platform, track_id, *, vip=False, duration=0):
        return {
            "url": "http://upstream.example.com/a.mp3",
            "headers": {},
            "clip": False,
            "seconds": 0,
            "quality": "",
            "size": 0,
        }

    forgotten: list[tuple] = []

    def fake_forget(self, platform, track_id, vip=False):
        forgotten.append((platform, track_id, vip))

    class FakeUpstream:
        status_code = 404
        headers = {"content-type": "text/html"}

        async def aclose(self):
            pass

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def build_request(self, *args, **kwargs):
            return object()

        async def send(self, request, stream=False):
            return FakeUpstream()

        async def aclose(self):
            pass

    monkeypatch.setattr(MusicManager, "preview", fake_preview)
    monkeypatch.setattr(MusicManager, "forget_preview", fake_forget)
    monkeypatch.setattr(music_router.httpx, "AsyncClient", FakeClient)
    response = client.get(
        "/api/music/preview", params={"platform": "kuwo", "id": "1", "duration": 300}
    )
    assert response.status_code == 502
    assert forgotten == [("kuwo", "1", False)], "直链失效要丢掉缓存，否则会一直播不出声"


def test_preview_proxy_rejects_html_error_page(client, monkeypatch):
    """地址过期时平台回 200 + 错误页，不能当音频喂给播放器。"""

    async def fake_preview(self, platform, track_id, *, vip=False, duration=0):
        return {
            "url": "http://upstream.example.com/a.mp3",
            "headers": {},
            "clip": False,
            "seconds": 0,
            "quality": "",
            "size": 0,
        }

    class FakeUpstream:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}

        async def aclose(self):
            pass

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def build_request(self, *args, **kwargs):
            return object()

        async def send(self, request, stream=False):
            return FakeUpstream()

        async def aclose(self):
            pass

    monkeypatch.setattr(MusicManager, "preview", fake_preview)
    monkeypatch.setattr(music_router.httpx, "AsyncClient", FakeClient)
    response = client.get(
        "/api/music/preview", params={"platform": "kuwo", "id": "1", "duration": 300}
    )
    assert response.status_code == 502


def test_preview_unknown_platform_is_400(client):
    response = client.get("/api/music/preview", params={"platform": "nope", "id": "1"})
    assert response.status_code == 400
