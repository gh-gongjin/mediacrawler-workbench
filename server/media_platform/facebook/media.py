# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Facebook 视频的直链解析。

Facebook 的视频地址在页面里是分片的（DASH），直接拿 DOM 里的 ``video``
地址下下来常常只有画面没有声音。这里交给 yt-dlp 解析——它本来就带
Facebook 抽取器，能拿到合并好的 mp4 直链。

Cookie 只在解析期间存在内存里的临时文件，用完立刻删掉，不落盘。
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Dict, Optional

from tools import utils

# Netscape Cookie 文件的格式
COOKIE_HEADER = "# Netscape HTTP Cookie File\n"


def write_cookie_file(cookies: Dict[str, str], directory: str) -> Optional[Path]:
    """把 Cookie 写成 yt-dlp 认识的 Netscape 格式。"""
    if not cookies:
        return None
    path = Path(directory) / "facebook_cookies.txt"
    lines = [COOKIE_HEADER]
    for name, value in cookies.items():
        if not name or not value:
            continue
        # domain、includeSubdomains、path、secure、expiry、name、value
        lines.append(f".facebook.com\tTRUE\t/\tTRUE\t0\t{name}\t{value}\n")
    path.write_text("".join(lines), encoding="utf-8")
    return path


def _pick_video_url(info: Dict) -> str:
    """从解析结果里挑一条直链。"""
    formats = info.get("formats") or []
    progressive = [
        item
        for item in formats
        if item.get("url")
        and item.get("protocol") in (None, "https", "http")
        and (item.get("vcodec") not in (None, "none"))
        and (item.get("acodec") not in (None, "none"))
    ]
    progressive.sort(key=lambda item: float(item.get("height") or 0), reverse=True)
    if progressive:
        return str(progressive[0]["url"])
    if info.get("url"):
        return str(info["url"])
    return ""


def _extract_sync(url: str, cookie_path: Optional[Path], proxy: str, timeout: int) -> Dict:
    import yt_dlp

    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": timeout,
        "format": "best[ext=mp4]/best",
        "extractor_args": {"facebook": {"skip": ["dash"]}},
    }
    if cookie_path is not None:
        options["cookiefile"] = str(cookie_path)
    if proxy:
        options["proxy"] = proxy
    with yt_dlp.YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=False)
    if not info:
        return {}
    return {
        "url": _pick_video_url(info),
        "cover": str(info.get("thumbnail") or ""),
        "duration": int(info.get("duration") or 0),
        "title": str(info.get("title") or ""),
    }


async def resolve_video(
    url: str,
    cookies: Optional[Dict[str, str]] = None,
    proxy: str = "",
    timeout: int = 90,
) -> Dict:
    """解析视频直链；失败时返回空字典，由调用方决定要不要退回页面地址。"""
    if not url:
        return {}
    directory = tempfile.mkdtemp(prefix="media-workbench-fb-")
    cookie_path = None
    try:
        cookie_path = write_cookie_file(cookies or {}, directory)
        return await asyncio.wait_for(
            asyncio.to_thread(_extract_sync, url, cookie_path, proxy, timeout),
            timeout=timeout + 15,
        )
    except Exception as exc:  # noqa: BLE001 - 解析失败不影响主流程
        utils.logger.warning(f"[FacebookMedia.resolve_video] 解析视频直链失败: {exc}")
        return {}
    finally:
        try:
            for name in os.listdir(directory):
                os.remove(os.path.join(directory, name))
            os.rmdir(directory)
        except OSError:
            pass
