# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""把已有字幕烧进画面，生成可以直接发布的成片。

只做「叠字幕 + 重新编码」这一件事：

- 素材用库里的视频与已经落盘的字幕（``<stem>.<lang>.srt``），不重新识别、
  不下载任何东西；支持中文单语与中文在上、英文在下的双语。
- 输出放在源视频旁的 ``burn/`` 子目录（``burn/<stem>.<langs>.mp4``）。素材库
  只认内容目录第一层的视频，成片不会顶替素材卡片里的原视频。
- 分辨率、帧率、时长与源片一致：不加缩放滤镜，只叠 ASS 图层后重编码；
  视频码率跟随源片视频流（同码率重编码，成片体积与原片接近），音频 AAC/MP3
  直接复制，其它编码统一转 AAC 192k，兼容各家下载源。
- 字体固定用随包的 Noto Sans SC（任务前复制到临时目录、走 ``fontsdir``），
  不依赖系统字体，Windows/macOS 上的成品一致。
- 进度、取消、任务记录与其他任务同口径；服务重启时已写出的成片收编为完成。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from media_downloader.ffmpeg import encoder_args, ffmpeg_path, ffprobe_path, video_encoder
from paths import DATA_DIR, RUNTIME_DIR
from tools import utils

from ..schemas.subtitle import SubtitleBurnOutput, SubtitleBurnTask
from .subtitle import SubtitleError, subtitle_manager, subtitle_path
from .text_extract import parse_srt

TASKS_PATH = RUNTIME_DIR / "subtitle_burn_tasks.json"
WORK_DIR = RUNTIME_DIR / "subtitle_burn_tmp"
RESTART_INTERRUPTED = "服务重启，烧录已中断"
BURN_DIR_NAME = "burn"
FONT_NAME = "Noto Sans SC"
FONT_PATH = (
    Path(__file__).resolve().parents[1]
    / "assets"
    / "watermark_fonts"
    / "NotoSansSC-Regular.otf"
)
SUBTITLE_LANGS = ("zh", "en", "ko", "ja")
AUDIO_COPY_CODECS = {"aac", "mp3"}
MAX_CONCURRENT = 1
MIN_TIMEOUT = 600.0
MAX_TIMEOUT = 7200.0


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# 码率跟随源视频流：质量参数换成目标码率，避免按恒定质量重编码把体积放大数倍
_RATE_ARGS = {
    "h264_nvenc": [
        "-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq",
        "-rc", "vbr", "-b:v", "{target}", "-maxrate", "{maxrate}", "-bufsize", "{bufsize}",
    ],
    "h264_qsv": [
        "-c:v", "h264_qsv", "-preset", "medium",
        "-b:v", "{target}", "-maxrate", "{maxrate}", "-bufsize", "{bufsize}",
    ],
    "h264_amf": [
        "-c:v", "h264_amf", "-quality", "balanced", "-rc", "vbr_peak",
        "-b:v", "{target}", "-maxrate", "{maxrate}", "-bufsize", "{bufsize}",
    ],
    "h264_videotoolbox": [
        "-c:v", "h264_videotoolbox", "-allow_sw", "1",
        "-b:v", "{target}", "-maxrate", "{maxrate}", "-bufsize", "{bufsize}",
    ],
    "libx264": [
        "-c:v", "libx264", "-preset", "veryfast",
        "-b:v", "{target}", "-maxrate", "{maxrate}", "-bufsize", "{bufsize}",
    ],
    "libopenh264": ["-c:v", "libopenh264", "-b:v", "{target}"],
}


def target_video_bitrate(probe: Dict[str, Any]) -> int:
    """取源视频流的编码码率；缺流级信息时用容器码率减音频码率兜底。"""
    try:
        video = int(probe.get("video_bitrate") or 0)
    except (TypeError, ValueError):
        video = 0
    if video > 0:
        return video
    try:
        container = int(probe.get("format_bitrate") or 0)
        audio = int(probe.get("audio_bitrate") or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, container - audio)


def rate_control_args(encoder: str, bitrate: int) -> List[str]:
    """按目标码率生成编码参数；读不到源码率时退回通用恒定质量参数。"""
    kbps = max(1, round(bitrate / 1000))
    template = _RATE_ARGS.get(encoder)
    if not template or bitrate <= 0:
        return encoder_args(encoder)
    values = {
        "target": f"{kbps}k",
        "maxrate": f"{round(kbps * 1.6)}k",
        "bufsize": f"{kbps * 2}k",
    }
    return [item.format(**values) for item in template]


