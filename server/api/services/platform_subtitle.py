# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 平台原字幕补下载：给已落盘的视频单独取字幕，不重新下载视频。

沿用采集链路的「精确码挑轨 + 不覆盖已有 SRT + 429 不匿名重试」三条不变式；
成品写到视频同目录的 ``<stem>.<lang>.srt``，与 AI 生成字幕同一套命名。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

import config
from media_platform.youtube.client import YoutubeClient, YoutubeFetchError, is_rate_limited
from media_platform.youtube.helpers import YoutubeInputError, parse_video_id, resolve_proxy
from media_platform.youtube.subtitles import SUPPORTED_FAMILIES

from ..schemas.subtitle import PlatformSubtitleItem, PlatformSubtitleResponse
from . import platform_auth
from .subtitle import SubtitleError, subtitle_manager

_VIDEO_ID_IN_STEM = re.compile(r"\[([A-Za-z0-9_-]{11})\]")


def _video_id(url: str, video: Path) -> str:
    text = str(url or "").strip()
    if text:
        try:
            return parse_video_id(text)
        except YoutubeInputError:
            pass
    match = _VIDEO_ID_IN_STEM.search(video.stem)
    if match:
        return match.group(1)
    raise SubtitleError("没有找到这条素材的 YouTube 视频 ID，请从原链接补下字幕", status_code=400)


def _ordered(langs: List[str]) -> List[str]:
    wanted = set(langs)
    return [family for family in SUPPORTED_FAMILIES if family in wanted]


def _srt_path(video: Path, family: str) -> Path:
    return video.parent / f"{video.stem}.{family}.srt"


def _login_cookie() -> str:
    stored = platform_auth.get_cookies("yt")
    if stored:
        return stored
    return str(getattr(config, "COOKIES", "") or getattr(config, "YT_COOKIE", "") or "")


async def fetch_platform_subtitles(
    path: str, url: str, langs: List[str]
) -> PlatformSubtitleResponse:
    video = subtitle_manager.resolve_video(path)
    families = _ordered(langs)
    if not families:
        raise SubtitleError("请选择要获取的字幕语言", status_code=400)
    video_id = _video_id(url, video)

    states: Dict[str, PlatformSubtitleItem] = {}
    missing: List[str] = []
    for family in families:
        target = _srt_path(video, family)
        if target.is_file() and target.stat().st_size > 0:
            states[family] = PlatformSubtitleItem(
                lang=family,  # type: ignore[arg-type]
                status="exists",
                filename=target.name,
                bytes=target.stat().st_size,
            )
        else:
            missing.append(family)
    if not missing:
        return PlatformSubtitleResponse(items=[states[family] for family in families])

    client = YoutubeClient(
        proxy=resolve_proxy(getattr(config, "YT_PROXY", "")),
        cookie_str=_login_cookie(),
    )
    try:
        try:
            info = await client.extract_video(video_id)
        except YoutubeFetchError as exc:
            if is_rate_limited(exc):
                return PlatformSubtitleResponse(
                    items=[states[family] for family in families if family in states],
                    rate_limited=True,
                )
            raise SubtitleError(
                "读取 YouTube 视频信息失败，请稍后重试", str(exc), status_code=502
            ) from exc
        result = await client.fetch_subtitles(video_id, video, missing, info)
    finally:
        await client.close()

    picked: Dict[str, str] = result.get("picked") or {}
    manual: set = result.get("manual") or set()
    for family, target in (result.get("saved") or {}).items():
        states[family] = PlatformSubtitleItem(
            lang=family,  # type: ignore[arg-type]
            status="saved",
            filename=target.name,
            auto=picked.get(family, "") not in manual,
            bytes=target.stat().st_size,
        )
    for family in result.get("missing") or []:
        states[family] = PlatformSubtitleItem(lang=family, status="missing")  # type: ignore[arg-type]

    items = [states[family] for family in families if family in states]
    error = result.get("error")
    if error is not None:
        if is_rate_limited(error):
            return PlatformSubtitleResponse(items=items, rate_limited=True)
        if not (result.get("saved") or {}):
            return PlatformSubtitleResponse(
                items=items, error=" ".join(str(error).split())[:300]
            )
    return PlatformSubtitleResponse(items=items)
