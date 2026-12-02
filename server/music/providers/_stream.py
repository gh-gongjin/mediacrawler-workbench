# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""酷狗 / 酷我这类「直接给音频直链」的平台共用下载件。

两家都不需要 yt-dlp：接口直接返回 mp3 直链，所以这里只做三件事——流式落盘
（带进度与取消）、按 content-type 定扩展名、用 ffprobe 复核真实时长与码率。
复核时长是必须的：两家都有「只给试听片段」的曲目，落盘后不能用搜索里的
时长冒充整首。

试听（不落盘）也复用这里的 ``probe_stream_size``：只问上游总字节数，用来判断
平台给的是整曲还是十几秒的片段。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import httpx

from media_downloader.ffmpeg import ffprobe_path

from ..types import MusicError

_AUDIO_SUFFIXES = (".mp3", ".flac", ".ape", ".m4a", ".aac", ".ogg", ".wav")

# 128K mp3 每秒 16000 字节。两个方向都要用：平台说「整首」时用总字节数反推份量，
# 平台只说「这是试听流」时用总字节数换算出真实秒数（QQ 的 RS02 就是这么标的）。
PREVIEW_BYTES_PER_SECOND = 16000


def probe_audio_meta(path: Path) -> dict[str, int]:
    """用 ffprobe 读真实时长与码率；工具缺失或读不出来就返回空。"""
    probe = ffprobe_path()
    if not probe:
        return {}
    try:
        result = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=bit_rate:format=duration,bit_rate",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    try:
        payload = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
    except ValueError:
        return {}
    streams = payload.get("streams") or []
    stream = streams[0] if streams and isinstance(streams[0], dict) else {}
    fmt = payload.get("format") or {}
    try:
        duration = int(round(float(fmt.get("duration") or 0)))
    except (TypeError, ValueError):
        duration = 0
    bitrate = 0
    for raw in (stream.get("bit_rate"), fmt.get("bit_rate")):
        try:
            bitrate = int(int(raw) / 1000)
        except (TypeError, ValueError):
            continue
        if bitrate > 0:
            break
    return {"duration": max(0, duration), "bitrate": max(0, bitrate)}


async def probe_stream_size(url: str, headers: dict[str, str] | None = None) -> int:
    """只问上游「总共多少字节」，不下载内容。

    发 ``Range: bytes=0-0`` 让服务端用 ``Content-Range`` 报总长；服务器忽略 Range
    时也能从 ``Content-Length`` 读到整段长度。读不到就返回 0，让调用方按「不知道」
    处理，而不是猜一个值。
    """
    if not str(url or "").startswith(("http://", "https://")):
        return 0
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0, connect=6.0),
            follow_redirects=True,
            trust_env=False,
        ) as client:
            async with client.stream(
                "GET", url, headers={**(headers or {}), "Range": "bytes=0-0"}
            ) as response:
                if response.status_code >= 400:
                    return 0
                content_range = str(response.headers.get("content-range") or "")
                match = re.search(r"/(\d+)\s*$", content_range)
                if match:
                    return int(match.group(1))
                return int(response.headers.get("content-length") or 0)
    except (httpx.HTTPError, ValueError):
        return 0


def _ext_from(content_type: str, url: str, hint: str) -> str:
    lowered = (content_type or "").lower()
    if "flac" in lowered:
        return "flac"
    if "mpeg" in lowered or "mp3" in lowered:
        return "mp3"
    if "mp4" in lowered or "m4a" in lowered or "aac" in lowered:
        return "m4a"
    clean_hint = (hint or "").lower().lstrip(".")
    if clean_hint in ("mp3", "flac", "m4a", "aac", "ape", "ogg", "wav"):
        return clean_hint
    path = url.split("?")[0].lower()
    for suffix in _AUDIO_SUFFIXES:
        if path.endswith(suffix):
            return suffix.lstrip(".")
    return "mp3"


async def download_stream(
    url: str,
    target_dir: Path,
    stem: str,
    *,
    headers: dict[str, str] | None = None,
    ext_hint: str = "",
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    timeout: float = 60.0,
    label: str = "音频",
) -> dict[str, Any]:
    """把直链流式写成 ``target_dir/stem.<ext>``，返回 path / ext / total。"""
    if not str(url or "").startswith(("http://", "https://")):
        raise MusicError(f"{label}地址无效", detail="平台没有返回可下载的直链")
    temp_path = target_dir / f"{stem}.part"
    final_path: Path | None = None
    ext = (ext_hint or "").lstrip(".") or "mp3"
    total = 0
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=20.0),
            follow_redirects=True,
            trust_env=False,
        ) as client:
            async with client.stream("GET", url, headers=headers or {}) as response:
                if response.status_code >= 400:
                    raise MusicError(
                        f"{label}下载失败",
                        detail=f"HTTP {response.status_code}",
                        status_code=502,
                    )
                ext = _ext_from(
                    str(response.headers.get("content-type") or ""), url, ext_hint
                )
                final_path = target_dir / f"{stem}.{ext}"
                total = int(response.headers.get("content-length") or 0)
                downloaded = 0
                with open(temp_path, "wb") as handle:
                    async for chunk in response.aiter_bytes(64 * 1024):
                        if cancelled is not None and cancelled():
                            raise MusicError("已取消下载")
                        handle.write(chunk)
                        downloaded += len(chunk)
                        if on_progress is not None:
                            on_progress(
                                {
                                    "status": "downloading",
                                    "downloaded_bytes": downloaded,
                                    "total_bytes": total or None,
                                }
                            )
        temp_path.replace(final_path)
    except MusicError:
        temp_path.unlink(missing_ok=True)
        raise
    except httpx.HTTPError as exc:
        temp_path.unlink(missing_ok=True)
        raise MusicError(
            f"{label}下载失败",
            detail="请检查网络后重试；如果一直失败，可以重新搜索后再下载。",
            status_code=502,
        ) from exc
    return {"path": final_path, "ext": ext, "total": total}
