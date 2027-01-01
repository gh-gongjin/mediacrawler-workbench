# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""语音合成接口：安装状态、权重下载、音色档案、任务与成品文件。"""

from __future__ import annotations

import asyncio
import contextlib
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

import paths

from ..schemas.tts import (
    TtsDialogueRequest,
    TtsGenerateRequest,
    TtsOutputsResponse,
    TtsPronunciation,
    TtsPronunciationCreate,
    TtsPronunciationHit,
    TtsPronunciationTest,
    TtsPronunciationTestRequest,
    TtsPronunciationUpdate,
    TtsPronunciationsResponse,
    TtsProviderConfigUpdate,
    TtsProviderTestRequest,
    TtsRuntimeInstallRequest,
    TtsSegmentRegenerateRequest,
    TtsSegmentsResponse,
    TtsStatusResponse,
    TtsTask,
    TtsTasksResponse,
    TtsVideoDubPayload,
    TtsVoice,
    TtsVoiceClipSuggestion,
    TtsVoiceCreate,
    TtsVoiceDesignPreviewPayload,
    TtsVoiceDesignSavePayload,
    TtsVoiceOptimizeRequest,
    TtsVoicePreview,
    TtsVoicePreviewProgress,
    TtsVoicePreviewRequest,
    TtsVoiceQuality,
    TtsVoiceSuggestClipsRequest,
    TtsVoiceSuggestClipsResponse,
    TtsVoiceTranscribe,
    TtsVoiceUpdate,
    TtsVoiceWaveform,
    TtsVoicesResponse,
)
from ..services import tts_pronunciation, tts_providers, tts_video_dub, tts_voice_design
from ..services.tts import TtsError, tts_manager

router = APIRouter(prefix="/tts", tags=["tts"])

MAX_UPLOAD_BYTES = 32 * 1024 * 1024


