# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import json
import threading
import time

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from paths import RUNTIME_DIR

from ..schemas import (
    CrawlerStartRequest,
    CrawlerStatusResponse,
    CrawlerTypeEnum,
    CreatorAliasCreate,
    CreatorPostsRequest,
    CreatorPostsResponse,
    CreatorResolveRequest,
    CreatorResolveResponse,
    LoginTypeEnum,
    PlatformEnum,
)
from ..services import (
    cover_cache,
    crawler_manager,
    creator_favorites,
    creator_resolver,
    platform_auth,
    run_history,
    run_titles,
)
from ..services.cdp_browser_detector import check_chrome_available_for_platform
from ..services.douyin_resolver import (
    ResolverUnavailable,
    fetch_douyin_creator_posts,
    resolver_status_code,
)
from tools.creator_resolution_cache import remember as remember_creator

router = APIRouter(prefix="/crawler", tags=["crawler"])

# 任务列表每 2 秒轮询一次，而 _collect_groups() 的第一步是先给整个数据目录做一遍
# stat 指纹（冷启动时几百毫秒）。这里给「已落盘作品的索引」加个短 TTL 缓存，免得
# 每次轮询都白扫一遍；采集 / 下载刚写完的文件最多 5 秒后出现，与 companion.py 里
# _cached_local_media_index 是同一个口径。
_RUN_NOTES_TTL_SECONDS = 5.0
_run_notes_lock = threading.Lock()
_run_notes_cache: tuple[float, dict, dict] = (0.0, {}, {})


def _run_notes_index() -> tuple[dict, dict]:
    """按 run_id 与作品 ID 索引已落盘的作品，供任务列表关联素材。"""
    global _run_notes_cache

    cached_at, by_run, by_id = _run_notes_cache
    if cached_at and time.time() - cached_at < _RUN_NOTES_TTL_SECONDS:
        return by_run, by_id

    with _run_notes_lock:
        cached_at, by_run, by_id = _run_notes_cache
        if cached_at and time.time() - cached_at < _RUN_NOTES_TTL_SECONDS:
            return by_run, by_id

        from . import data as data_router_module

        collected, _ = data_router_module._collect_groups()
        index_by_run: dict = {}
        index_by_id: dict = {}
        for note in (collected.get("note") or {}).values():
            rid = str(note.get("run_id") or "")
            if rid:
                index_by_run.setdefault(rid, []).append(note)
            nid = str(note.get("id") or "")
            if nid:
                index_by_id[nid] = note
        _run_notes_cache = (time.time(), index_by_run, index_by_id)
        return index_by_run, index_by_id


def _ensure_account(platform: str, account_id: str) -> None:
    """指定的账号已被删除时，直接给 400，而不是让子进程启动后报 500。"""
    if account_id and platform_auth.get_record(platform, account_id) is None:
        raise HTTPException(status_code=400, detail="指定的账号不存在或已被删除")


@router.post("/start")
async def start_crawler(request: CrawlerStartRequest):
    """Start crawler task (checks Chrome availability and local runtime settings)"""
    plat_code = (
        request.platform.value
        if hasattr(request.platform, "value")
        else str(request.platform or "")
    )
    _ensure_account(plat_code, request.account_id)
    browser_check = check_chrome_available_for_platform(plat_code)
    if not browser_check.get("available", True):
        raise HTTPException(
            status_code=428,
            detail=browser_check,
        )

    success = await crawler_manager.start(request)
    if not success:
        # Handle concurrent/duplicate requests: if this platform's crawl is
        # already running, return 400 instead of 500
        if crawler_manager.is_running(plat_code):
            raise HTTPException(status_code=400, detail="Crawler is already running")
        raise HTTPException(status_code=500, detail="Failed to start crawler")

    return {"status": "ok", "message": "Crawler started successfully"}


@router.post("/enqueue")
async def enqueue_crawler(request: CrawlerStartRequest):
    """FIFO Queue crawler task (Section 4.1 of Cross-End Architecture Spec)"""
    plat_code = (
        request.platform.value
        if hasattr(request.platform, "value")
        else str(request.platform or "")
    )
    _ensure_account(plat_code, request.account_id)
    browser_check = check_chrome_available_for_platform(plat_code)
    if not browser_check.get("available", True):
        raise HTTPException(
            status_code=428,
            detail=browser_check,
        )

    result = await crawler_manager.enqueue(request)
    return {
        "status": "ok",
        "dispatch_state": result["status"],
        "queued": result["queued"],
        "queue_size": result["queue_size"],
        "message": "已加入本地整理 FIFO 队列等待执行" if result["queued"] else "已立即启动本地整理任务",
    }


class HomefeedCollectRequest(BaseModel):
    platform: PlatformEnum = PlatformEnum.DOUYIN
    run_id: str = ""
    aweme_ids: list[str] = Field(default_factory=list, max_length=500)


