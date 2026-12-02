# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""酷狗音乐 provider 的离线断言。

硬约束（都是实测撞出来的，改坏会直接骗到用户）：
* 免费曲匿名只有 128K，``max_quality`` 必须如实标 ``mp3_128``；
  付费曲（``pay_type``/``privilege`` 非 0）在列表里就标空，不按搜索结果里的
  ``320filesize`` / ``sqfilesize`` 冒充 320K / 无损。
* 付费曲下载必须抛「需要酷狗会员」这种明确错误，不能报成网络失败。
* 歌词接口返回的 ``content`` 是 base64，解出来还要去掉 BOM。
* 只拿到试听片段时必须删掉文件并报错，不能当整首存下来。
"""

from __future__ import annotations

import base64

import pytest

from music.providers import kugou
from music.types import MusicError

HASH = "377482556856cad7cccc94df32f9d939"


def _raw(**overrides):
    payload = {
        "songname": "起风了 (网友改编)",
        "singername": "买辣椒也用券",
        "hash": HASH,
        "album_id": 71527329,
        "duration": 280,
        "pay_type": 0,
        "privilege": 0,
        "filesize": 4491693,
        "320filesize": 11234567,
        "sqfilesize": 34567890,
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------- 搜索字段映射


def test_track_keeps_platform_fields():
    track = kugou._track_from_search(_raw())
    assert track is not None
    assert track["platform"] == "kugou"
    assert track["songmid"] == HASH
    assert track["title"] == "起风了 (网友改编)"
    assert track["artist"] == "买辣椒也用券"
    assert track["duration"] == 280
    assert track["vip"] is False
    assert HASH in track["url"]
    assert "album_id=71527329" in track["url"]


def test_free_track_reports_real_max_quality():
    """搜索结果里 sqfilesize 很大也没用——匿名只有 128K，不许虚标。"""
    track = kugou._track_from_search(_raw())
    assert track["qualities"] == ["mp3_128"]
    assert track["max_quality"] == "mp3_128"


@pytest.mark.parametrize("field", ["pay_type", "privilege"])
def test_paid_track_is_flagged_and_quality_left_empty(field):
    track = kugou._track_from_search(_raw(**{field: 3}))
    assert track["vip"] is True
    assert track["max_quality"] == "", "拿不到的档位留空，别写 128K 让人以为是能下"
    assert track["qualities"] == []


def test_track_without_hash_is_dropped():
    assert kugou._track_from_search(_raw(hash="")) is None
    assert kugou._track_from_search(_raw(hash="not-a-hash")) is None
    assert kugou._track_from_search(_raw(songname="")) is None


def test_search_duration_is_seconds_not_milliseconds():
    track = kugou._track_from_search(_raw(duration=280))
    assert track["duration"] == 280


def test_long_duration_is_treated_as_milliseconds():
    """偶尔给毫秒：280000 必须折算成 280 秒，不能原样写进去。"""
    assert kugou._duration_seconds(280000) == 280


def test_cover_url_replaces_size_placeholder():
    raw = "http://imge.kugou.com/stdmusic/{size}/20240423/cover.jpg"
    assert kugou._cover_url(raw) == "http://imge.kugou.com/stdmusic/480/20240423/cover.jpg"
    assert kugou._cover_url("") == ""


# ---------------------------------------------------------------- 链接解析


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.kugou.com/song/#hash={HASH}&album_id=71527329",
        f"https://www.kugou.com/song/?hash={HASH}",
        f"https://www.kugou.com/mixsong/{HASH}.html",
        HASH.upper(),
    ],
)
def test_hash_from_url(url):
    assert kugou._hash_from_url(url) == HASH


def test_hash_from_url_rejects_unknown_link():
    assert kugou._hash_from_url("https://www.kugou.com/yy/special/single/123.html") == ""


# ---------------------------------------------------------------- 取流错误分类


def test_paid_resource_becomes_member_error():
    error = kugou._stream_error(
        {"status": 0, "error": "The Resource Needs to be Paid"}, {"vip": True}
    )
    assert isinstance(error, MusicError)
    assert error.status_code == 403
    assert "会员" in error.message


def test_paid_status_without_message_still_member_error():
    error = kugou._stream_error({"status": 2}, {"vip": False})
    assert error.status_code == 403


def test_other_stream_failure_is_502():
    error = kugou._stream_error({"status": 0, "error": "some backend hiccup"}, {})
    assert error.status_code == 502
    assert "取流失败" in error.message


# ---------------------------------------------------------------- 歌词 base64


def test_lyric_content_is_base64_with_bom():
    lrc = "[id:$00000000]\r\n[ar:买辣椒也用券]\r\n[00:00.00]这一路上走走停停"
    encoded = base64.b64encode(("\ufeff" + lrc).encode("utf-8")).decode()
    decoded = kugou._decode_lyric(encoded)
    assert decoded.startswith("[id:")
    assert "\ufeff" not in decoded
    assert "\r" not in decoded
    assert "这一路上走走停停" in decoded


def test_lyric_plain_text_falls_back():
    assert kugou._decode_lyric("[00:01.00]清唱") == "[00:01.00]清唱"


# ---------------------------------------------------------------- 下载链路


@pytest.fixture
def free_track():
    return kugou._track_from_search(_raw())


def _patch_network(monkeypatch, *, stream_payload, saved=None, probe=None, lyric="[00:01.00]hi"):
    async def fake_stream_info(self, hash_):
        return stream_payload

    async def fake_song_info(self, hash_):
        return {"songName": "起风了", "singerName": "买辣椒也用券"}

    async def fake_album_meta(self, album_id):
        return {"cover": "http://imge.kugou.com/stdmusic/480/cover.jpg", "name": "专辑名"}

    async def fake_lyric(self, hash_):
        return lyric

    async def fake_download_stream(url, target_dir, stem, **kwargs):
        path = target_dir / f"{stem}.mp3"
        path.write_bytes(b"ID3fake")
        return {"path": path, "ext": "mp3", "total": 8}

    monkeypatch.setattr(kugou.KugouProvider, "_stream_info", fake_stream_info)
    monkeypatch.setattr(kugou.KugouProvider, "_song_info", fake_song_info)
    monkeypatch.setattr(kugou.KugouProvider, "_album_meta", fake_album_meta)
    monkeypatch.setattr(kugou.KugouProvider, "_lyric", fake_lyric)
    monkeypatch.setattr(kugou, "download_stream", fake_download_stream)
    if probe is not None:
        monkeypatch.setattr(kugou, "probe_audio_meta", lambda path: probe)


async def _run_download(track, tmp_path):
    return await kugou.KugouProvider().download_track(
        track, tmp_path, "song", lambda status: None, lambda: False
    )


@pytest.mark.asyncio
async def test_download_paid_track_raises_before_writing(tmp_path, free_track, monkeypatch):
    _patch_network(
        monkeypatch,
        stream_payload={"status": 0, "error": "The Resource Needs to be Paid"},
    )
    paid = dict(free_track, vip=True)
    with pytest.raises(MusicError) as caught:
        await _run_download(paid, tmp_path)
    assert caught.value.status_code == 403
    assert list(tmp_path.iterdir()) == [], "付费曲不该留下任何半成品"


@pytest.mark.asyncio
async def test_download_success_uses_real_bitrate_and_cover(tmp_path, free_track, monkeypatch):
    _patch_network(
        monkeypatch,
        stream_payload={
            "status": 1,
            "bitRate": 128000,
            "extName": "mp3",
            "timeLength": 280,
            "url": ["http://fs.example.com/a.mp3", "http://fs.example.com/b.mp3"],
        },
        probe={"duration": 281, "bitrate": 128},
    )
    result = await _run_download(free_track, tmp_path)
    assert result["quality"] == "mp3_128", "128K 的流不能标成 320K"
    assert result["bitrate"] == 128
    assert result["duration"] == 281
    assert result["cover"].endswith("480/cover.jpg")
    assert "{size}" not in result["cover"]
    assert result["lyrics"].startswith("[00:01.00]")
    assert result["album"] == "专辑名"


@pytest.mark.asyncio
async def test_download_rejects_preview_clip(tmp_path, free_track, monkeypatch):
    _patch_network(
        monkeypatch,
        stream_payload={
            "status": 1,
            "bitRate": 128000,
            "extName": "mp3",
            "timeLength": 280,
            "url": "http://fs.example.com/a.mp3",
        },
        probe={"duration": 30, "bitrate": 128},
    )
    with pytest.raises(MusicError) as caught:
        await _run_download(free_track, tmp_path)
    assert caught.value.status_code == 403
    assert "试听" in caught.value.message
    assert list(tmp_path.iterdir()) == [], "只拿到试听片段时不能留下文件"


@pytest.mark.asyncio
async def test_download_without_hash_is_rejected(tmp_path):
    with pytest.raises(MusicError):
        await _run_download({"songmid": "", "title": "x"}, tmp_path)
