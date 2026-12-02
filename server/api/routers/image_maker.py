# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作接口：模型状态与权重下载、文字行识别、擦字修补、工作项存取。"""

from __future__ import annotations

import asyncio
import base64
import binascii

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..schemas.image_maker import (
    ImageMakerAnalyzeResponse,
    ImageMakerInpaintRequest,
    ImageMakerInpaintResponse,
    ImageMakerItem,
    ImageMakerItemsResponse,
    ImageMakerItemUpdate,
    ImageMakerRotateRequest,
    ImageMakerStatus,
)
from ..services import image_inpaint, image_maker, image_maker_store

router = APIRouter(prefix="/image-maker", tags=["image-maker"])

MAX_UPLOAD_BYTES = 24 * 1024 * 1024


def _http_error(exc: image_maker.ImageMakerError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/status", response_model=ImageMakerStatus)
async def get_status():
    ocr = await asyncio.to_thread(image_maker.status)
    paint = await asyncio.to_thread(image_inpaint.status)
    return {**ocr, "inpaint": paint}


@router.post("/models/download", response_model=ImageMakerStatus)
async def download_models():
    """显式下载缺失的 OCR 权重；下载在后台线程跑，前端轮询 status 看进度。"""
    try:
        return await asyncio.to_thread(image_maker.start_download)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.post("/inpaint/models/download", response_model=ImageMakerStatus)
async def download_inpaint_models():
    """显式下载 LaMa 擦字权重（约 208MB），同样后台下载、轮询 status。"""
    try:
        return await asyncio.to_thread(image_inpaint.start_download)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.post("/analyze", response_model=ImageMakerAnalyzeResponse)
async def analyze(request: Request):
    """浏览器里选中一张图，原始字节直接 POST 上来，返回文字行与坐标。"""
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail={"message": "文件为空", "detail": ""})
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail={"message": "图片太大", "detail": "请上传 24MB 以内的图片"},
        )
    try:
        return await asyncio.to_thread(image_maker.analyze, body)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.post("/inpaint", response_model=ImageMakerInpaintResponse)
async def inpaint(request: ImageMakerInpaintRequest):
    """按文字框擦除原文字；返回原尺寸 PNG（data URL）。"""
    payload = request.image.strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(
            status_code=400, detail={"message": "图片数据不是合法的 base64", "detail": ""}
        ) from None
    if not data:
        raise HTTPException(status_code=400, detail={"message": "文件为空", "detail": ""})
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail={"message": "图片太大", "detail": "请上传 24MB 以内的图片"},
        )
    try:
        return await asyncio.to_thread(
            image_inpaint.inpaint, data, request.boxes, request.pad, None, request.colors
        )
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


# ---------------------------------------------------------------- 工作项
# 图片存在数据目录里，页面重新打开还在；图片字节走这里是原始 body，
# 与 /analyze 一样不经过 multipart。


@router.get("/items", response_model=ImageMakerItemsResponse)
async def list_items():
    return {"items": await asyncio.to_thread(image_maker_store.list_items)}


@router.post("/items", response_model=ImageMakerItem)
async def create_item(request: Request, name: str = ""):
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail={"message": "文件为空", "detail": ""})
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail={"message": "图片太大", "detail": "请上传 24MB 以内的图片"},
        )
    try:
        return await asyncio.to_thread(image_maker_store.create_item, body, name)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.get("/items/{item_id}")
async def get_item(item_id: str):
    try:
        return await asyncio.to_thread(image_maker_store.get_item, item_id)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.get("/items/{item_id}/file")
async def item_file(item_id: str, stage: str = "base"):
    try:
        path = await asyncio.to_thread(image_maker_store.image_path, item_id, stage)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.post("/items/{item_id}/prepare", response_model=ImageMakerItem)
async def prepare_item(item_id: str, force: bool = False):
    """只识别文字行，不动原图；擦字由 /erase 按行决定。"""
    try:
        return await asyncio.to_thread(image_maker_store.prepare, item_id, force)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.post("/items/{item_id}/erase", response_model=ImageMakerItem)
async def erase_item(item_id: str):
    """按标记为替换的文字行重算底图；首次要建 LaMa 会话，前端要放宽超时。"""
    try:
        return await asyncio.to_thread(image_maker_store.erase_item, item_id)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.post("/items/{item_id}/rotate", response_model=ImageMakerItem)
async def rotate_item(item_id: str, payload: ImageMakerRotateRequest):
    """顺时针旋转图片与底图，文字行坐标同步变换。"""
    try:
        return await asyncio.to_thread(
            image_maker_store.rotate_item, item_id, payload.degrees
        )
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.patch("/items/{item_id}", response_model=ImageMakerItem)
async def update_item(item_id: str, payload: ImageMakerItemUpdate):
    lines = None
    if payload.lines is not None:
        lines = [line.model_dump() for line in payload.lines]
    try:
        return await asyncio.to_thread(
            image_maker_store.update_item, item_id, payload.name, lines
        )
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc


@router.delete("/items/{item_id}")
async def delete_item(item_id: str):
    try:
        await asyncio.to_thread(image_maker_store.delete_item, item_id)
    except image_maker.ImageMakerError as exc:
        raise _http_error(exc) from exc
    return {"ok": True}
