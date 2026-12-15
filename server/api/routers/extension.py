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

from typing import Type, TypeVar

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ValidationError

from ..app_version import APP_VERSION
from ..schemas.link_download import (
    ExtensionInfoResponse,
    ExtensionParseRequest,
    ExtensionStartRequest,
    ExtensionSubmitRequest,
    ExtensionSubmitResponse,
    LinkParseResponse,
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


_ModelT = TypeVar("_ModelT", bound=BaseModel)


async def _parse_json_body(request: Request, model_cls: Type[_ModelT]) -> _ModelT:
    """校验扩展来源与 JSON 请求体，避免 FastAPI 先行解包绕过来源守卫。"""
    _check_json(request)
    try:
        return model_cls.model_validate(await request.json())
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


@router.post("/submit", response_model=ExtensionSubmitResponse)
async def submit(request: Request):
    """把扩展选中的媒体加入下载队列，返回对应的下载任务。"""
    payload = await _parse_json_body(request, ExtensionSubmitRequest)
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


@router.post("/parse", response_model=LinkParseResponse)
async def parse_page(request: Request):
    """解析扩展当前所在的网页链接（支持 yt-dlp 站点清晰度解析与嗅探）。"""
    payload = await _parse_json_body(request, ExtensionParseRequest)
    language = str(request.headers.get("accept-language") or "").strip()
    try:
        return await link_download_manager.parse(
            payload.page_url,
            http_headers={"Accept-Language": language} if language else None,
        )
    except LinkDownloadError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "detail": exc.detail},
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "解析失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/start", response_model=ExtensionSubmitResponse)
async def start_parsed(request: Request):
    """按扩展解析出的清晰度/媒体项启动一条网页下载任务。"""
    payload = await _parse_json_body(request, ExtensionStartRequest)
    try:
        job = await link_download_manager.start(
            payload.parse_id, payload.option_id, entry="web"
        )
    except LinkDownloadError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "detail": exc.detail},
        ) from exc
    return ExtensionSubmitResponse(jobs=[job])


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
