# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频生成接口：候选片段、本机导入、输出设置、任务执行与成品文件。"""

from __future__ import annotations

import asyncio
import os
import re
import string
import subprocess
import sys
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response

import paths

from ..schemas.video_compose import (
    VideoComposeBgmFromPathRequest,
    VideoComposeBgmUpload,
    VideoComposeClipItem,
    VideoComposeClipListResponse,
    VideoComposeImportRequest,
    VideoComposeImportResponse,
    VideoComposeRevealRequest,
    VideoComposeSeriesResponse,
    VideoComposeSettings,
    VideoComposeSettingsUpdate,
    VideoComposeStartRequest,
    VideoComposeTask,
    VideoComposeTasksResponse,
    VideoComposeWatermarkFontList,
    VideoComposeWatermarkFontUpload,
    VideoComposeWatermarkImage,
)
from ..services.video_compose import CLIP_PAGE_SIZE, VideoComposeError, video_compose_manager

router = APIRouter(prefix="/video-compose", tags=["video-compose"])


def _http_error(exc: VideoComposeError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"message": exc.message, "detail": exc.detail},
    )


_FOLDER_ENTRY_LIMIT = 500
_LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost", "testclient")


def _require_local(request: Request) -> None:
    """文件夹浏览只对本机开放：局域网访问不应能枚举服务器磁盘。"""
    host = (request.client.host if request.client else "") or ""
    if host not in _LOOPBACK_HOSTS:
        raise HTTPException(status_code=403, detail="文件夹浏览只允许在本机使用")


def _resolve_folder(raw: str) -> Path:
    text = str(raw or "").strip()
    if not text:
        candidate = paths.DATA_HOME if paths.DATA_HOME.is_dir() else Path.home()
    else:
        candidate = Path(text).expanduser()
        # Windows 上裸盘符 "C:" 是相对路径，补上分隔符才是根目录
        if os.name == "nt" and re.fullmatch(r"[A-Za-z]:", text):
            candidate = Path(text + "\\")
    try:
        target = candidate.resolve()
    except (OSError, ValueError) as exc:
        raise VideoComposeError("文件夹路径不合法", str(exc)) from exc
    if not target.is_dir():
        raise VideoComposeError("文件夹不存在或不可访问", status_code=404)
    return target


def _folder_segments(path: Path) -> list[dict]:
    parts = path.parts
    if not parts:
        return []
    segments = [
        {"name": parts[0].rstrip("\\/") or parts[0], "path": str(Path(parts[0]))}
    ]
    current = Path(parts[0])
    for part in parts[1:]:
        current = current / part
        segments.append({"name": part, "path": str(current)})
    return segments


def _subfolders(path: Path) -> tuple[list[dict], bool]:
    entries: list[dict] = []
    try:
        with os.scandir(path) as iterator:
            for entry in iterator:
                if entry.name.startswith("."):
                    continue
                try:
                    if not entry.is_dir():
                        continue
                except OSError:
                    continue
                entries.append({"name": entry.name, "path": entry.path})
    except PermissionError as exc:
        raise VideoComposeError("没有权限读取这个文件夹", status_code=403) from exc
    except OSError as exc:
        raise VideoComposeError("读取文件夹失败", str(exc)) from exc
    entries.sort(key=lambda item: item["name"].casefold())
    if len(entries) > _FOLDER_ENTRY_LIMIT:
        return entries[:_FOLDER_ENTRY_LIMIT], True
    return entries, False


def _folder_places() -> list[dict]:
    home = Path.home()
    candidates = [
        ("home", home),
        ("desktop", home / "Desktop"),
        ("downloads", home / "Downloads"),
        ("data", paths.DATA_HOME),
    ]
    places: list[dict] = []
    seen: set[str] = set()
    for key, path in candidates:
        try:
            resolved = path.resolve()
        except (OSError, ValueError):
            continue
        if not resolved.is_dir() or str(resolved) in seen:
            continue
        seen.add(str(resolved))
        places.append({"key": key, "path": str(resolved)})
    return places


