# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""N_m3u8DL-RE 流媒体下载器封装（HLS ``.m3u8`` / DASH ``.mpd``）。

与 ``server/media_downloader/ffmpeg.py`` 保持一致的二进制查找策略：
``MW_M3U8DL_PATH`` → ``server/bin/`` → ``apple_client/sidecar_dist/bin/`` → 系统 ``PATH``。
Windows 上仅接受 ``.exe`` 内置二进制并用 ``--version`` 校验可执行性。
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit

logger = logging.getLogger("media-workbench.media_downloader.m3u8dl")

_SERVER_BIN_DIR = Path(__file__).resolve().parent.parent / "bin"
_SIDECAR_BIN_DIR = Path(__file__).resolve().parents[2] / "apple_client" / "sidecar_dist" / "bin"

_PROGRESS_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_PROGRESS_SPEED_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|KiB|MiB|GiB)/s", re.IGNORECASE)
_UNIT_MULT = {
    "b": 1,
    "kb": 1000,
    "kib": 1024,
    "mb": 1000**2,
    "mib": 1024**2,
    "gb": 1000**3,
    "gib": 1024**3,
}
_OUTPUT_SUFFIXES = (".mp4", ".mkv", ".ts", ".flv", ".mov")


def _binary_names() -> tuple[str, ...]:
    if os.name == "nt":
        return ("N_m3u8DL-RE.exe", "n_m3u8dl_re.exe")
    return ("N_m3u8DL-RE", "n_m3u8dl_re")


