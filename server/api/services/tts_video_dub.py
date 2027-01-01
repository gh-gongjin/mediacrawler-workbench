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
            from . import task_store

            # 先从 SQLite WAL 读取
            for item in task_store.list_tasks("video_dub", limit=50):
                if item.get("id"):
                    self._tasks[str(item["id"])] = item
            # 首次迁移遗留 JSON 文件
            path = _tasks_path()
            if not self._tasks and path.is_file():
                with contextlib.suppress(OSError, json.JSONDecodeError):
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        for item in data:
                            if isinstance(item, dict) and item.get("id"):
                                tid = str(item["id"])
                                self._tasks[tid] = item
                                task_store.upsert("video_dub", tid, item)

    def _persist(self, task_id: Optional[str] = None) -> None:
        from . import task_store

        with self._lock:
            if task_id and task_id in self._tasks:
                task_store.upsert("video_dub", task_id, self._tasks[task_id])
            else:
                for tid, payload in self._tasks.items():
                    task_store.upsert("video_dub", tid, payload)
            task_store.prune("video_dub", keep=50)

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
            snapshot = dict(task)
        self._persist(task_id)
        with contextlib.suppress(Exception):
            from .event_bus import event_bus

            event_bus.publish(
                "video_dub.updated",
                {
                    "id": task_id,
                    "status": snapshot.get("status"),
                    "stage": snapshot.get("stage"),
                    "progress": snapshot.get("progress"),
                },
            )

    def retry_task(self, task_id: str) -> Dict[str, Any]:
        """断点重试失败任务：复用已完成的识别、翻译或伴奏分离缓存。"""
        self._ensure_loaded()
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                raise FileNotFoundError(f"译制任务不存在：{task_id}")
            task["status"] = "queued"
            task["error"] = None
            task["finished_at"] = None
            snapshot = dict(task)
        self._persist(task_id)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._run_task(task_id))
        except RuntimeError:
            pass
        return snapshot

    def create_task(
        self,
        media_path: str,
        voice_id: str,
        target_lang: str = "none",
        keep_bgm: bool = True,
        original_volume: float = 0.15,
        speed: float = 1.0,
        title: str = "",
        use_llm_refine: bool = True,
        separate_bgm: bool = True,
        burn_subtitles: bool = True,
        bilingual_subtitles: bool = True,
        custom_glossary: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        self._ensure_loaded()
        video_path = _resolve_video_path(media_path)
        clean_title = (title or "").strip() or f"{video_path.stem} · 译制配音"
        clean_glossary = {
            str(k).strip(): str(v).strip()
            for k, v in (custom_glossary or {}).items()
            if str(k).strip() and str(v).strip()
        }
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
            "use_llm_refine": bool(use_llm_refine),
            "separate_bgm": bool(separate_bgm),
            "burn_subtitles": bool(burn_subtitles),
            "bilingual_subtitles": bool(bilingual_subtitles),
            "custom_glossary": clean_glossary,
            "glossary": dict(clean_glossary),
            "bgm_engine": "",
            "bilingual_srt_path": "",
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
            # 1. 提取原视频语音文本 + 语义重切分时间轴（断点复用 cues_cache）
            from . import subtitle_refine
            from .subtitle import subtitle_manager

            cached_cues = task.get("cues_cache")
            if isinstance(cached_cues, list) and cached_cues:
                src_lang = str(task.get("src_lang") or "en")
                cues = [(float(s), float(e), str(t)) for s, e, t in cached_cues]
                source_text = str(task.get("transcript") or "\n".join(t for _s, _e, t in cues))
            else:
                self._update(task_id, status="processing", stage="transcribing", progress=10)
                src_lang, raw_cues, _duration = await subtitle_manager.transcribe_path(video_path)
                if not raw_cues:
                    raise RuntimeError("未从原视频中识别到人声字幕")
                cues = subtitle_refine.resegment_cues_semantic(raw_cues, lang=src_lang or "en") or raw_cues
                source_text = "\n".join(text.strip() for _s, _e, text in cues if text.strip()).strip()
                self._update(
                    task_id,
                    src_lang=src_lang or "en",
                    cues_cache=[[s, e, t] for s, e, t in cues],
                    transcript=source_text[:4000],
                    progress=25,
                )

            # 2. 自动术语表 + 三步精翻（断点复用 translated_cues_cache）
            dub_text = source_text
            translated_cues = cues
            target_lang = str(task.get("target_lang") or "none").lower()
            merged_glossary: Dict[str, str] = dict(task.get("glossary") or task.get("custom_glossary") or {})
            cached_translated = task.get("translated_cues_cache")
            if isinstance(cached_translated, list) and cached_translated:
                translated_cues = [(float(s), float(e), str(t)) for s, e, t in cached_translated]
                dub_text = "\n".join(t.strip() for _s, _e, t in translated_cues if t.strip()).strip()
            elif target_lang not in ("", "none") and target_lang != (src_lang or "").lower():
                self._update(task_id, stage="translating", progress=35)
                translated_via_llm = False
                if bool(task.get("use_llm_refine", True)):
                    try:
                        from . import model_settings

                        llm_cfg = model_settings.resolve_settings()
                        auto_glossary = await asyncio.to_thread(
                            subtitle_refine.extract_glossary,
                            lambda cfg, sys_p, u_txt: model_settings.chat_complete(
                                cfg,
                                [{"role": "system", "content": sys_p}, {"role": "user", "content": u_txt}],
                            ),
                            llm_cfg,
                            source_text,
                            source_lang=src_lang or "en",
                            target_lang=target_lang,
                        )
                        combined = dict(auto_glossary)
                        combined.update(merged_glossary)
                        merged_glossary = combined
                        self._update(task_id, glossary=merged_glossary)

                        src_lines = [t for _s, _e, t in cues]
                        draft_lines = await asyncio.to_thread(
                            subtitle_manager._ask_llm_translation,
                            llm_cfg,
                            f"将下列编号字幕逐条直译为自然{target_lang}，只返回对应行数的译文。",
                            src_lines,
                        )
                        if draft_lines and len(draft_lines) == len(cues):
                            refined_lines = await asyncio.to_thread(
                                subtitle_refine.refine_batch_three_step,
                                subtitle_manager._ask_llm_translation,
                                llm_cfg,
                                src_lines,
                                draft_lines,
                                source_lang=src_lang or "en",
                                target_lang=target_lang,
                                glossary=merged_glossary,
                            )
                            translated_cues = [
                                (s, e, rt) for (s, e, _), rt in zip(cues, refined_lines)
                            ]
                            dub_text = "\n".join(rt.strip() for rt in refined_lines if rt.strip()).strip()
                            translated_via_llm = True
                    except Exception:
                        translated_via_llm = False

                if not translated_via_llm:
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
                            50,
                        )
                        dub_text = "\n".join(t.strip() for _s, _e, t in translated_cues if t.strip()).strip()
                    else:
                        raise RuntimeError(
                            "大模型与离线 M2M100 翻译均不可用，请先在「模型设置」配置 API Key 或下载翻译模型"
                        )
            self._update(
                task_id,
                translated_text=dub_text[:4000],
                translated_cues_cache=[[s, e, t] for s, e, t in translated_cues],
                progress=50,
            )

            out_dir = _output_root()
            out_dir.mkdir(parents=True, exist_ok=True)
            srt_path = out_dir / f"{task_id}.bilingual.srt"
            try:
                if bool(task.get("bilingual_subtitles", True)) and translated_cues is not cues:
                    srt_content = subtitle_refine.format_bilingual_srt(
                        cues,
                        translated_cues,
                        source_lang=src_lang or "en",
                        target_lang=target_lang or "zh",
                    )
                else:
                    srt_content = subtitle_refine.format_bilingual_srt(
                        translated_cues,
                        translated_cues,
                        source_lang=target_lang or src_lang or "zh",
                        target_lang=target_lang or src_lang or "zh",
                    )
                if srt_content.strip():
                    srt_path.write_text(srt_content, encoding="utf-8")
                    self._update(task_id, bilingual_srt_path=str(srt_path))
            except Exception:
                pass

            # 3. 消原人声保留纯 BGM（可选）
            keep_bgm = bool(task.get("keep_bgm", True))
            orig_vol = float(task.get("original_volume", 0.15))
            bgm_source_path = video_path
            if keep_bgm and bool(task.get("separate_bgm", True)) and orig_vol > 0.01:
                self._update(task_id, stage="separating", progress=54)
                try:
                    from . import vocal_separator

                    sep_res = await asyncio.to_thread(
                        vocal_separator.separate_audio,
                        video_path,
                        output_dir=out_dir,
                        mode="accompaniment",
                    )
                    accomp = sep_res.get("accompaniment_path")
                    if accomp and Path(str(accomp)).is_file():
                        bgm_source_path = Path(str(accomp))
                        self._update(task_id, bgm_engine=str(sep_res.get("engine") or ""))
                except Exception:
                    bgm_source_path = video_path

            # 4. 使用音色库合成新配音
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

            # 5. FFmpeg 混音 / 替换音轨 + 可选硬字幕烧录输出 MP4
            self._update(task_id, stage="muxing", progress=90)
            out_mp4 = out_dir / f"{task_id}.mp4"
            burn_subs = bool(task.get("burn_subtitles", True)) and srt_path.is_file()

            if keep_bgm and orig_vol > 0.01:
                if bgm_source_path != video_path:
                    cmd = [
                        _ffmpeg(),
                        "-y",
                        "-i",
                        str(video_path),
                        "-i",
                        str(bgm_source_path),
                        "-i",
                        str(audio_path),
                        "-filter_complex",
                        f"[1:a]volume={orig_vol:.2f}[bgm];[bgm][2:a]amix=inputs=2:duration=first:dropout_transition=2[aout]",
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

            if burn_subs and out_mp4.is_file():
                burned_mp4 = out_dir / f"{task_id}.burned.mp4"
                escaped_srt = str(srt_path).replace("\\", "/").replace(":", "\\:")
                burn_cmd = [
                    _ffmpeg(),
                    "-y",
                    "-i",
                    str(out_mp4),
                    "-vf",
                    f"subtitles='{escaped_srt}':force_style='Fontsize=18,OutlineColour=&H80000000,BorderStyle=3'",
                    "-c:a",
                    "copy",
                    str(burned_mp4),
                ]
                burn_proc = await asyncio.to_thread(
                    subprocess.run, burn_cmd, capture_output=True, text=True, check=False
                )
                if burn_proc.returncode == 0 and burned_mp4.is_file() and burned_mp4.stat().st_size > 0:
                    burned_mp4.replace(out_mp4)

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