def _folder_roots() -> list[dict]:
    if os.name != "nt":
        return [{"name": "/", "path": "/"}]
    roots: list[dict] = []
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:\\")
        if root.is_dir():
            roots.append({"name": f"{letter}:", "path": str(root)})
    return roots


def _browse_folders(raw: str) -> dict:
    target = _resolve_folder(raw)
    entries, truncated = _subfolders(target)
    parent = target.parent
    return {
        "current": str(target),
        "parent": "" if parent == target else str(parent),
        "segments": _folder_segments(target),
        "entries": entries,
        "places": _folder_places(),
        "roots": _folder_roots(),
        "truncated": truncated,
    }


@router.get("/folders")
async def list_folders(request: Request, path: str = Query("", max_length=4096)):
    """应用内文件夹浏览器：只读列出子文件夹，替代系统模态选择框。"""
    import asyncio

    _require_local(request)
    try:
        return await asyncio.to_thread(_browse_folders, path)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/clips", response_model=VideoComposeClipListResponse)
async def list_clips(
    source: str = Query("all", pattern="^(all|video|social|web|local|compose|other)$"),
    q: Optional[str] = Query(None, max_length=200),
    limit: int = Query(CLIP_PAGE_SIZE, ge=0, le=2000),
    offset: int = Query(0, ge=0),
    series: Optional[str] = Query(None, max_length=200),
    season: Optional[int] = Query(None, ge=0, le=999),
):
    """可选片段：素材库里已落盘的视频 + 从本机文件夹导入的文件。

    默认分页（``limit=CLIP_PAGE_SIZE``），只探测本次返回的这一页；``limit=0``
    表示不分页，给脚本与旧调用留的口子。带 ``series`` 时按剧/季过滤，整季
    拉取用 ``limit=2000`` 一次取满。
    """
    import asyncio

    try:
        return await asyncio.to_thread(
            video_compose_manager.list_clips,
            source,
            q or "",
            limit,
            offset,
            series or "",
            season,
        )
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/clip-series", response_model=VideoComposeSeriesResponse)
async def list_clip_series():
    """按剧分组的目录：剧 → 季 → 集数，供合成台左侧分组视图用。"""
    import asyncio

    try:
        return await asyncio.to_thread(video_compose_manager.list_series)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.post("/watermark-images", response_model=VideoComposeWatermarkImage)
