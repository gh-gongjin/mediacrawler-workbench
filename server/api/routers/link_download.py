# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""链接下载接口：解析网页、下载任务、最近下载操作。"""

from __future__ import annotations

import asyncio
from urllib.parse import quote
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from ..schemas.link_download import (
    DownloadQueuePauseRequest,
    DownloadQueueResponse,
    DownloadSettings,
    DownloadSettingsResponse,
    LinkBrowserRequest,
    LinkDownloadJob,
    LinkDownloadJobsResponse,
    LinkDownloadStartRequest,
    LinkGroup,
    LinkGroupMoveRequest,
    LinkGroupNameRequest,
    LinkGroupsResponse,
    LinkJobBatchDeleteRequest,
    LinkJobGroupRequest,
    LinkParseRequest,
    LinkParseResponse,
    SocialGroupAssignRequest,
    SocialGroupMapResponse,
)
from ..services import run_history
from ..services import video_site_login
from ..services.download_settings import download_settings
from ..services.link_download import (
    LinkDownloadError,
    link_download_manager,
)
from .data import MEDIA_MIME_TYPES, _iter_media, _parse_range

router = APIRouter(prefix="/download", tags=["download"])

DOWNLOADS_MIME_TYPES = {
    **MEDIA_MIME_TYPES,
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".bmp": "image/bmp",
    ".avif": "image/avif",
}