def _http_error(exc: TtsError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


def _iter_file(path: Path, start: int, end: int):
    with open(path, "rb") as handle:
        handle.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = handle.read(min(64 * 1024, remaining))
            if not chunk:
                break
            yield chunk
            remaining -= len(chunk)


def _parse_range(header: str, size: int) -> tuple[int, int]:
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if match is None:
        raise ValueError("unsupported range")
    start_text, end_text = match.groups()
    if start_text == "" and end_text == "":
        raise ValueError("empty range")

    if start_text == "":
        length = int(end_text)
        if length <= 0:
            raise ValueError("invalid suffix range")
        start = max(size - length, 0)
        end = size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1

    if size <= 0 or start >= size or start > end:
        raise ValueError("range outside file")
    return start, min(end, size - 1)


def _audio_response(
    request: Request, target: Path, media_type: str, filename: Optional[str]
) -> Response:
    """带 Range 的文件响应。

    试听条要在音频没下载完时就能拖到任意位置，Starlette 0.37 的 FileResponse
    不认 Range，只能自己切 206。
    """
    size = target.stat().st_size
    headers: dict[str, str] = {"Accept-Ranges": "bytes"}
    if filename:
        ascii_name = filename.encode("ascii", "ignore").decode().strip() or "audio"
        headers["Content-Disposition"] = f'attachment; filename="{ascii_name}"'
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(target, media_type=media_type, headers=headers)
    try:
        start, end = _parse_range(range_header, size)
    except (TypeError, ValueError):
        return Response(
            status_code=416,
            headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes */{size}"},
        )
    headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    headers["Content-Length"] = str(end - start + 1)
    return StreamingResponse(
        _iter_file(target, start, end),
        status_code=206,
        media_type=media_type,
        headers=headers,
    )


def _media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        return "audio/mpeg"
    if suffix == ".wav":
        return "audio/wav"
    return "application/octet-stream"


def _resolve_transfer_path(raw: str) -> Path:
    """只允许数据目录内的文件，挡住 ``../``。"""
    text = (raw or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail={"message": "路径为空", "detail": ""})
    candidate = Path(text)
    root = Path(paths.DATA_HOME).resolve()
    target = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if root not in target.parents and target != root:
        raise HTTPException(status_code=400, detail={"message": "路径越界", "detail": text})
    if not target.is_file():
        raise HTTPException(status_code=404, detail={"message": "文件不存在", "detail": text})
    return target


@router.get("/status", response_model=TtsStatusResponse)
async def get_status():
    """运行时、权重、音色与最近一次任务。"""
    try:
        return await asyncio.to_thread(tts_manager.status)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/runtime/install", response_model=TtsStatusResponse)
async def install_runtime(request: TtsRuntimeInstallRequest):
    """安装独立运行时（CPU 约 1GB / CUDA 约 3.5GB），进度用 /status 轮询。"""
    try:
        await asyncio.to_thread(tts_manager.install_runtime, request.variant)
        return await asyncio.to_thread(tts_manager.status)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/models/download", response_model=TtsStatusResponse)
async def download_models():
    """下载推理必需的 7 个权重文件（约 5.1GB）。"""
    try:
        await asyncio.to_thread(tts_manager.download_models)
        return await asyncio.to_thread(tts_manager.status)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/providers")
async def get_providers():
    """读取全部 TTS 引擎列表、当前激活引擎与配置。"""
    return await asyncio.to_thread(tts_providers.public_config)


@router.put("/providers")
async def update_providers(payload: TtsProviderConfigUpdate):
    """保存并切换当前激活的 TTS 引擎（本地 CosyVoice3 / Edge-TTS / OpenAI 兼容 / 云端厂商）。"""
    updates = payload.model_dump(exclude_none=True)
    if "active_provider" in updates:
        ap = str(updates["active_provider"]).strip()
        if ap not in tts_providers.PROVIDER_IDS:
            raise HTTPException(
                status_code=400,
                detail={"message": f"不支持的 TTS 引擎：{ap}", "detail": ""},
            )
    await asyncio.to_thread(tts_providers.save_config, updates)
    return await asyncio.to_thread(tts_providers.public_config)


@router.post("/providers/test")
async def test_provider(payload: TtsProviderTestRequest):
    """使用当前表单参数（无需先保存）实时合成一句试听音频。"""
    out_wav = Path(paths.RUNTIME_DIR) / "tts_ext_tmp" / "provider_test.wav"
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    text = (payload.text or "你好，这是外部语音引擎的测试试听。").strip()
    pid = (payload.provider_id or tts_providers.active_provider_id()).strip()
    if pid == "cosyvoice3":
        raise HTTPException(
            status_code=400,
            detail={"message": "本地 CosyVoice3 请在音色详情页点击「合成试听」测试", "detail": ""},
        )
    try:
        await tts_providers.synthesize_external_wav(
            text,
            out_wav,
            speed=payload.speed,
            provider_override=pid,
            config_override=payload.config,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail={"message": f"测试合成失败：{exc}", "detail": str(exc)},
        ) from exc
    size = out_wav.stat().st_size if out_wav.is_file() else 0
    return {"ok": True, "provider_id": pid, "size": size}


@router.get("/providers/test/audio")
async def get_provider_test_audio(request: Request):
    """返回最近一次外部 TTS 测试合成的 WAV 试听音频。"""
    out_wav = Path(paths.RUNTIME_DIR) / "tts_ext_tmp" / "provider_test.wav"
    if not out_wav.is_file():
        raise HTTPException(
            status_code=404,
            detail={"message": "尚无测试试听音频，请先点击「测试试听」", "detail": ""},
        )
    return _audio_response(request, out_wav, "audio/wav", None)


@router.get("/voices", response_model=TtsVoicesResponse)
async def list_voices():
    return await asyncio.to_thread(lambda: TtsVoicesResponse(voices=tts_manager.voices()))


@router.post("/voices", response_model=TtsVoice)
async def create_voice(request: TtsVoiceCreate):
    """从素材库内的音视频截一段参考音频做音色档案。"""
    try:
        media = await asyncio.to_thread(_resolve_transfer_path, request.path)
        return await asyncio.to_thread(
            tts_manager.create_voice,
            request.name,
            media,
            "material",
            request.prompt_text,
            request.start,
            request.duration,
        )
    except TtsError as exc:
        raise _http_error(exc) from exc
    except HTTPException:
        raise


@router.post("/voices/upload", response_model=TtsVoice)
async def upload_voice(
    request: Request,
    name: str = Query(..., min_length=1, max_length=40),
    filename: str = Query("reference.wav", max_length=200),
    prompt_text: str = Query("", max_length=2000),
    start: float = Query(0.0, ge=0.0),
    duration: float = Query(10.0, ge=3.0, le=15.0),
):
    """浏览器里选一个本地音频文件（3–10 秒），原始字节直接 POST 上来。"""
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail={"message": "文件为空", "detail": ""})
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail={"message": "参考音频太大", "detail": "请上传 10 秒以内的音频"},
        )
    suffix = Path(filename).suffix or ".wav"
    temp_dir = Path(paths.RUNTIME_DIR) / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp = temp_dir / f"tts-ref-{uuid.uuid4().hex[:8]}{suffix}"
    temp.write_bytes(body)
    try:
        return await asyncio.to_thread(
            tts_manager.create_voice, name, temp, "upload", prompt_text, start, duration
        )
    except TtsError as exc:
        raise _http_error(exc) from exc
    finally:
        with contextlib.suppress(OSError):
            temp.unlink()


