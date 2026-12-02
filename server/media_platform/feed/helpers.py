# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""RSS 采集器的输入解析与文本清洗。"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import List
from urllib.parse import urlsplit, urlunsplit

# 只放行 http/https，避免把本地文件当成订阅源
_ALLOWED_SCHEMES = ("http", "https")

_SCRIPT_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_RE = re.compile(r"</(p|div|li|tr|h[1-6]|blockquote)>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\u00a0]+")
# RSS 的 author 常写成 "someone@example.com (Real Name)"
_AUTHOR_MAIL_RE = re.compile(r"^[^<(]*\(([^)]+)\)\s*$")


class FeedInputError(ValueError):
    """无法识别的订阅源地址"""


def split_inputs(value: str) -> List[str]:
    """按换行与逗号拆分订阅源地址。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def normalize_feed_url(value: str) -> str:
    """把订阅源地址规整成绝对地址。"""
    text = (value or "").strip().strip("<>").strip().strip("'\"")
    if not text:
        raise FeedInputError("空的订阅源地址")
    if "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise FeedInputError(f"只支持 http/https 订阅源: {value}")
    if not parts.hostname:
        raise FeedInputError(f"无法识别的订阅源地址: {value}")
    return urlunsplit((scheme, _lower_host(parts.netloc), parts.path or "/", parts.query, ""))


def _lower_host(netloc: str) -> str:
    """主机名不区分大小写，但用户信息与端口要原样保留。"""
    userinfo, sep, hostport = netloc.rpartition("@")
    host, colon, port = hostport.rpartition(":")
    if colon and port.isdigit():
        hostport = f"{host.lower()}:{port}"
    else:
        hostport = hostport.lower()
    return f"{userinfo}{sep}{hostport}" if sep else hostport


def strip_html(value: str) -> str:
    """把订阅源正文里的 HTML 压成纯文本。"""
    text = value or ""
    text = _SCRIPT_RE.sub(" ", text)
    text = _BR_RE.sub("\n", text)
    text = _BLOCK_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _WS_RE.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def first_line(value: str, limit: int = 200) -> str:
    """取正文第一行当标题用。"""
    text = (value or "").strip()
    if not text:
        return ""
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return text[:limit]


def parse_datetime(value) -> int:
    """把订阅源里的时间串转成秒级时间戳。

    RSS 的 pubDate 是 RFC 822（``Mon, 02 Jan 2006 15:04:05 -0700``），
    Atom 的 published/updated 是 ISO 8601，两种都要认。
    """
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return int(parsed.timestamp())
    except (OverflowError, OSError, ValueError):
        return 0


def clean_author(value: str) -> str:
    """把 RSS 里带邮箱的作者写法收拾成纯名字。"""
    text = (value or "").strip()
    if not text:
        return ""
    matched = _AUTHOR_MAIL_RE.match(text)
    if matched:
        return matched.group(1).strip()
    if "@" in text and " " not in text:
        return ""
    return text
