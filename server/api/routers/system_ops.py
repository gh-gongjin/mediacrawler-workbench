# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""系统运维、配置备份迁移、全局检索与素材二创接口。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..services import system_ops

router = APIRouter(prefix="/system-ops", tags=["system-ops"])


class RecreateScriptRequest(BaseModel):
    id: str = Field(min_length=1, max_length=300)
    style: str = Field(default="spoken", pattern="^(spoken|summary|thread)$")


@router.get("/health")
async def get_system_health():
    return system_ops.get_system_health()


@router.post("/cleanup")
async def cleanup_temp_files():
    return system_ops.cleanup_temp_files()


@router.get("/backup/export")
async def export_backup():
    filename, data = system_ops.export_backup_zip()
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/backup/restore")
async def restore_backup(request: Request):
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="上传的备份文件为空")
    try:
        res = system_ops.restore_backup_zip(raw)
        from .library import invalidate_materials_cache

        invalidate_materials_cache()
        return res
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"恢复备份失败：{exc}") from exc


@router.get("/global-search")
async def global_search(
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=30, ge=1, le=100),
):
    return system_ops.global_search(q, limit=limit)


@router.post("/recreate-script")
async def recreate_script(payload: RecreateScriptRequest):
    from .library import collect_materials

    target = next(
        (m for m in collect_materials() if str(m.get("id") or "") == payload.id),
        None,
    )
    if target is None:
        raise HTTPException(status_code=404, detail="素材不存在")
    return system_ops.generate_recreate_script(target, style=payload.style)
