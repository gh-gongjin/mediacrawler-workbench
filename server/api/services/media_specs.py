# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""素材规格索引：下载落盘后异步 ffprobe，列表查询只读索引。

设计目标（对应「列表首屏不该现探 1500 条」）：

- **写入时机**：文件下载完成（爬虫媒体下载、链接下载）后立刻投递一条后台任务，
  由独立 daemon 线程执行 ffprobe 并写入 ``.runtime/media_specs.json``；
  调用方只做 ``queue.put``，不合任何 ffprobe、不等 IO，所以下载主流程不被阻塞。
- **读取时机**：素材库 / 高光燃剪 / 视频生成列列表时按「路径 + mtime + size」
  查这份索引；命中直接用，不命中就把该文件排进后台队列，本次先返回 0，下次刷新
  即有值——查询路径上不出现同步子进程。
- **失效条件**：文件重下或被替换（mtime/size 变化）自然换成新 key，旧条目不会被误用；
  清理只保留最近 ``MAX_ENTRIES`` 条，避免索引无限膨胀。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import paths
from media_downloader.ffmpeg import ffprobe_path

_LOGGER = logging.getLogger(__name__)

INDEX_FILENAME = "media_specs.json"
MAX_ENTRIES = 5000
# 后台一次只跑一条：下载刚结束时磁盘正忙，抢 IO 会拖慢正在写的下一批文件
WORKER_COUNT = 1
PROBE_TIMEOUT = 20
FLUSH_INTERVAL = 2.0
MEDIA_SUFFIXES = {
    ".mp4",
    ".mov",
    ".mkv",
    ".webm",
    ".m4v",
    ".flv",
    ".avi",
    ".ts",
    ".mp3",
    ".m4a",
    ".wav",
    ".aac",
    ".flac",
    ".ogg",
    ".opus",
    ".wma",
}

_lock = threading.RLock()
_cache: Optional[Dict[str, Dict[str, Any]]] = None
_WAKE = object()
_queue: "queue.Queue[Any]" = queue.Queue()
_pending: set[str] = set()
_worker_started = False
_warm_started = False
_dirty = False
_last_flush = 0.0


def _index_path() -> Path:
    # 现读 DATA_HOME：数据目录运行时可变，且测试会把 DATA_HOME 指到临时目录，
    # 用模块级 RUNTIME_DIR 会写脏真实索引
    return Path(paths.DATA_HOME) / ".runtime" / INDEX_FILENAME


def _key_of(path: Path, stat: Optional[os.stat_result] = None) -> Optional[str]:
    """索引键：绝对路径 + mtime + size。

    这里刻意用 ``abspath`` 而不是 ``Path.resolve()``：resolve 在 Windows 上会真的
    去查文件系统，1500 条素材光拼 key 就要三秒多，全砸在列表请求里。
    """
    try:
        stat = stat or path.stat()
    except OSError:
        return None
    return f"{os.path.abspath(str(path))}|{stat.st_mtime:.3f}|{stat.st_size}"


