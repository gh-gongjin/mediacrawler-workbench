# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""推文内容的展示规则：标题、正文与媒体选择。"""

from __future__ import annotations

from typing import Dict, List, Optional

# 单条推文最多落盘多少个媒体
MAX_MEDIA_PER_POST = 10


def first_line(text: str) -> str:
    """取第一行非空文本，用来给没有标题的推文起标题。"""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def tweet_title(text: str, username: str) -> str:
    """推文标题：正文第一行，正文为空时用「谁发的」。"""
    return (first_line(text) or f"{username} 的推文")[:500]


def expand_text(text: str, links: List[Dict]) -> str:
    """把 t.co 短链换回原始地址；推文正文里的链接都是短链。"""
    if not text or not links:
        return text
    for link in links:
        short = str(link.get("short") or link.get("url") or "")
        expanded = str(link.get("expanded") or link.get("url") or "")
        if short and expanded and short != expanded:
            text = text.replace(short, expanded)
    return text


def pick_video_url(variants: List[Dict]) -> str:
    """从视频清晰度列表里选码率最高的 mp4。"""
    best_url = ""
    best_bitrate = -1
    for variant in variants or []:
        if not isinstance(variant, dict):
            continue
        content_type = str(variant.get("contentType") or "").lower()
        if content_type and content_type != "video/mp4":
            continue
        url = str(variant.get("url") or "")
        if not url:
            continue
        try:
            bitrate = int(variant.get("bitrate") or 0)
        except (TypeError, ValueError):
            bitrate = 0
        if bitrate > best_bitrate:
            best_bitrate = bitrate
            best_url = url
    return best_url


def collect_medias(tweet: Dict) -> tuple:
    """整理一条推文的媒体，返回 ``([(地址, 类型)], 封面地址)``。"""
    media = tweet.get("media") or {}
    result: List[tuple] = []
    cover = ""

    photos = media.get("photos") or []
    for photo in photos:
        url = str((photo or {}).get("url") or "")
        if url:
            result.append((url, "image"))
            cover = cover or url

    for video in media.get("videos") or []:
        url = pick_video_url((video or {}).get("variants") or [])
        if url:
            result.append((url, "video"))
            cover = cover or str((video or {}).get("thumbnailUrl") or "")

    for animated in media.get("animated") or []:
        url = str((animated or {}).get("videoUrl") or "")
        if url:
            result.append((url, "video"))
            cover = cover or str((animated or {}).get("thumbnailUrl") or "")

    trimmed = result[:MAX_MEDIA_PER_POST]
    return trimmed, cover


def post_type_of(tweet: Dict) -> str:
    """推文按内容类型分：带视频的是视频，带图的是图文，其余是文字。"""
    media = tweet.get("media") or {}
    if media.get("videos") or media.get("animated"):
        return "video"
    if media.get("photos"):
        return "image"
    return "text"


def quote_url(tweet: Dict) -> Optional[str]:
    quoted = tweet.get("quoted") or {}
    return str(quoted.get("url") or "") or None
