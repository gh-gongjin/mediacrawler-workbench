# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条媒体地址提取：配图、视频直链与封面。

输入是 core 补全后的统一作品字段，输出可下载的 ``MediaItem`` 列表，无 IO。
图文里嵌的视频也会给出一条视频任务；微头条只取配图。
"""

from __future__ import annotations

from typing import Dict, Iterable, List

from media_downloader import MediaItem, MediaType

from .parser import POST_TYPE_VIDEO


def _clean_url(value) -> str:
    url = str(value or "").strip()
    # 懒加载占位图不是真资源
    if not url or url.startswith("data:"):
        return ""
    # 头条正文图常写成协议相对地址（//p3-sign.toutiaoimg.com/…），补全才能下载
    if url.startswith("//"):
        return f"https:{url}"
    return url


def _unique(urls: Iterable[str]) -> List[str]:
    seen: List[str] = []
    for url in urls:
        if url and url not in seen:
            seen.append(url)
    return seen


def build_media_items(info: Dict) -> List[MediaItem]:
    """把一条作品转换成待下载的媒体任务列表。

    - 视频作品：封面 + 视频（配图通常就是封面，不重复下载）
    - 图文作品：正文配图；正文里嵌了视频时再加一条视频任务
    - 微头条：配图
    """
    content_id = str(info.get("post_id") or "").strip()
    if not content_id:
        return []

    cover_url = _clean_url(info.get("cover_url"))
    video_url = _clean_url(info.get("video_url"))
    items: List[MediaItem] = []

    if video_url and info.get("post_type") == POST_TYPE_VIDEO:
        if cover_url:
            items.append(
                MediaItem(
                    url=cover_url,
                    media_type=MediaType.IMAGE,
                    content_id=content_id,
                    stem="cover",
                )
            )
        items.append(
            MediaItem(
                url=video_url,
                media_type=MediaType.VIDEO,
                content_id=content_id,
                stem="video",
            )
        )
        return items

    images = _unique(
        _clean_url(urls)
        for urls in [cover_url, *(info.get("body_images") or [])]
    )
    for index, image_url in enumerate(images, start=1):
        items.append(
            MediaItem(
                url=image_url,
                media_type=MediaType.IMAGE,
                content_id=content_id,
                stem=f"{index:03d}",
            )
        )

    if video_url:
        items.append(
            MediaItem(
                url=video_url,
                media_type=MediaType.VIDEO,
                content_id=content_id,
                stem="video",
            )
        )
    return items
