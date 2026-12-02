# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐采集共用类型、音质策略与错误。"""

from __future__ import annotations

from typing import Literal

MusicPlatform = Literal["qq", "soda", "netease", "kugou", "kuwo"]
MusicQuality = Literal["flac", "ape", "mp3_320", "mp3_192", "mp3_128", "aac", "unknown"]
QualityOption = Literal["auto", "flac", "mp3_320", "mp3_128"]

PLATFORM_LABELS: dict[str, str] = {
    "qq": "QQ音乐",
    "soda": "汽水音乐",
    "netease": "网易云音乐",
    "kugou": "酷狗音乐",
    "kuwo": "酷我音乐",
}

PLATFORM_LOGIN_URLS: dict[str, str] = {
    "qq": "https://y.qq.com/",
    "soda": "https://music.douyin.com/",
    "netease": "https://music.163.com/",
    "kugou": "https://www.kugou.com/",
    "kuwo": "https://www.kuwo.cn/",
}

QUALITY_LABELS: dict[str, str] = {
    "flac": "FLAC",
    "ape": "APE",
    "mp3_320": "320K",
    "mp3_192": "192K",
    "mp3_128": "128K",
    "aac": "AAC",
    "unknown": "",
}

# 从低到高，仅用于比较「曲目可用上限」与「用户所选档位」
QUALITY_RANK: dict[str, int] = {
    "mp3_128": 1,
    "aac": 1,
    "mp3_192": 2,
    "mp3_320": 3,
    "flac": 4,
    "ape": 4,
}

QQ_FORMAT_CHAINS: dict[str, str] = {
    "auto": "flac/ape/320mp3/128mp3/96aac/48aac",
    "flac": "flac/ape/320mp3/128mp3/96aac/48aac",
    "mp3_320": "320mp3/128mp3/96aac/48aac",
    "mp3_128": "128mp3/96aac/48aac",
}

QQ_FORMAT_QUALITY: dict[str, str] = {
    "flac": "flac",
    "ape": "ape",
    "320mp3": "mp3_320",
    "128mp3": "mp3_128",
    "96aac": "aac",
    "48aac": "aac",
}


class MusicError(Exception):
    """可直接映射为 HTTP 错误的业务异常。"""

    def __init__(
        self,
        message: str,
        *,
        detail: str = "",
        status_code: int = 400,
        allow_official_player: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code
        # 下载器拿不到音频地址时，是否值得再用官方播放器取一次流
        self.allow_official_player = allow_official_player


class MusicDownloadCancelled(Exception):
    """用户在下载过程中取消任务。"""


def quality_from_format_id(format_id: str | None, ext: str = "") -> str:
    if format_id in QQ_FORMAT_QUALITY:
        return QQ_FORMAT_QUALITY[format_id]
    suffix = (ext or "").lower().lstrip(".")
    if suffix == "flac":
        return "flac"
    if suffix == "ape":
        return "ape"
    if suffix in ("m4a", "aac"):
        return "aac"
    if suffix == "mp3":
        return "mp3_320"
    return "mp3_128"


def max_quality(qualities: list[str]) -> str:
    if not qualities:
        return ""
    return max(qualities, key=lambda item: QUALITY_RANK.get(item, 0))
