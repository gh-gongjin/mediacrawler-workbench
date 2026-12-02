# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Instagram 输入解析：账号、作品链接与 Cookie。

账号既可以写用户名，也可以贴主页地址；作品既可以贴 /p/ 与 /reel/ 链接，
也可以直接写 shortcode。
"""

from __future__ import annotations

import re
from typing import List
from urllib.parse import urlsplit

# Instagram 用户名：字母、数字、点、下划线
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9._]{1,30}$")
# shortcode 是 11 位左右的 base64 风格短串
SHORTCODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{5,20}$")
# 作品地址里的路径段：/p/、/reel/、/reels/、/tv/
POST_PATH_PATTERN = re.compile(r"^/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)")

# 主页地址里可能出现的保留段，不能当用户名
RESERVED_SEGMENTS = {
    "p",
    "reel",
    "reels",
    "tv",
    "explore",
    "accounts",
    "direct",
    "stories",
}


class InstagramInputError(ValueError):
    """无法识别的 Instagram 账号或作品"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def normalize_username(value: str) -> str:
    """接受 ``user``、``@user`` 与主页地址，返回纯用户名。"""
    text = (value or "").strip()
    if not text:
        raise InstagramInputError("账号不能为空")

    if "instagram.com" in text or text.startswith("http"):
        parts = urlsplit(text if "://" in text else f"https://{text}")
        segments = [segment for segment in parts.path.split("/") if segment]
        if not segments or segments[0].lower() in RESERVED_SEGMENTS:
            raise InstagramInputError(f"无法从链接里识别账号: {value}")
        text = segments[0]
    else:
        text = text.lstrip("@").strip("/")

    if not USERNAME_PATTERN.match(text):
        raise InstagramInputError(f"无法识别的 Instagram 账号: {value}")
    return text


def extract_shortcode(value: str) -> str:
    """接受作品链接或裸 shortcode，返回 shortcode。"""
    text = (value or "").strip()
    if not text:
        raise InstagramInputError("作品地址不能为空")

    if "instagram.com" in text or text.startswith("http"):
        parts = urlsplit(text if "://" in text else f"https://{text}")
        matched = POST_PATH_PATTERN.match(parts.path)
        if not matched:
            raise InstagramInputError(f"链接不是作品地址: {value}")
        return matched.group(1)

    text = text.strip("/")
    if not SHORTCODE_PATTERN.match(text):
        raise InstagramInputError(f"无法识别的作品: {value}")
    return text


def build_post_url(shortcode: str) -> str:
    return f"https://www.instagram.com/p/{shortcode}/"


def build_profile_url(username: str) -> str:
    return f"https://www.instagram.com/{username}/"


def first_line(text: str) -> str:
    """取第一行非空文本，用来给没有标题的作品起标题。"""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def parse_cookie_string(cookie_str: str):
    """把 ``k=v; k2=v2`` 形式的 Cookie 字符串解析成 requests 的 CookieJar。

    instaloader 认的是登录后的 ``sessionid`` 与 ``ds_user_id``，
    所以这里把 Cookie 挂在 ``.instagram.com`` 域下。
    """
    from requests.cookies import RequestsCookieJar

    jar = RequestsCookieJar()
    for chunk in (cookie_str or "").split(";"):
        if "=" not in chunk:
            continue
        name, value = chunk.split("=", 1)
        name = name.strip()
        if not name:
            continue
        jar.set(name, value.strip(), domain=".instagram.com", path="/")
    return jar
