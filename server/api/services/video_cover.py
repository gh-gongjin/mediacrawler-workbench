# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""封面兜底：识别纯黑封面，并从本地视频里抽一帧当封面。

两种情况会让作品卡片只剩黑块：

- 平台下发的封面本身就是纯黑图（抖音个别作品远端重新下载字节完全一致）；
- 图集作品在本地索引里没有封面，接口退回去用记录里的远端签名地址，过期后取不到图。

两者都能从已下载到本地的媒体里拿到一张能看的图：图集用首图，视频抽一帧。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import threading
from pathlib import Path
from typing import Optional

import paths
from media_downloader.ffmpeg import ffmpeg_path

# 抽帧要起 ffmpeg，列表一屏几十张同时缺封面时不能一次全放出去抢 CPU
FRAME_WORKERS = 2
_FRAME_SEMAPHORE = threading.Semaphore(FRAME_WORKERS)

# 纯黑判定：整体亮度很低，且几乎没有亮像素。纯黑图压缩后只有几 KB，
# 正常画面哪怕偏暗也会有一批亮像素，两个条件同时满足才判黑。
BLANK_LUMA = 28
BLANK_BRIGHT_RATIO = 0.01
# 纯黑图在有损/无损压缩格式下通常只有几 KB；超过该阈值直接判定非黑，免去批量列表的 Pillow 解码开销
BLANK_MAX_BYTES = 48 * 1024
_COMPRESSED_COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
_BLANK_CACHE: dict[tuple[str, int, int], bool] = {}
_BLANK_CACHE_MAX = 4096
_BLANK_LOCK = threading.Lock()

# 依次尝试的抽帧时间点；前面的帧若仍是黑的再往后找
FRAME_SEEKS = (1.0, 3.0, 6.0, 0.0)


def _frames_dir() -> Path:
    return paths.RUNTIME_DIR / "thumbs"


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _cache_name(kind: str, source: Path, stat_result: os.stat_result) -> str:
    digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:16]
    # mtime / size 进文件名：源文件被覆盖后 key 变了，不会命中旧帧
    return f"{kind}-{digest}-{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}.jpg"


def is_blank_cover(source: Path) -> bool:
    """封面整张接近纯黑时返回 True；解不开的图片按「不黑」处理。"""
    try:
        source = Path(source)
        stat_result = source.stat()
        if not source.is_file():
            return False
    except OSError:
        return False
    if (
        source.suffix.lower() in _COMPRESSED_COVER_EXTS
        and stat_result.st_size > BLANK_MAX_BYTES
    ):
        return False
    key = (str(source), stat_result.st_mtime_ns, stat_result.st_size)
    cached = _BLANK_CACHE.get(key)
    if cached is not None:
        return cached
    blank = analyse_blank(source)
    with _BLANK_LOCK:
        if len(_BLANK_CACHE) >= _BLANK_CACHE_MAX:
            _BLANK_CACHE.clear()
        _BLANK_CACHE[key] = blank
    return blank


def analyse_blank(source: Path) -> bool:
    """判黑本体（不读写缓存），抽帧时也要用它挑非黑的帧。"""
    try:
        from PIL import Image

        with Image.open(source) as image:
            # JPEG 走 DCT 缩放解码，1/8 尺寸只花一小部分时间，亮度分布不受影响
            image.draft("RGB", (128, 128))
            grey = image.convert("L")
            if grey.width > 64 or grey.height > 64:
                grey = grey.resize((64, 64))
            histogram = grey.histogram()
    except Exception:  # noqa: BLE001 - Pillow 解不开就按「不黑」处理
        return False
    total = sum(histogram)
    if not total:
        return False
    bright = sum(histogram[96:])
    mean = sum(value * count for value, count in enumerate(histogram)) / total
    return mean < BLANK_LUMA and bright / total < BLANK_BRIGHT_RATIO


def video_frame_cover(source: Path) -> Optional[Path]:
    """从视频里抽一帧存成 jpg 并返回路径，抽不出来时返回 None。"""
    try:
        source = Path(source)
        stat_result = source.stat()
        if not source.is_file():
            return None
    except OSError:
        return None
    target = _frames_dir() / _cache_name("frame", source, stat_result)
    if target.is_file():
        return target
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return None
    with _FRAME_SEMAPHORE:
        if target.is_file():
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        candidates: list[Path] = []
        try:
            chosen: Optional[Path] = None
            for index, seek in enumerate(FRAME_SEEKS):
                temp = target.with_name(f"{target.stem}.{os.getpid()}.{index}.part.jpg")
                candidates.append(temp)
                cmd = [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-ss",
                    f"{seek:.2f}",
                    "-i",
                    str(source),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=480:-2",
                    "-q:v",
                    "4",
                    str(temp),
                ]
                try:
                    result = subprocess.run(
                        cmd, capture_output=True, timeout=60, creationflags=_flags()
                    )
                except (OSError, subprocess.SubprocessError):
                    return None
                if result.returncode != 0 or not temp.is_file() or temp.stat().st_size <= 0:
                    continue
                chosen = temp
                if not analyse_blank(temp):
                    break
            if chosen is None:
                return None
            # 全黑的视频（黑场开场之类）也留第一帧：总比远端签名地址过期后没图强
            os.replace(chosen, target)
            return target
        except OSError:
            return None
        finally:
            for temp in candidates:
                if temp.is_file():
                    try:
                        temp.unlink()
                    except OSError:
                        pass
