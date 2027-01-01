# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Gallery reading progress and CBZ/PDF export API endpoints."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

import paths
from ..services import comic_translator, gallery_archive, gallery_tasks, source_runtime

router = APIRouter(prefix="/gallery", tags=["gallery"])


class ReadingProgressPayload(BaseModel):
    page: int = Field(0, ge=0)
    total_pages: int = Field(0, ge=0)
    mode: Literal["single", "double", "webtoon"] = "single"
    chapter_index: Optional[int] = Field(default=None, ge=0)
    scroll_ratio: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class GalleryExportPayload(BaseModel):
    title: str = "gallery"
    image_paths: list[str] = Field(default_factory=list)
    format: Literal["cbz", "pdf"] = "cbz"


@router.get("/progress")
def list_all_reading_progress():
    return {"items": gallery_archive.list_all_progress()}


@router.get("/progress/{item_key:path}")
def get_reading_progress(item_key: str):
    return gallery_archive.get_progress(item_key)


@router.put("/progress/{item_key:path}")
def save_reading_progress(item_key: str, body: ReadingProgressPayload):
    try:
        return gallery_archive.save_progress(
            item_key,
            page=body.page,
            total_pages=body.total_pages,
            mode=body.mode,
            chapter_index=body.chapter_index,
            scroll_ratio=body.scroll_ratio,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/export")
def export_gallery_archive(body: GalleryExportPayload):
    resolved = gallery_archive.resolve_safe_image_paths(body.image_paths)
    if not resolved:
        raise HTTPException(status_code=400, detail="未找到可导出的本地图片文件")

    safe_title = "".join(c for c in (body.title or "gallery") if c not in '\\/:*?"<>|').strip() or "gallery"
    if body.format == "cbz":
        data = gallery_archive.export_cbz_bytes(resolved)
        media_type = "application/vnd.comicbook+zip"
        ext = "cbz"
    else:
        data = gallery_archive.export_pdf_bytes(resolved)
        media_type = "application/pdf"
        ext = "pdf"

    encoded_name = quote(f"{safe_title}.{ext}")
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
    )


class GalleryDownloadPayload(BaseModel):
    item_key: str = ""
    title: str = "gallery"
    urls: list[str] = Field(default_factory=list)
    source_id: str = ""


class CbzImportPayload(BaseModel):
    title: str = "imported"
    archive_b64: str = Field(..., min_length=1)


class PrivateFavoritePayload(BaseModel):
    source_id: str
    source_name: str = ""
    item_id: str
    title: str = ""
    author: str = ""
    cover: str = ""
    kind: str = "gallery"
    tags: list[str] = Field(default_factory=list)
    pages: list[str] = Field(default_factory=list)
    group: str = "默认"


class FavoriteGroupPayload(BaseModel):
    group: str = "默认"


class MediaDownloadPayload(BaseModel):
    item_key: str = ""
    title: str = "media"
    url: str = Field(..., min_length=1)
    media_kind: Literal["video", "audio"] = "video"
    source_id: str = ""


class NovelDownloadPayload(BaseModel):
    source_id: str = Field(..., min_length=1)
    item_id: str = Field(..., min_length=1)
    item_key: str = ""
    title: str = ""
    max_chapters: int = Field(default=50, ge=1, le=200)


class HistoryRecordPayload(BaseModel):
    source_id: str
    source_name: str = ""
    item_id: str
    title: str = ""
    author: str = ""
    cover: str = ""
    kind: str = "gallery"
    tags: list[str] = Field(default_factory=list)
    pages: list[str] = Field(default_factory=list)


@router.get("/offline")
def list_offline_galleries():
    return {"items": gallery_archive.list_offline_galleries()}


@router.delete("/offline/{item_id:path}")
def delete_offline_gallery(item_id: str):
    if not gallery_archive.delete_offline_gallery(item_id):
        raise HTTPException(status_code=404, detail="离线条目不存在")
    return {"ok": True}


@router.get("/file")
def read_offline_gallery_file(path: str = Query(..., min_length=1)):
    base = paths.DATA_DIR.resolve()
    allowed_roots = (
        gallery_archive._private_galleries_dir().resolve(),
        gallery_archive._private_media_dir().resolve(),
    )
    target = (base / path).resolve()
    if not target.is_file() or not any(root in target.parents for root in allowed_roots):
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target)


@router.post("/download")
async def download_offline_gallery(body: GalleryDownloadPayload):
    headers: dict[str, str] = {}
    allowed: list[str] = []
    if body.source_id:
        headers = await source_runtime.build_plugin_request_headers(body.source_id)
        proxy_url = source_runtime.effective_proxy_url(body.source_id)
        try:
            allowed = await source_runtime.get_plugin_allowed_domains(body.source_id)
        except Exception:
            allowed = []
    else:
        proxy_url = source_runtime.effective_global_proxy_url()
    try:
        entry = await gallery_archive.download_gallery_to_local(
            body.item_key,
            body.title,
            body.urls,
            headers=headers or None,
            proxy_url=proxy_url,
            allowed_domains=allowed or None,
        )
        return {"ok": True, "item": entry}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import-cbz")
