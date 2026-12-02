# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""浏览器嗅探不许把页面自己的地址当成可下载媒体。

现场：短剧播放页 ``/pc/pages/player/player?rid=...`` 解析"成功"，结果里却只有
一条 ``player · MP4``，地址是 ``https://<host>/pc/pages/player/`` —— 页面所在
目录，点下载拿回的是一份 HTML。

链路：uni-app 的 ``<video>`` 在没拿到播放地址时 src 为空或 ``.``，浏览器把
``el.src`` 解析成文档 URL / 父目录；capture 里
``map(el => el.currentSrc || el.src)`` 把它当成真实 src 交回后端，而
``_classify_response`` 对「无扩展名 + 无 content-type + resource_type=media」
一律放行（这条兜底本来是给无扩展名直链用的），于是 HTML 页面被标成 MP4。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from api.services import link_download as ld

HOST = "https://xn---119194887-wj2q194rql3bfw9g.hgdjh58.com"
PAGE = f"{HOST}/pc/pages/player/player?rid=1964&bookId=14&episodeId=1183"

SOURCE_PATH = (
    Path(__file__).resolve().parents[1] / "server" / "api" / "services" / "link_download.py"
)
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "candidate",
    [
        f"{HOST}/pc/pages/player/",
        f"{HOST}/pc/pages/player",
        f"{HOST}/pc/pages/player/player",
        f"{HOST}/pc/pages/player/player?rid=1964",
        f"{HOST}/",
        f"{HOST}",
    ],
)
def test_page_and_directory_urls_are_rejected(candidate: str) -> None:
    assert ld._is_page_like_media_url(candidate, PAGE) is True


@pytest.mark.parametrize(
    "candidate",
    [
        "https://cdn.example.com/v/abc123",
        "https://cdn.example.com/v/abc123?token=xyz",
        "https://cdn.example.com/v/movie.mp4",
        "https://cdn.example.com/v/master.m3u8?token=xyz",
        "https://cdn.example.com/v/",  # 目录型 URL 一律不收，哪怕是 CDN
        f"{HOST}/api/v1/video/stream",
        f"{HOST}/uploads/clip.mp4?sign=1",
    ],
)
def test_suspicious_and_real_urls(candidate: str) -> None:
    expected = candidate.endswith("/v/")
    assert ld._is_page_like_media_url(candidate, PAGE) is expected


def test_classify_rejects_directory_without_content_type() -> None:
    """截图那条假 MP4 的判定路径：headers 为空 + resource_type=media。"""
    assert ld._classify_response(f"{HOST}/pc/pages/player/", {}, "media") is None


def test_classify_keeps_extensionless_cdn_stream() -> None:
    """无扩展名直链是刻意保留的能力，不能被这次收紧误杀。"""
    result = ld._classify_response("https://cdn.example.com/v/abc123", {}, "media")
    assert result == {"kind": "direct", "size": None}


def test_classify_keeps_directory_when_server_says_video() -> None:
    """服务端明确给了 video/* 时不看路径形态，CDN 目录式直链照收。"""
    result = ld._classify_response(
        "https://cdn.example.com/v/seg/", {"content-type": "video/mp4"}, "media"
    )
    assert result == {"kind": "direct", "size": None}


def test_classify_still_recognizes_real_formats() -> None:
    assert ld._classify_response("https://cdn.example.com/a.mp4", {}, "media") == {
        "kind": "direct",
        "size": None,
    }
    assert ld._classify_response("https://cdn.example.com/a.m3u8", {}, "media") == {
        "kind": "hls"
    }


def test_display_name_records_how_the_false_positive_was_named() -> None:
    """名字 "player" 就是目录 URL 的最后一段，留作回归说明。"""
    assert ld._display_name(f"{HOST}/pc/pages/player/", "direct") == "player"


def test_empty_sniff_message_describes_empty_player() -> None:
    message = ld._empty_sniff_message({"empty_player": "1"})
    assert "播放器" in message
    assert "没有拿到播放地址" in message
    assert "浏览器" in message
    # 不许猜原因：不能凭空断言是登录 / 会员 / 风控
    assert "需要登录" not in message
    assert "会员" not in message
    assert "安全验证" not in message


def test_empty_sniff_message_keeps_legacy_wording_without_signal() -> None:
    message = ld._empty_sniff_message({})
    assert message == (
        "页面需要登录，或站点暂不支持；浏览器嗅探也没有捕获到可下载的视频。"
        "确认链接可公开访问后重试。"
    )


def test_empty_sniff_message_appends_youku_note_in_both_branches() -> None:
    assert "优酷提示：清晰度接口不可用" in ld._empty_sniff_message(
        {}, "清晰度接口不可用"
    )
    assert "优酷提示：清晰度接口不可用" in ld._empty_sniff_message(
        {"empty_player": "1"}, "清晰度接口不可用"
    )


def test_response_guard_drops_page_directory_without_media_type() -> None:
    assert ld._should_skip_page_like(f"{HOST}/pc/pages/player/", PAGE, {}) is True
    assert ld._should_skip_page_like(PAGE, PAGE, {"content-type": "text/html"}) is True


@pytest.mark.parametrize(
    "content_type",
    ["video/mp4", "audio/mpeg", "application/vnd.apple.mpegurl", "application/dash+xml"],
)
def test_response_guard_keeps_directory_cdn_with_explicit_media_type(
    content_type: str,
) -> None:
    """目录式 CDN 直链不能被这次收紧误杀。"""
    assert (
        ld._should_skip_page_like(
            "https://cdn.example.com/v/seg/", PAGE, {"content-type": content_type}
        )
        is False
    )


def test_source_guards_are_wired_in() -> None:
    """机械守卫：三处改动缺一，假阳性就会回来。"""
    assert "getAttribute('src')" in SOURCE, "<video> 采集必须先检查声明的 src"
    assert "el.currentSrc || el.src" in SOURCE, "真实 src 的回退能力要保留"
    assert SOURCE.count("path.endswith(\"/\")") >= 1, "_classify_response 要拒绝目录型 URL"
    assert SOURCE.count("_is_page_like_media_url(") >= 3, (
        "页面地址过滤要同时接在 on_response 与 <video> src 采集两处"
    )
    assert "_should_skip_page_like(response.url, url, response.headers)" in SOURCE, (
        "on_response 必须走带响应头判断的守卫，别裸调页面 URL 判定"
    )
    assert "if not _is_page_like_media_url(str(src), url)" in SOURCE, (
        "<video> 交回的地址必须逐个过页面 URL 判定"
    )
    assert 'page_meta["empty_player"] = "1"' in SOURCE, (
        "播放器现场标志必须带回 parse，否则文案还是笼统兜底"
    )
    assert "_empty_sniff_message(page_meta, youku_note)" in SOURCE, (
        "parse 的兜底文案必须走统一函数，别在原地拼字符串"
    )
