# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Dev.to 输入解析：用户名、文章地址、标签与正文清洗。"""

from __future__ import annotations

import html
import re
from typing import List, Tuple
from urllib.parse import urlsplit

# Dev.to 用户名：字母、数字、下划线、连字符
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,38}$")
# 文章的数字 ID
ARTICLE_ID_PATTERN = re.compile(r"^[0-9]{1,12}$")
# 标签：字母数字与少量符号
TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+#._-]{0,49}$")

DEVTO_HOSTS = {"dev.to"}

# 评论里的图片标签：正文只剩图片时，要留下 alt 文字
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_ALT_ATTR = re.compile(r"""alt\s*=\s*["']([^"']*)["']""", re.IGNORECASE)


class DevToInputError(ValueError):
    """无法识别的 Dev.to 账号、文章或标签"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def parse_username(value: str) -> str:
    """接受用户名、@用户名、主页地址，返回用户名。

    主页地址形如 https://dev.to/ben
    """
    text = (value or "").strip()
    if not text:
        raise DevToInputError("空的账号输入")
    if text.startswith("@"):
        text = text[1:]

    if "/" not in text and "." not in text:
        # 裸用户名
        candidate = text
    else:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        host = (parts.hostname or "").lower()
        segments = [segment for segment in parts.path.split("/") if segment]
        if not host:
            raise DevToInputError(f"无法识别的账号地址: {value}")
        if host not in DEVTO_HOSTS:
            raise DevToInputError(f"无法识别的账号地址: {value}")
        if not segments:
            raise DevToInputError(f"地址不是账号主页: {value}")
        candidate = segments[0]

    candidate = candidate.strip("/")
    if not USERNAME_PATTERN.match(candidate):
        raise DevToInputError(f"无法识别的账号: {value}")
    return candidate.lower()


def parse_article_input(value: str) -> Tuple[str, str]:
    """接受文章数字 ID 或文章地址，返回 ("id"|"url", 值)。

    文章地址里的短码不是接口用的数字 ID，要靠页面上的 data-article-id 换，
    所以这里只负责判断输入形态，换算交给客户端。
    """
    text = (value or "").strip()
    if not text:
        raise DevToInputError("空的文章输入")
    if ARTICLE_ID_PATTERN.match(text):
        return "id", text

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = (parts.hostname or "").lower()
    if host not in DEVTO_HOSTS:
        raise DevToInputError(f"无法识别的文章地址: {value}")
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) < 2:
        raise DevToInputError(f"地址不是文章页: {value}")
    return "url", text


def parse_tag(value: str) -> str:
    """把关键词规整成 Dev.to 标签名。

    Dev.to 的公开接口只按标签检索，所以关键词被当成标签处理：
    去掉前缀 #，空格换成连字符。
    """
    text = (value or "").strip().lstrip("#").strip()
    if not text:
        raise DevToInputError("空的标签输入")
    text = text.replace(" ", "-")
    if not TAG_PATTERN.match(text):
        raise DevToInputError(f"无法识别的标签: {value}")
    return text.lower()


def build_profile_url(username: str) -> str:
    """拼账号主页地址。"""
    return f"https://dev.to/{username}"


def _image_text(tag: str) -> str:
    """图片标签换成可读文字：优先 alt，没有就留一个占位。"""
    match = _ALT_ATTR.search(tag)
    alt = match.group(1).strip() if match else ""
    return alt if alt else "[图片]"


def strip_html(value: str) -> str:
    """把评论的 HTML 正文压成纯文本。

    Dev.to 的评论里常见"只有一张图"的写法，剥掉标签后就什么都不剩，
    所以先把图片标签换成它的 alt 文字（没有 alt 就留一个占位）。
    """
    text = value or ""
    text = _IMG_TAG.sub(lambda match: _image_text(match.group(0)), text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def markdown_to_text(value: str) -> str:
    """把文章 Markdown 正文压成纯文本。"""
    text = value or ""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"~~~.*?~~~", " ", text, flags=re.DOTALL)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s{0,3}>\s?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s{0,3}[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`~]+", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def iso_to_timestamp(value) -> int:
    """把接口返回的 ISO 时间串转成秒级时间戳。"""
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        from datetime import datetime

        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except Exception:  # noqa: BLE001
        return 0
