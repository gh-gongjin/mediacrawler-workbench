# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""提取文字接口：检查媒体、启动提取、查看/取消任务、读取/下载文本。

来源通过 ``source_kind`` + ``source_ref`` 指定：
``download`` 对应链接下载任务 id，``material`` 对应数据目录内的媒体相对路径。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..schemas.text_extract import (
    TextExtractFileResponse,
    TextExtractInspectResponse,
    TextExtractSourceKind,
    TextExtractStartRequest,
    TextExtractTask,
    TextExtractTasksResponse,
    TextPolishApplyRequest,
    TextPolishRequest,
    TextPolishResponse,
)
from ..services.text_extract import TextExtractError, text_extract_manager

router = APIRouter(prefix="/text-extract", tags=["text-extract"])


def _http_error(exc: TextExtractError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/inspect", response_model=TextExtractInspectResponse)
async def inspect_source(
    source_kind: TextExtractSourceKind = Query("download"),
    source_ref: str = Query(..., min_length=1, max_length=1024),
):
    """读取时长、是否有音轨，并列出这条素材已经提取过的文本。"""
    try:
        return text_extract_manager.inspect(source_kind, source_ref)
    except TextExtractError as exc:
        raise _http_error(exc) from exc


@router.post("/start", response_model=TextExtractTask)
async def start_extract(request: TextExtractStartRequest):
    try:
        return text_extract_manager.start(
            request.source_kind, request.source_ref, request.force
        )
    except TextExtractError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks", response_model=TextExtractTasksResponse)
async def list_extract_tasks(
    source_kind: Optional[TextExtractSourceKind] = Query(None),
    source_ref: Optional[str] = Query(None, max_length=1024),
):
    return text_extract_manager.list_tasks(source_kind, source_ref)


@router.get("/tasks/{task_id}", response_model=TextExtractTask)
async def get_extract_task(task_id: str):
    try:
        return text_extract_manager.get_task(task_id)
    except TextExtractError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=TextExtractTask)
async def cancel_extract_task(task_id: str):
    try:
        return await text_extract_manager.cancel(task_id)
    except TextExtractError as exc:
        raise _http_error(exc) from exc


@router.get("/file", response_model=TextExtractFileResponse)
async def read_file(
    source_kind: TextExtractSourceKind = Query("download"),
    source_ref: str = Query(..., min_length=1, max_length=1024),
    download: bool = Query(False),
):
    """读取源文件旁的纯文本；``download=1`` 时按附件下载。"""
    try:
        if download:
            target = text_extract_manager.download_path(source_kind, source_ref)
            return FileResponse(
                target,
                media_type="text/plain; charset=utf-8",
                filename=target.name,
            )
        return text_extract_manager.read_file(source_kind, source_ref)
    except TextExtractError as exc:
        raise _http_error(exc) from exc


@router.post("/polish", response_model=TextPolishResponse)
async def polish_text(request: TextPolishRequest):
    """用「模型设置」里的服务校对原文；只返回结果，写入要再调 /polish/apply。"""
    try:
        return await text_extract_manager.polish(
            request.source_kind, request.source_ref
        )
    except TextExtractError as exc:
        raise _http_error(exc) from exc


@router.post("/polish/apply", response_model=TextExtractFileResponse)
async def apply_polish(request: TextPolishApplyRequest):
    """把确认过的校对稿写成旁挂的 ``<stem>.校对.txt``，原文保留可回退。"""
    try:
        return text_extract_manager.apply_polish(
            request.source_kind, request.source_ref, request.content
        )
    except TextExtractError as exc:
        raise _http_error(exc) from exc


@router.delete("/polish", response_model=TextExtractFileResponse)
async def revert_polish(
    source_kind: TextExtractSourceKind = Query("download"),
    source_ref: str = Query(..., min_length=1, max_length=1024),
):
    """删除校对稿，回到识别原文。"""
    try:
        return text_extract_manager.revert_polish(source_kind, source_ref)
    except TextExtractError as exc:
        raise _http_error(exc) from exc
