# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""语音合成链路上多个模块共用的小工具：时间、下载状态、切句、路径口径。"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import paths

SENTENCE_END = "。！？；!?;"
MAX_SENTENCE_CHARS = 60
MAX_SENTENCE_ASCII = 120


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def idle_download(
    status: str = "idle",
    progress: int = 0,
    bytes: int = 0,
    expected: int = 0,
    message: str = "",
    error: str = "",
    started_at: str = "",
    finished_at: str = "",
) -> Dict[str, Any]:
    return {
        "status": status,
        "progress": progress,
        "bytes": bytes,
        "expected_bytes": expected,
        "message": message,
        "error": error or None,
        "started_at": started_at or None,
        "finished_at": finished_at or None,
    }


def dir_bytes(folder: Path) -> int:
    total = 0
    for current, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += (Path(current) / name).stat().st_size
            except OSError:
                continue
    return total


def display_path(path: Path) -> str:
    """对外用 ``data/…`` 形式，和素材库 ``local_path`` 同一套口径。"""
    try:
        relative = Path(path).resolve().relative_to(Path(paths.DATA_HOME).resolve())
    except (OSError, ValueError):
        return Path(path).as_posix()
    parts = relative.parts
    if parts and parts[0] == "data":
        return Path(*parts).as_posix()
    return (Path("data") / relative).as_posix()


def _limit(chunk: str) -> List[str]:
    """超长句按逗号再切一刀，避免一段长文让韵律漂移。"""
    limit = MAX_SENTENCE_ASCII if chunk.isascii() else MAX_SENTENCE_CHARS
    if len(chunk) <= limit:
        return [chunk]
    pieces: List[str] = []
    buffer = ""
    for part in re.split(r"(?<=[，,、：:])", chunk):
        if not part:
            continue
        if buffer and len(buffer) + len(part) > limit:
            pieces.append(buffer)
            buffer = part
        else:
            buffer += part
    if buffer:
        pieces.append(buffer)
    # 仍然超长（没有标点）就硬切
    result: List[str] = []
    for piece in pieces:
        while len(piece) > limit:
            result.append(piece[:limit])
            piece = piece[limit:]
        if piece:
            result.append(piece)
    return result


def split_sentences(text: str) -> List[str]:
    """按句末标点切句，标点跟着留在句尾（合成时停顿更自然）。"""
    body = (text or "").strip()
    if not body:
        return []
    chunks = re.split(rf"(?<=[{re.escape(SENTENCE_END)}])", body)
    sentences: List[str] = []
    for chunk in chunks:
        cleaned = chunk.strip()
        if not cleaned:
            continue
        sentences.extend(_limit(cleaned))
    return sentences