def import_cbz_gallery(body: CbzImportPayload):
    try:
        raw = base64.b64decode(body.archive_b64.encode("ascii"), validate=True)
        entry = gallery_archive.import_cbz_bytes(body.title, raw)
        return {"ok": True, "item": entry}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="CBZ 文件编码无效") from exc


@router.get("/favorites")
def list_private_favorites():
    return {"items": gallery_archive.load_private_favorites()}


@router.post("/favorites")
def add_private_favorite(body: PrivateFavoritePayload):
    try:
        return {"ok": True, "item": gallery_archive.save_private_favorite(body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/favorites/{source_id}/{item_id}")
def remove_private_favorite(source_id: str, item_id: str):
    if not gallery_archive.delete_private_favorite(source_id, item_id):
        raise HTTPException(status_code=404, detail="收藏条目不存在")
    return {"ok": True}


@router.post("/favorites/check-updates")
async def check_private_favorites_updates():
    plugins = await source_runtime.list_plugins()
    domain_map: dict[str, list[str]] = {}
    for p in plugins:
        pid = str(p.get("id") or "")
        pinned = source_runtime.get_pinned_domains(pid)
        domains = pinned or source_runtime.domains_from_manifest(p.get("manifest"))
        domain_map[pid] = [str(d) for d in domains]

    async def _invoke(source_id: str, item_id: str):
        return await source_runtime.invoke_plugin(
            source_id,
            "detail",
            {"id": item_id},
            timeout_sec=10.0,
            allowed_domains=domain_map.get(source_id, []),
        )

    summary = await gallery_archive.check_private_favorites_updates(_invoke)
    return {"ok": True, **summary}


@router.post("/favorites/{source_id}/{item_id}/mark-read")
def mark_private_favorite_read(source_id: str, item_id: str):
    if not gallery_archive.mark_private_favorite_read(source_id, item_id):
        raise HTTPException(status_code=404, detail="收藏条目不存在")
    return {"ok": True}


@router.patch("/favorites/{source_id}/{item_id}/group")
def update_private_favorite_group(source_id: str, item_id: str, body: FavoriteGroupPayload):
    if not gallery_archive.update_private_favorite_group(source_id, item_id, body.group):
        raise HTTPException(status_code=404, detail="收藏条目不存在")
    return {"ok": True}


@router.post("/download-media")
async def download_offline_media(body: MediaDownloadPayload):
    headers: dict[str, str] = {}
    allowed: list[str] = []
    if body.source_id:
        headers = await source_runtime.build_plugin_request_headers(body.source_id)
        proxy_url = source_runtime.effective_proxy_url(body.source_id)
        try:
            allowed = await source_runtime.get_plugin_allowed_domains(body.source_id)
        except Exception:
            allowed = []
    else:
        proxy_url = source_runtime.effective_global_proxy_url()
    try:
        entry = await gallery_archive.download_media_to_local(
            body.item_key,
            body.title,
            body.url,
            media_kind=body.media_kind,
            headers=headers or None,
            proxy_url=proxy_url,
            allowed_domains=allowed or None,
        )
        return {"ok": True, "item": entry}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/download-novel")
async def download_offline_novel(body: NovelDownloadPayload):
    """Single-shot novel download endpoint (delegates to the shared task core)."""
    try:
        entry, warning = await gallery_tasks._run_novel_task(
            "",
            item_key=body.item_key or f"{body.source_id}:{body.item_id}",
            title=body.title,
            source_id=body.source_id,
            item_id=body.item_id,
            max_chapters=body.max_chapters,
        )
        return {"ok": True, "item": entry, **({"warning": warning} if warning else {})}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/history")
def list_private_history():
    return {"items": gallery_archive.load_private_history()}


@router.post("/history")
def record_private_history(body: HistoryRecordPayload):
    try:
        return {"ok": True, "item": gallery_archive.record_private_history(body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/history")
def clear_private_history():
    gallery_archive.clear_private_history()
    return {"ok": True}


class OfflineTaskCreatePayload(BaseModel):
    kind: Literal["gallery", "novel", "video", "audio"] = "gallery"
    title: str = ""
    item_key: str = ""
    source_id: str = ""
    source_name: str = ""
    item_id: str = ""
    episode_id: str = ""
    urls: list[str] = Field(default_factory=list)
    media_url: str = ""
    stream_headers: dict[str, str] = Field(default_factory=dict)
    max_pages: int = Field(default=80, ge=1, le=500)
    max_chapters: int = Field(default=50, ge=1, le=200)


class SeriesMediaEpisode(BaseModel):
    id: str = Field(..., min_length=1)
    title: str = ""
    url: str = ""


class SeriesMediaTaskPayload(BaseModel):
    source_id: str = Field(..., min_length=1)
    source_name: str = ""
    item_id: str = Field(..., min_length=1)
    title: str = ""
    media_kind: Literal["video", "audio"] = "video"
    episodes: list[SeriesMediaEpisode] = Field(default_factory=list)


@router.get("/tasks")
def list_offline_tasks():
    return gallery_tasks.list_tasks()


@router.post("/tasks")
async def create_offline_task(body: OfflineTaskCreatePayload):
    has_item_ref = bool(body.source_id.strip() and body.item_id.strip())
    if body.kind in ("video", "audio") and not body.media_url.strip() and not has_item_ref:
        raise HTTPException(status_code=400, detail="音视频离线任务缺少播放地址或作品标识")
    if body.kind == "novel" and (not body.source_id.strip() or not body.item_id.strip()):
        raise HTTPException(status_code=400, detail="小说离线任务缺少 source_id 或 item_id")
    if body.kind == "gallery" and not body.urls and (not body.source_id.strip() or not body.item_id.strip()):
        raise HTTPException(status_code=400, detail="图集离线任务缺少图片地址或作品标识")
    task = gallery_tasks.enqueue_task(
        kind=body.kind,
        title=body.title,
        item_key=body.item_key,
        source_id=body.source_id,
        source_name=body.source_name,
        item_id=body.item_id,
        episode_id=body.episode_id,
        urls=body.urls,
        media_url=body.media_url,
        stream_headers=body.stream_headers or None,
        max_pages=body.max_pages,
        max_chapters=body.max_chapters,
    )
    return {"ok": True, "task": task}


@router.post("/tasks/media-series")
async def create_series_media_tasks(body: SeriesMediaTaskPayload):
    if not body.episodes:
        raise HTTPException(status_code=400, detail="请至少提供一个分集")
    tasks = gallery_tasks.enqueue_series_media_tasks(
        source_id=body.source_id.strip(),
        source_name=body.source_name.strip(),
        item_id=body.item_id.strip(),
        title=body.title.strip(),
        media_kind=body.media_kind,
        episodes=[ep.model_dump() for ep in body.episodes],
    )
    return {"ok": True, "tasks": tasks, "count": len(tasks)}


@router.post("/tasks/clear-finished")
def clear_finished_offline_tasks():
    removed = gallery_tasks.clear_finished_tasks()
    return {"ok": True, "removed": removed}


@router.post("/tasks/{task_id}/retry")
async def retry_offline_task(task_id: str):
    task = gallery_tasks.retry_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在或尚未结束，无法重试")
    return {"ok": True, "task": task}


@router.post("/tasks/{task_id}/cancel")
async def cancel_offline_task(task_id: str):
    if not gallery_tasks.cancel_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在或已结束")
    return {"ok": True}


@router.delete("/tasks/{task_id}")
def delete_offline_task(task_id: str):
    if not gallery_tasks.delete_task(task_id):
        raise HTTPException(status_code=400, detail="仅支持删除已结束的任务记录")
    return {"ok": True}


class ComicTranslateConfigPayload(BaseModel):
    use_custom_vision: Optional[bool] = None
    provider: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None
    target_lang: Optional[Literal["zh-CN", "zh-TW", "en"]] = None
    layout_mode: Optional[Literal["auto", "vertical", "horizontal"]] = None
    style: Optional[Literal["natural", "faithful", "literary"]] = None


class ComicTranslatePagePayload(BaseModel):
    image_path: str = ""
    image_url: str = ""
    image_b64: str = ""
    source_id: str = ""
    target_lang: Optional[Literal["zh-CN", "zh-TW", "en"]] = None
    layout_mode: Optional[Literal["auto", "vertical", "horizontal"]] = None
    style: Optional[Literal["natural", "faithful", "literary"]] = None
    force: bool = False


class ComicTranslateBookPayload(BaseModel):
    offline_item_id: str = Field(..., min_length=1)
    target_lang: Optional[Literal["zh-CN", "zh-TW", "en"]] = None
    layout_mode: Optional[Literal["auto", "vertical", "horizontal"]] = None
    style: Optional[Literal["natural", "faithful", "literary"]] = None


@router.get("/translate-config")
def get_comic_translate_config():
    return comic_translator.get_translate_config()


@router.put("/translate-config")
def save_comic_translate_config(body: ComicTranslateConfigPayload):
    return comic_translator.save_translate_config(body.model_dump(exclude_none=True))


@router.post("/translate-page")
async def translate_comic_page_endpoint(body: ComicTranslatePagePayload):
    try:
        return await comic_translator.translate_comic_page(
            image_path=body.image_path,
            image_url=body.image_url,
            image_b64=body.image_b64,
            source_id=body.source_id,
            target_lang=body.target_lang,
            layout_mode=body.layout_mode,
            style=body.style,
            force=body.force,
        )
    except comic_translator.ComicTranslateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/translate-book")
async def translate_comic_book_endpoint(body: ComicTranslateBookPayload):
    try:
        job = comic_translator.enqueue_book_translate_job(
            offline_item_id=body.offline_item_id,
            target_lang=body.target_lang,
            layout_mode=body.layout_mode,
            style=body.style,
        )
        return {"ok": True, "job": job}
    except comic_translator.ComicTranslateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/translate-jobs")
def list_comic_translate_jobs():
    return {"jobs": comic_translator.list_translate_jobs()}


@router.get("/translate-jobs/{job_id}")
def get_comic_translate_job(job_id: str):
    job = comic_translator.get_translate_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="汉化任务不存在")
    return {"job": job}
