# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""去水印：delogo 抹掉固定位置的水印，视频按档位重新编码，图片直接另存新文件。

要点：
- 水印框按 0~1 比例记录，换分辨率后仍对得上；B 站有平台预设，其余平台给左上角默认框，
  用户可以在预览图上拖框修正。
- 来源分两类：链接下载任务（``download``）与素材库里的本地媒体文件（``material``）。
  视频会重编码成 mp4，图片沿用原格式输出，原片始终保留。
- 抹除用 ffmpeg ``delogo``（周围像素插值），比 AI 补全在本机上快几个数量级；
  台标这类固定位置的半透明细笔画，插值后的观感与 AI 补全没有肉眼差别。
- 编码档位来自实测：H.264 最快但体积翻倍，AV1 preset 9 CRF 40 体积基本不涨且 VMAF 92.7，
  同片比 preset 6 快约 2 倍，所以默认推荐 AV1 均衡档。图片没有编码档位，一次处理直接出结果。
- ffmpeg 是独立子进程，进度走 ``-progress pipe:1``；任务记录落盘，服务重启后
  跑完的成品会被收编，没跑完的标记为中断。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import functools
import hashlib
import json
import os
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlencode

from media_downloader.ffmpeg import encoder_args, ffmpeg_path, ffprobe_path, video_encoder
from paths import DATA_DIR, DOWNLOADS_DIR, RUNTIME_DIR
from tools import utils
from tools.console_decode import decode_console

from ..schemas.watermark import (
    WatermarkInspectResponse,
    WatermarkQualityOption,
    WatermarkRegion,
    WatermarkSourceKind,
    WatermarkTask,
    WatermarkTasksResponse,
)
from . import image_inpaint, notifications
from .link_download import LinkDownloadError, link_download_manager

TASKS_PATH = RUNTIME_DIR / "watermark_tasks.json"
PREVIEW_DIR = RUNTIME_DIR / "watermark_previews"
MATERIAL_OUTPUT_DIR = DOWNLOADS_DIR / "去水印"
RESTART_INTERRUPTED = "服务重启，处理已中断"
OUTPUT_SUFFIX = "-去水印"
PREVIEW_WIDTH = 960
PREVIEW_RATIO = 0.1
MAX_CONCURRENT = 1

_VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".ts", ".avi"}
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
_IMAGE_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
_COPYABLE_AUDIO = {"aac", "mp3", "alac"}

# speed = 编码耗时 / 视频时长，统一折算到 1920×1080@50fps；size_ratio = 成品体积 / 原片体积
_QUALITIES: Dict[str, Dict[str, Any]] = {
    "fast": {
        "label": "最快",
        "codec": "H.264",
        "detail": "veryfast · CRF 21",
        "v_args": [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-pix_fmt", "yuv420p",
        ],
        "size_ratio": 1.9,
        "speed": 0.27,
    },
    "balanced": {
        "label": "均衡",
        "codec": "AV1",
        "detail": "preset 9 · CRF 40",
        "v_args": [
            "-c:v", "libsvtav1", "-preset", "9", "-crf", "40",
            "-pix_fmt", "yuv420p",
        ],
        "size_ratio": 0.96,
        "speed": 0.75,
    },
    "small": {
        "label": "更小",
        "codec": "AV1",
        "detail": "preset 9 · CRF 44",
        "v_args": [
            "-c:v", "libsvtav1", "-preset", "9", "-crf", "44",
            "-pix_fmt", "yuv420p",
        ],
        "size_ratio": 0.81,
        "speed": 0.80,
    },
}

# 平台预设按 1920×1080 量出来的像素框：(x, y, w, h)
_PRESETS: Dict[str, Tuple[int, int, int, int]] = {
    "bilibili.com": (22, 12, 342, 92),
}
_DEFAULT_BOX = (22, 12, 346, 92)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    return (urlsplit(str(url or "")).hostname or "").lower()


def _preset_box(url: str) -> Optional[Tuple[int, int, int, int]]:
    host = _host(url)
    for suffix, box in _PRESETS.items():
        if host == suffix or host.endswith(f".{suffix}"):
            return box
    return None


@dataclass
class _Media:
    path: Path
    media_kind: str
    title: str
    url: str = ""
    download_id: str = ""
    entry_hint: str = "web"
    thumbnail: str = ""


def _media_kind(suffix: str) -> str:
    suffix = suffix.lower()
    if suffix in _VIDEO_SUFFIXES:
        return "video"
    if suffix in _IMAGE_SUFFIXES:
        return "image"
    raise WatermarkError("只支持视频和图片去水印", status_code=400)


def _material_title(path: Path) -> str:
    """素材目录里的文件常叫 video.mp4 / cover.jpg，用所在目录名更能说明是哪个作品。"""
    stem = path.stem
    parent = path.parent.name
    if parent and stem.lower() in ("video", "video-durl", "image", "img", "cover", "thumb"):
        return parent
    return stem


