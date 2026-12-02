# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Reddit 输入解析：帖子 ID、版块、用户、关键词拆分。"""

from __future__ import annotations

import re
from typing import List, Tuple
from urllib.parse import urlsplit

# Reddit 帖子 ID 是 base36 短码，例如 1xij6fl
POST_ID_PATTERN = re.compile(r"^[a-z0-9]{4,10}$")
SUBREDDIT_PATTERN = re.compile(r"^[A-Za-z0-9_]{2,21}$")
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,20}$")


class RedditInputError(ValueError):
    """无法识别的 Reddit 帖子/版块/用户输入"""


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def parse_post_id(value: str) -> str:
    """接受帖子 ID、完整地址、permalink，返回 base36 帖子 ID。"""
    text = (value or "").strip()
    if not text:
        raise RedditInputError("空的帖子输入")
    if POST_ID_PATTERN.match(text):
        return text

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.hostname or ""
    if not host.endswith("reddit.com") and host != "redd.it":
        raise RedditInputError(f"无法识别的帖子地址: {value}")

    segments = [segment for segment in parts.path.split("/") if segment]
    if host == "redd.it":
        candidate = segments[0] if segments else ""
        if POST_ID_PATTERN.match(candidate):
            return candidate
        raise RedditInputError(f"无法识别的帖子地址: {value}")

    if "comments" in segments:
        index = segments.index("comments")
        candidate = segments[index + 1] if index + 1 < len(segments) else ""
        if POST_ID_PATTERN.match(candidate):
            return candidate
    raise RedditInputError(f"无法识别的帖子地址: {value}")


def parse_subreddit_name(value: str) -> str:
    """接受 r/版块、版块名、版块主页地址，返回版块名。"""
    text = (value or "").strip()
    if not text:
        raise RedditInputError("空的版块输入")

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.hostname or ""
    if host.endswith("reddit.com"):
        segments = [segment for segment in parts.path.split("/") if segment]
        if segments and segments[0] in {"user", "u"}:
            raise RedditInputError(f"地址不是版块主页: {value}")
        if segments and segments[0] == "r":
            candidate = segments[1] if len(segments) > 1 else ""
        else:
            candidate = segments[0] if segments else ""
    else:
        candidate = text.lstrip("/")

    candidate = candidate.removeprefix("r/").strip("/")
    if not SUBREDDIT_PATTERN.match(candidate):
        raise RedditInputError(f"无法识别的版块: {value}")
    return candidate


def parse_username(value: str) -> str:
    """接受 u/用户名、用户名、用户主页地址，返回用户名。"""
    text = (value or "").strip()
    if not text:
        raise RedditInputError("空的用户输入")

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.hostname or ""
    if host.endswith("reddit.com"):
        segments = [segment for segment in parts.path.split("/") if segment]
        if segments and segments[0] in {"user", "u"}:
            candidate = segments[1] if len(segments) > 1 else ""
        else:
            raise RedditInputError(f"地址不是用户主页: {value}")
    else:
        candidate = text.lstrip("/")

    candidate = candidate.removeprefix("u/").strip("/")
    if not USERNAME_PATTERN.match(candidate):
        raise RedditInputError(f"无法识别的用户: {value}")
    return candidate


def parse_creator_input(value: str) -> Tuple[str, str]:
    """解析创作者输入，返回 ("subreddit"|"user", 名称)。

    裸名称按版块处理；用户需要显式 u/ 前缀。
    """
    text = (value or "").strip()
    if not text:
        raise RedditInputError("空的创作者输入")

    lowered = text.lower()
    if lowered.startswith(("u/", "/u/")):
        return "user", parse_username(text)
    if lowered.startswith(("r/", "/r/")):
        return "subreddit", parse_subreddit_name(text)

    parts = urlsplit(text if "://" in text else f"https://{text}")
    if parts.hostname and parts.hostname.endswith("reddit.com"):
        segments = [segment for segment in parts.path.split("/") if segment]
        if segments and segments[0] in {"user", "u"}:
            return "user", parse_username(text)
        if segments and segments[0] == "r":
            return "subreddit", parse_subreddit_name(text)
    return "subreddit", parse_subreddit_name(text)
