# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布接口：平台/通道清单、可发布作品、作品封面与逐通道授权。"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from ..schemas.publish import (
    BilibiliCookiesRequest,
    BilibiliSaveResponse,
    OAuthStartResponse,
    OAuthStatusResponse,
    OkResponse,
    PublishAuthStatusResponse,
    PublishPlatformListResponse,
    PublishTask,
    PublishTaskCreate,
    PublishTaskCreateResponse,
    PublishTaskDeleteResponse,
    PublishTaskListResponse,
    PublishTitleSuggestRequest,
    PublishTitleSuggestResponse,
    PublishWorkListResponse,
    RevokeResponse,
    YoutubeClientRequest,
)
from ..services import platform_auth
from ..services.publish import credentials, manager, oauth, registry, title_rewrite, works
from ..services.publish.base import PublishError
from ..services.video_compose import VideoComposeError, video_compose_manager
from .video_compose import _range_file

router = APIRouter(prefix="/publish", tags=["publish"])


def _http_error(exc: PublishError) -> HTTPException:
    """发布侧错误统一成 detail{message, detail}，与作品封面接口口径一致。"""
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/platforms", response_model=PublishPlatformListResponse)
async def list_platforms():
    """平台清单：可见性、专属字段、通道能力与登录态就绪情况。"""
    return await asyncio.to_thread(registry.list_platforms)


@router.get("/works", response_model=PublishWorkListResponse)
async def list_works(
    q: str = Query("", max_length=200),
    ratio: str = Query("all", pattern="^(all|tall|wide|square)$"),
    duration: str = Query("all", pattern="^(all|s|m|l)$"),
    subtitled: bool = Query(False),
    include_published: bool = Query(False),
    limit: int = Query(works.PAGE_SIZE, ge=0, le=2000),
    offset: int = Query(0, ge=0),
):
    """可发布作品：素材库里已经落盘的视频。

    默认口径是「待发布」：本地文件存在且没成功发布过。``include_published=1``
    才把已发布过的并进来（行内带「已发 N 次」）。筛选是平台无关的画幅 / 时长。

    默认分页（``limit=PAGE_SIZE``），只探测本次返回的这一页；``limit=0``
    表示不分页，给脚本与旧调用留的口子。
    """
    return await asyncio.to_thread(
        works.list_works, q, ratio, duration, subtitled, include_published, limit, offset
    )


@router.post("/title/suggest", response_model=PublishTitleSuggestResponse)
async def suggest_publish_title(body: PublishTitleSuggestRequest):
    """发布页「美化标题」：优先调用全局模型，不可用时本地模板兜底。"""
    return await title_rewrite.suggest_titles(
        body.title,
        body.description,
        body.platform,
    )


@router.get("/works/thumb")
async def work_thumb(ref: str = Query(..., min_length=1, max_length=1024)):
    """作品封面：没有现成封面时从视频里抽一帧。"""
    try:
        source = works.work_file(ref)
        key = "publish_" + hashlib.md5(ref.encode("utf-8")).hexdigest()[:16]
        target = await asyncio.to_thread(video_compose_manager.ensure_thumb, key, source)
    except PublishError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "detail": exc.detail},
        ) from exc
    except VideoComposeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "detail": exc.detail},
        ) from exc
    # 封面随源文件的 mtime 变化：带上 ETag 让浏览器缓存一天，换了源文件自然会失效
    try:
        stamp = target.stat()
        etag = f'"{int(stamp.st_mtime)}-{stamp.st_size}"'
    except OSError:
        etag = ""
    headers = {"Cache-Control": "private, max-age=86400"}
    if etag:
        headers["ETag"] = etag
    return FileResponse(str(target), media_type="image/jpeg", headers=headers)


# --- 发布授权（M1）-------------------------------------------------------
# 凭据与采集登录物理分文件：这里只操作 publish_credentials.json；
# studio 通道的登录态只读 platform_auth，不写回任何东西。


def _auth_status_sync() -> Dict[str, Any]:
    entries = {
        str(item.get("platform") or ""): item
        for item in platform_auth.list_platforms()
    }
    return {
        "youtube": {
            "studio": credentials.studio_status(entries.get("yt") or {}),
            "api_v3": credentials.youtube_status(),
        },
        "bilibili": credentials.bilibili_status(),
        "douyin": credentials.douyin_status(entries.get("dy") or {}),
        "oauth": oauth.flow.status(),
    }


_VIDEO_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".ts": "video/mp2t",
    ".flv": "video/x-flv",
}


