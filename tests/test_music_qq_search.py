# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""QQ 音乐搜索/详情解析与音质推导的回归测试。

搜索接口返回的是嵌套原始结构（``singer[]``、``pay.payplay``、``sizeflac``），
而下载链路用 yt-dlp 的 ``file.size_flac`` 结构，两处字段名不同、很容易改错。
这里只钉住纯解析逻辑：不联网、不调用 yt-dlp、不启动浏览器。
"""

from __future__ import annotations

import pytest

import music.cookies as cookies_module
import music.providers.qishui as qishui_module
import music.providers.qq as qq_module
from music.cookies import _record_cookie, current_cookie_values
from music.providers.qishui import QishuiProvider
from music.providers.qq import (
    QQMusicProvider,
    _song_from_detail,
    _song_from_search,
    _song_qualities,
    _strip_jsonp,
)
from music.service import MusicManager
from music.types import max_quality, quality_from_format_id

SEARCH_SONG = {
    "songmid": "0039MnYb0qxYhV",
    "songname": "晴天",
    "albumname": "叶惠美",
    "albummid": "000MkMni19ClKG",
    "interval": 269,
    "pay": {"payplay": 1},
    "size128": 4302862,
    "size320": 10757140,
    "sizeape": 0,
    "sizeflac": 28851622,
    "singer": [{"name": "周杰伦"}, {"name": "袁咏琳"}],
}


def test_search_song_maps_all_fields() -> None:
    """搜索条目要带齐歌名、多歌手、专辑、时长、封面与详情链接"""
    track = _song_from_search(SEARCH_SONG)

    assert track["id"] == "0039MnYb0qxYhV"
    assert track["songmid"] == "0039MnYb0qxYhV"
    assert track["platform"] == "qq"
    assert track["title"] == "晴天"
    assert track["artist"] == "周杰伦 / 袁咏琳"
    assert track["album"] == "叶惠美"
    assert track["duration"] == 269
    assert track["cover"] == (
        "https://y.gtimg.cn/music/photo_new/T002R500x500M000000MkMni19ClKG.jpg"
    )
    assert track["url"] == "https://y.qq.com/n/ryqq/songDetail/0039MnYb0qxYhV"


def test_search_song_qualities_follow_file_sizes() -> None:
    """有 128/320/FLAC 体积、没有 APE 体积时，上限应判定为 FLAC"""
    track = _song_from_search(SEARCH_SONG)

    assert track["qualities"] == ["mp3_128", "mp3_320", "flac"]
    assert track["max_quality"] == "flac"


def test_search_song_vip_flag_comes_from_payplay() -> None:
    """payplay=1 是 VIP 曲目，下载前需要登录态"""
    assert _song_from_search(SEARCH_SONG)["vip"] is True

    free = dict(SEARCH_SONG, pay={"payplay": 0})
    assert _song_from_search(free)["vip"] is False


def test_search_song_without_album_mid_has_no_cover() -> None:
    """缺少 albummid 时不要拼出无效封面地址"""
    track = _song_from_search(dict(SEARCH_SONG, albummid=""))

    assert track["cover"] == ""


def test_search_song_without_songmid_is_marked_empty() -> None:
    """没有 songmid 的条目应留空 id/url，方便上层过滤掉"""
    track = _song_from_search({"songname": "无 mid"})

    assert track["id"] == ""
    assert track["url"] == ""


def test_song_qualities_ignores_zero_sizes() -> None:
    """体积为 0 或字段缺失都不算可用音质"""
    assert _song_qualities({}) == []
    assert _song_qualities({"size128": 0, "size320": "0"}) == []
    assert _song_qualities({"size128": "1024"}) == ["mp3_128"]


def test_detail_song_reads_ytdlp_file_sizes() -> None:
    """详情解析用的是 file.size_* 字段与 pay.pay_play"""
    track = _song_from_detail(
        {
            "mid": "001DLpjA0ZQMTc",
            "title": "七里香",
            "interval": 299,
            "album": {"mid": "001f0oAc0FHnEo", "title": "七里香"},
            "singer": [{"name": "周杰伦"}],
            "pay": {"pay_play": 1},
            "file": {
                "size_128mp3": 1024,
                "size_320mp3": 2048,
                "size_ape": 0,
                "size_flac": 4096,
            },
        }
    )

    assert track["artist"] == "周杰伦"
    assert track["album"] == "七里香"
    assert track["vip"] is True
    assert track["qualities"] == ["mp3_128", "mp3_320", "flac"]
    assert track["max_quality"] == "flac"


def test_max_quality_returns_empty_for_no_qualities() -> None:
    """没有候选音质时不要返回默认档位"""
    assert max_quality([]) == ""
    assert max_quality(["mp3_128", "mp3_320"]) == "mp3_320"


def test_quality_from_format_id_covers_ytdlp_chain() -> None:
    """yt-dlp 的 format_id 与扩展名都要能映射回统一音质标识"""
    assert quality_from_format_id("flac") == "flac"
    assert quality_from_format_id("ape") == "ape"
    assert quality_from_format_id("320mp3") == "mp3_320"
    assert quality_from_format_id("128mp3") == "mp3_128"
    assert quality_from_format_id("96aac") == "aac"
    assert quality_from_format_id("48aac") == "aac"
    assert quality_from_format_id(None, "m4a") == "aac"
    assert quality_from_format_id(None, "mp3") == "mp3_320"
    assert quality_from_format_id(None) == "mp3_128"


def test_dedupe_key_prefers_songmid_then_id_then_url() -> None:
    """同一首歌重复入队要命中同一个 key，避免排队里出现两份"""
    key = MusicManager._dedupe_key

    assert key("qq", {"songmid": "abc", "id": "other"}) == "qq:abc"
    assert key("qq", {"id": "abc"}) == "qq:abc"
    assert key("qq", {"url": "https://y.qq.com/n/ryqq/songDetail/abc"}) == (
        "qq:https://y.qq.com/n/ryqq/songDetail/abc"
    )
    assert key("soda", {"songmid": "abc"}) == "soda:abc"


def test_strip_jsonp_accepts_callback_and_plain_json() -> None:
    """播放列表接口可能返回 JSONP 包装"""
    assert _strip_jsonp('MusicJsonCallback({"code": 0});') == {"code": 0}
    assert _strip_jsonp('{"code": 0}') == {"code": 0}


def test_qq_provider_exposes_platform_name() -> None:
    """任务落盘用的平台标识必须与前端一致"""
    assert QQMusicProvider.name == "qq"


@pytest.mark.asyncio
async def test_qq_login_state_accepts_wechat_cookies(monkeypatch) -> None:
    """微信扫码登录只有 wxuin；不能因为缺少 QQ 号 uin 就判成未登录"""
    async def fake_values(names, domain_suffix=""):
        return {
            "wxuin": "o6_bmjrPTlm6_2sgVt7hMZOPfL2M",
            "qqmusic_key": "k" * 99,
            "fqm_pvqid": "p" * 36,
        }

    monkeypatch.setattr(qq_module, "current_cookie_values", fake_values)
    state = await QQMusicProvider().login_state()

    assert state["logged_in"] is True
    assert state["account"] == "o6***2M"


@pytest.mark.asyncio
async def test_qq_login_state_requires_token(monkeypatch) -> None:
    """只有 uin、没有 qqmusic_key 时仍算未登录"""
    async def fake_values(names, domain_suffix=""):
        return {"uin": "12345678"}

    monkeypatch.setattr(qq_module, "current_cookie_values", fake_values)

    assert (await QQMusicProvider().login_state())["logged_in"] is False


@pytest.mark.asyncio
async def test_soda_login_state_uses_active_browser_profile(monkeypatch) -> None:
    """汽水登录态不能被抖音视频采集 profile 里的登录冒充"""
    seen = {}

    async def fake_values(names, domain_suffix="", *, active_browser_only=False):
        seen["active_browser_only"] = active_browser_only
        return {}

    monkeypatch.setattr(cookies_module, "current_cookie_values", fake_values)
    monkeypatch.setattr(
        qishui_module, "current_cookie_values", fake_values, raising=False
    )

    state = await QishuiProvider().login_state()

    assert state["logged_in"] is False
    assert seen["active_browser_only"] is True


@pytest.mark.asyncio
async def test_live_cookies_override_disk(monkeypatch) -> None:
    """浏览器运行时会锁住磁盘库，内存 cookie 要能补上并覆盖同名项"""
    monkeypatch.setattr(
        cookies_module,
        "cookie_values",
        lambda names, domain_suffix="", profiles=None: {"uin": "disk", "fqm_pvqid": "disk"},
    )

    async def fake_live():
        return [
            {"name": "uin", "value": "live", "domain": ".qq.com"},
            {"name": "other", "value": "ignored", "domain": ".qq.com"},
        ]

    monkeypatch.setattr(cookies_module, "_live_cookie_records", fake_live)
    values = await current_cookie_values(("uin", "fqm_pvqid"), "qq.com")

    assert values == {"uin": "live", "fqm_pvqid": "disk"}


def test_record_cookie_keeps_flags_for_cookiefile() -> None:
    """内存 cookie 转成 cookiejar 时不能丢掉域名与过期时间"""
    cookie = _record_cookie(
        {
            "name": "qqmusic_key",
            "value": "secret",
            "domain": ".qq.com",
            "path": "/",
            "secure": True,
            "httpOnly": True,
            "expires": 1893456000,
        }
    )

    assert cookie is not None
    assert cookie.domain_initial_dot is True
    assert cookie.secure is True
    assert cookie.expires == 1893456000
    assert cookie.discard is False
