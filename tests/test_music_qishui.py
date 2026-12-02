# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""汽水音乐：关键词搜索、链接解析元数据、下载后 ffprobe 探测与音质映射。"""

import json
from types import SimpleNamespace

import httpx
import pytest

from music.providers import qishui


class _ProbeResult:
    def __init__(self, payload: dict) -> None:
        self.stdout = json.dumps(payload).encode("utf-8")


def test_probe_audio_meta_reads_duration_and_stream_bitrate(monkeypatch):
    monkeypatch.setattr(qishui, "ffprobe_path", lambda: "ffprobe")
    monkeypatch.setattr(
        qishui.subprocess,
        "run",
        lambda *args, **kwargs: _ProbeResult(
            {
                "streams": [{"bit_rate": "320000"}],
                "format": {"duration": "215.6", "bit_rate": "256000"},
            }
        ),
    )

    assert qishui.probe_audio_meta("song.m4a") == {"duration": 216, "bitrate": 320}


def test_probe_audio_meta_falls_back_to_format_bitrate(monkeypatch):
    monkeypatch.setattr(qishui, "ffprobe_path", lambda: "ffprobe")
    monkeypatch.setattr(
        qishui.subprocess,
        "run",
        lambda *args, **kwargs: _ProbeResult(
            {"streams": [{}], "format": {"duration": "180", "bit_rate": "128000"}}
        ),
    )

    assert qishui.probe_audio_meta("song.mp3") == {"duration": 180, "bitrate": 128}


def test_probe_audio_meta_returns_empty_without_tool(monkeypatch):
    monkeypatch.setattr(qishui, "ffprobe_path", lambda: None)

    assert qishui.probe_audio_meta("song.mp3") == {}


def test_probe_audio_meta_returns_empty_on_bad_output(monkeypatch):
    monkeypatch.setattr(qishui, "ffprobe_path", lambda: "ffprobe")
    monkeypatch.setattr(
        qishui.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=b"not json"),
    )

    assert qishui.probe_audio_meta("song.mp3") == {}


def test_quality_from_file_never_guesses_mp3_bitrate():
    assert qishui._quality_from_file("flac") == "flac"
    assert qishui._quality_from_file(".ape") == "ape"
    assert qishui._quality_from_file("mp3") == "unknown"
    assert qishui._quality_from_file("m4a") == "unknown"
    assert qishui._quality_from_file("") == "unknown"


@pytest.mark.asyncio
async def test_resolve_uses_page_meta_duration_and_cover(monkeypatch):
    from api.services.link_download import link_download_manager

    async def fake_sniff(url):
        item = SimpleNamespace(
            kind="direct", url="https://music.douyin.com/audio/abc.mp3", size=2048
        )
        return (
            [item],
            [{"name": "sessionid", "value": "x", "domain": ".douyin.com"}],
            "Mozilla/5.0",
            {
                "title": "晴天 - 周杰伦 - 汽水音乐",
                "duration": "215",
                "image": "https://cdn.example.com/cover.jpg",
            },
        )

    monkeypatch.setattr(link_download_manager, "sniff_media", fake_sniff)

    provider = qishui.QishuiProvider()

    async def no_share(url):
        return None

    monkeypatch.setattr(provider, "fetch_share_track", no_share)

    result = await provider.resolve("https://music.douyin.com/qishui/share/track/abc")

    track = result["tracks"][0]
    assert track["title"] == "晴天"
    assert track["artist"] == "周杰伦"
    assert track["duration"] == 215
    assert track["cover"] == "https://cdn.example.com/cover.jpg"


@pytest.mark.asyncio
async def test_download_track_probes_real_metadata(tmp_path, monkeypatch):
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "audio/mp4", "content-length": "4"},
            content=b"abcd",
        )

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(qishui.httpx, "AsyncClient", factory)
    monkeypatch.setattr(
        qishui, "probe_audio_meta", lambda path: {"duration": 201, "bitrate": 256}
    )

    progress: list[dict] = []
    result = await qishui.QishuiProvider().download_track(
        {
            "media_url": "https://music.douyin.com/audio/abc",
            "headers": {},
            "title": "晴天",
            "artist": "周杰伦",
            "album": "",
            "duration": 0,
            "cover": "",
        },
        tmp_path,
        "晴天",
        progress.append,
        lambda: False,
    )

    assert result["quality"] == "unknown"
    assert result["ext"] == "m4a"
    assert result["bitrate"] == 256
    assert result["duration"] == 201
    assert (tmp_path / "晴天.m4a").read_bytes() == b"abcd"
    assert progress and progress[-1]["downloaded_bytes"] == 4


