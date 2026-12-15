# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光剪辑接口。

固定路径（``/sources`` ``/tasks``）必须注册在 ``/{material_id}`` 之前，
否则会被动态段吃掉。
"""

import asyncio
import os
import subprocess
import sys
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response

from ..schemas.highlights import (
    HighlightAnalyzeRequest,
    HighlightAnalyzedItem,
    HighlightAnalyzedResponse,
    HighlightAutoApplyRequest,
    HighlightAutoBatchRequest,
    HighlightAutoBundleResponse,
    HighlightAutoBundleUpdateRequest,
    HighlightAutoJob,
    HighlightAutoJobsResponse,
    HighlightAutoPreview,
    HighlightAutoPreviewRequest,
    HighlightAutoRequest,
    HighlightOutput,
    HighlightOutputsResponse,
    HighlightPlatform,
    HighlightPlatformsResponse,
    HighlightRecord,
    HighlightRenderRequest,
    HighlightRenderTask,
    HighlightRenderTasksResponse,
    HighlightSourceItem,
    HighlightSourceSeason,
    HighlightSourceSeries,
    HighlightSourceSeriesResponse,
    HighlightSourcesResponse,
    HighlightTask,
    HighlightTasksResponse,
)
from ..services import highlights as service
from ..services import highlights_auto as auto_service
from ..services import highlights_platforms as platform_service
from ..services import highlights_render as render
from .video_compose import _range_file

router = APIRouter(prefix="/highlights", tags=["highlights"])
render_manager = render.highlights_render_manager
auto_manager = auto_service.highlights_auto_manager


def _http_error(exc: service.HighlightsError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


def _render_error(exc: render.HighlightsRenderError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


def _auto_error(exc: auto_service.HighlightsAutoError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


def _reveal(path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", "-R", str(path)])
    elif os.name == "nt":
        subprocess.Popen(["explorer", f"/select,{path}"])


@router.get("/sources", response_model=HighlightSourcesResponse)
async def list_sources(
    q: str = Query("", description="按标题/作者搜索"),
    only: str = Query("all", description="all | analyzed | pending"),
    limit: int = Query(60, ge=0, le=2000, description="0 表示不分页"),
    offset: int = Query(0, ge=0),
    series: str = Query("", description="剧键：展开某一季时按剧过滤"),
    season: Optional[int] = Query(None, description="季号：与 series 一起用时只取这一季"),
) -> HighlightSourcesResponse:
    index, analyzed = await asyncio.gather(
        asyncio.to_thread(service.material_index),
        asyncio.to_thread(service.highlights_manager.analyzed),
    )
    analyzed_map = {str(item.get("material_id")): item for item in analyzed}
    result = await asyncio.to_thread(
        service.build_sources, index, analyzed_map, q, only, limit, offset, series, season
    )

    return HighlightSourcesResponse(
        items=[HighlightSourceItem(**item) for item in result["items"]],
        analyzed_count=int(result.get("analyzed_count") or 0),
        total=int(result.get("total") or 0),
        offset=int(result.get("offset") or 0),
        has_more=bool(result.get("has_more")),
    )


@router.get("/source-series", response_model=HighlightSourceSeriesResponse)
async def list_source_series() -> HighlightSourceSeriesResponse:
    """「按剧分组」目录：只给剧 → 季 → 集数，逐集明细仍走 /sources。"""
    index, analyzed = await asyncio.gather(
        asyncio.to_thread(service.material_index),
        asyncio.to_thread(service.highlights_manager.analyzed),
    )
    analyzed_map = {str(item.get("material_id")): item for item in analyzed}
    result = await asyncio.to_thread(service.build_source_series, index, analyzed_map)

    return HighlightSourceSeriesResponse(
        series=[
            HighlightSourceSeries(
                key=item["key"],
                name=item["name"],
                source=item["source"],
                platform_label=item["platform_label"],
                count=item["count"],
                analyzed=item["analyzed"],
                loose=item["loose"],
                seasons=[HighlightSourceSeason(**season) for season in item["seasons"]],
            )
            for item in result["series"]
        ],
        loose=int(result.get("loose") or 0),
    )


_SOURCE_VIDEO_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".ts": "video/mp2t",
    ".flv": "video/x-flv",
}


@router.get("/sources/{material_id}/file")
async def source_file(request: Request, material_id: str) -> Response:
    """源素材本体视频流：左栏列表预览播放，带 Range 才能边播边拖。"""
    try:
        index = await asyncio.to_thread(service.material_index)
        path, _material = await asyncio.to_thread(service.resolve_material, material_id, index)
    except service.HighlightsError as exc:
        raise _http_error(exc) from exc
    # 与素材库 /media 同一口径：mp4 内部若是 hevc/av1/vp9/opus 等浏览器难解的编码，
    # 先归一化成 H.264+AAC+faststart；转码不可用或失败时退回直出原文件。
    if path.suffix.lower() == ".mp4":
        try:
            from media_platform.youtube.client import YoutubeClient

            await asyncio.to_thread(YoutubeClient._ensure_h264_mp4, path)
        except Exception:
            pass
    media_type = _SOURCE_VIDEO_MIME.get(path.suffix.lower(), "video/mp4")
    return _range_file(request, path, media_type=media_type)


@router.get("/analyzed", response_model=HighlightAnalyzedResponse)
async def list_analyzed() -> HighlightAnalyzedResponse:
    items = await asyncio.to_thread(service.highlights_manager.analyzed)
    return HighlightAnalyzedResponse(
        items=[
            HighlightAnalyzedItem(
                material_id=str(item.get("material_id") or ""),
                title=str(item.get("title") or ""),
                author=str(item.get("author") or ""),
                duration=float(item.get("duration") or 0),
                segment_count=int(item.get("segment_count") or 0),
                origin=str(item.get("origin") or "model"),
                analyzed_at=str(item.get("analyzed_at") or ""),
            )
            for item in items
        ]
    )


@router.post("/analyze", response_model=HighlightTask)
async def analyze(payload: HighlightAnalyzeRequest) -> HighlightTask:
    try:
        task = service.highlights_manager.start(payload.material_id, force=payload.force)
    except service.HighlightsError as exc:
        raise _http_error(exc) from exc
    return HighlightTask(**task)


@router.get("/tasks", response_model=HighlightTasksResponse)
async def list_tasks() -> HighlightTasksResponse:
    return HighlightTasksResponse(
        tasks=[HighlightTask(**task) for task in service.highlights_manager.tasks()]
    )


@router.get("/tasks/{task_id}", response_model=HighlightTask)
async def get_task(task_id: str) -> HighlightTask:
    try:
        return HighlightTask(**service.highlights_manager.task(task_id))
    except service.HighlightsError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=HighlightTask)
async def cancel_task(task_id: str) -> HighlightTask:
    try:
        return HighlightTask(**service.highlights_manager.cancel(task_id))
    except service.HighlightsError as exc:
        raise _http_error(exc) from exc


@router.get("/thumb")
async def segment_thumb(
    material_id: str = Query(...),
    i: int = Query(..., ge=1),
) -> FileResponse:
    path = service.thumb_path(material_id, i)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="这条片段还没有缩略图")
    return FileResponse(path, media_type="image/jpeg")


@router.post("/render", response_model=HighlightRenderTask)
async def start_render(payload: HighlightRenderRequest) -> HighlightRenderTask:
    try:
        task = render_manager.start(payload.model_dump())
    except render.HighlightsRenderError as exc:
        raise _render_error(exc) from exc
    return HighlightRenderTask(**task)


@router.get("/render/tasks", response_model=HighlightRenderTasksResponse)
async def list_render_tasks() -> HighlightRenderTasksResponse:
    return HighlightRenderTasksResponse(
        tasks=[HighlightRenderTask(**task) for task in render_manager.tasks()]
    )


@router.get("/render/tasks/{task_id}", response_model=HighlightRenderTask)
async def get_render_task(task_id: str) -> HighlightRenderTask:
    try:
        return HighlightRenderTask(**render_manager.task(task_id))
    except render.HighlightsRenderError as exc:
        raise _render_error(exc) from exc


@router.post("/render/tasks/{task_id}/cancel", response_model=HighlightRenderTask)
async def cancel_render_task(task_id: str) -> HighlightRenderTask:
    try:
        return HighlightRenderTask(**render_manager.cancel(task_id))
    except render.HighlightsRenderError as exc:
        raise _render_error(exc) from exc


@router.get("/outputs", response_model=HighlightOutputsResponse)
async def list_outputs() -> HighlightOutputsResponse:
    items = await asyncio.to_thread(render_manager.outputs)
    rows = [HighlightOutput(**item) for item in items]
    return HighlightOutputsResponse(items=rows, total_size=sum(row.size for row in rows))


@router.get("/outputs/{output_id}/file")
async def output_file(request: Request, output_id: str, n: int = Query(0, ge=0)):
    """成品播放/下载。浏览器要拖进度条就必须走 Range。"""
    try:
        path = render_manager.output_file(output_id, n)
    except render.HighlightsRenderError as exc:
        raise _render_error(exc) from exc
    return _range_file(request, path)


@router.delete("/outputs/{output_id}")
async def delete_output(output_id: str) -> dict:
    try:
        return await asyncio.to_thread(render_manager.delete_output, output_id)
    except render.HighlightsRenderError as exc:
        raise _render_error(exc) from exc


@router.post("/outputs/{output_id}/reveal")
async def reveal_output(output_id: str, n: int = Query(0, ge=0)) -> dict:
    try:
        path = render_manager.output_file(output_id, n)
    except render.HighlightsRenderError as exc:
        raise _render_error(exc) from exc
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", "-R", str(path)])
    elif os.name == "nt":
        subprocess.Popen(["explorer", f"/select,{path}"])
    return {"ok": True, "path": str(path)}


@router.post("/open-outputs")
async def open_outputs_folder() -> dict:
    try:
        target = render_manager.outputs_root()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"输出目录不可用：{exc}") from exc
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", str(target)])
    elif os.name == "nt":
        subprocess.Popen(["explorer", str(target)])
    return {"ok": True, "path": str(target)}


@router.get("/platforms", response_model=HighlightPlatformsResponse)
async def list_platforms() -> HighlightPlatformsResponse:
    return HighlightPlatformsResponse(
        items=[HighlightPlatform(**item) for item in platform_service.list_platforms()]
    )


@router.post("/auto/preview", response_model=HighlightAutoPreview)
async def auto_preview(payload: HighlightAutoPreviewRequest) -> HighlightAutoPreview:
    """出片前的预估：选哪几段、几个文件、多长时间，全部走同一套选段规则。"""
    try:
        data = await asyncio.to_thread(auto_service.preview, payload.model_dump())
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    return HighlightAutoPreview(**data)


@router.post("/auto", response_model=HighlightAutoJob)
async def start_auto(payload: HighlightAutoRequest) -> HighlightAutoJob:
    try:
        job = auto_manager.start(payload.model_dump())
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    return HighlightAutoJob(**job)


@router.post("/auto/batch", response_model=HighlightAutoJobsResponse)
async def start_auto_batch(payload: HighlightAutoBatchRequest) -> HighlightAutoJobsResponse:
    try:
        jobs = auto_manager.start_batch(payload.model_dump())
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    return HighlightAutoJobsResponse(items=[HighlightAutoJob(**item) for item in jobs])


@router.get("/auto/jobs", response_model=HighlightAutoJobsResponse)
async def list_auto_jobs() -> HighlightAutoJobsResponse:
    return HighlightAutoJobsResponse(
        items=[HighlightAutoJob(**item) for item in auto_manager.jobs()]
    )


@router.get("/auto/jobs/{job_id}", response_model=HighlightAutoJob)
async def get_auto_job(job_id: str) -> HighlightAutoJob:
    try:
        return HighlightAutoJob(**auto_manager.public(job_id))
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc


@router.post("/auto/jobs/{job_id}/cancel", response_model=HighlightAutoJob)
async def cancel_auto_job(job_id: str) -> HighlightAutoJob:
    try:
        return HighlightAutoJob(**auto_manager.cancel(job_id))
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc


@router.delete("/auto/jobs/{job_id}")
async def delete_auto_job(job_id: str) -> dict:
    try:
        return await asyncio.to_thread(auto_manager.delete, job_id)
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc


@router.get("/auto/jobs/{job_id}/file")
async def auto_job_file(
    request: Request, job_id: str, n: int = Query(0, ge=0, description="记录里的文件序号")
):
    """记录内第 n 个成品的播放/下载地址，走 Range 才能拖进度条。"""
    try:
        path = auto_manager.file(job_id, n)
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    return _range_file(request, path)


@router.post("/auto/jobs/{job_id}/reveal")
async def reveal_auto_job(job_id: str, n: int = Query(0, ge=0)) -> dict:
    try:
        path = auto_manager.file(job_id, n)
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    _reveal(path)
    return {"ok": True, "path": str(path)}


@router.post("/auto/jobs/{job_id}/apply", response_model=HighlightAutoJob)
async def apply_auto_job(job_id: str, payload: HighlightAutoApplyRequest) -> HighlightAutoJob:
    """结果清单改完（换段、裁短、去掉）后按平台重出，只动点名的平台。"""
    try:
        job = auto_manager.apply(job_id, payload.model_dump())
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    return HighlightAutoJob(**job)


@router.post("/auto/jobs/{job_id}/bundle", response_model=HighlightAutoBundleResponse)
async def build_auto_bundle(job_id: str) -> HighlightAutoBundleResponse:
    try:
        data = await asyncio.to_thread(auto_manager.zip_bundle, job_id)
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    return HighlightAutoBundleResponse(**data)


@router.patch("/auto/jobs/{job_id}/bundle", response_model=HighlightAutoJob)
async def update_auto_bundle(
    job_id: str, payload: HighlightAutoBundleUpdateRequest
) -> HighlightAutoJob:
    try:
        return HighlightAutoJob(**auto_manager.update_bundle(job_id, payload.model_dump()))
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc


@router.post("/auto/jobs/{job_id}/bundle/polish", response_model=HighlightAutoJob)
async def polish_auto_bundle(job_id: str) -> HighlightAutoJob:
    try:
        return HighlightAutoJob(**await auto_manager.polish_bundle(job_id))
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc


@router.get("/auto/jobs/{job_id}/bundle.zip")
async def download_auto_bundle(job_id: str):
    try:
        path = await asyncio.to_thread(auto_manager.zip_path, job_id)
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    return FileResponse(path, media_type="application/zip", filename=path.name)


@router.get("/auto/jobs/{job_id}/cover")
async def auto_job_cover(job_id: str) -> FileResponse:
    try:
        job = auto_manager.job(job_id)
    except auto_service.HighlightsAutoError as exc:
        raise _auto_error(exc) from exc
    name = str((job.get("bundle_meta") or {}).get("cover") or "")
    folder = service._highlights_dir() / "bundles" / str(job_id)
    path = folder / name if name else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="这条记录还没有封面")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/{material_id}", response_model=HighlightRecord)
async def get_record(material_id: str) -> HighlightRecord:
    try:
        record = await asyncio.to_thread(service.highlights_manager.get_record, material_id)
    except service.HighlightsError as exc:
        raise _http_error(exc) from exc
    return HighlightRecord(**record)


@router.delete("/{material_id}")
async def delete_record(material_id: str) -> dict:
    try:
        await asyncio.to_thread(service.highlights_manager.delete_record, material_id)
    except service.HighlightsError as exc:
        raise _http_error(exc) from exc
    return {"ok": True}
