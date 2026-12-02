# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""酷我音乐 provider 的离线断言。

硬约束（都是实测撞出来的）：
* 搜索接口返回的是**单引号 JSON**，还能碰上歌名里的撇号（``Don't``）——换引号
  只许换定界的那几个，不能把词内撇号也换掉，否则整批结果解析失败。
* 匿名只有 128K：``format=flac`` / ``br=320kmp3`` 都被拒，``max_quality`` 必须
  如实标 ``mp3_128``，不许按 ``FORMATS`` 里的 ``MP3H`` / ``ALFLAC`` 冒充。
* 歌词是 ``{"time": 秒浮点, "lineLyric": ...}`` 列表，得自己拼成 LRC。
"""

from __future__ import annotations

import pytest

from music.providers import kuwo
from music.types import MusicError

RID = "482831786"


def _raw(**overrides):
    payload = {
        "SONGNAME": "起风了 (DJ 阿树版)",
        "ARTIST": "买辣椒也用券",
        "ALBUM": "起风了",
        "MUSICRID": f"MUSIC_{RID}",
        "DURATION": "246",
        "FORMATS": "AAC48|ALFLAC|MP3128|MP3H|OGG192",
        "PAY": "0",
        "web_albumpic_short": "120/42/29/4247580259.jpg",
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------- 搜索文本清洗


def test_single_quoted_json_is_parsed():
    text = "{'abslist':[{'SONGNAME':'起风了'}],'TOTAL':'86'}"
    payload = kuwo._parse_json(text)
    assert payload["TOTAL"] == "86"
    assert payload["abslist"][0]["SONGNAME"] == "起风了"


def test_apostrophe_inside_value_survives():
    """``Don't`` 里的撇号不能被当成定界符换掉，否则整批解析失败。"""
    text = "{'abslist':[{'SONGNAME':'Don't Stop','ARTIST':'A'}],'TOTAL':'1'}"
    payload = kuwo._parse_json(text)
    assert payload["abslist"][0]["SONGNAME"] == "Don't Stop"


def test_double_quoted_json_also_accepted():
    payload = kuwo._parse_json('{"abslist": [], "TOTAL": "0"}')
    assert payload["TOTAL"] == "0"


def test_unparsable_body_raises_business_error():
    with pytest.raises(MusicError):
        kuwo._parse_json("<html>busy</html>")


def test_clean_text_strips_nbsp():
    """搜索接口的歌名里夹着 HTML 实体，不清掉会原样写进文件名。"""
    assert kuwo._clean_text("晴天&nbsp;Live") == "晴天 Live"
    assert kuwo._clean_text("周杰伦\\&五月天") == "周杰伦&五月天"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("晴天&nbsp;Live", "晴天 Live"),
        ("周杰伦\\&五月天", "周杰伦&五月天"),
        ("周杰伦\\u0026五月天", "周杰伦&五月天"),
        ("  多余   空格  ", "多余 空格"),
    ],
)
def test_clean_text(raw, expected):
    assert kuwo._clean_text(raw) == expected


# ---------------------------------------------------------------- 曲目映射


def test_track_mapping_and_honest_quality():
    track = kuwo._track_from_search(_raw())
    assert track is not None
    assert track["platform"] == "kuwo"
    assert track["songmid"] == RID
    assert track["duration"] == 246
    assert track["vip"] is False
    # FORMATS 里写着 MP3H / ALFLAC，匿名一样拿不到，不许虚标
    assert track["max_quality"] == "mp3_128"
    assert track["cover"] == "https://img1.kuwo.cn/star/albumcover/120/42/29/4247580259.jpg"


def test_vip_track_keeps_quality_empty():
    track = kuwo._track_from_search(_raw(PAY="1"))
    assert track["vip"] is True
    assert track["max_quality"] == ""


def test_track_without_rid_is_dropped():
    assert kuwo._track_from_search(_raw(MUSICRID="")) is None
    assert kuwo._track_from_search(_raw(SONGNAME="")) is None


# ---------------------------------------------------------------- 歌词拼装


def test_lrc_is_built_from_seconds():
    rows = [
        {"time": 0, "lineLyric": "第一句"},
        {"time": 12.345, "lineLyric": "第二句"},
        {"time": 75.5, "lineLyric": "第三句"},
        {"time": -1, "lineLyric": "坏数据"},
        {"time": 3, "lineLyric": ""},
    ]
    assert kuwo._lrc_from_rows(rows) == (
        "[00:00.00]第一句\n[00:12.35]第二句\n[01:15.50]第三句"
    )


def test_lrc_handles_missing_list():
    assert kuwo._lrc_from_rows(None) == ""
    assert kuwo._lrc_from_rows([]) == ""


