# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘分享接口：解析分享、按勾选建下载任务。"""

from __future__ import annotations

import mimetypes
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
import httpx

from media_pan.base import PanError

from ..schemas.pan import (
    PanChildrenResponse,
    PanDownloadRequest,
    PanDownloadResponse,
    PanDriveFilesResponse,
    PanExtractRequest,
    PanExtractResponse,
    PanHistoryResponse,
    PanJobsBatchRequest,
    PanJobsBatchResponse,
    PanParseRequest,
    PanSaveRequest,
    PanSaveResponse,
    PanSettingsResponse,
    PanSettingsUpdateRequest,
    PanShareResponse,
    PanSubscriptionCreateRequest,
    PanSubscriptionEntry,
    PanSubscriptionSyncResponse,
    PanSubscriptionsResponse,
)
from ..services import pan_download
from ..services.link_download import LinkDownloadError
from ..services.pan_settings import pan_settings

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
    """解析网盘分享链接，返回文件树；支持 ``lazy=True`` 仅拉根目录按需展开。"""
    try:
        return await pan_download.parse_share(request.url, request.code, lazy=request.lazy)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.get("/children", response_model=PanChildrenResponse)
async def list_children(parse_id: str = Query(..., min_length=1), fid: str = Query(..., min_length=1)):
    """按需展开懒加载目录。"""
    try:
        return await pan_download.list_children(parse_id, fid)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.post("/download", response_model=PanDownloadResponse)
async def start_download(request: PanDownloadRequest):
    """把勾选的文件（目录自动展开）加入下载队列。"""
    try:
        jobs = await pan_download.start_download(request.parse_id, request.fids)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc
    return {"jobs": jobs}


@router.get("/history", response_model=PanHistoryResponse)
async def list_history():
    """最近解析过的网盘分享记录。"""
    return {"items": pan_download.list_history()}


@router.delete("/history")
async def delete_history(entry_id: str = Query("")):
    """删除单条或清空网盘解析历史。"""
    return pan_download.delete_history(entry_id)


@router.post("/jobs/batch", response_model=PanJobsBatchResponse)
async def batch_jobs(request: PanJobsBatchRequest):
    """批量操作网盘下载队列。"""
    return await pan_download.batch_jobs(request.action)


@router.get("/settings", response_model=PanSettingsResponse)
async def get_pan_settings():
    """读取网盘下载路径与自动解压设置。"""
    return pan_settings.get()


@router.patch("/settings", response_model=PanSettingsResponse)
async def update_pan_settings(request: PanSettingsUpdateRequest):
    """更新网盘下载路径与自动解压设置。"""
    return pan_settings.update(request.model_dump(exclude_none=True))


@router.get("/drive/files", response_model=PanDriveFilesResponse)
async def list_drive_files(provider: str = Query(...), pdir_fid: str = Query("0")):
    """浏览我的网盘目录。"""
    try:
        return await pan_download.list_drive_files(provider, pdir_fid)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.post("/save", response_model=PanSaveResponse)
async def save_to_drive(request: PanSaveRequest):
    """一键转存选中文件到我的网盘。"""
    try:
        return await pan_download.save_to_drive(
            request.parse_id, request.fids, request.target_dir_fid
        )
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.get("/subscriptions", response_model=PanSubscriptionsResponse)
async def list_subscriptions():
    return {"items": pan_download.list_subscriptions()}


@router.post("/subscriptions", response_model=PanSubscriptionEntry)
async def create_subscription(request: PanSubscriptionCreateRequest):
    try:
        return await pan_download.create_subscription(request.url, request.code, request.title)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.delete("/subscriptions/{sub_id}")
async def delete_subscription(sub_id: str):
    try:
        return pan_download.delete_subscription(sub_id)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.post("/subscriptions/{sub_id}/sync", response_model=PanSubscriptionSyncResponse)
async def sync_subscription(sub_id: str):
    try:
        return await pan_download.sync_subscription(sub_id)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.post("/extract", response_model=PanExtractResponse)
async def extract_archive_job(request: PanExtractRequest):
    try:
        return pan_download.extract_job_archive(request.job_id, clean_source=request.clean_source)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc


@router.get("/preview")
async def preview_file(request: Request, parse_id: str = Query(...), fid: str = Query(...)):
    """在线预览代理（支持 Range 断点拖动，用于视频/音频/图片/PDF 试看）。"""
    try:
        url, headers, filename = await pan_download.resolve_preview(parse_id, fid)
    except (PanError, LinkDownloadError) as exc:
        raise _http_error(exc) from exc

    range_hdr = request.headers.get("range")
    if range_hdr:
        headers["Range"] = range_hdr

    client = httpx.AsyncClient(timeout=30, follow_redirects=True)
    req = client.build_request("GET", url, headers=headers)
    try:
        upstream = await client.send(req, stream=True)
    except Exception as exc:  # noqa: BLE001
        await client.aclose()
        raise HTTPException(status_code=502, detail={"message": f"预览拉流失败: {exc}"}) from exc

    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail={"message": f"预览上游 HTTP {upstream.status_code}"})

    content_type = (
        upstream.headers.get("content-type")
        or mimetypes.guess_type(filename)[0]
        or "application/octet-stream"
    )
    resp_headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    for h in ("content-length", "content-range"):
        val = upstream.headers.get(h)
        if val:
            resp_headers[h.title()] = val

    async def _stream():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=64 * 1024):
                if chunk:
                    yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        _stream(),
        status_code=upstream.status_code,
        media_type=content_type,
        headers=resp_headers,
    )
