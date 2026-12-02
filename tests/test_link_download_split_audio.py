# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音「双轨」直链：画面与声音分开下发，下载时要合成一条带音的成片。

现场：v.douyin.com 分享页的播放器会分别拉 ``media-video-hvc1`` 与
``media-audio-und-mp4a`` 两条直链，两者内容类型不同、体积不同。过去列表把
它们当成两个同名「直接文件」，选到视频那条存下来就是 14 分钟全静音。
"""

from __future__ import annotations

from api.schemas.link_download import SniffedMedia
from api.services.link_download import _classify_response, _pair_split_audio_tracks

VIDEO_URL = (
    "https://v26-web.douyinvod.com/af50f4f8/6afb2d71/video/tos/cn/tos-cn-vd-0026/"
    "oAnq2I80AAAuA9hDgIFf9YCDXfXKMRzEAABD4g/media-video-hvc1/?br=1589"
)
AUDIO_URL = (
    "https://v26-web.douyinvod.com/1b7c1f22/6afb2d71/video/tos/cn/tos-cn-vd-0026/"
    "o8Ff9dhDgIFf9Y0AAAuA9hDgycdXfXKMRzEAABD4g/media-audio-und-mp4a/?br=64"
)
STATIC_UI_URL = (
    "https://douyin-pc-web.douyinstatic.com/obj/douyin-pc-web/uuu_265.mp4"
)


def _item(url: str, size: int, item_id: str = "s0") -> SniffedMedia:
    return SniffedMedia(
        id=item_id,
        url=url,
        name=url.rsplit("/", 2)[-2],
        kind="direct",
        label="直接文件",
        format="MP4" if "video" in url else "M4A",
        size=size,
    )


def test_audio_response_is_marked_as_track():
    media = _classify_response(AUDIO_URL, {"content-type": "audio/mp4"}, "media")
    assert media is not None
    assert media["audio"] is True


def test_video_response_is_not_marked_as_audio_track():
    media = _classify_response(VIDEO_URL, {"content-type": "video/mp4"}, "media")
    assert media is not None
    assert not media.get("audio")


def test_pairing_attaches_audio_and_hides_audio_only_option():
    items = [_item(VIDEO_URL, 173_000_000, "s0"), _item(AUDIO_URL, 20_000_000, "s1")]
    found = {
        VIDEO_URL: {"kind": "direct", "size": 173_000_000},
        AUDIO_URL: {"kind": "direct", "size": 20_000_000, "audio": True},
    }

    paired = _pair_split_audio_tracks(items, found)

    assert len(paired) == 1
    assert paired[0].url == VIDEO_URL
    # 音轨地址必须跟着视频项走，下载完才能合流
    assert paired[0].audio_url == AUDIO_URL


def test_partial_audio_segment_uses_full_size_from_content_range():
    # 现场：音轨按 206 分段下发，单段 content-length 只有 1282~39645 字节，
    # 直接套「小于 64KB 当图标丢弃」会把整条音轨判没
    headers = {
        "content-type": "video/mp4",
        "content-length": "1282",
        "content-range": "bytes 0-1281/912409",
    }

    media = _classify_response(AUDIO_URL, headers, "media")

    assert media is not None
    assert media["kind"] == "direct"
    assert media["size"] == 912_409


def test_tiny_partial_video_is_still_dropped():
    headers = {
        "content-type": "video/mp4",
        "content-length": "1282",
        "content-range": "bytes 0-1281/1282",
    }

    assert _classify_response(VIDEO_URL, headers, "media") is None


def test_douyin_static_ui_video_is_not_listed():
    # 分享页首屏会拉 douyinstatic 上的 ui 演示视频，它和作品同属 douyin 域名，
    # 混进列表既会冒出假的「直接文件」，还会把「唯一视频」判定打断
    assert _classify_response(STATIC_UI_URL, {"content-type": "video/mp4"}, "media") is None


def test_pairing_ignores_static_ui_video():
    items = [
        _item(VIDEO_URL, 173_000_000, "s0"),
        _item(STATIC_UI_URL, 199_164, "s1"),
        _item(AUDIO_URL, 20_000_000, "s2"),
    ]
    found = {
        VIDEO_URL: {"kind": "direct", "size": 173_000_000},
        STATIC_UI_URL: {"kind": "direct", "size": 199_164},
        AUDIO_URL: {"kind": "direct", "size": 20_000_000, "audio": True},
    }

    paired = _pair_split_audio_tracks(items, found)

    assert [item.url for item in paired] == [VIDEO_URL, STATIC_UI_URL]
    assert paired[0].audio_url == AUDIO_URL
    assert not paired[1].audio_url


def test_pairing_is_skipped_when_several_videos_cannot_be_matched():
    second_video = VIDEO_URL.replace("oAnq2I80", "oBnq2I80")
    items = [
        _item(VIDEO_URL, 173_000_000, "s0"),
        _item(second_video, 160_000_000, "s1"),
        _item(AUDIO_URL, 20_000_000, "s2"),
    ]
    found = {
        VIDEO_URL: {"kind": "direct", "size": 173_000_000},
        second_video: {"kind": "direct", "size": 160_000_000},
        AUDIO_URL: {"kind": "direct", "size": 20_000_000, "audio": True},
    }

    paired = _pair_split_audio_tracks(items, found)

    # 对不上号时既不合并、也不吞掉音轨项，让人自己选
    assert [item.url for item in paired] == [VIDEO_URL, second_video, AUDIO_URL]
    assert all(not item.audio_url for item in paired)


def test_pairing_leaves_other_sites_untouched():
    other_video = "https://cdn.example.com/videos/720p.mp4"
    other_audio = "https://cdn.example.com/videos/720p.m4a"
    items = [_item(other_video, 10_000_000, "s0"), _item(other_audio, 900_000, "s1")]
    found = {
        other_video: {"kind": "direct", "size": 10_000_000},
        other_audio: {"kind": "direct", "size": 900_000, "audio": True},
    }

    paired = _pair_split_audio_tracks(items, found)

    assert [item.url for item in paired] == [other_video, other_audio]
    assert all(not item.audio_url for item in paired)


def test_pairing_without_video_keeps_audio_option():
    items = [_item(AUDIO_URL, 20_000_000, "s0")]
    found = {AUDIO_URL: {"kind": "direct", "size": 20_000_000, "audio": True}}

    assert [item.url for item in _pair_split_audio_tracks(items, found)] == [AUDIO_URL]