_HOMEFEED_PREVIEW_KEEP = 10


def _preview_file_path(platform: str, run_id: str, kind: str = "homefeed"):
    return RUNTIME_DIR / f"{kind}_preview_{platform}_{run_id}.json"


def _latest_preview_file(platform: str, kind: str = "homefeed"):
    files = [
        path
        for path in RUNTIME_DIR.glob(f"{kind}_preview_{platform}_*.json")
        if path.is_file()
    ]
    if not files:
        return None
    return max(files, key=lambda path: path.stat().st_mtime)


def _preview_file_run_id(path) -> str:
    parts = path.stem.split("_", 3)
    return parts[3] if len(parts) == 4 else ""


def _resolve_preview_file(platform: str, run_id: str, kind: str = "homefeed"):
    """按 run_id 取候选文件；run_id 为空时取最新一份。"""
    run_id = str(run_id or "").strip()
    if run_id:
        path = _preview_file_path(platform, run_id, kind)
        return path if path.is_file() else None
    return _latest_preview_file(platform, kind)


def _read_preview_payload(path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _prune_preview_files(
    platform: str, keep: int = _HOMEFEED_PREVIEW_KEEP, kind: str = "homefeed"
) -> None:
    files = [
        path
        for path in RUNTIME_DIR.glob(f"{kind}_preview_{platform}_*.json")
        if path.is_file()
    ]
    if len(files) <= keep:
        return
    for path in sorted(files, key=lambda item: item.stat().st_mtime)[:-keep]:
        try:
            path.unlink()
        except OSError:
            pass


def _find_run(run_id: str) -> dict:
    run_id = str(run_id or "").strip()
    if not run_id:
        return {}
    return run_history.find_run(run_id) or {}


def _latest_preview_run(platform: str, kind: str = "homefeed") -> dict:
    crawler_type = "search" if kind == "search" else "homefeed"
    for run in run_history.load_runs():
        settings = run.get("settings") if isinstance(run.get("settings"), dict) else {}
        if (
            run.get("platform") == platform
            and run.get("crawler_type") == crawler_type
            and settings.get("preview")
        ):
            return run
    return {}


@router.get("/homefeed/preview")
async def get_homefeed_preview(
    platform: str = Query(default="dy"), run_id: str = Query(default="")
):
    """首页推荐流预览结果：候选列表 + 是否已入库，供前端勾选后采集。"""
    if platform != "dy":
        raise HTTPException(status_code=400, detail="首页推荐流预览目前仅支持抖音")

    _prune_preview_files(platform)
    run = _find_run(run_id)
    path = _resolve_preview_file(platform, run_id)
    if not run and path is not None:
        run = _find_run(_preview_file_run_id(path))
    payload = _read_preview_payload(path) if path is not None else {}
    candidates = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []

    _, notes_by_id = _run_notes_index()
    collected_ids = set(notes_by_id.keys())
    rows = []
    collected_count = 0
    for item in candidates:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        aweme_id = str(row.get("aweme_id") or "").strip()
        raw_cover = str(row.get("cover") or "").strip()
        if aweme_id and raw_cover.startswith(("http://", "https://")):
            row["cover"] = cover_cache.cache_url(platform, aweme_id, raw_cover)
        row["collected"] = bool(aweme_id and aweme_id in collected_ids)
        if row["collected"]:
            collected_count += 1
        rows.append(row)

    resolved_run_id = str(run.get("run_id") or (path and _preview_file_run_id(path)) or "")
    live = _live_states(crawler_manager.get_status()).get(resolved_run_id) if resolved_run_id else None
    targets = {}
    skipped = 0
    fetched = len(rows)
    if live:
        live_progress = live.get("progress") or {}
        targets = live_progress.get("targets") if isinstance(live_progress.get("targets"), dict) else {}
        skipped = int(live_progress.get("skipped") or 0)
        fetched = int(targets.get("discovered_contents") or len(rows))
    else:
        run_targets = run.get("targets") if isinstance(run.get("targets"), dict) else {}
        targets = run_targets
        skipped = int(run.get("skipped") or 0)

    return {
        "status": "ok",
        "platform": platform,
        "run_id": resolved_run_id,
        "fetched_at": payload.get("fetched_at"),
        "running": bool(live),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "candidates": rows,
        "totals": {
            "fetched": len(rows),
            "collected": collected_count,
            "skipped": skipped,
        },
        "progress": {
            "fetched": fetched,
            "target": int(targets.get("max_contents") or 0),
            "skipped": skipped,
        },
    }


@router.post("/homefeed/collect")
async def collect_homefeed_picks(request: "HomefeedCollectRequest"):
    """用预览候选里勾选的作品启动一次 detail 采集（重新拉详情，拿到当次有效的媒体地址）。"""
    if request.platform != PlatformEnum.DOUYIN:
        raise HTTPException(status_code=400, detail="首页推荐流采集目前仅支持抖音")
    platform = request.platform.value

    path = _resolve_preview_file(platform, request.run_id)
    payload = _read_preview_payload(path) if path is not None else {}
    candidates = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
    if not candidates:
        raise HTTPException(status_code=400, detail="预览结果不存在或已过期，请先重新拉取推荐")

    valid_ids = {
        str(item.get("aweme_id") or "").strip()
        for item in candidates
        if isinstance(item, dict)
    }
    picked: list[str] = []
    for raw in request.aweme_ids:
        aweme_id = str(raw or "").strip()
        if aweme_id and aweme_id in valid_ids and aweme_id not in picked:
            picked.append(aweme_id)
    if not picked:
        raise HTTPException(status_code=400, detail="没有勾选任何有效的作品")

    if crawler_manager.is_running(platform):
        raise HTTPException(status_code=409, detail="抖音整理正在运行，请先停止任务再采集")

    preview_run = _find_run(str(request.run_id or "")) or _latest_preview_run(platform) or {}
    settings = preview_run.get("settings") if isinstance(preview_run.get("settings"), dict) else {}
    try:
        login_type = LoginTypeEnum(str(settings.get("login_type") or LoginTypeEnum.QRCODE.value))
    except ValueError:
        login_type = LoginTypeEnum.QRCODE

    config = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.DETAIL,
        login_type=login_type,
        specified_ids=",".join(picked),
        # settings.account_id 是预览请求原始值（''=自动轮换）
        account_id=str(settings.get("account_id") or ""),
        headless="auto",
        enable_media=bool(settings.get("enable_media", True)),
        enable_comments=True,
        enable_sub_comments=bool(settings.get("enable_sub_comments", False)),
        max_notes_count=len(picked),
    )
    _ensure_account(platform, config.account_id)
    browser_check = check_chrome_available_for_platform(platform)
    if not browser_check.get("available", True):
        raise HTTPException(status_code=428, detail=browser_check)

    if not await crawler_manager.start(config):
        raise HTTPException(status_code=409, detail="抖音整理正在运行，请先停止任务再采集")

    status = crawler_manager.get_status()
    plat_status = (status.get("platforms") or {}).get(platform) or {}
    progress = plat_status.get("progress") or status.get("progress") or {}
    return {
        "status": "ok",
        "run_id": progress.get("run_id"),
        "count": len(picked),
        "preview_run_id": preview_run.get("run_id") or str(request.run_id or ""),
    }


