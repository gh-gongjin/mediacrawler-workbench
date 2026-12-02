# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Mastodon 输入解析：账号、动态地址、标签与正文清洗。

Mastodon 是去中心化的，每个实例都有自己的 API，所以账号与动态都要带实例域名：
``用户名@实例域名`` 或 ``https://实例域名/@用户名``。
"""

from __future__ import annotations

import html
import re
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

# Mastodon 用户名：字母、数字、下划线、连字符
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,30}$")
# 动态 ID 是雪花算法生成的纯数字
STATUS_ID_PATTERN = re.compile(r"^[0-9]{1,30}$")
# 标签：字母数字与少量符号
TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,49}$")
# 实例域名
INSTANCE_PATTERN = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$"
)


class MastodonInputError(ValueError):
    """无法识别的 Mastodon 账号、动态或标签"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def normalize_instance(value: str) -> str:
    """把实例写成纯域名：小写，去掉协议、路径与末尾斜杠。"""
    text = (value or "").strip().lower()
    if not text:
        return ""
    if "://" in text:
        text = urlsplit(text).netloc
    else:
        text = text.split("/")[0]
    text = text.split("@")[-1]
    text = text.split(":")[0]
    return text.strip(".")


def parse_account(value: str) -> Tuple[str, str]:
    """接受账号写法，返回 (用户名, 实例域名)。

    支持 ``user@instance.tld``、``@user@instance.tld``、``user``、
    ``https://instance.tld/@user`` 与 ``https://instance.tld/users/user``。
    没写实例时实例为空，由调用方套默认实例。
    """
    text = (value or "").strip()
    if not text:
        raise MastodonInputError("空的账号输入")
    if text.startswith("@"):
        text = text[1:]

    if "://" in text or "/" in text:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        host = normalize_instance(parts.hostname or "")
        segments = [segment for segment in parts.path.split("/") if segment]
        if not host:
            raise MastodonInputError(f"无法识别的账号地址: {value}")
        if not segments:
            raise MastodonInputError(f"地址不是账号主页: {value}")
        username = segments[0]
        if username.startswith("@"):
            username = username[1:]
        if username == "users" and len(segments) >= 2:
            username = segments[1]
        if not USERNAME_PATTERN.match(username):
            raise MastodonInputError(f"无法识别的账号: {value}")
        return username, host

    if "@" in text:
        username, _, host = text.partition("@")
        username = username.strip()
        host = normalize_instance(host)
        if not USERNAME_PATTERN.match(username):
            raise MastodonInputError(f"无法识别的账号: {value}")
        if host and not INSTANCE_PATTERN.match(host):
            raise MastodonInputError(f"无法识别的实例域名: {value}")
        return username, host

    if not USERNAME_PATTERN.match(text):
        raise MastodonInputError(f"无法识别的账号: {value}")
    return text, ""


def parse_status_input(value: str) -> Tuple[str, str]:
    """接受动态写法，返回 (实例域名, 动态 ID)。

    支持 ``https://instance.tld/@user/123``、``https://instance.tld/users/user/statuses/123``
    与纯数字 ID（数字 ID 会套默认实例）。
    """
    text = (value or "").strip()
    if not text:
        raise MastodonInputError("空的动态输入")
    if STATUS_ID_PATTERN.match(text):
        return "", text

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = normalize_instance(parts.hostname or "")
    if not host:
        raise MastodonInputError(f"无法识别的动态地址: {value}")
    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments:
        raise MastodonInputError(f"地址不是动态页: {value}")

    status_id = ""
    for index, segment in enumerate(segments):
        if STATUS_ID_PATTERN.match(segment):
            status_id = segment
            break
        if segment == "statuses" and index + 1 < len(segments):
            candidate = segments[index + 1]
            if STATUS_ID_PATTERN.match(candidate):
                status_id = candidate
                break
    if not status_id:
        raise MastodonInputError(f"地址里没有动态 ID: {value}")
    return host, status_id


def parse_tag(value: str) -> Tuple[str, str]:
    """把关键词规整成标签，返回 (标签名, 实例域名)。

    公开接口只能按标签浏览，所以关键词被当成标签处理：
    去掉前缀 #，可以带 ``标签@实例域名`` 指定实例。
    """
    text = (value or "").strip().lstrip("#").strip()
    if not text:
        raise MastodonInputError("空的标签输入")
    host = ""
    if "@" in text:
        tag, _, host = text.partition("@")
        host = normalize_instance(host)
        if host and not INSTANCE_PATTERN.match(host):
            raise MastodonInputError(f"无法识别的实例域名: {value}")
    else:
        tag = text
    tag = tag.strip()
    if not TAG_PATTERN.match(tag):
        raise MastodonInputError(f"无法识别的标签: {value}")
    return tag.lower(), host


def build_status_url(instance: str, username: str, status_id: str) -> str:
    """拼动态地址。"""
    host = normalize_instance(instance)
    if not host:
        return ""
    if username:
        return f"https://{host}/@{username}/{status_id}"
    return f"https://{host}/web/statuses/{status_id}"


def strip_html(value: str) -> str:
    """把动态正文的 HTML 压成纯文本。"""
    text = value or ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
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


def extract_status_id(status: Optional[dict]) -> str:
    """从状态对象里取动态 ID。"""
    if not isinstance(status, dict):
        return ""
    return str(status.get("id") or "").strip()
