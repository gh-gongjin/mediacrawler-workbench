# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TikTok 作品的展示规则：正文、统计、作者与媒体选择。

数据来自 TikTokApi 的 ``itemStruct``（``video.as_dict``），字段与抖音不同：
统计在 ``stats``/``statsV2``，播放地址在 ``video.downloadAddr`` 与
``video.playAddr``，图文作品在 ``imagePost.images[].imageURL.urlList``。
"""

from __future__ import annotations

from typing import Dict, List, Tuple

# 单条作品最多落盘多少个媒体
MAX_MEDIA_PER_POST = 10


def first_line(text: str) -> str:
    """取第一行非空文本，用来给没有标题的作品起标题。"""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def post_title(text: str, username: str) -> str:
    """作品标题：正文第一行，正文为空时用「谁发的」。"""
    title = first_line(text) or (f"{username} 的作品" if username else "TikTok 作品")
    return title[:500]


def _stats(item: Dict) -> Dict:
    return item.get("statsV2") or item.get("stats") or {}


def _to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _url_list(value) -> List[str]:
    """TikTok 的地址常写成 ``{"urlList": [...]}``；页面内嵌数据里偶尔直接是字符串。"""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, dict):
        return [str(url) for url in (value.get("urlList") or []) if url]
    return []


def author_of(item: Dict) -> Dict:
    """作者信息：TikTok 的 itemStruct 里 author 是对象。"""
    author = item.get("author") or {}
    if not isinstance(author, dict):
        return {}
    avatars = _url_list(author.get("avatarLarger")) or _url_list(author.get("avatarThumb"))
    return {
        "id": str(author.get("id") or ""),
        "username": str(author.get("uniqueId") or ""),
        "nickname": str(author.get("nickname") or ""),
        "avatar": avatars[0] if avatars else "",
    }


def tags_of(item: Dict) -> List[str]:
    tags: List[str] = []
    for challenge in item.get("challenges") or []:
        title = str((challenge or {}).get("title") or "").strip()
        if title:
            tags.append(title)
    return tags


def music_title(item: Dict) -> str:
    music = item.get("music") or {}
    if not isinstance(music, dict):
        return ""
    return str(music.get("title") or music.get("original") or "")


def user_to_dict(data: Dict, username_fallback: str = "") -> Dict:
    """把 ``user.info()`` 的 ``userInfo.user`` 归一成普通字典。"""
    info = ((data or {}).get("userInfo") or {}).get("user") or {}
    return {
        "id": str(info.get("id") or ""),
        "username": str(info.get("uniqueId") or username_fallback or ""),
        "nickname": str(info.get("nickname") or ""),
        "signature": str(info.get("signature") or ""),
        "followers": _to_int(info.get("followerCount")),
        "following": _to_int(info.get("followingCount")),
        "likes": _to_int(info.get("heartCount")),
        "videos": _to_int(info.get("videoCount")),
        "private": bool(info.get("privateAccount")),
    }


def pick_video_url(item: Dict) -> str:
    """优先 downloadAddr（无水印），其次 playAddr。"""
    video = item.get("video") or {}
    for key in ("downloadAddr", "downloadNoWatermarkAddr", "playAddr"):
        for url in _url_list(video.get(key)):
            if url.startswith("http"):
                return url
    return ""


def cover_url_of(item: Dict) -> str:
    video = item.get("video") or {}
    for key in ("cover", "originCover", "dynamicCover"):
        urls = _url_list(video.get(key))
        if urls:
            return urls[0]
    images = (item.get("imagePost") or {}).get("images") or []
    if images and isinstance(images[0], dict):
        urls = _url_list(images[0].get("imageURL"))
        if urls:
            return urls[0]
    return ""


def image_urls_of(item: Dict) -> List[str]:
    result: List[str] = []
    for image in (item.get("imagePost") or {}).get("images") or []:
        if not isinstance(image, dict):
            continue
        result.extend(_url_list(image.get("imageURL")))
    return result


def collect_medias(item: Dict) -> Tuple[List[tuple], str]:
    """整理一条作品的媒体，返回 ``([(地址, 类型)], 封面地址)``。"""
    result: List[tuple] = []
    cover = cover_url_of(item)

    for url in image_urls_of(item):
        result.append((url, "image"))

    video_url = pick_video_url(item)
    if video_url:
        result.append((video_url, "video"))

    return result[:MAX_MEDIA_PER_POST], cover


def post_type_of(item: Dict) -> str:
    if pick_video_url(item):
        return "video"
    if image_urls_of(item):
        return "image"
    return "text"


def item_to_dict(item: Dict) -> Dict:
    """把 itemStruct 归一成采集器内部使用的普通字典。"""
    author = author_of(item)
    stats = _stats(item)
    text = str(item.get("desc") or "")
    return {
        "id": str(item.get("id") or ""),
        "text": text,
        "created_at": _to_int(item.get("createTime")),
        "author": author,
        "username": author.get("username", ""),
        "tags": tags_of(item),
        "music": music_title(item),
        "post_type": post_type_of(item),
        "liked": _to_int(stats.get("diggCount")),
        "comment_count": _to_int(stats.get("commentCount")),
        "share_count": _to_int(stats.get("shareCount")),
        "play_count": _to_int(stats.get("playCount")),
        "collect_count": _to_int(stats.get("collectCount")),
        "cover_url": cover_url_of(item),
        "medias": collect_medias(item)[0],
    }