def _source_cover_path(path: Path) -> Optional[Path]:
    if not path.is_file():
        return None
    if path.suffix.lower() in _IMAGE_SUFFIXES:
        return path
    try:
        images = sorted(
            item
            for item in path.parent.iterdir()
            if item.is_file() and item.suffix.lower() in _IMAGE_SUFFIXES
        )
    except OSError:
        return None
    for image in images:
        if image.stem.lower() == "cover":
            return image
    return images[0] if images else None


def _ratio_box(box: Tuple[int, int, int, int]) -> WatermarkRegion:
    x, y, w, h = box
    return WatermarkRegion(
        x=round(x / 1920, 6),
        y=round(y / 1080, 6),
        w=round(w / 1920, 6),
        h=round(h / 1080, 6),
    )


@functools.lru_cache(maxsize=4)
def _has_delogo_filter(executable: str) -> bool:
    try:
        res = subprocess.run(
            [executable, "-hide_banner", "-filters"],
            capture_output=True,
            timeout=10,
            creationflags=_flags(),
        )
        return " delogo " in decode_console(res.stdout)
    except Exception:
        return False


def _region_pixels(region: WatermarkRegion, width: int, height: int) -> Tuple[int, int, int, int]:
    """把 0~1 比例框换算为带 1px 邻域留白的像素框 (x, y, w, h)。"""
    x = max(1, min(int(round(region.x * width)), width - 3))
    y = max(1, min(int(round(region.y * height)), height - 3))
    w = max(2, int(round(region.w * width)))
    h = max(2, int(round(region.h * height)))
    w = min(w, width - x - 1)
    h = min(h, height - y - 1)
    return x, y, w, h


def _write_pgm_mask(buf: bytearray, width: int, height: int, task_id: str) -> Path:
    mask_path = Path(tempfile.gettempdir()) / f"mw_wm_mask_{task_id}.pgm"
    with open(mask_path, "wb") as handle:
        handle.write(f"P5\n{width} {height}\n255\n".encode("ascii"))
        handle.write(buf)
    return mask_path


def _write_removelogo_mask(
    regions: Sequence[WatermarkRegion], width: int, height: int, task_id: str
) -> Path:
    buf = bytearray(width * height)
    for region in regions:
        x, y, w, h = _region_pixels(region, width, height)
        row_fill = b"\xff" * w
        for row in range(y, y + h):
            start = row * width + x
            buf[start : start + w] = row_fill
    return _write_pgm_mask(buf, width, height, task_id)


