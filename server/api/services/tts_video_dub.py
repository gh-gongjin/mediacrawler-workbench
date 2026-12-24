# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""一键视频译制配音（Video Dubbing）：提取字幕 → 翻译 → 配音 → 保留原背景音混音 → 自动入库。"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime
import json
from pathlib import Path
import subprocess
import threading
from typing import Any, Dict, List, Optional
import uuid

import paths


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tasks_path() -> Path:
    return paths.RUNTIME_DIR / "tts_video_dub_tasks.json"


def _output_root() -> Path:
    return paths.DATA_DIR / "tts" / "dubbed"


def _resolve_video_path(media_path: str) -> Path:
    raw = (media_path or "").strip()
    if not raw:
        raise ValueError("请选择要译制的视频素材")
    candidate = Path(raw)
    if candidate.is_file():
        return candidate
    rel = paths.DATA_DIR / raw.lstrip("/\\")
    if rel.is_file():
        return rel
    raise FileNotFoundError(f"视频文件不存在：{raw}")


def _ffmpeg() -> str:
    try:
        from .media_ffmpeg import resolve_ffmpeg

        return resolve_ffmpeg()
    except Exception:
        return "ffmpeg"


class VideoDubManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._loaded = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            path = _tasks_path()
            if path.is_file():
                with contextlib.suppress(OSError, json.JSONDecodeError):
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        for item in data:
                            if isinstance(item, dict) and item.get("id"):
                                self._tasks[str(item["id"])] = item

    def _persist(self) -> None:
        with self._lock:
            path = _tasks_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            items = sorted(
                self._tasks.values(),
                key=lambda x: str(x.get("created_at") or ""),
                reverse=True,
            )[:50]
            with contextlib.suppress(OSError):
                path.write_text(
                    json.dumps(items, ensure_ascii=False, indent=1),
                    encoding="utf-8",
                )

    def list_tasks(self) -> List[Dict[str, Any]]:
        self._ensure_loaded()
        with self._lock:
            return [
                dict(item)
                for item in sorted(
                    self._tasks.values(),
                    key=lambda x: str(x.get("created_at") or ""),
                    reverse=True,
                )
            ]

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded()
        with self._lock:
            item = self._tasks.get(task_id)
            return dict(item) if item else None

    def output_path(self, task_id: str) -> Optional[Path]:
        task = self.get_task(task_id)
        if not task or not task.get("output_path"):
            return None
        p = Path(str(task["output_path"]))
        if p.is_file():
            return p
        rel = paths.DATA_DIR / str(task["output_path"]).lstrip("/\\")
        return rel if rel.is_file() else None

    def _update(self, task_id: str, **updates: Any) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            task.update(updates)
        self._persist()

    def create_task(
        self,
        media_path: str,
        voice_id: str,
        target_lang: str = "none",
        keep_bgm: bool = True,
        original_volume: float = 0.15,
        speed: float = 1.0,
        title: str = "",
    ) -> Dict[str, Any]:
        self._ensure_loaded()
        video_path = _resolve_video_path(media_path)
        clean_title = (title or "").strip() or f"{video_path.stem} · 译制配音"
        task_id = f"dub_{uuid.uuid4().hex[:10]}"
        task = {
            "id": task_id,
            "title": clean_title,
            "media_path": str(video_path),
            "voice_id": voice_id,
            "target_lang": target_lang or "none",
            "keep_bgm": bool(keep_bgm),
            "original_volume": round(max(0.0, min(1.0, float(original_volume))), 2),
            "speed": round(max(0.5, min(2.0, float(speed))), 2),
            "status": "queued",
            "stage": "queued",
            "progress": 0,
            "transcript": "",
            "translated_text": "",
            "output_path": "",
            "tts_task_id": "",
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        with self._lock:
            self._tasks[task_id] = task
        self._persist()

        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._run_task(task_id))
        except RuntimeError:
            pass
        return dict(task)

    async def _run_task(self, task_id: str) -> None:
        task = self.get_task(task_id)
        if not task:
            return
        video_path = Path(task["media_path"])
        try:
            # 1. 提取原视频语音文本
            self._update(task_id, status="processing", stage="transcribing", progress=10)
            from .subtitle import subtitle_manager

            src_lang, cues, _duration = await subtitle_manager.transcribe_path(video_path)
            if not cues:
                raise RuntimeError("未从原视频中识别到人声字幕")
            source_text = "\n".join(text.strip() for _s, _e, text in cues if text.strip()).strip()
            self._update(task_id, transcript=source_text[:4000], progress=30)

            # 2. 按需翻译
            dub_text = source_text
            target_lang = str(task.get("target_lang") or "none").lower()
            if target_lang not in ("", "none") and target_lang != (src_lang or "").lower():
                self._update(task_id, stage="translating", progress=40)
                if subtitle_manager._translate_files_ready():
                    await asyncio.to_thread(subtitle_manager._load_translator)
                    dummy_task: Dict[str, Any] = {"id": task_id, "stage": "translating", "progress": 40}
                    translated_cues = await asyncio.to_thread(
                        subtitle_manager._translate_cues,
                        dummy_task,
                        cues,
                        src_lang or "en",
                        target_lang,
                        40,
                        55,
                    )
                    dub_text = "\n".join(t.strip() for _s, _e, t in translated_cues if t.strip()).strip()
                else:
                    raise RuntimeError("翻译模型尚未下载，请先在字幕工具中下载 M2M100 翻译模型或选择「保留原语」")
            self._update(task_id, translated_text=dub_text[:4000], progress=55)

            # 3. 使用音色库合成新配音
            self._update(task_id, stage="synthesizing", progress=60)
            from .tts import tts_manager

            tts_task = tts_manager.generate(
                text=dub_text[:4800],
                voice_id=task["voice_id"],
                speed=float(task["speed"]),
                output_format="wav",
                title=task["title"],
            )
            self._update(task_id, tts_task_id=tts_task.id)
            while True:
                await asyncio.sleep(1.0)
                current = tts_manager.task(tts_task.id)
                if current.status == "completed":
                    break
                if current.status in ("failed", "canceled"):
                    raise RuntimeError(current.error or "语音合成失败")
                self._update(task_id, progress=min(85, 60 + int((current.progress or 0) * 0.25)))

            audio_path, _fmt = tts_manager.task_output(tts_task.id)

            # 4. FFmpeg 混音 / 替换音轨输出 MP4
            self._update(task_id, stage="muxing", progress=90)
            out_dir = _output_root()
            out_dir.mkdir(parents=True, exist_ok=True)
            out_mp4 = out_dir / f"{task_id}.mp4"
            keep_bgm = bool(task.get("keep_bgm", True))
            orig_vol = float(task.get("original_volume", 0.15))

            if keep_bgm and orig_vol > 0.01:
                cmd = [
                    _ffmpeg(),
                    "-y",
                    "-i",
                    str(video_path),
                    "-i",
                    str(audio_path),
                    "-filter_complex",
                    f"[0:a]volume={orig_vol:.2f}[bgm];[bgm][1:a]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                    "-map",
                    "0:v:0",
                    "-map",
                    "[aout]",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-shortest",
                    str(out_mp4),
                ]
            else:
                cmd = [
                    _ffmpeg(),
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
                    "192k",
                    "-shortest",
                    str(out_mp4),
                ]
            proc = await asyncio.to_thread(
                subprocess.run, cmd, capture_output=True, text=True, check=False
            )
            if proc.returncode != 0 or not out_mp4.is_file():
                # 原视频可能无音轨，退回纯替换音轨
                fallback_cmd = [
                    _ffmpeg(),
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
                    "192k",
                    "-shortest",
                    str(out_mp4),
                ]
                proc2 = await asyncio.to_thread(
                    subprocess.run, fallback_cmd, capture_output=True, text=True, check=False
                )
                if proc2.returncode != 0 or not out_mp4.is_file():
                    raise RuntimeError(f"视频合成失败：{(proc2.stderr or proc.stderr or '')[-500:]}")

            # 5. 自动入库素材库
            with contextlib.suppress(Exception):
                from . import library_extensions

                library_extensions.import_local_paths([str(out_mp4)], tags=["视频译制"])

            self._update(
                task_id,
                status="completed",
                stage="done",
                progress=100,
                output_path=str(out_mp4),
                finished_at=_now(),
            )
        except Exception as exc:
            self._update(
                task_id,
                status="failed",
                stage="failed",
                error=str(exc),
                finished_at=_now(),
            )


video_dub_manager = VideoDubManager()
