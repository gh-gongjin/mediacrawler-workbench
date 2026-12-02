# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""素材封面缩略图：把原始封面缩成小尺寸 webp 缓存在 ``.runtime/thumbs``。

素材库一屏几十张封面，原图动辄几百 KB（实测 34 张共 2.6MB），列表只需要
480px 的图。缓存名带源文件的 mtime 与大小，封面被重新采集覆盖后旧图自然
失效；同一个源文件并发请求只渲染一次。
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
from contextlib import suppress
from pathlib import Path
from typing import Optional

import paths

THUMB_MAX_SIDE = 480
THUMB_QUALITY = 78
THUMBS_DIR_NAME = "thumbs"

_HEIF_READY = False
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def thumbs_dir() -> Path:
    return paths.RUNTIME_DIR / THUMBS_DIR_NAME


def _lock_for(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _target_for(source: Path, stat_result: os.stat_result) -> Path:
    digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:16]
    # mtime / size 都进文件名：源图被覆盖后 key 变了，不会命中旧缩略图
    return thumbs_dir() / f"{digest}-{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}.webp"


def _ensure_heif() -> None:
    global _HEIF_READY
    if _HEIF_READY:
        return
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except Exception:  # noqa: BLE001 - 没有 heif 插件时普通图片照常处理
        pass
    _HEIF_READY = True


def _render(source: Path) -> bytes:
    from PIL import Image, ImageOps

    _ensure_heif()
    with Image.open(source) as image:
        with suppress(EOFError):
            image.seek(0)
        image = ImageOps.exif_transpose(image)
        if image.mode in ("RGBA", "LA") or (
            image.mode == "P" and "transparency" in image.info
        ):
            image = image.convert("RGBA")
        else:
            image = image.convert("RGB")
        image.thumbnail((THUMB_MAX_SIDE, THUMB_MAX_SIDE), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", quality=THUMB_QUALITY, method=4)
        return buffer.getvalue()


def get_thumbnail(source: Path) -> Optional[Path]:
    """返回缩略图路径；源文件不存在或解不开图片时返回 None，由调用方回退原图。"""
    try:
        source = Path(source)
        stat_result = source.stat()
        if not source.is_file():
            return None
    except OSError:
        return None
    target = _target_for(source, stat_result)
    if target.is_file():
        return target
    with _lock_for(target.name):
        if target.is_file():
            return target
        try:
            data = _render(source)
        except Exception:  # noqa: BLE001 - Pillow 解不开就交给前端用原图
            return None
        if not data:
            return None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f"{target.stem}.{os.getpid()}.tmp")
            temp.write_bytes(data)
            os.replace(temp, target)
        except OSError:
            with suppress(OSError):
                temp.unlink()
            return None
    return target


def prune_stale() -> int:
    """每个源文件只留最新一张缩略图，返回删掉的旧图数量。

    只在启动预热这类批量入口调用一次：写图时逐个清理要扫全目录，图片一多
    就是平方级的目录读。
    """
    directory = thumbs_dir()
    try:
        entries = [
            item for item in directory.iterdir() if item.is_file() and item.suffix == ".webp"
        ]
    except OSError:
        return 0
    newest: dict[str, tuple[int, Path]] = {}
    removed = 0
    for entry in entries:
        prefix = entry.name.split("-", 1)[0]
        try:
            mtime_ns = entry.stat().st_mtime_ns
        except OSError:
            continue
        current = newest.get(prefix)
        if current is not None and current[0] >= mtime_ns:
            removed += _unlink(entry)
            continue
        if current is not None:
            removed += _unlink(current[1])
        newest[prefix] = (mtime_ns, entry)
    return removed


def _unlink(path: Path) -> int:
    try:
        path.unlink()
        return 1
    except OSError:
        return 0
