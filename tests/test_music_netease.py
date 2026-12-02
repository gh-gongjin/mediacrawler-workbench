# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网易云音乐：链接识别、字段映射、音质推导、下载与登录态。

不联网、不启动浏览器：HTTP 用 MockTransport，yt-dlp 用假实现，ffprobe 结果
直接给定，只钉住容易改错的纯逻辑。
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from yt_dlp.utils import DownloadError

import music.providers.netease as netease_module
import paths
from music.providers import netease
from music.service import MusicManager
from music.types import MusicError

SEARCH_SONG = {
    "id": 2668397359,
    "name": "晴天 (原唱 周杰伦)",
    "fee": 8,
    "dt": 270738,
    "ar": [{"name": "RyaVocal"}, {"name": "周杰伦"}],
    "al": {"name": "晴天", "picUrl": "http://p4.music.126.net/a.jpg"},
    "l": {"size": 4332717},
    "m": {"size": 6499053},
    "h": {"size": 10831725},
    "sq": {"size": 21882106},
    "hr": None,
    "privilege": {"plLevel": "exhigh", "maxBrLevel": "hires", "maxbr": 999000},
}

DETAIL_SONG = {
    "id": 186016,
    "name": "晴天",
    "fee": 0,
    "duration": 269000,
    "ar": [{"name": "周杰伦"}],
    "al": {"name": "叶惠美", "picUrl": "http://p3.music.126.net/b.jpg"},
    "bMusic": {"size": 4317143},
    "mMusic": {"size": 6475693},
    "hMusic": {"size": 10792794},
    "sqMusic": {"size": 31529673},
    "hrMusic": None,
}


def test_match_target_covers_all_public_link_shapes() -> None:
    assert netease._match_target("https://music.163.com/song?id=186016") == ("song", "186016")
    assert netease._match_target("https://music.163.com/#/song?id=186016") == ("song", "186016")
    assert netease._match_target("https://y.music.163.com/m/song/186016") == ("song", "186016")
    assert netease._match_target("https://music.163.com/playlist?id=3778678") == (
        "playlist",
        "3778678",
    )
    assert netease._match_target("https://music.163.com/#/discover/toplist?id=3778678") == (
        "playlist",
        "3778678",
    )
    assert netease._match_target("https://music.163.com/album?id=32311") == ("album", "32311")
    assert netease._match_target("https://music.163.com/#/artist?id=6452") == ("artist", "6452")
    assert netease._match_target("https://music.163.com/") == ("", "")


def test_search_song_maps_fields_and_qualities() -> None:
    track = netease._track_from_song(SEARCH_SONG)

    assert track["songmid"] == "2668397359"
    assert track["platform"] == "netease"
    assert track["title"] == "晴天 (原唱 周杰伦)"
    assert track["artist"] == "RyaVocal / 周杰伦"
    assert track["album"] == "晴天"
    assert track["duration"] == 271
    assert track["cover"] == "https://p4.music.126.net/a.jpg"
    assert track["url"] == "https://music.163.com/song?id=2668397359"
    assert track["qualities"] == ["mp3_128", "mp3_192", "mp3_320", "flac"]
    assert track["max_quality"] == "flac"
    assert track["vip"] is False


def test_detail_song_reads_legacy_file_keys() -> None:
    track = netease._track_from_song(DETAIL_SONG)

    assert track["artist"] == "周杰伦"
    assert track["album"] == "叶惠美"
    assert track["duration"] == 269
    assert track["qualities"] == ["mp3_128", "mp3_192", "mp3_320", "flac"]


def test_qualities_are_empty_when_all_sizes_are_zero() -> None:
    song = {
        "id": 1,
        "l": {"size": 0},
        "m": {"size": 0},
        "h": {"size": 0},
        "sq": None,
        "hr": None,
        "privilege": {"maxBrLevel": "lossless"},
    }

    # 有文件信息就以文件信息为准：全 0 表示平台没给可用音频
    assert netease._qualities_from_song(song) == []


def test_qualities_fall_back_to_privilege_when_files_missing() -> None:
    assert netease._qualities_from_song({"privilege": {"plLevel": "standard"}}) == ["mp3_128"]
    assert netease._qualities_from_song({"privilege": {"maxBrLevel": "exhigh"}}) == [
        "mp3_128",
        "mp3_192",
        "mp3_320",
    ]
    assert netease._qualities_from_song({"privilege": {"maxbr": 999000}}) == [
        "mp3_128",
        "mp3_192",
        "mp3_320",
        "flac",
    ]
    assert netease._qualities_from_song({"privilege": {"plLevel": "none"}}) == []


