# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
# @Name: Programmer Ajiang-Relakkes
# @Time    : 2024/6/10 02:24
# @Desc    : Get a_bogus parameter, for learning and communication only, do not use for commercial purposes, contact author to delete if infringement

import random
import re
from typing import Optional

import execjs
from playwright.async_api import Page

from model.m_douyin import VideoUrlInfo, CreatorUrlInfo
from paths import LIBS_DIR
from tools.crawler_util import extract_url_params_to_dict

douyin_sign_obj = execjs.compile(open(LIBS_DIR / "douyin.js", encoding="utf-8-sig").read())

def get_web_id():
    """
    Generate random webid
    Returns:

    """

    def e(t):
        if t is not None:
            return str(t ^ (int(16 * random.random()) >> (t // 4)))
        else:
            return ''.join(
                [str(int(1e7)), '-', str(int(1e3)), '-', str(int(4e3)), '-', str(int(8e3)), '-', str(int(1e11))]
            )

    web_id = ''.join(
        e(int(x)) if x in '018' else x for x in e(None)
    )
    return web_id.replace('-', '')[:19]



async def get_a_bogus(url: str, params: str, post_data: dict, user_agent: str, page: Page = None):
    """
    Get a_bogus parameter, currently does not support POST request type signature
    """
    return get_a_bogus_from_js(url, params, user_agent)

def get_a_bogus_from_js(url: str, params: str, user_agent: str):
    """
    Get a_bogus parameter through js
    Args:
        url:
        params:
        user_agent:

    Returns:

    """
    sign_js_name = "sign_datail"
    if "/reply" in url:
        sign_js_name = "sign_reply"
    return douyin_sign_obj.call(sign_js_name, params, user_agent)



async def get_a_bogus_from_playwright(params: str, post_data: dict, user_agent: str, page: Page):
    """
    Get a_bogus parameter through playwright
    playwright version is deprecated
    Returns:

    """
    if not post_data:
        post_data = ""
    a_bogus = await page.evaluate(
        "([params, post_data, ua]) => window.bdms.init._v[2].p[42].apply(null, [0, 1, 8, params, post_data, ua])",
        [params, post_data, user_agent])

    return a_bogus


_DOUYIN_LINK_PATTERN = re.compile(
    r"(?:https?://)?(?:[A-Za-z0-9-]+\.)*(?:douyin\.com|iesdouyin\.com)/"
    r"[^\s\u4e00-\u9fff，,。、；;：！!？\"'“”‘’<>【】()（）\[\]{}]*",
    re.IGNORECASE,
)
_TRAILING_PUNCTUATION = "，,。、；;：:！!？?\"'”’）)]】》」>"


def extract_douyin_url(text: str) -> str:
    """Pull the first Douyin link out of share text and give it an https scheme."""
    match = _DOUYIN_LINK_PATTERN.search(text or "")
    if not match:
        return ""
    url = match.group(0).rstrip(_TRAILING_PUNCTUATION)
    if not re.match(r"https?://", url, re.IGNORECASE):
        url = f"https://{url}"
    return url


def parse_video_info_from_url(url: str) -> VideoUrlInfo:
    """
    Parse video ID from Douyin video URL
    Supports the following formats:
    1. Normal video link: https://www.douyin.com/video/7525082444551310602
    2. Image-note (图文) link: https://www.douyin.com/note/7525082444551310602
       and the share form https://www.iesdouyin.com/share/note/7525082444551310602/
    3. Slide link: https://www.douyin.com/slides/7525082444551310602
    4. Link with modal_id parameter:
       - https://www.douyin.com/user/MS4wLjABAAAATJPY7LAlaa5X-c8uNdWkvz0jUGgpw4eeXIwu_8BhvqE?modal_id=7525082444551310602
       - https://www.douyin.com/root/search/python?modal_id=7471165520058862848
    5. Short link: https://v.douyin.com/iF12345ABC/ (requires client parsing)
    6. Pure ID: 7525082444551310602
    7. Share text wrapping any of the links above

    Args:
        url: Douyin video link, share text or ID
    Returns:
        VideoUrlInfo: Object containing video ID
    """
    raw = (url or "").strip()
    # If it's a pure numeric ID, return directly
    if raw.isdigit():
        return VideoUrlInfo(aweme_id=raw, url_type="normal")

    # Shared text ("7.43 复制打开抖音，看看… https://v.douyin.com/xxx/ 复制此链接")
    # carries copy around the real link; only the link itself is resolvable.
    douyin_url = extract_douyin_url(raw)
    if douyin_url:
        raw = douyin_url

    # Check if it's a short link (v.douyin.com)
    if "v.douyin.com" in raw:
        return VideoUrlInfo(aweme_id="", url_type="short", url=raw)

    # Try to extract modal_id from URL parameters
    params = extract_url_params_to_dict(raw)
    modal_id = params.get("modal_id")
    if modal_id:
        return VideoUrlInfo(aweme_id=modal_id, url_type="modal")

    # Extract ID from a content URL: /video/, /note/ (图文) inside /share/note/,
    # and /slides/. Checked before the short-link heuristic because the shortest
    # full note URLs are under its 50-character cutoff.
    content_pattern = r'/(?:video|note|slides)/(\d+)'
    match = re.search(content_pattern, raw)
    if match:
        return VideoUrlInfo(aweme_id=match.group(1), url_type="normal")

    if raw.startswith("http") and len(raw) < 50 and "video" not in raw:
        return VideoUrlInfo(aweme_id="", url_type="short", url=raw)

    raise ValueError(f"Unable to parse video ID from URL: {url}")


def parse_creator_info_from_url(url: str) -> CreatorUrlInfo:
    """
    Parse creator ID (sec_user_id) from Douyin creator homepage URL
    Supports the following formats:
    1. Creator homepage: https://www.douyin.com/user/MS4wLjABAAAATJPY7LAlaa5X-c8uNdWkvz0jUGgpw4eeXIwu_8BhvqE?from_tab_name=main
    2. Pure ID: MS4wLjABAAAATJPY7LAlaa5X-c8uNdWkvz0jUGgpw4eeXIwu_8BhvqE

    Args:
        url: Douyin creator homepage link or sec_user_id
    Returns:
        CreatorUrlInfo: Object containing creator ID
    """
    # The web sec_user_id always starts with this prefix; nicknames and Douyin IDs
    # must be resolved through user search instead of being treated as an ID.
    if url.startswith("MS4wLjABAAAA"):
        return CreatorUrlInfo(sec_user_id=url)

    if url.startswith("http") or "douyin.com" in url:
        # Extract sec_user_id from creator homepage URL: /user/xxx
        user_pattern = r'/user/([^/?]+)'
        match = re.search(user_pattern, url)
        if match:
            return CreatorUrlInfo(sec_user_id=match.group(1))

    raise ValueError(f"Unable to parse creator ID from URL: {url}")


if __name__ == '__main__':
    # Test video URL parsing
    print("=== Video URL Parsing Test ===")
    test_urls = [
        "https://www.douyin.com/video/7525082444551310602",
        "https://www.douyin.com/user/MS4wLjABAAAATJPY7LAlaa5X-c8uNdWkvz0jUGgpw4eeXIwu_8BhvqE?from_tab_name=main&modal_id=7525082444551310602",
        "https://www.douyin.com/root/search/python?aid=b733a3b0-4662-4639-9a72-c2318fba9f3f&modal_id=7471165520058862848&type=general",
        "7525082444551310602",
    ]
    for url in test_urls:
        try:
            result = parse_video_info_from_url(url)
            print(f"✓ URL: {url[:80]}...")
            print(f"  Result: {result}\n")
        except Exception as e:
            print(f"✗ URL: {url}")
            print(f"  Error: {e}\n")

    # Test creator URL parsing
    print("=== Creator URL Parsing Test ===")
    test_creator_urls = [
        "https://www.douyin.com/user/MS4wLjABAAAATJPY7LAlaa5X-c8uNdWkvz0jUGgpw4eeXIwu_8BhvqE?from_tab_name=main",
        "MS4wLjABAAAATJPY7LAlaa5X-c8uNdWkvz0jUGgpw4eeXIwu_8BhvqE",
    ]
    for url in test_creator_urls:
        try:
            result = parse_creator_info_from_url(url)
            print(f"✓ URL: {url[:80]}...")
            print(f"  Result: {result}\n")
        except Exception as e:
            print(f"✗ URL: {url}")
            print(f"  Error: {e}\n")