_PREVIEW_MEDIA_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@router.get("/search/media")
async def stream_search_preview_media(
    request: Request,
    platform: str = Query(default="dy"),
    run_id: str = Query(default=""),
    aweme_id: str = Query(default=""),
):
    """预览试看代理：带抖音 Referer 转发播放地址，支持 Range 拖动进度。

    播放地址是搜索时拿到的临时签名 URL，浏览器直接请求容易被防盗链拦；
    这里由本地服务代取，前端只看到同源地址。
    """
    if platform != "dy":
        raise HTTPException(status_code=400, detail="预览播放目前仅支持抖音")
    aweme_id = str(aweme_id or "").strip()
    if not aweme_id:
        raise HTTPException(status_code=400, detail="缺少作品 id")

    path = _resolve_preview_file(platform, run_id, kind="search")
    payload = _read_preview_payload(path) if path is not None else {}
    candidates = (
        payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
    )
    candidate = next(
        (
            item
            for item in candidates
            if isinstance(item, dict) and str(item.get("aweme_id") or "") == aweme_id
        ),
        None,
    )
    if not candidate:
        raise HTTPException(status_code=404, detail="预览候选不存在或已过期，请重新搜索")
    play_url = str(candidate.get("play_url") or "").strip()
    if not play_url:
        raise HTTPException(status_code=404, detail="这条作品没有可试看的视频地址")

    headers = {
        "User-Agent": _PREVIEW_MEDIA_UA,
        "Referer": "https://www.douyin.com/",
        "Accept": "*/*",
    }
    range_header = request.headers.get("range")
    if range_header:
        headers["Range"] = range_header

    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None), follow_redirects=True)
    try:
        upstream = await client.send(client.build_request("GET", play_url, headers=headers), stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"试看请求失败：{exc}") from exc
    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(
            status_code=502,
            detail=f"试看地址不可用（HTTP {upstream.status_code}），可直接在抖音打开",
        )

    passthrough = {}
    for key in ("content-type", "content-length", "content-range", "accept-ranges"):
        value = upstream.headers.get(key)
        if value:
            passthrough[key] = value

    async def body():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(body(), status_code=upstream.status_code, headers=passthrough)


class SearchPreviewCollectRequest(BaseModel):
    platform: PlatformEnum = PlatformEnum.DOUYIN
    run_id: str = ""
    aweme_ids: list[str] = Field(default_factory=list, max_length=500)
    enable_media: bool = True
    enable_comments: bool = True
    enable_sub_comments: bool = False


