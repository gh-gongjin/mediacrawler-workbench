# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Facebook 输入解析：主页、作品地址与 Cookie。

Facebook 的地址分两类：主页（``/NASA``）与作品（``/NASA/posts/123``、
``/watch/?v=123``、``/permalink.php?story_fbid=...``）。主页可以只写名字，
作品必须给链接——作品 ID 脱离上下文没有稳定的地址。
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

FACEBOOK_HOSTS = ("facebook.com", "fb.com", "fb.watch")

# 主页名：字母数字、点、下划线、连字符
PAGE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._\-]{1,80}$")
# 数字主页 ID（profile.php?id=...）
PAGE_ID_PATTERN = re.compile(r"^\d{1,25}$")

# 主页地址里不能出现的保留路径
RESERVED_SEGMENTS = {
    "login",
    "logout",
    "signup",
    "share",
    "help",
    "settings",
    "notifications",
    "messages",
    "watch",
    "search",
    "marketplace",
    "groups",
    "events",
    "friends",
    "home",
    "feed",
    "pages",
    "gaming",
    "video",
    "videos",
    "reel",
    "reels",
    "photo",
    "photos",
    "permalink.php",
    "profile.php",
    "story.php",
    "policies",
    "privacy",
    "terms",
    "ads",
    "jobs",
    "about",
    "contact",
    "legal",
    "safety",
    "directory",
    "business",
    "meta",
}

# 作品地址里的路径段
POST_PATH_MARKERS = (
    "posts",
    "permalink.php",
    "videos",
    "video",
    "reel",
    "reels",
    "photo",
    "photos",
    "watch",
    "story.php",
)


class FacebookInputError(ValueError):
    """无法识别的 Facebook 账号或作品"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def _split_url(text: str):
    """能当链接解析时返回 (host, path, query)，否则返回 None。"""
    lowered = text.lower()
    if not (text.startswith("http") or any(host in lowered for host in FACEBOOK_HOSTS)):
        return None
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    if host.startswith("mbasic."):
        host = host[7:]
    return host, parts.path, parts.query


def _is_facebook_host(host: str) -> bool:
    return any(host == item or host.endswith(f".{item}") for item in FACEBOOK_HOSTS)


def normalize_page(value: str) -> str:
    """接受名字、``@名字`` 与主页地址，返回主页标识（名字或数字 ID）。"""
    text = (value or "").strip()
    if not text:
        raise FacebookInputError("账号不能为空")

    split = _split_url(text)
    if split is not None:
        host, path, query = split
        if not _is_facebook_host(host):
            raise FacebookInputError(f"链接不是 Facebook 的地址: {value}")
        segments = [segment for segment in path.split("/") if segment]
        if not segments:
            raise FacebookInputError(f"无法从链接里识别账号: {value}")
        first = segments[0]
        if first.lower() == "profile.php":
            page_id = (parse_qs(query).get("id") or [""])[0]
            if not PAGE_ID_PATTERN.match(page_id):
                raise FacebookInputError(f"无法从链接里识别账号: {value}")
            return page_id
        if first.lower() in RESERVED_SEGMENTS:
            raise FacebookInputError(f"链接不是账号主页: {value}")
        return first

    text = text.lstrip("@").strip("/")
    if PAGE_ID_PATTERN.match(text):
        return text
    if not PAGE_NAME_PATTERN.match(text):
        raise FacebookInputError(f"无法识别的 Facebook 账号: {value}")
    if text.lower() in RESERVED_SEGMENTS:
        raise FacebookInputError(f"无法识别的 Facebook 账号: {value}")
    return text


def normalize_post_url(value: str) -> str:
    """接受作品链接，返回可直接打开的地址。"""
    text = (value or "").strip()
    if not text:
        raise FacebookInputError("作品地址不能为空")

    split = _split_url(text)
    if split is None:
        raise FacebookInputError(
            "Facebook 的作品需要完整链接（单独的数字 ID 定位不到作品）"
        )
    host, path, query = split
    if not _is_facebook_host(host):
        raise FacebookInputError(f"链接不是 Facebook 的地址: {value}")

    segments = [segment for segment in path.split("/") if segment]
    lowered = [segment.lower() for segment in segments]
    is_post = any(marker in lowered for marker in POST_PATH_MARKERS)
    if not is_post:
        raise FacebookInputError(f"链接不是作品地址: {value}")

    # fb.watch 之类的短链原样交给浏览器跳转
    if host == "fb.watch":
        return f"https://{host}/{path.lstrip('/')}"

    normalized_host = "www.facebook.com" if host.endswith("facebook.com") else host
    clean_path = path.strip("/")
    return f"https://{normalized_host}/{clean_path}" + (f"?{query}" if query else "")


def extract_post_id(url: str) -> str:
    """从作品地址里取出作品 ID；取不到时用地址哈希兜底。"""
    text = (url or "").strip()
    if not text:
        return ""
    split = _split_url(text)
    if split is None:
        return text
    _host, path, query = split
    params = parse_qs(query)
    for key in ("v", "fbid", "story_fbid", "id"):
        values = params.get(key) or []
        if values and values[0]:
            return values[0]
    segments = [segment for segment in path.split("/") if segment]
    for segment in reversed(segments):
        if re.fullmatch(r"\d{5,25}", segment) or re.fullmatch(r"pfbid[0-9A-Za-z]+", segment):
            return segment
    return ""


def build_page_url(page: str) -> str:
    """主页地址。"""
    key = (page or "").strip()
    if not key:
        return ""
    if PAGE_ID_PATTERN.match(key):
        return f"https://www.facebook.com/profile.php?id={key}"
    return f"https://www.facebook.com/{key}"


def build_posts_url(page: str) -> str:
    """主页里的「动态」页地址。"""
    key = (page or "").strip()
    if not key:
        return ""
    if PAGE_ID_PATTERN.match(key):
        return f"https://www.facebook.com/profile.php?id={key}&sk=posts"
    return f"https://www.facebook.com/{key}/posts"


def build_search_url(keyword: str) -> str:
    """站内搜索「帖子」的地址。"""
    from urllib.parse import quote

    return f"https://www.facebook.com/search/posts/?q={quote(keyword or '')}"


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


def cookies_to_storage_state(cookies: Dict[str, str]) -> Dict[str, List[Dict[str, object]]]:
    """转成 Playwright 的 storage_state，统一挂在 facebook.com 下。"""
    items: List[Dict[str, object]] = []
    for name, value in cookies.items():
        if not name or not value:
            continue
        items.append(
            {
                "name": name,
                "value": value,
                "domain": ".facebook.com",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        )
    return {"cookies": items, "origins": []}


def has_login_cookie(cookies: Dict[str, str]) -> bool:
    """登录后才会出现的 Cookie：``c_user`` 是账号 ID，``xs`` 是会话凭据。"""
    return bool(cookies.get("c_user")) and bool(cookies.get("xs"))


def parse_creator_input(value: str) -> Tuple[str, str]:
    """创作者输入只支持主页；保留 ``("page", 名字)`` 形状方便扩展。"""
    return "page", normalize_page(value)
