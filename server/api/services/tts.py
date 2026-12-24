# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""语音合成任务与音色档案。

切句、拼接、落盘、任务持久化、下载编排都在主进程；只有「加载模型 + 合成一句」
在独立运行时的 worker 里（``tts_engine``）。这样主进程不 import torch，
主安装包也不用背 1GB 的运行时。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import struct
import subprocess
import threading
import uuid
import wave
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths
from media_downloader.ffmpeg import ffmpeg_path
from tools import utils

from ..schemas.tts import (
    TtsGpu,
    TtsModelsStatus,
    TtsRuntimeStatus,
    TtsStatusResponse,
    TtsTask,
    TtsTasksResponse,
    TtsVoice,
    TtsVoiceQuality,
)
from . import notifications, sense_voice, tts_audio, tts_common, tts_models, tts_pronunciation, tts_providers, tts_runtime, tts_voice_design
from .tts_engine import TtsEngineError, tts_engine

TASKS_PATH = Path(paths.RUNTIME_DIR) / "tts_tasks.json"
RESTART_INTERRUPTED = "服务重启，合成已中断"
MAX_CONCURRENT = 1
TASK_TEXT_LIMIT = 200
MAX_SENTENCES = 200
SENTENCE_GAP_MS = 120
PREVIEW_TEXT_LIMIT = 100
PREVIEW_DEFAULT_TEXT = "你好，我是这个音色的合成试听片段。"

_VAD_PARAMETERS = {
    "threshold": 0.5,
    "min_speech_duration_ms": 250,
    "max_speech_duration_s": 10.0,
    "min_silence_duration_ms": 300,
    "speech_pad_ms": 100,
}


class TtsError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class TtsCanceled(Exception):
    pass


def _now() -> str:
    return tts_common.now()


def _voices_root() -> Path:
    return Path(paths.DATA_DIR) / "voices"


def _builtin_voices_root() -> Path:
    return Path(__file__).resolve().parent.parent / "assets" / "builtin_voices"


def _tts_output_root() -> Path:
    return Path(paths.DATA_DIR) / "tts"


def _preview_root() -> Path:
    return Path(paths.RUNTIME_DIR) / "tts_preview"


def _preview_path(voice_id: str) -> Path:
    return _preview_root() / f"{voice_id}.wav"


def _remove_children(folder: Path) -> None:
    for child in folder.glob("*"):
        with contextlib.suppress(OSError):
            child.unlink()
    with contextlib.suppress(OSError):
        folder.rmdir()


def _material_path(ref: str) -> Path:
    """素材路径是相对 ``DATA_HOME`` 的 ``data/…``，与素材库同一套口径。"""
    text = (ref or "").strip()
    parts = Path(text).parts
    if (
        not text
        or text.startswith(("/", "\\"))
        or Path(text).is_absolute()
        or Path(text).drive
        or ".." in parts
    ):
        raise TtsError("文件路径不合法", text, status_code=403)
    home = Path(paths.DATA_HOME).resolve()
    candidate = (home / text).resolve()
    try:
        candidate.relative_to(home)
    except ValueError as exc:
        raise TtsError("文件路径不合法", text, status_code=403) from exc
    if not candidate.is_file():
        raise TtsError("找不到这个素材文件", text, status_code=404)
    return candidate


def _resolve_media(source_kind: Optional[str], source_ref: Optional[str]) -> Optional[Path]:
    ref = (source_ref or "").strip()
    if not ref:
        return None
    if source_kind == "download":
        from .link_download import LinkDownloadError, link_download_manager

        try:
            return link_download_manager.media_path(ref)
        except LinkDownloadError as exc:
            raise TtsError(exc.message, exc.detail, exc.status_code) from exc
    return _material_path(ref)


def _ffmpeg() -> str:
    executable = ffmpeg_path()
    if not executable:
        raise TtsError("缺少 ffmpeg，无法处理音频", status_code=500)
    return executable


def _wav_info(path: Path) -> Tuple[int, int, int, float]:
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
    except (OSError, wave.Error) as exc:
        raise TtsError("音频文件无法解析", str(exc), status_code=400) from exc
    return channels, width, rate, frames / max(1, rate)


WAVEFORM_BINS = 560


def _waveform_peaks(path: Path, bins: int = WAVEFORM_BINS) -> Tuple[List[float], float]:
    """把参考音频压成等宽的峰值柱：前端按画布宽度取样画波形。"""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.readframes(handle.getnframes())
    except (OSError, wave.Error) as exc:
        raise TtsError("音频文件无法解析", str(exc), status_code=400) from exc
    if width == 1:
        samples: List[int] = [value - 128 for value in frames]
        full_scale = 128.0
    elif width == 2:
        samples = list(struct.unpack(f"<{len(frames) // 2}h", frames))
        full_scale = 32768.0
    else:
        raise TtsError("音频格式不支持", "参考音频需要 8 位或 16 位 PCM", status_code=400)
    if channels > 1:
        samples = samples[::channels]
    if not samples:
        raise TtsError("参考音频是空的", path.name, status_code=400)
    step = len(samples) / bins
    peaks: List[float] = []
    for index in range(bins):
        start = int(index * step)
        end = max(start + 1, int((index + 1) * step))
        chunk = samples[start:end]
        peaks.append(max((abs(value) for value in chunk), default=0) / full_scale)
    loudest = max(peaks) or 1.0
    # 归一 + 轻微压缩：弱句也看得见，安静段不会被拉满
    return [round(min(1.0, (peak / loudest) ** 0.75), 3) for peak in peaks], len(samples) / max(1, rate)


def _engine_failure_message(exc: Exception) -> str:
    message = (getattr(exc, "message", "") or str(exc))[:1000]
    if isinstance(exc, TtsEngineError):
        log_path = getattr(tts_engine, "log_path", "")
        if log_path:
            message = f"{message}（日志：{log_path}）"
    return message


class TtsManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._texts: Dict[str, str] = {}
        self._runners: Dict[str, asyncio.Task] = {}
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT)
        self._downloads: Dict[str, Dict[str, Any]] = {}
        self._download_threads: Dict[str, threading.Thread] = {}
        self._preview_progress: Dict[str, Dict[str, Any]] = {}
        self._quality_cache: Dict[str, Tuple[float, TtsVoiceQuality]] = {}
        self._voices_cache: Dict[str, Tuple[Tuple[float, float, bool], TtsVoice]] = {}
        self._voices_cache_root: str = ""
        self._load()
        if "PYTEST_CURRENT_TEST" not in os.environ:
            self.seed_builtin_voices()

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
            complete = bool(item.pop("complete", False))
            if item.get("status") in ("queued", "processing"):
                output = Path(str(item.get("output_path") or ""))
                _finalize_interrupted(output, str(item.get("format") or "wav"))
                if complete and output.is_file() and output.stat().st_size > 0:
                    item["status"] = "completed"
                    item["progress"] = 100
                    item["stage"] = ""
                    item["error"] = None
                    item["output_size"] = output.stat().st_size
                    item["finished_at"] = item.get("finished_at") or _now()
                else:
                    item["status"] = "failed"
                    item["error"] = RESTART_INTERRUPTED
                    item["stage"] = ""
                    done = int(item.get("sentence_done") or 0)
                    if done and output.is_file() and output.stat().st_size > 0:
                        # 边合成边落盘，中断时已经合好的部分仍然可听
                        item["output_size"] = output.stat().st_size
                        item["error"] = f"{RESTART_INTERRUPTED}（已保留前 {done} 句）"
                    item["finished_at"] = item.get("finished_at") or _now()
            self._tasks[task_id] = item
            sentences = item.get("sentences")
            if isinstance(sentences, list) and sentences:
                self._texts[task_id] = "".join(str(part) for part in sentences)

    def _persist(self) -> None:
        payload = [
            {key: value for key, value in task.items() if not key.startswith("_")}
            for task in self._tasks.values()
        ]
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(TASKS_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)

    def _public(self, task: Dict[str, Any]) -> TtsTask:
        output = Path(str(task.get("output_path") or ""))
        return TtsTask(
            id=str(task.get("id") or ""),
            status=task.get("status") or "queued",
            stage=task.get("stage") or "",
            progress=int(task.get("progress") or 0),
            text_preview=str(task.get("text_preview") or ""),
            voice_id=str(task.get("voice_id") or ""),
            voice_name=str(task.get("voice_name") or ""),
            format=task.get("format") or "wav",
            speed=float(task.get("speed") or 1.0),
            instruct=str(task.get("instruct") or ""),
            sentence_total=int(task.get("sentence_total") or 0),
            sentence_done=int(task.get("sentence_done") or 0),
            current_sentence=str(task.get("current_sentence") or ""),
            output_path=tts_common.display_path(output) if str(output) else "",
            output_name=output.name if str(output) else "",
            output_size=task.get("output_size"),
            duration=float(task.get("duration") or 0),
            source_kind=task.get("source_kind"),
            source_ref=task.get("source_ref"),
            title=str(task.get("title") or ""),
            error=task.get("error"),
            created_at=str(task.get("created_at") or ""),
            finished_at=task.get("finished_at"),
        )

    # ------------------------------------------------------------------ 状态

    def _ensure_engine_ready(self) -> str:
        """校验当前活跃引擎是否就绪，返回 provider_id。"""
        pid = tts_providers.active_provider_id()
        if pid == "cosyvoice3":
            if not tts_runtime.is_ready():
                raise TtsError(
                    "语音引擎未安装", "首次使用需要安装运行时（约 1GB）并下载权重（约 5.1GB）", status_code=409
                )
            if not tts_models.is_ready():
                raise TtsError("缺语音模型（约 5.1GB）", "请先在语音合成窗口下载模型", status_code=409)
            return pid
        ok, err = tts_providers.validate_active_external()
        if not ok:
            raise TtsError("外部语音引擎配置不完整", err, status_code=409)
        return pid

    async def _synthesize_sentence(
        self,
        ident: str,
        sentence: str,
        ref_text: str,
        ref_wav: Path,
        out_wav: Path,
        speed: float,
        instruct: str,
        provider_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        pid = provider_id or tts_providers.active_provider_id()
        if pid == "cosyvoice3":
            return await asyncio.to_thread(
                tts_engine.synthesize,
                ident,
                sentence,
                ref_text,
                ref_wav,
                out_wav,
                speed,
                instruct,
            )
        try:
            await tts_providers.synthesize_external_wav(
                sentence,
                out_wav,
                speed=speed,
                instruct=instruct,
                provider_override=pid,
                ffmpeg_bin=_ffmpeg(),
            )
        except Exception as exc:
            raise TtsError(f"外部 TTS 合成失败 ({pid})", str(exc)[:300], status_code=500) from exc
        return {"type": "done"}

    def status(self) -> TtsStatusResponse:
        runtime = tts_runtime.status()
        runtime["download"] = self._download_state("runtime", runtime["download"])
        models = tts_models.status()
        models["download"] = self._download_state("models", models["download"])
        active_provider = tts_providers.active_provider_id()
        ext_ok = False
        if active_provider != "cosyvoice3":
            ext_ok, _ = tts_providers.validate_active_external()
        local_ready = bool(runtime.get("ready") and models.get("ready"))
        latest = self._latest_task()
        active = next(
            (
                task
                for task in self._tasks.values()
                if task.get("status") in ("queued", "processing")
            ),
            None,
        )
        return TtsStatusResponse(
            runtime=TtsRuntimeStatus(**runtime),
            models=TtsModelsStatus(**models),
            gpu=TtsGpu(**tts_runtime.probe_device()),
            models_dir=str(paths.MODELS_DIR),
            runtimes_dir=str(tts_runtime.runtime_root()),
            voices=self.voices(),
            task=self._public(latest) if latest else None,
            active_task=self._public(active) if active else None,
            instruct=getattr(tts_engine, "instruct_supported", None)
            if active_provider == "cosyvoice3"
            else True,
            active_provider=active_provider,
            external_ready=ext_ok,
            engines=[
                {
                    "id": "cosyvoice3",
                    "name": "CosyVoice 3",
                    "ready": local_ready,
                    "features": ["zero_shot", "instruct", "voice_design", "dialogue"],
                },
                *[
                    {
                        "id": meta["id"],
                        "name": meta["name"],
                        "ready": bool(meta["configured"]),
                        "category": meta["category"],
                    }
                    for meta in tts_providers.public_config()["providers"]
                    if meta["id"] != "cosyvoice3"
                ],
            ],
            openai_api_path="/v1/audio/speech",
        )

    def _latest_task(self) -> Optional[Dict[str, Any]]:
        if not self._tasks:
            return None
        return max(self._tasks.values(), key=lambda task: str(task.get("created_at") or ""))

    def _download_state(self, key: str, base: Dict[str, Any]) -> Dict[str, Any]:
        current = self._downloads.get(key)
        if current is None:
            return base
        merged = dict(base)
        merged.update(current)
        # base 里的字节是每次轮询现算的，内存里那份只有进度回调才会更新，不能反过来盖掉
        live = int(base.get("bytes") or 0)
        merged["bytes"] = live
        if current.get("status") == "downloading":
            expected = int(current.get("expected_bytes") or base.get("expected_bytes") or 0)
            if expected > 0:
                merged["progress"] = min(
                    99, max(int(current.get("progress") or 0), live * 100 // expected)
                )
        return merged

    # ------------------------------------------------------------------ 下载

    def install_runtime(self, variant: str = "cpu") -> Dict[str, Any]:
        if variant not in ("cpu", "cuda"):
            raise TtsError("未知的运行时版本", variant, status_code=400)
        thread = self._download_threads.get("runtime")
        if thread is not None and thread.is_alive():
            raise TtsError("语音引擎正在安装", "请等待当前安装完成", status_code=409)
        current = str(tts_runtime.status().get("variant") or "") if tts_runtime.is_ready() else ""
        if current == variant:
            return self.status().runtime.model_dump()
        if current:
            active = next(
                (task for task in self._tasks.values() if task.get("status") in ("queued", "processing")),
                None,
            )
            if active is not None:
                raise TtsError("正在合成，暂不能切换运行时", "等当前任务结束后再试", status_code=409)
            tts_engine.shutdown()

        def progress(value: int, expected: int) -> None:
            state = self._downloads.setdefault("runtime", tts_common.idle_download())
            state.update(status="downloading", progress=value, expected_bytes=expected)

        def worker() -> None:
            state = self._downloads.setdefault("runtime", tts_common.idle_download())
            state.update(
                status="downloading",
                progress=0,
                expected_bytes=tts_runtime.EXPECTED_BYTES.get(variant, 0),
                started_at=_now(),
                error=None,
                message="",
            )
            try:
                tts_runtime.install(variant, on_progress=progress)
                state.update(status="completed", progress=100, finished_at=_now())
            except Exception as exc:  # noqa: BLE001 - 原因原样给前端
                message = getattr(exc, "message", str(exc))
                detail = getattr(exc, "detail", "")
                state.update(
                    status="failed",
                    error=(message + ("：" + detail if detail else ""))[:2000],
                    finished_at=_now(),
                )
                utils.logger.warning(f"[Tts] 运行时安装失败: {message} {detail}")

        self._downloads["runtime"] = tts_common.idle_download(
            status="downloading",
            expected=tts_runtime.EXPECTED_BYTES.get(variant, 0),
            started_at=_now(),
        )
        thread = threading.Thread(target=worker, name="tts-runtime-install", daemon=True)
        self._download_threads["runtime"] = thread
        thread.start()
        return self.status().runtime.model_dump()

    def download_models(self) -> Dict[str, Any]:
        if not tts_runtime.is_ready():
            raise TtsError(
                "请先安装语音引擎", "运行时约 1GB，装好后再下载 5.1GB 权重", status_code=409
            )
        thread = self._download_threads.get("models")
        if thread is not None and thread.is_alive():
            raise TtsError("语音模型正在下载", "请等待当前下载完成", status_code=409)
        if tts_models.is_ready():
            return self.status().models.model_dump()

        def worker() -> None:
            state = self._downloads.setdefault("models", tts_common.idle_download())
            state.update(
                status="downloading",
                progress=0,
                expected_bytes=tts_models.EXPECTED_BYTES,
                started_at=_now(),
                error=None,
            )
            try:
                # 前端拿 message 显示当前在下哪个文件：镜像对 2GB 大文件要先回源，
                # 首字节可能几分钟才到，光看百分比会以为卡死了
                tts_models.download(on_file=lambda name: state.update(message=name))
                state.update(status="completed", progress=100, message="", finished_at=_now())
            except Exception as exc:  # noqa: BLE001
                message = getattr(exc, "message", str(exc))
                detail = getattr(exc, "detail", "")
                state.update(
                    status="failed",
                    error=(message + ("：" + detail if detail else ""))[:2000],
                    finished_at=_now(),
                )
                utils.logger.warning(f"[Tts] 权重下载失败: {message} {detail}")

        self._downloads["models"] = tts_common.idle_download(
            status="downloading",
            expected=tts_models.EXPECTED_BYTES,
            started_at=_now(),
        )
        thread = threading.Thread(target=worker, name="tts-model-download", daemon=True)
        self._download_threads["models"] = thread
        thread.start()
        return self.status().models.model_dump()

    def apply_models_dir(self) -> None:
        """设置页切过模型目录后由调用方通知；下载中的任务不许切。"""
        thread = self._download_threads.get("models")
        if thread is not None and thread.is_alive():
            raise TtsError("正在下载语音模型", "下载完成后再切换目录", status_code=409)
        tts_engine.shutdown()
        self._downloads.pop("models", None)

    # ------------------------------------------------------------------ 音色

    def seed_builtin_voices(self, force: bool = False) -> int:
        """首次启动幂等同步内置音色到数据目录；force=True 时恢复被用户删除的内置音色。"""
        src_root = _builtin_voices_root()
        if not src_root.is_dir():
            return 0
        dst_root = _voices_root()
        dst_root.mkdir(parents=True, exist_ok=True)
        marker_path = dst_root / ".builtin_seeded.json"
        seeded: set[str] = set()
        if marker_path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError):
                raw = json.loads(marker_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    seeded = {str(item) for item in raw}

        added = 0
        for folder in sorted(src_root.iterdir()):
            if not folder.is_dir():
                continue
            ref = folder / "ref.wav"
            meta = folder / "meta.json"
            if not ref.is_file() or not meta.is_file():
                continue
            vid = folder.name
            if not force and vid in seeded:
                continue
            target = dst_root / vid
            if not (target / "ref.wav").is_file() or not (target / "meta.json").is_file():
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ref, target / "ref.wav")
                shutil.copy2(meta, target / "meta.json")
                self._voices_cache.pop(vid, None)
                added += 1
            seeded.add(vid)

        with contextlib.suppress(OSError):
            marker_path.write_text(
                json.dumps(sorted(seeded), ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        return added

    def restore_builtin_voices(self) -> List[TtsVoice]:
        """一键恢复所有缺失的内置音色，并返回最新音色列表。"""
        self.seed_builtin_voices(force=True)
        return self.voices()

    def _build_voice(self, folder: Path, meta: Optional[Dict[str, Any]] = None) -> TtsVoice:
        if meta is None:
            meta = self._voice_meta(folder)
        ref = folder / "ref.wav"
        return TtsVoice(
            id=folder.name,
            name=str(meta.get("name") or folder.name),
            duration=float(meta.get("duration") or 0),
            prompt_text=str(meta.get("prompt_text") or ""),
            ref_path=tts_common.display_path(ref),
            source=str(meta.get("source") or "upload"),
            created_at=str(meta.get("created_at") or ""),
            tags=[
                str(tag).strip()
                for tag in (meta.get("tags") or [])
                if str(tag).strip()
            ][:8],
            default_speed=max(0.5, min(2.0, float(meta.get("default_speed") or 1.0))),
            default_instruct=str(meta.get("default_instruct") or "").strip()[:200],
            has_original=(folder / "ref.orig.wav").is_file(),
            quality=self._quality_of(folder.name, folder, meta),
        )

    def voices(self) -> List[TtsVoice]:
        root = _voices_root()
        root_key = str(root)
        if self._voices_cache_root != root_key:
            self._voices_cache.clear()
            self._voices_cache_root = root_key
        result: List[TtsVoice] = []
        if not root.is_dir():
            self._voices_cache.clear()
            return result
        seen_ids: set[str] = set()
        for folder in sorted(root.iterdir()):
            if not folder.is_dir():
                continue
            meta_path = folder / "meta.json"
            ref = folder / "ref.wav"
            if not meta_path.is_file() or not ref.is_file():
                continue
            seen_ids.add(folder.name)
            try:
                stamp = (
                    meta_path.stat().st_mtime,
                    ref.stat().st_mtime,
                    (folder / "ref.orig.wav").is_file(),
                )
            except OSError:
                continue
            cached = self._voices_cache.get(folder.name)
            if cached is not None and cached[0] == stamp:
                result.append(cached[1])
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            voice = self._build_voice(folder, meta)
            self._voices_cache[folder.name] = (stamp, voice)
            result.append(voice)
        for stale_id in list(self._voices_cache):
            if stale_id not in seen_ids:
                self._voices_cache.pop(stale_id, None)
        result.sort(key=lambda voice: voice.created_at)
        return result

    def _quality_of(
        self, voice_id: str, folder: Path, meta: Dict[str, Any]
    ) -> Optional[TtsVoiceQuality]:
        """老音色没存过质检就现算一次，按参考音频的修改时间缓存。"""
        stored = meta.get("quality")
        if isinstance(stored, dict) and stored.get("level"):
            with contextlib.suppress(TypeError, ValueError):
                return TtsVoiceQuality(**stored)
        ref = folder / "ref.wav"
        try:
            stamp = ref.stat().st_mtime
        except OSError:
            return None
        cached = self._quality_cache.get(voice_id)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            quality = TtsVoiceQuality(**tts_audio.analyze(ref))
        except (OSError, ValueError) as exc:
            utils.logger.warning(f"[Tts] 音色 {voice_id} 质检失败: {exc}")
            return None
        self._quality_cache[voice_id] = (stamp, quality)
        return quality

    def voice_quality(self, voice_id: str, refresh: bool = False) -> TtsVoiceQuality:
        folder = self._voice_folder(voice_id)
        meta = self._voice_meta(folder)
        if refresh:
            meta.pop("quality", None)
            self._quality_cache.pop(voice_id, None)
        quality = self._quality_of(voice_id, folder, meta)
        if quality is None:
            raise TtsError("参考音频读不出来", voice_id, status_code=422)
        if meta.get("quality") != quality.model_dump():
            meta["quality"] = quality.model_dump()
            (folder / "meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        return quality

    def _voice_folder(self, voice_id: str) -> Path:
        folder = _voices_root() / (voice_id or "").strip()
        if not voice_id or not folder.is_dir() or not (folder / "ref.wav").is_file():
            raise TtsError("找不到这个音色", voice_id, status_code=404)
        return folder

    def _voice_meta(self, folder: Path) -> Dict[str, Any]:
        try:
            return json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def create_voice(
        self,
        name: str,
        source_audio: Path,
        source: str = "upload",
        prompt_text: str = "",
        start: float = 0.0,
        duration: float = 10.0,
    ) -> TtsVoice:
        clean = (name or "").strip()
        if not clean:
            raise TtsError("请给音色起个名字", status_code=400)
        for voice in self.voices():
            if voice.name == clean:
                raise TtsError("已有同名音色", "换个名字或先删除旧的", status_code=409)
        if not source_audio.is_file():
            raise TtsError("参考音频不存在", str(source_audio), status_code=404)
        start_sec = max(0.0, float(start or 0.0))
        dur_sec = max(3.0, min(15.0, float(duration or 10.0)))
        voice_id = f"vc_{uuid.uuid4().hex[:10]}"
        folder = _voices_root() / voice_id
        folder.mkdir(parents=True, exist_ok=True)
        ref = folder / "ref.wav"
        command = [_ffmpeg(), "-y"]
        if start_sec > 0:
            command.extend(["-ss", f"{start_sec:.2f}"])
        command.extend(
            [
                "-i",
                str(source_audio),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                "-t",
                f"{dur_sec:.2f}",
                str(ref),
            ]
        )
        proc = subprocess.run(command, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not ref.is_file():
            raise TtsError(
                "参考音频处理失败", (proc.stderr or proc.stdout or "")[-1500:], status_code=400
            )
        _channels, _width, _rate, duration = _wav_info(ref)
        if duration < 3:
            with contextlib.suppress(OSError):
                ref.unlink()
            with contextlib.suppress(OSError):
                folder.rmdir()
            raise TtsError("参考音频太短", f"当前 {duration:.1f} 秒，至少需要 3 秒", status_code=400)
        text = (prompt_text or "").strip() or self._auto_prompt_text(ref)
        quality = self._quality_of(voice_id, folder, {})
        meta = {
            "name": clean,
            "prompt_text": text,
            "duration": round(duration, 2),
            "created_at": _now(),
            "source": source,
        }
        if quality is not None:
            meta["quality"] = quality.model_dump()
        (folder / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        return TtsVoice(
            id=voice_id,
            name=clean,
            duration=meta["duration"],
            prompt_text=text,
            ref_path=tts_common.display_path(ref),
            source=source,
            created_at=meta["created_at"],
            quality=quality,
        )

    def _auto_prompt_text(self, ref: Path) -> str:
        """参考音频的原文：克隆时必须与音频内容一致，让 SenseVoice 先转一遍。"""
        try:
            recognized = sense_voice.transcribe_words(ref, vad_parameters=_VAD_PARAMETERS)
        except Exception as exc:  # noqa: BLE001 - 转写失败不阻塞建档案
            utils.logger.warning(f"[Tts] 参考音频转写失败: {exc}")
            return ""
        if not recognized:
            return ""
        _language, words = recognized
        return "".join(item[2] for item in words).strip()

    def transcribe_voice(self, voice_id: str) -> str:
        """重新听一遍参考音频填参考文本：录制时漏字、识别为空都靠它补。"""
        folder = self._voice_folder(voice_id)
        text = self._auto_prompt_text(folder / "ref.wav")
        if not text:
            raise TtsError(
                "没听出这段语音",
                "换一段安静、吐字清楚的参考音频，或手动填写参考文本",
                status_code=422,
            )
        return text

    def update_voice(
        self,
        voice_id: str,
        name: Optional[str],
        prompt_text: Optional[str],
        tags: Optional[List[str]] = None,
        default_speed: Optional[float] = None,
        default_instruct: Optional[str] = None,
    ) -> TtsVoice:
        folder = self._voice_folder(voice_id)
        meta = self._voice_meta(folder)
        if name is not None:
            clean = name.strip()
            if not clean:
                raise TtsError("音色名不能为空", status_code=400)
            for voice in self.voices():
                if voice.id != voice_id and voice.name == clean:
                    raise TtsError("已有同名音色", "换个名字", status_code=409)
            meta["name"] = clean
        if prompt_text is not None:
            meta["prompt_text"] = prompt_text.strip()
        if tags is not None:
            seen: set[str] = set()
            clean_tags: List[str] = []
            for raw in tags:
                tag = str(raw or "").strip()[:16]
                if tag and tag not in seen:
                    seen.add(tag)
                    clean_tags.append(tag)
                if len(clean_tags) >= 8:
                    break
            meta["tags"] = clean_tags
        if default_speed is not None:
            meta["default_speed"] = round(max(0.5, min(2.0, float(default_speed))), 2)
        if default_instruct is not None:
            meta["default_instruct"] = default_instruct.strip()[:200]
        (folder / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        self._voices_cache.pop(voice_id, None)
        return self._build_voice(folder, meta)

    def optimize_voice(
        self,
        voice_id: str,
        start: Optional[float] = None,
        end: Optional[float] = None,
        trim_silence: bool = True,
        normalize: bool = True,
        denoise: bool = False,
    ) -> TtsVoice:
        folder = self._voice_folder(voice_id)
        ref = folder / "ref.wav"
        orig = folder / "ref.orig.wav"
        if not orig.is_file():
            shutil.copy2(ref, orig)
        tmp = folder / "ref.opt.wav"
        command = [_ffmpeg(), "-y"]
        if start is not None and float(start) > 0:
            command.extend(["-ss", f"{float(start):.2f}"])
        if end is not None and float(end) > float(start or 0.0):
            command.extend(["-to", f"{float(end):.2f}"])
        command.extend(["-i", str(ref)])
        filters: List[str] = []
        if denoise:
            filters.append("highpass=f=80,afftdn=nf=-25")
        if trim_silence:
            filters.append(
                "silenceremove=start_periods=1:start_silence=0.15:start_threshold=-40dB,"
                "areverse,"
                "silenceremove=start_periods=1:start_silence=0.15:start_threshold=-40dB,"
                "areverse"
            )
        if normalize:
            filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
        if filters:
            command.extend(["-af", ",".join(filters)])
        command.extend(["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(tmp)])
        proc = subprocess.run(command, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not tmp.is_file():
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise TtsError(
                "音频优化失败", (proc.stderr or proc.stdout or "")[-1500:], status_code=400
            )
        _channels, _width, _rate, duration = _wav_info(tmp)
        if duration < 3.0:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise TtsError(
                "处理后音频不足 3 秒",
                f"当前 {duration:.1f} 秒，请保留更多有效语音",
                status_code=400,
            )
        tmp.replace(ref)
        self._quality_cache.pop(voice_id, None)
        self._voices_cache.pop(voice_id, None)
        meta = self._voice_meta(folder)
        meta["duration"] = round(duration, 2)
        meta.pop("quality", None)
        quality = self._quality_of(voice_id, folder, meta)
        if quality is not None:
            meta["quality"] = quality.model_dump()
        (folder / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        return self._build_voice(folder, meta)

    def restore_voice(self, voice_id: str) -> TtsVoice:
        """恢复优化前的原始参考音频。"""
        folder = self._voice_folder(voice_id)
        ref = folder / "ref.wav"
        orig = folder / "ref.orig.wav"
        if not orig.is_file():
            raise TtsError("没有可还原的原始备份", voice_id, status_code=404)
        orig.replace(ref)
        _channels, _width, _rate, duration = _wav_info(ref)
        self._quality_cache.pop(voice_id, None)
        self._voices_cache.pop(voice_id, None)
        meta = self._voice_meta(folder)
        meta["duration"] = round(duration, 2)
        meta.pop("quality", None)
        quality = self._quality_of(voice_id, folder, meta)
        if quality is not None:
            meta["quality"] = quality.model_dump()
        (folder / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        return self._build_voice(folder, meta)

    def suggest_clips(
        self, source_audio: Path, clip_duration: float = 8.0, max_clips: int = 3
    ) -> List[Dict[str, Any]]:
        """扫描音视频前 180 秒，推荐最干净、无静音且信噪比高的参考片段区间。"""
        if not source_audio.is_file():
            raise TtsError("素材文件不存在", str(source_audio), status_code=404)
        dur = max(3.0, min(15.0, float(clip_duration or 8.0)))
        temp_dir = Path(paths.RUNTIME_DIR) / "tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp_wav = temp_dir / f"suggest-{uuid.uuid4().hex[:8]}.wav"
        try:
            proc = subprocess.run(
                [
                    _ffmpeg(),
                    "-y",
                    "-i",
                    str(source_audio),
                    "-t",
                    "180",
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(temp_wav),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0 or not temp_wav.is_file():
                raise TtsError("无法解析音频轨道", (proc.stderr or "")[-800:], status_code=400)
            samples, rate, channels, scale = tts_audio._read_samples(temp_wav)
        finally:
            with contextlib.suppress(OSError):
                temp_wav.unlink()

        win_samples = int(dur * rate)
        if len(samples) < int(3.0 * rate):
            raise TtsError("音频不足 3 秒", status_code=400)
        if len(samples) <= win_samples:
            info = tts_audio.analyze_samples(samples, rate, channels, scale)
            return [
                {
                    "start": 0.0,
                    "duration": round(len(samples) / rate, 1),
                    "score": info["score"],
                    "level": info["level"],
                    "silence_ratio": info["silence_ratio"],
                    "snr_db": info["snr_db"],
                }
            ]

        step_samples = max(1, int(2.0 * rate))
        candidates: List[Dict[str, Any]] = []
        for offset in range(0, len(samples) - win_samples + 1, step_samples):
            chunk = samples[offset : offset + win_samples]
            info = tts_audio.analyze_samples(chunk, rate, channels, scale)
            # 偏好低静音、高得分、有语音内容的片段
            rank_score = info["score"] - info["silence_ratio"] * 25.0
            candidates.append(
                {
                    "start": round(offset / rate, 1),
                    "duration": round(dur, 1),
                    "score": info["score"],
                    "level": info["level"],
                    "silence_ratio": info["silence_ratio"],
                    "snr_db": info["snr_db"],
                    "_rank": rank_score,
                }
            )
        candidates.sort(key=lambda item: (item["_rank"], item["score"]), reverse=True)
        picked: List[Dict[str, Any]] = []
        for item in candidates:
            if any(abs(item["start"] - prev["start"]) < dur * 0.75 for prev in picked):
                continue
            item.pop("_rank", None)
            picked.append(item)
            if len(picked) >= max_clips:
                break
        return picked

    def export_voice(self, voice_id: str) -> Path:
        """将音色（参考音频 + 元数据 + 专属发音词典）打包导出为 zip。"""
        folder = self._voice_folder(voice_id)
        meta = self._voice_meta(folder)
        temp_dir = Path(paths.RUNTIME_DIR) / "tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        bundle = temp_dir / f"voice-{voice_id}.zip"
        voice_rules = [
            item
            for item in tts_pronunciation.entries(voice_id)
            if item.get("voice_id") == voice_id
        ]
        with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(folder / "ref.wav", arcname="ref.wav")
            zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
            if voice_rules:
                zf.writestr(
                    "pronunciations.json",
                    json.dumps(voice_rules, ensure_ascii=False, indent=2),
                )
        return bundle

    def import_voice(self, zip_path: Path) -> TtsVoice:
        """从导出的 zip 音色包恢复音色及专属发音词典。"""
        if not zip_path.is_file():
            raise TtsError("音色包不存在", status_code=404)
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                if "ref.wav" not in names or "meta.json" not in names:
                    raise TtsError("无效的音色包", "缺少 ref.wav 或 meta.json", status_code=400)
                raw_meta = json.loads(zf.read("meta.json").decode("utf-8"))
                ref_bytes = zf.read("ref.wav")
                rules_raw = (
                    json.loads(zf.read("pronunciations.json").decode("utf-8"))
                    if "pronunciations.json" in names
                    else []
                )
        except TtsError:
            raise
        except (OSError, zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise TtsError("音色包解析失败", str(exc), status_code=400) from exc

        base_name = str(raw_meta.get("name") or "导入音色").strip()[:34] or "导入音色"
        existing_names = {v.name for v in self.voices()}
        final_name = base_name
        suffix = 1
        while final_name in existing_names:
            final_name = f"{base_name[:32]}_{suffix}"
            suffix += 1

        voice_id = f"vc_{uuid.uuid4().hex[:10]}"
        folder = _voices_root() / voice_id
        folder.mkdir(parents=True, exist_ok=True)
        raw_ref = folder / "ref.raw.wav"
        ref = folder / "ref.wav"
        raw_ref.write_bytes(ref_bytes)
        proc = subprocess.run(
            [
                _ffmpeg(),
                "-y",
                "-i",
                str(raw_ref),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(ref),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        with contextlib.suppress(OSError):
            raw_ref.unlink()
        if proc.returncode != 0 or not ref.is_file():
            shutil.rmtree(folder, ignore_errors=True)
            raise TtsError("音色包音频格式无效", (proc.stderr or "")[-600:], status_code=400)
        _ch, _w, _r, duration = _wav_info(ref)
        if duration < 3.0:
            shutil.rmtree(folder, ignore_errors=True)
            raise TtsError("参考音频不足 3 秒", status_code=400)

        quality = self._quality_of(voice_id, folder, {})
        meta: Dict[str, Any] = {
            "name": final_name,
            "prompt_text": str(raw_meta.get("prompt_text") or "").strip()[:2000],
            "duration": round(duration, 2),
            "created_at": _now(),
            "source": "import",
            "tags": [str(t).strip()[:16] for t in (raw_meta.get("tags") or []) if str(t).strip()][:8],
            "default_speed": max(0.5, min(2.0, float(raw_meta.get("default_speed") or 1.0))),
            "default_instruct": str(raw_meta.get("default_instruct") or "").strip()[:200],
        }
        if quality is not None:
            meta["quality"] = quality.model_dump()
        (folder / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        for rule in rules_raw if isinstance(rules_raw, list) else []:
            if isinstance(rule, dict) and rule.get("from") and rule.get("to"):
                with contextlib.suppress(tts_pronunciation.PronunciationError):
                    tts_pronunciation.add(
                        str(rule["from"]),
                        str(rule["to"]),
                        voice_id,
                        bool(rule.get("enabled", True)),
                    )
        self._voices_cache.pop(voice_id, None)
        return self._build_voice(folder, meta)

    def delete_voice(self, voice_id: str) -> None:
        folder = self._voice_folder(voice_id)
        for task in self._tasks.values():
            if task.get("voice_id") == voice_id and task.get("status") in ("queued", "processing"):
                raise TtsError("这个音色正在合成中", "等任务结束再删除", status_code=409)
        for child in folder.iterdir():
            with contextlib.suppress(OSError):
                child.unlink()
        with contextlib.suppress(OSError):
            folder.rmdir()
        with contextlib.suppress(OSError):
            _preview_path(voice_id).unlink()
        self._quality_cache.pop(voice_id, None)
        self._voices_cache.pop(voice_id, None)
        _remove_children(_preview_root() / f"{voice_id}.chunks")

    def _report_preview(
        self,
        voice_id: str,
        stage: str,
        done: int,
        total: int,
        error: Optional[str] = None,
    ) -> None:
        percent = 100 if stage == "done" else (int(done / total * 100) if total else 0)
        self._preview_progress[voice_id] = {
            "voice_id": voice_id,
            "stage": stage,
            "done": max(0, done),
            "total": max(0, total),
            "percent": max(0, min(100, percent)),
            "error": error,
        }

    def preview_progress(self, voice_id: str) -> Dict[str, Any]:
        """试听的实时进度；没在合成就是 idle。只读内存，不碰运行时。"""
        state = self._preview_progress.get(voice_id)
        if state is None:
            return {
                "voice_id": voice_id,
                "stage": "idle",
                "done": 0,
                "total": 0,
                "percent": 0,
                "error": None,
            }
        return dict(state)

    async def preview_voice(
        self, voice_id: str, text: str = "", speed: float = 1.0, instruct: str = ""
    ) -> Dict[str, Any]:
        """用这个音色读一段话确认效果：只落临时目录，不进任务列表。"""
        provider_id = self._ensure_engine_ready()
        folder = self._voice_folder(voice_id)
        reference_text = str(self._voice_meta(folder).get("prompt_text") or "").strip()
        if provider_id == "cosyvoice3" and not reference_text:
            raise TtsError(
                "音色缺少参考文本",
                "先填写或重新识别参考文本，否则音色和韵律都会走样",
                status_code=409,
            )
        body = (text or "").strip() or PREVIEW_DEFAULT_TEXT
        if len(body) > PREVIEW_TEXT_LIMIT:
            raise TtsError("试听文本过长", f"一次性最多 {PREVIEW_TEXT_LIMIT} 字", status_code=400)
        body = tts_pronunciation.apply(body, voice_id)[0]
        sentences = tts_common.split_sentences(body)
        if not sentences:
            raise TtsError("没有可合成的文字", status_code=400)

        target = _preview_path(voice_id)
        # 先写 .part 再改名：重合成中途失败也不会把上一版能听的片段弄坏
        work = target.with_name(target.name + ".part")
        chunks_dir = _preview_root() / f"{voice_id}.chunks"
        async with self._semaphore:
            writer: Optional[_LiveWav] = None
            try:
                self._report_preview(voice_id, "loading", 0, len(sentences))
                _remove_children(chunks_dir)
                chunks_dir.mkdir(parents=True, exist_ok=True)
                if provider_id == "cosyvoice3":
                    variant = str(tts_runtime.status().get("variant") or "cpu")
                    device = "cuda" if variant == "cuda" else "cpu"
                    await asyncio.to_thread(tts_engine.ensure_loaded, device)
                writer = _LiveWav(work)
                for index, sentence in enumerate(sentences):
                    self._report_preview(voice_id, "synthesizing", index, len(sentences))
                    chunk = chunks_dir / f"{index:04d}.wav"
                    try:
                        result = await self._synthesize_sentence(
                            f"preview-{voice_id}-{index}",
                            sentence,
                            reference_text,
                            folder / "ref.wav",
                            chunk,
                            float(speed or 1.0),
                            instruct,
                            provider_id=provider_id,
                        )
                    except TtsEngineError as exc:
                        raise TtsError(_engine_failure_message(exc), status_code=500) from exc
                    if result.get("type") == "canceled":
                        raise TtsError("试听已取消", "重新点一次合成", status_code=409)
                    if not chunk.is_file():
                        raise TtsError("合成没有产出音频", f"第 {index + 1} 句", status_code=500)
                    await asyncio.to_thread(writer.append, chunk)
                    self._report_preview(voice_id, "synthesizing", index + 1, len(sentences))
                self._report_preview(voice_id, "merging", len(sentences), len(sentences))
                writer.close()
                writer = None
                os.replace(work, target)
                self._report_preview(voice_id, "done", len(sentences), len(sentences))
            except Exception as exc:
                current = self._preview_progress.get(voice_id) or {}
                message = getattr(exc, "message", "") or str(exc)
                self._report_preview(
                    voice_id,
                    "failed",
                    int(current.get("done") or 0),
                    len(sentences),
                    error=message[:200],
                )
                raise
            finally:
                if writer is not None:
                    writer.close()
                with contextlib.suppress(OSError):
                    work.unlink()
                _remove_children(chunks_dir)
        _channels, _width, _rate, duration = _wav_info(target)
        return {"voice_id": voice_id, "text": body, "duration": round(duration, 2)}

    def preview_audio(self, voice_id: str) -> Path:
        self._voice_folder(voice_id)
        target = _preview_path(voice_id)
        if not target.is_file():
            raise TtsError("还没有试听片段", "先点「合成试听」生成一段", status_code=404)
        return target

    # ------------------------------------------------------------------ 文本捏音色（Voice Design）

    @staticmethod
    def _design_preview_root() -> Path:
        return Path(paths.RUNTIME_DIR) / "tts_design_previews"

    def design_preview_audio_path(self, preview_id: str) -> Path:
        clean = (preview_id or "").strip()
        if not clean or any(ch in clean for ch in ("/", "\\", "..")):
            raise TtsError("非法的试听 ID", status_code=400)
        target = self._design_preview_root() / f"{clean}.wav"
        if not target.is_file():
            raise TtsError("试听音频不存在或已过期", "请重新点击「生成试听」", status_code=404)
        return target

    async def design_voice_preview(
        self,
        description: str,
        sample_text: str = "",
        gender: str = "auto",
        age: str = "auto",
        pitch_shift: Optional[float] = None,
        speed: Optional[float] = None,
    ) -> Dict[str, Any]:
        """根据自然语言描述合成试听参考音频并做声学塑形。"""
        provider_id = self._ensure_engine_ready()
        clean_desc = (description or "").strip()
        if len(clean_desc) < 2:
            raise TtsError("请输入音色描述", "例如：35岁低沉磁性男播音员", status_code=400)

        voices = self.voices()
        if not voices:
            self.seed_builtin_voices(force=False)
            voices = self.voices()
        if not voices:
            raise TtsError("没有可用的基底音色", "请先在音色库恢复内置音色或新建音色", status_code=409)

        profile = tts_voice_design.parse_voice_description(
            clean_desc, gender=gender, age=age, pitch_shift=pitch_shift, speed=speed
        )
        base_voice_id = tts_voice_design.select_base_voice_id(voices, profile)
        base_folder = self._voice_folder(base_voice_id)
        base_meta = self._voice_meta(base_folder)
        reference_text = str(base_meta.get("prompt_text") or "").strip()
        if provider_id == "cosyvoice3" and not reference_text:
            raise TtsError("基底音色缺少参考文本", status_code=409)

        text = (sample_text or "").strip() or tts_voice_design.DEFAULT_DESIGN_SAMPLE_TEXT
        preview_id = f"vd_{uuid.uuid4().hex[:10]}"
        root = self._design_preview_root()
        root.mkdir(parents=True, exist_ok=True)
        raw_wav = root / f"{preview_id}.raw.wav"
        shaped_wav = root / f"{preview_id}.wav"
        meta_path = root / f"{preview_id}.json"

        async with self._semaphore:
            try:
                if provider_id == "cosyvoice3":
                    variant = str(tts_runtime.status().get("variant") or "cpu")
                    device = "cuda" if variant == "cuda" else "cpu"
                    await asyncio.to_thread(tts_engine.ensure_loaded, device)
                result = await self._synthesize_sentence(
                    f"design-{preview_id}",
                    text,
                    reference_text,
                    base_folder / "ref.wav",
                    raw_wav,
                    float(profile["speed"]),
                    str(profile["instruct"]),
                    provider_id=provider_id,
                )
                if result.get("type") == "canceled":
                    raise TtsError("捏音色试听已取消", status_code=409)
                if not raw_wav.is_file():
                    raise TtsError("合成没有产出音频", status_code=500)
                await asyncio.to_thread(
                    tts_voice_design.apply_acoustic_shaping,
                    raw_wav,
                    shaped_wav,
                    float(profile["pitch_shift"]),
                    str(profile["eq_preset"]),
                    _ffmpeg(),
                )
            except TtsEngineError as exc:
                raise TtsError(_engine_failure_message(exc), status_code=500) from exc
            finally:
                with contextlib.suppress(OSError):
                    raw_wav.unlink()

        _ch, _w, _r, duration = _wav_info(shaped_wav)
        meta = {
            "preview_id": preview_id,
            "description": clean_desc,
            "sample_text": text,
            "profile": profile,
            "base_voice_id": base_voice_id,
            "duration": round(duration, 2),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return {
            **meta,
            "audio_url": f"/api/tts/voices/design/preview/{preview_id}/audio",
        }

    async def create_designed_voice(
        self,
        name: str,
        description: str = "",
        sample_text: str = "",
        gender: str = "auto",
        age: str = "auto",
        pitch_shift: Optional[float] = None,
        speed: Optional[float] = None,
        preview_id: str = "",
    ) -> TtsVoice:
        """将文本捏出的音色保存为正式音色档案（支持复用 preview_id 秒级入库）。"""
        clean_name = (name or "").strip()
        if not clean_name:
            raise TtsError("请给新音色起个名字", status_code=400)

        wav_path: Optional[Path] = None
        meta_info: Dict[str, Any] = {}
        clean_preview = (preview_id or "").strip()
        if clean_preview and not any(ch in clean_preview for ch in ("/", "\\", "..")):
            candidate_wav = self._design_preview_root() / f"{clean_preview}.wav"
            candidate_meta = self._design_preview_root() / f"{clean_preview}.json"
            if candidate_wav.is_file():
                wav_path = candidate_wav
                if candidate_meta.is_file():
                    with contextlib.suppress(OSError, json.JSONDecodeError):
                        meta_info = json.loads(candidate_meta.read_text(encoding="utf-8"))

        if wav_path is None:
            generated = await self.design_voice_preview(
                description=description,
                sample_text=sample_text,
                gender=gender,
                age=age,
                pitch_shift=pitch_shift,
                speed=speed,
            )
            wav_path = self.design_preview_audio_path(str(generated["preview_id"]))
            meta_info = generated

        prompt_text = str(meta_info.get("sample_text") or sample_text or "").strip()
        profile = meta_info.get("profile") if isinstance(meta_info.get("profile"), dict) else {}
        voice = self.create_voice(
            name=clean_name,
            source_audio=wav_path,
            source="designed",
            prompt_text=prompt_text,
            start=0.0,
            duration=15.0,
        )
        folder = self._voice_folder(voice.id)
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError):
                saved = json.loads(meta_path.read_text(encoding="utf-8"))
                saved["tags"] = ["文本捏音色"]
                if profile.get("instruct"):
                    saved["default_instruct"] = str(profile["instruct"])
                if profile.get("speed"):
                    saved["default_speed"] = float(profile["speed"])
                meta_path.write_text(
                    json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8"
                )
        self._voices_cache.pop(voice.id, None)
        return self._build_voice(folder)

    # ------------------------------------------------------------------ OpenAI 兼容直出

    async def synthesize_openai_speech(
        self,
        text: str,
        voice: str = "alloy",
        speed: float = 1.0,
        response_format: str = "mp3",
        instructions: str = "",
    ) -> Tuple[Path, str]:
        """兼容 OpenAI /v1/audio/speech，直接合成并返回临时音频文件。"""
        provider_id = self._ensure_engine_ready()

        openai_map = {
            "alloy": "vc_builtin_xiaoxiao",
            "nova": "vc_builtin_xiaoyi",
            "shimmer": "vc_builtin_xiaobei",
            "onyx": "vc_builtin_yunyang",
            "echo": "vc_builtin_yunxi",
            "fable": "vc_builtin_yunjian",
        }
        voices = self.voices()
        if not voices:
            self.seed_builtin_voices(force=False)
            voices = self.voices()
        if not voices:
            raise TtsError("音色库为空", status_code=409)

        key = (voice or "alloy").strip()
        target_id = ""
        for v in voices:
            if v.id == key or v.name == key:
                target_id = v.id
                break
        if not target_id:
            mapped = openai_map.get(key.lower())
            if mapped and any(v.id == mapped for v in voices):
                target_id = mapped
            else:
                target_id = voices[0].id

        folder = self._voice_folder(target_id)
        reference_text = str(self._voice_meta(folder).get("prompt_text") or "").strip()
        if provider_id == "cosyvoice3" and not reference_text:
            raise TtsError("所选音色缺少参考文本", status_code=409)

        body = tts_pronunciation.apply(text.strip(), target_id)[0]
        sentences = tts_common.split_sentences(body)
        if not sentences:
            raise TtsError("没有可合成的文字", status_code=400)

        out_dir = Path(paths.RUNTIME_DIR) / "openai_tts_tmp"
        out_dir.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex[:12]
        work_wav = out_dir / f"{token}.wav"
        chunks_dir = out_dir / f"{token}.chunks"
        chunks_dir.mkdir(parents=True, exist_ok=True)

        async with self._semaphore:
            writer: Optional[_LiveWav] = None
            try:
                if provider_id == "cosyvoice3":
                    variant = str(tts_runtime.status().get("variant") or "cpu")
                    device = "cuda" if variant == "cuda" else "cpu"
                    await asyncio.to_thread(tts_engine.ensure_loaded, device)
                writer = _LiveWav(work_wav)
                for idx, sentence in enumerate(sentences):
                    chunk = chunks_dir / f"{idx:04d}.wav"
                    res = await self._synthesize_sentence(
                        f"oai-{token}-{idx}",
                        sentence,
                        reference_text,
                        folder / "ref.wav",
                        chunk,
                        float(speed or 1.0),
                        instructions or "",
                        provider_id=provider_id,
                    )
                    if res.get("type") == "canceled" or not chunk.is_file():
                        raise TtsError("合成失败", status_code=500)
                    await asyncio.to_thread(writer.append, chunk)
                writer.close()
                writer = None
            except TtsEngineError as exc:
                raise TtsError(_engine_failure_message(exc), status_code=500) from exc
            finally:
                if writer is not None:
                    writer.close()
                _remove_children(chunks_dir)

        fmt = response_format.lower() if response_format else "mp3"
        if fmt == "mp3":
            out_mp3 = out_dir / f"{token}.mp3"
            proc = await asyncio.to_thread(
                subprocess.run,
                [_ffmpeg(), "-y", "-i", str(work_wav), "-codec:a", "libmp3lame", "-qscale:a", "2", str(out_mp3)],
                capture_output=True,
                text=True,
                check=False,
            )
            with contextlib.suppress(OSError):
                work_wav.unlink()
            if proc.returncode == 0 and out_mp3.is_file():
                return out_mp3, "audio/mpeg"
            raise TtsError("MP3 转码失败", status_code=500)
        return work_wav, "audio/wav"

    def waveform(self, voice_id: str) -> Dict[str, Any]:
        """参考音频的峰值柱，给界面画波形；不播音频、不碰运行时。"""
        folder = self._voice_folder(voice_id)
        peaks, duration = _waveform_peaks(folder / "ref.wav")
        return {"voice_id": voice_id, "duration": round(duration, 2), "peaks": peaks}

    def material_waveform(self, source_audio: Path) -> Dict[str, Any]:
        """提取素材前 180 秒音频峰值柱，供新建音色弹窗可视化选段。"""
        if not source_audio.is_file():
            raise TtsError("素材文件不存在", str(source_audio), status_code=404)
        temp_dir = Path(paths.RUNTIME_DIR) / "tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp_wav = temp_dir / f"mat-wf-{uuid.uuid4().hex[:8]}.wav"
        try:
            proc = subprocess.run(
                [
                    _ffmpeg(),
                    "-y",
                    "-i",
                    str(source_audio),
                    "-t",
                    "180",
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(temp_wav),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0 or not temp_wav.is_file():
                raise TtsError("无法解析音频轨道", (proc.stderr or "")[-800:], status_code=400)
            peaks, duration = _waveform_peaks(temp_wav, bins=320)
            return {"voice_id": "material", "duration": round(duration, 2), "peaks": peaks}
        finally:
            with contextlib.suppress(OSError):
                temp_wav.unlink()

    # ------------------------------------------------------------------ 任务

    def tasks(self) -> TtsTasksResponse:
        items = sorted(
            self._tasks.values(), key=lambda task: str(task.get("created_at") or ""), reverse=True
        )
        return TtsTasksResponse(tasks=[self._public(task) for task in items])

    def outputs(self, source_kind: Optional[str], source_ref: Optional[str]) -> Dict[str, Any]:
        """某个素材已经落盘的成品：按输出文件去重，文件不在磁盘上就不算。

        页面只靠这里找回成品，不依赖内存里「最近一条任务」；同名再合成会覆盖当前
        文件，旧任务仍挂在同一个文件下当历史。
        """
        ref = (source_ref or "").strip()
        if source_kind not in ("download", "material") or not ref:
            return {"outputs": [], "active_task": None}
        groups: Dict[str, List[Dict[str, Any]]] = {}
        active: Optional[Dict[str, Any]] = None
        for task in sorted(
            self._tasks.values(), key=lambda item: str(item.get("created_at") or ""), reverse=True
        ):
            if task.get("source_kind") != source_kind or str(task.get("source_ref") or "") != ref:
                continue
            if task.get("status") in ("queued", "processing"):
                active = active or task
                continue
            path = str(task.get("output_path") or "")
            if not path:
                continue
            groups.setdefault(os.path.normcase(path), []).append(task)

        items: List[Dict[str, Any]] = []
        for tasks in groups.values():
            completed = [task for task in tasks if task.get("status") == "completed"]
            if not completed:
                continue
            latest = completed[0]
            output = Path(str(latest.get("output_path") or ""))
            try:
                size = output.stat().st_size
            except OSError:
                continue
            if size <= 0:
                continue
            history = []
            for task in tasks:
                if task is latest:
                    continue
                history.append(
                    {
                        "task_id": str(task.get("id") or ""),
                        "status": task.get("status") or "failed",
                        "created_at": str(task.get("created_at") or ""),
                        "duration": float(task.get("duration") or 0),
                        "size": int(task.get("output_size") or 0),
                        "error": task.get("error"),
                    }
                )
            items.append(
                {
                    "task_id": str(latest.get("id") or ""),
                    "name": output.name,
                    "path": tts_common.display_path(output),
                    "size": size,
                    "duration": float(latest.get("duration") or 0),
                    "format": latest.get("format") or "wav",
                    "voice_id": str(latest.get("voice_id") or ""),
                    "voice_name": str(latest.get("voice_name") or ""),
                    "title": str(latest.get("title") or ""),
                    "created_at": str(latest.get("created_at") or ""),
                    "finished_at": latest.get("finished_at"),
                    "versions": len(completed),
                    "history": history[:10],
                }
            )
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return {"outputs": items, "active_task": self._public(active) if active else None}

    def output_count(self, source_kind: Optional[str], source_ref: Optional[str]) -> int:
        return len(self.outputs(source_kind, source_ref)["outputs"])

    def task(self, task_id: str) -> TtsTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise TtsError("找不到这个合成任务", task_id, status_code=404)
        return self._public(task)

    def task_output(self, task_id: str) -> Path:
        task = self._tasks.get(task_id)
        if task is None:
            raise TtsError("找不到这个合成任务", task_id, status_code=404)
        output = Path(str(task.get("output_path") or ""))
        if output.is_file():
            return output
        # 还在合成时成品是隐藏的增量文件，已经能整段试听
        live = _live_path(output)
        if live.is_file() and live.stat().st_size > _LiveWav.HEADER:
            return live
        raise TtsError("成品还没生成", task_id, status_code=404)

    def task_segments(self, task_id: str) -> List[Dict[str, Any]]:
        task = self._tasks.get(task_id)
        if task is None:
            raise TtsError("找不到这个合成任务", task_id, status_code=404)
        stored = task.get("sentences")
        if isinstance(stored, list) and stored:
            sentences = [str(part) for part in stored]
        else:
            sentences = tts_common.split_sentences(self._texts.get(task_id) or "")
        folder = _chunks_path(Path(str(task.get("output_path") or "")), task_id)
        segments: List[Dict[str, Any]] = []
        for index in range(int(task.get("sentence_done") or 0)):
            chunk = folder / f"{index:04d}.wav"
            if not chunk.is_file():
                continue
            try:
                _channels, _width, _rate, seconds = _wav_info(chunk)
            except TtsError:
                continue
            segments.append(
                {
                    "index": index,
                    "text": sentences[index] if index < len(sentences) else "",
                    "seconds": round(seconds, 2),
                    "size": chunk.stat().st_size,
                }
            )
        return segments

    def segment_audio(self, task_id: str, index: int) -> Path:
        task = self._tasks.get(task_id)
        if task is None:
            raise TtsError("找不到这个合成任务", task_id, status_code=404)
        chunk = _chunks_path(Path(str(task.get("output_path") or "")), task_id) / f"{index:04d}.wav"
        if index < 0 or not chunk.is_file():
            raise TtsError("这段还没合成好", f"第 {index + 1} 段", status_code=404)
        return chunk

    def task_srt(self, task_id: str) -> str:
        """按分句时长与句间停顿导出与配音严格对齐的 SRT 字幕。"""
        segments = self.task_segments(task_id)
        if not segments:
            raise TtsError("没有可导出的字幕片段", task_id, status_code=404)
        lines: List[str] = []
        cursor = 0.0
        gap = SENTENCE_GAP_MS / 1000.0
        for idx, seg in enumerate(segments, start=1):
            dur = max(0.05, float(seg.get("seconds") or 0.0))
            start_s = _fmt_srt_time(cursor)
            end_s = _fmt_srt_time(cursor + dur)
            text = str(seg.get("text") or "").strip()
            lines.append(f"{idx}\n{start_s} --> {end_s}\n{text}\n")
            cursor += dur + gap
        return "\n".join(lines)

    async def regenerate_segment(self, task_id: str, index: int, text: str = "") -> TtsTask:
        """重读一句：只重合成这一句，再把全部分片重新拼成成品。"""
        task = self._tasks.get(task_id)
        if task is None:
            raise TtsError("找不到这个合成任务", task_id, status_code=404)
        if task.get("status") != "completed":
            raise TtsError("这条还没合成完", "等任务结束后再重读", status_code=409)
        sentences = [str(part) for part in (task.get("sentences") or [])]
        if not sentences:
            sentences = tts_common.split_sentences(self._texts.get(task_id) or "")
        if index < 0 or index >= len(sentences):
            raise TtsError("找不到这一段", str(index), status_code=404)
        output = Path(str(task.get("output_path") or ""))
        chunks_dir = _chunks_path(output, task_id)
        chunk = chunks_dir / f"{index:04d}.wav"
        if not chunk.is_file():
            raise TtsError("这一句的分片不在了", "重新合成整段后再试", status_code=409)
        specs = task.get("segment_specs")
        spec = specs[index] if isinstance(specs, list) and index < len(specs) else None
        voice_id = str((spec or {}).get("voice_id") or task.get("voice_id") or "")
        voice_folder = self._voice_folder(voice_id)
        reference_text = str(self._voice_meta(voice_folder).get("prompt_text") or "").strip()
        if not reference_text:
            raise TtsError("音色缺少参考文本", "先补上参考文本再重读", status_code=409)
        seg_speed = float((spec or {}).get("speed") or task.get("speed") or 1.0)
        seg_instruct = str((spec or {}).get("instruct") if spec is not None else (task.get("instruct") or ""))
        new_text = (text or "").strip() or sentences[index]
        new_text = tts_pronunciation.apply(new_text, voice_id)[0]
        if not new_text.strip():
            raise TtsError("这一句是空的", status_code=400)

        # torchaudio 按扩展名推断封装格式：.wav 必须留在末尾，.new 只能当中间缀
        staged = chunk.with_name(f"{chunk.stem}.new{chunk.suffix}")
        temp_live = output.with_name(f".{output.stem}.regen.live.wav")
        temp_output = output.with_name(f".{output.stem}.regen{output.suffix}")
        async with self._semaphore:
            try:
                provider_id = self._ensure_engine_ready()
                if provider_id == "cosyvoice3":
                    variant = str(tts_runtime.status().get("variant") or "cpu")
                    device = "cuda" if variant == "cuda" else "cpu"
                    await asyncio.to_thread(tts_engine.ensure_loaded, device)
                result = await self._synthesize_sentence(
                    f"{task_id}-regen-{index}",
                    new_text,
                    reference_text,
                    voice_folder / "ref.wav",
                    staged,
                    seg_speed,
                    seg_instruct,
                    provider_id=provider_id,
                )
                if result.get("type") == "canceled":
                    raise TtsError("重读被取消", "重新点一次重读", status_code=409)
                if not staged.is_file():
                    raise TtsError("重读没有产出音频", f"第 {index + 1} 句", status_code=500)
                await asyncio.to_thread(
                    _compose_segments, sentences, chunks_dir, index, staged, temp_live, temp_output,
                    str(task.get("format") or "wav"),
                )
            except Exception:
                with contextlib.suppress(OSError):
                    staged.unlink()
                raise
            finally:
                with contextlib.suppress(OSError):
                    temp_live.unlink()
            os.replace(staged, chunk)
            os.replace(temp_output, output)

        sentences[index] = new_text
        task["sentences"] = sentences
        self._texts[task_id] = "".join(sentences)
        task["duration"] = round(
            sum(_segment_seconds(chunks_dir, position) for position in range(len(sentences)))
            + SENTENCE_GAP_MS / 1000 * max(0, len(sentences) - 1),
            2,
        )
        task["output_size"] = output.stat().st_size
        self._persist()
        return self._public(task)

    def _is_own_output(self, source_kind: Optional[str], source_ref: Optional[str], path: Path) -> bool:
        target = os.path.normcase(str(path))
        for task in self._tasks.values():
            if source_kind and (
                task.get("source_kind") != source_kind or task.get("source_ref") != source_ref
            ):
                continue
            if os.path.normcase(str(task.get("output_path") or "")) == target:
                return True
        return False

    def _output_path(
        self,
        source_kind: Optional[str],
        source_ref: Optional[str],
        media: Optional[Path],
        fmt: str,
    ) -> Path:
        if media is None:
            root = _tts_output_root()
            root.mkdir(parents=True, exist_ok=True)
            return root / f"{_now().replace('-', '').replace(':', '')}.{fmt}"
        candidate = media.with_name(f"{media.stem}.tts.{fmt}")
        if not candidate.exists() or self._is_own_output(source_kind, source_ref, candidate):
            return candidate
        index = 1
        while True:
            alternate = media.with_name(f"{media.stem}.tts ({index}).{fmt}")
            if not alternate.exists() and not self._is_own_output(source_kind, source_ref, alternate):
                return alternate
            index += 1

    async def generate(
        self,
        text: str,
        voice_id: str,
        speed: float = 1.0,
        fmt: str = "wav",
        source_kind: Optional[str] = None,
        source_ref: Optional[str] = None,
        title: str = "",
        instruct: str = "",
    ) -> TtsTask:
        body = (text or "").strip()
        if not body:
            raise TtsError("请先输入要合成的文字", status_code=400)
        provider_id = self._ensure_engine_ready()
        folder = self._voice_folder(voice_id)
        meta = self._voice_meta(folder)
        reference_text = str(meta.get("prompt_text") or "").strip()
        if provider_id == "cosyvoice3" and not reference_text:
            raise TtsError(
                "音色缺少参考文本", "请填写参考音频里说的话，否则音色和韵律都会变差", status_code=409
            )
        body = tts_pronunciation.apply(body, voice_id)[0]
        sentences = tts_common.split_sentences(body)
        if not sentences:
            raise TtsError("没有可合成的文字", status_code=400)
        if len(sentences) > MAX_SENTENCES:
            raise TtsError(
                "文本过长", f"一次最多 {MAX_SENTENCES} 句，当前 {len(sentences)} 句", status_code=400
            )

        for task in self._tasks.values():
            if (
                task.get("source_kind") == source_kind
                and task.get("source_ref") == source_ref
                and source_ref
                and task.get("status") in ("queued", "processing")
            ):
                return self._public(task)

        media = _resolve_media(source_kind, source_ref)
        output = self._output_path(source_kind, source_ref, media, fmt)
        output.parent.mkdir(parents=True, exist_ok=True)
        task_id = f"tt_{uuid.uuid4().hex[:10]}"
        task: Dict[str, Any] = {
            "id": task_id,
            "status": "queued",
            "stage": "",
            "progress": 0,
            "text_preview": body[:TASK_TEXT_LIMIT],
            "voice_id": voice_id,
            "voice_name": str(meta.get("name") or ""),
            "format": fmt,
            "speed": speed,
            "instruct": (instruct or "").strip(),
            "sentences": sentences,
            "sentence_total": len(sentences),
            "sentence_done": 0,
            "current_sentence": "",
            "output_path": str(output),
            "output_size": None,
            "duration": 0.0,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "title": title or (media.stem if media else ""),
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._texts[task_id] = body
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id, sentences))
        return self._public(task)

    async def generate_dialogue(
        self,
        lines: List[Dict[str, Any]],
        fmt: str = "wav",
        title: str = "",
    ) -> TtsTask:
        """多音色对话编排：每行可指定不同音色、语速与语气指令，分句合成后无缝拼接。"""
        if fmt not in ("wav", "mp3"):
            raise TtsError("只支持 wav 或 mp3", fmt, status_code=400)
        if not lines:
            raise TtsError("请至少添加一行对话内容", status_code=400)
        self._ensure_engine_ready()

        segment_specs: List[Dict[str, Any]] = []
        sentences: List[str] = []
        first_voice_id = ""
        first_voice_name = ""
        for entry in lines:
            vid = str(entry.get("voice_id") or "").strip()
            folder = self._voice_folder(vid)
            meta = self._voice_meta(folder)
            ref_text = str(meta.get("prompt_text") or "").strip()
            if not ref_text:
                raise TtsError(
                    f"音色「{meta.get('name') or vid}」缺少参考文本",
                    "请先补全参考文本后再用于对话合成",
                    status_code=409,
                )
            if not first_voice_id:
                first_voice_id = vid
                first_voice_name = str(meta.get("name") or vid)
            raw_text = str(entry.get("text") or "").strip()
            if not raw_text:
                continue
            applied = tts_pronunciation.apply(raw_text, vid)[0]
            parts = tts_common.split_sentences(applied)
            line_speed = float(
                entry.get("speed")
                if entry.get("speed") is not None
                else (meta.get("default_speed") or 1.0)
            )
            line_speed = max(0.5, min(2.0, line_speed))
            line_instruct = str(
                entry.get("instruct")
                if entry.get("instruct") is not None
                else (meta.get("default_instruct") or "")
            ).strip()
            for part in parts:
                sentences.append(part)
                segment_specs.append(
                    {
                        "text": part,
                        "voice_id": vid,
                        "voice_name": str(meta.get("name") or vid),
                        "speed": line_speed,
                        "instruct": line_instruct,
                    }
                )
        if not sentences:
            raise TtsError("没有可合成的对话文字", status_code=400)
        if len(sentences) > MAX_SENTENCES:
            raise TtsError(
                "对话过长", f"一次最多 {MAX_SENTENCES} 句，当前 {len(sentences)} 句", status_code=400
            )
        body = " ".join(sentences)
        output = self._output_path(None, None, None, fmt)
        output.parent.mkdir(parents=True, exist_ok=True)
        task_id = f"tt_{uuid.uuid4().hex[:10]}"
        task: Dict[str, Any] = {
            "id": task_id,
            "status": "queued",
            "stage": "",
            "progress": 0,
            "text_preview": body[:TASK_TEXT_LIMIT],
            "voice_id": first_voice_id,
            "voice_name": first_voice_name if len({s["voice_id"] for s in segment_specs}) == 1 else "多角色对话",
            "format": fmt,
            "speed": 1.0,
            "instruct": "",
            "sentences": sentences,
            "segment_specs": segment_specs,
            "sentence_total": len(sentences),
            "sentence_done": 0,
            "current_sentence": "",
            "output_path": str(output),
            "output_size": None,
            "duration": 0.0,
            "source_kind": None,
            "source_ref": None,
            "title": (title or "").strip() or "多角色对话配音",
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._texts[task_id] = body
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id, sentences))
        return self._public(task)

    async def cancel(self, task_id: str) -> TtsTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise TtsError("找不到这个合成任务", task_id, status_code=404)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        tts_engine.cancel(task_id)
        started = task.get("status") == "processing"
        runner = self._runners.get(task_id)
        if runner is not None and not runner.done() and not started:
            runner.cancel()
        task["status"] = "canceled"
        task["stage"] = ""
        task["current_sentence"] = ""
        task["error"] = "已取消合成"
        task["finished_at"] = _now()
        self._persist()
        # 正在合成的由 _run 收尾：worker 被终止后再删分片，避免边写边删
        if not started:
            self._cleanup_chunks(task)
        return self._public(task)

    def _finish_canceled(self, task: Dict[str, Any]) -> None:
        task["status"] = "canceled"
        task["stage"] = ""
        task["current_sentence"] = ""
        task["error"] = task.get("error") or "已取消合成"
        task["finished_at"] = _now()
        self._keep_partial(task)
        self._persist()

    def _keep_partial(self, task: Dict[str, Any]) -> None:
        """中断也把已合好的部分留下：成品大小报出去，前端照样能播。"""
        live = _live_path(Path(str(task.get("output_path") or "")))
        if live.is_file() and live.stat().st_size > _LiveWav.HEADER:
            task["output_size"] = live.stat().st_size

    def _cleanup_chunks(self, task: Dict[str, Any]) -> None:
        raw = str(task.get("_chunks") or "").strip()
        if not raw:
            return
        folder = Path(raw)
        for child in folder.glob("*"):
            with contextlib.suppress(OSError):
                child.unlink()
        with contextlib.suppress(OSError):
            folder.rmdir()
        task.pop("_chunks", None)

    # ------------------------------------------------------------------ 执行

    async def _run(self, task_id: str, sentences: List[str]) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        async with self._semaphore:
            try:
                await self._run_locked(task, sentences)
            except asyncio.CancelledError:
                self._finish_canceled(task)
                raise
            except TtsCanceled:
                self._finish_canceled(task)
            except (TtsError, TtsEngineError) as exc:
                # 取消时 worker 会被终止，这里会是「异常退出」，仍按取消收尾
                if task.get("_cancel"):
                    self._finish_canceled(task)
                    return
                task["status"] = "failed"
                task["stage"] = ""
                task["current_sentence"] = ""
                task["error"] = _engine_failure_message(exc)
                task["finished_at"] = _now()
                self._keep_partial(task)
                self._persist()
                utils.logger.warning(f"[Tts] 任务失败 {task_id}: {task['error']}")
            except Exception as exc:  # noqa: BLE001 - 兜底，别让协程静默死掉
                if task.get("_cancel"):
                    self._finish_canceled(task)
                    return
                task["status"] = "failed"
                task["stage"] = ""
                task["current_sentence"] = ""
                task["error"] = f"合成失败：{exc}"[:1000]
                task["finished_at"] = _now()
                self._keep_partial(task)
                self._persist()
                utils.logger.exception(f"[Tts] 任务异常 {task_id}")

    async def _run_locked(self, task: Dict[str, Any], sentences: List[str]) -> None:
        task_id = str(task["id"])
        output = Path(str(task["output_path"]))
        voice_folder = self._voice_folder(str(task["voice_id"]))
        reference_text = str(self._voice_meta(voice_folder).get("prompt_text") or "")
        chunks_dir = _chunks_path(output, task_id)
        chunks_dir.mkdir(parents=True, exist_ok=True)
        task["_chunks"] = str(chunks_dir)
        live = _live_path(output)

        task["status"] = "processing"
        task["stage"] = "loading"
        task["sentence_done"] = 0
        task["duration"] = 0.0
        self._persist()
        provider_id = tts_providers.active_provider_id()
        device = "cpu"
        restarted = False
        if provider_id == "cosyvoice3":
            variant = str(tts_runtime.status().get("variant") or "cpu")
            device = "cuda" if variant == "cuda" else "cpu"
            try:
                await asyncio.to_thread(tts_engine.ensure_loaded, device)
            except TtsEngineError:
                if task.get("_cancel"):
                    raise TtsCanceled()
                if getattr(tts_engine, "alive", True) or restarted:
                    raise
                restarted = True
                utils.logger.warning("[Tts] worker 加载时退出，重启后重试")
                await asyncio.to_thread(tts_engine.shutdown)
                await asyncio.to_thread(tts_engine.ensure_loaded, device)
        if task.get("_cancel"):
            raise TtsCanceled()

        specs = task.get("segment_specs")
        writer = _LiveWav(live)
        total = len(sentences)
        try:
            for index, sentence in enumerate(sentences):
                if task.get("_cancel"):
                    raise TtsCanceled()
                spec = specs[index] if isinstance(specs, list) and index < len(specs) else None
                seg_voice_folder = (
                    self._voice_folder(str(spec["voice_id"]))
                    if spec and spec.get("voice_id")
                    else voice_folder
                )
                seg_ref_text = (
                    str(self._voice_meta(seg_voice_folder).get("prompt_text") or "")
                    if spec and spec.get("voice_id")
                    else reference_text
                )
                seg_speed = float((spec or {}).get("speed") or task.get("speed") or 1.0)
                seg_instruct = str(
                    (spec or {}).get("instruct")
                    if spec is not None
                    else (task.get("instruct") or "")
                )
                task["stage"] = "synthesizing"
                task["current_sentence"] = sentence
                task["progress"] = int(index / total * 92)
                self._persist()
                chunk = chunks_dir / f"{index:04d}.wav"
                ident = f"{task_id}-{index}"
                try:
                    result = await self._synthesize_sentence(
                        ident,
                        sentence,
                        seg_ref_text,
                        seg_voice_folder / "ref.wav",
                        chunk,
                        seg_speed,
                        seg_instruct,
                        provider_id=provider_id,
                    )
                except TtsEngineError:
                    if provider_id != "cosyvoice3":
                        raise
                    if task.get("_cancel"):
                        raise TtsCanceled()
                    # worker 进程已经没了才重启；模型内部报错直接失败
                    if getattr(tts_engine, "alive", True) or restarted:
                        raise
                    restarted = True
                    utils.logger.warning(f"[Tts] worker 异常退出，重启后重试第 {index + 1} 句")
                    await asyncio.to_thread(tts_engine.shutdown)
                    await asyncio.to_thread(tts_engine.ensure_loaded, device)
                    if task.get("_cancel"):
                        raise TtsCanceled()
                    result = await self._synthesize_sentence(
                        ident,
                        sentence,
                        seg_ref_text,
                        seg_voice_folder / "ref.wav",
                        chunk,
                        seg_speed,
                        seg_instruct,
                        provider_id=provider_id,
                    )
                if result.get("type") == "canceled":
                    raise TtsCanceled()
                if not chunk.is_file():
                    raise TtsError("合成没有产出音频", f"第 {index + 1} 句", status_code=500)
                # 每句合成完立刻并进成品，成品文件随时能整段播放
                size = await asyncio.to_thread(writer.append, chunk)
                task["sentence_done"] = index + 1
                task["duration"] = round(
                    float(task.get("duration") or 0) + float(result.get("seconds") or 0), 3
                )
                task["output_size"] = size
                task["progress"] = int((index + 1) / total * 92)
                self._persist()
                # 取消时就停在句末：刚合成好的这句照样并入成品
                if task.get("_cancel"):
                    raise TtsCanceled()
        except BaseException:
            writer.close()
            raise

        writer.close()
        task["stage"] = "writing"
        task["progress"] = 95
        task["complete"] = True
        self._persist()
        await asyncio.to_thread(_finalize_live, live, output, str(task.get("format") or "wav"))

        if output.suffix == ".wav":
            _channels, _width, _rate, duration = _wav_info(output)
        else:
            duration = float(task.get("duration") or 0) + (
                SENTENCE_GAP_MS / 1000 * max(0, total - 1)
            )
        task["status"] = "completed"
        task["stage"] = ""
        task["progress"] = 100
        task["duration"] = round(duration, 2)
        task["output_size"] = output.stat().st_size
        task["finished_at"] = _now()
        task["current_sentence"] = ""
        # 分片留着：成品之后还要支持按句重读，只重拼这一句，其余不动
        task["sentences"] = sentences
        self._persist()
        notifications.emit(
            type="tts.completed",
            category="download",
            level="good",
            title_key="notification.ttsCompleted.title",
            title_params={
                "title": str(task.get("title") or ""),
                "platform": "local",
            },
            body_key="notification.ttsCompleted.body",
            body_params={
                "title": str(task.get("title") or ""),
                "duration": f"{float(task.get('duration') or 0):.1f}",
            },
            dedupe_key=f"tts:{task_id}:completed",
            action={"kind": "library", "ref": tts_common.display_path(output)},
            origin="manual",
            toast=True,
        )

    async def shutdown(self) -> None:
        for runner in list(self._runners.values()):
            if runner is not None and not runner.done():
                runner.cancel()
        await asyncio.to_thread(tts_engine.shutdown)


def _fmt_srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    hrs, rem = divmod(ms, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def _live_path(output: Path) -> Path:
    return output.with_name(f".{output.stem}.live.wav")


def _chunks_path(output: Path, task_id: str) -> Path:
    return output.with_name(f".{output.stem}.chunks-{task_id}")


class _LiveWav:
    """边合成边追加的成品：每写完一句就重写文件头，中途也能整段播放。"""

    HEADER = 44

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(self.path, "wb")
        self._params: Optional[Tuple[int, int, int]] = None
        self._data_bytes = 0
        self._closed = False

    def append(self, chunk: Path, gap_ms: int = SENTENCE_GAP_MS) -> int:
        try:
            with wave.open(str(chunk), "rb") as source:
                params = (
                    source.getnchannels(),
                    source.getsampwidth(),
                    source.getframerate(),
                )
                frames = source.readframes(source.getnframes())
        except (OSError, wave.Error) as exc:
            raise TtsError("音频文件无法解析", str(exc), status_code=400) from exc
        if not frames:
            raise TtsError("合成没有产出音频", chunk.name, status_code=500)
        if self._params is None:
            self._params = params
        elif params != self._params:
            raise TtsError(
                "分段音频格式不一致",
                f"{chunk.name}: {params} != {self._params}",
                status_code=500,
            )
        self._handle.seek(self.HEADER + self._data_bytes)
        if self._data_bytes and gap_ms > 0:
            # 静音补在下一句之前，成品末尾就不会多出一段空白
            silence = b"\x00" * int(params[2] * gap_ms / 1000) * params[0] * params[1]
            self._handle.write(silence)
            self._data_bytes += len(silence)
        self._handle.write(frames)
        self._data_bytes += len(frames)
        self._write_header()
        self._handle.flush()
        return os.fstat(self._handle.fileno()).st_size

    def _write_header(self) -> None:
        channels, width, rate = self._params
        block = channels * width
        self._handle.seek(0)
        self._handle.write(
            b"RIFF"
            + struct.pack("<I", 36 + self._data_bytes)
            + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * block, block, width * 8)
            + b"data"
            + struct.pack("<I", self._data_bytes)
        )
        self._handle.seek(self.HEADER + self._data_bytes)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(OSError):
            self._handle.close()


def _segment_seconds(folder: Path, index: int) -> float:
    try:
        return _wav_info(folder / f"{index:04d}.wav")[3]
    except TtsError:
        return 0.0


def _compose_segments(
    sentences: List[str],
    chunks_dir: Path,
    override_index: int,
    override_path: Path,
    live: Path,
    target: Path,
    fmt: str,
) -> None:
    """按顺序把分片拼成一条成品；重读时用新分片顶替指定的一句。"""
    writer = _LiveWav(live)
    try:
        for index in range(len(sentences)):
            path = override_path if index == override_index else chunks_dir / f"{index:04d}.wav"
            writer.append(path)
    finally:
        writer.close()
    _finalize_live(live, target, fmt)


def _finalize_live(live: Path, output: Path, fmt: str) -> None:
    """把增量成品定到正式文件名；统一过一遍响度规范化。

    wav 保持 24k 单声道 16 位；mp3 走 libmp3lame。ffmpeg 不可用时 wav 直接
    改名落下（宁可响度不齐，也不能把合成结果弄丢），mp3 只能报错。
    """
    try:
        executable = _ffmpeg()
    except TtsError:
        if fmt == "mp3":
            raise
        os.replace(live, output)
        return
    # .part 必须带正式后缀，否则 ffmpeg 认不出封装格式直接拒绝写
    part = output.with_name(f"{output.stem}.part{output.suffix}")
    command = [executable, "-y", "-i", str(live), "-af", tts_audio.LOUDNORM_FILTER]
    if fmt == "mp3":
        command += ["-c:a", "libmp3lame", "-b:a", "192k", str(part)]
    else:
        command += ["-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(part)]
    proc = subprocess.run(command, capture_output=True, text=True, check=False)
    if proc.returncode == 0 and part.is_file() and part.stat().st_size > 0:
        os.replace(part, output)
        with contextlib.suppress(OSError):
            live.unlink()
        return
    with contextlib.suppress(OSError):
        part.unlink()
    if fmt == "mp3":
        raise TtsError("MP3 编码失败", (proc.stderr or "")[-1500:], status_code=500)
    utils.logger.warning(f"[Tts] 响度规范化失败，直接落原音频: {(proc.stderr or '')[-300:]}")
    os.replace(live, output)


def _finalize_interrupted(output: Path, fmt: str) -> None:
    """服务重启后收尾增量成品：一句都没合成完就别留空壳。"""
    live = _live_path(output)
    if not live.is_file():
        return
    if live.stat().st_size <= _LiveWav.HEADER:
        with contextlib.suppress(OSError):
            live.unlink()
        return
    with contextlib.suppress(OSError, TtsError):
        _finalize_live(live, output, fmt)


tts_manager = TtsManager()