@router.get("/search/preview")
async def get_search_preview(
    platform: str = Query(default="dy"), run_id: str = Query(default="")
):
    """关键词搜索预览：候选卡片 + 是否已入库，供用户勾选后定向采集。"""
    if platform != "dy":
        raise HTTPException(status_code=400, detail="关键词搜索预览目前仅支持抖音")

    _prune_preview_files(platform, kind="search")
    run = _find_run(run_id)
    path = _resolve_preview_file(platform, run_id, kind="search")
    if not run and path is not None:
        run = _find_run(_preview_file_run_id(path))
    payload = _read_preview_payload(path) if path is not None else {}
    candidates = (
        payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
    )

    _, notes_by_id = _run_notes_index()
    collected_ids = set(notes_by_id.keys())
    rows = []
    collected_count = 0
    for item in candidates:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        aweme_id = str(row.get("aweme_id") or "").strip()
        raw_cover = str(row.get("cover") or "").strip()
        if aweme_id and raw_cover.startswith(("http://", "https://")):
            row["cover"] = cover_cache.cache_url(platform, aweme_id, raw_cover)
        row["collected"] = bool(aweme_id and aweme_id in collected_ids)
        if row["collected"]:
            collected_count += 1
        rows.append(row)

    resolved_run_id = str(
        run.get("run_id") or (path and _preview_file_run_id(path)) or ""
    )
    live = (
        _live_states(crawler_manager.get_status()).get(resolved_run_id)
        if resolved_run_id
        else None
    )
    targets = {}
    skipped = 0
    fetched = len(rows)
    if live:
        live_progress = live.get("progress") or {}
        targets = (
            live_progress.get("targets")
            if isinstance(live_progress.get("targets"), dict)
            else {}
        )
        skipped = int(live_progress.get("skipped") or 0)
        fetched = int(targets.get("discovered_contents") or len(rows))
    else:
        run_targets = run.get("targets") if isinstance(run.get("targets"), dict) else {}
        targets = run_targets
        skipped = int(run.get("skipped") or 0)

    queries = run.get("queries") if isinstance(run.get("queries"), list) else []
    return {
        "status": "ok",
        "platform": platform,
        "run_id": resolved_run_id,
        "fetched_at": payload.get("fetched_at"),
        "running": bool(live),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "keywords": [str(item) for item in queries if str(item).strip()],
        "candidates": rows,
        "totals": {
            "fetched": len(rows),
            "collected": collected_count,
            "skipped": skipped,
        },
        "progress": {
            "fetched": fetched,
            "target": int(targets.get("max_contents") or 0),
            "skipped": skipped,
        },
    }


@router.post("/search/collect")
async def collect_search_picks(request: "SearchPreviewCollectRequest"):
    """用关键词预览里勾选的作品启动 detail 采集（重新拉详情拿当次有效媒体地址）。"""
    if request.platform != PlatformEnum.DOUYIN:
        raise HTTPException(status_code=400, detail="关键词搜索预览目前仅支持抖音")
    platform = request.platform.value

    path = _resolve_preview_file(platform, request.run_id, kind="search")
    payload = _read_preview_payload(path) if path is not None else {}
    candidates = (
        payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
    )
    if not candidates:
        raise HTTPException(
            status_code=400, detail="预览结果不存在或已过期，请先重新搜索"
        )

    valid_ids = {
        str(item.get("aweme_id") or "").strip()
        for item in candidates
        if isinstance(item, dict)
    }
    picked: list[str] = []
    for raw in request.aweme_ids:
        aweme_id = str(raw or "").strip()
        if aweme_id and aweme_id in valid_ids and aweme_id not in picked:
            picked.append(aweme_id)
    if not picked:
        raise HTTPException(status_code=400, detail="没有勾选任何有效的作品")

    if crawler_manager.is_running(platform):
        raise HTTPException(status_code=409, detail="抖音整理正在运行，请先停止任务再采集")

    preview_run = (
        _find_run(str(request.run_id or ""))
        or _latest_preview_run(platform, kind="search")
        or {}
    )
    settings = (
        preview_run.get("settings")
        if isinstance(preview_run.get("settings"), dict)
        else {}
    )
    try:
        login_type = LoginTypeEnum(
            str(settings.get("login_type") or LoginTypeEnum.QRCODE.value)
        )
    except ValueError:
        login_type = LoginTypeEnum.QRCODE

    config = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.DETAIL,
        login_type=login_type,
        specified_ids=",".join(picked),
        account_id=str(settings.get("account_id") or ""),
        headless="auto",
        enable_media=bool(request.enable_media),
        enable_comments=bool(request.enable_comments),
        enable_sub_comments=bool(request.enable_sub_comments),
        max_notes_count=len(picked),
    )
    _ensure_account(platform, config.account_id)
    browser_check = check_chrome_available_for_platform(platform)
    if not browser_check.get("available", True):
        raise HTTPException(status_code=428, detail=browser_check)

    if not await crawler_manager.start(config):
        raise HTTPException(status_code=409, detail="抖音整理正在运行，请先停止任务再采集")

    status = crawler_manager.get_status()
    plat_status = (status.get("platforms") or {}).get(platform) or {}
    progress = plat_status.get("progress") or status.get("progress") or {}
    return {
        "status": "ok",
        "run_id": progress.get("run_id"),
        "count": len(picked),
        "preview_run_id": preview_run.get("run_id") or str(request.run_id or ""),
    }


