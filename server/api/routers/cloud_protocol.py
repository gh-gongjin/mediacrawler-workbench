# -*- coding: utf-8 -*-
"""
本地算力节点快捷投递与局域网鉴权路由：
- `GET /api/companion/local-token`：返回本机局域网 IP、端口与临时 `X-Local-Token`
- `POST /api/quick-submit`：统一快捷投递能力接口（从分享口令提取 URL、识别平台，派发至本地下载器或 FIFO 爬虫队列）

社区版完全本地运行：没有云端账号、订阅或用量控制面，所有能力由本机引擎提供。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import time
import uuid
from typing import Any, Dict, List, Literal, Optional, Union

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from tools.console_decode import decode_console

from ..schemas import CrawlerStartRequest, CrawlerTypeEnum, LoginTypeEnum, PlatformEnum, SaveDataOptionEnum
from ..services import crawler_manager
from .companion import (
    _COMPANION_DISPATCH_HISTORY,
    _detect_platform,
    _detail_specified_ids,
    _execute_real_download_for_dispatch,
    _extract_first_url,
    _find_duplicate_dispatch,
    _normalize_platform,
    _get_all_global_ipv6s,
    _get_all_lan_ips,
    _get_global_ipv6,
    _get_lan_ip,
    _watch_crawler_auto_favorite,
)

router = APIRouter(tags=["local-quick-submit"])

# 本机局域网临时访问密钥 (X-Local-Token，遵循《跨端协同架构与开发规范》第四节第3点)
LOCAL_ACCESS_TOKEN = f"loc_sec_{hashlib.sha256(socket.gethostname().encode()).hexdigest()[:12]}"


class QuickSubmitOptions(BaseModel):
    crawler_type: Optional[Literal["search", "detail", "creator"]] = None
    keywords: Optional[Union[str, List[str]]] = None
    specified_ids: Optional[Union[str, List[str]]] = None
    creator_ids: Optional[Union[str, List[str]]] = None
    creator_scope: Literal["latest", "all", "since"] = "latest"
    creator_since_date: str = ""
    max_notes_count: Optional[int] = 15
    enable_comments: bool = True
    enable_sub_comments: bool = False
    max_comments: int = 20
    download_media: bool = True
    also_favorite: bool = False
    web_tab: Optional[Literal["media", "content"]] = None

    @field_validator("keywords", "specified_ids", "creator_ids", mode="before")
    @classmethod
    def _normalize_input_fields(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, (list, tuple)):
            return "\n".join(str(item).strip() for item in value if str(item).strip()) or None
        text = str(value).strip()
        return text or None


class QuickSubmitRequest(BaseModel):
    raw_text: str = Field(..., description="抖音/小红书/B站等原始分享口令、链接、关键词或创作者")
    extracted_url: Optional[str] = None
    platform: Optional[str] = None
    action: str = "download_only"
    options: QuickSubmitOptions = Field(default_factory=QuickSubmitOptions)
    source_device: str = "iPhone / Remote"


def _device_id_prefix() -> str:
    system = platform.system()
    if system == "Darwin":
        return "mac"
    if system == "Windows":
        return "win"
    return "desk"


def _get_hardware_device_id() -> str:
    """获取本机唯一硬件设备标识（<平台前缀>_<12位硬件指纹>），确保不同电脑拥有独立 device_id。"""
    raw_seed = ""
    if platform.system() == "Darwin":
        try:
            out = subprocess.check_output(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
            out = decode_console(out)
            m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
            if m:
                raw_seed = m.group(1).strip()
        except Exception:
            pass
    if not raw_seed:
        raw_seed = f"{uuid.getnode()}:{socket.gethostname()}"
    digest = hashlib.sha256(raw_seed.encode("utf-8")).hexdigest()[:12]
    return f"{_device_id_prefix()}_{digest}"


def _get_friendly_device_name() -> str:
    """获取用户可读的设备名称：macOS 读系统 ComputerName，其它平台用主机名。"""
    if platform.system() == "Darwin":
        for cmd in (["scutil", "--get", "ComputerName"], ["scutil", "--get", "LocalHostName"]):
            try:
                name = decode_console(
                    subprocess.check_output(
                        cmd, stderr=subprocess.DEVNULL, timeout=1.5
                    )
                ).strip()
                if name:
                    return name
            except Exception:
                continue
    host = socket.gethostname().strip()
    if host.endswith(".local"):
        host = host[:-6]
    if host:
        return host
    return "Windows 桌面端" if platform.system() == "Windows" else "Desktop"


def _get_os_platform_label() -> str:
    system = platform.system()
    arch = platform.machine() or "x86_64"
    if system == "Darwin":
        try:
            mac_ver = platform.mac_ver()[0]
            if mac_ver:
                return f"macOS {mac_ver} ({arch})"
        except Exception:
            pass
        return f"macOS ({arch})"
    if system == "Windows":
        release = platform.release() or platform.version() or ""
        return f"Windows {release} ({arch})".replace("  ", " ").strip()
    return f"{system} {platform.release()} ({arch})".strip()


def _send_cloud_device_heartbeat_sync() -> bool:
    """社区版不连接任何云端控制面，保留该函数仅为兼容旧调用点。"""
    return False


@router.get("/api/companion/local-token")
async def get_local_lan_token() -> Dict[str, Any]:
    """返回本机局域网直连信息、多网卡候选 IP 列表、公网 IPv6 直连地址、硬件设备标识与 X-Local-Token 密钥。"""
    device_name = _get_friendly_device_name()
    all_lan_ips = _get_all_lan_ips()
    primary_lan_ip = all_lan_ips[0] if all_lan_ips else _get_lan_ip()
    all_ipv6_ips = _get_all_global_ipv6s()
    return {
        "lan_ip": primary_lan_ip,
        "lan_ips": all_lan_ips or ([primary_lan_ip] if primary_lan_ip != "127.0.0.1" else []),
        "ipv6_ip": all_ipv6_ips[0] if all_ipv6_ips else None,
        "ipv6_ips": all_ipv6_ips,
        "lan_port": int(os.environ.get("MW_PORT", "8080")),
        "local_token": LOCAL_ACCESS_TOKEN,
        "device_id": _get_hardware_device_id(),
        "device_name": device_name,
        # 兼容字段：本机服务始终视为"在线"
        "mac_device_name": device_name,
        "os_platform": _get_os_platform_label(),
        "desktop_logged_in": True,
        "mac_online": True,
    }


@router.post("/api/quick-submit")
async def quick_submit_task(payload: QuickSubmitRequest) -> Dict[str, Any]:
    """
    统一快捷投递能力接口 (`POST /api/quick-submit`)
    自动从分享口令提取 URL、识别平台，并按 `action` 分发到：
    - `download_only`：调用 `link_download` 模块无水印下载
    - `crawl_detail`：进入 `crawler_manager.enqueue` FIFO 队列整理详情+评论+媒体
    - `favorite_online`：整理作品并加入本地内容收藏
    """
    raw_input = payload.raw_text.strip()
    url = payload.extracted_url or _extract_first_url(raw_input)
    inferred_ctype = payload.options.crawler_type
    if not inferred_ctype and payload.action.startswith("crawl_"):
        cand_mode = payload.action.split("_", 1)[1].strip().lower()
        if cand_mode in ("search", "detail", "creator"):
            inferred_ctype = cand_mode  # type: ignore[assignment]
    effective_ctype = inferred_ctype or "detail"
    if effective_ctype not in ("search", "creator") and not url and not raw_input:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_SHARE_TEXT",
                "message": "未在分享文本中识别到有效的链接或内容",
            },
        )

    platform = _normalize_platform(
        (payload.platform or (_detect_platform(url) if url else "dy")).strip().lower()
    )
    task_id = f"qsub_{int(time.time() * 1000)}_{uuid.uuid4().hex[:4]}"

    # 分支 0：网页正文提取 (`web_extract` / `web_tab == "content"`)
    if (payload.action == "web_extract" or payload.options.web_tab == "content") and url:
        from ..services import content_extract
        from .companion import _broadcast_relay_event, notify_vault_changed

        record: Dict[str, Any] = {
            "task_id": task_id,
            "extracted_url": url,
            "raw_share_text": raw_input,
            "title": f"[网页内容提取] {url[:42]}",
            "platform": "web",
            "capture_mode": "web_full_extract",
            "action": "web_extract",
            "is_wan": True,
            "source_device": payload.source_device,
            "status": "running",
            "download_job_id": None,
            "created_at": int(time.time()),
        }
        _COMPANION_DISPATCH_HISTORY.insert(0, record)

        async def _run_quick_web_extract() -> None:
            try:
                summary = await asyncio.to_thread(
                    content_extract.save_article,
                    content_extract.assert_public_url(url),
                )
                record["title"] = summary.get("title") or record["title"]
                record["status"] = "completed"
                await _broadcast_relay_event({"event": "TASK_UPDATED", "task": record})
                notify_vault_changed()
            except Exception as exc:
                record["status"] = "failed"
                record["error_reason"] = str(exc)
                await _broadcast_relay_event({"event": "TASK_UPDATED", "task": record})

        asyncio.create_task(_run_quick_web_extract())
        return {
            "status": "QUEUED_ON_MAC",
            "task_id": task_id,
            "platform": "web",
            "extracted_url": url,
            "action": "web_extract",
            "message": "✅ 已启动网页正文与图文提取，完成后自动归档至素材库",
            "task": record,
        }

    is_media_platform = platform in {p.value for p in PlatformEnum}
    # 自媒体平台的作品始终归「自媒体」：即使手机选的是「仅下载无水印」或「同时收藏」，
    # 也交给整理队列，不再落到下载列表变成「网页」或重复生成第 2 个队列。
    if (
        payload.action in ("download_only", "favorite_online")
        and effective_ctype == "detail"
        and url
        and not is_media_platform
    ):
        duplicate = _find_duplicate_dispatch(url)
        if duplicate is not None:
            return {
                "status": "QUEUED_ON_MAC",
                "task_id": duplicate["task_id"],
                "platform": platform,
                "extracted_url": url,
                "action": payload.action,
                "message": "✅ 已合并至正在执行的同名投递（自动防重）",
                "task": duplicate,
            }
        record: Dict[str, Any] = {
            "task_id": task_id,
            "extracted_url": url,
            "raw_share_text": raw_input,
            "title": (
                f"[{platform.upper()}] 采集并加入收藏 ({url[:36]}...)"
                if payload.action == "favorite_online"
                else f"[{platform.upper()}] 快捷无水印下载 ({url[:36]}...)"
            ),
            "platform": platform,
            "capture_mode": (
                "favorite_online"
                if payload.action == "favorite_online"
                else "video_only"
            ),
            "action": payload.action,
            "is_wan": False,
            "source_device": payload.source_device,
            "status": "queued",
            "download_job_id": None,
            "created_at": int(time.time()),
        }
        _COMPANION_DISPATCH_HISTORY.insert(0, record)
        asyncio.create_task(_execute_real_download_for_dispatch(record))
        return {
            "status": "QUEUED_ON_MAC",
            "task_id": task_id,
            "platform": platform,
            "extracted_url": url,
            "action": payload.action,
            "message": (
                "✅ 已派发至本地能力服务：采集并加入收藏队列"
                if payload.action == "favorite_online"
                else "✅ 已派发至本地能力服务：无水印视频/图集下载队列"
            ),
            "task": record,
        }

    want_favorite = bool(payload.options.also_favorite or payload.action == "favorite_online")
    target_display = (url or raw_input).strip()
    now_ts = int(time.time())
    duplicate = _find_duplicate_dispatch(
        target_display,
        platform=platform,
        crawler_type=effective_ctype,
        now_ts=now_ts,
    )
    if duplicate is not None:
        if want_favorite and not duplicate.get("also_favorite"):
            duplicate["also_favorite"] = True
            asyncio.create_task(_watch_crawler_auto_favorite(platform, target_display))
        return {
            "status": "QUEUED_ON_MAC",
            "task_id": duplicate["task_id"],
            "platform": platform,
            "extracted_url": target_display,
            "action": payload.action,
            "message": "✅ 已合并至正在执行的本地整理任务（自动防重）",
            "task": duplicate,
        }

    plat_enum = (
        PlatformEnum(platform)
        if platform in {p.value for p in PlatformEnum}
        else PlatformEnum.DOUYIN
    )
    ctype_enum = CrawlerTypeEnum(effective_ctype)
    crawl_req = CrawlerStartRequest(
        platform=plat_enum,
        login_type=LoginTypeEnum.QRCODE,
        crawler_type=ctype_enum,
        keywords=(payload.options.keywords or raw_input) if effective_ctype == "search" else "",
        specified_ids=(
            _detail_specified_ids(raw_input, payload.options.specified_ids, url or raw_input)
            if effective_ctype == "detail"
            else ""
        ),
        creator_ids=(payload.options.creator_ids or raw_input) if effective_ctype == "creator" else "",
        max_notes_count=payload.options.max_notes_count if effective_ctype != "detail" else None,
        creator_scope=payload.options.creator_scope if (platform == "dy" and effective_ctype == "creator") else "latest",
        creator_since_date=payload.options.creator_since_date if (platform == "dy" and effective_ctype == "creator" and payload.options.creator_scope == "since") else "",
        enable_comments=payload.options.enable_comments,
        enable_sub_comments=payload.options.enable_sub_comments,
        max_comments_count=payload.options.max_comments if payload.options.enable_comments else None,
        enable_media=payload.options.download_media,
        save_option=SaveDataOptionEnum.JSONL,
        origin="mobile",
    )
    enq_res = await crawler_manager.enqueue(crawl_req)
    record = {
        "task_id": task_id,
        "extracted_url": target_display,
        "raw_share_text": raw_input,
        "title": f"[{platform.upper()}] 整理任务 ({target_display[:36]}...)",
        "platform": platform,
        "crawler_type": effective_ctype,
        "capture_mode": "video_and_comments",
        "action": payload.action,
        "also_favorite": want_favorite,
        "is_wan": False,
        "source_device": payload.source_device,
        "status": enq_res["status"],
        "download_job_id": None,
        "created_at": now_ts,
    }
    _COMPANION_DISPATCH_HISTORY.insert(0, record)
    if want_favorite:
        asyncio.create_task(_watch_crawler_auto_favorite(platform, target_display))
    return {
        "status": "QUEUED_ON_MAC",
        "task_id": task_id,
        "platform": platform,
        "extracted_url": target_display,
        "action": payload.action,
        "queue_info": enq_res,
        "message": "✅ 已派发至本地能力服务：FIFO 整理任务队列",
        "task": record,
    }
