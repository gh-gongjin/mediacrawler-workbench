# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐采集接口：搜索、链接解析、下载队列、登录与封面。"""

from __future__ import annotations

from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from ..schemas.music import (
    MusicClearResponse,
    MusicCollectionCreateRequest,
    MusicCollectionDeleteResponse,
    MusicCollectionMutationResponse,
    MusicCollectionUpdateRequest,
    MusicCollectionsResponse,
    MusicCategoryPlaylistsResponse,
    MusicEnqueueRequest,
    MusicEnqueueResponse,
    MusicJob,
    MusicJobsResponse,
    MusicLibraryBatchRequest,
    MusicLibraryBatchResponse,
    MusicLibraryDeleteRequest,
    MusicLibraryDeleteResponse,
    MusicLibraryResponse,
    MusicLoginRequest,
    MusicOpenFolderRequest,
    MusicPlatformsResponse,
    MusicPlaylistCategoriesResponse,
    MusicResolveRequest,
    MusicResolveResponse,
    MusicSearchResponse,
    MusicSettingsResponse,
    MusicSettingsUpdateRequest,
    MusicStatusResponse,
    MusicSubscription,
    MusicSubscriptionCreateRequest,
    MusicSubscriptionSyncResponse,
    MusicSubscriptionsResponse,
    MusicToplistsResponse,
    MusicTranscodeRequest,
    MusicTranscodeResponse,
)
from music.service import music_manager
from music.settings import music_settings
from music.types import MusicError

router = APIRouter(prefix="/music", tags=["music"])


def _http_error(exc: MusicError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


@router.get("/platforms", response_model=MusicPlatformsResponse)
async def list_platforms():
    """支持的音乐平台与能力边界。"""
    return {"platforms": music_manager.platforms()}


@router.get("/status", response_model=MusicStatusResponse)
async def login_status():
    """各平台登录态，来自整理浏览器 profile 里的 cookie。"""
    return await music_manager.login_status()


@router.post("/login")
async def open_login(request: MusicLoginRequest):
    """在承载登录态的浏览器里打开平台登录页，扫码后 cookie 自动落盘。"""
    try:
        return await music_manager.login(request.platform)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.get("/search", response_model=MusicSearchResponse)
async def search_music(
    platform: str,
    q: str,
    page: int = 1,
    limit: int = 30,
    platforms: str = "",
):
    """单平台关键词搜索；带 ``platforms=qq,netease,soda`` 时走多源聚合。

    聚合时单源超时 / 异常只记进 ``sources[]``，整批不会 502。
    """
    try:
        if platforms.strip():
            ids = [item.strip() for item in platforms.split(",") if item.strip()]
            return await music_manager.search_multi(ids, q, page, limit)
        return await music_manager.search(platform, q, page, limit)
    except MusicError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "搜索失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.get("/switch-source")
async def switch_source(
    platform: str,
    name: str,
    artist: str = "",
    duration: int = 0,
    target: str = "",
):
    """在其它平台（或指定 target）找同曲候选，供结果行内「换源」展开。"""
    try:
        return await music_manager.switch_source(platform, name, artist, duration, target)
    except MusicError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "换源失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/resolve", response_model=MusicResolveResponse)
async def resolve_link(request: MusicResolveRequest):
    """把粘贴的歌曲/歌单/专辑/榜单链接解析成曲目列表。"""
    try:
        return await music_manager.resolve(request.platform, request.url)
    except MusicError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail={"message": "链接解析失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/jobs", response_model=MusicEnqueueResponse)
async def enqueue_jobs(request: MusicEnqueueRequest):
    """把选中的曲目排进下载队列（按平台 + 曲目去重）。"""
    try:
        return await music_manager.enqueue(request.platform, request.quality, request.tracks)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.get("/jobs", response_model=MusicJobsResponse)
async def list_jobs():
    """下载队列与进度。"""
    return music_manager.list_jobs()


@router.get("/library", response_model=MusicLibraryResponse)
async def music_library():
    """已下载的音乐，同时给出按歌手与按平台两种分组。"""
    return music_manager.library()


@router.post("/library/delete", response_model=MusicLibraryDeleteResponse)
async def delete_library_tracks(request: MusicLibraryDeleteRequest):
    """删除曲库成品：音频与歌词/封面/元数据一起删，并自动移出本地歌单。"""
    try:
        result = music_manager.delete_tracks(request.paths)
    except MusicError as exc:
        raise _http_error(exc) from exc
    if result.get("deleted"):
        try:
            from .companion import notify_vault_changed

            notify_vault_changed([f"music:{path}" for path in request.paths])
        except Exception:
            pass
    return result


@router.post("/library/embed", response_model=MusicLibraryBatchResponse)
async def batch_embed_library_tracks(request: MusicLibraryBatchRequest):
    """对已下载曲库文件手动补嵌元数据（歌名/歌手/专辑/歌词/封面）。"""
    try:
        return music_manager.batch_embed_metadata(request.paths)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.post("/library/transcode", response_model=MusicTranscodeResponse)