def _json_transport(payload: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    return handler


def _patch_client(monkeypatch, handler):
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(qishui.httpx, "AsyncClient", factory)


@pytest.mark.asyncio
async def test_fetch_share_track_parses_router_data(monkeypatch):
    router = {
        "loaderData": {
            "track_page": {
                "audioWithLyricsOption": {
                    "url": "https://v9.douyinvod.com/audio/abc",
                    "duration": 239.832,
                    "previewStart": 0,
                    "previewEnd": 239.832,
                    "trackName": "晴天",
                    "artistName": "周杰伦",
                    "coverURL": "https://cdn.example.com/c.jpg",
                    "trackInfo": {
                        "album": {"name": "叶惠美"},
                        "artists": [{"name": "周杰伦"}],
                    },
                }
            }
        }
    }
    html = (
        "<script>window._ROUTER_DATA = "
        + json.dumps(router, ensure_ascii=False)
        + "; function runWindowFn(){}</script>"
    )
    _patch_client(monkeypatch, lambda request: httpx.Response(200, text=html))

    share = await qishui.QishuiProvider().fetch_share_track(
        "https://music.douyin.com/qishui/share/track?track_id=1"
    )

    assert share is not None
    assert share["media_url"].endswith("/audio/abc")
    assert share["title"] == "晴天"
    assert share["artist"] == "周杰伦"
    assert share["album"] == "叶惠美"
    assert share["duration"] == 240
    assert share["full"] is True


@pytest.mark.asyncio
async def test_fetch_share_track_marks_preview_clip(monkeypatch):
    router = {
        "loaderData": {
            "track_page": {
                "audioWithLyricsOption": {
                    "url": "https://v9.douyinvod.com/audio/trial",
                    "duration": 240,
                    "previewStart": 0,
                    "previewEnd": 30,
                }
            }
        }
    }
    html = "<script>_ROUTER_DATA = " + json.dumps(router) + ";</script>"
    _patch_client(monkeypatch, lambda request: httpx.Response(200, text=html))

    share = await qishui.QishuiProvider().fetch_share_track(
        "https://music.douyin.com/qishui/share/track?track_id=1"
    )

    assert share is not None
    assert share["full"] is False


def _search_item(item_id: str, title: str, artist: str, **extra) -> dict:
    payload = {
        "item_id": item_id,
        "title": title,
        "author_info": {"name": artist},
        "cover_url": f"https://cdn.example.com/{item_id}.jpg",
        "duration": 215,
        "qishui_label_info": {"only_vip_playable": False, "only_vip_download": True},
    }
    payload.update(extra)
    return payload


@pytest.mark.asyncio
async def test_search_ranks_exact_match_first(monkeypatch):
    calls: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(
            200,
            json={
                "data": {
                    "list": [
                        _search_item("1", "晴天 (Cover)", "某翻唱"),
                        _search_item("2", "晴天", "周杰伦", qishui_label_info={"only_vip_playable": True}),
                        {"item_id": "", "title": "缺 id 的脏数据"},
                    ]
                }
            },
        )

    _patch_client(monkeypatch, handler)

    result = await qishui.QishuiProvider().search("晴天", page=1, limit=20)

    assert result["platform"] == "soda"
    assert result["total"] == 2
    tracks = result["tracks"]
    assert tracks[0]["songmid"] == "2"
    assert tracks[0]["title"] == "晴天"
    assert tracks[0]["artist"] == "周杰伦"
    assert tracks[0]["url"] == "https://music.douyin.com/qishui/share/track?track_id=2"
    assert tracks[0]["vip"] is True
    assert tracks[0]["duration"] == 215
    assert "search_type=music" in str(calls[0])
    assert "search_source=qishui" in str(calls[0])
    assert "limit=200" in str(calls[0])


@pytest.mark.asyncio
async def test_search_demotes_derivative_versions_and_short_clips(monkeypatch):
    items = [
        _search_item("1", "夜曲（伴奏）", "某翻唱", duration=45),
        _search_item("2", "夜曲 (钢琴版)", "某翻唱", duration=226),
        _search_item("3", "夜曲", "完整版", duration=226),
        _search_item("4", "夜曲 60秒片段", "某翻唱", duration=60),
    ]
    _patch_client(monkeypatch, _json_transport({"data": {"list": items}}))

    result = await qishui.QishuiProvider().search("夜曲")

    assert [track["songmid"] for track in result["tracks"]] == ["3", "2", "4", "1"]


@pytest.mark.asyncio
async def test_search_paginates_locally(monkeypatch):
    items = [_search_item(str(index), f"歌曲{index}", "歌手") for index in range(1, 6)]
    _patch_client(monkeypatch, _json_transport({"data": {"list": items}}))

    provider = qishui.QishuiProvider()
    first = await provider.search("歌曲", page=1, limit=2)
    second = await provider.search("歌曲", page=2, limit=2)

    assert [track["songmid"] for track in first["tracks"]] == ["1", "2"]
    assert [track["songmid"] for track in second["tracks"]] == ["3", "4"]


@pytest.mark.asyncio
async def test_search_returns_notice_when_catalog_empty(monkeypatch):
    _patch_client(monkeypatch, _json_transport({"data": {"list": []}}))

    result = await qishui.QishuiProvider().search("没有这首歌")

    assert result["tracks"] == []
    assert result["notice"]


@pytest.mark.asyncio
async def test_search_wraps_network_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    _patch_client(monkeypatch, handler)

    with pytest.raises(qishui.MusicError) as excinfo:
        await qishui.QishuiProvider().search("晴天")

    assert excinfo.value.status_code == 502
    assert "汽水音乐搜索失败" == excinfo.value.message


@pytest.mark.asyncio
async def test_fetch_lyric_reads_public_detail(monkeypatch):
    _patch_client(
        monkeypatch,
        _json_transport(
            {"data": {"list": [{"lyric_info": {"lyric_text": "[00:15.97]如果那两个字没有颤抖\n"}}]}}
        ),
    )

    lyric = await qishui.QishuiProvider()._fetch_lyric("7653373169122756614")

    assert lyric.startswith("[00:15.97]")


@pytest.mark.asyncio
async def test_fetch_lyric_returns_empty_on_failure(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"oops")

    _patch_client(monkeypatch, handler)

    assert await qishui.QishuiProvider()._fetch_lyric("1") == ""


@pytest.mark.asyncio
async def test_download_track_sniffs_media_when_missing(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "audio/mp4", "content-length": "4"},
            content=b"abcd",
        )

    _patch_client(monkeypatch, handler)
    monkeypatch.setattr(qishui, "probe_audio_meta", lambda path: {"duration": 210, "bitrate": 256})
    provider = qishui.QishuiProvider()
    sniffed_urls: list[str] = []

    async def fake_sniff(target):
        sniffed_urls.append(target)
        return {
            "media_url": "https://music.douyin.com/audio/abc",
            "headers": {"Referer": target},
            "size": 4,
            "page_meta": {},
        }

    monkeypatch.setattr(provider, "_sniff_audio", fake_sniff)

    async def no_share(url):
        return None

    monkeypatch.setattr(provider, "fetch_share_track", no_share)

    async def fake_lyric(item_id):
        return "[00:01.00]歌词\n"

    monkeypatch.setattr(provider, "_fetch_lyric", fake_lyric)

    track = {
        "songmid": "7653373169122756614",
        "url": "https://music.douyin.com/qishui/share/track?track_id=7653373169122756614",
        "title": "晴天",
        "artist": "周杰伦",
        "duration": 215,
        "cover": "",
    }
    result = await provider.download_track(track, tmp_path, "晴天", lambda status: None, lambda: False)

    assert sniffed_urls == [track["url"]]
    assert track["media_url"] == "https://music.douyin.com/audio/abc"
    assert result["lyrics"].startswith("[00:01.00]")
    assert (tmp_path / "晴天.m4a").read_bytes() == b"abcd"


