# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""浏览器扩展投递接口：扩展在页面里挑中媒体后，交给本机下载通道。

安全边界：只服务本机回环地址上的浏览器扩展。浏览器页面发起的跨站请求一定
带 ``Origin``，这里只放行 ``chrome-extension://`` / ``moz-extension://`` /
``safari-web-extension://``；同时要求 ``application/json``，避免普通表单
（无需预检即可跨站提交）打进来。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from ..app_version import APP_VERSION
from ..schemas.link_download import (
    ExtensionInfoResponse,
    ExtensionSubmitRequest,
    ExtensionSubmitResponse,
)
from ..services.link_download import (
    DOWNLOAD_DIR,
    LinkDownloadError,
    link_download_manager,
)

router = APIRouter(prefix="/extension", tags=["extension"])

_EXTENSION_ORIGINS = (
    "chrome-extension://",
    "moz-extension://",
    "safari-web-extension://",
)


def _check_origin(request: Request) -> None:
    origin = str(request.headers.get("origin") or "").strip().lower()
    if origin and not origin.startswith(_EXTENSION_ORIGINS):
        raise HTTPException(
            status_code=403,
            detail={"message": "只接受浏览器扩展的请求", "detail": origin},
        )


def _check_json(request: Request) -> None:
    _check_origin(request)
    content_type = str(request.headers.get("content-type") or "").lower()
    if not content_type.startswith("application/json"):
        raise HTTPException(
            status_code=415,
            detail={"message": "请求必须是 JSON", "detail": content_type},
        )


@router.get("/ping", response_model=ExtensionInfoResponse)
async def ping(request: Request):
    """扩展探测本机服务用：不触发任何副作用。"""
    _check_origin(request)
    return ExtensionInfoResponse(
        app="media-workbench",
        version=APP_VERSION,
        download_dir=str(DOWNLOAD_DIR),
    )


@router.post("/submit", response_model=ExtensionSubmitResponse)
async def submit(request: Request):
    """把扩展选中的媒体加入下载队列，返回对应的下载任务。

    这里自己解 JSON 而不是声明 pydantic 入参：FastAPI 会先按 Content-Type
    解包，普通表单能绕开来源校验先拿到 422，守卫就形同虚设。
    """
    _check_json(request)
    try:
        payload = ExtensionSubmitRequest.model_validate(await request.json())
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "请求参数不合法", "detail": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"message": "请求体不是合法 JSON", "detail": str(exc)},
        ) from exc
    items = [item.model_dump() for item in payload.items]
    try:
        jobs = await link_download_manager.start_extension(
            items,
            page_url=payload.page_url,
            title=payload.title,
            user_agent=payload.user_agent,
            cookies=payload.cookies,
        )
    except LinkDownloadError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "detail": exc.detail},
        ) from exc
    return ExtensionSubmitResponse(jobs=jobs)


@router.post("/open-folder")
async def open_folder(request: Request):
    """扩展弹窗里的「打开下载目录」。"""
    _check_json(request)
    try:
        link_download_manager.reveal()
    except LinkDownloadError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "detail": exc.detail},
        ) from exc
    return {"ok": True}
