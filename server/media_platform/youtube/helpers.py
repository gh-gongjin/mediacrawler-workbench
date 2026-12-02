# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 输入解析与网络配置：视频 ID、频道地址、Cookie、代理。"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit, urlunsplit

from tools.proxy import describe_proxy, resolve_proxy

VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
_CHANNEL_ID_PATTERN = re.compile(r"^UC[A-Za-z0-9_-]{22}$")


class YoutubeInputError(ValueError):
    """无法识别的 YouTube 视频/频道输入"""


def parse_video_id(value: str) -> str:
    """接受视频 ID、watch/shorts/live/embed 地址，返回 11 位视频 ID。"""
    text = (value or "").strip()
    if not text:
        raise YoutubeInputError("空的视频输入")
    if VIDEO_ID_PATTERN.match(text):
        return text

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    path = parts.path.rstrip("/")

    if host == "youtu.be":
        candidate = path.lstrip("/").split("/")[0]
        if VIDEO_ID_PATTERN.match(candidate):
            return candidate
    if host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        if path == "/watch":
            candidate = parse_qs(parts.query).get("v", [""])[0]
            if VIDEO_ID_PATTERN.match(candidate):
                return candidate
        segments = [segment for segment in path.split("/") if segment]
        if len(segments) >= 2 and segments[0] in {"shorts", "live", "embed", "v"}:
            if VIDEO_ID_PATTERN.match(segments[1]):
                return segments[1]
    raise YoutubeInputError(f"无法识别的视频地址或 ID: {value}")


def parse_channel_url(value: str) -> str:
    """接受频道主页地址、@handle 或 UC 开头的频道 ID，返回 /videos 列表页地址。"""
    text = (value or "").strip()
    if not text:
        raise YoutubeInputError("空的频道输入")

    if _CHANNEL_ID_PATTERN.match(text):
        return f"https://www.youtube.com/channel/{text}/videos"
    if text.startswith("@"):
        return f"https://www.youtube.com/{text}/videos"

    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    if not (host.endswith("youtube.com") or host.endswith("youtube-nocookie.com")):
        raise YoutubeInputError(f"无法识别的频道地址: {value}")

    path = parts.path.rstrip("/")
    if path.endswith("/videos") or path.endswith("/shorts") or path.endswith("/streams"):
        return urlunsplit(("https", "www.youtube.com", path, "", ""))
    if not path:
        raise YoutubeInputError(f"频道地址缺少路径: {value}")
    return urlunsplit(("https", "www.youtube.com", f"{path}/videos", "", ""))


def split_inputs(value: str) -> List[str]:
    """按逗号（含中文逗号）与换行拆分多个输入。"""
    normalized = (value or "").replace("，", ",")
    return [part.strip() for part in re.split(r"[,\n]+", normalized) if part.strip()]


def parse_cookie_string(cookie: str) -> List[Tuple[str, str]]:
    """把 "a=b; c=d" 形式的 Cookie 字符串解析为键值对。"""
    pairs: List[Tuple[str, str]] = []
    for chunk in (cookie or "").split(";"):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        name, _, value = chunk.partition("=")
        name = name.strip()
        if name:
            pairs.append((name, value.strip()))
    return pairs


def write_netscape_cookie_file(cookie: str, path) -> Optional[str]:
    """把 Cookie 字符串写成 yt-dlp 可用的 Netscape Cookie 文件，返回路径。"""
    pairs = parse_cookie_string(cookie)
    if not pairs:
        return None
    lines = ["# Netscape HTTP Cookie File"]
    for name, value in pairs:
        lines.append(f".youtube.com\tTRUE\t/\tFALSE\t0\t{name}\t{value}")
    from pathlib import Path

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(target)