def _extract_video_mask(
    source_path: Path,
    regions: Sequence[WatermarkRegion],
    width: int,
    height: int,
    task_id: str,
) -> Optional[Path]:
    """从视频多帧时序中值里提取静态水印笔画掩码，只抹除水印像素、保住框内背景。"""
    if not regions or not source_path.is_file():
        return None
    try:
        import cv2
        import numpy as np
    except Exception:  # noqa: BLE001
        return None

    cap = cv2.VideoCapture(str(source_path))
    if not cap.isOpened():
        return None
    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total_frames < 6:
            return None
        sample_count = min(10, max(5, total_frames // 30))
        indices = np.linspace(
            max(0, int(total_frames * 0.05)),
            max(1, int(total_frames * 0.95) - 1),
            num=sample_count,
            dtype=int,
        )
        frames: List[Any] = []
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
            ok, frame = cap.read()
            if ok and frame is not None and frame.shape[1] == width and frame.shape[0] == height:
                frames.append(frame)
        if len(frames) < 4:
            return None

        mask_full = np.zeros((height, width), dtype=np.uint8)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        refined_any = False
        for region in regions:
            x, y, w, h = _region_pixels(region, width, height)
            crops = np.stack([f[y : y + h, x : x + w] for f in frames], axis=0)
            # 时序中值把动态背景抹平，只留下固定位置的水印/台标
            med = np.median(crops, axis=0).astype(np.uint8)
            gray = cv2.cvtColor(med, cv2.COLOR_BGR2GRAY).astype(np.float32)
            # 局部高通 + Sobel 梯度联合定位水印笔画
            blur_bg = cv2.GaussianBlur(gray, (0, 0), 5.0)
            highpass = np.abs(gray - blur_bg)
            gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
            energy = np.maximum(highpass, np.hypot(gx, gy) * 0.5)
            thresh = max(10.0, float(energy.mean() + 1.1 * energy.std()))
            stroke = (energy >= thresh).astype(np.uint8) * 255
            stroke = cv2.dilate(stroke, kernel, iterations=1)
            fill_ratio = float(stroke.mean()) / 255.0
            if 0.04 <= fill_ratio <= 0.85:
                mask_full[y : y + h, x : x + w] = stroke
                refined_any = True
            else:
                mask_full[y : y + h, x : x + w] = 255
        if not refined_any:
            return None
        return _write_pgm_mask(bytearray(mask_full.tobytes()), width, height, task_id)
    except Exception as exc:  # noqa: BLE001
        utils.logger.debug(f"[Watermark] 精确掩码提取回退: {exc}")
        return None
    finally:
        cap.release()


def _removelogo_expr(mask_path: Path) -> str:
    escaped = mask_path.as_posix().replace("\\", "/").replace(":", "\\:")
    return f"removelogo=f='{escaped}'"


def _delogo_filter(
    regions: Sequence[WatermarkRegion],
    width: int,
    height: int,
    executable: str = "",
    task_id: str = "default",
) -> Tuple[str, Optional[Path]]:
    if len(regions) == 1 and (not executable or _has_delogo_filter(executable)):
        x, y, w, h = _region_pixels(regions[0], width, height)
        return f"delogo=x={x}:y={y}:w={w}:h={h}", None
    # 多水印框或内置 LGPL 版 ffmpeg（不含 GPL delogo）时，统一用 removelogo + PGM 掩码做邻域插值
    mask_path = _write_removelogo_mask(regions, width, height, task_id)
    return _removelogo_expr(mask_path), mask_path


def _frame_rate(value: str) -> float:
    if not value:
        return 0.0
    if "/" in value:
        num, _, den = value.partition("/")
        try:
            n = float(num)
            d = float(den)
        except ValueError:
            return 0.0
        return round(n / d, 3) if d else 0.0
    try:
        return round(float(value), 3)
    except ValueError:
        return 0.0


def _workload_scale(width: int, height: int, fps: float) -> float:
    pixels = max(1, width * height) * (fps or 25)
    return pixels / (1920 * 1080 * 50)


def _runtime_eta(task: Dict[str, Any], seconds: float, elapsed: float) -> int:
    duration = max(0.0, float(task.get("duration") or 0))
    processed = max(0.0, float(seconds))
    remaining = max(0.0, duration - processed)
    if remaining <= 0:
        return 0
    if processed >= 2 and elapsed > 0:
        return max(1, int(round(remaining * elapsed / processed)))
    config = _QUALITIES[str(task.get("quality") or "balanced")]
    scale = _workload_scale(
        int(task.get("width") or 0),
        int(task.get("height") or 0),
        float(task.get("fps") or 0),
    )
    return max(1, int(round(remaining * float(config["speed"]) * scale)))


class WatermarkError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class WatermarkManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._procs: Dict[str, asyncio.subprocess.Process] = {}
        self._runners: Dict[str, asyncio.Task] = {}
        self._probes: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT)
        self._load()

    # ------------------------------------------------------------------ 存储

    def _load(self) -> None:
        try:
            with open(TASKS_PATH, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, list):
            return
        for item in data:
            if not isinstance(item, dict) or not str(item.get("id") or "").strip():
                continue
            task_id = str(item["id"])
            item.pop("_cancel", None)
            item.pop("queue_position", None)
            if not item.get("source_ref"):
                # 旧记录只有 download_id，统一迁移到通用来源字段
                item["source_kind"] = "download"
                item["source_ref"] = str(item.pop("download_id", "") or "")
                item["media_kind"] = "video"
            item.pop("download_id", None)
            if item.get("status") in ("processing", "queued"):
                output = Path(str(item.get("output_path") or ""))
                part = Path(str(item.get("part_path") or ""))
                adopted = self._adopt_finished(item, output)
                if item.get("media_kind") == "image":
                    completed_part = part.is_file() and int(self._probe(part).get("width") or 0) > 0
                else:
                    part_duration = float(self._probe(part).get("duration") or 0) if part.is_file() else 0
                    expected = float(item.get("duration") or 0)
                    completed_part = part_duration > 1 and (
                        expected <= 1 or part_duration >= expected * 0.95
                    )
                if not adopted and completed_part:
                    # 重启前 ffmpeg 已经写完，只是没来得及改名
                    try:
                        output.unlink(missing_ok=True)
                        part.replace(output)
                        adopted = self._adopt_finished(item, output)
                    except OSError:
                        pass
                if not adopted:
                    item["status"] = "failed"
                    item["error"] = RESTART_INTERRUPTED
                    item["finished_at"] = item.get("finished_at") or _now()
                    with contextlib.suppress(OSError):
                        part.unlink()
            item.pop("part_path", None)
            self._tasks[task_id] = item

    def _adopt_finished(self, task: Dict[str, Any], output: Path) -> bool:
        """成品已在盘上且可播：直接把记录纠正为已完成。"""
        if not output.is_file():
            return False
        info = self._probe(output)
        if task.get("media_kind") == "image":
            if int(info.get("width") or 0) <= 0 or output.stat().st_size <= 0:
                return False
        else:
            seconds = float(info.get("duration") or 0)
            expected = float(task.get("duration") or 0)
            if seconds <= 1 or (expected > 1 and seconds < expected * 0.95):
                return False
        task["status"] = "completed"
        task["progress"] = 100
        task["eta_seconds"] = 0
        task["error"] = None
        task["output_size"] = output.stat().st_size
        task["finished_at"] = task.get("finished_at") or _now()
        self._register_output(task, output)
        utils.logger.info(f"[Watermark] 收编已完成的成品: {output.name}")
        return True

    def _persist(self) -> None:
        payload = [dict(task) for task in self._tasks.values()]
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(TASKS_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)

    def _task_regions(self, task: Dict[str, Any]) -> List[WatermarkRegion]:
        raw_list = task.get("regions")
        if isinstance(raw_list, list) and raw_list:
            return [WatermarkRegion(**item) for item in raw_list]
        return [
            WatermarkRegion(
                **(task.get("region") or _ratio_box(_DEFAULT_BOX).model_dump())
            )
        ]

    def _public(self, task: Dict[str, Any]) -> WatermarkTask:
        regions = self._task_regions(task)
        return WatermarkTask(
            id=task["id"],
            source_kind=task.get("source_kind") or "download",
            source_ref=task.get("source_ref") or "",
            media_kind=task.get("media_kind") or "video",
            title=task.get("title") or "",
            filename=task.get("filename") or "",
            quality=task.get("quality") or "balanced",
            region=regions[0],
            regions=regions,
            method=str(task.get("method") or ""),
            status=task.get("status") or "queued",
            progress=int(task.get("progress") or 0),
            eta_seconds=task.get("eta_seconds"),
            duration=float(task.get("duration") or 0),
            source_size=int(task.get("source_size") or 0),
            output_name=Path(str(task.get("output_path") or "")).name,
            output_size=task.get("output_size"),
            error=task.get("error"),
            created_at=task.get("created_at") or _now(),
            finished_at=task.get("finished_at"),
        )

    def list_tasks(
        self,
        source_kind: Optional[str] = None,
        source_ref: Optional[str] = None,
    ) -> WatermarkTasksResponse:
        tasks = sorted(
            self._tasks.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        if source_kind:
            tasks = [item for item in tasks if item.get("source_kind") == source_kind]
        if source_ref:
            tasks = [item for item in tasks if item.get("source_ref") == source_ref]
        return WatermarkTasksResponse(tasks=[self._public(item) for item in tasks])

    def get_task(self, task_id: str) -> WatermarkTask:
        return self._public(self._task_of(task_id))

    def _task_of(self, task_id: str) -> Dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise WatermarkError("处理任务不存在", status_code=404)
        return task

    # ------------------------------------------------------------------ 探测

    def _probe(self, path: Path) -> Dict[str, Any]:
        """ffprobe 结果按 (mtime, 大小) 缓存，轮询 inspect 时不再反复起进程。"""
        try:
            stat = path.stat()
        except OSError:
            return {}
        key = str(path.resolve())
        cached = self._probes.get(key)
        if cached and cached[0] == int(stat.st_mtime) and cached[1] == stat.st_size:
            return cached[2]
        probe = ffprobe_path()
        if not probe:
            return {}
        cmd = [
            probe, "-v", "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate:format=duration,size,bit_rate",
            "-of", "json", str(path),
        ]
        try:
            result = subprocess.run(
                cmd, capture_output=True, timeout=30, creationflags=_flags()
            )
            data = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            return {}
        video: Dict[str, Any] = {}
        audio: Dict[str, Any] = {}
        for stream in data.get("streams") or []:
            kind = stream.get("codec_type")
            if kind == "video" and not video:
                video = stream
            elif kind == "audio" and not audio:
                audio = stream
        fmt = data.get("format") or {}
        try:
            duration = float(video.get("duration") or fmt.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0.0
        info = {
            "duration": round(duration, 3),
            "width": int(video.get("width") or 0),
            "height": int(video.get("height") or 0),
            "fps": _frame_rate(str(video.get("avg_frame_rate") or "")),
            "video_codec": str(video.get("codec_name") or ""),
            "audio_codec": str(audio.get("codec_name") or ""),
            "size": int(fmt.get("size") or stat.st_size),
        }
        self._probes[key] = (int(stat.st_mtime), stat.st_size, info)
        return info

    def _preview_file(self, media: _Media) -> Path:
        digest = hashlib.md5(str(media.path.resolve()).encode("utf-8")).hexdigest()[:16]
        return PREVIEW_DIR / f"{media.media_kind}-{digest}.jpg"

    async def preview_path(self, source_kind: str, source_ref: str) -> Tuple[Path, str]:
        """预览图：视频取全片 10% 处一帧，图片直接给原图，前端在它上面画水印框。"""
        media = self._media(source_kind, source_ref)
        if media.media_kind == "image":
            return media.path, _IMAGE_MEDIA_TYPES[media.path.suffix.lower()]
        preview = self._preview_file(media)
        if preview.is_file() and preview.stat().st_size > 0:
            try:
                if preview.stat().st_mtime >= media.path.stat().st_mtime:
                    return preview, "image/jpeg"
            except OSError:
                pass
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise WatermarkError("缺少音视频处理组件，无法生成预览", status_code=500)
        info = self._probe(media.path)
        offset = max(0.0, info.get("duration", 0) * PREVIEW_RATIO)
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{offset:.2f}", "-i", str(media.path),
            "-frames:v", "1", "-vf", f"scale={PREVIEW_WIDTH}:-2",
            "-q:v", "3", str(preview),
        ]
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=_flags(),
            )
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=60)
        except (OSError, asyncio.TimeoutError) as exc:
            raise WatermarkError("生成预览失败", str(exc), status_code=500) from exc
        if process.returncode != 0 or not preview.is_file():
            raise WatermarkError(
                "生成预览失败",
                stderr.decode("utf-8", "ignore")[-500:],
                status_code=500,
            )
        return preview, "image/jpeg"

    # ------------------------------------------------------------------ 来源

    def _media(self, source_kind: str, source_ref: str) -> _Media:
        if source_kind == "download":
            try:
                path = link_download_manager.media_path(source_ref)
            except LinkDownloadError as exc:
                raise WatermarkError(exc.message, exc.detail, exc.status_code) from exc
            job = link_download_manager.job_dict(source_ref) or {}
            kind = _media_kind(path.suffix)
            return _Media(
                path=path,
                media_kind=kind,
                title=str(job.get("title") or path.stem),
                url=str(job.get("url") or ""),
                download_id=source_ref,
                entry_hint="web" if kind == "image" else "video",
                thumbnail=str(job.get("thumbnail") or ""),
            )
        if source_kind == "material":
            return self._material_media(source_ref)
        raise WatermarkError("未知的媒体来源", status_code=400)

    def _material_media(self, ref: str) -> _Media:
        raw = str(ref or "").strip()
        parts = Path(raw).parts
        if (
            not raw
            or raw.startswith(("/", "\\"))
            or Path(raw).is_absolute()
            or Path(raw).drive
            or ".." in parts
        ):
            raise WatermarkError("文件路径不合法", status_code=403)
        if parts and parts[0] == "data":
            raw = Path(*parts[1:]).as_posix()
        path = (DATA_DIR / raw).resolve()
        try:
            path.relative_to(DATA_DIR.resolve())
        except ValueError as exc:
            raise WatermarkError("文件路径不合法", status_code=403) from exc
        if not path.is_file():
            raise WatermarkError("文件已被移动或删除", status_code=404)
        kind = _media_kind(path.suffix)
        return _Media(
            path=path,
            media_kind=kind,
            title=_material_title(path),
            entry_hint="web" if kind == "image" else "video",
        )

    def _estimate(self, quality: str, size: int, duration: float, width: int, height: int, fps: float) -> WatermarkQualityOption:
        config = _QUALITIES[quality]
        scale = _workload_scale(width, height, fps)
        eta = max(8, int(round(duration * float(config["speed"]) * scale)))
        estimate = int(size * float(config["size_ratio"]))
        if quality != "fast":
            # 低码率源按比例估会偏低，AV1 实测码率下限约 0.014（更小档 0.012）bit/pixel
            bpp = 0.014 if quality == "balanced" else 0.012
            floor = int(duration * max(1, width * height) * (fps or 25) * bpp / 8)
            estimate = max(estimate, floor)
        detail = str(config["detail"])
        if quality == "fast":
            detail = "兼容性最好 · 体积约翻一倍"
        elif quality == "balanced":
            detail = "画质接近原片 · 体积基本不涨"
        else:
            detail = "时间差不多 · 体积再省 15%"
        return WatermarkQualityOption(
            id=quality,  # type: ignore[arg-type]
            label=str(config["label"]),
            codec=str(config["codec"]),
            detail=detail,
            eta_seconds=eta,
            estimate_bytes=estimate,
            recommended=quality == "balanced",
        )

    def inspect(self, source_kind: str, source_ref: str) -> WatermarkInspectResponse:
        media = self._media(source_kind, source_ref)
        info = self._probe(media.path)
        size = int(info.get("size") or media.path.stat().st_size)
        is_video = media.media_kind == "video"
        box = _preset_box(media.url)
        region = _ratio_box(box or _DEFAULT_BOX)
        existing = self._current_task(source_kind, source_ref)
        options: List[WatermarkQualityOption] = []
        if is_video:
            options = [
                self._estimate(
                    quality,
                    size,
                    float(info.get("duration") or 0),
                    int(info.get("width") or 0),
                    int(info.get("height") or 0),
                    float(info.get("fps") or 0),
                )
                for quality in ("fast", "balanced", "small")
            ]
        query = urlencode({"source_kind": source_kind, "source_ref": source_ref})
        existing_regions = (
            self._task_regions(existing) if existing else [region]
        )
        return WatermarkInspectResponse(
            source_kind=source_kind,  # type: ignore[arg-type]
            source_ref=source_ref,
            media_kind=media.media_kind,  # type: ignore[arg-type]
            title=media.title,
            filename=media.path.name,
            duration=float(info.get("duration") or 0) if is_video else 0.0,
            width=int(info.get("width") or 0),
            height=int(info.get("height") or 0),
            fps=float(info.get("fps") or 0) if is_video else 0.0,
            size=size,
            preview_url=f"/api/watermark/preview?{query}",
            region=existing_regions[0],
            regions=existing_regions,
            region_source="preset" if box else "default",
            lama_ready=bool(
                image_inpaint.runtime_ready() and image_inpaint.files_ready()
            ),
            options=options,
            task=self._public(existing) if existing else None,
        )

    def _current_task(self, source_kind: str, source_ref: str) -> Optional[Dict[str, Any]]:
        def matches(task: Dict[str, Any]) -> bool:
            return (
                task.get("source_kind") == source_kind
                and task.get("source_ref") == source_ref
            )

        candidates = [
            task for task in self._tasks.values()
            if matches(task) and task.get("status") in ("queued", "processing")
        ]
        if candidates:
            return max(candidates, key=lambda item: str(item.get("created_at") or ""))
        done = [
            task for task in self._tasks.values()
            if matches(task) and task.get("status") == "completed"
        ]
        if done:
            return max(done, key=lambda item: str(item.get("created_at") or ""))
        return None

    def _output_path(self, media: _Media, suffix: str) -> Path:
        name = f"{media.path.stem}{OUTPUT_SUFFIX}{suffix}"
        if media.download_id:
            return media.path.with_name(name)
        # 素材源不写回原目录：成品统一进下载库，避免和素材索引互相覆盖
        digest = hashlib.md5(str(media.path.resolve()).encode("utf-8")).hexdigest()[:6]
        return MATERIAL_OUTPUT_DIR / f"{media.path.stem}{OUTPUT_SUFFIX}-{digest}{suffix}"

    # ------------------------------------------------------------------ 启动

    def start(
        self,
        source_kind: str,
        source_ref: str,
        quality: str,
        region: Optional[WatermarkRegion],
        regions: Optional[Sequence[WatermarkRegion]] = None,
    ) -> WatermarkTask:
        media = self._media(source_kind, source_ref)
        is_video = media.media_kind == "video"
        if is_video and quality not in _QUALITIES:
            raise WatermarkError("未知的输出档位", status_code=400)
        running = [
            task for task in self._tasks.values()
            if task.get("source_kind") == source_kind
            and task.get("source_ref") == source_ref
            and task.get("status") in ("queued", "processing")
        ]
        if running:
            return self._public(running[0])
        if not ffmpeg_path():
            raise WatermarkError("缺少音视频处理组件，无法处理文件", status_code=500)

        info = self._probe(media.path)
        box = _preset_box(media.url)
        chosen_list = list(regions or [])
        if not chosen_list:
            chosen_list = [region or _ratio_box(box or _DEFAULT_BOX)]
        chosen = chosen_list[0]
        suffix = ".mp4" if is_video else media.path.suffix.lower()
        output = self._output_path(media, suffix)
        output.parent.mkdir(parents=True, exist_ok=True)
        source_size = int(info.get("size") or media.path.stat().st_size)
        eta = 0
        if is_video:
            eta = self._estimate(
                quality,
                source_size,
                float(info.get("duration") or 0),
                int(info.get("width") or 0),
                int(info.get("height") or 0),
                float(info.get("fps") or 0),
            ).eta_seconds
        task_id = f"wm_{uuid.uuid4().hex[:10]}"
        task: Dict[str, Any] = {
            "id": task_id,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "media_kind": media.media_kind,
            "entry_hint": media.entry_hint,
            "title": media.title,
            "filename": media.path.name,
            "source_path": str(media.path),
            "output_path": str(output),
            "part_path": str(output.with_name(f"{output.stem}.part{output.suffix}")),
            "quality": quality,
            "region": chosen.model_dump(),
            "regions": [item.model_dump() for item in chosen_list],
            "method": "",
            "status": "queued",
            "progress": 0,
            "eta_seconds": eta,
            "duration": float(info.get("duration") or 0) if is_video else 0.0,
            "width": int(info.get("width") or 0),
            "height": int(info.get("height") or 0),
            "fps": float(info.get("fps") or 0) if is_video else 0.0,
            "audio_codec": str(info.get("audio_codec") or ""),
            "source_size": source_size,
            "output_size": None,
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id))
        return self._public(task)

    async def cancel(self, task_id: str) -> WatermarkTask:
        task = self._task_of(task_id)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        # 先记住半成品路径，_run 的 finally 会把它清掉
        part = Path(str(task.get("part_path") or "")) if task.get("part_path") else None
        runner = self._runners.get(task_id)
        if runner is not None and not runner.done():
            runner.cancel()
        proc = self._procs.get(task_id)
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            # Windows 下 ffmpeg 未退出时文件句柄还在，删不掉 .part.mp4
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
        task["status"] = "canceled"
        task["error"] = "已取消处理"
        task["finished_at"] = _now()
        if part is not None:
            with contextlib.suppress(OSError):
                part.unlink()
        task.pop("part_path", None)
        self._persist()
        return self._public(task)

    # ------------------------------------------------------------------ 执行

    def _command(self, task: Dict[str, Any]) -> Tuple[List[str], Optional[Path]]:
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise WatermarkError("缺少音视频处理组件", status_code=500)
        width = int(task.get("width") or 0)
        height = int(task.get("height") or 0)
        if width <= 4 or height <= 4:
            raise WatermarkError("读取不到媒体分辨率", status_code=500)
        regions = self._task_regions(task)
        smart_mask_path = task.pop("_smart_mask_path", None)
        if isinstance(smart_mask_path, Path):
            vf_expr = _removelogo_expr(smart_mask_path)
            mask_path: Optional[Path] = smart_mask_path
        else:
            vf_expr, mask_path = _delogo_filter(
                regions,
                width,
                height,
                executable=ffmpeg,
                task_id=str(task.get("id") or "default"),
            )
        if task.get("media_kind") == "image":
            return (
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
                    "-i", str(task["source_path"]),
                    "-vf", vf_expr,
                    "-frames:v", "1", "-q:v", "2",
                    str(task["part_path"]),
                ],
                mask_path,
            )
        quality_key = str(task["quality"])
        config = _QUALITIES[quality_key]
        if quality_key == "fast":
            v_args = [*encoder_args(video_encoder()), "-pix_fmt", "yuv420p"]
        else:
            v_args = list(config["v_args"])
        audio = str(task.get("audio_codec") or "")
        audio_args = ["-c:a", "copy"] if audio in _COPYABLE_AUDIO else ["-c:a", "aac", "-b:a", "128k"]
        return (
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
                "-i", str(task["source_path"]),
                "-map", "0:v:0", "-map", "0:a?",
                "-vf", vf_expr,
                *v_args,
                *audio_args,
                "-movflags", "+faststart",
                "-progress", "pipe:1", "-nostats",
                str(task["part_path"]),
            ],
            mask_path,
        )

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        async with self._semaphore:
            if task.pop("_cancel", False):
                return
            task["status"] = "processing"
            task["progress"] = 0
            self._persist()
            try:
                await self._encode(task)
            except asyncio.CancelledError:
                task["status"] = "canceled"
                task["error"] = "已取消处理"
                task["finished_at"] = _now()
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                self._persist()
                raise
            except Exception as exc:  # noqa: BLE001
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                if task.get("status") == "canceled":
                    return
                utils.logger.warning(f"[Watermark] 处理失败 {task_id}: {exc}")
                task["status"] = "failed"
                task["error"] = str(exc) or "处理失败"
                task["finished_at"] = _now()
                self._persist()
                notifications.emit(
                    type="watermark.failed",
                    category="download",
                    level="bad",
                    title_key="notification.watermarkFailed.title",
                    title_params={
                        "title": str(task.get("title") or ""),
                        "platform": "local",
                    },
                    body_key="notification.watermarkFailed.body",
                    body_params={},
                    detail=str(exc) or "",
                    dedupe_key=f"watermark:{task_id}:failed",
                    action={"kind": "watermark_task", "ref": str(task_id)},
                    origin="manual",
                    toast=True,
                )
            finally:
                task.pop("part_path", None)
                self._procs.pop(task_id, None)
                self._runners.pop(task_id, None)

    def _inpaint_image_lama(self, task: Dict[str, Any]) -> None:
        import cv2
        import numpy as np

        source = Path(str(task["source_path"]))
        part = Path(str(task["part_path"]))
        width = int(task.get("width") or 0)
        height = int(task.get("height") or 0)
        if width <= 4 or height <= 4:
            raise WatermarkError("读取不到媒体分辨率", status_code=500)
        regions = self._task_regions(task)
        boxes = [
            [
                max(0.0, region.x * width),
                max(0.0, region.y * height),
                min(float(width), (region.x + region.w) * width),
                min(float(height), (region.y + region.h) * height),
            ]
            for region in regions
        ]
        result = image_inpaint.inpaint(source.read_bytes(), boxes, pad=4)
        encoded = str(result.get("image") or "")
        _, _, b64 = encoded.partition(",")
        if not b64:
            raise WatermarkError("AI 去水印结果为空", status_code=500)
        raw_png = base64.b64decode(b64)
        suffix = part.suffix.lower()
        if suffix == ".png":
            part.write_bytes(raw_png)
            return
        arr = np.frombuffer(raw_png, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise WatermarkError("AI 去水印结果解码失败", status_code=500)
        if suffix in (".jpg", ".jpeg"):
            ok, out_buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])
        elif suffix == ".webp":
            ok, out_buf = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, 95])
        else:
            ok, out_buf = cv2.imencode(suffix or ".png", img)
        if not ok:
            raise WatermarkError("AI 去水印结果编码失败", status_code=500)
        part.write_bytes(out_buf.tobytes())

    def _finalize_output(self, task: Dict[str, Any], duration: float) -> None:
        part = Path(str(task["part_path"]))
        if not part.is_file() or part.stat().st_size <= 0:
            raise WatermarkError("处理完成但没有生成文件", status_code=500)
        info = self._probe(part)
        if task.get("media_kind") == "image":
            if int(info.get("width") or 0) <= 0 or int(info.get("height") or 0) <= 0:
                raise WatermarkError("成品图片校验失败", status_code=500)
        else:
            if float(info.get("duration") or 0) <= 0:
                raise WatermarkError("成品文件校验失败", status_code=500)
            if duration > 1 and float(info["duration"]) < duration * 0.95:
                raise WatermarkError("成品时长比原片短，已放弃", status_code=500)

        target = Path(str(task["output_path"]))
        with contextlib.suppress(OSError):
            if target.exists():
                target.unlink()
        part.replace(target)
        task["progress"] = 100
        task["status"] = "completed"
        task["eta_seconds"] = 0
        task["output_size"] = target.stat().st_size
        task["finished_at"] = _now()
        self._persist()
        self._register_output(task, target)
        notifications.emit(
            type="watermark.completed",
            category="download",
            level="good",
            title_key="notification.watermarkCompleted.title",
            title_params={
                "title": str(task.get("title") or ""),
                "platform": "local",
            },
            body_key="notification.watermarkCompleted.body",
            body_params={
                "title": str(task.get("title") or ""),
                "size": int(task.get("output_size") or 0),
            },
            dedupe_key=f"watermark:{task.get('id')}:completed",
            action={"kind": "watermark_task", "ref": str(task.get("id") or "")},
            origin="manual",
            toast=True,
        )

    async def _encode(self, task: Dict[str, Any]) -> None:
        duration = float(task.get("duration") or 0)
        if (
            task.get("media_kind") == "image"
            and image_inpaint.runtime_ready()
            and image_inpaint.files_ready()
        ):
            await asyncio.to_thread(self._inpaint_image_lama, task)
            task["method"] = "lama"
            self._finalize_output(task, duration)
            return

        smart_mask: Optional[Path] = None
        if task.get("media_kind") == "video":
            smart_mask = await asyncio.to_thread(
                _extract_video_mask,
                Path(str(task["source_path"])),
                self._task_regions(task),
                int(task.get("width") or 0),
                int(task.get("height") or 0),
                str(task.get("id") or "default"),
            )
            task["method"] = "smart_mask" if smart_mask is not None else "delogo"
            if smart_mask is not None:
                task["_smart_mask_path"] = smart_mask
        else:
            task["method"] = "delogo"

        cmd, mask_path = self._command(task)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_flags(),
        )
        self._procs[str(task["id"])] = proc
        started_at = time.monotonic()
        stderr_chunks: List[str] = []

        async def read_stderr() -> None:
            assert proc.stderr is not None
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                stderr_chunks.append(line.decode("utf-8", "ignore"))
                if len(stderr_chunks) > 40:
                    stderr_chunks.pop(0)

        stderr_task = asyncio.create_task(read_stderr())
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "ignore").strip()
                if not text or "=" not in text:
                    continue
                key, _, value = text.partition("=")
                if key not in ("out_time_us", "out_time_ms"):
                    continue
                try:
                    seconds = int(value) / 1_000_000
                except ValueError:
                    continue
                if duration <= 0:
                    continue
                progress = max(0, min(99, int(seconds / duration * 100)))
                if progress != task.get("progress"):
                    task["progress"] = progress
                    task["eta_seconds"] = _runtime_eta(
                        task, seconds, time.monotonic() - started_at
                    )
                    self._persist()
            code = await proc.wait()
        finally:
            await stderr_task
            if mask_path is not None:
                with contextlib.suppress(OSError):
                    mask_path.unlink()

        if code != 0:
            lines = [
                ln.strip()
                for ln in "".join(stderr_chunks).strip().splitlines()
                if ln.strip() and not ln.strip().startswith("Svt[")
            ]
            specific = [
                ln
                for ln in lines
                if not ln.startswith("Error while processing the decoded data")
                and not ln.startswith("Error reinitializing filters")
                and not ln.startswith("Conversion failed")
            ]
            err_msg = specific[0] if specific else (lines[-1] if lines else "处理失败")
            raise WatermarkError(err_msg, status_code=500)

        self._finalize_output(task, duration)

    def _register_output(self, task: Dict[str, Any], output: Path) -> None:
        """成品落进下载库：用户在「下载队列」里直接播放、打开文件夹、继续加工。"""
        try:
            source_id = (
                str(task.get("source_ref") or "")
                if task.get("source_kind") == "download"
                else ""
            )
            # 素材源没有原片记录可继承 entry，硬猜一个只会把它塞进视频站/网页库的
            # 未分组；成品记录照样登记（文件、封面、重跑都复用），只是不进列表。
            listable = task.get("source_kind") != "material"
            cover_path = None
            if (
                task.get("source_kind") == "material"
                and str(task.get("source_path") or "")
            ):
                cover_path = _source_cover_path(Path(str(task.get("source_path") or "")))
            link_download_manager.register_watermark_output(
                source_id,
                output,
                entry_hint=str(task.get("entry_hint") or ""),
                title=str(task.get("title") or ""),
                cover_path=cover_path,
                listable=listable,
            )
        except Exception as exc:  # noqa: BLE001 - 注册失败不影响成品本身
            utils.logger.warning(f"[Watermark] 成品登记失败: {exc}")

    async def shutdown(self) -> None:
        for task_id, runner in list(self._runners.items()):
            if not runner.done():
                task = self._tasks.get(task_id)
                if task is not None:
                    task["_cancel"] = True
                runner.cancel()
                proc = self._procs.get(task_id)
                if proc is not None and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
        self._persist()


watermark_manager = WatermarkManager()
