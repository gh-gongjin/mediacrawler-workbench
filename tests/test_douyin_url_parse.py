# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音详情输入的解析回归测试。

分享按钮复制出来的是整段文案（"7.43 复制打开抖音，看看… https://v.douyin.com/xxx/
复制此链接…"），短链解析必须拿到干净的链接而不是整段文字。这里只测纯函数，
不发网络请求。
"""

from __future__ import annotations

from media_platform.douyin.help import extract_douyin_url, parse_video_info_from_url

SHARE_TEXT = (
    "7.43 复制打开抖音，看看【示例作者的作品】这也太好看了 "
    "https://v.douyin.com/essFw7iYoKY/ 复制此链接，打开Dou音搜索，直接观看视频！"
)


def test_extract_short_link_from_share_text():
    assert extract_douyin_url(SHARE_TEXT) == "https://v.douyin.com/essFw7iYoKY/"


def test_share_text_returns_clean_short_url():
    info = parse_video_info_from_url(SHARE_TEXT)
    assert info.url_type == "short"
    assert info.url == "https://v.douyin.com/essFw7iYoKY/"


def test_short_link_without_scheme():
    assert extract_douyin_url("看看 v.douyin.com/abc123/ 复制") == "https://v.douyin.com/abc123/"


def test_share_text_with_normal_video_url():
    info = parse_video_info_from_url(
        "https://www.douyin.com/video/7525082444551310602，复制此链接"
    )
    assert info.url_type == "normal"
    assert info.aweme_id == "7525082444551310602"


def test_share_text_with_modal_id():
    info = parse_video_info_from_url(
        "看看 https://www.douyin.com/user/MS4wLjABAAAA123?modal_id=7525082444551310602 复制"
    )
    assert info.url_type == "modal"
    assert info.aweme_id == "7525082444551310602"


def test_pure_id_is_still_normal():
    info = parse_video_info_from_url("7525082444551310602")
    assert info.url_type == "normal"
    assert info.aweme_id == "7525082444551310602"


def test_image_note_share_url_is_a_content_link():
    """图文分享链接（/share/note/）以前会被当成无法解析的链接直接丢掉。"""
    info = parse_video_info_from_url(
        "https://www.iesdouyin.com/share/note/7700606890900242011/?from_ssr=1&region=CN"
    )
    assert info.url_type == "normal"
    assert info.aweme_id == "7700606890900242011"


def test_image_note_page_url_and_slides_url():
    for url, aweme_id in (
        ("https://www.douyin.com/note/7700606890900242011", "7700606890900242011"),
        ("https://www.douyin.com/slides/7700606890900242011", "7700606890900242011"),
    ):
        info = parse_video_info_from_url(url)
        assert info.url_type == "normal"
        assert info.aweme_id == aweme_id


def test_video_url_with_modal_id_keeps_modal_precedence():
    info = parse_video_info_from_url(
        "https://www.douyin.com/video/7525082444551310602?modal_id=7525082444551310602"
    )
    assert info.url_type == "modal"
    assert info.aweme_id == "7525082444551310602"