def _bundled_binary() -> Optional[str]:
    names = _binary_names()
    for base in (_SERVER_BIN_DIR, _SIDECAR_BIN_DIR):
        for name in names:
            if os.name == "nt" and not name.lower().endswith(".exe"):
                continue
            cand = base / name
            if not cand.is_file() or not os.access(cand, os.X_OK):
                continue
            try:
                proc = subprocess.run(
                    [str(cand), "--version"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                if proc.returncode == 0:
                    return str(cand)
            except (OSError, subprocess.SubprocessError):
                continue
    return None


def is_m3u8dl_enabled() -> bool:
    if os.environ.get("MW_DISABLE_M3U8DL", "").strip() == "1":
        return False
    try:
        from api.services import engine_settings

        return bool(engine_settings.get_settings().get("m3u8dl_enabled", True))
    except Exception:
        return True


@functools.lru_cache(maxsize=1)
def m3u8dl_path() -> Optional[str]:
    """返回可用的 ``N_m3u8DL-RE`` 可执行文件路径；未安装时返回 ``None``。"""
    override = os.environ.get("MW_M3U8DL_PATH", "").strip()
    if not override:
        try:
            from api.services import engine_settings

            override = str(engine_settings.get_settings().get("m3u8dl_path") or "").strip()
        except Exception:
            override = ""
    if override and os.path.isfile(override):
        if os.name != "nt" or override.lower().endswith(".exe"):
            return override
    bundled = _bundled_binary()
    if bundled:
        return bundled
    for name in ("N_m3u8DL-RE", "n_m3u8dl_re"):
        found = shutil.which(name)
        if found:
            return found
    return None


def is_stream_manifest_url(url: str) -> bool:
    """判断 URL 是否指向 HLS (``.m3u8``) 或 DASH (``.mpd``) 播放清单。"""
    if not url or not isinstance(url, str):
        return False
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return path.endswith(".m3u8") or path.endswith(".mpd") or ".m3u8" in path or ".mpd" in path


def build_m3u8dl_command(
    url: str,
    *,
    save_dir: Path | str,
    save_name: str,
    tmp_dir: Optional[Path | str] = None,
    headers: Optional[Dict[str, str]] = None,
    proxy: str = "",
    thread_count: int = 8,
    ffmpeg_bin: Optional[str] = None,
    binary_path: Optional[str] = None,
) -> List[str]:
    """构建 ``N_m3u8DL-RE`` 命令行参数列表。"""
    exe = binary_path or m3u8dl_path() or "N_m3u8DL-RE"
    cmd: List[str] = [
        exe,
        url,
        "--save-dir",
        str(save_dir),
        "--save-name",
        str(save_name),
        "-M",
        "format=mp4",
        "--auto-select",
        "--thread-count",
        str(max(1, int(thread_count or 8))),
        "--no-log",
    ]
    if tmp_dir:
        cmd.extend(["--tmp-dir", str(tmp_dir)])
    if headers:
        for key, value in headers.items():
            k = str(key or "").strip()
            v = str(value or "").strip()
            if k and v:
                cmd.extend(["-H", f"{k}: {v}"])
    if proxy and proxy.strip():
        cmd.extend(["--custom-proxy", proxy.strip()])
    if ffmpeg_bin:
        cmd.extend(["--ffmpeg-binary-path", str(ffmpeg_bin)])
    return cmd


def parse_progress_line(line: str) -> Optional[Dict[str, float]]:
    """从 ``N_m3u8DL-RE`` 输出行解析进度百分比与字节速率。"""
    if not line:
        return None
    pct_match = _PROGRESS_PCT_RE.search(line)
    if not pct_match:
        return None
    try:
        percent = max(0.0, min(100.0, float(pct_match.group(1))))
    except ValueError:
        return None
    speed_bps = 0.0
    speed_match = _PROGRESS_SPEED_RE.search(line)
    if speed_match:
        try:
            num = float(speed_match.group(1))
            unit = speed_match.group(2).lower()
            speed_bps = num * _UNIT_MULT.get(unit, 1)
        except ValueError:
            speed_bps = 0.0
    return {"percent": percent, "speed_bps": speed_bps}


def _locate_output(save_dir: Path, save_name: str) -> Optional[Path]:
    for suffix in _OUTPUT_SUFFIXES:
        cand = save_dir / f"{save_name}{suffix}"
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    matches = [
        p
        for p in save_dir.glob(f"{save_name}*")
        if p.is_file() and p.suffix.lower() in _OUTPUT_SUFFIXES and p.stat().st_size > 0
    ]
    if matches:
        matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return matches[0]
    return None


async def download_stream(
    url: str,
    *,
    save_dir: Path | str,
    save_name: str,
    tmp_dir: Optional[Path | str] = None,
    headers: Optional[Dict[str, str]] = None,
    proxy: str = "",
    thread_count: int = 8,
    ffmpeg_bin: Optional[str] = None,
    on_progress: Optional[Callable[[float, float], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    should_pause: Optional[Callable[[], bool]] = None,
    cancel_exc: type[BaseException] = asyncio.CancelledError,
    pause_exc: type[BaseException] = InterruptedError,
) -> Path:
    """调用 ``N_m3u8DL-RE`` 下载并合流 HLS/DASH 清单，返回成品文件路径。"""
    exe = m3u8dl_path()
    if not exe:
        raise FileNotFoundError("未找到 N_m3u8DL-RE 可执行文件")

    out_dir = Path(save_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_m3u8dl_command(
        url,
        save_dir=out_dir,
        save_name=save_name,
        tmp_dir=tmp_dir,
        headers=headers,
        proxy=proxy,
        thread_count=thread_count,
        ffmpeg_bin=ffmpeg_bin,
        binary_path=exe,
    )

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    tail_lines: List[str] = []
    try:
        assert proc.stdout is not None
        while True:
            if should_cancel and should_cancel():
                proc.terminate()
                await proc.wait()
                raise cancel_exc()
            if should_pause and should_pause():
                proc.terminate()
                await proc.wait()
                raise pause_exc()
            try:
                raw = await asyncio.wait_for(proc.stdout.readline(), timeout=0.5)
            except asyncio.TimeoutError:
                if proc.returncode is not None:
                    break
                continue
            if not raw:
                break
            text = raw.decode("utf-8", errors="ignore").strip()
            if not text:
                continue
            tail_lines.append(text)
            if len(tail_lines) > 20:
                tail_lines.pop(0)
            if on_progress:
                parsed = parse_progress_line(text)
                if parsed is not None:
                    on_progress(parsed["percent"], parsed["speed_bps"])
        rc = await proc.wait()
    except BaseException:
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        raise

    if rc != 0:
        detail = " | ".join(tail_lines[-3:]) if tail_lines else f"exit={rc}"
        raise RuntimeError(f"N_m3u8DL-RE 下载失败 (code={rc}): {detail}")

    output = _locate_output(out_dir, save_name)
    if output is None:
        raise RuntimeError("N_m3u8DL-RE 已退出但未找到输出文件")
    return output