def _http_error(exc: LinkDownloadError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.post("/parse", response_model=LinkParseResponse)
async def parse_link(request: LinkParseRequest, http_request: Request):
    """解析网页：先试 yt-dlp，失败再用浏览器嗅探媒体地址。"""
    # 站点会按 Accept-Language 给不同语言的标题（如 cn.pornhub.com 的中文标题），
    # yt-dlp 默认带 en-us，不转发浏览器语言的话标题会与用户看到的页面不一致
    language = str(http_request.headers.get("accept-language") or "").strip()
    try:
        return await link_download_manager.parse(
            request.url,
            http_headers={"Accept-Language": language} if language else None,
        )
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "解析失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/start", response_model=LinkDownloadJob)
async def start_download(request: LinkDownloadStartRequest):
    """按解析结果里的某个清晰度/媒体地址开始下载。"""
    try:
        return await link_download_manager.start(request.parse_id, request.option_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.get("/jobs", response_model=LinkDownloadJobsResponse)
async def list_jobs(entry: Optional[str] = Query(None, pattern="^(web|video|pan)$")):
    """最近下载记录（下载中的任务会带实时进度）；entry 按入口筛视频站 / 网页 / 网盘。"""
    return link_download_manager.list_jobs(entry)


@router.get("/settings", response_model=DownloadSettingsResponse)
async def get_download_settings():
    """下载通道的并发槽位与排队策略。"""
    return {**download_settings.get(), "paused": download_settings.paused}


@router.put("/settings", response_model=DownloadSettingsResponse)
async def save_download_settings(payload: DownloadSettings):
    settings = link_download_manager.apply_settings(payload.model_dump())
    run_history.trim_runs(settings["history_limit"])
    return {**settings, "paused": download_settings.paused}


@router.get("/queue", response_model=DownloadQueueResponse)
async def get_download_queue():
    """下载队列快照：运行中、排队中与最近被拒的任务。"""
    return link_download_manager.queue_snapshot()


@router.post("/queue/pause", response_model=DownloadSettingsResponse)
async def pause_download_queue(payload: DownloadQueuePauseRequest):
    paused = link_download_manager.set_paused(payload.paused)
    return {**download_settings.get(), "paused": paused}


@router.post("/queue/clear")
async def clear_download_queue():
    return {"canceled": link_download_manager.clear_queue()}


@router.get("/groups", response_model=LinkGroupsResponse)
async def list_groups(entry: Optional[str] = Query(None, pattern="^(web|video|pan|social)$")):
    """已下载视频的分组列表；entry 按入口筛视频站 / 网页 / 自媒体（网盘不走分组）。"""
    return link_download_manager.list_groups(entry)


@router.post("/groups", response_model=LinkGroup)
async def create_group(request: LinkGroupNameRequest):
    try:
        return link_download_manager.create_group(request.name, request.parent_id, request.entry)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.patch("/groups/{group_id}", response_model=LinkGroup)
async def rename_group(group_id: str, request: LinkGroupNameRequest):
    try:
        return link_download_manager.rename_group(group_id, request.name)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.patch("/groups/{group_id}/parent", response_model=LinkGroup)
async def move_group(group_id: str, request: LinkGroupMoveRequest):
    """把分组挪到另一个上级分组下；parent_id 为空表示挪到顶层。"""
    try:
        return link_download_manager.move_group(group_id, request.parent_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.delete("/groups/{group_id}")
async def delete_group(group_id: str):
    try:
        moved = link_download_manager.delete_group(group_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc
    return {"status": "ok", "moved": moved}


@router.get("/social-groups", response_model=SocialGroupMapResponse)
async def social_group_map():
    """自媒体素材的分组归属表（`平台:作品ID` -> group_id）。"""
    return SocialGroupMapResponse(assignments=link_download_manager.social_group_map())


@router.post("/social-groups/assign", response_model=SocialGroupMapResponse)
async def assign_social_group(request: SocialGroupAssignRequest):
    """把一条自媒体素材挂进 / 移出分组。"""
    try:
        assignments = link_download_manager.assign_social_group(
            request.platform, request.note_id, request.group_id
        )
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc
    return SocialGroupMapResponse(assignments=assignments)


@router.patch("/jobs/{job_id}/group", response_model=LinkDownloadJob)
async def assign_job_group(job_id: str, request: LinkJobGroupRequest):
    """把一条已下载记录放进分组；group_id 为空表示移出分组。"""
    try:
        return link_download_manager.assign_job_group(job_id, request.group_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/{job_id}/cancel", response_model=LinkDownloadJob)
async def cancel_job(job_id: str):
    try:
        return await link_download_manager.cancel(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/{job_id}/pause", response_model=LinkDownloadJob)
async def pause_job(job_id: str):
    """暂停下载：半成品留在盘上，继续时接着下。"""
    try:
        return await link_download_manager.pause(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/{job_id}/resume", response_model=LinkDownloadJob)
async def resume_job(job_id: str):
    try:
        return await link_download_manager.resume(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/{job_id}/retry", response_model=LinkDownloadJob)
async def retry_job(job_id: str):
    try:
        return await link_download_manager.retry(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/{job_id}/requeue", response_model=LinkDownloadJob)
async def requeue_job(job_id: str):
    """被拒绝或已取消的任务重新排到队首。"""
    try:
        return link_download_manager.requeue(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/{job_id}/front", response_model=LinkDownloadJob)
async def move_job_to_front(job_id: str):
    """把排队中的任务置顶。"""
    try:
        return link_download_manager.move_to_front(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, delete_file: bool = True):
    """删除下载记录（若在下载中则自动先取消）；delete_file=false 时只移除记录，本地文件保持不动。"""
    try:
        return await link_download_manager.delete(job_id, delete_file=delete_file)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/batch-delete")
async def batch_delete_jobs(request: LinkJobBatchDeleteRequest):
    """批量删除下载任务及记录；delete_file=false 时保留已下载的本地文件。"""
    try:
        return await link_download_manager.batch_delete(
            request.job_ids, delete_file=request.delete_file
        )
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc



@router.post("/jobs/{job_id}/reveal")
async def reveal_job(job_id: str):
    try:
        link_download_manager.reveal(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc
    return {"status": "ok"}


@router.post("/reveal")
async def reveal_downloads():
    try:
        link_download_manager.reveal()
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc
    return {"status": "ok"}


@router.get("/cover/{job_id}")
async def get_download_cover(job_id: str, thumb: bool = False):
    """任务封面的本地副本：远端可访问则存下来，否则从成品抽帧；都没有就 404。

    ``thumb=1`` 给素材库列表用：原封面可能是远端大图，先缩成小尺寸 webp。
    """
    try:
        resolved = await link_download_manager.cover_path(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc
    if resolved is None:
        raise HTTPException(
            status_code=404, detail={"message": "没有可用封面", "detail": ""}
        )
    media_type = DOWNLOADS_MIME_TYPES.get(resolved.suffix.lower())
    if media_type is None:
        raise HTTPException(status_code=404, detail="Unsupported media type")
    cache_control = "private, max-age=86400"
    if thumb:
        from ..services import thumbnails

        thumb_path = await asyncio.to_thread(thumbnails.get_thumbnail, resolved)
        if thumb_path is not None:
            resolved, media_type = thumb_path, "image/webp"
            cache_control = "private, max-age=3600"
    return Response(
        content=resolved.read_bytes(),
        media_type=media_type,
        headers={"Cache-Control": cache_control},
    )


@router.get("/media/{job_id}")
async def get_download_media(job_id: str, request: Request, download: bool = False):
    """Serve a finished download with byte-range support for in-page playback."""
    try:
        resolved = link_download_manager.media_path(job_id)
    except LinkDownloadError as exc:
        raise _http_error(exc) from exc

    if resolved.suffix.lower() in (".mp4", ".m4v", ".mov"):
        try:
            from tools.ts_to_mp4 import is_mpeg_ts_file, remux_ts_to_mp4

            if is_mpeg_ts_file(resolved):
                await asyncio.to_thread(remux_ts_to_mp4, resolved, resolved)
        except Exception:
            pass

    if resolved.suffix.lower() == ".mp4":
        try:
            from media_platform.youtube.client import YoutubeClient

            await asyncio.to_thread(YoutubeClient._ensure_h264_mp4, resolved)
        except Exception:
            pass

    media_type = DOWNLOADS_MIME_TYPES.get(resolved.suffix.lower())
    if media_type is None:
        raise HTTPException(status_code=404, detail="Unsupported media type")

    size = resolved.stat().st_size
    disposition = "attachment" if download else "inline"
    filename = resolved.name.replace('"', "")
    ascii_name = filename.encode("ascii", "ignore").decode().strip()
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "Content-Disposition": (
            f'{disposition}; filename="{ascii_name or f"download{resolved.suffix}"}"; '
            f"filename*=UTF-8''{quote(filename)}"
        ),
    }

    range_header = request.headers.get("range")
    if range_header:
        try:
            start, end = _parse_range(range_header, size)
        except (TypeError, ValueError):
            return Response(
                status_code=416,
                headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes */{size}"},
            )
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)
        return StreamingResponse(
            _iter_media(resolved, start, end),
            status_code=206,
            media_type=media_type,
            headers=headers,
        )

    headers["Content-Length"] = str(size)
    if size == 0:
        return Response(content=b"", media_type=media_type, headers=headers)
    return StreamingResponse(
        _iter_media(resolved, 0, size - 1),
        media_type=media_type,
        headers=headers,
    )


@router.post("/browser")
async def open_login_browser(request: Optional[LinkBrowserRequest] = None):
    """在嗅探浏览器里打开目标页，让用户就地完成登录（扫码/验证码）。"""
    url = request.url if request else ""
    platform = video_site_login.platform_for_url(url)
    if platform:
        # 先记基线再开窗：登录完成后新增的 Cookie 用来判断视频站登录态
        video_site_login.mark_opened(platform)
    try:
        return await link_download_manager.open_browser(url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=500,
            detail={"message": "无法打开浏览器", "detail": str(exc)},
        ) from exc
