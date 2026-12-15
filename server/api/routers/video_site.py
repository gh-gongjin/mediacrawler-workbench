# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频站整理接口：搜索作品、列出选集、下载选中的集。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from ..schemas.video_site import (
    VideoSiteDownloadRequest,
    VideoSiteDownloadTask,
    VideoSiteDownloadTasksResponse,
    VideoSiteEpisodesRequest,
    VideoSiteEpisodesResponse,
    VideoSiteResolveLinkRequest,
    VideoSiteResolveLinkResponse,
    VideoSiteSearchAllRequest,
    VideoSiteSearchAllResponse,
    VideoSiteSearchRequest,
    VideoSiteSearchResponse,
    VideoSiteWatchlistAddRequest,
    VideoSiteWatchlistCheckResponse,
    VideoSiteWatchlistItem,
    VideoSiteWatchlistResponse,
)
from ..services.video_site import ADAPTERS, VideoSiteError, video_site_manager

router = APIRouter(prefix="/video-site", tags=["video-site"])


def _http_error(exc: VideoSiteError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/platforms")
async def list_platforms():
    """支持的视频站。"""
    return {"platforms": video_site_manager.platforms()}


@router.get("/hongguo/cover")
async def hongguo_cover(u: str):
    """红果封面代理：App 图床返回 HEIC，浏览器渲不了，这里转成 JPEG。"""
    adapter = ADAPTERS.get("hongguo")
    try:
        data = await adapter.load_cover(u)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "封面拉取失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=604800"},
    )


@router.post("/search", response_model=VideoSiteSearchResponse)
async def search_videos(request: VideoSiteSearchRequest):
    """按作品名搜索，返回可展开选集的作品列表。"""
    try:
        return await video_site_manager.search(
            request.platform, request.keyword, request.page
        )
    except VideoSiteError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "搜索失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/resolve-link", response_model=VideoSiteResolveLinkResponse)
async def resolve_link(request: VideoSiteResolveLinkRequest):
    """把粘贴的播放页链接认成作品，支持国内六站、B站番剧/影视及红果短剧。"""
    try:
        item = await video_site_manager.resolve_link(
            request.url, platform=request.platform
        )
        return VideoSiteResolveLinkResponse(item=item)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "链接识别失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/episodes", response_model=VideoSiteEpisodesResponse)
async def list_episodes(request: VideoSiteEpisodesRequest):
    """列出某个作品的选集。"""
    try:
        return await video_site_manager.episodes(request.platform, request.item_id)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "取选集失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/search-all", response_model=VideoSiteSearchAllResponse)
async def search_all_videos(request: VideoSiteSearchAllRequest):
    """跨平台聚合搜索同一关键词。"""
    return await video_site_manager.search_all(
        request.keyword, request.page, platforms=request.platforms
    )


@router.post("/download", response_model=VideoSiteDownloadTask)
async def download_episodes(request: VideoSiteDownloadRequest):
    """把选中的集排进下载队列。"""
    try:
        return await video_site_manager.download(
            request.platform,
            request.item_id,
            request.indexes,
            quality=request.quality,
            concurrency=request.concurrency,
        )
    except VideoSiteError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "排队下载失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.get("/downloads", response_model=VideoSiteDownloadTasksResponse)
async def list_downloads():
    """视频站整理的下载任务与进度。"""
    return video_site_manager.list_tasks()


@router.post("/downloads/{task_id}/cancel", response_model=VideoSiteDownloadTask)
async def cancel_download(task_id: str):
    """停止正在跑的集，没开始的集一并作废。"""
    try:
        return video_site_manager.cancel(task_id)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc


@router.post("/downloads/{task_id}/pause", response_model=VideoSiteDownloadTask)
async def pause_download(task_id: str):
    """暂停任务：正在下的这一集停在原地，后面的集保持排队。"""
    try:
        return video_site_manager.pause(task_id)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc


@router.post("/downloads/{task_id}/resume", response_model=VideoSiteDownloadTask)
async def resume_download(task_id: str):
    try:
        return video_site_manager.resume(task_id)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc


@router.post("/downloads/{task_id}/retry-failed", response_model=VideoSiteDownloadTask)
async def retry_failed_download(task_id: str):
    """仅重试任务里失败或已取消的集，已完成的保持不动。"""
    try:
        return await video_site_manager.retry_failed(task_id)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc


class VideoSiteBatchDeleteRequest(BaseModel):
    task_ids: list[str] = Field(default_factory=list)


@router.delete("/downloads/{task_id}")
async def delete_download(task_id: str):
    """只删任务记录（若在运行则自动先取消）；已下载的文件留在链接下载页。"""
    try:
        video_site_manager.delete(task_id)
    except VideoSiteError as exc:
        raise _http_error(exc) from exc
    return {"status": "ok", "task_id": task_id}


@router.post("/downloads/batch-delete")
async def batch_delete_downloads(request: VideoSiteBatchDeleteRequest):
    """批量移除视频站下载任务记录。"""
    removed = video_site_manager.batch_delete(request.task_ids)
    return {"status": "ok", "removed": removed}


@router.get("/watchlist", response_model=VideoSiteWatchlistResponse)
async def list_watchlist():
    return video_site_manager.list_watchlist()


@router.post("/watchlist", response_model=VideoSiteWatchlistItem)
async def add_watchlist(request: VideoSiteWatchlistAddRequest):
    try:
        return video_site_manager.add_watchlist(
            request.platform,
            request.item_id,
            title=request.title,
            cover=request.cover,
            quality=request.quality,
            auto_download=request.auto_download,
        )
    except VideoSiteError as exc:
        raise _http_error(exc) from exc


@router.delete("/watchlist/{entry_id:path}")
async def remove_watchlist(entry_id: str):
    if not video_site_manager.remove_watchlist(entry_id):
        raise HTTPException(status_code=404, detail={"message": "追更条目不存在"})
    return {"status": "ok", "id": entry_id}


@router.post("/watchlist/check", response_model=VideoSiteWatchlistCheckResponse)
async def check_watchlist():
    return await video_site_manager.check_watchlist()

