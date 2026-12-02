# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TikTok 输入解析：用户名、视频链接与 Cookie。

账号可以写名字、``@名字`` 或主页地址；视频可以贴 ``/@user/video/<ID>``
链接或直接写视频 ID。``vm.tiktok.com`` 短链需要先在浏览器里打开再复制
完整地址，这里不做网络跳转。
"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple
from urllib.parse import urlsplit

# TikTok 用户名：字母、数字、点、下划线，最长 24 位
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9._]{1,24}$")
# 视频 ID 是 19 位左右的纯数字，放宽一点范围
VIDEO_ID_PATTERN = re.compile(r"^\d{6,25}$")
# 作品地址里的路径：/@user/video/<ID> 或 /video/<ID>
POST_PATH_PATTERN = re.compile(r"^/(?:@[A-Za-z0-9._]{1,24}/)?video/(\d{6,25})/?$", re.IGNORECASE)

# 主页地址里可能出现的保留段，不能当用户名
RESERVED_SEGMENTS = {
    "video",
    "tag",
    "search",
    "explore",
    "discover",
    "upload",
    "login",
    "signup",
    "share",
    "foryou",
    "following",
    "live",
    "music",
    "about",
    "legal",
    "t",
}

TIKTOK_HOSTS = ("tiktok.com",)


class TikTokInputError(ValueError):
    """无法识别的 TikTok 账号或视频"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def _split_url(text: str):
    """能当链接解析时返回 (host, path)，否则返回 None。"""
    lowered = text.lower()
    if not (text.startswith("http") or any(host in lowered for host in TIKTOK_HOSTS)):
        return None
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.netloc.lower().removeprefix("www.")
    if host in ("vm.tiktok.com", "vt.tiktok.com"):
        raise TikTokInputError(f"短链需要先在浏览器里打开，再复制完整地址: {text}")
    if not any(host == h or host.endswith(f".{h}") for h in TIKTOK_HOSTS):
        raise TikTokInputError(f"链接不是 TikTok 的地址: {text}")
    return host, parts.path


def normalize_username(value: str) -> str:
    """接受 ``user``、``@user`` 与主页地址，返回纯用户名。"""
    text = (value or "").strip()
    if not text:
        raise TikTokInputError("账号不能为空")

    split = _split_url(text)
    if split is not None:
        _host, path = split
        segments = [segment for segment in path.split("/") if segment]
        if not segments:
            raise TikTokInputError(f"无法从链接里识别账号: {value}")
        first = segments[0].lstrip("@")
        if first.lower() in RESERVED_SEGMENTS or len(segments) > 1:
            raise TikTokInputError(f"链接不是账号主页: {value}")
        text = first
    else:
        text = text.lstrip("@").strip("/")

    if not USERNAME_PATTERN.match(text):
        raise TikTokInputError(f"无法识别的 TikTok 账号: {value}")
    return text


def extract_video_id(value: str) -> str:
    """接受视频链接或裸视频 ID，返回视频 ID。"""
    text = (value or "").strip()
    if not text:
        raise TikTokInputError("视频地址不能为空")

    split = _split_url(text)
    if split is not None:
        _host, path = split
        matched = POST_PATH_PATTERN.match(path)
        if not matched:
            raise TikTokInputError(f"链接不是视频地址: {value}")
        return matched.group(1)

    text = text.strip("/")
    if not VIDEO_ID_PATTERN.match(text):
        raise TikTokInputError(f"无法识别的视频: {value}")
    return text


def build_video_url(username: str, video_id: str) -> str:
    handle = (username or "").strip().lstrip("@")
    if handle:
        return f"https://www.tiktok.com/@{handle}/video/{video_id}"
    return f"https://www.tiktok.com/video/{video_id}"


def build_profile_url(username: str) -> str:
    return f"https://www.tiktok.com/@{username}"


def parse_cookie_string(value: str) -> Dict[str, str]:
    """把 ``k=v; k2=v2`` 形式的 Cookie 串解析成字典；值里的 '=' 不拆开。"""
    cookies: Dict[str, str] = {}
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


_COOKIE_NAME_SEPARATORS = set("()<>@,;:\\\"/[]?={} \t")


def _cookie_name_ok(name: str) -> bool:
    return bool(name) and all(
        0x21 <= ord(ch) <= 0x7E and ch not in _COOKIE_NAME_SEPARATORS for ch in name
    )


def cookies_to_playwright(cookies: Dict[str, str]) -> List[Dict[str, object]]:
    """转成 Playwright 的 Cookie 列表，统一挂在 tiktok.com 下。

    Chrome 不允许 ``__Host-`` 前缀的 Cookie 带 domain（它必须 host-only），
    ``__Secure-`` 前缀则必须带 Secure。扫码窗口若走过第三方账号登录，Cookie 罐
    里会顺手留下谷歌账号的这类 Cookie——一条不合法，整批 storage_state 都会被拒，
    TikTok 会话就起不来。
    """
    result: List[Dict[str, object]] = []
    for name, value in cookies.items():
        if not _cookie_name_ok(name) or not value:
            continue
        if any(ord(ch) < 0x20 for ch in value):
            continue
        if name.startswith("__Host-"):
            continue
        item: Dict[str, object] = {
            "name": name,
            "value": value,
            "domain": ".tiktok.com",
            "path": "/",
        }
        if name.startswith("__Secure-"):
            item["secure"] = True
        result.append(item)
    return result


def ms_token_from(cookies: Dict[str, str]) -> str:
    """Cookie 里的 msToken；没有就返回空串。"""
    return str(cookies.get("msToken") or cookies.get("ms_token") or "").strip()


def has_login_cookie(cookies: Dict[str, str]) -> bool:
    """登录后才会出现的 sessionid 系 Cookie。"""
    return any(cookies.get(name) for name in ("sessionid", "sessionid_ss", "sid_tt"))


def parse_creator_input(value: str) -> Tuple[str, str]:
    """创作者输入只支持用户名/主页；保留 ``("username", 名字)`` 形状方便扩展。"""
    return "username", normalize_username(value)
