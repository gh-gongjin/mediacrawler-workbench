# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""模型权重的显式下载：流式落盘到 .part、断点续传、SHA256 校验后再改名。

OCR 与擦字两套权重共用这一份逻辑，避免两边对「已存在要不要重下」「下坏了
怎么清理」各写一套。下载只由用户的显式操作触发，任何识别/擦除请求都不走这里。

断点续传靠 HTTP Range：`.part` 有多少字节就从那里接着要（206），服务器不认
Range 时退回整份重下（200）。网络中断不再删 .part —— 那正是下次续传的起点；
只有校验不过（.part 与远端版本不一致）才丢掉重来。
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

Progress = Optional[Callable[[str, int, int], None]]

_CONTENT_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)
# 续传时让服务器别压缩码流：Content-Length 与磁盘字节必须一一对应
_IDENTITY = {"Accept-Encoding": "identity"}


class ModelDownloadError(Exception):
    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.detail = detail


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def part_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".part")


def partial_bytes(path: Path) -> int:
    """下载中的字节数算上 .part，前端轮询状态时进度才有变化。"""
    part = part_path(path)
    if path.is_file():
        return path.stat().st_size
    return part.stat().st_size if part.is_file() else 0


def has_partial(path: Path) -> bool:
    part = part_path(path)
    return not path.is_file() and part.is_file() and part.stat().st_size > 0


def _total_from(resp: Any, offset: int) -> int:
    """这次响应对应的「整份文件」字节数；拿不到就返回 0。"""
    match = _CONTENT_RANGE_RE.search(str(resp.headers.get("Content-Range") or ""))
    if match and match.group(3) != "*":
        return int(match.group(3))
    length = int(resp.headers.get("Content-Length") or 0)
    return length + offset if offset else length


def _resume_offset(part: Path) -> int:
    try:
        return part.stat().st_size if part.is_file() else 0
    except OSError:
        return 0


def download_files(
    target: Path,
    files: Iterable[Tuple[str, str, str]],
    progress: Progress = None,
) -> Path:
    """files 为（本地文件名, 下载地址, SHA256）三元组；已存在且校验通过则跳过。"""
    import requests

    target.mkdir(parents=True, exist_ok=True)
    for name, url, sha256 in files:
        path = target / name
        if path.is_file() and sha256_file(path) == sha256:
            continue
        part = part_path(path)
        # 最多两轮：第一轮从断点续，校验不过说明 .part 与远端不一致，第二轮整份重下
        for attempt in range(2):
            offset = _resume_offset(part)
            headers = dict(_IDENTITY)
            if offset:
                headers["Range"] = f"bytes={offset}-"
            try:
                with requests.get(
                    url, stream=True, timeout=(10, 120), headers=headers
                ) as resp:
                    if offset and resp.status_code == 416:
                        # 区间越界：多半是本地已经下满，直接按完成校验
                        if sha256_file(part) == sha256:
                            part.replace(path)
                            break
                        part.unlink(missing_ok=True)
                        if attempt == 0:
                            continue
                        raise ModelDownloadError(
                            "模型校验失败", f"{name} 下载内容与预期不一致"
                        )
                    resp.raise_for_status()
                    if offset and resp.status_code != 206:
                        # 服务器不认 Range（返回 200 整份）：只能从头覆盖
                        offset = 0
                    total = _total_from(resp, offset)
                    if progress:
                        progress(name, offset, total)
                    with part.open("ab" if offset else "wb") as fh:
                        done = offset
                        for chunk in resp.iter_content(chunk_size=1024 * 256):
                            if not chunk:
                                continue
                            fh.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(name, done, total)
            except requests.RequestException as exc:
                # 网络断了也留着 .part：下次点「继续下载」从这里接着要
                raise ModelDownloadError("模型下载中断，可重试续传", str(exc)) from exc
            if sha256_file(part) != sha256:
                part.unlink(missing_ok=True)
                if attempt == 0:
                    continue
                raise ModelDownloadError(
                    "模型校验失败", f"{name} 下载内容与预期不一致"
                )
            part.replace(path)
            break
    return target


def _average_speed(samples: "deque[Tuple[float, int]]") -> float:
    if len(samples) < 2:
        return 0.0
    t0, d0 = samples[0]
    t1, d1 = samples[-1]
    elapsed = t1 - t0
    if elapsed <= 0.2:
        return 0.0
    return max(0.0, (d1 - d0) / elapsed)


class ProgressTracker:
    """把 download_files 的字节回调整理成前端直接能画的进度。

    回调只有 (文件名, 已下, 总字节)，速度/剩余时间/第几个文件都在这里算，
    两个模型服务共用同一份实现，避免各写一套算法。
    """

    def __init__(self, state: Dict[str, Any], file_total: int):
        self._state = state
        self._file_total = max(1, int(file_total or 1))
        self._file = ""
        self._index = 0
        self._samples: "deque[Tuple[float, int]]" = deque(maxlen=16)

    def __call__(self, name: str, done: int, total: int) -> None:
        now = time.monotonic()
        done = max(0, int(done))
        if name != self._file:
            self._file = name
            self._index += 1
            self._samples.clear()
        self._samples.append((now, done))
        total = max(0, int(total or 0))
        speed = _average_speed(self._samples)
        percent = int(done * 100 / total) if total else 0
        eta = int(max(0, total - done) / speed) if total and speed > 0 else 0
        self._state.update(
            {
                "file": name,
                "file_index": self._index,
                "file_total": self._file_total,
                "done": done,
                "total": total,
                "percent": min(100, percent),
                "speed_bps": int(speed),
                "eta_seconds": eta,
                "resumable": True,
            }
        )