@router.post("/stop")
async def stop_crawler(platform: str = Query(default="")):
    """Stop crawler task（不带 platform 就停掉所有在跑的平台）"""
    if platform:
        success = await crawler_manager.stop(platform)
    else:
        success = await crawler_manager.stop()
    if not success:
        if not crawler_manager.is_running(platform or None):
            raise HTTPException(status_code=400, detail="No crawler is running")
        raise HTTPException(status_code=500, detail="Failed to stop crawler")

    return {"status": "ok", "message": "Crawler stopped successfully"}


def _live_states(status: dict) -> dict:
    """从聚合状态里取出「在跑任务」的 run_id -> 平台状态映射。

    兼容被测试/旧调用替换的 get_status：没有 platforms 明细时退回顶层字段。
    """
    platforms = status.get("platforms")
    if platforms:
        return {
            str((st.get("progress") or {}).get("run_id") or ""): st
            for st in platforms.values()
            if st.get("status") in ("running", "stopping") and st.get("progress")
        }
    if status.get("status") in ("running", "stopping") and status.get("progress"):
        run_id = str(status["progress"].get("run_id") or "")
        return {run_id: status} if run_id else {}
    return {}


@router.post("/resolve-creators", response_model=CreatorResolveResponse)
async def resolve_creators(request: CreatorResolveRequest):
    """Resolve creator nicknames / handles into creator-id candidates"""
    platform = request.platform.value
    if platform not in creator_resolver.RESOLVE_PLATFORMS:
        raise HTTPException(
            status_code=400, detail="创作者名称解析目前支持抖音、B站与头条"
        )
    # Douyin resolves through a browser profile, which a running crawl already
    # holds; Toutiao opens its own browser too, so two Chromes would fight over
    # the site. Bilibili resolves over plain HTTP and can run alongside.
    # 同平台互斥（profile/登录态独占），跨平台并发不受影响。
    if platform in ("dy", "tt") and crawler_manager.is_running(platform):
        raise HTTPException(
            status_code=409,
            detail="该平台整理正在运行，请先停止任务，或直接粘贴主页链接",
        )
    try:
        results = await creator_resolver.resolve_creators(platform, request.queries)
    except ResolverUnavailable as exc:
        raise HTTPException(status_code=resolver_status_code(exc), detail=str(exc)) from exc
    return {"results": results}


@router.post("/creator-aliases")
async def save_creator_alias(request: CreatorAliasCreate):
    """Pin a nickname / handle to a creator id so later crawls reuse that account"""
    platform = request.platform.value
    if platform not in creator_resolver.RESOLVE_PLATFORMS:
        raise HTTPException(status_code=400, detail="创作者名称映射目前支持抖音、B站与头条")
    creator_id = (request.creator_id or request.sec_uid or "").strip()
    if not creator_id:
        raise HTTPException(status_code=400, detail="缺少 creator_id")
    remember_creator(
        platform,
        request.query,
        creator_id,
        request.nickname or request.query,
        aliases=[request.unique_id, request.short_id],
    )
    return {"status": "ok", "creator_id": creator_id}


@router.post("/creator-posts", response_model=CreatorPostsResponse)
async def list_creator_posts(request: CreatorPostsRequest):
    """List a Douyin creator's latest posts without saving them"""
    if request.platform != PlatformEnum.DOUYIN:
        raise HTTPException(status_code=400, detail="创作者内容列表目前仅支持抖音")
    if crawler_manager.is_running("dy"):
        raise HTTPException(
            status_code=409,
            detail="抖音整理正在运行，请先停止任务再拉取创作者内容",
        )
    try:
        result = await fetch_douyin_creator_posts(
            request.creator_id, request.limit, request.cursor
        )
    except ResolverUnavailable as exc:
        raise HTTPException(status_code=resolver_status_code(exc), detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"读取创作者作品失败：{exc}") from exc

    if result.get("creator_hash"):
        creator_favorites.set_creator_hash(
            request.platform.value, result["creator_id"], result["creator_hash"]
        )
    return result


@router.get("/status", response_model=CrawlerStatusResponse)
async def get_crawler_status():
    """Get crawler status"""
    return crawler_manager.get_status()