async def transcode_library_tracks(request: MusicTranscodeRequest):
    """将曲库音轨转码为 MP3 或 M4A 并加入索引。"""
    try:
        return music_manager.transcode_tracks(
            request.paths,
            target_format=request.target_format,
            bitrate=request.bitrate,
        )
    except MusicError as exc:
        raise _http_error(exc) from exc


# ---------------------------------------------------------------- 榜单 / 分类歌单入口（M2-a）


@router.get("/toplists", response_model=MusicToplistsResponse)
async def list_toplists(platform: str = "all"):
    """内置榜单入口；点开后由前端拿 ``url`` 走既有 ``/music/resolve``。"""
    return music_manager.toplists(platform)


@router.get(
    "/playlist-categories", response_model=MusicPlaylistCategoriesResponse
)
async def list_playlist_categories(platform: str = "all"):
    """分类标签与当前平台下每个分类的入口数；汽水不挂分类入口。"""
    return music_manager.playlist_categories(platform)


@router.get(
    "/category-playlists", response_model=MusicCategoryPlaylistsResponse
)
async def list_category_playlists(
    platform: str = "all", category: str = "", limit: int = 24
):
    """某个分类下的链接入口；``total`` 是本次返回的条数（无分页）。"""
    return music_manager.category_playlists(platform, category, limit)


# ---------------------------------------------------------------- 本地歌单（M2-b）


@router.get("/settings", response_model=MusicSettingsResponse)
async def get_music_settings():
    """音乐成品设置：页面上开关的实际状态，改完即时生效、不用重启。"""
    return music_settings.get()


@router.patch("/settings", response_model=MusicSettingsResponse)
async def update_music_settings(request: MusicSettingsUpdateRequest):
    """页面开关写入。只传要改的字段，未传的保持原值。"""
    payload = request.model_dump(exclude_none=True)
    return music_settings.update(payload)