@pytest.mark.asyncio
async def test_download_track_rejects_preview_clip(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "audio/mp4", "content-length": "4"},
            content=b"abcd",
        )

    _patch_client(monkeypatch, handler)
    monkeypatch.setattr(qishui, "probe_audio_meta", lambda path: {"duration": 30, "bitrate": 128})

    with pytest.raises(qishui.MusicError) as excinfo:
        await qishui.QishuiProvider().download_track(
            {
                "media_url": "https://music.douyin.com/audio/abc",
                "headers": {},
                "title": "晴天",
                "artist": "周杰伦",
                "duration": 215,
            },
            tmp_path,
            "晴天",
            lambda status: None,
            lambda: False,
        )

    assert excinfo.value.status_code == 403
    assert "完整播放权限" in excinfo.value.message
    assert not (tmp_path / "晴天.m4a").exists()


def _share_payload(full: bool = True, **overrides) -> dict:
    payload = {
        "songmid": "7459967836317698085",
        "title": "晴天",
        "artist": "周杰伦",
        "album": "叶惠美",
        "duration": 240,
        "cover": "https://cdn.example.com/cover.jpg",
        "media_url": "https://v9.douyinvod.com/audio/abc",
        "full": full,
        "headers": {"Referer": "https://music.douyin.com/"},
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_resolve_prefers_share_ssr_without_browser(monkeypatch):
    from api.services.link_download import link_download_manager

    async def fail_sniff(url):
        raise AssertionError("分享页自带音频地址，不应打开浏览器")

    monkeypatch.setattr(link_download_manager, "sniff_media", fail_sniff)
    provider = qishui.QishuiProvider()

    async def fake_share(url):
        return _share_payload()

    monkeypatch.setattr(provider, "fetch_share_track", fake_share)

    result = await provider.resolve(
        "https://music.douyin.com/qishui/share/track?track_id=7459967836317698085"
    )

    track = result["tracks"][0]
    assert track["songmid"] == "7459967836317698085"
    assert track["title"] == "晴天"
    assert track["artist"] == "周杰伦"
    assert track["album"] == "叶惠美"
    assert track["duration"] == 240
    assert track["cover"] == "https://cdn.example.com/cover.jpg"
    assert track["media_url"] == "https://v9.douyinvod.com/audio/abc"


@pytest.mark.asyncio
async def test_resolve_leaves_media_empty_for_preview_only_share(monkeypatch):
    provider = qishui.QishuiProvider()

    async def fake_share(url):
        return _share_payload(full=False)

    monkeypatch.setattr(provider, "fetch_share_track", fake_share)

    result = await provider.resolve("https://music.douyin.com/qishui/share/track/1")

    track = result["tracks"][0]
    assert track["title"] == "晴天"
    assert track["media_url"] == ""
    assert track["headers"] == {}


@pytest.mark.asyncio
async def test_download_track_uses_share_ssr_before_sniffing(tmp_path, monkeypatch):
    _patch_client(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={"content-type": "audio/mp4", "content-length": "4"},
            content=b"abcd",
        ),
    )
    monkeypatch.setattr(qishui, "probe_audio_meta", lambda path: {"duration": 240, "bitrate": 256})
    provider = qishui.QishuiProvider()

    async def fail_sniff(target):
        raise AssertionError("分享页已给音频地址，不应再开浏览器")

    monkeypatch.setattr(provider, "_sniff_audio", fail_sniff)

    async def fake_share(url):
        return _share_payload()

    monkeypatch.setattr(provider, "fetch_share_track", fake_share)

    async def fake_lyric(item_id):
        return "[00:01.00]歌词\n"

    monkeypatch.setattr(provider, "_fetch_lyric", fake_lyric)

    track = {
        "songmid": "7459967836317698085",
        "url": "https://music.douyin.com/qishui/share/track?track_id=7459967836317698085",
        "title": "",
        "artist": "",
        "duration": 0,
    }
    result = await provider.download_track(
        track, tmp_path, "晴天", lambda status: None, lambda: False
    )

    assert track["media_url"] == "https://v9.douyinvod.com/audio/abc"
    assert track["title"] == "晴天"
    assert track["artist"] == "周杰伦"
    assert track["duration"] == 240
    assert result["lyrics"].startswith("[00:01.00]")
    assert (tmp_path / "晴天.m4a").read_bytes() == b"abcd"


@pytest.mark.asyncio
async def test_download_track_reports_permission_when_preview_and_sniff_fails(
    tmp_path, monkeypatch
):
    provider = qishui.QishuiProvider()

    async def fake_share(url):
        return _share_payload(full=False)

    async def broken_sniff(target):
        raise qishui.MusicError("没有在该页面找到音频", status_code=404)

    monkeypatch.setattr(provider, "fetch_share_track", fake_share)
    monkeypatch.setattr(provider, "_sniff_audio", broken_sniff)

    with pytest.raises(qishui.MusicError) as excinfo:
        await provider.download_track(
            {
                "songmid": "1",
                "url": "https://music.douyin.com/qishui/share/track?track_id=1",
                "title": "晴天",
                "duration": 240,
            },
            tmp_path,
            "晴天",
            lambda status: None,
            lambda: False,
        )

    assert excinfo.value.status_code == 403
    assert "完整播放权限" in excinfo.value.message
