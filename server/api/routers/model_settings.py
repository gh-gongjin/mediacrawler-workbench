# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""全局模型服务设置接口：读取、保存、测试连接。

配置只落数据目录（``.runtime/model_settings.json``），换机器跟着数据走；
``POST /test`` 可以带一份未保存的临时配置做连通性检查，不写盘。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from ..schemas.model_settings import (
    ModelSettings,
    ModelSettingsTestRequest,
    ModelSettingsTestResponse,
    ModelSettingsUpdate,
    SavedModelUpsertRequest,
)
from ..services import model_settings

router = APIRouter(prefix="/model-settings", tags=["model-settings"])


def _http_error(exc: model_settings.ModelSettingsError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("", response_model=ModelSettings)
async def get_settings():
    return await asyncio.to_thread(model_settings.get_settings)


@router.put("", response_model=ModelSettings)
async def save_settings(request: ModelSettingsUpdate):
    try:
        return await asyncio.to_thread(model_settings.save_settings, request.model_dump())
    except model_settings.ModelSettingsError as exc:
        raise _http_error(exc) from exc


@router.post("/test", response_model=ModelSettingsTestResponse)
async def test_connection(request: ModelSettingsTestRequest):
    """用当前（或临时填写的）配置发一次最小对话请求。"""
    override = {
        key: value
        for key, value in request.model_dump().items()
        if value is not None and str(value).strip() != ""
    }
    return await model_settings.test_connection(override or None)


@router.post("/saved", response_model=ModelSettings)
async def upsert_saved_model(request: SavedModelUpsertRequest):
    try:
        return await asyncio.to_thread(model_settings.upsert_saved_model, request.model_dump())
    except model_settings.ModelSettingsError as exc:
        raise _http_error(exc) from exc


@router.delete("/saved/{model_id}", response_model=ModelSettings)
async def delete_saved_model(model_id: str):
    return await asyncio.to_thread(model_settings.delete_saved_model, model_id)


@router.post("/saved/{model_id}/activate", response_model=ModelSettings)
async def activate_saved_model(model_id: str):
    try:
        return await asyncio.to_thread(model_settings.activate_saved_model, model_id)
    except model_settings.ModelSettingsError as exc:
        raise _http_error(exc) from exc