@router.get("/collections", response_model=MusicCollectionsResponse)
async def list_collections():
    """本地歌单；曲目被删标 missing，并给本地成品里的同曲换源候选。"""
    try:
        return music_manager.collections()
    except MusicError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001 - 歌单读失败不拖垮采集结果页
        raise HTTPException(
            status_code=502,
            detail={"message": "歌单读取失败", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.post("/collections", response_model=MusicCollectionMutationResponse)
async def create_collection(request: MusicCollectionCreateRequest):
    """新建空歌单；名称由存储层校验，重复建不拦（用户自己命名）。"""
    try:
        return music_manager.collection_create(request.name)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.patch(
    "/collections/{collection_id}", response_model=MusicCollectionMutationResponse
)
async def update_collection(
    collection_id: str, request: MusicCollectionUpdateRequest
):
    """改名 / 加歌 / 移出 / 换源恢复；加入与换源目标必须是曲库里已有的成品。"""
    try:
        return music_manager.collection_update(
            collection_id,
            name=request.name,
            add_paths=request.add_paths,
            remove_paths=request.remove_paths,
            replace=request.replace,
        )
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.delete(
    "/collections/{collection_id}", response_model=MusicCollectionDeleteResponse
)
async def delete_collection(collection_id: str):
    """只删歌单记录，不动音频成品与 sidecar 文件。"""
    try:
        return music_manager.collection_delete(collection_id)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.get("/collections/{collection_id}/export")
async def export_collection(collection_id: str, format: str = "m3u8"):
    """导出本地歌单为 m3u8 播放列表或 zip 压缩包。"""
    try:
        filename, content, media_type = music_manager.export_collection(collection_id, fmt=format)
    except MusicError as exc:
        raise _http_error(exc) from exc
    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/subscriptions", response_model=MusicSubscriptionsResponse)
async def list_subscriptions():
    """列出已订阅追更的线上歌单/榜单。"""
    return music_manager.list_subscriptions()


@router.post("/subscriptions", response_model=MusicSubscription)
async def create_subscription(request: MusicSubscriptionCreateRequest):
    """新增线上歌单/榜单订阅追更。"""
    try:
        return await music_manager.create_subscription(
            platform=request.platform,
            url=request.url,
            title=request.title,
            quality=request.quality,
            known_ids=request.known_ids,
        )
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.delete("/subscriptions/{sub_id}")
async def delete_subscription(sub_id: str):
    """取消歌单订阅。"""
    try:
        return music_manager.delete_subscription(sub_id)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.post("/subscriptions/{sub_id}/sync", response_model=MusicSubscriptionSyncResponse)
async def sync_subscription(sub_id: str):
    """同步歌单新增曲目并自动排入下载队列。"""
    try:
        return await music_manager.sync_subscription(sub_id)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/clear-finished", response_model=MusicClearResponse)
async def clear_finished():
    """清掉已完成、失败与已取消的任务记录，不删已下载文件。"""
    return {"removed": music_manager.clear_finished()}


@router.post("/jobs/retry-failed", response_model=MusicEnqueueResponse)
async def retry_failed_jobs():
    """一键重试队列中所有失败的下载任务。"""
    return music_manager.retry_failed()


@router.post("/jobs/{job_id}/retry", response_model=MusicJob)
async def retry_job(job_id: str):
    """重试单首失败或已取消的下载任务。"""
    try:
        return music_manager.retry_job(job_id)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.post("/jobs/{job_id}/cancel", response_model=MusicJob)
async def cancel_job(job_id: str):
    """取消排队或正在下载的单曲。"""
    try:
        return music_manager.cancel(job_id)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.delete("/jobs/{job_id}")
async def dismiss_job(job_id: str):
    """移除已完成/失败/已取消的任务记录，不删已下载文件。"""
    try:
        return music_manager.dismiss(job_id)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.post("/open-folder")
async def open_folder(request: MusicOpenFolderRequest):
    """打开音乐下载目录，或定位某首成品文件。"""
    try:
        return music_manager.open_folder(request.path)
    except MusicError as exc:
        raise _http_error(exc) from exc


@router.get("/lyrics")
async def lyrics(path: str, download: bool = False, format: str = "lrc"):
    """读取成品旁的歌词；``format=json`` 返回统一文档（逐字 / 译文 / 罗马音）。

    默认分支仍是单参数调用，兼容既有调用者与测试桩；download=1 一律按
    ``.lrc`` 附件返回，与旧行为一致。
    """
    try:
        if format == "json":
            data = music_manager.read_lyrics(path, format="json")
        else:
            data = music_manager.read_lyrics(path)
    except MusicError as exc:
        raise _http_error(exc) from exc
    if not download:
        return data
    filename = quote(str(data["filename"]), safe="")
    return Response(
        content=str(data["content"]).encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/cover")
async def cover_proxy(u: str):
    """封面代理：QQ 图床校验 Referer，浏览器直连会 403。"""
    try:
        content, media_type = await music_manager.cover(u)
    except MusicError as exc:
        raise _http_error(exc) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=604800"},
    )


async def _stream_preview(resolved: dict, request: Request) -> StreamingResponse:
    """把上游音频原样转给浏览器：透传 Range、不落盘。

    浏览器直连平台地址会被防盗链挡下（Referer / UA / 时效签名），所以必须由后端
    代转；Range 必须一起转发，否则进度条拖不动、只剩从头播。
    """
    headers = dict(resolved.get("headers") or {})
    range_header = request.headers.get("range")
    if range_header:
        headers["Range"] = range_header
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(60.0, connect=20.0),
        follow_redirects=True,
        trust_env=False,
    )
    try:
        upstream = await client.send(
            client.build_request("GET", str(resolved.get("url") or ""), headers=headers),
            stream=True,
        )
    except httpx.HTTPError as exc:
        await client.aclose()
        raise MusicError(
            "试听取流失败", detail="请检查网络后重试。", status_code=502
        ) from exc
    if upstream.status_code >= 400:
        status = upstream.status_code
        await upstream.aclose()
        await client.aclose()
        raise MusicError(
            "试听地址已失效",
            detail=f"上游返回 HTTP {status}，再点一次播放会重新解析。",
            status_code=502,
        )
    content_type = str(upstream.headers.get("content-type") or "audio/mpeg").lower()
    if content_type.startswith(("text/", "application/json", "application/xml")):
        # 地址过期时平台回的是错误页，不能当音频喂给播放器
        await upstream.aclose()
        await client.aclose()
        raise MusicError(
            "试听地址已失效",
            detail="上游返回的是错误页而不是音频，再点一次播放会重新解析。",
            status_code=502,
        )
    out_headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    for key in ("content-length", "content-range"):
        value = upstream.headers.get(key)
        if value:
            out_headers[key.title()] = value

    async def body():
        try:
            async for chunk in upstream.aiter_bytes(64 * 1024):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        body(),
        status_code=upstream.status_code,
        media_type=content_type,
        headers=out_headers,
    )


@router.get("/preview")
async def preview_audio(
    request: Request,
    platform: str,
    id: str,
    vip: bool = False,
    duration: int = 0,
    info: bool = False,
):
    """试听：先不下载，直接听。

    ``info=1`` 只回元数据（是不是只有片段、片段多长、什么音质），前端据此在播放前
    如实标注；不带 ``info`` 则流式回音频。两条走同一份解析缓存，所以第二次是瞬时的。
    """
    try:
        resolved = await music_manager.preview(platform, id, vip=vip, duration=duration)
    except MusicError as exc:
        raise _http_error(exc) from exc
    if info:
        return {
            "clip": bool(resolved.get("clip")),
            "seconds": int(resolved.get("seconds") or 0),
            "quality": str(resolved.get("quality") or ""),
            "size": int(resolved.get("size") or 0),
        }
    try:
        return await _stream_preview(resolved, request)
    except MusicError as exc:
        # 直链可能刚好过期，丢掉缓存让下一次点击重新解析
        music_manager.forget_preview(platform, id, vip)
        raise _http_error(exc) from exc
