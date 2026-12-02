# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from fastapi import APIRouter, HTTPException, Query

from ..schemas import HotListResponse
from ..services.discover import hot as hot_service

router = APIRouter(prefix="/discover", tags=["discover"])


@router.get("/hot", response_model=HotListResponse)
async def get_hot(
    platform: str = Query(..., min_length=1),
    limit: int = Query(default=50, ge=1, le=100),
):
    """读取单个平台的热榜快照；上游失败只反映在 sources 里，不返回 5xx。"""
    try:
        return await hot_service.get_hot(platform, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