async def upload_watermark_image(request: Request):
    """上传图片水印：原样提交图片字节，服务端归一化成 PNG 后按 id 引用。

    仓库里没有 multipart 依赖，前端直接 ``POST`` 图片二进制，``Content-Type``
    只作提示，最终以服务端解码结果为准。
    """
    import asyncio

    try:
        data = await request.body()
        return await asyncio.to_thread(
            video_compose_manager.save_watermark_image, data
        )
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/watermark-images/{image_id}")
async def watermark_image(image_id: str):
    try:
        path = video_compose_manager.watermark_image_file(image_id)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc
    return FileResponse(
        str(path), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.get("/watermark-fonts", response_model=VideoComposeWatermarkFontList)
async def list_watermark_fonts():
    """水印可选字体：内置 hei/song/kai、系统行楷/隶书、导入字体。"""
    import asyncio

    return await asyncio.to_thread(video_compose_manager.list_watermark_fonts)


@router.post("/watermark-fonts", response_model=VideoComposeWatermarkFontUpload)
async def upload_watermark_font(request: Request, name: str = Query("", max_length=80)):
    """导入字体：原样提交字体字节 + ``name`` 查询参数作显示名。"""
    import asyncio

    try:
        data = await request.body()
        return await asyncio.to_thread(
            video_compose_manager.save_watermark_font, data, name
        )
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/watermark-fonts/{font_id}/file")
async def watermark_font_file(font_id: str):
    """按 id 取回导入的字体文件，前端用同一份做 FontFace 预览。"""
    try:
        path = video_compose_manager.watermark_font_file(font_id)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc
    media = {
        ".ttf": "font/ttf",
        ".otf": "font/otf",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
    }.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(
        str(path), media_type=media, headers={"Cache-Control": "private, max-age=86400"}
    )


@router.post("/bgm-audio", response_model=VideoComposeBgmUpload)
async def upload_bgm_audio(
    request: Request,
    name: str = Query(default="bgm", max_length=120),
):
    """上传全局背景音乐音频，返回可供合成计划引用的 audio_id。"""
    data = await request.body()
    try:
        return video_compose_manager.save_bgm_audio(data, name)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.post("/bgm-from-path", response_model=VideoComposeBgmUpload)
async def bgm_from_path(payload: VideoComposeBgmFromPathRequest):
    """直接从本机数据目录（如音乐库）导入音频作为背景音乐。"""
    raw = str(payload.path or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail={"message": "音频路径为空", "detail": ""})
    roots = [Path(paths.DATA_HOME).resolve(), Path(paths.DATA_DIR).resolve()]
    candidate = Path(raw)
    target = (candidate if candidate.is_absolute() else roots[0] / candidate).resolve()
    if not any(root in target.parents or target == root for root in roots):
        raise HTTPException(status_code=400, detail={"message": "音频路径越界", "detail": raw})
    if not target.is_file():
        raise HTTPException(status_code=404, detail={"message": "音频文件不存在", "detail": raw})
    size = target.stat().st_size
    if size <= 0 or size > 64 * 1024 * 1024:
        raise HTTPException(status_code=400, detail={"message": "音频文件大小超出限制（上限 64MB）", "detail": raw})
    data = await asyncio.to_thread(target.read_bytes)
    try:
        return video_compose_manager.save_bgm_audio(data, payload.name or target.name)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.post("/clip-images", response_model=VideoComposeClipItem)
async def upload_clip_image(
    request: Request,
    name: str = Query(default="image", max_length=120),
):
    """上传静态图片作为视频片段（片头/片尾/插图），返回 ClipItem。"""
    data = await request.body()
    try:
        return video_compose_manager.save_clip_image(data, name)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/clip-images/{image_id}")
async def get_clip_image(image_id: str):
    try:
        path = video_compose_manager.clip_image_file(image_id)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc
    return FileResponse(
        str(path),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/clip-file")
async def clip_file(
    request: Request,
    kind: str = Query(..., pattern="^(material|import)$"),
    ref: str = Query(..., min_length=1, max_length=1024),
):
    """片段本身的视频流，供合成台预览本机导入的文件。"""
    try:
        path = video_compose_manager.clip_source(kind, ref)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc
    return _range_file(request, path)


def _range_file(request: Request, path: Path, media_type: str = "video/mp4") -> Response:
    """带 Range 支持的文件响应。

    Starlette 0.37 的 FileResponse 不处理 Range，浏览器拿到的视频 ``seekable``
    只有 ``[0,0]``：预览无法拖动进度，也定位不到裁切起点。这里自己按单段
    ``bytes=start-end`` 返回 206，视频才能边播边拖。
    """
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise HTTPException(status_code=404, detail="文件不存在") from exc
    header = request.headers.get("range", "").strip()
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    if header.lower().startswith("bytes=") and size > 0:
        # 多段 Range 只服务第一段：视频播放器按单段顺序请求，够用且实现简单
        spec = header[6:].split(",", 1)[0].strip()
        start_text, _, end_text = spec.partition("-")
        try:
            start = int(start_text) if start_text else 0
            end = int(end_text) if end_text else size - 1
        except ValueError:
            start, end = -1, -1
        if 0 <= start < size and start <= end:
            end = min(end, size - 1)
            with path.open("rb") as handle:
                handle.seek(start)
                body = handle.read(end - start + 1)
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            headers["Content-Length"] = str(len(body))
            return Response(
                content=body, status_code=206, media_type=media_type, headers=headers
            )
    return FileResponse(str(path), media_type=media_type, headers=headers)


@router.get("/clip-thumb")
async def clip_thumb(
    kind: str = Query(..., pattern="^(material|import)$"),
    ref: str = Query(..., min_length=1, max_length=1024),
):
    """片段封面：没有现成封面的素材与导入文件在这里抽一帧。"""
    import asyncio

    try:
        source = video_compose_manager.clip_source(kind, ref)
        target = await asyncio.to_thread(
            video_compose_manager.ensure_thumb, f"clip_{kind}_{ref}", source
        )
    except VideoComposeError as exc:
        raise _http_error(exc) from exc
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


@router.post("/imports/scan", response_model=VideoComposeImportResponse)
async def scan_imports(payload: VideoComposeImportRequest):
    """扫描本机文件夹（只看这一层），返回其中可加入合成的视频。"""
    import asyncio

    try:
        return await asyncio.to_thread(video_compose_manager.scan_folder, payload.dir)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/settings", response_model=VideoComposeSettings)
async def get_settings():
    return video_compose_manager.get_settings()


@router.put("/settings", response_model=VideoComposeSettings)
async def update_settings(payload: VideoComposeSettingsUpdate):
    try:
        return video_compose_manager.save_settings(payload.output_dir)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.post("/reveal")
async def reveal(payload: VideoComposeRevealRequest):
    """在文件管理器里定位成品文件，或直接打开输出目录。"""
    target: Path
    select = False
    if payload.task_id:
        try:
            target = video_compose_manager.output_file(payload.task_id)
        except VideoComposeError as exc:
            raise _http_error(exc) from exc
        select = True
    else:
        raw = str(payload.dir or "").strip()
        if not raw:
            raw = video_compose_manager.get_settings().output_dir
        target = Path(raw).expanduser()
        if not target.is_dir():
            raise HTTPException(status_code=404, detail="输出目录不存在")
    try:
        if sys.platform == "win32":
            if select and target.is_file():
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                os.startfile(str(target if target.is_dir() else target.parent))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            if select and target.is_file():
                subprocess.Popen(["open", "-R", str(target)])
            else:
                subprocess.Popen(["open", str(target if target.is_dir() else target.parent)])
        else:
            subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"无法打开目录：{exc}") from exc
    return {"status": "ok", "path": str(target)}


@router.get("/tasks", response_model=VideoComposeTasksResponse)
async def list_tasks():
    return video_compose_manager.list_tasks()


@router.post("/tasks", response_model=VideoComposeTask)
async def start_task(payload: VideoComposeStartRequest):
    try:
        return video_compose_manager.start(
            clips=payload.clips,
            filename=payload.filename,
            mode=payload.mode,
            resolution=payload.resolution,
            fps=payload.fps,
            normalize_audio=payload.normalize_audio,
            layout=payload.layout,
            group_align=payload.group_align,
            audio_mix=payload.audio_mix,
            fit=payload.fit,
            cell_order=payload.cell_order,
            output_dir=payload.output_dir,
            groups=[group.model_dump() for group in payload.groups] if payload.groups else None,
            watermark=payload.watermark.model_dump() if payload.watermark else None,
            bgm=payload.bgm.model_dump() if payload.bgm else None,
            transition=payload.transition,
            transition_duration=payload.transition_duration,
            quality=payload.quality,
        )
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks/{task_id}", response_model=VideoComposeTask)
async def get_task(task_id: str):
    try:
        return video_compose_manager.get_task(task_id)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.post("/tasks/{task_id}/cancel", response_model=VideoComposeTask)
async def cancel_task(task_id: str):
    try:
        return await video_compose_manager.cancel(task_id)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str):
    """删除合成记录与成品文件（素材库里的同名成品会一起消失）。"""
    try:
        return video_compose_manager.delete(task_id)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc


@router.get("/tasks/{task_id}/file")
async def task_file(request: Request, task_id: str):
    try:
        path = video_compose_manager.output_file(task_id)
    except VideoComposeError as exc:
        raise _http_error(exc) from exc
    return _range_file(request, path)


@router.get("/tasks/{task_id}/thumb")
async def task_thumb(task_id: str):
    import asyncio

    try:
        path = video_compose_manager.output_file(task_id)
        target = await asyncio.to_thread(
            video_compose_manager.ensure_thumb, f"task_{task_id}", path
        )
    except VideoComposeError as exc:
        raise _http_error(exc) from exc
    return FileResponse(
        str(target), media_type="image/jpeg", headers={"Cache-Control": "no-cache"}
    )