class RadarRuleCreateRequest(BaseModel):
    keyword: str = Field(min_length=1, max_length=100)
    platforms: list[str] = Field(min_length=1)
    interval_hours: int = Field(default=6, ge=1, le=168)
    max_notes: int = Field(default=20, ge=1, le=100)
    min_likes: int = Field(default=0, ge=0)
    enable_media: bool = True
    enable_comments: bool = False
    enabled: bool = True


class RadarRuleUpdateRequest(BaseModel):
    keyword: str | None = None
    platforms: list[str] | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=168)
    max_notes: int | None = Field(default=None, ge=1, le=100)
    min_likes: int | None = Field(default=None, ge=0)
    enable_media: bool | None = None
    enable_comments: bool | None = None
    enabled: bool | None = None


class AggregateSearchStartRequest(BaseModel):
    platforms: list[PlatformEnum] = Field(min_length=1, max_length=8)
    keywords: list[str] = Field(min_length=1, max_length=10)
    cap: int = Field(default=30, ge=1, le=100)


class AggregateCollectPick(BaseModel):
    platform: PlatformEnum
    aweme_ids: list[str] = Field(min_length=1)


class AggregateSearchCollectRequest(BaseModel):
    picks: list[AggregateCollectPick] = Field(min_length=1)
    enable_media: bool = True
    enable_comments: bool = True


@router.post("/search-aggregate")
async def start_aggregate_search(request: AggregateSearchStartRequest):
    """跨平台聚合搜索预览：并发向多个平台发起 preview_only 搜索。"""
    kw_text = ",".join(k.strip() for k in request.keywords if k.strip())
    if not kw_text:
        raise HTTPException(status_code=400, detail="请输入至少一个关键词")
    runs: list[dict] = []
    for plat_enum in request.platforms:
        plat = plat_enum.value
        try:
            cfg = CrawlerStartRequest(
                platform=plat_enum,
                crawler_type=CrawlerTypeEnum.SEARCH,
                preview_only=True,
                keywords=kw_text,
                login_type=LoginTypeEnum.COOKIE,
                headless="auto",
                enable_media=False,
                enable_comments=False,
                max_notes_count=request.cap,
            )
            _ensure_account(plat, cfg.account_id)
            if crawler_manager.is_running(plat):
                await crawler_manager.enqueue(cfg)
                runs.append({"platform": plat, "started": True, "queued": True, "error": ""})
            else:
                started = await crawler_manager.start(cfg)
                runs.append({"platform": plat, "started": bool(started), "queued": False, "error": ""})
        except Exception as exc:  # noqa: BLE001
            runs.append({"platform": plat, "started": False, "queued": False, "error": str(exc)[:160]})
    return {"status": "ok", "keywords": request.keywords, "runs": runs}


@router.get("/search-aggregate/preview")
async def get_aggregate_search_preview(platforms: str = Query(default="dy,xhs,bili")):
    """汇总多个平台最新搜索预览结果，按点赞量降序展示。"""
    plat_list = [p.strip().lower() for p in platforms.split(",") if p.strip()]
    _, notes_by_id = _run_notes_index()
    collected_ids = set(notes_by_id.keys())
    live_map = _live_states(crawler_manager.get_status())
    running_platforms: list[str] = []
    merged: list[dict] = []
    platform_stats: list[dict] = []

    for plat in plat_list:
        is_running = crawler_manager.is_running(plat) or any(
            str(v.get("platform") or "") == plat for v in live_map.values()
        )
        if is_running:
            running_platforms.append(plat)
        path = _latest_preview_file(plat, kind="search")
        payload = _read_preview_payload(path) if path is not None else {}
        candidates = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
        run_id = _preview_file_run_id(path) if path is not None else ""
        count = 0
        for item in candidates:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            row["platform"] = plat
            row["run_id"] = run_id
            aweme_id = str(row.get("aweme_id") or "").strip()
            row["collected"] = bool(aweme_id and aweme_id in collected_ids)
            merged.append(row)
            count += 1
        platform_stats.append(
            {
                "platform": plat,
                "run_id": run_id,
                "running": is_running,
                "fetched": count,
                "fetched_at": payload.get("fetched_at"),
            }
        )

    merged.sort(key=lambda r: int(r.get("liked_count") or 0), reverse=True)
    return {
        "platforms": platform_stats,
        "running_platforms": running_platforms,
        "candidates": merged,
    }


