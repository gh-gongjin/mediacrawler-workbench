# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""英文字幕接口：查状态、启动生成、任务进度、读取/下载字幕文件。

``path`` 是数据目录内的音视频相对路径（可带 ``data/`` 前缀），与去水印的
material 来源同一口径；字幕成品落在源文件旁，不在这里单列输出目录。
"""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..schemas.subtitle import (
    PlatformSubtitleRequest,
    PlatformSubtitleResponse,
    SubtitleBurnRequest,
    SubtitleBurnTask,
    SubtitleFileResponse,
    SubtitleGenerateRequest,
    SubtitleLang,
    SubtitleModelsDownloadRequest,
    SubtitleModelsResponse,
    SubtitleStatusResponse,
    SubtitleTask,
    SubtitleTasksResponse,
)
from ..services.platform_subtitle import fetch_platform_subtitles
from ..services.subtitle import SubtitleError, subtitle_manager
from ..services.subtitle_burn import SubtitleBurnError, subtitle_burn_manager

router = APIRouter(prefix="/subtitles", tags=["subtitles"])


def _http_error(exc: SubtitleError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


def _burn_error(exc: SubtitleBurnError | SubtitleError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/status", response_model=SubtitleStatusResponse)
async def get_status(path: str = Query(..., min_length=1, max_length=1024)):
    """媒体时长、已有字幕、模型是否就绪、最近任务与已烧好的成片。"""
    try:
        # ffprobe 与权重目录扫描都是阻塞调用，放进线程避免卡住整个事件循环
        response = await asyncio.to_thread(subtitle_manager.status, path)
        response.burns = await asyncio.to_thread(subtitle_burn_manager.list_outputs, path)
        response.burn_task = subtitle_burn_manager.latest_task(path)
        return response
    except SubtitleError as exc:
        raise _http_error(exc) from exc


@router.get("/models", response_model=SubtitleModelsResponse)
async def get_models():
    """当前模型目录、两套模型是否就绪与下载进度。"""
    return await asyncio.to_thread(subtitle_manager.model_status)


@router.post("/models/download", response_model=SubtitleModelsResponse)
async def download_models(request: SubtitleModelsDownloadRequest):
    """显式下载缺失的模型；下载目录沿用当前模型目录设置。"""
    try:
        return subtitle_manager.start_model_download(request.target, request.model)
    except SubtitleError as exc:
        raise _http_error(exc) from exc


@router.post("/platform", response_model=PlatformSubtitleResponse)
async def fetch_platform(request: PlatformSubtitleRequest):
    """给已落盘的 YouTube 视频补平台原字幕，不重新下载视频。"""
    try:
        return await fetch_platform_subtitles(request.path, request.url, request.langs)
    except SubtitleError as exc:
        raise _http_error(exc) from exc


@router.post("/generate", response_model=SubtitleTask)
async def generate(request: SubtitleGenerateRequest):
    try:
        return await subtitle_manager.generate(
            request.path,
            request.target,
            request.keep_source,
            request.model,
            request.fast,
            request.high_quality,
        )
    except SubtitleError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks", response_model=SubtitleTasksResponse)
async def list_tasks(path: Optional[str] = Query(None, max_length=1024)):
    return subtitle_manager.list_tasks(path)


@router.get("/tasks/{task_id}", response_model=SubtitleTask)
async def get_task(task_id: str):
    try:
        return subtitle_manager.get_task(task_id)
    except SubtitleError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=SubtitleTask)
async def cancel_task(task_id: str):
    try:
        return await subtitle_manager.cancel(task_id)
    except SubtitleError as exc:
        raise _http_error(exc) from exc


@router.post("/burn", response_model=SubtitleBurnTask)
async def burn(request: SubtitleBurnRequest):
    """把已有字幕烧进画面，生成可直接发布的成片（分辨率、帧率保持不变）。"""
    try:
        return await subtitle_burn_manager.start(request.path, request.langs)
    except (SubtitleBurnError, SubtitleError) as exc:
        raise _burn_error(exc) from exc


@router.get("/burn/{task_id}", response_model=SubtitleBurnTask)
async def get_burn(task_id: str):
    try:
        return subtitle_burn_manager.get_task(task_id)
    except (SubtitleBurnError, SubtitleError) as exc:
        raise _burn_error(exc) from exc


@router.post("/burn/{task_id}/cancel", response_model=SubtitleBurnTask)
async def cancel_burn(task_id: str):
    try:
        return await subtitle_burn_manager.cancel(task_id)
    except (SubtitleBurnError, SubtitleError) as exc:
        raise _burn_error(exc) from exc


@router.get("/file", response_model=SubtitleFileResponse)
async def read_file(
    path: str = Query(..., min_length=1, max_length=1024),
    lang: SubtitleLang = Query("en"),
    download: bool = Query(False),
):
    """读取源文件旁的字幕；``download=1`` 时按附件下载，否则返回文本供播放器挂轨。"""
    try:
        if download:
            target = subtitle_manager.download_path(path, lang)
            return FileResponse(
                target,
                media_type="application/x-subrip",
                filename=target.name,
            )
        return subtitle_manager.read_file(path, lang)
    except SubtitleError as exc:
        raise _http_error(exc) from exc