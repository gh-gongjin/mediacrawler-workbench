# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""
MediaCrawler Workbench WebUI API Server
Start command: uv run server/run.py --reload
Or: uv run server/run.py
"""
import asyncio
import os
import shutil
import sys
import subprocess
import threading
import time
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from starlette.middleware.gzip import GZipMiddleware

from pathlib import Path
from typing import Optional
import config
from paths import REPO_ROOT, SERVER_DIR, WEBUI_DIR as WEBUI_STATIC_DIR
from runtime import (
    DESKTOP_SIDECAR_MODES,
    bootstrap_runtime_env,
    crawler_command,
    crawler_cwd,
    detect_runtime_mode,
)
from tools.console_decode import decode_console

bootstrap_runtime_env()

PROJECT_ROOT = REPO_ROOT
from .routers import (
    audio_extract_router,
    briefing_router,
    cloud_protocol_router,
    companion_router,
    content_favorites_router,
    content_router,
    crawler_router,
    creators_router,
    data_router,
    discover_router,
    ebooks_router,
    engines_router,
    extension_router,
    gallery_router,
    highlights_router,
    image_maker_router,
    library_router,
    knowledge_router,
    link_download_router,
    live_router,
    mcp_http_router,
    mcp_router,
    media_outputs_router,
    model_settings_router,
    music_router,
    notifications_router,
    obs_router,
    openai_tts_router,
    pan_router,
    platform_auth_router,
    publish_router,
    semantic_router,
    source_plugins_router,
    subtitle_router,
    summary_router,
    system_ops_router,
    tag_filter_router,
    text_extract_router,
    tracking_router,
    tts_router,
    video_compose_router,
    video_site_router,
    watermark_router,
    websocket_router,
    wordcloud_router,
    workflows_router,
    youtube_insights_router,
)
from .routers.cloud_protocol import LOCAL_ACCESS_TOKEN
from .app_version import APP_VERSION
from .services import auto_tracking
from .services import keyword_radar
from .services.briefing import scheduler as briefing_scheduler
from .services import private_access

from .services import live_patrol
from .services import live_probe_patrol
from .services import platform_auth
from .services import youtube_insights
from .services import run_history
from .services.notifications import notification_store
from .services import platform_options
from .services.cdp_browser_detector import detect_sidecar_binaries
from .services.crawler_manager import PROGRESS_SAVE_OPTIONS
from .services.link_download import link_download_manager
from .services.watermark import watermark_manager
from .services.subtitle import subtitle_manager
from .services.subtitle_burn import subtitle_burn_manager
from .services.highlights import highlights_manager
from .services.highlights_render import highlights_render_manager
from .services.highlights_auto import highlights_auto_manager
from .services.audio_extract import audio_extract_manager
from .services.text_extract import text_extract_manager
from .services.tts import tts_manager
from .services.video_compose import video_compose_manager
from music.service import music_manager

# 监听地址与前端产物目录统一放在 engine_boot：server/run.py 要在不导入本模块
# （导入要 4~5 秒）的前提下先绑端口，两边必须读同一份常量
from engine_boot import HOST, PORT

app = FastAPI(
    title="MediaCrawler Workbench WebUI API",
    description="API for controlling MediaCrawler Workbench from WebUI",
    version="1.0.0"
)


class SelectiveGZipMiddleware:
    """压缩 JSON 与前端静态文本资源，跳过音视频/图片/文件等流式响应。"""

    _SKIP_API_MARKERS = (
        "/media",
        "/image",
        "/file",
        "/thumb",
        "/hls",
        "/stream",
        "/raw",
        "/proxy",
        "/export",
        "/download",
        "/audio",
        "/video",
        "/attachment",
    )
    _STATIC_SUFFIXES = (
        ".js",
        ".mjs",
        ".css",
        ".html",
        ".json",
        ".svg",
        ".txt",
        ".map",
        ".xml",
        ".webmanifest",
    )

    def __init__(self, app):
        self.app = app
        self._gzip = GZipMiddleware(app, minimum_size=1024, compresslevel=5)

    def _should_compress(self, path: str) -> bool:
        if path.startswith("/mcp"):
            return False
        if path.startswith("/api/"):
            lowered = path.lower()
            return not any(marker in lowered for marker in self._SKIP_API_MARKERS)
        return path.lower().endswith(self._STATIC_SUFFIXES)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and self._should_compress(scope.get("path") or ""):
            await self._gzip(scope, receive, send)
            return
        await self.app(scope, receive, send)

# 前端构建产物；开发时由 Vite 直接服务，构建后由本服务托管
WEBUI_DIR = str(WEBUI_STATIC_DIR)

_extra_origins = [
    origin.strip()
    for origin in os.environ.get("MW_CORS_ORIGINS", "").split(",")
    if origin.strip()
]

# CORS configuration - allow frontend dev server & Tauri macOS desktop / iOS companion access
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",  # Vite dev server
        "http://localhost:5174",  # 桌面端 Vite dev server
        "http://localhost:1420",  # Tauri v2 dev server
        "http://localhost:3000",  # Backup port
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
        "http://127.0.0.1:1420",
        "http://127.0.0.1:3000",
        "tauri://localhost",
        "http://tauri.localhost",
        *_extra_origins,
    ],
    # 桌面壳与多实例都从本机任意端口访问，按正则放行本机来源
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SelectiveGZipMiddleware)

# Register routers
app.include_router(crawler_router, prefix="/api")
app.include_router(creators_router, prefix="/api")
app.include_router(content_favorites_router, prefix="/api")
app.include_router(content_router, prefix="/api")
app.include_router(data_router, prefix="/api")
app.include_router(discover_router, prefix="/api")
app.include_router(ebooks_router, prefix="/api")
app.include_router(extension_router, prefix="/api")
app.include_router(gallery_router, prefix="/api")
app.include_router(link_download_router, prefix="/api")
app.include_router(live_router, prefix="/api")
app.include_router(obs_router, prefix="/api")
app.include_router(openai_tts_router)
app.include_router(pan_router, prefix="/api")
app.include_router(music_router, prefix="/api")
app.include_router(notifications_router, prefix="/api")
app.include_router(platform_auth_router, prefix="/api")
app.include_router(video_site_router, prefix="/api")
app.include_router(watermark_router, prefix="/api")
app.include_router(media_outputs_router, prefix="/api")
app.include_router(audio_extract_router, prefix="/api")
app.include_router(briefing_router, prefix="/api")
app.include_router(text_extract_router, prefix="/api")
app.include_router(publish_router, prefix="/api")
app.include_router(source_plugins_router, prefix="/api")
app.include_router(subtitle_router, prefix="/api")
app.include_router(summary_router, prefix="/api")
app.include_router(model_settings_router, prefix="/api")
app.include_router(tracking_router, prefix="/api")
app.include_router(tts_router, prefix="/api")
app.include_router(video_compose_router, prefix="/api")
app.include_router(highlights_router, prefix="/api")
app.include_router(image_maker_router, prefix="/api")
app.include_router(websocket_router, prefix="/api")
app.include_router(library_router, prefix="/api")
app.include_router(knowledge_router, prefix="/api")
app.include_router(semantic_router, prefix="/api")
app.include_router(engines_router, prefix="/api")
app.include_router(mcp_router, prefix="/api")
app.include_router(mcp_http_router)
app.include_router(companion_router, prefix="/api")
app.include_router(wordcloud_router, prefix="/api")
app.include_router(workflows_router, prefix="/api")
app.include_router(system_ops_router, prefix="/api")
app.include_router(tag_filter_router, prefix="/api")
app.include_router(youtube_insights_router, prefix="/api")
app.include_router(cloud_protocol_router)


@app.middleware("http")
async def lan_local_token_middleware(request, call_next):
    """
    《跨端协同架构与开发规范》第四节第 3 点：局域网访问鉴权中间件 (`X-Local-Token`)
    - 本机直连 (127.0.0.1 / ::1 / localhost / testclient) 免检
    - 局域网其他设备 (如 iPhone) 直连 8080 端口时，若设置了环境变量 MWB_ENFORCE_LAN_TOKEN=1，
      则校验请求头 `X-Local-Token` 或 URL 参数 `local_token`
    """
    client_host = (request.client.host if request.client else "") or "127.0.0.1"
    is_loopback = client_host in ("127.0.0.1", "::1", "localhost", "testclient")
    if not is_loopback and os.environ.get("MWB_ENFORCE_LAN_TOKEN") == "1":
        if not request.url.path.startswith(
            ("/api/health", "/api/boot-status", "/api/companion/ping")
        ):
            provided_token = (
                request.headers.get("X-Local-Token")
                or request.query_params.get("local_token")
                or ""
            )
            if provided_token != LOCAL_ACCESS_TOKEN:
                from fastapi.responses import JSONResponse

                return JSONResponse(
                    status_code=401,
                    content={
                        "code": "INVALID_LOCAL_TOKEN",
                        "message": "局域网直连缺少有效的 X-Local-Token 密钥，请先通过云端 WebSocket 获取 PEER_STATUS",
                    },
                )

    # 私密内容模块门禁：本机与局域网直连免检；仅对公网隧道 / 反向代理请求
    # （如 cloudflared trycloudflare.com）强制校验访问令牌。
    if private_access.is_private_api_path(request.url.path) and private_access.is_tunnel_request(
        request
    ):
        if not private_access.is_authorized(request):
            from fastapi.responses import JSONResponse

            return JSONResponse(
                status_code=401,
                content={
                    "code": "PRIVATE_ACCESS_REQUIRED",
                    "detail": "公网隧道访问私密内容需要有效的访问令牌，请使用「手机看」中带令牌的链接或二维码重新打开",
                    "message": "公网隧道访问私密内容需要有效的访问令牌，请使用「手机看」中带令牌的链接或二维码重新打开",
                },
            )

    response = await call_next(request)
    # 首次带 ?pt=<token> 打开页面时换取 HttpOnly Cookie，让 <img>/<video> 等
    # 无法自定义请求头的资源加载也能自动通过门禁。
    query_pt = request.query_params.get(private_access.TOKEN_QUERY)
    if query_pt and private_access.verify_token(query_pt):
        response.set_cookie(
            key=private_access.COOKIE_NAME,
            value=private_access.get_access_token(),
            max_age=private_access.COOKIE_MAX_AGE,
            path="/",
            httponly=True,
            samesite="lax",
            secure=private_access.is_https_request(request),
        )
    response.headers["X-MWB-Local-Capability"] = "sidecar-127.0.0.1:8080"
    response.headers["X-MWB-Engine-Version"] = "v4.0"
    response.headers["X-MWB-Runtime-Mode"] = detect_runtime_mode(
        request.headers.get("X-MWB-Client-Mode")
    )
    return response


def _warm_library_cache() -> None:
    """启动后预热素材库：首次请求不必现扫 1600+ 条记录与上千个媒体目录。"""
    time.sleep(1.0)
    try:
        from .routers.library import collect_materials

        collect_materials()
    except Exception:  # noqa: BLE001 - 预热失败只影响首次请求耗时，不能拖垮服务
        pass
    try:
        _warm_material_thumbs()
    except Exception:  # noqa: BLE001 - 缩略图预热同样只是省时间
        pass


def _warm_material_thumbs() -> None:
    """把素材库列表要用的封面先缩好，首屏不必再逐张解大图。"""
    from paths import DATA_DIR
    from .routers.data import _local_media_index
    from .services import thumbnails
    from .services.link_download import link_download_manager
    from music.service import music_manager

    wanted: list[Path] = []
    for entry in _local_media_index().values():
        cover = entry.get("cover") or {}
        if cover.get("path"):
            wanted.append(DATA_DIR / str(cover["path"]))
        images = entry.get("images") or []
        if images and images[0].get("path"):
            wanted.append(DATA_DIR / str(images[0]["path"]))
    for group in music_manager.library().get("groups", []):
        for track in group.get("tracks", []):
            if track.get("cover_path"):
                wanted.append(DATA_DIR / str(track["cover_path"]))
    for job in list(link_download_manager._jobs.values()):
        cover = link_download_manager._cover_file(job)
        if cover is not None and cover.is_file():
            wanted.append(cover)
    for source in wanted:
        thumbnails.get_thumbnail(source)
    thumbnails.prune_stale()


def _warm_content_index() -> None:
    """启动后增量对齐内容 SQLite 索引（未变动文件零解析）。"""
    try:
        from .services import content_index

        content_index.sync_from_disk()
    except Exception:  # noqa: BLE001 - 预热失败不影响正常请求，首次查询会自行重建
        pass


def _warm_startup_caches() -> None:
    """启动后串行预热索引与素材库，避免多线程同时扫盘抢占 I/O 与 GIL。"""
    time.sleep(2.0)
    _warm_content_index()
    _warm_library_cache()


async def _start_deferred_schedulers() -> None:
    """错峰启动非核心后台巡检任务，避免启动瞬间争抢 CPU 与磁盘 I/O。"""
    await asyncio.sleep(2.0)
    try:
        keyword_radar.start_scheduler()
        briefing_scheduler.start_scheduler()
        live_patrol.start_scheduler()
        live_probe_patrol.start_scheduler()
        youtube_insights.start_reach_scheduler()
        youtube_insights.start_sync_scheduler()
        from .services import source_runtime

        source_runtime.start_health_scheduler()
    except Exception:  # noqa: BLE001
        pass


@app.on_event("startup")
async def start_auto_tracking():
    """自动跟踪与平台登录凭证每 10 分钟定时嗅探在本服务运行期间自动生效。"""
    loop = asyncio.get_running_loop()
    from .services.event_bus import event_bus

    event_bus.bind_loop(loop)
    notification_store.bind_loop(loop)
    highlights_manager.bind_loop(loop)
    highlights_render_manager.bind_loop(loop)
    highlights_auto_manager.bind_loop(loop)
    try:
        run_history.sweep_superseded()
    except OSError:
        pass
    auto_tracking.start_scheduler()
    from .services.obs import obs_service

    obs_service.start()
    platform_auth.start_periodic_sniff_scheduler()
    music_manager.start()
    asyncio.create_task(_start_deferred_schedulers())
    threading.Thread(target=_warm_startup_caches, name="startup-cache-warmup", daemon=True).start()


@app.on_event("shutdown")
async def shutdown_background_tasks():
    """停止自动跟踪与凭证嗅探计时，并关闭嗅探浏览器、让进行中的下载收尾。"""
    await platform_auth.stop_periodic_sniff_scheduler()
    await youtube_insights.stop_reach_scheduler()
    await youtube_insights.stop_sync_scheduler()
    await auto_tracking.stop_scheduler()
    await keyword_radar.stop_scheduler()
    await briefing_scheduler.stop_scheduler()
    await live_patrol.stop_scheduler()
    await live_probe_patrol.stop_scheduler()
    from .services import source_runtime

    await source_runtime.stop_health_scheduler()
    from .services.obs import obs_service

    await obs_service.stop()
    await auto_tracking.shutdown_browser()
    await watermark_manager.shutdown()
    await subtitle_manager.shutdown()
    await subtitle_burn_manager.shutdown()
    await audio_extract_manager.shutdown()
    await text_extract_manager.shutdown()
    await video_compose_manager.shutdown()
    await highlights_manager.shutdown()
    await highlights_render_manager.shutdown()
    await highlights_auto_manager.shutdown()
    await link_download_manager.shutdown()
    await tts_manager.shutdown()
    await music_manager.shutdown()


@app.get("/")
async def serve_frontend():
    """Return frontend page"""
    no_cache = {"Cache-Control": "no-cache, no-store, must-revalidate"}
    index_path = os.path.join(WEBUI_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path, headers=no_cache)
    return {
        "message": "MediaCrawler Workbench WebUI API",
        "version": "4.0.0",
        "app_version": APP_VERSION,
        "docs": "/docs",
        "note": "WebUI not found, please build it first: cd webui && npm run build"
    }


def _resolve_webui_asset(filename: str) -> str:
    webui_file = os.path.join(WEBUI_DIR, filename)
    if os.path.exists(webui_file):
        return webui_file
    raise HTTPException(status_code=404, detail=f"{filename} not found")


@app.get("/manifest.webmanifest")
async def serve_manifest():
    return FileResponse(
        _resolve_webui_asset("manifest.webmanifest"),
        media_type="application/manifest+json",
    )


@app.get("/apple-touch-icon.png")
async def serve_apple_touch_icon():
    return FileResponse(
        _resolve_webui_asset("apple-touch-icon.png"),
        media_type="image/png",
    )

@app.get("/api/health")
async def health_check(request: Request):
    mode = detect_runtime_mode(request.headers.get("X-MWB-Client-Mode"))
    return {
        "status": "ok",
        "version": "4.0.0",
        "app_version": APP_VERSION,
        "runtime_mode": mode,
        "out_of_the_box": mode in (*DESKTOP_SIDECAR_MODES, "ios_companion"),
    }


@app.get("/api/boot-status")
async def boot_status():
    """依赖已就绪：与 engine_boot.BootGate 的未就绪响应同一结构。"""
    return {"ready": True, "stage": "ready", "error": "", "version": "4.0.0"}


@app.get("/api/env/check")
async def check_environment(
    request: Request,
    client_mode: Optional[str] = Query(
        default=None,
        description=(
            "客户端运行模式: web_standalone | macos_sidecar | windows_sidecar | ios_companion"
        ),
    ),
):
    """按运行模式 (Web 独立服务 / 桌面端开箱即用 / iOS 移动协同) 检查能力环境。"""
    resolved_mode = detect_runtime_mode(
        client_mode or request.headers.get("X-MWB-Client-Mode")
    )
    sidecar_status = detect_sidecar_binaries(PROJECT_ROOT, client_mode=resolved_mode)

    # 模式 C: iOS 移动端 / 随身投递端不运行本地爬虫，算力由配对的 macOS 节点提供
    if resolved_mode == "ios_companion":
        return {
            "success": True,
            "runtime_mode": "ios_companion",
            "out_of_the_box": True,
            "requires_manual_env_setup": False,
            "message": "iOS 移动协同端已就绪（任务将投递至 macOS 桌面算力节点执行）",
            "output": "Remote companion mode active",
            "sidecar_and_cdp": sidecar_status,
        }

    cmd = crawler_command("--help")
    cwd = crawler_cwd()
    try:
        # 命令与工作目录都由 runtime 统一决定：开发机用 uv，打包后用自身解释器
        if sys.platform == "win32":
            loop = asyncio.get_running_loop()
            process = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=30.0,
                    cwd=cwd,
                    env=os.environ.copy(),
                )
            )
            stdout, stderr = process.stdout, process.stderr  # bytes
        else:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=cwd,
                env=os.environ.copy(),
            )
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=30.0  # 30 seconds timeout
            )
        if process.returncode == 0:
            return {
                "success": True,
                "runtime_mode": resolved_mode,
                "out_of_the_box": resolved_mode in DESKTOP_SIDECAR_MODES,
                "requires_manual_env_setup": resolved_mode == "web_standalone",
                "message": (
                    (
                        "macOS 内置 Sidecar 自包含引擎已就绪（开箱即用，免本地环境配置）"
                        if resolved_mode == "macos_sidecar"
                        else "Windows 内置 Sidecar 自包含引擎已就绪（开箱即用，免本地环境配置）"
                    )
                    if resolved_mode in DESKTOP_SIDECAR_MODES
                    else "MediaCrawler Workbench environment configured correctly"
                ),
                "output": decode_console(stdout)[:500],
                "sidecar_and_cdp": sidecar_status,
            }
        else:
            error_msg = decode_console(stderr) or decode_console(stdout)
            return {
                "success": False,
                "runtime_mode": resolved_mode,
                "out_of_the_box": resolved_mode in DESKTOP_SIDECAR_MODES,
                "requires_manual_env_setup": resolved_mode == "web_standalone",
                "message": "Environment check failed",
                "error": error_msg[:500],
                "sidecar_and_cdp": sidecar_status,
            }
    except asyncio.TimeoutError:
        return {
            "success": False,
            "runtime_mode": resolved_mode,
            "out_of_the_box": resolved_mode in DESKTOP_SIDECAR_MODES,
            "requires_manual_env_setup": resolved_mode == "web_standalone",
            "message": "Environment check timeout",
            "error": "Command execution exceeded 30 seconds"
        }
    except FileNotFoundError:
        return {
            "success": False,
            "runtime_mode": resolved_mode,
            "out_of_the_box": resolved_mode in DESKTOP_SIDECAR_MODES,
            "requires_manual_env_setup": resolved_mode == "web_standalone",
            "message": "Python runner not found",
            "error": "Neither uv nor a usable Python interpreter was found"
        }
    except Exception as e:
        return {
            "success": False,
            "runtime_mode": resolved_mode,
            "out_of_the_box": resolved_mode in DESKTOP_SIDECAR_MODES,
            "requires_manual_env_setup": resolved_mode == "web_standalone",
            "message": "Environment check error",
            "error": f"{type(e).__name__}: {str(e) or 'Unknown'}"
        }


@app.get("/api/config/platforms")
async def get_platforms():
    """Get list of supported platforms"""
    return {
        "platforms": [
            {"value": "dy", "label": "Douyin", "icon": "music"},
            {"value": "tt", "label": "Toutiao", "icon": "newspaper"},
            {"value": "ks", "label": "Kuaishou", "icon": "video"},
            {"value": "bili", "label": "Bilibili", "icon": "tv"},
            {"value": "xhs", "label": "Xiaohongshu", "icon": "book-open"},
            {"value": "wb", "label": "Weibo", "icon": "message-circle"},
            {"value": "tieba", "label": "Baidu Tieba", "icon": "messages-square"},
            {"value": "zhihu", "label": "Zhihu", "icon": "help-circle"},
            {"value": "yt", "label": "YouTube", "icon": "play"},
            {"value": "feed", "label": "RSS Feed", "icon": "rss"},
            {"value": "ig", "label": "Instagram", "icon": "camera"},
            {"value": "x", "label": "X (Twitter)", "icon": "twitter"},
            {"value": "tk", "label": "TikTok", "icon": "clapperboard"},
            {"value": "fb", "label": "Facebook", "icon": "facebook"},
        ]
    }


@app.get("/api/config/platform-options")
async def get_platform_run_options():
    """各平台保存的运行选项（登录方式/浏览器窗口/起始页/保存格式）"""
    return {"options": platform_options.load_options()}


@app.put("/api/config/platform-options")
async def save_platform_run_options(request: Request):
    """保存一个平台的运行选项；body: {platform, options}"""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    platform = str((payload or {}).get("platform") or "").strip()
    if not platform:
        return {"error": "platform is required", "options": platform_options.load_options()}
    saved = platform_options.save_options(platform, (payload or {}).get("options") or {})
    return {"platform": platform, "options": saved}


@app.get("/api/config/options")
async def get_config_options():
    """Get all configuration options"""
    return {
        "login_types": [
            {"value": "qrcode", "label": "QR Code Login"},
            {"value": "cookie", "label": "Cookie Login"},
        ],
        "crawler_types": [
            {"value": "search", "label": "Search Mode"},
            {"value": "detail", "label": "Detail Mode"},
            {"value": "creator", "label": "Creator Mode"},
        ],
        "save_options": [
            {"value": "jsonl", "label": "JSONL File"},
            {"value": "json", "label": "JSON File"},
            {"value": "csv", "label": "CSV File"},
            {"value": "excel", "label": "Excel File"},
            {"value": "sqlite", "label": "SQLite Database"},
            {"value": "db", "label": "MySQL Database"},
            {"value": "mongodb", "label": "MongoDB Database"},
        ],
        "limits": {
            "max_notes_count": config.CRAWLER_MAX_NOTES_COUNT,
            "max_comments_count": config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES,
            "progress_save_options": sorted(PROGRESS_SAVE_OPTIONS),
        },
    }


# Mount static resources - must be placed after all routes
if os.path.exists(WEBUI_DIR):
    assets_dir = os.path.join(WEBUI_DIR, "assets")
    if os.path.exists(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
    # Mount logos directory
    logos_dir = os.path.join(WEBUI_DIR, "logos")
    if os.path.exists(logos_dir):
        app.mount("/logos", StaticFiles(directory=logos_dir), name="logos")
    # Mount other static files (e.g., vite.svg)
    app.mount("/static", StaticFiles(directory=WEBUI_DIR), name="webui-static")


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