@router.post("/search-aggregate/collect")
async def collect_aggregate_search(request: AggregateSearchCollectRequest):
    """把跨平台聚合预览里勾选的作品按平台分别发起 detail 采集。"""
    results: list[dict] = []
    for pick in request.picks:
        plat = pick.platform.value
        ids = [x.strip() for x in pick.aweme_ids if x and x.strip()]
        if not ids:
            continue
        try:
            cfg = CrawlerStartRequest(
                platform=pick.platform,
                crawler_type=CrawlerTypeEnum.DETAIL,
                login_type=LoginTypeEnum.COOKIE,
                specified_ids=",".join(ids),
                headless="auto",
                enable_media=request.enable_media,
                enable_comments=request.enable_comments,
                max_notes_count=len(ids),
            )
            _ensure_account(plat, cfg.account_id)
            if crawler_manager.is_running(plat):
                await crawler_manager.enqueue(cfg)
            else:
                await crawler_manager.start(cfg)
            results.append({"platform": plat, "count": len(ids), "ok": True, "error": ""})
        except Exception as exc:  # noqa: BLE001
            results.append({"platform": plat, "count": len(ids), "ok": False, "error": str(exc)[:160]})
    return {"status": "ok", "results": results}


@router.get("/radar")
async def list_radar_rules():
    from ..services import keyword_radar

    return {"rules": keyword_radar.list_rules()}


@router.post("/radar")
async def create_radar_rule(request: RadarRuleCreateRequest):
    from ..services import keyword_radar

    try:
        rule = keyword_radar.create_rule(
            keyword=request.keyword,
            platforms=request.platforms,
            interval_hours=request.interval_hours,
            max_notes=request.max_notes,
            min_likes=request.min_likes,
            enable_media=request.enable_media,
            enable_comments=request.enable_comments,
            enabled=request.enabled,
        )
        return rule
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/radar/{rule_id}")
async def update_radar_rule(rule_id: str, request: RadarRuleUpdateRequest):
    from ..services import keyword_radar

    updated = keyword_radar.update_rule(rule_id, request.model_dump(exclude_unset=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="雷达规则不存在")
    return updated


@router.delete("/radar/{rule_id}")
async def delete_radar_rule(rule_id: str):
    from ..services import keyword_radar

    if not keyword_radar.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="雷达规则不存在")
    return {"status": "ok", "id": rule_id}