# ---------------------------------------------------------------- 链接解析


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.kuwo.cn/play_detail/{RID}",
        f"https://www.kuwo.cn/play_detail/{RID}?from=web",
        f"http://m.kuwo.cn/newh5/singles/songinfoandlrc?musicId={RID}",
        f"https://www.kuwo.cn/?rid=MUSIC_{RID}",
        f"MUSIC_{RID}",
    ],
)
def test_rid_from_url(url):
    assert kuwo._rid_from_url(url) == RID


def test_rid_from_url_rejects_search_link():
    assert kuwo._rid_from_url("https://www.kuwo.cn/search/list?key=起风了") == ""


def test_rid_from_detail_url():
    assert kuwo._rid_from_url(f"https://www.kuwo.cn/play_detail/{RID}") == RID


# ---------------------------------------------------------------- 下载链路


@pytest.fixture
def track():
    return kuwo._track_from_search(_raw())


@pytest.mark.asyncio
async def test_download_writes_file_and_lyrics(tmp_path, track, monkeypatch):
    async def fake_play_url(self, rid):
        return "http://kw.example.com/a.mp3"

    async def fake_detail(self, rid):
        return {
            "songinfo": {
                "songName": "起风了",
                "artist": "买辣椒也用券",
                "album": "专辑A",
                # 详情里的 pic 是歌手头像，不许顶掉搜索给的专辑封面
                "pic": "https://star.kuwo.cn/star/starheads/180/s4s6/83/1064550020.jpg",
            },
            "lrclist": [{"time": 1.5, "lineLyric": "唱一句"}],
        }

    async def fake_download_stream(url, target_dir, stem, **kwargs):
        path = target_dir / f"{stem}.mp3"
        path.write_bytes(b"ID3fake")
        return {"path": path, "ext": "mp3", "total": 8}

    monkeypatch.setattr(kuwo.KuwoProvider, "_play_url", fake_play_url)
    monkeypatch.setattr(kuwo.KuwoProvider, "_detail", fake_detail)
    monkeypatch.setattr(kuwo, "download_stream", fake_download_stream)
    monkeypatch.setattr(kuwo, "probe_audio_meta", lambda path: {"duration": 247, "bitrate": 128})

    result = await kuwo.KuwoProvider().download_track(
        track, tmp_path, "song", lambda status: None, lambda: False
    )
    assert result["quality"] == "mp3_128"
    assert result["lyrics"] == "[00:01.50]唱一句"
    # 搜索结果里已经有专辑名，就不再被详情覆盖
    assert result["album"] == "起风了"
    # 搜索结果里的专辑图优先，不会被详情里的歌手头像顶掉
    assert result["cover"].endswith("4247580259.jpg")
    assert result["duration"] == 247


@pytest.mark.asyncio
async def test_download_rejects_preview_clip(tmp_path, track, monkeypatch):
    async def fake_play_url(self, rid):
        return "http://kw.example.com/a.mp3"

    async def fake_download_stream(url, target_dir, stem, **kwargs):
        path = target_dir / f"{stem}.mp3"
        path.write_bytes(b"ID3fake")
        return {"path": path, "ext": "mp3", "total": 8}

    monkeypatch.setattr(kuwo.KuwoProvider, "_play_url", fake_play_url)
    monkeypatch.setattr(kuwo, "download_stream", fake_download_stream)
    monkeypatch.setattr(kuwo, "probe_audio_meta", lambda path: {"duration": 30, "bitrate": 128})

    with pytest.raises(MusicError) as caught:
        await kuwo.KuwoProvider().download_track(
            track, tmp_path, "song", lambda status: None, lambda: False
        )
    assert caught.value.status_code == 403
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_play_url_refusal_becomes_business_error(monkeypatch):
    class _Response:
        text = "refuse request!"

        def raise_for_status(self):
            return None

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            return _Response()

    monkeypatch.setattr(kuwo.KuwoProvider, "_client", staticmethod(lambda: _Client()))
    with pytest.raises(MusicError) as caught:
        await kuwo.KuwoProvider()._play_url(RID)
    assert "没有返回可下载地址" in caught.value.message


@pytest.mark.asyncio
async def test_resolve_builds_single_track(monkeypatch):
    async def fake_detail(self, rid):
        return {
            "songinfo": {
                "songName": "起风了 (DJ 阿树版)",
                "artist": "买辣椒也用券",
                "album": "起风了",
                "duration": 246,
                "pic": "https://star.kuwo.cn/star/starheads/180/x.jpg",
            },
            "lrclist": [],
        }

    monkeypatch.setattr(kuwo.KuwoProvider, "_detail", fake_detail)
    resolved = await kuwo.KuwoProvider().resolve(f"https://www.kuwo.cn/play_detail/{RID}")
    assert resolved["kind"] == "song"
    assert resolved["total"] == 1
    assert resolved["tracks"][0]["songmid"] == RID
    assert resolved["tracks"][0]["duration"] == 246
