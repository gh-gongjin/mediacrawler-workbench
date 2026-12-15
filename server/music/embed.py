# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2-c2 可选内嵌元数据：把歌名 / 歌手 / 专辑 / 歌词 / 封面写进音频文件。

与 M2-c1 的 sidecar 不同，这一步会**改写成品字节**，所以整条链路按「默认关、
失败即降级」设计：

* 开关来自**页面配置**（`设置 → 音乐成品`，落 `.runtime/music_settings.json`），
  改完即时生效、不需要重启；历史成品不回写。
* 只处理 ``mp3 / m4a / flac``，其它格式不动；m4a/mp4 容器不支持
  ``attached_pic`` 图像流，降级为只写文字 tag。
* ffmpeg 全程 ``-c copy``，不重编码音频（码率 / 时长 / 音质不变）。
* 写同目录临时文件后 ``os.replace()`` 原子替换；ffmpeg 缺失、超时、报错、
  空产物或任何异常都只返回 ``applied=False``，原文件保持原样，队列不失败。
* tag 值作为单个 argv 传入，绝不走 shell；封面只认真实存在的本地文件。
* 改写后由 ``MusicManager`` 负责刷新 M0 索引与队列里的 ``size / bitrate``，
  本模块不碰索引，保持纯函数式便于离线断言。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

from .settings import music_settings

SUPPORTED_SUFFIXES = frozenset({".mp3", ".m4a", ".flac"})
COVER_SUFFIXES = frozenset({".mp3", ".flac"})
TEMP_MARK = ".embed.tmp"
EMBED_TIMEOUT = 60.0
PROBE_TIMEOUT = 15.0

_METADATA_KEYS = ("title", "artist", "album", "lyrics")
# 哨兵：不传路径时自动探测本机 ffmpeg/ffprobe；显式传 None 表示「明确不可用」，
# 离线断言借此覆盖「缺组件」分支而不会真的去跑外部进程。
_AUTO = object()
Runner = Callable[..., Any]


def _detect(name: str) -> str | None:
    try:
        from media_downloader.ffmpeg import ffprobe_path, ffmpeg_path
    except ImportError:
        return None
    try:
        return ffmpeg_path() if name == "ffmpeg" else ffprobe_path()
    except Exception:  # noqa: BLE001 - 探测失败等同于没装
        return None


def is_enabled() -> bool:
    """内嵌开关读页面配置（即时生效），不再看环境变量。"""
    return music_settings.embed_metadata


def is_supported(path: Path) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_SUFFIXES


def build_command(
    ffmpeg: str,
    src: Path,
    dst: Path,
    tags: dict[str, Any],
    cover: Path | None,
) -> list[str]:
    """拼一条 ffmpeg 命令；不做任何 IO 之外的副作用，便于离线断言逐项核对。"""
    suffix = Path(src).suffix.lower()
    use_cover = (
        suffix in COVER_SUFFIXES
        and cover is not None
        and Path(cover).is_file()
    )
    cmd: list[str] = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
    ]
    if use_cover:
        cmd += ["-i", str(cover)]
    cmd += ["-map", "0:a"]
    if use_cover:
        cmd += ["-map", "1:v"]
    cmd += ["-c", "copy"]
    if use_cover:
        cmd += ["-disposition:v:0", "attached_pic"]
    if suffix == ".mp3":
        cmd += ["-id3v2_version", "3"]
    for key in _METADATA_KEYS:
        raw = tags.get(key)
        value = "" if raw is None else str(raw)
        if value.strip():
            # 引号、换行、$(...) 都只是字符串内容；不拼 shell 命令
            cmd += ["-metadata", f"{key}={value}"]
    cmd.append(str(dst))
    return cmd


def apply(
    audio: Path,
    tags: dict[str, Any],
    cover: Path | None = None,
    *,
    ffmpeg: Any = _AUTO,
    runner: Runner | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """尝试内嵌；任何失败都保留原文件并返回 ``applied=False``。"""
    audio = Path(audio)
    original_size = audio.stat().st_size if audio.is_file() else 0

    def outcome(applied: bool, reason: str, size: int = original_size) -> dict[str, Any]:
        return {"applied": applied, "reason": reason, "size": size}

    if not force and not is_enabled():
        return outcome(False, "disabled")
    if not is_supported(audio):
        return outcome(False, "unsupported")
    if ffmpeg is _AUTO:
        ffmpeg = _detect("ffmpeg")
    if not ffmpeg:
        return outcome(False, "no-ffmpeg")

    tmp = audio.with_name(f"{audio.stem}{TEMP_MARK}{audio.suffix}")
    execute = runner if runner is not None else subprocess.run
    try:
        cmd = build_command(ffmpeg, audio, tmp, tags, cover)
        proc = execute(cmd, capture_output=True, timeout=EMBED_TIMEOUT)
        if proc.returncode != 0:
            return outcome(False, "ffmpeg-failed")
        if not tmp.is_file() or tmp.stat().st_size == 0:
            return outcome(False, "no-output")
        os.replace(tmp, audio)
        return outcome(True, "ok", audio.stat().st_size)
    except Exception as exc:  # noqa: BLE001 - 单曲降级，不拖垮下载队列
        return outcome(False, f"error:{type(exc).__name__}")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def probe_bitrate(
    path: Path,
    *,
    probe: Any = _AUTO,
    runner: Runner | None = None,
) -> int:
    """ffprobe 读真实音频码率（kbps）；读不到返回 0，由调用方保留原值。"""
    if probe is _AUTO:
        probe = _detect("ffprobe")
    if not probe:
        return 0
    execute = runner if runner is not None else subprocess.run
    cmd = [
        str(probe),
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=bit_rate:format=bit_rate",
        "-of",
        "json",
        str(path),
    ]
    try:
        proc = execute(cmd, capture_output=True, timeout=PROBE_TIMEOUT)
        if proc.returncode != 0:
            return 0
        raw = proc.stdout
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        data = json.loads(raw or "{}")
        if not isinstance(data, dict):
            return 0
        candidates: list[Any] = []
        streams = data.get("streams")
        if isinstance(streams, list):
            for stream in streams:
                if isinstance(stream, dict):
                    candidates.append(stream.get("bit_rate"))
        fmt = data.get("format")
        if isinstance(fmt, dict):
            candidates.append(fmt.get("bit_rate"))
        for value in candidates:
            try:
                kbps = int(int(value) / 1000)
            except (TypeError, ValueError):
                continue
            if kbps > 0:
                return kbps
    except Exception:  # noqa: BLE001 - ffprobe 不可用不应影响成品
        return 0
    return 0