def _load() -> Dict[str, Dict[str, Any]]:
    global _cache
    if _cache is not None:
        return _cache
    entries: Dict[str, Dict[str, Any]] = {}
    try:
        with open(_index_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        raw = data.get("items") if isinstance(data, dict) else None
        if isinstance(raw, dict):
            entries = {str(k): v for k, v in raw.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError):
        entries = {}
    _cache = entries
    return _cache


def _flush(force: bool = False) -> None:
    """把内存索引落盘；默认 2 秒节流，只在后台线程里调用。"""
    global _dirty, _last_flush
    now = time.monotonic()
    with _lock:
        if not _dirty:
            return
        if not force and now - _last_flush < FLUSH_INTERVAL:
            return
        if len(_cache or {}) > MAX_ENTRIES:
            # 只保留最近写入的一批，旧文件重下时会重新探测
            keep = list(_cache.items())[-MAX_ENTRIES:]
            _cache.clear()
            _cache.update(keep)
        payload = {"version": 1, "items": dict(_cache or {})}
        _dirty = False
        _last_flush = now
    path = _index_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 临时名带 pid：桌面端重启时会短暂并存两个服务进程，共用一个 .tmp
        # 会写坏 JSON（写坏后整个索引被当成空，得从头重探）
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as exc:
        _LOGGER.warning("media_specs 落盘失败：%s", type(exc).__name__)
        with _lock:
            _dirty = True


def spec_for(path: Path | str) -> Dict[str, Any]:
    """读一条规格；索引里没有就返回空字典（不会触发 ffprobe）。"""
    target = Path(path)
    with _lock:
        cache = _load()
        key = _key_of(target)
        cached = cache.get(key) if key else None
    return dict(cached) if isinstance(cached, dict) else {}


def put(path: Path | str, info: Dict[str, Any]) -> None:
    """把一次探测结果写进索引（内存立即生效，落盘由后台线程节流完成）。"""
    if not isinstance(info, dict) or not info:
        return
    global _dirty
    target = Path(path)
    key = _key_of(target)
    if not key:
        return
    clean = {
        "duration": round(float(info.get("duration") or 0), 2),
        "size": int(info.get("size") or 0),
        "width": int(info.get("width") or 0),
        "height": int(info.get("height") or 0),
        "fps": round(float(info.get("fps") or 0), 3),
        "fps_expr": str(info.get("fps_expr") or ""),
        "vcodec": str(info.get("vcodec") or ""),
        "pix_fmt": str(info.get("pix_fmt") or ""),
        "time_base": str(info.get("time_base") or ""),
        "has_audio": bool(info.get("has_audio")),
        "acodec": str(info.get("acodec") or ""),
        "sample_rate": int(info.get("sample_rate") or 0),
        "channels": int(info.get("channels") or 0),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    with _lock:
        cache = _load()
        cache[key] = clean
        _dirty = True
    _ensure_worker()
    _queue.put(_WAKE)


def schedule(path: Path | str, refresh: bool = False) -> None:
    """把文件排进后台探测队列；本函数不做任何 IO 阻塞，可随时调用。

    ``refresh=True`` 用于「索引里已有条目但字段不全」的补探（例如从旧高光缓存
    迁过来的条目只有宽高时长），否则已存在的键会被直接跳过。
    """
    target = Path(path)
    if target.suffix.lower() not in MEDIA_SUFFIXES:
        return
    try:
        stat = target.stat()
    except OSError:
        return
    key = _key_of(target, stat)
    if not key:
        return
    with _lock:
        cache = _load()
        if key in _pending:
            return
        if not refresh and key in cache:
            return
        _pending.add(key)
    _ensure_worker()
    _queue.put(target)


def schedule_many(paths_in: Iterable[Path | str], refresh: bool = False) -> None:
    for item in paths_in:
        schedule(item, refresh=refresh)


def warm_library() -> None:
    """一次性把素材目录里还没规格的文件排进后台队列（进程内只跑一次）。

    只负责入队：真正 ffprobe 在 daemon 线程里串行做，开列表不会等它。用途是
    把「下载落盘钩子」上线前已经存在的存量素材补进索引。
    """
    global _warm_started
    with _lock:
        if _warm_started:
            return
        _warm_started = True

    def walk() -> None:
        root = paths.DATA_DIR
        try:
            for current, _dirs, files in os.walk(root):
                for name in files:
                    if Path(name).suffix.lower() in MEDIA_SUFFIXES:
                        schedule(Path(current) / name)
        except OSError as exc:
            _LOGGER.warning("media_specs 预热扫描失败：%s", type(exc).__name__)

    threading.Thread(target=walk, name="media-specs-warm", daemon=True).start()


def probe_file(path: Path) -> Dict[str, Any]:
    """同步探测一次（只允许后台线程/测试使用，列表路径禁止调用）。

    字段与 ``video_compose`` 的探测条目对齐，高光列表只用 duration/width/height，
    视频生成还能直接用上 vcodec/pix_fmt/fps_expr 等，避免二次探测。
    """
    ffprobe = ffprobe_path()
    if not ffprobe:
        return {}
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,"
        "pix_fmt,time_base,sample_rate,channels:format=duration,size",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=PROBE_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if result.returncode != 0:
        return {}
    try:
        payload = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
    except json.JSONDecodeError:
        return {}
    streams = payload.get("streams") if isinstance(payload, dict) else None
    fmt = payload.get("format") if isinstance(payload, dict) else {}
    fmt = fmt if isinstance(fmt, dict) else {}
    video: Dict[str, Any] = {}
    audio: Dict[str, Any] = {}
    for stream in streams or []:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") == "video" and not video:
            video = stream
        elif stream.get("codec_type") == "audio" and not audio:
            audio = stream
    fps_expr = str(video.get("avg_frame_rate") or "")
    fps = _fps_value(fps_expr)
    if fps <= 0:
        fps_expr = str(video.get("r_frame_rate") or "")
        fps = _fps_value(fps_expr)
    try:
        duration = float(fmt.get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    try:
        size = int(fmt.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return {
        "duration": round(duration, 2),
        "size": size,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": fps,
        "fps_expr": fps_expr,
        "vcodec": str(video.get("codec_name") or ""),
        "pix_fmt": str(video.get("pix_fmt") or ""),
        "time_base": str(video.get("time_base") or ""),
        "has_audio": bool(audio),
        "acodec": str(audio.get("codec_name") or ""),
        "sample_rate": int(audio.get("sample_rate") or 0),
        "channels": int(audio.get("channels") or 0),
    }


def _fps_value(expr: str) -> float:
    if "/" not in str(expr):
        try:
            return round(float(expr), 3)
        except (TypeError, ValueError):
            return 0.0
    try:
        num, den = str(expr).split("/", 1)
        denominator = float(den)
        return round(float(num) / denominator, 3) if denominator else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _ensure_worker() -> None:
    global _worker_started
    with _lock:
        if _worker_started:
            return
        _worker_started = True
    thread = threading.Thread(target=_worker_loop, name="media-specs-probe", daemon=True)
    thread.start()


def _worker_loop() -> None:
    while True:
        try:
            item = _queue.get(timeout=1.0)
        except queue.Empty:
            _flush()
            continue
        if item is _WAKE:
            _flush()
            continue
        key = _key_of(item)
        try:
            info = probe_file(item)
            if info:
                put(item, info)
        except Exception as exc:  # noqa: BLE001 - 后台任务任何异常都不能带崩进程
            _LOGGER.warning("media_specs 探测失败 %s: %s", item.name, type(exc).__name__)
        finally:
            if key:
                with _lock:
                    _pending.discard(key)
        _flush()
