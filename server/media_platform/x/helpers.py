# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""X（Twitter）输入解析：用户名、推文链接与 Cookie。

X 的用户名最长 15 位，作品链接统一是 ``/<用户名>/status/<推文ID>``；
``/i/status/<ID>`` 这类不带用户名的地址也要认。
"""

from __future__ import annotations

import re
from typing import List, Tuple
from urllib.parse import urlsplit

# X 用户名：字母、数字、下划线，最长 15 位
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,15}$")
# 推文 ID 是 19 位左右的纯数字，放宽一点范围
TWEET_ID_PATTERN = re.compile(r"^\d{6,25}$")
# 作品地址里的路径：/<用户名>/status/<ID> 或 /i/status/<ID>
POST_PATH_PATTERN = re.compile(
    r"^/(?:[A-Za-z0-9_]{1,15}|i(?:/web)?)/status(?:es)?/(\d{6,25})", re.IGNORECASE
)
PROFILE_PATH_PATTERN = re.compile(r"^/([A-Za-z0-9_]{1,15})/?$")

# 主页地址里可能出现的保留段，不能当用户名
RESERVED_SEGMENTS = {
    "home",
    "explore",
    "search",
    "notifications",
    "messages",
    "settings",
    "compose",
    "login",
    "logout",
    "signup",
    "i",
    "intent",
    "intents",
    "share",
    "hashtag",
    "tos",
    "privacy",
    "account",
    "about",
    "download",
}

X_HOSTS = ("x.com", "twitter.com")


class XInputError(ValueError):
    """无法识别的 X 用户名或推文地址"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def _split_url(text: str):
    """能当链接解析时返回 path，否则返回 None。"""
    lowered = text.lower()
    if not (text.startswith("http") or any(host in lowered for host in X_HOSTS)):
        return None
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.netloc.lower().removeprefix("www.")
    if not any(host == h or host.endswith(f".{h}") for h in X_HOSTS):
        raise XInputError(f"链接不是 X 的地址: {text}")
    return parts.path


def parse_creator_input(value: str) -> Tuple[str, str]:
    """把创作者输入归一成 ``("username", 名字)`` 或 ``("id", 用户ID)``。

    ``/i/user/<数字ID>`` 与纯数字都当用户 ID；其余按用户名处理。
    """
    text = (value or "").strip()
    if not text:
        raise XInputError("账号不能为空")

    path = _split_url(text)
    if path is not None:
        segments = [segment for segment in path.split("/") if segment]
        if not segments:
            raise XInputError(f"无法从链接里识别账号: {value}")
        if len(segments) >= 3 and segments[0].lower() == "i" and segments[1].lower() == "user":
            if not TWEET_ID_PATTERN.match(segments[2]):
                raise XInputError(f"无法从链接里识别账号: {value}")
            return "id", segments[2]
        if segments[0].lower() in RESERVED_SEGMENTS:
            raise XInputError(f"无法从链接里识别账号: {value}")
        if len(segments) > 1:
            raise XInputError(f"链接不是账号主页: {value}")
        text = segments[0]
    else:
        text = text.lstrip("@").strip("/")

    if TWEET_ID_PATTERN.match(text):
        return "id", text
    if not USERNAME_PATTERN.match(text):
        raise XInputError(f"无法识别的 X 账号: {value}")
    return "username", text


def extract_tweet_id(value: str) -> str:
    """接受推文链接或裸推文 ID，返回推文 ID。"""
    text = (value or "").strip()
    if not text:
        raise XInputError("推文地址不能为空")

    path = _split_url(text)
    if path is not None:
        matched = POST_PATH_PATTERN.match(path)
        if not matched:
            raise XInputError(f"链接不是推文地址: {value}")
        return matched.group(1)

    text = text.strip("/")
    if not TWEET_ID_PATTERN.match(text):
        raise XInputError(f"无法识别的推文: {value}")
    return text


def build_tweet_url(tweet_id: str) -> str:
    """没有用户名时用 X 的通用作品地址。"""
    return f"https://x.com/i/status/{tweet_id}"


def build_profile_url(username: str) -> str:
    return f"https://x.com/{username}"


def parse_cookie_string(value: str) -> dict:
    """把 ``k=v; k2=v2`` 形式的 Cookie 串解析成字典；值里的 '=' 不拆开。"""
    cookies = {}
    for part in str(value or "").split(";"):
        item = part.strip()
        if not item:
            continue
        name, sep, cookie_value = item.partition("=")
        name = name.strip()
        if not sep or not name:
            continue
        cookies[name] = cookie_value.strip()
    return cookies


def cookie_account_label(cookies: dict) -> str:
    """账号池里给这份 Cookie 起个名字：优先用 twid 里的用户 ID。"""
    raw = str(cookies.get("twid") or "")
    if raw:
        # twid 形如 u%3D1234567890 或 u=1234567890
        candidate = raw.replace("%3D", "=").split("=")[-1].strip('"')
        if candidate.isdigit():
            return f"user_{candidate}"
    return "default"
