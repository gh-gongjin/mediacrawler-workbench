# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""爱奇艺播放流解析。

爱奇艺的播放页改成纯 JS 渲染，yt-dlp 的爱奇艺提取器在 HTML 里找不到
``data-player-tvid``/``data-player-videoid``，直接报「Can't find any video」；
浏览器嗅探虽然能抓到 m3u8，但清单里是未签名的源站分片，CDN 一律回
405/D2102，落盘 0 字节。

遗留的 tmts 接口还能用：拿搜索结果里的 tvid 与 vid 去换一个带签名的 m3u8
清单，里面的分片地址参数齐全，可以直接下载。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, Dict, List, Tuple

import httpx

from media_platform.youtube.helpers import resolve_proxy
from tools import utils
from tools.httpx_util import make_async_client

# 遗留 tmts 接口的固定参数，来源是 yt-dlp 的爱奇艺提取器
_TMTS_KEY = "d5fb4bd9d50c4be6948c97edd7254b0e"
_TMTS_SRC = "76f90cbd92f94a2e925d83e8ccd22cb7"
_TMTS_URL = "http://cache.m.iqiyi.com/jp/tmts/{tvid}/{vid}/"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# 浏览器能直接播的编码：H.264 最好，HEVC 封装进 mp4 后很多播放器放不出来
_H264_MARKERS = ("f4v", "h264", "avc")
_HEVC_MARKERS = ("265", "hevc", "h265")


class IqiyiStreamError(Exception):
    """爱奇艺播放流解析失败。"""


def parse_play_url(play_url: str) -> Tuple[str, str]:
    """从 qips:// 播放描述里取出 tvid 与 vid。"""
    text = (play_url or "").strip()
    if not text:
        return "", ""
    tvid = re.search(r"\btvid=([^;&]+)", text)
    vid = re.search(r"\bvid=([^;&]+)", text)
    return (tvid.group(1) if tvid else ""), (vid.group(1) if vid else "")


def quality_label(height: int) -> str:
    """按分辨率给一个跟腾讯那边一致的清晰度标签。"""
    if height >= 2000:
        return "4K"
    if height >= 1000:
        return "1080P"
    if height >= 700:
        return "720P"
    if height >= 500:
        return "540P"
    if height >= 400:
        return "480P"
    if height >= 300:
        return "360P"
    return f"{height}P" if height else ""


async def fetch_tmts(tvid: str, vid: str) -> Dict[str, Any]:
    """取某一集的播放信息（含播放清单与各清晰度的 vid）。"""
    if not tvid or not vid:
        raise IqiyiStreamError("缺少爱奇艺的剧集标识")
    stamp = str(int(time.time() * 1000))
    sign = hashlib.md5((stamp + _TMTS_KEY + str(tvid)).encode()).hexdigest()
    params = {
        "tvid": tvid,
        "vid": vid,
        "src": _TMTS_SRC,
        "sc": sign,
        "t": stamp,
    }
    kwargs: Dict[str, Any] = {
        "follow_redirects": True,
        "timeout": httpx.Timeout(20.0, read=30.0),
        "headers": {"User-Agent": _USER_AGENT},
    }
    proxy = resolve_proxy()
    if proxy:
        kwargs["proxy"] = proxy
    async with make_async_client(**kwargs) as client:
        response = await client.get(
            _TMTS_URL.format(tvid=tvid, vid=vid), params=params
        )
        response.raise_for_status()
    match = re.search(r"var tvInfoJs=(\{.*\})", response.text, re.S)
    if not match:
        raise IqiyiStreamError("爱奇艺没有返回播放信息")
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise IqiyiStreamError("爱奇艺播放信息格式不对") from exc
    code = str(payload.get("code") or "")
    if code != "A00000":
        raise IqiyiStreamError(f"爱奇艺返回错误：{payload.get('msg') or code}")
    data = payload.get("data") or {}
    if not data.get("m3u"):
        raise IqiyiStreamError("爱奇艺没有返回可下载的播放清单")
    return data


def _height(screen: str) -> int:
    match = re.search(r"(\d+)\s*[xX×]\s*(\d+)", screen or "")
    return int(match.group(2)) if match else 0


def _codec_score(codec: str) -> int:
    """H.264 得分最高，HEVC 最低——HEVC 封装进 mp4 浏览器放不出来。"""
    text = (codec or "").lower()
    if any(marker in text for marker in _HEVC_MARKERS):
        return 0
    if any(marker in text for marker in _H264_MARKERS):
        return 2
    return 1


def _describe(tvid: str, vid: str, data: Dict[str, Any]) -> Dict[str, Any]:
    height = _height(str(data.get("screenSize") or ""))
    return {
        "tvid": tvid,
        "vid": vid,
        "m3u": str(data.get("m3u") or ""),
        "height": height,
        "codec": str(data.get("ff") or ""),
        "duration": int(data.get("duration") or 0),
        "label": quality_label(height),
        "slug": quality_label(height).lower() or "标清",
    }


def _long_enough(duration: int, expected: int) -> bool:
    """会员清晰度有时只给试看，片长明显短于全集就不能用。"""
    if not expected or not duration:
        return True
    return duration >= expected * 0.85


async def resolve(tvid: str, vid: str, expected_duration: int = 0) -> Dict[str, Any]:
    """挑出这一集能直接下载的最好清晰度。

    默认给的是标清流，``ctl.configs`` 里还有更高清的；同一分辨率下可能有
    H.264 与 HEVC 两份，优先挑 H.264。
    """
    data = await fetch_tmts(tvid, vid)
    options: List[Dict[str, Any]] = [_describe(tvid, vid, data)]
    configs = ((data.get("ctl") or {}).get("configs") or {})
    for config in configs.values():
        other = str((config or {}).get("vid") or "")
        if not other or other == vid:
            continue
        try:
            other_data = await fetch_tmts(tvid, other)
        except IqiyiStreamError as exc:
            utils.logger.info(f"[Iqiyi] 清晰度 {other} 取不到: {exc}")
            continue
        options.append(_describe(tvid, other, other_data))
    usable = [item for item in options if _long_enough(item["duration"], expected_duration)]
    pool = usable or options[:1]
    best = max(pool, key=lambda item: (_codec_score(item["codec"]), item["height"]))
    utils.logger.info(
        f"[Iqiyi] tvid={tvid} 选中 vid={best['vid']} "
        f"{best['label']} 编码={best['codec'] or '未知'}"
    )
    return best
