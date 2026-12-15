# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""去水印接口：检查源文件、启动处理、查看任务与预览图。

来源通过 ``source_kind`` + ``source_ref`` 指定：
``download`` 对应链接下载任务 id，``material`` 对应数据目录内的媒体相对路径。
"""

from __future__ import annotations

import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..schemas.watermark import (
    WatermarkInspectResponse,
    WatermarkSourceKind,
    WatermarkStartRequest,
    WatermarkTask,
    WatermarkTasksResponse,
)
from ..services import image_inpaint
from ..services.watermark import WatermarkError, watermark_manager

router = APIRouter(prefix="/watermark", tags=["watermark"])


def _http_error(exc: WatermarkError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/inspect", response_model=WatermarkInspectResponse)
async def inspect_source(
    source_kind: WatermarkSourceKind = Query("download"),
    source_ref: str = Query(..., min_length=1, max_length=1024),
):
    """读取分辨率与平台预设水印框；视频额外给出三档输出的体积与耗时估算。"""
    try:
        return watermark_manager.inspect(source_kind, source_ref)
    except WatermarkError as exc:
        raise _http_error(exc) from exc


@router.get("/preview")
async def preview_source(
    source_kind: WatermarkSourceKind = Query("download"),
    source_ref: str = Query(..., min_length=1, max_length=1024),
):
    """预览图：视频取全片 10% 处一帧，图片直接返回原图，前端在它上面画水印框。"""
    try:
        path, media_type = await watermark_manager.preview_path(source_kind, source_ref)
    except WatermarkError as exc:
        raise _http_error(exc) from exc
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.post("/start", response_model=WatermarkTask)
async def start_watermark(request: WatermarkStartRequest):
    try:
        return watermark_manager.start(
            request.source_kind,
            request.source_ref,
            request.quality,
            request.region,
            request.regions,
        )
    except WatermarkError as exc:
        raise _http_error(exc) from exc


@router.get("/lama/status")
async def get_lama_status():
    """查询图片 AI 修复（LaMa）模型是否就绪及下载进度。"""
    return await asyncio.to_thread(image_inpaint.status)


@router.post("/lama/download")
async def download_lama_model():
    """按需下载 LaMa ONNX 模型到 MODELS_DIR。"""
    return await asyncio.to_thread(image_inpaint.start_download)


@router.get("/tasks", response_model=WatermarkTasksResponse)
async def list_watermark_tasks(
    source_kind: Optional[Literal["download", "material"]] = Query(None),
    source_ref: Optional[str] = Query(None, max_length=1024),
):
    return watermark_manager.list_tasks(source_kind, source_ref)


@router.get("/tasks/{task_id}", response_model=WatermarkTask)
async def get_watermark_task(task_id: str):
    try:
        return watermark_manager.get_task(task_id)
    except WatermarkError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=WatermarkTask)
async def cancel_watermark_task(task_id: str):
    try:
        return await watermark_manager.cancel(task_id)
    except WatermarkError as exc:
        raise _http_error(exc) from exc