@router.get("/works/file")
async def work_file(request: Request, ref: str = Query(..., min_length=1, max_length=1024)):
    """作品本体视频流：发布前本地预览播放，带 Range 才能边播边拖。"""
    try:
        source = works.work_file(ref)
    except PublishError as exc:
        raise _http_error(exc) from exc
    media_type = _VIDEO_MIME.get(source.suffix.lower(), "video/mp4")
    return _range_file(request, source, media_type=media_type)


@router.get("/auth/status", response_model=PublishAuthStatusResponse)
async def auth_status():
    """发布设置页与发布页共用：逐通道授权状态，凭据只回掩码。"""
    return await asyncio.to_thread(_auth_status_sync)


@router.get("/auth/youtube/studio/status", response_model=dict)
async def youtube_studio_status():
    """Studio 通道登录态：只读采集 Cookie，不新增也不写回凭据。"""
    return await asyncio.to_thread(credentials.studio_status)


@router.post("/auth/youtube/client", response_model=OkResponse)
async def save_youtube_client(body: YoutubeClientRequest):
    """保存用户自建 Cloud 项目的 OAuth 客户端；只写本机，不回显 secret。"""
    try:
        return await asyncio.to_thread(
            credentials.save_youtube_client, body.client_id, body.client_secret
        )
    except PublishError as exc:
        raise _http_error(exc) from exc


@router.get("/auth/youtube/secret")
async def youtube_client_secret():
    """发布设置页「眼睛」按钮：取已保存的 Client secret 明文，仅本机回环可用。"""
    client = await asyncio.to_thread(credentials.youtube_client)
    return {"client_secret": client.get("client_secret", "")}


@router.post("/auth/youtube/start", response_model=OAuthStartResponse)
async def start_youtube_oauth():
    """起本机 127.0.0.1 随机端口 loopback server 并打开系统浏览器。"""
    try:
        return await asyncio.to_thread(oauth.flow.start)
    except PublishError as exc:
        raise _http_error(exc) from exc


@router.get("/auth/youtube/oauth", response_model=OAuthStatusResponse)
async def youtube_oauth_status():
    """授权会话的轻量轮询入口；不读凭据文件，避免每次轮询都扫 profile。"""
    return oauth.flow.status()


@router.post("/auth/youtube/revoke", response_model=RevokeResponse)
async def revoke_youtube():
    """撤销只清本机 API v3 令牌；Studio 通道仍保持可用。"""
    return await asyncio.to_thread(credentials.revoke_youtube)


@router.post("/auth/bilibili/save", response_model=BilibiliSaveResponse)
async def save_bilibili_cookies(body: BilibiliCookiesRequest):
    """保存投稿 Cookie；缺 bili_jct 返回「凭证不完整」而不是假装成功。"""
    result = await asyncio.to_thread(credentials.save_bilibili_cookies, body.cookies)
    return {"ok": bool(result.get("authorized")), "authorization": result}


# --- 发布任务（M3；docs/14 §5）-------------------------------------------


@router.post("/tasks", response_model=PublishTaskCreateResponse)
async def create_publish_tasks(body: PublishTaskCreate):
    """一次多平台拆 N 条任务；通道不 ready 时整批拒绝，不产生半成品。"""
    try:
        return await asyncio.to_thread(
            manager.publish_manager.create, body.model_dump()
        )
    except PublishError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks", response_model=PublishTaskListResponse)
async def list_publish_tasks(status: str = Query("", max_length=32)):
    """发布记录页签：all / running / done / failed，含通道与读回可见性。"""
    return await asyncio.to_thread(manager.publish_manager.list_tasks, status)


@router.get("/tasks/{task_id}", response_model=PublishTask)
async def get_publish_task(task_id: str):
    try:
        return await asyncio.to_thread(manager.publish_manager.get, task_id)
    except PublishError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/retry", response_model=PublishTask)
async def retry_publish_task(task_id: str):
    """重试沿用原通道，绝不自动 failover 到另一条通道。"""
    try:
        return await asyncio.to_thread(manager.publish_manager.retry, task_id)
    except PublishError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=PublishTask)
async def cancel_publish_task(task_id: str):
    """只允许取消排队中的任务；上传已开始时不假装能中断平台侧请求。"""
    try:
        return await asyncio.to_thread(manager.publish_manager.cancel, task_id)
    except PublishError as exc:
        raise _http_error(exc) from exc


@router.delete("/tasks/{task_id}", response_model=PublishTaskDeleteResponse)
async def delete_publish_task(task_id: str):
    """删本地发布记录；平台作品、草稿与本地视频文件都不受影响。"""
    try:
        return await asyncio.to_thread(manager.publish_manager.delete, task_id)
    except PublishError as exc:
        raise _http_error(exc) from exc