def test_vip_flag_uses_fee() -> None:
    assert netease._is_vip({"fee": 1}) is True
    assert netease._is_vip({"fee": 4}) is True
    assert netease._is_vip({"fee": 0}) is False
    assert netease._is_vip({"fee": 8}) is False
    assert netease._is_vip({"fee": "1"}) is True
    assert netease._is_vip({}) is False


def test_quality_from_result_maps_levels_and_bitrate() -> None:
    assert netease._quality_from_result("standard", "mp3", 128) == "mp3_128"
    assert netease._quality_from_result("higher", "mp3", 192) == "mp3_192"
    assert netease._quality_from_result("exhigh", "mp3", 320) == "mp3_320"
    assert netease._quality_from_result("lossless", "flac", 900) == "flac"
    assert netease._quality_from_result("", "flac", 0) == "flac"
    assert netease._quality_from_result("", "mp3", 320) == "mp3_320"
    assert netease._quality_from_result("", "mp3", 192) == "mp3_192"
    assert netease._quality_from_result("", "mp3", 128) == "mp3_128"


def test_duration_accepts_milliseconds_and_seconds() -> None:
    assert netease._duration_seconds({"dt": 270738}) == 271
    assert netease._duration_seconds({"duration": 269000}) == 269
    assert netease._duration_seconds({"duration": 215}) == 215
    assert netease._duration_seconds({}) == 0


def _patch_client(monkeypatch, handler) -> None:
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(netease_module.httpx, "AsyncClient", factory)


@pytest.mark.asyncio
async def test_search_posts_cloudsearch_and_maps_total(monkeypatch) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"result": {"songs": [SEARCH_SONG, {"id": 0}], "songCount": 335}},
        )

    _patch_client(monkeypatch, handler)

    result = await netease.NeteaseProvider().search("晴天", page=2, limit=30)

    assert result["platform"] == "netease"
    assert result["total"] == 335
    assert [track["songmid"] for track in result["tracks"]] == ["2668397359"]
    assert seen[0].method == "POST"
    body = seen[0].content.decode("utf-8")
    assert "s=%E6%99%B4%E5%A4%A9" in body
    assert "offset=30" in body


