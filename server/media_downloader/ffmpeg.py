# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""ffmpeg 检测与音视频合流。

DASH 资源（如 B 站）的视频轨与音频轨是分开的，需要 ffmpeg 无损封装成 mp4。
本机没有 ffmpeg 时调用方应降级为单流直链，不做任何隐式安装。
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import os
import shutil
import subprocess
from pathlib import Path

from .types import MediaDownloadError

logger = logging.getLogger("media-workbench.media_downloader.ffmpeg")

DEFAULT_MERGE_TIMEOUT = 300.0

_SERVER_BIN_DIR = Path(__file__).resolve().parent.parent / "bin"

if _SERVER_BIN_DIR.is_dir() and str(_SERVER_BIN_DIR) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = f"{_SERVER_BIN_DIR}{os.pathsep}{os.environ.get('PATH', '')}"


def _bundled_binary(name: str) -> str | None:
    """内置 ffmpeg/ffprobe 只在本机能执行它们时才算数。

    仓库不附带二进制，使用前请把对应平台的 ffmpeg / ffprobe 放到 ``server/bin``；
    在 Windows 上 ``os.access(X_OK)`` 对任何存在的文件都为真，所以按平台过滤：
    Windows 只认 .exe；同时跑一次 ``-version`` 确认动态库齐全可用。
    """
    if os.name == "nt" and not name.lower().endswith(".exe"):
        return None
    for candidate in (_SERVER_BIN_DIR / name,):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            try:
                proc = subprocess.run(
                    [str(candidate), "-version"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                if proc.returncode == 0:
                    return str(candidate)
            except (OSError, subprocess.SubprocessError):
                continue
    return None


def _known_install_binary(name: str) -> str | None:
    """PATH 里没有时，再去常见安装目录找一次 ``ffmpeg`` / ``ffprobe``。

    Windows 上从官网下的 ffmpeg 解压包通常放在 ``D:\\ffmpeg\\ffmpeg-*\\bin``，
    默认不会进 PATH；只靠 ``shutil.which`` 会整体判定成「本机没有 ffmpeg」，
    连读取视频分辨率这种只读的事都做不了（发布列表的画幅 / 时长筛选就死在这）。
    """
    if os.name != "nt":
        return None
    exe = f"{name}.exe"
    override = os.environ.get(f"MW_{name.upper()}_PATH", "").strip()
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    for root in (Path("D:/ffmpeg"), Path("C:/ffmpeg"), Path.home() / "ffmpeg"):
        try:
            if not root.is_dir():
                continue
            candidates.extend(sorted(root.glob(f"ffmpeg*/**/bin/{name}*.exe"), reverse=True))
            candidates.extend(sorted(root.glob(f"*/bin/{name}*.exe"), reverse=True))
        except OSError:
            continue
    for candidate in candidates:
        try:
            if candidate.is_file() and candidate.name.lower() == exe:
                return str(candidate)
        except OSError:
            continue
    return None


@functools.lru_cache(maxsize=1)
def ffmpeg_path() -> str | None:
    """返回内置或本机 ffmpeg 可执行文件路径，优先使用项目/App 内置 server/bin/ffmpeg"""
    env_override = os.environ.get("MW_FFMPEG_PATH", "").strip()
    if env_override and os.path.isfile(env_override) and os.access(env_override, os.X_OK):
        return env_override
    bundled = _bundled_binary("ffmpeg")
    if bundled:
        return bundled
    return shutil.which("ffmpeg") or _known_install_binary("ffmpeg")


@functools.lru_cache(maxsize=1)
def ffprobe_path() -> str | None:
    """返回内置或本机 ffprobe 可执行文件路径，优先使用项目/App 内置 server/bin/ffprobe"""
    bundled = _bundled_binary("ffprobe")
    if bundled:
        return bundled
    return shutil.which("ffprobe") or _known_install_binary("ffprobe")


def is_available() -> bool:
    """本机是否具备 ffmpeg"""
    return ffmpeg_path() is not None


SOFTWARE_ENCODER = "libopenh264"
SOFTWARE_ENCODERS = ("libx264", "libopenh264")
HARDWARE_ENCODERS = ("h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox")

# 质量目标对齐 libx264 的 crf 22；硬件编码器没有 crf，用各自的恒定质量或码率参数
_ENCODER_ARGS = {
    "h264_nvenc": [
        "-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq",
        "-rc", "vbr", "-cq", "22", "-b:v", "0",
    ],
    "h264_qsv": ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "22"],
    "h264_amf": [
        "-c:v", "h264_amf", "-quality", "balanced",
        "-rc", "cqp", "-qp_i", "22", "-qp_p", "22",
    ],
    "h264_videotoolbox": ["-c:v", "h264_videotoolbox", "-allow_sw", "1", "-b:v", "2500k"],
    "libx264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"],
    "libopenh264": ["-c:v", "libopenh264", "-b:v", "2500k"],
}