@router.post("/radar/{rule_id}/run")
async def run_radar_rule(rule_id: str):
    from ..services import keyword_radar

    try:
        return await keyword_radar.run_rule_now(rule_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/account-health")
async def get_crawler_account_health(platform: str | None = None):
    """查询各平台/账号最近的风控冷却、人机验证与凭证失效健康状态。"""
    from ..services.crawler_manager import get_account_health

    return {"accounts": get_account_health(platform)}


@router.get("/runs")
def get_crawl_runs(limit: int = Query(500, ge=1, le=5000)):
    """Every recorded crawl task, with running tasks merged from live progress.

    同步函数：读任务记录 + 关联本地作品索引都是同步重活，交给线程池。
    """
    status = crawler_manager.get_status()
    # 跨平台并发时可能有多个在跑的任务，按 run_id 建立活进度索引
    live_by_run = _live_states(status)

    items = []
    for run in run_history.load_runs()[:limit]:
        entry = dict(run)
        if not isinstance(entry.get("counts"), dict):
            entry["counts"] = {"contents": 0, "comments": 0}
        if not isinstance(entry.get("queries"), list):
            entry["queries"] = []
        if not isinstance(entry.get("titles"), dict):
            entry["titles"] = {}
        live_state = live_by_run.get(str(entry.get("run_id") or ""))
        if live_state is not None:
            # The platform-reported total only lands in progress after the crawl
            # starts, so the start snapshot's targets cannot be used while live.
            live = live_state["progress"]
            entry["targets"] = live.get("targets") or entry.get("targets")
            entry["counts"] = live.get("counts") or entry["counts"]
            entry["failures"] = live.get("failures") or entry.get("failures") or []
            entry["titles"] = live.get("titles") or entry["titles"]
            entry["finished_at"] = None
            entry["stopping"] = live_state.get("status") == "stopping"
            entry["state"] = "running"
        else:
            entry["stopping"] = False
            entry["state"] = run_history.classify(entry)
            if entry["state"] == "failed" and not entry.get("stop_reason"):
                if not entry.get("finished_at"):
                    entry["stop_reason"] = "interrupted"
                elif entry.get("failures") and isinstance(entry["failures"], list) and isinstance(entry["failures"][0], dict):
                    f0 = entry["failures"][0]
                    entry["stop_reason"] = str(f0.get("reason") or "error")
                    if not entry.get("stop_detail"):
                        entry["stop_detail"] = str(f0.get("detail") or f0.get("target") or f0.get("query") or "")
                else:
                    entry["stop_reason"] = "no_results"
        items.append(entry)
    # 老任务没有记录标题，用运行日志 + 本地采集结果离线补齐一次，纯读不写盘
    run_titles.fill_titles(items)
    try:
        notes_by_run, notes_by_id = _run_notes_index()

        for entry in items:
            titles = entry.get("titles") if isinstance(entry.get("titles"), dict) else {}
            queries = [q for q in (entry.get("queries") or []) if isinstance(q, str) and q.strip()]
            rid = str(entry.get("run_id") or "")
            run_notes = notes_by_run.get(rid) or []
            # 标题统一由 run_titles 补齐（运行日志 + 本地采集结果，纯离线），这里不再重复
            # 匹配一遍；只给「采集目标为空」的老任务补一条摘要，iOS 端靠它显示在采什么
            if not queries and run_notes:
                first_t = " ".join(str(run_notes[0].get("title") or run_notes[0].get("desc") or "").split())
                if first_t:
                    entry["queries"] = [first_t[:80]]
                    titles[first_t[:80]] = first_t[:120]
            entry["titles"] = titles

            # 仅当任务已完成且确实采集到作品（contents > 0）时，关联对应的素材详情 ID
            contents_cnt = int((entry.get("counts") or {}).get("contents") or 0)
            matched_note: dict | None = None
            if entry.get("state") == "completed" and contents_cnt > 0:
                if run_notes:
                    matched_note = run_notes[0]
                else:
                    for q in queries:
                        for nid, n in notes_by_id.items():
                            nurl = str(n.get("url") or "")
                            if (len(nid) >= 5 and nid in q) or (nurl and nurl == q):
                                matched_note = n
                                break
                        if matched_note:
                            break
            if matched_note and matched_note.get("id"):
                m_nid = str(matched_note.get("id")).strip()
                m_plat = str(matched_note.get("platform") or entry.get("platform") or "dy").strip()
                entry["vault_item_id"] = f"{m_plat}_{m_nid}"
                entry["library_material_id"] = f"social:{m_plat}:{m_nid}"
            else:
                entry["vault_item_id"] = None
                entry["library_material_id"] = None
    except Exception as exc:  # 关联不上就不关联，别让任务列表整个 500
        from tools import utils

        utils.logger.warning(f"[crawler] 任务列表关联素材失败: {exc}")
    return {"runs": items}


class CrawlRunsBatchDeleteRequest(BaseModel):
    run_ids: list[str] = Field(default_factory=list)


@router.delete("/runs/{run_id}")
async def delete_crawl_run(run_id: str):
    """Remove one task record; if running, stop it first. Collected data and files stay on disk."""
    live_by_run = _live_states(crawler_manager.get_status())
    if run_id in live_by_run:
        live_plat = str((live_by_run[run_id].get("progress") or {}).get("platform") or live_by_run[run_id].get("platform") or "")
        await crawler_manager.stop(live_plat or None)
    if not run_history.delete_run(run_id) and run_id not in live_by_run:
        raise HTTPException(status_code=404, detail="任务不存在或已被移除")
    return {"status": "ok", "run_id": run_id}


@router.post("/runs/batch-delete")
async def batch_delete_crawl_runs(request: CrawlRunsBatchDeleteRequest):
    """Batch remove multiple crawl task records (stopping any running tasks among them)."""
    live_by_run = _live_states(crawler_manager.get_status())
    for rid in request.run_ids:
        if rid in live_by_run:
            live_plat = str((live_by_run[rid].get("progress") or {}).get("platform") or live_by_run[rid].get("platform") or "")
            await crawler_manager.stop(live_plat or None)
    removed = run_history.delete_runs(request.run_ids)
    return {"status": "ok", "removed": removed}



@router.post("/runs/{run_id}/retry")
async def retry_crawl_run(run_id: str):
    """Start a new crawl with the saved configuration of a finished task."""
    run = next((item for item in run_history.load_runs() if item.get("run_id") == run_id), None)
    if run is None:
        raise HTTPException(status_code=404, detail="任务不存在或已被移除")
    run_platform = str(run.get("platform") or "")
    # 同平台互斥；跨平台可并行重试
    if crawler_manager.is_running(run_platform or None):
        raise HTTPException(status_code=409, detail="该平台整理任务正在运行，请先停止后再重试")
    try:
        config = run_history.build_retry_config(run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _ensure_account(config.platform.value, config.account_id)
    if not await crawler_manager.start(config, resume_checkpoint=run.get("checkpoint")):
        raise HTTPException(status_code=409, detail="该平台整理任务正在运行，请先停止后再重试")
    status = crawler_manager.get_status()
    plat_status = (status.get("platforms") or {}).get(config.platform.value) or {}
    progress = plat_status.get("progress") or status.get("progress") or {}
    return {"status": "ok", "run_id": progress.get("run_id"), "retried_from": run_id}


@router.get("/runs/{run_id}/logs")
async def get_crawl_run_logs(run_id: str, limit: int = Query(500, ge=1, le=2000)):
    """Get persisted/live logs for a specific crawl task run_id."""
    logs = crawler_manager.get_run_logs(run_id, limit=limit)
    return {"run_id": run_id, "logs": [log.model_dump() for log in logs]}


@router.get("/logs")
async def get_logs(limit: int = 100):
    """Get recent logs"""
    logs = crawler_manager.logs[-limit:] if limit > 0 else crawler_manager.logs
    return {"logs": [log.model_dump() for log in logs]}