class SubtitleBurnError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def _ass_time(seconds: float) -> str:
    total = max(0.0, float(seconds))
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    secs = total % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _ass_text(text: str) -> str:
    """清掉 SRT 里常见的 HTML 标签，再转义 ASS 控制字符并换行。"""
    cleaned = re.sub(r"</?(?:i|b|u|font)(?:\s[^>]*)?>", "", text or "", flags=re.I)
    cleaned = cleaned.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    lines = [line.strip() for line in re.split(r"\r?\n", cleaned) if line.strip()]
    return "\\N".join(lines)


def merge_tracks(
    primary: List[Tuple[float, float, str]],
    secondary: List[Tuple[float, float, str]],
) -> List[Tuple[float, float, str]]:
    """把第二轨压到第一轨下方：时间重叠的句子并进同一条字幕。

    两条字幕轨是独立生成的，时间戳会漂移一两秒，用「中点落在主轨窗口内」
    判定归属；完全落在主轨空档里的句子单独成条，不丢内容。
    """
    if not secondary:
        return [(start, end, text) for start, end, text in primary if text.strip()]
    merged: List[Tuple[float, float, str]] = []
    used = [False] * len(secondary)
    cursor = 0
    for start, end, text in primary:
        lines = [line for line in str(text).split("\n") if line.strip()]
        while cursor < len(secondary) and secondary[cursor][1] <= start:
            cursor += 1
        index = cursor
        while index < len(secondary) and secondary[index][0] < end:
            s_start, s_end, s_text = secondary[index]
            middle = (s_start + s_end) / 2
            if not used[index] and start <= middle < end and s_text.strip():
                lines.append(s_text.strip())
                used[index] = True
            index += 1
        if lines:
            merged.append((start, end, "\n".join(lines)))
    for index, (s_start, s_end, s_text) in enumerate(secondary):
        if used[index] or not s_text.strip():
            continue
        if any(min(s_end, end) - max(s_start, start) > 0.3 for start, end, _ in primary):
            continue
        merged.append((s_start, s_end, s_text.strip()))
    merged.sort(key=lambda cue: (cue[0], cue[1]))
    return merged


def build_ass(
    cues: List[Tuple[float, float, str]],
    width: int,
    height: int,
    two_lines: bool = False,
) -> str:
    """按画面尺寸生成 ASS：底部居中、白字黑边，双语时字号收一档。"""
    scale = 0.78 if two_lines else 1.0
    font_size = max(22, round(int(height) * 0.048 * scale))
    outline = max(2, round(font_size / 16))
    margin_v = max(18, round(int(height) * 0.04))
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {int(width)}",
        f"PlayResY: {int(height)}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
            "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{FONT_NAME},{font_size},&H00FFFFFF,&H000000FF,"
            f"&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,{outline},0,2,24,24,"
            f"{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events: List[str] = []
    for start, end, text in cues:
        body = _ass_text(text)
        if not body:
            continue
        safe_end = max(float(end), float(start) + 0.2)
        events.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(safe_end)},Default,,0,0,0,,{body}"
        )
    return "\n".join(header + events) + "\n"


class SubtitleBurnManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, asyncio.Task] = {}
        self._procs: Dict[str, asyncio.subprocess.Process] = {}
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT)
        self._load()

    # ------------------------------------------------------------------ 对外

    def list_outputs(self, ref: str) -> List[SubtitleBurnOutput]:
        try:
            source = subtitle_manager.resolve_video(ref)
        except SubtitleError:
            return []
        burn_dir = source.parent / BURN_DIR_NAME
        if not burn_dir.is_dir():
            return []
        outputs: List[SubtitleBurnOutput] = []
        for item in burn_dir.glob("*.mp4"):
            langs = self._output_langs(source, item)
            if not langs:
                continue
            try:
                stat = item.stat()
            except OSError:
                continue
            outputs.append(
                SubtitleBurnOutput(
                    path=item.relative_to(DATA_DIR).as_posix(),
                    filename=item.name,
                    langs=langs,  # type: ignore[arg-type]
                    bytes=stat.st_size,
                    created_at=datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                )
            )
        return sorted(outputs, key=lambda item: item.created_at, reverse=True)

    def completed_outputs(self) -> List[Dict[str, Any]]:
        """所有已烧好的成片，按输出文件去重（同名覆盖只留最近一次）。

        发布列表从这里取条目：成片在 ``burn/`` 子目录、不进素材库索引，
        不单独并进发布候选就选不到它们。
        """
        latest: Dict[str, Dict[str, Any]] = {}
        for task in self._tasks.values():
            if task.get("status") != "completed":
                continue
            rel = str(task.get("output_path") or "").strip()
            if not rel:
                continue
            stamp = str(task.get("finished_at") or task.get("created_at") or "")
            current = latest.get(rel)
            current_stamp = (
                str(current.get("finished_at") or current.get("created_at") or "")
                if current is not None else ""
            )
            if current is None or stamp > current_stamp:
                latest[rel] = task
        rows: List[Dict[str, Any]] = []
        for rel, task in latest.items():
            path = DATA_DIR / rel
            try:
                stat = path.stat()
            except OSError:
                continue
            rows.append(
                {
                    "path": rel,
                    "source_ref": str(task.get("source_ref") or ""),
                    "title": str(task.get("title") or ""),
                    "langs": list(task.get("langs") or []),
                    "filename": str(task.get("output_name") or path.name),
                    "bytes": stat.st_size,
                    "created_at": str(
                        task.get("finished_at") or task.get("created_at") or ""
                    ),
                }
            )
        return sorted(rows, key=lambda item: item["created_at"], reverse=True)

    def latest_task(self, ref: str) -> Optional[SubtitleBurnTask]:
        candidates = [task for task in self._tasks.values() if task.get("source_ref") == ref]
        if not candidates:
            return None
        return self._public(max(candidates, key=lambda item: str(item.get("created_at") or "")))

    def get_task(self, task_id: str) -> SubtitleBurnTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise SubtitleBurnError("烧录任务不存在", status_code=404)
        return self._public(task)

    async def start(self, ref: str, langs: List[str]) -> SubtitleBurnTask:
        source = subtitle_manager.resolve_video(ref)
        wanted = list(dict.fromkeys(str(lang) for lang in langs))
        if not wanted or len(wanted) > 2 or any(lang not in SUBTITLE_LANGS for lang in wanted):
            raise SubtitleBurnError("不支持的字幕语言组合", status_code=400)
        if not ffmpeg_path():
            raise SubtitleBurnError("缺少音视频处理组件，无法烧录字幕", status_code=500)
        if not FONT_PATH.is_file():
            raise SubtitleBurnError("缺少烧录所需字体文件，请重新安装应用", status_code=500)
        probe = await asyncio.to_thread(self._probe, source)
        if not probe.get("width") or not probe.get("height"):
            raise SubtitleBurnError("只有视频文件可以烧录字幕", status_code=400)
        for lang in wanted:
            if not subtitle_path(source, lang).is_file():
                raise SubtitleBurnError(
                    f"缺少{'中文' if lang == 'zh' else lang}字幕，请先生成",
                    detail=lang,
                    status_code=404,
                )
        running = [
            task for task in self._tasks.values()
            if task.get("source_ref") == ref
            and task.get("status") in ("queued", "processing")
            and list(task.get("langs") or []) == wanted
        ]
        if running:
            return self._public(running[0])
        task_id = f"sb_{uuid.uuid4().hex[:10]}"
        output = self._output_path(source, wanted)
        task: Dict[str, Any] = {
            "id": task_id,
            "source_ref": ref,
            "source_path": str(source),
            "title": subtitle_manager._title(source),
            "filename": source.name,
            "langs": wanted,
            "status": "queued",
            "progress": 0,
            "duration": float(probe.get("duration") or 0),
            "output_path": output.relative_to(DATA_DIR).as_posix(),
            "output_name": output.name,
            "output_bytes": 0,
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id))
        return self._public(task)

    async def cancel(self, task_id: str) -> SubtitleBurnTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise SubtitleBurnError("烧录任务不存在", status_code=404)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        proc = self._procs.get(task_id)
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        runner = self._runners.get(task_id)
        if runner is not None and not runner.done() and task.get("status") == "queued":
            runner.cancel()
        return self._public(task)

    async def shutdown(self) -> None:
        for task_id, runner in list(self._runners.items()):
            task = self._tasks.get(task_id)
            if task is not None:
                task["_cancel"] = True
            if not runner.done():
                runner.cancel()
            proc = self._procs.get(task_id)
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
        self._persist()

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
            item.pop("_cancel", None)
            item["langs"] = [
                lang for lang in item.get("langs") or [] if lang in SUBTITLE_LANGS
            ] or ["zh"]
            if item.get("status") in ("queued", "processing"):
                output = Path(str(item.get("output_path") or ""))
                resolved = (DATA_DIR / output).resolve() if str(output) else None
                if resolved is not None and resolved.is_file():
                    item["status"] = "completed"
                    item["progress"] = 100
                    item["output_bytes"] = resolved.stat().st_size
                    item["error"] = None
                else:
                    item["status"] = "failed"
                    item["error"] = RESTART_INTERRUPTED
                item["finished_at"] = item.get("finished_at") or _now()
            self._tasks[str(item["id"])] = item

    def _persist(self) -> None:
        payload = [
            {key: value for key, value in task.items() if key != "_cancel"}
            for task in self._tasks.values()
        ]
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(TASKS_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)

    def _public(self, task: Dict[str, Any]) -> SubtitleBurnTask:
        return SubtitleBurnTask(
            id=task["id"],
            source_ref=task.get("source_ref") or "",
            title=task.get("title") or "",
            filename=task.get("filename") or "",
            langs=list(task.get("langs") or []),
            status=task.get("status") or "queued",
            progress=int(task.get("progress") or 0),
            duration=float(task.get("duration") or 0),
            output_path=task.get("output_path") or "",
            output_name=task.get("output_name") or "",
            output_bytes=int(task.get("output_bytes") or 0),
            error=task.get("error"),
            created_at=task.get("created_at") or _now(),
            finished_at=task.get("finished_at"),
        )

    # ------------------------------------------------------------------ 文件

    @staticmethod
    def _output_path(source: Path, langs: List[str]) -> Path:
        return source.parent / BURN_DIR_NAME / f"{source.stem}.{'-'.join(langs)}.mp4"

    @staticmethod
    def _output_langs(source: Path, item: Path) -> List[str]:
        prefix = f"{source.stem}."
        name = item.name
        if not name.startswith(prefix) or item.suffix.lower() != ".mp4":
            return []
        middle = name[len(prefix): -len(item.suffix)]
        parts = middle.split("-") if middle else []
        if not parts or any(part not in SUBTITLE_LANGS for part in parts):
            return []
        return parts

    @staticmethod
    def _probe(path: Path) -> Dict[str, Any]:
        probe = ffprobe_path()
        if not probe:
            return {}
        cmd = [
            probe, "-v", "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,r_frame_rate,bit_rate:format=duration,bit_rate",
            "-of", "json", str(path),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=30, creationflags=_flags())
            data = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            return {}
        info: Dict[str, Any] = {}
        for stream in data.get("streams") or []:
            kind = stream.get("codec_type")
            if kind == "video" and not info.get("width"):
                info["width"] = int(stream.get("width") or 0)
                info["height"] = int(stream.get("height") or 0)
                info["fps"] = str(stream.get("r_frame_rate") or "")
                info["video_bitrate"] = _as_int(stream.get("bit_rate"))
            elif kind == "audio" and not info.get("audio_codec"):
                info["audio_codec"] = str(stream.get("codec_name") or "")
                info["audio_bitrate"] = _as_int(stream.get("bit_rate"))
        try:
            info["duration"] = float((data.get("format") or {}).get("duration") or 0)
        except (TypeError, ValueError):
            info["duration"] = 0.0
        info["format_bitrate"] = _as_int((data.get("format") or {}).get("bit_rate"))
        return info

    # ------------------------------------------------------------------ 执行

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        work = WORK_DIR / task_id
        try:
            async with self._semaphore:
                if task.pop("_cancel", False):
                    self._finish(task, "canceled", error="已取消烧录")
                    return
                task["status"] = "processing"
                task["progress"] = 0
                self._persist()
                source = Path(str(task["source_path"]))
                probe = await asyncio.to_thread(self._probe, source)
                cues = await asyncio.to_thread(
                    self._collect_cues, source, list(task.get("langs") or ["zh"])
                )
                if not cues:
                    raise SubtitleBurnError("字幕文件里没有可用的字幕内容")
                work.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(FONT_PATH, work / FONT_PATH.name)
                (work / "subs.ass").write_text(
                    build_ass(
                        cues,
                        int(probe.get("width") or 0),
                        int(probe.get("height") or 0),
                        two_lines=len(task.get("langs") or []) > 1,
                    ),
                    encoding="utf-8",
                )
                part = work / "output.mp4"
                command = self._command(source, part, probe)
                await self._execute(task, command, work)
                self._check_cancel(task)
                if not part.is_file() or part.stat().st_size <= 0:
                    raise SubtitleBurnError("烧录没有生成有效的视频文件")
                output = DATA_DIR / str(task["output_path"])
                output.parent.mkdir(parents=True, exist_ok=True)
                staged = output.with_name(f"{output.name}.part")
                shutil.copyfile(part, staged)
                os.replace(staged, output)
                task["output_bytes"] = output.stat().st_size
                self._finish(task, "completed")
                utils.logger.info("[SubtitleBurn] 烧录完成: %s", task.get("output_path"))
        except asyncio.CancelledError:
            self._finish(task, "canceled", error="已取消烧录")
        except Exception as exc:  # noqa: BLE001 - 失败原因要带回前端
            utils.logger.warning(f"[SubtitleBurn] 烧录失败 {task_id}: {exc}")
            message = getattr(exc, "message", "") or str(exc) or "烧录失败"
            self._finish(task, "failed", error=message)
        finally:
            with contextlib.suppress(OSError):
                shutil.rmtree(work, ignore_errors=True)
            self._procs.pop(task_id, None)
            self._runners.pop(task_id, None)

    def _finish(self, task: Dict[str, Any], status: str, error: Optional[str] = None) -> None:
        task["status"] = status
        task["error"] = error
        if status == "completed":
            task["progress"] = 100
        task["finished_at"] = _now()
        self._persist()

    @staticmethod
    def _check_cancel(task: Dict[str, Any]) -> None:
        if task.get("_cancel"):
            raise asyncio.CancelledError()

    def _collect_cues(self, source: Path, langs: List[str]) -> List[Tuple[float, float, str]]:
        tracks: List[List[Tuple[float, float, str]]] = []
        for lang in langs:
            file = subtitle_path(source, lang)
            try:
                content = file.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as exc:
                raise SubtitleBurnError(f"字幕文件读取失败：{file.name}", str(exc), 500) from exc
            tracks.append(parse_srt(content))
        if not tracks or not tracks[0]:
            return []
        return merge_tracks(tracks[0], tracks[1] if len(tracks) > 1 else [])

    def _command(self, source: Path, part: Path, probe: Dict[str, Any]) -> List[str]:
        audio_codec = str(probe.get("audio_codec") or "").lower()
        audio_args = (
            ["-c:a", "copy"]
            if audio_codec in AUDIO_COPY_CODECS
            else ["-c:a", "aac", "-b:a", "192k"]
        )
        return [
            ffmpeg_path() or "ffmpeg",
            "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", str(source),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-vf", "ass=filename=subs.ass:fontsdir=.",
            "-pix_fmt", "yuv420p",
            *rate_control_args(video_encoder(), target_video_bitrate(probe)),
            *audio_args,
            "-map_metadata", "0",
            "-movflags", "+faststart",
            "-progress", "pipe:1",
            "-nostats",
            str(part),
        ]

    async def _execute(
        self, task: Dict[str, Any], command: List[str], work: Path
    ) -> None:
        duration = float(task.get("duration") or 0)
        timeout = min(MAX_TIMEOUT, max(MIN_TIMEOUT, duration * 8)) if duration else MIN_TIMEOUT
        try:
            proc = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(work),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=_flags(),
            )
        except OSError as exc:
            raise SubtitleBurnError("无法启动视频处理进程", str(exc), 500) from exc
        self._procs[str(task["id"])] = proc
        errors: List[str] = []

        async def pump_progress() -> None:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "ignore").strip()
                if text.startswith("out_time_us=") and duration > 0:
                    with contextlib.suppress(ValueError):
                        ratio = int(text.split("=", 1)[1]) / 1_000_000 / duration
                        progress = max(1, min(99, int(ratio * 100)))
                        if progress != task.get("progress"):
                            task["progress"] = progress
                            self._persist()

        async def pump_stderr() -> None:
            assert proc.stderr is not None
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", "ignore").strip()
                if text:
                    errors.append(text)
                    del errors[:-8]

        try:
            await asyncio.wait_for(
                asyncio.gather(proc.wait(), pump_progress(), pump_stderr()),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            raise SubtitleBurnError("烧录超时，已停止", status_code=500) from exc
        self._check_cancel(task)
        if proc.returncode != 0:
            raise SubtitleBurnError(
                "烧录失败",
                "\n".join(errors)[-500:],
                status_code=500,
            )


subtitle_burn_manager = SubtitleBurnManager()
