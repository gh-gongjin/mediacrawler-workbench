# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 视频摘要接口：批量查状态、启动生成、读结果、任务与取消。

``ref`` 是数据目录内的视频相对路径。摘要与字幕一样落在视频旁，接口只回
结构化要点，前端按时间点跳转播放；生成在后台任务里跑，页面可随时离开。
"""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from ..schemas.summary import (
    SummaryGenerateRequest,
    SummaryLookupRequest,
    SummaryLookupResponse,
    SummaryResult,
    SummaryTask,
    SummaryTasksResponse,
)
from ..services.summary import SummaryError, summary_manager

router = APIRouter(prefix="/summaries", tags=["summaries"])


def _http_error(exc: SummaryError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.post("/lookup", response_model=SummaryLookupResponse)
async def lookup(request: SummaryLookupRequest):
    """批量查摘要状态，列表页一次拿全，避免每张卡片单独发请求。"""
    return await asyncio.to_thread(summary_manager.lookup, request.refs)


@router.post("", response_model=SummaryTask)
async def generate(request: SummaryGenerateRequest):
    try:
        return await summary_manager.generate(request.ref, request.force, request.title)
    except SummaryError as exc:
        raise _http_error(exc) from exc


@router.get("/result", response_model=SummaryResult)
async def get_result(ref: str = Query(..., min_length=1, max_length=1024)):
    try:
        return await asyncio.to_thread(summary_manager.result, ref)
    except SummaryError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks", response_model=SummaryTasksResponse)
async def list_tasks():
    return summary_manager.list_tasks()


@router.get("/tasks/{task_id}", response_model=SummaryTask)
async def get_task(task_id: str):
    try:
        return summary_manager.get_task(task_id)
    except SummaryError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=SummaryTask)
async def cancel_task(task_id: str):
    try:
        return await summary_manager.cancel(task_id)
    except SummaryError as exc:
        raise _http_error(exc) from exc