@pytest.mark.asyncio
async def test_search_wraps_network_error(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    _patch_client(monkeypatch, handler)

    with pytest.raises(MusicError) as excinfo:
        await netease.NeteaseProvider().search("晴天")

    assert excinfo.value.status_code == 502
    assert excinfo.value.message == "网易云音乐搜索失败"


@pytest.mark.asyncio
async def test_resolve_song_fetches_detail(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/song/detail"
        return httpx.Response(
            200,
            json={"songs": [DETAIL_SONG], "privileges": [{"id": 186016, "fee": 0}]},
        )

    _patch_client(monkeypatch, handler)

    result = await netease.NeteaseProvider().resolve("https://music.163.com/#/song?id=186016")

    assert result["kind"] == "song"
    assert result["tracks"][0]["title"] == "晴天"
    assert result["tracks"][0]["qualities"] == ["mp3_128", "mp3_192", "mp3_320", "flac"]


@pytest.mark.asyncio
async def test_resolve_playlist_uses_track_ids_then_details(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v6/playlist/detail":
            return httpx.Response(
                200,
                json={
                    "playlist": {
                        "name": "热歌榜",
                        "coverImgUrl": "https://p1.music.126.net/cover.jpg",
                        "trackIds": [{"id": 186016}, {"id": 2668397359}],
                        "tracks": [],
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "songs": [DETAIL_SONG, SEARCH_SONG],
                "privileges": [{"id": 186016}, {"id": 2668397359}],
            },
        )

    _patch_client(monkeypatch, handler)

    result = await netease.NeteaseProvider().resolve(
        "https://music.163.com/#/playlist?id=3778678"
    )

    assert result["kind"] == "playlist"
    assert result["title"] == "热歌榜"
    assert result["total"] == 2
    assert [track["songmid"] for track in result["tracks"]] == ["186016", "2668397359"]


@pytest.mark.asyncio
async def test_resolve_album_reads_artist_object(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/album/32311"
        return httpx.Response(
            200,
            json={
                "album": {
                    "name": "叶惠美",
                    "artist": {"name": "周杰伦"},
                    "picUrl": "https://p2.music.126.net/album.jpg",
                },
                "songs": [DETAIL_SONG],
            },
        )

    _patch_client(monkeypatch, handler)

    result = await netease.NeteaseProvider().resolve("https://music.163.com/album?id=32311")

    assert result["kind"] == "album"
    assert result["artist"] == "周杰伦"
    assert result["cover"] == "https://p2.music.126.net/album.jpg"
    assert result["tracks"][0]["album"] == "叶惠美"


@pytest.mark.asyncio
async def test_resolve_artist_fetches_hot_song_details(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/artist/6452":
            return httpx.Response(
                200,
                json={
                    "artist": {"name": "周杰伦", "picUrl": "https://p3.music.126.net/ar.jpg"},
                    "hotSongs": [{"id": 186016, "name": "晴天"}],
                },
            )
        return httpx.Response(200, json={"songs": [DETAIL_SONG], "privileges": []})

    _patch_client(monkeypatch, handler)

    result = await netease.NeteaseProvider().resolve("https://music.163.com/#/artist?id=6452")

    assert result["kind"] == "artist"
    assert result["title"] == "周杰伦"
    assert result["total"] == 1
    assert result["tracks"][0]["title"] == "晴天"


@pytest.mark.asyncio
async def test_resolve_rejects_unknown_link() -> None:
    with pytest.raises(MusicError) as excinfo:
        await netease.NeteaseProvider().resolve("https://music.163.com/")

    assert excinfo.value.message == "无法识别的网易云音乐链接"


@pytest.mark.asyncio
async def test_login_state_reads_active_browser_and_nickname(monkeypatch) -> None:
    seen: dict[str, bool] = {}

    async def fake_values(names, domain_suffix="", *, active_browser_only=False):
        seen["active"] = active_browser_only
        seen["domain"] = domain_suffix
        return {"MUSIC_U": "cookie-value"}

    async def fake_name(music_u: str) -> str:
        assert music_u == "cookie-value"
        return "龚进"

    monkeypatch.setattr(netease_module, "current_cookie_values", fake_values)
    monkeypatch.setattr(netease.NeteaseProvider, "_account_name", staticmethod(fake_name))

    state = await netease.NeteaseProvider().login_state()

    assert state == {"logged_in": True, "account": "龚进"}
    assert seen["active"] is True
    assert seen["domain"] == "163.com"


@pytest.mark.asyncio
async def test_login_state_without_music_u(monkeypatch) -> None:
    async def fake_values(names, domain_suffix="", *, active_browser_only=False):
        return {"__csrf": "x"}

    monkeypatch.setattr(netease_module, "current_cookie_values", fake_values)

    assert await netease.NeteaseProvider().login_state() == {
        "logged_in": False,
        "account": "",
    }


class _FakeYDL:
    def __init__(self, options, info_factory):
        self.options = options
        self._info_factory = info_factory

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        return self._info_factory(self.options)

    def prepare_filename(self, info):
        return info["_path"]


def _patch_ydl(monkeypatch, tmp_path: Path, *, extra: dict | None = None):
    path = tmp_path / "晴天.mp3"
    path.write_bytes(b"audio")

    def factory(options):
        info = {
            "format_id": "exhigh",
            "ext": "mp3",
            "abr": 320,
            "duration": 271,
            "title": "晴天 (原唱 周杰伦)",
            "creators": ["RyaVocal", "周杰伦"],
            "album": "晴天",
            "thumbnail": "https://p4.music.126.net/a.jpg",
            "subtitles": {"lyrics": [{"data": "[00:00.000] 晴天\n"}]},
            "_path": str(path),
        }
        if extra:
            info.update(extra)
        return info

    monkeypatch.setattr(
        netease_module.yt_dlp,
        "YoutubeDL",
        lambda options: _FakeYDL(options, factory),
    )
    return path


@pytest.mark.asyncio
async def test_download_track_returns_lyrics_and_quality(tmp_path, monkeypatch) -> None:
    path = _patch_ydl(monkeypatch, tmp_path)
    monkeypatch.setattr(
        netease_module, "probe_audio_meta", lambda target: {"duration": 271, "bitrate": 320}
    )

    result = await netease.NeteaseProvider().download_track_async(
        {
            "songmid": "2668397359",
            "url": "https://music.163.com/song?id=2668397359",
            "title": "晴天",
            "artist": "RyaVocal",
            "duration": 271,
            "cover": "",
        },
        "auto",
        tmp_path,
        "晴天",
        None,
        lambda status: None,
        lambda: False,
    )

    assert result["path"] == str(path)
    assert result["quality"] == "mp3_320"
    assert result["bitrate"] == 320
    assert result["duration"] == 271
    assert result["lyrics"].startswith("[00:00.000]")
    assert result["artist"] == "RyaVocal / 周杰伦"


@pytest.mark.asyncio
async def test_download_track_rejects_preview_clip(tmp_path, monkeypatch) -> None:
    path = _patch_ydl(monkeypatch, tmp_path)
    monkeypatch.setattr(
        netease_module, "probe_audio_meta", lambda target: {"duration": 30, "bitrate": 128}
    )

    with pytest.raises(MusicError) as excinfo:
        await netease.NeteaseProvider().download_track_async(
            {
                "songmid": "1",
                "url": "https://music.163.com/song?id=1",
                "title": "会员曲",
                "artist": "歌手",
                "duration": 240,
            },
            "auto",
            tmp_path,
            "会员曲",
            None,
            lambda status: None,
            lambda: False,
        )

    assert excinfo.value.status_code == 403
    assert "完整播放权限" in excinfo.value.message
    assert not path.exists()


@pytest.mark.asyncio
async def test_download_track_maps_login_required(tmp_path, monkeypatch) -> None:
    def boom(options):
        raise DownloadError("This video is only available for registered users")

    monkeypatch.setattr(
        netease_module.yt_dlp,
        "YoutubeDL",
        lambda options: _FakeYDL(options, boom),
    )

    with pytest.raises(MusicError) as excinfo:
        await netease.NeteaseProvider().download_track_async(
            {"songmid": "1", "title": "会员曲", "duration": 240},
            "auto",
            tmp_path,
            "会员曲",
            None,
            lambda status: None,
            lambda: False,
        )

    assert excinfo.value.status_code == 401
    assert excinfo.value.message == "会员曲目需要先登录"


@pytest.mark.asyncio
async def test_download_track_reports_unavailable_for_vip(tmp_path, monkeypatch) -> None:
    def boom(options):
        raise DownloadError("No media links found; possibly due to geo restriction")

    monkeypatch.setattr(
        netease_module.yt_dlp,
        "YoutubeDL",
        lambda options: _FakeYDL(options, boom),
    )

    with pytest.raises(MusicError) as excinfo:
        await netease.NeteaseProvider().download_track_async(
            {"songmid": "1", "title": "会员曲", "duration": 240, "vip": True},
            "auto",
            tmp_path,
            "会员曲",
            None,
            lambda status: None,
            lambda: False,
        )

    assert excinfo.value.status_code == 403
    assert excinfo.value.message == "会员曲目下载失败"


@pytest.fixture
def music_env(tmp_path, monkeypatch):
    for name, value in (
        ("DATA_HOME", tmp_path),
        ("DATA_DIR", tmp_path / "data"),
        ("DOWNLOADS_DIR", tmp_path / "data" / "downloads"),
        ("RUNTIME_DIR", tmp_path / ".runtime"),
    ):
        monkeypatch.setattr(paths, name, value)
    (tmp_path / ".runtime").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "downloads").mkdir(parents=True, exist_ok=True)
    return tmp_path


@pytest.mark.asyncio
async def test_enqueue_fills_song_page_url_for_netease(music_env, monkeypatch) -> None:
    manager = MusicManager()
    monkeypatch.setattr(manager, "start", lambda: None)

    result = await manager.enqueue(
        "netease",
        "auto",
        [{"id": "2668397359", "title": "晴天", "artist": "RyaVocal", "vip": False}],
    )

    source = manager._jobs[result["jobs"][0]["id"]]["source"]
    assert source["songmid"] == "2668397359"
    assert source["url"] == "https://music.163.com/song?id=2668397359"
    assert result["jobs"][0]["platform"] == "netease"
