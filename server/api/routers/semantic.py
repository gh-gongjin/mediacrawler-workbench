# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""本地语义向量检索与 Markdown/Obsidian 导出接口（``/api/semantic``）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

import paths

from ..services import image_ocr, markdown_export, semantic_index

router = APIRouter(prefix="/semantic", tags=["semantic"])


class ReindexRequest(BaseModel):
    force: bool = False
    include_ocr: bool = False


class OcrRequest(BaseModel):
    file_path: str
    use_cache: bool = True


class ExportMarkdownRequest(BaseModel):
    file_path: Optional[str] = None
    items: List[Dict[str, Any]] = Field(default_factory=list)
    item_ids: List[str] = Field(default_factory=list)
    include_frontmatter: bool = True
    as_zip: bool = False


@router.get("/status")
def get_semantic_status() -> Dict[str, Any]:
    data = semantic_index.status()
    data["markitdown_available"] = markdown_export.markitdown_available()
    return data


@router.post("/reindex")
def reindex_semantic(payload: Optional[ReindexRequest] = None) -> Dict[str, Any]:
    force = bool(payload.force) if payload else False
    include_ocr = bool(payload.include_ocr) if payload else False
    return semantic_index.sync_index(force=force, include_ocr=include_ocr)


@router.post("/ocr")
def extract_image_ocr(payload: OcrRequest) -> Dict[str, Any]:
    try:
        return image_ocr.extract_image_text(
            payload.file_path,
            allowed_roots=(paths.DATA_DIR, paths.RUNTIME_DIR),
            use_cache=payload.use_cache,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {exc}") from exc


@router.get("/search")
def search_semantic(
    q: str = Query(..., min_length=1, description="检索词或自然语言问题"),
    source: str = Query(default=""),
    platform: str = Query(default=""),
    limit: int = Query(default=20, ge=1, le=100),
) -> Dict[str, Any]:
    results = semantic_index.search(
        q,
        source=source,
        platform=platform,
        limit=limit,
        auto_sync=True,
    )
    return {"query": q, "count": len(results), "results": results}


@router.post("/export-markdown")
def export_markdown(payload: ExportMarkdownRequest) -> Response:
    if payload.file_path:
        try:
            md_text = markdown_export.convert_file_to_markdown(
                payload.file_path,
                allowed_roots=(paths.DATA_DIR, paths.RUNTIME_DIR),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"转换失败: {exc}") from exc
        return Response(
            content=md_text.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="export.md"'},
        )

    export_items = list(payload.items)
    if not export_items and payload.item_ids:
        wanted = set(payload.item_ids)
        try:
            from .library import collect_materials

            raw = collect_materials()
            all_items = raw.get("items") if isinstance(raw, dict) else raw
            if isinstance(all_items, list):
                export_items = [
                    it
                    for it in all_items
                    if isinstance(it, dict) and str(it.get("id") or "") in wanted
                ]
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"读取素材失败: {exc}") from exc

    if not export_items:
        raise HTTPException(status_code=400, detail="请提供 file_path、items 或有效的 item_ids")

    if payload.as_zip or len(export_items) > 1:
        zip_bytes = markdown_export.export_materials_zip(export_items)
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="obsidian_export.zip"'},
        )

    md_text = markdown_export.render_material_markdown(
        export_items[0],
        include_frontmatter=payload.include_frontmatter,
    )
    return Response(
        content=md_text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="material.md"'},
    )
