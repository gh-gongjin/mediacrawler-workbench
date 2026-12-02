# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条输入解析与文本/时间清洗。"""

from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple
from urllib.parse import urlencode, unquote, urlsplit

TOUTIAO_HOSTS = {"www.toutiao.com", "toutiao.com", "m.toutiao.com", "www.m.toutiao.com"}

# 作者 token：与抖音 sec_uid 同构，base64url 字符集
AUTHOR_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_=-]{30,}$")
# 数字用户 ID
NUMERIC_ID_PATTERN = re.compile(r"^[0-9]{5,25}$")
# 图文/视频的作品 ID
GROUP_ID_PATTERN = re.compile(r"^[0-9]{10,25}$")

ARTICLE_PATH = re.compile(r"/article/([0-9]{10,25})")
GROUP_PATH = re.compile(r"/group/([0-9]{10,25})")
VIDEO_PATH = re.compile(r"/video/([0-9]{10,25})")
MICRO_PATH = re.compile(r"/w/([0-9]{10,25})")

AUTHOR_TOKEN_PATH = re.compile(r"/c/user/token/([^/?#]+)")
AUTHOR_ID_PATH = re.compile(r"/c/user/([0-9]{5,25})")

# 分享按钮生成的作品短链，形如 https://m.toutiao.com/is/FjWB6EKSvCc/
# 链接里只有 share code、没有作品 ID，必须先跟随一次 302 才能拿到真实地址。
SHORT_LINK_PATH = re.compile(r"^/is/([A-Za-z0-9_-]+)/?$")

# 头条页面时间固定按北京时间理解，不受运行机器时区影响
BEIJING = timezone(timedelta(hours=8))
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_ALT_ATTR = re.compile(r"""alt\s*=\s*["']([^"']*)["']""", re.IGNORECASE)


class ToutiaoInputError(ValueError):
    """无法识别的头条账号或作品输入"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def _with_scheme(text: str) -> str:
    return text if "://" in text else f"https://{text}"


def extract_author_token(url: str) -> str:
    """从作者主页地址里取出完整 token。

    token 尾部常带 base64 补位的 ``=``，少一个字符接口就会把作品流降级成
    空列表，所以这里取整段路径并做一次 URL 解码。
    """
    match = AUTHOR_TOKEN_PATH.search(url or "")
    return unquote(match.group(1)) if match else ""


def parse_author_input(value: str) -> Tuple[str, str]:
    """接受作者主页地址、裸 token、数字用户 ID，返回 ("token"|"id", 值)。

    主页地址形如 https://www.toutiao.com/c/user/token/MS4wLjABAAAA.../
    数字用户 ID 的页面拉列表时要用 token，换算交给客户端。
    """
    text = (value or "").strip()
    if not text:
        raise ToutiaoInputError("空的账号输入")

    if AUTHOR_TOKEN_PATTERN.match(text):
        return "token", text
    if NUMERIC_ID_PATTERN.match(text):
        return "id", text

    parts = urlsplit(_with_scheme(text))
    host = (parts.hostname or "").lower()
    if host not in TOUTIAO_HOSTS:
        raise ToutiaoInputError(f"无法识别的账号地址: {value}")

    path = parts.path
    token = extract_author_token(path)
    if token:
        return "token", token
    match = AUTHOR_ID_PATH.search(path)
    if match:
        return "id", match.group(1)
    raise ToutiaoInputError(f"地址不是头条作者主页: {value}")


def parse_post_input(value: str) -> Tuple[str, str]:
    """接受作品地址或裸 ID，返回 ("article"|"video"|"micro", 作品 ID)。"""
    text = (value or "").strip()
    if not text:
        raise ToutiaoInputError("空的作品输入")

    if GROUP_ID_PATTERN.match(text):
        return "article", text

    parts = urlsplit(_with_scheme(text))
    host = (parts.hostname or "").lower()
    if host not in TOUTIAO_HOSTS:
        raise ToutiaoInputError(f"无法识别的作品地址: {value}")

    path = parts.path
    for kind, pattern in (
        ("article", ARTICLE_PATH),
        ("video", VIDEO_PATH),
        ("micro", MICRO_PATH),
        ("article", GROUP_PATH),
    ):
        match = pattern.search(path)
        if match:
            return kind, match.group(1)
    raise ToutiaoInputError(f"地址不是头条作品页: {value}")


def is_short_post_link(value: str) -> bool:
    """是否是头条分享短链（``/is/<code>/``）。

    短链里只有 share code，没有作品 ID，需要先请求一次拿 302 的
    ``Location`` 才能解析。真正的解链在 ``ToutiaoClient.resolve_short_url``，
    这里只负责格式判断，保证 "先解析、失败再解链" 的顺序不被打乱。
    """
    text = (value or "").strip()
    if not text:
        return False
    parts = urlsplit(_with_scheme(text))
    host = (parts.hostname or "").lower()
    if host not in TOUTIAO_HOSTS:
        return False
    return bool(SHORT_LINK_PATH.match(parts.path or ""))


def parse_cookie_string(value: str) -> Dict[str, str]:
    """把 Cookie 串解析成字典；值里的 ``=`` 不拆开。"""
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


def build_author_url(token: str) -> str:
    return f"https://www.toutiao.com/c/user/token/{token}/"


def build_author_url_by_id(user_id: str) -> str:
    return f"https://www.toutiao.com/c/user/{user_id}/"


def build_post_url(kind: str, post_id: str) -> str:
    if kind == "video":
        return f"https://www.toutiao.com/video/{post_id}/"
    if kind == "micro":
        return f"https://m.toutiao.com/w/{post_id}/"
    return f"https://www.toutiao.com/article/{post_id}/"


def build_search_url(keyword: str, tab: str = "information", page_num: int = 0) -> str:
    """搜索结果页地址。

    参数名与取值来自 2026-10-30 的真实跳转（见 docs/头条采集二期方案.md 4.1）：
    ``dvpf=pc`` 表示 PC 端，``pd`` 是页签，``page_num`` 从 0 开始翻页。
    """
    query = urlencode(
        {
            "dvpf": "pc",
            "keyword": (keyword or "").strip(),
            "pd": tab or "information",
            "source": "search_subtab_switch",
            "action_type": "search_subtab_switch",
            "page_num": max(0, int(page_num or 0)),
            "search_id": "",
            "from": "search_tab",
            "cur_tab_title": "search_tab",
        }
    )
    return f"https://so.toutiao.com/search/?{query}"


def parse_beijing_time(value: str) -> int:
    """把页面上 ``2026-10-30 10:12`` 这类文本转成秒级时间戳。"""
    text = (value or "").strip()
    match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2})", text)
    if not match:
        return 0
    year, month, day, hour, minute = (int(part) for part in match.groups())
    try:
        return int(datetime(year, month, day, hour, minute, tzinfo=BEIJING).timestamp())
    except ValueError:
        return 0


def clean_text(value: str) -> str:
    """压缩多余空行与行尾空格。"""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def strip_html(value: str) -> str:
    """把正文 HTML 压成纯文本，保留图片 alt 作为占位。"""

    def image_text(tag: str) -> str:
        match = _ALT_ATTR.search(tag)
        alt = match.group(1).strip() if match else ""
        return alt or "[图片]"

    text = value or ""
    text = _IMG_TAG.sub(lambda match: image_text(match.group(0)), text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return clean_text(html.unescape(text))


def to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
