# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""提取音频接口：检查音轨、启动提取、查看/取消任务。

来源通过 ``source_kind`` + ``source_ref`` 指定：
``download`` 对应链接下载任务 id，``material`` 对应数据目录内的媒体相对路径。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

import paths

from ..schemas.audio_extract import (
    AudioExtractInspectResponse,
    AudioExtractSourceKind,
    AudioExtractStartRequest,
    AudioExtractTask,
    AudioExtractTasksResponse,
)
from ..services import vocal_separator
from ..services.audio_extract import AudioExtractError, audio_extract_manager

router = APIRouter(prefix="/audio-extract", tags=["audio-extract"])


def _http_error(exc: AudioExtractError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/inspect", response_model=AudioExtractInspectResponse)
async def inspect_source(
    source_kind: AudioExtractSourceKind = Query("download"),
    source_ref: str = Query(..., min_length=1, max_length=1024),
):
    """读取时长与全部音轨，并列出这条素材已经提取过的成品。"""
    try:
        return audio_extract_manager.inspect(source_kind, source_ref)
    except AudioExtractError as exc:
        raise _http_error(exc) from exc


@router.post("/start", response_model=AudioExtractTask)
async def start_extract(request: AudioExtractStartRequest):
    try:
        return audio_extract_manager.start(
            request.source_kind,
            request.source_ref,
            request.format,
            request.track_index,
            request.force,
        )
    except AudioExtractError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks", response_model=AudioExtractTasksResponse)
async def list_extract_tasks(
    source_kind: Optional[AudioExtractSourceKind] = Query(None),
    source_ref: Optional[str] = Query(None, max_length=1024),
):
    return audio_extract_manager.list_tasks(source_kind, source_ref)


@router.get("/tasks/{task_id}", response_model=AudioExtractTask)
async def get_extract_task(task_id: str):
    try:
        return audio_extract_manager.get_task(task_id)
    except AudioExtractError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=AudioExtractTask)
async def cancel_extract_task(task_id: str):
    try:
        return await audio_extract_manager.cancel(task_id)
    except AudioExtractError as exc:
        raise _http_error(exc) from exc


@router.get("/formats")
async def list_formats():
    """支持的输出格式与默认档位，供前端渲染选择项。"""
    return {
        "formats": [
            {"id": "m4a", "copy": "aac/alac", "fallback": "AAC 192K"},
            {"id": "mp3", "copy": "mp3", "fallback": "MP3 256K"},
            {"id": "wav", "copy": "pcm", "fallback": "PCM 16-bit"},
        ]
    }


class AudioSeparateRequest(BaseModel):
    file_path: str
    output_dir: Optional[str] = None
    mode: str = "both"


@router.post("/separate")
async def separate_audio_endpoint(request: AudioSeparateRequest):
    """人声 / 伴奏分离（优先 UVR MDX-NET ONNX，缺失时自动回退 FFmpeg DSP）。"""
    try:
        return vocal_separator.separate_audio(
            request.file_path,
            output_dir=request.output_dir,
            mode=request.mode,
            allowed_roots=(paths.DATA_DIR, paths.RUNTIME_DIR),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"分离失败: {exc}") from exc