@router.get("/voices/design/presets")
async def list_voice_design_presets():
    return {
        "presets": tts_voice_design.VOICE_DESIGN_PRESETS,
        "default_sample_text": tts_voice_design.DEFAULT_DESIGN_SAMPLE_TEXT,
    }


@router.post("/voices/design/preview")
async def preview_designed_voice(payload: TtsVoiceDesignPreviewPayload):
    try:
        return await tts_manager.design_voice_preview(
            description=payload.description,
            sample_text=payload.sample_text,
            gender=payload.gender,
            age=payload.age,
            pitch_shift=payload.pitch_shift,
            speed=payload.speed,
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/voices/design/preview/{preview_id}/audio")
async def designed_voice_preview_audio(preview_id: str, request: Request):
    try:
        target = tts_manager.design_preview_audio_path(preview_id)
    except TtsError as exc:
        raise _http_error(exc) from exc
    return _audio_response(request, target, "audio/wav", None)


@router.post("/voices/design", response_model=TtsVoice)
async def save_designed_voice(payload: TtsVoiceDesignSavePayload):
    try:
        return await tts_manager.create_designed_voice(
            name=payload.name,
            description=payload.description,
            sample_text=payload.sample_text,
            gender=payload.gender,
            age=payload.age,
            pitch_shift=payload.pitch_shift,
            speed=payload.speed,
            preview_id=payload.preview_id,
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.patch("/voices/{voice_id}", response_model=TtsVoice)
async def update_voice(voice_id: str, request: TtsVoiceUpdate):
    try:
        return await asyncio.to_thread(
            tts_manager.update_voice,
            voice_id,
            request.name,
            request.prompt_text,
            request.tags,
            request.default_speed,
            request.default_instruct,
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.delete("/voices/{voice_id}")
async def delete_voice(voice_id: str):
    try:
        await asyncio.to_thread(tts_manager.delete_voice, voice_id)
        return {"ok": True}
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/voices/{voice_id}/quality", response_model=TtsVoiceQuality)
async def voice_quality(voice_id: str, refresh: bool = False):
    """参考音质检；老音色第一次查询时现算并写回 meta。"""
    try:
        return await asyncio.to_thread(tts_manager.voice_quality, voice_id, refresh)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/voices/{voice_id}/waveform", response_model=TtsVoiceWaveform)
async def voice_waveform(voice_id: str):
    """参考音频的峰值柱，界面画波形用。"""
    try:
        result = await asyncio.to_thread(tts_manager.waveform, voice_id)
        return TtsVoiceWaveform(**result)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/voices/{voice_id}/transcribe", response_model=TtsVoiceTranscribe)
async def transcribe_voice(voice_id: str):
    """重新听参考音频，把识别到的原文返回给前端填进参考文本。"""
    try:
        text = await asyncio.to_thread(tts_manager.transcribe_voice, voice_id)
        return TtsVoiceTranscribe(text=text)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/voices/{voice_id}/optimize", response_model=TtsVoice)
async def optimize_voice(voice_id: str, request: TtsVoiceOptimizeRequest):
    """一键去首尾静音、降噪、响度归一化或按区间裁剪参考音频。"""
    try:
        return await asyncio.to_thread(
            tts_manager.optimize_voice,
            voice_id,
            request.start,
            request.end,
            request.trim_silence,
            request.normalize,
            request.denoise,
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/voices/{voice_id}/restore", response_model=TtsVoice)
async def restore_voice(voice_id: str):
    """还原优化前的原始参考音频。"""
    try:
        return await asyncio.to_thread(tts_manager.restore_voice, voice_id)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/voices/suggest-clips", response_model=TtsVoiceSuggestClipsResponse)
async def suggest_voice_clips(request: TtsVoiceSuggestClipsRequest):
    """扫描素材音视频，推荐最干净的参考音频区间。"""
    try:
        media = await asyncio.to_thread(_resolve_transfer_path, request.path)
        clips = await asyncio.to_thread(tts_manager.suggest_clips, media, request.duration)
        return TtsVoiceSuggestClipsResponse(
            clips=[TtsVoiceClipSuggestion(**item) for item in clips]
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/voices/material-waveform", response_model=TtsVoiceWaveform)
async def material_waveform(path: str = Query(..., min_length=1, max_length=1024)):
    """获取素材前 180 秒的波形峰值柱，供新建音色可视化选段。"""
    try:
        media = await asyncio.to_thread(_resolve_transfer_path, path)
        result = await asyncio.to_thread(tts_manager.material_waveform, media)
        return TtsVoiceWaveform(**result)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/voices/{voice_id}/export")
async def export_voice(voice_id: str):
    """导出音色包（参考音频 + 元数据 + 专属发音词典）。"""
    try:
        bundle = await asyncio.to_thread(tts_manager.export_voice, voice_id)
        try:
            payload = bundle.read_bytes()
        finally:
            with contextlib.suppress(OSError):
                bundle.unlink()
        return Response(
            content=payload,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{voice_id}.zip"'},
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/voices/import", response_model=TtsVoice)
async def import_voice(request: Request):
    """导入音色包（.zip）。"""
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail={"message": "音色包为空", "detail": ""})
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail={"message": "音色包过大", "detail": ""})
    temp_dir = Path(paths.RUNTIME_DIR) / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp = temp_dir / f"tts-import-{uuid.uuid4().hex[:8]}.zip"
    temp.write_bytes(body)
    try:
        return await asyncio.to_thread(tts_manager.import_voice, temp)
    except TtsError as exc:
        raise _http_error(exc) from exc
    finally:
        with contextlib.suppress(OSError):
            temp.unlink()


@router.post("/voices/restore-builtins", response_model=TtsVoicesResponse)
async def restore_builtin_voices():
    """恢复所有缺失的内置风格音色。"""
    voices = await asyncio.to_thread(tts_manager.restore_builtin_voices)
    return TtsVoicesResponse(voices=voices)


@router.post("/voices/{voice_id}/preview", response_model=TtsVoicePreview)
async def preview_voice(voice_id: str, request: TtsVoicePreviewRequest):
    """合成一小段试听；只落临时目录，不产生任务。"""
    try:
        result = await tts_manager.preview_voice(
            voice_id, request.text, request.speed, request.instruct
        )
        return TtsVoicePreview(**result)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/voices/{voice_id}/preview/progress", response_model=TtsVoicePreviewProgress)
async def preview_progress(voice_id: str):
    """试听合成进度；前端在合成期间轮询，返回内存里的最新阶段。"""
    return TtsVoicePreviewProgress(**tts_manager.preview_progress(voice_id))


@router.get("/voices/{voice_id}/preview/audio")
async def preview_audio(request: Request, voice_id: str):
    try:
        target = await asyncio.to_thread(tts_manager.preview_audio, voice_id)
    except TtsError as exc:
        raise _http_error(exc) from exc
    return _audio_response(request, target, "audio/wav", None)


@router.post("/generate", response_model=TtsTask)
async def generate(request: TtsGenerateRequest):
    try:
        return await tts_manager.generate(
            request.text,
            request.voice_id,
            request.speed,
            request.format,
            request.source_kind,
            request.source_ref,
            request.title,
            request.instruct,
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/generate-dialogue", response_model=TtsTask)
async def generate_dialogue(request: TtsDialogueRequest):
    """多音色对话编排合成。"""
    try:
        return await tts_manager.generate_dialogue(
            [line.model_dump() for line in request.lines],
            request.format,
            request.title,
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks", response_model=TtsTasksResponse)
async def list_tasks():
    return await asyncio.to_thread(tts_manager.tasks)


@router.get("/outputs", response_model=TtsOutputsResponse)
async def list_outputs(
    source_kind: str = Query(..., max_length=32),
    source_ref: str = Query(..., max_length=1024),
):
    """某个素材已经落盘的成品；「提取内容」第 4 张卡与合成弹窗都靠它找回。"""
    return TtsOutputsResponse(
        **await asyncio.to_thread(tts_manager.outputs, source_kind, source_ref)
    )


@router.get("/tasks/{task_id}", response_model=TtsTask)
async def get_task(task_id: str):
    try:
        return await asyncio.to_thread(tts_manager.task, task_id)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=TtsTask)
async def cancel_task(task_id: str):
    try:
        return await tts_manager.cancel(task_id)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks/{task_id}/audio")
async def task_audio(request: Request, task_id: str, download: bool = False):
    try:
        output = await asyncio.to_thread(tts_manager.task_output, task_id)
    except TtsError as exc:
        raise _http_error(exc) from exc
    return _audio_response(
        request,
        output,
        _media_type(output),
        output.name if download else None,
    )


@router.get("/tasks/{task_id}/segments", response_model=TtsSegmentsResponse)
async def list_segments(task_id: str):
    try:
        segments = await asyncio.to_thread(tts_manager.task_segments, task_id)
    except TtsError as exc:
        raise _http_error(exc) from exc
    return TtsSegmentsResponse(segments=segments)


@router.get("/tasks/{task_id}/segments/{index}/audio")
async def segment_audio(request: Request, task_id: str, index: int):
    try:
        chunk = await asyncio.to_thread(tts_manager.segment_audio, task_id, index)
    except TtsError as exc:
        raise _http_error(exc) from exc
    return _audio_response(request, chunk, _media_type(chunk), None)


@router.post("/tasks/{task_id}/segments/{index}/regenerate", response_model=TtsTask)
async def regenerate_segment(task_id: str, index: int, request: TtsSegmentRegenerateRequest):
    """重读一句：只重合成这一句，再重新拼接整条成品。"""
    try:
        return await tts_manager.regenerate_segment(task_id, index, request.text)
    except TtsError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks/{task_id}/srt")
async def task_srt(task_id: str):
    """导出与配音严格对齐的 SRT 字幕文件。"""
    try:
        content = await asyncio.to_thread(tts_manager.task_srt, task_id)
        return Response(
            content=content,
            media_type="application/x-subrip; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{task_id}.srt"'},
        )
    except TtsError as exc:
        raise _http_error(exc) from exc


# ---------------------------------------------------------------- 发音词典


def _pronunciation_error(exc: tts_pronunciation.PronunciationError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/pronunciations", response_model=TtsPronunciationsResponse)
async def list_pronunciations(voice_id: Optional[str] = None):
    """带 ``voice_id`` 时返回全局条目与该音色条目。"""
    items = await asyncio.to_thread(tts_pronunciation.entries, voice_id)
    return TtsPronunciationsResponse(entries=[TtsPronunciation(**item) for item in items])


@router.post("/pronunciations", response_model=TtsPronunciation)
async def create_pronunciation(request: TtsPronunciationCreate):
    try:
        entry = await asyncio.to_thread(
            tts_pronunciation.add,
            request.from_text,
            request.to,
            request.voice_id,
            request.enabled,
        )
        return TtsPronunciation(**entry)
    except tts_pronunciation.PronunciationError as exc:
        raise _pronunciation_error(exc) from exc


@router.patch("/pronunciations/{entry_id}", response_model=TtsPronunciation)
async def update_pronunciation(entry_id: str, request: TtsPronunciationUpdate):
    try:
        entry = await asyncio.to_thread(
            tts_pronunciation.update,
            entry_id,
            request.from_text,
            request.to,
            request.voice_id,
            request.enabled,
        )
        return TtsPronunciation(**entry)
    except tts_pronunciation.PronunciationError as exc:
        raise _pronunciation_error(exc) from exc


@router.delete("/pronunciations/{entry_id}")
async def delete_pronunciation(entry_id: str):
    try:
        await asyncio.to_thread(tts_pronunciation.delete, entry_id)
        return {"ok": True}
    except tts_pronunciation.PronunciationError as exc:
        raise _pronunciation_error(exc) from exc


@router.post("/pronunciations/test", response_model=TtsPronunciationTest)
async def test_pronunciation(request: TtsPronunciationTestRequest):
    """dry-run：看看这段文字会被替换成什么，不产生任务。"""
    result, hits = await asyncio.to_thread(
        tts_pronunciation.apply, request.text, request.voice_id
    )
    return TtsPronunciationTest(
        text=request.text,
        result=result,
        hits=[TtsPronunciationHit(**hit) for hit in hits],
    )


@router.post("/video-dub")
async def create_video_dub(payload: TtsVideoDubPayload):
    try:
        return tts_video_dub.video_dub_manager.create_task(
            media_path=payload.media_path,
            voice_id=payload.voice_id,
            target_lang=payload.target_lang,
            keep_bgm=payload.keep_bgm,
            original_volume=payload.original_volume,
            speed=payload.speed,
            title=payload.title,
            use_llm_refine=payload.use_llm_refine,
            separate_bgm=payload.separate_bgm,
            burn_subtitles=payload.burn_subtitles,
            bilingual_subtitles=payload.bilingual_subtitles,
            custom_glossary=payload.custom_glossary,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc)}) from exc


@router.get("/video-dub/tasks")
async def list_video_dub_tasks():
    return {"tasks": tts_video_dub.video_dub_manager.list_tasks()}


@router.get("/video-dub/tasks/{task_id}")
async def get_video_dub_task(task_id: str):
    task = tts_video_dub.video_dub_manager.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail={"message": "译制任务不存在"})
    return task


@router.post("/video-dub/tasks/{task_id}/retry")
async def retry_video_dub_task(task_id: str):
    try:
        return tts_video_dub.video_dub_manager.retry_task(task_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"message": str(exc)}) from exc


@router.get("/video-dub/tasks/{task_id}/video")
async def get_video_dub_output(task_id: str, download: bool = False):
    out_path = tts_video_dub.video_dub_manager.output_path(task_id)
    if not out_path:
        raise HTTPException(status_code=404, detail={"message": "译制成片尚不存在"})
    return FileResponse(
        path=out_path,
        media_type="video/mp4",
        filename=out_path.name if download else None,
    )


@router.get("/file")
async def tts_file(request: Request, path: str = Query(..., min_length=1), download: bool = False):
    target = _resolve_transfer_path(path)
    return _audio_response(
        request, target, _media_type(target), target.name if download else None
    )
