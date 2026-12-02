# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Bluesky 输入解析：账号 handle/DID、帖子地址、关键词拆分。"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

# Bluesky 的 handle 是域名形态，例如 bsky.app、alice.bsky.social
HANDLE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z0-9][A-Za-z0-9.-]*$")
# DID 是仓库标识，例如 did:plc:xxx
DID_PATTERN = re.compile(r"^did:[a-z]+:[A-Za-z0-9._:%-]+$")
# 记录键（帖子/评论的唯一短码）
RKEY_PATTERN = re.compile(r"^[A-Za-z0-9._:~-]{1,128}$")

BSKY_HOSTS = {"bsky.app", "bsky.social"}


class BlueskyInputError(ValueError):
    """无法识别的 Bluesky 账号或帖子输入"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def parse_account(value: str) -> str:
    """接受 handle、@handle、DID、主页地址，返回账号标识。

    主页地址形如 https://bsky.app/profile/alice.bsky.social
    """
    text = (value or "").strip()
    if not text:
        raise BlueskyInputError("空的账号输入")

    if DID_PATTERN.match(text):
        return text

    if text.startswith("@"):
        text = text[1:]

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = (parts.hostname or "").lower()
    segments = [segment for segment in parts.path.split("/") if segment]
    if host:
        if host not in BSKY_HOSTS and not host.endswith(".bsky.social"):
            raise BlueskyInputError(f"无法识别的账号地址: {value}")
        if segments and segments[0] == "profile" and len(segments) > 1:
            candidate = segments[1]
        elif segments:
            raise BlueskyInputError(f"地址不是账号主页: {value}")
        else:
            candidate = text
    else:
        candidate = text

    candidate = candidate.strip("/")
    if DID_PATTERN.match(candidate):
        return candidate
    if HANDLE_PATTERN.match(candidate):
        return candidate
    raise BlueskyInputError(f"无法识别的账号: {value}")


def parse_post_input(value: str) -> Tuple[str, str]:
    """接受帖子主页地址或 at:// 记录 URI，返回 (handle, 记录键)。

    at:// URI 自带 DID，取 DID 作为账号；主页地址只给 handle。
    """
    text = (value or "").strip()
    if not text:
        raise BlueskyInputError("空的帖子输入")

    if text.startswith("at://"):
        did, rkey = parse_at_uri(text)
        return did, rkey

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = (parts.hostname or "").lower()
    segments = [segment for segment in parts.path.split("/") if segment]
    if not host:
        raise BlueskyInputError(f"无法识别的帖子地址: {value}")
    if host not in BSKY_HOSTS and not host.endswith(".bsky.social"):
        raise BlueskyInputError(f"无法识别的帖子地址: {value}")
    if len(segments) >= 4 and segments[0] == "profile" and segments[2] == "post":
        handle = segments[1]
        rkey = segments[3]
    else:
        raise BlueskyInputError(f"地址不是帖子页: {value}")

    if not HANDLE_PATTERN.match(handle):
        raise BlueskyInputError(f"无法识别的帖子地址: {value}")
    if not RKEY_PATTERN.match(rkey):
        raise BlueskyInputError(f"无法识别的帖子地址: {value}")
    return handle, rkey


def parse_at_uri(uri: str) -> Tuple[str, str]:
    """拆 at://did/app.bsky.feed.post/rkey，返回 (DID, 记录键)。"""
    text = (uri or "").strip()
    if not text.startswith("at://"):
        raise BlueskyInputError(f"不是 at:// 记录地址: {uri}")
    rest = text[5:]
    segments = [segment for segment in rest.split("/") if segment]
    if len(segments) < 3:
        raise BlueskyInputError(f"不是 at:// 记录地址: {uri}")
    did = segments[0]
    rkey = segments[-1]
    if not DID_PATTERN.match(did):
        raise BlueskyInputError(f"不是 at:// 记录地址: {uri}")
    if not RKEY_PATTERN.match(rkey):
        raise BlueskyInputError(f"不是 at:// 记录地址: {uri}")
    return did, rkey


def build_post_url(handle: str, rkey: str) -> str:
    """拼帖子主页地址。"""
    return f"https://bsky.app/profile/{handle}/post/{rkey}"


def build_profile_url(handle: str) -> str:
    """拼账号主页地址。"""
    return f"https://bsky.app/profile/{handle}"


def normalize_handle(value: str) -> Optional[str]:
    """从接口返回的作者对象里取 handle，取不到返回 None。"""
    text = (value or "").strip()
    if not text:
        return None
    return text.lstrip("@")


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