def encoder_args(encoder: str) -> list[str]:
    """返回指定 H.264 编码器的 ffmpeg 参数"""
    return list(_ENCODER_ARGS.get(encoder, _ENCODER_ARGS[SOFTWARE_ENCODER]))


def _probe_encoder(executable: str, encoder: str) -> bool:
    """试编一帧，确认编码器在本机真能初始化"""
    cmd = [
        executable, "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
        "-frames:v", "1", "-pix_fmt", "yuv420p", *encoder_args(encoder), "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


@functools.lru_cache(maxsize=1)
def video_encoder() -> str:
    """返回本机真正可用的 H.264 编码器，优先硬件编码。

    ``ffmpeg -encoders`` 只是编译期列表：没有对应显卡、核显被屏蔽、驱动版本不够时
    照样列出 nvenc/qsv/amf，直到真正初始化才报错，所以逐个试编一帧。
    """
    executable = ffmpeg_path()
    if not executable:
        return SOFTWARE_ENCODER
    for name in HARDWARE_ENCODERS:
        if _probe_encoder(executable, name):
            logger.info("[ffmpeg] 使用硬件编码器 %s", name)
            return name
    for sw_name in SOFTWARE_ENCODERS:
        if _probe_encoder(executable, sw_name):
            logger.info("[ffmpeg] 无可用硬件编码器，使用软件编码器 %s", sw_name)
            return sw_name
    logger.info("[ffmpeg] 无可用硬件编码器，使用 %s", SOFTWARE_ENCODER)
    return SOFTWARE_ENCODER


async def merge_audio_video(
    video_path: Path,
    audio_path: Path,
    output_path: Path,
    timeout: float = DEFAULT_MERGE_TIMEOUT,
) -> None:
    """把独立的视频轨与音频轨无损封装成 mp4。

    必须使用 ``asyncio.create_subprocess_exec``：爬虫的采集与评论任务跑在同一个
    事件循环上，同步的 ``subprocess.run`` 会阻塞整个循环数十秒。

    :raises MediaDownloadError: ffmpeg 不存在、超时或返回非 0
    """
    executable = ffmpeg_path()
    if not executable:
        raise MediaDownloadError("本机缺少音视频合并组件，无法合并音视频")

    process = await asyncio.create_subprocess_exec(
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-ac",
        "2",
        "-ar",
        "44100",
        "-movflags",
        "+faststart",
        str(output_path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.wait()
        raise MediaDownloadError(f"音视频合并超时（{timeout}s）") from exc
    except BaseException:
        # 外部取消（Ctrl-C / 任务被 abort）不会走上面的超时分支，
        # 这里必须显式回收子进程，否则 ffmpeg 会变成孤儿继续跑满整个编解码任务
        if process.returncode is None:
            process.kill()
            # 等待子进程真正退出：否则 transport 会留到事件循环关闭后才被 GC 并报错。
            # 取消状态下这个 await 可能再次被取消，吞掉即可，原始异常照常抛出
            with contextlib.suppress(BaseException):
                await process.wait()
        raise

    if process.returncode != 0:
        detail = stderr.decode("utf-8", errors="replace")[-500:] if stderr else ""
        raise MediaDownloadError(f"音视频合并失败（退出码 {process.returncode}）: {detail}")

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise MediaDownloadError("音视频合并产物为空")

    logger.info(
        "[merge_audio_video] 合流完成: %s (%d bytes)",
        output_path.name,
        output_path.stat().st_size,
    )
