# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘分享接口：解析分享、按勾选建下载任务。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from media_pan.base import PanError

from ..schemas.pan import (
    PanDownloadRequest,
    PanDownloadResponse,
    PanParseRequest,
    PanShareResponse,
)
from ..services import pan_download
from ..services.link_download import LinkDownloadError

router = APIRouter(prefix="/pan", tags=["pan"])


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PanError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "code": exc.code},
        )
    if isinstance(exc, LinkDownloadError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "detail": exc.detail},
        )
    return HTTPException(status_code=500, detail={"message": str(exc)})


@router.get("/providers")
async def list_providers():
    """支持的网盘列表（前端用来显示「夸克网盘 / UC 网盘」与对应登录平台）。"""
    return {"providers": pan_download.provider_list()}


@router.post("/parse", response_model=PanShareResponse)
async def parse_share(request: PanParseRequest):
    """解析夸克 / UC 分享链接，返回文件树；提取码可从分享文案里自动识别。"""
    try:
        return await pan_download.parse_share(request.url, request.code)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.post("/download", response_model=PanDownloadResponse)
async def start_download(request: PanDownloadRequest):
    """把勾选的文件（目录自动展开）加入下载队列。"""
    try:
        jobs = pan_download.start_download(request.parse_id, request.fids)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc
    return {"jobs": jobs}
