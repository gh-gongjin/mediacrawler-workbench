# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""整理素材库：把自媒体笔记、视频站成品与网页成品汇总成一个统一视图。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

import paths
from paths import DATA_DIR
from tools import utils
from ..services import content_favorites, cover_cache, creator_favorites
from ..services import douyin_resolver
from ..services.douyin_resolver import ResolverUnavailable, resolver_status_code
from ..services import crawler_manager
from ..services import live_session
from ..services import live_sites
from ..services.link_download import (
    LinkDownloadError,
    link_download_manager,
    social_platform_of_url,
)
from ..services.live_sites import normalize_room_key
from tools import creator_hash_map
from tools.user_hash import anonymize_user_id
from .data import (
    DeleteRecordRequest,
    PLATFORM_ALIASES,
    _collect_groups,
    _data_signature,
    _local_media_index,
    _media_signature,
    delete_record,
    delete_records_batch,
)

router = APIRouter(prefix="/library", tags=["library"])

# 整理记录里只有匿名哈希、没有平台作者 ID，所以「关注作者 / 看作者其他作品」只能
# 从两个地方拿到 ID：收藏过的创作者（哈希对得上，零成本），或回到抖音读这条作品
# 的详情（要开浏览器）。前者覆盖大多数场景，后者兜住没收藏过的作者。
RESOLVABLE_PLATFORMS = ("dy",)

SOURCE_SOCIAL = "social"
SOURCE_VIDEO = "video"
SOURCE_WEB = "web"
SOURCE_MUSIC = "music"
SOURCE_LIVE = "live"
SOURCE_COMPOSE = "compose"
SOURCE_EBOOKS = "ebooks"
SOURCES = (SOURCE_SOCIAL, SOURCE_VIDEO, SOURCE_WEB, SOURCE_MUSIC, SOURCE_LIVE, SOURCE_COMPOSE, SOURCE_EBOOKS)

SOURCE_LABELS = {
    SOURCE_SOCIAL: "自媒体整理",
    SOURCE_VIDEO: "视频站整理",
    SOURCE_WEB: "网页整理",
    SOURCE_MUSIC: "音乐采集",
    SOURCE_LIVE: "直播录制",
    SOURCE_COMPOSE: "视频生成",
    SOURCE_EBOOKS: "电子书内容",
}

MEDIA_PREFIX = "/api/data/media/"
THUMB_PREFIX = "/api/data/thumb/"


def _thumb_url(url: str) -> str:
    """本地封面改走缩略图端点；远端直链原样保留。

    列表一屏几十张封面，直接给原图要传几百 KB 一张；详情页的图片预览
    仍用原图（media_paths / 播放器），这里只收窄列表封面。
    """
    if url.startswith(MEDIA_PREFIX):
        return THUMB_PREFIX + url[len(MEDIA_PREFIX):]
    return url

TYPE_LABELS = {"video": "视频", "gallery": "图文", "article": "文章", "audio": "音频"}

PLATFORM_LABELS = {
    "dy": "抖音",
    "xhs": "小红书",
    "tt": "今日头条",
    "ks": "快手",
    "bili": "哔哩哔哩",
    "wb": "微博",
    "tieba": "贴吧",
    "zhihu": "知乎",
    "yt": "YouTube",
    "rdt": "Reddit",
    "bsy": "Bluesky",
    "dvt": "Dev.to",
    "mst": "Mastodon",
    "web": "网页",
    "ig": "Instagram",
    "x": "X",
    "tk": "TikTok",
    "fb": "Facebook",
    "feed": "RSS 订阅",
}

VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v", ".mkv", ".flv", ".ts", ".avi"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}

# 抖音图文作品的 aweme_type 是 68，其余数字都是视频
_DOUYIN_GALLERY_TYPES = {"68", "150", "2"}
# 头条的作品类型
_POST_TYPES = {
    "article": "article",
    "weitoutiao": "article",
    "micro": "article",
    "video": "video",
    "video_list": "video",
    "image_text": "gallery",
    "image_texts": "gallery",
    "gallery": "gallery",
}
# 小红书笔记的 note_type
_NOTE_TYPES = {"video": "video", "normal": "gallery", "image": "gallery"}
# 整理方式在批次名里的说法
_CRAWLER_TYPE_LABELS = {
    "search": "关键词整理",
    "detail": "详情整理",
    "creator": "创作者整理",
    "unknown": "其他整理",
}


# --------------------------------------------------------------------- 类型归一


def normalize_material_type(
    raw: dict, local_media: Optional[dict], media_urls: list[str]
) -> str:
    """把各平台五花八门的类型字段归一成 视频 / 图文 / 文章。"""
    post_type = str(
        raw.get("post_type") or raw.get("content_type") or raw.get("video_type") or ""
    ).strip().lower()
    if post_type:
        mapped = _POST_TYPES.get(post_type)
        if mapped:
            return mapped
        if "image" in post_type or "gallery" in post_type or "album" in post_type:
            return "gallery"
        if "video" in post_type or "play" in post_type:
            return "video"
        if "article" in post_type or "text" in post_type:
            return "article"

    aweme_type = raw.get("aweme_type")
    if aweme_type is not None:
        code = str(aweme_type).strip()
        if code in _DOUYIN_GALLERY_TYPES:
            return "gallery"
        if code.isdigit():
            return "video"

    note_type = str(raw.get("note_type") or raw.get("type") or "").strip().lower()
    if note_type:
        mapped = _NOTE_TYPES.get(note_type)
        if mapped:
            return mapped

    if local_media:
        if local_media.get("video"):
            return "video"
        if local_media.get("images"):
            return "gallery"

    if len(media_urls) >= 2:
        return "gallery"
    return "article"


def _type_by_extension(name: str) -> str:
    suffix = Path(name or "").suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    if suffix in IMAGE_EXTENSIONS:
        return "gallery"
    return "article"


# --------------------------------------------------------------------- 路径工具


def _within_root(root: Path, cleaned: str) -> Optional[Path]:
    """把相对路径按指定根目录解析，越界或非法返回 None。"""
    try:
        candidate = (root / cleaned).resolve()
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    return candidate


def resolve_material_path(relative_path: str) -> Path:
    """把素材相对路径解析成磁盘绝对路径，只允许落在数据目录内。

    调用方历史上有两套写法，这里都吃下：
    - 素材库的 ``local_path``：``data/dy/media/…``，相对数据根目录 ``DATA_HOME``；
    - 采集记录的 ``local_media[].path``：``dy/media/…``，相对 ``DATA_DIR``（= DATA_HOME/data）。
    按 DATA_HOME → DATA_DIR → REPO_ROOT 的顺序取第一个真实存在的；
    都不存在时回 DATA_HOME 下的解析结果，让上层照常报「不存在」。
    """
    cleaned = str(relative_path or "").strip().replace("\\", "/").lstrip("/")
    if not cleaned:
        raise HTTPException(status_code=400, detail="路径为空")

    home = paths.DATA_HOME.resolve()
    primary = _within_root(home, cleaned)
    if primary is None:
        raise HTTPException(status_code=400, detail="路径不在素材目录内")

    roots = [home]
    # 用 paths.DATA_DIR 现读：数据目录可以在运行时被改，模块级的 DATA_DIR 会变旧
    for extra in (paths.DATA_DIR.resolve(), paths.REPO_ROOT.resolve()):
        if extra not in roots:
            roots.append(extra)

    for root in roots:
        candidate = _within_root(root, cleaned)
        if candidate is not None and candidate.exists():
            return candidate
    return primary


def _material_dir(relative_path: str) -> str:
    """素材所在目录（相对数据根目录），用于「打开所在文件夹」。"""
    cleaned = str(relative_path or "").strip().replace("\\", "/")
    if not cleaned:
        return ""
    return cleaned.rsplit("/", 1)[0] if "/" in cleaned else ""


# --------------------------------------------------------------------- 素材汇总


def _platform_label(platform: str) -> str:
    return PLATFORM_LABELS.get(platform, platform)


def _host_of(url: str) -> str:
    if not url:
        return ""
    host = urlsplit(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _short_stamp(value: Any) -> str:
    """批次时间戳：同一次整理方式可能跑过多轮，标签里带时间才分得清。"""
    epoch = _iso_to_epoch(value)
    if epoch is None:
        return ""
    try:
        return datetime.fromtimestamp(epoch).strftime("%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def _batch_label(group: Optional[dict], platform_label: str) -> str:
    if not group:
        return platform_label
    queries = [
        str(item).strip()
        for item in (group.get("queries") or [])
        if str(item).strip() and len(str(item).strip()) <= 20
    ]
    parts: list[str] = []
    if queries:
        parts.append(" · ".join(queries[:2]))
    else:
        crawler_type = str(group.get("crawler_type") or "").strip()
        kind = _CRAWLER_TYPE_LABELS.get(crawler_type, "")
        if kind:
            parts.append(kind)
    stamp = _short_stamp(group.get("started_at"))
    if stamp:
        parts.append(stamp)
    if not parts:
        return platform_label
    return f"{platform_label} · {' · '.join(parts)}"


def _iso_to_epoch(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _published_at(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        # 整理记录里存的是秒，毫秒要折回来
        return number / 1000 if number > 1e11 else number
    return _iso_to_epoch(value)


def _social_collected_at(note: dict) -> Optional[float]:
    """笔记的整理入库时间。

    提取层落库时写的是 ``raw.last_modify_ts``（毫秒），这是「这条素材什么时候
    进到本机」的唯一凭据；作品发布时间是另一个量纲的事，混用会让素材库的
    「最新整理」排序看起来是乱的。老记录缺这个字段时退回发布时间。
    """
    raw = note.get("raw") or {}
    return (
        _published_at(raw.get("last_modify_ts"))
        or _published_at(note.get("last_modify_ts"))
        or _published_at(note.get("published_at"))
    )


def _material_time(material: dict) -> float:
    """素材的时间轴基准：整理/下载落库时间，缺失才退回作品发布时间。"""
    for key in ("collected_at", "published_at"):
        value = material.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return 0.0


def _publish_time(material: dict) -> float:
    """作品发布时间；缺失时退回整理/下载落库时间。"""
    value = material.get("published_at")
    if isinstance(value, (int, float)):
        return float(value)
    return _material_time(material)


_BATCH_BURST_GAP_SEC = 300.0


def _social_materials() -> list[dict]:
    """自媒体整理的笔记（含 RSS 订阅条目）。"""
    collected, groups = _collect_groups()
    media_index = _local_media_index()
    group_by_id = {str(group.get("id")): group for group in groups}
    # 自媒体素材是只读的采集结果，用户给它挂的分组单独存在下载服务里
    social_group_map = link_download_manager.social_group_map()

    materials: list[dict] = []
    for note in (collected.get("note") or {}).values():
        platform = str(note.get("platform") or "unknown")
        note_id = str(note.get("id") or "")
        raw = note.get("raw") or {}
        media_urls = [str(url) for url in (note.get("media") or []) if str(url).startswith("http")]
        local_media = media_index.get((platform, note_id))

        local_path = ""
        local_dir = ""
        cover_url = ""
        # 本机封面文件优先：平台直链带签名/防盗链，过期或跨域后浏览器就是灰块
        cover_local = ""
        cover_version = 0
        size = 0
        if local_media:
            video = local_media.get("video") or {}
            images = local_media.get("images") or []
            cover = local_media.get("cover") or {}
            if video.get("path"):
                local_path = "data/" + str(video["path"])
                size += int(video.get("size") or 0)
            elif images:
                local_path = "data/" + str(images[0].get("path") or "")
                size += int(images[0].get("size") or 0)
            elif cover.get("path"):
                local_path = "data/" + str(cover["path"])
            if cover.get("path"):
                cover_local = "data/" + str(cover["path"])
                # 直接给媒体端点的绝对 URL，_thumb_url 才能把它改写成缩略图地址
                cover_local = MEDIA_PREFIX + quote(str(cover["path"]).replace("\\", "/"), safe="/")
                cover_version = int(cover.get("version") or 0)
            if cover.get("url"):
                cover_url = str(cover["url"])
            elif images and images[0].get("url"):
                cover_url = str(images[0]["url"])
            local_dir = _material_dir(local_path)
        if not cover_url:
            for key in ("cover_url", "cover", "video_cover_url", "image_list", "note_download_url"):
                value = raw.get(key)
                if isinstance(value, str) and value.startswith("http"):
                    cover_url = value
                    break
                if isinstance(value, list) and value and str(value[0]).startswith("http"):
                    cover_url = str(value[0])
                    break
        if cover_local:
            # 有本地封面就走缩略图端点，不碰平台直链
            cover_url = cover_local
            if cover_version:
                # 文件被重采覆盖时 URL 跟着变，浏览器不会继续用旧封面
                cover_url = f"{cover_local}?v={cover_version}"
        elif str(local_path).lower().endswith((".mp4", ".mov", ".mkv", ".webm", ".m4v")):
            # 只有本地视频、没有封面文件：从视频抽一帧做封面（带缓存），
            # 远端签名直链过期后列表会整片灰块
            cover_url = (
                "/api/video-compose/clip-thumb?kind=material&ref="
                + quote(f"{SOURCE_SOCIAL}:{platform}:{note_id}", safe="")
            )
        elif cover_url.startswith("http"):
            # 本地无可用媒体：走本地封面缓存端点，服务端按需抓远端图落盘，不抛图床直链
            cover_url = cover_cache.cache_url(platform, note_id, cover_url)

        platform_label = _platform_label(platform)
        material_type = normalize_material_type(raw, local_media, media_urls)
        # 图文素材的每一张本地图都是正文，连被索引当作封面的那张也算进来；
        # 视频多出来的那张只是海报，给出去反而和播放器打架。
        # 重采生成的 cover.* 是首图的副本，图集里再算一遍就会多出一张重复图。
        media_paths: list[str] = []
        if material_type != "video" and local_media:
            cover_item = local_media.get("cover") or {}
            cover_name = Path(str(cover_item.get("path") or "")).stem.lower()
            generated_cover = bool(local_media.get("images")) and cover_name == "cover"
            local_items = list(local_media.get("images") or [])
            if not generated_cover:
                local_items.insert(0, cover_item)
            for item in local_items:
                relative = str(item.get("path") or "")
                candidate = f"data/{relative}" if relative else ""
                if candidate and candidate not in media_paths:
                    media_paths.append(candidate)
        # RSS 订阅与网页文章在导航里都挂在网页分组下，素材库按来源归到网页
        source = SOURCE_WEB if platform in ("feed", "web") else SOURCE_SOCIAL
        group = group_by_id.get(str(note.get("run_id") or ""))
        batch_id = str(note.get("run_id") or "")

        materials.append(
            {
                "id": f"{SOURCE_SOCIAL}:{platform}:{note_id}",
                "source": source,
                "platform": platform,
                "platform_label": platform_label,
                "type": material_type,
                "title": str(note.get("title") or note.get("desc") or "").strip()
                or f"{platform_label} 作品",
                "author": str(note.get("author") or ""),
                # 提取层留的匿名哈希：与收藏创作者对上时可恢复全名显示
                "creator_hash": str(raw.get("creator_hash") or "").strip().lower(),
                # 该平台能否按作品反查出作者（决定详情里给不给「关注」入口）
                "creator_resolvable": platform in RESOLVABLE_PLATFORMS,
                "url": str(note.get("url") or ""),
                "published_at": _published_at(note.get("published_at")),
                "collected_at": _social_collected_at(note),
                "batch_id": batch_id,
                "batch_label": _batch_label(group, platform_label),
                # 用户在社交内容页手动挂的分组；空串表示还没分组
                "group_id": social_group_map.get(f"{platform}:{note_id}", ""),
                "local": bool(local_path),
                "local_path": local_path,
                "local_dir": local_dir,
                "size": size or None,
                "cover": _thumb_url(cover_url),
                "media_count": len(media_urls),
                "media_paths": media_paths,
                "stats": {
                    "likes": int(note.get("likes") or 0),
                    "collected": int(note.get("collected") or 0),
                    "comments": int(note.get("comments") or 0),
                    "shares": int(note.get("shares") or 0),
                },
                "ref": {"kind": "note", "platform": platform, "id": note_id},
            }
        )
    return materials


def _download_materials(owned: dict[str, dict]) -> list[dict]:
    """视频站与网页整理的成品文件。

    ``owned`` 是按原始链接索引的已有素材：补下载/重新拉取生成的下载记录
    URL 命中时并回那条素材，不再单出一条一模一样的重复素材。
    """
    groups_by_id = {
        str(group.id): group for group in link_download_manager.list_groups().groups
    }
    materials: list[dict] = []
    seen_keys: set[str] = set()
    seen_paths: set[str] = set()
    claimed: set[int] = set()
    raw_by_id = {str(job.get("id")): job for job in link_download_manager.raw_jobs()}
    # 同一文件可能留下多条记录（先网页整理单集、后整季批量各下一次，或磁盘补录的
    # source=local 孤儿记录）。稳定排序把真实下载排前、补录排后，再按路径只收一条，
    # 否则素材库里同一个文件会出两张卡片。
    jobs = sorted(
        link_download_manager.list_jobs().jobs,
        key=lambda job: str(job.source or "") == "local",
    )
    for job in jobs:  # 新记录在前
        if job.status != "completed":
            continue
        path = str(job.path or "")
        # 音乐采集成品由 _music_materials 单独收录，历史遗留的误收记录不再进网页/视频来源
        if paths.is_music_download_path(path):
            continue
        url = str(job.url or "").strip()
        source = SOURCE_VIDEO if job.entry == "video" else SOURCE_WEB
        shared_platform = social_platform_of_url(url) if source == SOURCE_WEB else ""
        if shared_platform:
            # 手机端分享的作品链接在下载记录里同样是 entry="web"
            source = SOURCE_SOCIAL
        local_path = path if path.startswith("data/") else f"data/{path}" if path else ""
        local = False
        if local_path:
            try:
                local = resolve_material_path(local_path).exists()
            except HTTPException:
                local = False

        if local_path:
            if local_path in seen_paths:
                continue
            seen_paths.add(local_path)

        owner = owned.get(url) if url else None
        if owner is not None:
            # 成品归还原素材：缺文件的认领这份；视频已落盘的用重拉的
            # 高清成品顶替；图文已落盘的不动（重拉只产出单个文件）。
            # 同一素材只认领一次，重复的重拉记录里以最新那份为准
            if (
                local
                and id(owner) not in claimed
                and (not owner.get("local") or owner.get("type") == "video")
            ):
                owner["local"] = True
                owner["local_path"] = local_path
                owner["local_dir"] = _material_dir(local_path)
                owner["size"] = int(job.size or 0) or owner.get("size")
                claimed.add(id(owner))
            continue

        ep_idx = link_download_manager._extract_job_episode_num(
            {
                "title": job.title,
                "filename": job.filename,
                "quality": job.quality,
            }
        )
        raw_display_title = str(job.title or Path(str(job.filename or "")).stem or "").strip()
        if ep_idx is not None:
            raw_display_title = re.sub(r"\s*\(\d+\)$", "", raw_display_title).strip()

        # 同一网页（如短剧页 /p/3669?ep=0 或图集页）会解析并下载多集/多张不同成品，
        # 共享同一个 job.url，不能仅按 url 去重，而应结合本地路径或剧集集数去重。
        # 反过来，既没有分组也没有集号的独立链接（网页 / 视频站的单条下载）重复重拉时，
        # 每次的成品文件名都可能不同，只能按 url 收敛，否则素材库会多出一条一样的重复。
        if job.group_id and ep_idx is not None:
            dedup_key = f"ep::{job.group_id}::{ep_idx}"
        elif not job.group_id and ep_idx is None and url:
            dedup_key = f"url::{url}"
        else:
            dedup_key = local_path or (
                f"{url}::{job.filename or job.quality or job.title}" if url else ""
            )
        if dedup_key:
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

        group = groups_by_id.get(str(job.group_id or ""))
        group_name = str(getattr(group, "name", "") or "").strip()
        if source == SOURCE_VIDEO and group_name:
            platform_key = group_name
            platform_label = group_name
        elif source == SOURCE_SOCIAL and shared_platform:
            platform_key = shared_platform
            platform_label = _platform_label(shared_platform)
        else:
            host = _host_of(job.url)
            platform_key = host or source
            platform_label = host or SOURCE_LABELS[source]

        # 下载任务只有「什么时候下完的」，没有作品发布时间；老代码把这个时间塞进
        # published_at，导致素材库出现两种量纲混排。现在拆开：落库时间归 collected_at，
        # 发布时间留空（详情里不显示「发布」）。
        collected = _published_at(job.finished_at) or _published_at(job.created_at)
        # 封面一律走本机 /api/download/cover/{id}：端点内部先取本地副本，
        # 再带 Referer+代理抓远端缩略图落盘，抓不到从本地视频抽帧；不再把平台图床
        # 直链抛给浏览器（签名过期后就是灰块）。thumb=1 让路由缩成列表尺寸。
        cover_url = f"/api/download/cover/{job.id}?thumb=1"
        raw_job = raw_by_id.get(str(job.id)) or {}
        materials.append(
            {
                "id": f"{source}:{job.id}",
                "source": source,
                "platform": platform_key,
                "platform_label": platform_label,
                "type": _type_by_extension(job.filename or path),
                "title": raw_display_title or "未命名素材",
                # 反查过的作者写进了下载记录，素材库 / 发布页 / 视频生成都能搜到
                "author": str(raw_job.get("creator_nickname") or ""),
                "url": str(job.url or ""),
                "published_at": None,
                "collected_at": collected,
                "batch_id": str(job.group_id or ""),
                "batch_label": group_name
                or (_platform_label(shared_platform) if shared_platform else SOURCE_LABELS[source]),
                "episode_index": ep_idx,
                "local": local,
                "local_path": local_path if local else "",
                "local_dir": _material_dir(local_path),
                "size": int(job.size or 0) or None,
                "cover": cover_url,
                "media_count": 1,
                "media_paths": [],
                "stats": {"likes": 0, "collected": 0, "comments": 0, "shares": 0},
                "ref": {"kind": "download", "job_id": job.id, "entry": job.entry},
                # 自媒体链接下载的成品没有作者字段，但可以拿来源链接反查创作者
                "creator_resolvable": bool(shared_platform)
                and shared_platform in RESOLVABLE_PLATFORMS,
                # 反查过作者就会挂上，重新点「收藏创作者」不用再开浏览器
                "creator_id": str(raw_job.get("creator_id") or ""),
                "creator_hash": str(raw_job.get("creator_hash") or ""),
                "note_id": str(raw_job.get("note_id") or ""),
            }
        )
    return materials


def _music_materials() -> list[dict]:
    """已落盘的音乐成品。

    音乐采集有自己的音乐页，但下载好的歌同样属于「素材」；这里以磁盘上的
    成品为准并进来，清理下载记录不会让歌从素材库消失。
    """
    from music.service import music_manager

    materials: list[dict] = []
    for group in music_manager.library().get("groups", []):
        for track in group.get("tracks", []):
            audio = str(track.get("path") or "").replace("\\", "/").strip()
            if not audio:
                continue
            local_path = audio if audio.startswith("data/") else f"data/{audio}"
            cover_path = str(track.get("cover_path") or "").strip()
            remote_cover = str(track.get("cover") or "").strip()
            if cover_path:
                cover = f"/api/data/thumb/{quote(cover_path, safe='/')}"
            elif remote_cover:
                cover = f"/api/music/cover?u={quote(remote_cover, safe='')}"
            else:
                cover = ""
            platform_label = str(track.get("platform_label") or SOURCE_LABELS[SOURCE_MUSIC])
            artist = str(track.get("artist") or "")
            materials.append(
                {
                    "id": f"{SOURCE_MUSIC}:{local_path}",
                    "source": SOURCE_MUSIC,
                    "platform": str(track.get("platform") or ""),
                    "platform_label": platform_label,
                    "type": "audio",
                    "title": str(track.get("title") or Path(local_path).stem),
                    "author": artist,
                    "url": str(track.get("url") or ""),
                    "published_at": None,
                    "collected_at": _iso_to_epoch(track.get("collected_at")),
                    "batch_id": "",
                    "batch_label": artist or platform_label,
                    "episode_index": None,
                    "local": True,
                    "local_path": local_path,
                    "local_dir": _material_dir(local_path),
                    "size": int(track.get("size") or 0) or None,
                    "cover": cover,
                    "media_count": 1,
                    "media_paths": [],
                    "stats": {"likes": 0, "collected": 0, "comments": 0, "shares": 0},
                    "ref": {"kind": "music", "id": local_path},
                }
            )
    return materials


def _compose_materials() -> list[dict]:
    """视频生成的成品。

    合成有自己的「成品库」页签，但成品同样是素材；这里以任务记录和磁盘上的
    文件为准并进来，删除任务记录或文件后立即从素材库消失。
    """
    from ..services.video_compose import video_compose_manager

    materials: list[dict] = []
    for task in video_compose_manager.completed_materials():
        task_id = str(task.get("id") or "")
        output = str(task.get("output_path") or "")
        display = str(task.get("display_path") or output)
        if not task_id or not output:
            continue
        title = Path(output).stem
        materials.append(
            {
                "id": f"{SOURCE_COMPOSE}:{task_id}",
                "source": SOURCE_COMPOSE,
                "platform": SOURCE_COMPOSE,
                "platform_label": SOURCE_LABELS[SOURCE_COMPOSE],
                "type": "video",
                "title": title,
                "author": "",
                "url": "",
                "published_at": None,
                "collected_at": _iso_to_epoch(task.get("finished_at") or task.get("created_at")),
                "batch_id": "",
                "batch_label": SOURCE_LABELS[SOURCE_COMPOSE],
                "episode_index": None,
                "local": True,
                "local_path": display,
                "local_dir": display.rsplit("/", 1)[0] if "/" in display else "",
                "size": int(task.get("output_size") or 0) or None,
                "cover": str(task.get("thumb_url") or ""),
                "media_count": 1,
                "media_paths": [],
                "stats": {"likes": 0, "collected": 0, "comments": 0, "shares": 0},
                "ref": {
                    "kind": "compose",
                    "id": task_id,
                    "clips": int(task.get("clip_count") or 0),
                    "duration": float(task.get("duration") or 0),
                    "width": int(task.get("width") or 0),
                    "height": int(task.get("height") or 0),
                    "fps": float(task.get("fps") or 0),
                    "file_url": str(task.get("file_url") or ""),
                },
            }
        )
    return materials


def _signature_field(item: Any, name: str) -> Any:
    """下载任务在真实环境是 dict，测试替身可能是对象，两种都取得到。"""
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def _download_signature() -> tuple:
    """下载任务与分组的轻量指纹，任务状态/成品路径一有变化就让素材缓存失效。"""
    raw_jobs = link_download_manager._jobs
    raw_groups = link_download_manager._groups
    jobs = tuple(
        sorted(
            (
                str(_signature_field(job, "id") or ""),
                str(_signature_field(job, "status") or ""),
                str(_signature_field(job, "finished_at") or ""),
                int(_signature_field(job, "size") or 0),
                str(_signature_field(job, "path") or ""),
                str(_signature_field(job, "group_id") or ""),
                str(_signature_field(job, "title") or ""),
                str(_signature_field(job, "filename") or ""),
                str(_signature_field(job, "quality") or ""),
                str(_signature_field(job, "thumbnail") or ""),
            )
            for job in (raw_jobs.values() if isinstance(raw_jobs, dict) else raw_jobs)
        )
    )
    groups = tuple(
        sorted(
            (
                str(_signature_field(group, "id") or ""),
                str(_signature_field(group, "name") or ""),
            )
            for group in (
                raw_groups.values() if isinstance(raw_groups, dict) else raw_groups
            )
        )
    )
    return (jobs, groups)


def _live_signature() -> tuple:
    """录制记录的轻量指纹：新录完一条、定稿路径变了都要让素材缓存失效。

    直播录制不进 ``_base_materials()`` 的缓存体（现算），但如果指纹不含它，
    缓存命中期间新录的直播不会出现在素材库里。
    """
    try:
        records = live_session.recordings()
    except Exception:  # noqa: BLE001 - 记录读不了就当没有变化
        return ()
    return tuple(
        sorted(
            (
                str(item.get("session_id") or ""),
                str(item.get("merged_path") or ""),
                int(item.get("size") or 0),
                int(float(item.get("duration") or 0)),
            )
            for item in records
            if isinstance(item, dict)
        )
    )


# 社交记录 + 下载成品是「全量重建」，一次请求要为 1600+ 条素材拼字段、逐个
# stat 成品文件；把结果按数据签名缓存，命中时只做浅拷贝。音乐成品每次现算
# （走本地增量索引，毫秒级），不进这份缓存，下载/删除歌曲即时可见。
_MATERIALS_CACHE: dict[str, Any] = {"key": None, "items": []}
_MATERIALS_LOCK = threading.Lock()


def _live_materials() -> list[dict]:
    """直播录制 → 素材（docs/10 §7「素材入库」）。

    与 ``_download_materials()`` 同形，但**补上它缺的三样**：``author`` 用主播名、
    ``published_at`` 用开播时间、``creator_hash`` 用主播 ID 的匿名哈希并登记到
    ``creator_hash_map``，否则素材库里的作者名解析会断链。
    """
    try:
        records = live_session.recordings()
    except Exception:  # noqa: BLE001 - 会话记录读不了不能拖垮素材库
        return []

    materials: list[dict] = []
    seen_keys: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            continue
        session_id = str(record.get("session_id") or "").strip()
        platform = str(record.get("platform") or "").strip()
        room_id = str(record.get("room_id") or "").strip()
        if not session_id or not platform or not room_id:
            continue
        started = float(record.get("live_started_at") or 0)
        dedup = f"live::{platform}::{normalize_room_key(platform, room_id)}::{int(started)}"
        if dedup in seen_keys:
            continue
        seen_keys.add(dedup)

        merged = str(record.get("merged_path") or "")
        path = Path(merged) if merged else None
        # 空壳 mp4（concat 失败留下的 8 字节）不算落盘，否则卡片显示「已落盘」但打不开
        exists = live_session.is_usable_media(path)
        local_path = ""
        if exists and path is not None:
            try:
                # 与下载成品同形：``data/live/records/xxx.mp4``，相对项目根；
                # 现读 paths.DATA_DIR，数据目录运行时改过也不会算错前缀
                local_path = "data/" + path.relative_to(paths.DATA_DIR).as_posix()
            except ValueError:
                local_path = str(path)

        anchor_id = str(record.get("anchor_id") or "").strip()
        creator_hash = anonymize_user_id(anchor_id) if anchor_id else ""
        if creator_hash and anchor_id:
            try:
                creator_hash_map.remember(platform, anchor_id, creator_hash)
            except Exception:  # noqa: BLE001 - 登记失败不影响素材落库
                pass

        anchor_name = str(record.get("anchor_name") or "").strip()
        title = str(record.get("title") or "").strip()
        platform_label = live_sites.PLATFORM_NAMES.get(platform, platform)
        duration = float(record.get("duration") or 0)
        materials.append(
            {
                "id": f"live:{session_id}",
                "source": SOURCE_LIVE,
                "platform": platform,
                "platform_label": platform_label,
                "type": "video",
                "title": title or f"{platform_label} 直播录制 {session_id[:6]}",
                "author": anchor_name,
                "url": "",
                "published_at": _published_at(started) if started else None,
                "collected_at": _published_at(started) if started else None,
                "batch_id": "",
                "batch_label": SOURCE_LABELS[SOURCE_LIVE],
                "episode_index": None,
                "local": exists,
                "local_path": local_path,
                "local_dir": _material_dir(local_path),
                "size": int(record.get("size") or 0) or None,
                "cover": "",
                "media_count": 1,
                "media_paths": [],
                "stats": {"likes": 0, "collected": 0, "comments": 0, "shares": 0},
                "ref": {
                    "kind": "live",
                    "session_id": session_id,
                    "room_id": room_id,
                    "platform": platform,
                },
                "creator_hash": creator_hash,
                "creator_resolvable": bool(creator_hash),
                "live": {
                    "room_id": room_id,
                    "platform": platform,
                    "session_id": session_id,
                    "duration": duration,
                    "segments": int(record.get("segments") or 0),
                    "protocol": str(record.get("protocol") or ""),
                },
            }
        )
    return materials


def _base_materials() -> list[dict]:
    key = (_data_signature(), _media_signature(), _download_signature(), _live_signature())
    if _MATERIALS_CACHE["key"] == key:
        return _MATERIALS_CACHE["items"]
    with _MATERIALS_LOCK:
        if _MATERIALS_CACHE["key"] == key:
            return _MATERIALS_CACHE["items"]
        materials = _social_materials()
        owned: dict[str, dict] = {}
        for item in materials:
            url = str(item.get("url") or "").strip()
            if url:
                owned.setdefault(url, item)
        materials.extend(_download_materials(owned))
        _MATERIALS_CACHE["key"] = key
        _MATERIALS_CACHE["items"] = materials
        return materials


def _ebook_materials() -> list[dict]:
    """电子书书架 → 素材。"""
    from ..services import ebook_store

    try:
        books = ebook_store.list_books(page=1, page_size=5000).get("items") or []
    except Exception:
        return []

    materials: list[dict] = []
    for book in books:
        book_id = str(book.get("id") or "")
        if not book_id:
            continue
        fmt = str(book.get("format") or "epub")
        rel_path = str(book.get("file_path") or "")
        display = f"data/ebooks/{rel_path}" if rel_path else ""
        materials.append(
            {
                "id": f"{SOURCE_EBOOKS}:{book_id}",
                "source": SOURCE_EBOOKS,
                "platform": fmt,
                "platform_label": fmt.upper(),
                "type": "article",
                "title": str(book.get("title") or "未命名电子书"),
                "author": str(book.get("author") or ""),
                "url": str(book.get("source_url") or ""),
                "published_at": None,
                "collected_at": _iso_to_epoch(book.get("created_at")),
                "batch_id": "",
                "batch_label": SOURCE_LABELS[SOURCE_EBOOKS],
                "episode_index": None,
                "local": True,
                "local_path": display,
                "local_dir": display.rsplit("/", 1)[0] if "/" in display else "",
                "size": int(book.get("file_size") or 0) or None,
                "cover": str(book.get("cover_url") or ""),
                "media_count": 1,
                "media_paths": [],
                "stats": {"likes": 0, "collected": 0, "comments": 0, "shares": 0},
                "ref": {
                    "kind": "ebooks",
                    "id": book_id,
                    "format": fmt,
                    "percent": float((book.get("progress") or {}).get("percent") or 0.0),
                    "file_url": str(book.get("file_url") or ""),
                    "download_url": str(book.get("download_url") or ""),
                },
            }
        )
    return materials


_COLLECT_CACHE_TTL = 5.0
_COLLECT_CACHE: dict[str, object] = {"key": None, "ts": 0.0, "items": []}


def invalidate_materials_cache() -> None:
    """素材增删改/隐藏/封面刷新后立即清缓存，避免短 TTL 内看到旧数据。"""
    _COLLECT_CACHE["key"] = None
    _COLLECT_CACHE["ts"] = 0.0
    _COLLECT_CACHE["items"] = []


def collect_materials() -> list[dict]:
    """七类来源的素材汇总（带签名校验 + 短 TTL 缓存，翻页与筛选免重复扫盘）。"""
    import time as _time
    import paths as _paths

    cache_key = (
        _data_signature(),
        _media_signature(),
        _download_signature(),
        _live_signature(),
        str(_paths.DATA_DIR),
        str(_paths.RUNTIME_DIR),
        id(_base_materials),
        id(_social_materials),
        id(_download_materials),
        id(_music_materials),
        id(_live_materials),
        id(_compose_materials),
        id(_ebook_materials),
    )
    now = _time.monotonic()
    if (
        _COLLECT_CACHE["key"] == cache_key
        and now - float(_COLLECT_CACHE["ts"] or 0.0) <= _COLLECT_CACHE_TTL
    ):
        return [dict(item) for item in _COLLECT_CACHE["items"]]  # type: ignore[union-attr]

    # 调用方会就地写 hidden / author / local 等字段，返回浅拷贝保护缓存模板
    from ..services import library_extensions

    materials = [dict(item) for item in _base_materials()]
    materials.extend(_music_materials())
    materials.extend(_live_materials())
    materials.extend(_compose_materials())
    materials.extend(_ebook_materials())
    materials.extend(library_extensions.get_local_import_materials())
    tag_map = library_extensions.load_tags_map()
    for item in materials:
        iid = str(item.get("id") or "")
        if iid and iid in tag_map:
            item["tags"] = tag_map[iid]
        elif "tags" not in item:
            item["tags"] = []
    _COLLECT_CACHE["key"] = cache_key
    _COLLECT_CACHE["ts"] = now
    _COLLECT_CACHE["items"] = [dict(item) for item in materials]
    return materials


def _creator_full_names() -> dict[str, str]:
    """收藏的创作者：creator_hash -> 原始昵称。

    历史素材在提取层已把昵称脱敏、全名从未落库；但收藏创作者存的是全名
    且带同一个匿名哈希，对上即可把素材库里的作者名恢复成全名显示。
    每次请求现读收藏文件（不缓存），收藏/取关立即生效。
    """
    return {
        hash_value: str(entry.get("nickname") or "")
        for hash_value, entry in _creator_index().items()
    }


def _creator_index() -> dict[str, dict]:
    """收藏的创作者：creator_hash -> {nickname, creator_id}。

    素材只带匿名哈希，光有昵称没法跳「创作者作品」和「关注」，
    所以顺带把 creator_id 也带出来，让详情弹窗能直接用。
    """
    try:
        favorites = creator_favorites.load_favorites()
    except Exception:  # noqa: BLE001 - 收藏文件读不了不能拖垮素材库
        return {}
    mapping: dict[str, dict] = {}
    for item in favorites:
        hash_value = str(item.get("creator_hash") or "").strip().lower()
        if not hash_value:
            continue
        mapping.setdefault(
            hash_value,
            {
                "nickname": str(item.get("nickname") or "").strip(),
                "creator_id": str(item.get("creator_id") or "").strip(),
            },
        )
    return mapping


def _apply_creator_full_names(materials: list[dict]) -> None:
    """把与收藏创作者哈希一致的脱敏作者名替换为全名（就地处、不进缓存）。"""
    index = _creator_index()
    if not index:
        return
    for material in materials:
        entry = index.get(str(material.get("creator_hash") or ""))
        if not entry:
            continue
        if entry.get("nickname"):
            material["author"] = entry["nickname"]
        if entry.get("creator_id"):
            material["creator_id"] = entry["creator_id"]



class CreatorResolveResult(BaseModel):
    platform: str
    creator_id: str
    nickname: str = ""
    unique_id: str = ""
    avatar: str = ""
    creator_hash: str = ""
    source: str = ""
    note_id: str = ""
    favorited: bool = False


def _link_resolved_creator(note: str, creator: dict, job_id: str = "") -> None:
    """把反查到的作者写回下载记录，已采集才能统计到这份成品。"""
    if not str((creator or {}).get("creator_id") or "").strip():
        return
    resolved_note = str((creator or {}).get("note_id") or "").strip()
    target = str(job_id or "").strip()
    if target:
        link_download_manager.link_creator(target, creator, resolved_note)
        return
    norm = str(note or "").strip().rstrip("/")
    if not norm:
        return
    for job in link_download_manager.raw_jobs():
        if str(job.get("url") or "").strip().rstrip("/") != norm:
            continue
        link_download_manager.link_creator(
            str(job.get("id") or ""), creator, resolved_note
        )
        break


@router.get("/creators/resolve", response_model=CreatorResolveResult)
async def resolve_material_creator(
    platform: str = Query(..., min_length=1),
    note: str = Query(..., min_length=1, max_length=256),
    creator_hash: str = Query("", max_length=64),
    job_id: str = Query("", max_length=64),
):
    """按作品反查出创作者，供素材详情里的「关注 / 查看作品」使用。

    先查已收藏创作者（哈希命中就返回，不发任何网络请求）；没命中才回抖音读
    作品详情。这一步会开有头浏览器，所以整理任务在跑时直接拒绝，避免抢登录态。
    """
    platform = str(platform or "").strip().lower()
    if platform not in RESOLVABLE_PLATFORMS:
        raise HTTPException(status_code=400, detail="该平台暂不支持按作品解析创作者")

    hash_value = str(creator_hash or "").strip().lower()
    index = _creator_index()
    if hash_value and hash_value in index:
        entry = index[hash_value]
        creator = {
            "platform": platform,
            "creator_id": entry["creator_id"],
            "nickname": entry.get("nickname") or "",
            "creator_hash": hash_value,
            "source": f"https://www.douyin.com/user/{entry['creator_id']}",
        }
        _link_resolved_creator(note, creator, job_id)
        return CreatorResolveResult(favorited=True, **creator)

    if crawler_manager.is_running("dy"):
        raise HTTPException(
            status_code=409,
            detail="抖音整理正在运行，请先停止任务再读取创作者",
        )
    try:
        creator = await douyin_resolver.resolve_douyin_creator_from_note(note)
    except douyin_resolver.CreatorResolveError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ResolverUnavailable as exc:
        raise HTTPException(status_code=resolver_status_code(exc), detail=str(exc)) from exc

    resolved_hash = str(creator.get("creator_hash") or "").lower()
    favorited = bool(resolved_hash and resolved_hash in index)
    if not favorited and creator.get("creator_id"):
        favorited = any(
            str(item.get("creator_id") or "") == creator["creator_id"]
            for item in creator_favorites.load_favorites()
        )
    _link_resolved_creator(note, creator, job_id)
    return CreatorResolveResult(favorited=favorited, **creator)


class CoverRefreshRequest(BaseModel):
    platform: str = Field(..., min_length=1, max_length=16)
    note_id: str = Field(..., min_length=1, max_length=128)


class CoverRefreshResult(BaseModel):
    platform: str
    note_id: str
    cover: str
    path: str
    size: int
    version: int


@router.post("/refresh-cover", response_model=CoverRefreshResult)
async def refresh_material_cover(payload: CoverRefreshRequest):
    """只重新采集这条作品的封面并原地替换，不重下视频。

    与整理任务共用一份抖音登录态，整理在跑时直接拒绝，避免两个浏览器抢同一个
    profile；没有本地媒体目录也就没有地方落封面，先去补下载。
    """
    platform = str(payload.platform or "").strip().lower()
    if platform not in RESOLVABLE_PLATFORMS:
        raise HTTPException(status_code=400, detail="该平台暂不支持重新采集封面")
    note_id = str(payload.note_id or "").strip()
    media = _local_media_index().get((platform, note_id)) or {}
    # 图集作品没有视频也没有 cover.* 文件，从首图反推目录即可落新封面
    local_file = str(
        (media.get("cover") or {}).get("path")
        or (media.get("video") or {}).get("path")
        or ((media.get("images") or [{}])[0] or {}).get("path")
        or ""
    )
    dir_rel = local_file.rsplit("/", 1)[0] if "/" in local_file else ""
    if not dir_rel:
        raise HTTPException(
            status_code=409,
            detail="这条素材还没有本地媒体目录，请先重新整理下载",
        )
    if crawler_manager.is_running("dy"):
        raise HTTPException(
            status_code=409,
            detail="抖音整理正在运行，请先停止任务再重新采集封面",
        )
    try:
        result = await douyin_resolver.refresh_douyin_cover(note_id, DATA_DIR / dir_rel)
    except douyin_resolver.CoverRefreshError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ResolverUnavailable as exc:
        raise HTTPException(status_code=resolver_status_code(exc), detail=str(exc)) from exc

    path = f"{dir_rel}/{result['file']}"
    # 版本号进 URL：文件名可能不变，不换 URL 浏览器会继续用缓存里的旧封面
    cover = f"{_thumb_url(MEDIA_PREFIX + quote(path, safe='/'))}?v={result['version']}"
    invalidate_materials_cache()
    return CoverRefreshResult(
        platform=platform,
        note_id=note_id,
        cover=cover,
        path=path,
        size=int(result["size"]),
        version=int(result["version"]),
    )



# --------------------------------------------------------------------- 筛选统计


def _is_material_favorited(material: dict, fav_pairs: set[tuple[str, str]], fav_ids: set[str]) -> bool:
    ref = material.get("ref") or {}
    ref_id = str(ref.get("id") or ref.get("job_id") or "").strip()
    if not ref_id:
        return False
    ref_plat = str(ref.get("platform") or material.get("platform") or "").strip()
    return (ref_plat, ref_id) in fav_pairs or ref_id in fav_ids


def _material_duration_sec(material: dict) -> Optional[float]:
    dur = material.get("duration")
    if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur > 0:
        return float(dur)
    dur_ms = material.get("duration_ms")
    if isinstance(dur_ms, (int, float)) and not isinstance(dur_ms, bool) and dur_ms > 0:
        return float(dur_ms) / 1000.0
    return None


def _is_broken_local(material: dict) -> bool:
    """判断标记为本地已落盘的素材，其磁盘文件是否已经丢失。"""
    if not material.get("local"):
        return False
    local_path = str(material.get("local_path") or "").strip()
    if not local_path:
        return False
    resolved = resolve_material_path(local_path)
    return resolved is None or not resolved.exists()


def _matches(
    material: dict,
    filters: dict,
    exclude: str = "",
) -> bool:
    """判断素材是否命中筛选条件；exclude 里的维度不参与判断（用于分面计数）。"""
    if exclude != "hidden" and filters.get("hidden") == "hide":
        if material["id"] in filters.get("hidden_ids", set()):
            return False
    if filters.get("hidden") == "show" and material["id"] not in filters.get("hidden_ids", set()):
        return False
    fav_filter = filters.get("favorited") or "all"
    if exclude != "favorited" and fav_filter != "all":
        is_fav = _is_material_favorited(
            material,
            filters.get("fav_pairs", set()),
            filters.get("fav_ids", set()),
        )
        if fav_filter == "yes" and not is_fav:
            return False
        if fav_filter == "no" and is_fav:
            return False
    if exclude != "source" and filters["source"] != "all" and material["source"] != filters["source"]:
        return False
    if (
        exclude != "platform"
        and filters["platform"] != "all"
        and material["platform"] != filters["platform"]
    ):
        return False
    if exclude != "type" and filters["type"] != "all" and material["type"] != filters["type"]:
        return False
    if exclude != "local" and filters["local"] != "all":
        if filters["local"] == "yes" and not material["local"]:
            return False
        if filters["local"] == "no" and material["local"]:
            return False
    if exclude != "broken" and filters.get("broken") == "yes":
        if not _is_broken_local(material):
            return False
    col_ids = filters.get("collection_ids")
    if exclude != "collection" and col_ids is not None:
        if str(material.get("id") or "") not in col_ids:
            return False
    tag_val = filters.get("tag") or "all"
    if exclude != "tag" and tag_val != "all":
        if tag_val not in (material.get("tags") or []):
            return False
    min_dur = filters.get("min_duration")
    max_dur = filters.get("max_duration")
    if min_dur is not None or max_dur is not None:
        dur_sec = _material_duration_sec(material)
        if dur_sec is None:
            return False
        if min_dur is not None and dur_sec < min_dur:
            return False
        if max_dur is not None and dur_sec > max_dur:
            return False
    min_size = filters.get("min_size")
    max_size = filters.get("max_size")
    if min_size is not None or max_size is not None:
        fsize = material.get("size")
        if not isinstance(fsize, (int, float)) or isinstance(fsize, bool):
            return False
        if min_size is not None and fsize < min_size:
            return False
        if max_size is not None and fsize > max_size:
            return False
    if exclude != "batch" and filters["batch"] != "all" and material["batch_id"] != filters["batch"]:
        return False
    author = filters.get("author") or "all"
    if exclude != "author" and author != "all" and str(material.get("author") or "") != author:
        return False
    since = filters.get("since")
    until = filters.get("until")
    # 时间筛选按落库时间：列表头就叫「整理时间」，用发布时间会把刚采到但发布很早的
    # 素材筛掉/放进来，和用户看到的列不是一回事
    collected = _material_time(material)
    if since is not None and collected < since:
        return False
    if until is not None and collected > until:
        return False
    keyword = filters.get("keyword") or ""
    if keyword:
        haystack = " ".join(
            str(material.get(key) or "")
            for key in (
                "title",
                "author",
                "url",
                "platform_label",
                "batch_label",
                "desc",
                "excerpt",
                "summary",
                "subtitle_text",
            )
        ).lower()
        # 空格分隔的多个词要求全部命中，与前端 matchesQuery 的 AND 语义一致
        if not all(word in haystack for word in str(keyword).split()):
            return False
    local_path = filters.get("local_path") or ""
    if local_path and str(material.get("local_path") or "") != local_path:
        return False
    return True


_EP_PREFIX_RE = re.compile(
    r"[\s\-_·]*第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[集期话回章节].*$"
)


def _series_group_key(material: dict) -> str:
    """同一剧集的分组键：优先用批次号，其次用去掉「第 N 集」后的剧名。"""
    bid = str(material.get("batch_id") or "").strip()
    if bid:
        return f"batch::{bid}"
    if material.get("episode_index") is not None:
        raw_t = str(material.get("title") or "").strip()
        prefix = _EP_PREFIX_RE.sub("", raw_t).strip()
        if prefix:
            return f"series::{prefix}"
    return ""


def sorted_materials(materials: list[dict], sort: str = "time") -> list[dict]:
    """素材排序的公共入口。

    发布页的候选作品必须和素材库用同一套顺序（默认「最新整理」），
    否则同一批素材在两个页面里的排列对不上。
    """
    return _sorted_materials(materials, sort)


def _sorted_materials(materials: list[dict], sort: str) -> list[dict]:
    def size(material: dict) -> int:
        value = material.get("size")
        return int(value) if isinstance(value, int) else 0

    def likes(material: dict) -> int:
        return int((material.get("stats") or {}).get("likes") or 0)

    if sort == "published":
        return sorted(
            materials,
            key=lambda m: (-_publish_time(m), -_material_time(m), str(m.get("id") or "")),
        )
    if sort == "likes":
        return sorted(materials, key=likes, reverse=True)
    if sort == "size":
        return sorted(materials, key=size, reverse=True)
    # sort=time 对应界面上的「最新采集」：
    # 1. 多集短剧/分集视频：同一剧集分组整体按该组最新采集时间排前，组内按集数正序排列。
    # 2. 创作者批量采集（同 batch_id + platform + creator，采集时间间隔 <= _BATCH_BURST_GAP_SEC）：
    #    平台接口按「最新→最老」逐页抓，导致最老作品最后落库、collected_at 最大。
    #    这里把同一次连续采集聚成一个簇，簇整体按簇内最大采集时间排前，簇内按发布时间倒序。

    group_max_time: dict[str, float] = {}
    group_has_episodes: set[str] = set()
    for item in materials:
        gkey = _series_group_key(item)
        if not gkey:
            continue
        t = _material_time(item)
        if t > group_max_time.get(gkey, 0.0):
            group_max_time[gkey] = t
        if item.get("episode_index") is not None:
            group_has_episodes.add(gkey)

    burst_buckets: dict[tuple[str, str, str], list[dict]] = {}
    for item in materials:
        gkey = _series_group_key(item)
        if gkey and gkey in group_has_episodes:
            continue
        bid = str(item.get("batch_id") or "").strip()
        creator_key = str(item.get("creator_hash") or item.get("author") or "").strip().lower()
        if not bid or not creator_key:
            continue
        platform = str(item.get("platform") or "").strip().lower()
        burst_buckets.setdefault((bid, platform, creator_key), []).append(item)

    item_burst_info: dict[int, tuple[float, str]] = {}
    for (bid, platform, creator_key), bucket in burst_buckets.items():
        if len(bucket) < 2:
            continue
        ordered = sorted(bucket, key=_material_time)
        clusters: list[list[dict]] = []
        current: list[dict] = [ordered[0]]
        prev_t = _material_time(ordered[0])
        for x in ordered[1:]:
            curr_t = _material_time(x)
            if curr_t - prev_t > _BATCH_BURST_GAP_SEC:
                clusters.append(current)
                current = [x]
            else:
                current.append(x)
            prev_t = curr_t
        clusters.append(current)
        for idx, cluster in enumerate(clusters):
            if len(cluster) < 2:
                continue
            anchor = max(_material_time(x) for x in cluster)
            ckey = f"burst::{bid}::{platform}::{creator_key}::{idx}"
            for x in cluster:
                item_burst_info[id(x)] = (anchor, ckey)

    def _time_and_episode_key(material: dict) -> tuple[float, str, int, int, float, str]:
        gkey = _series_group_key(material)
        ep = material.get("episode_index")
        if gkey and gkey in group_has_episodes:
            anchor_time = group_max_time.get(gkey, _material_time(material))
            has_ep_rank = 0 if isinstance(ep, int) else 1
            ep_num = int(ep) if isinstance(ep, int) else 999999
            return (-anchor_time, gkey, has_ep_rank, ep_num, 0.0, str(material.get("title") or ""))
        burst = item_burst_info.get(id(material))
        if burst is not None:
            cluster_anchor, cluster_key = burst
            return (-cluster_anchor, cluster_key, 0, 0, -_publish_time(material), str(material.get("id") or ""))
        return (-_material_time(material), "", 0, 0, -_publish_time(material), str(material.get("id") or ""))

    return sorted(materials, key=_time_and_episode_key)


def _facets(materials: list[dict], filters: dict) -> dict:
    """分类计数：每个维度按「排除自己」的口径算，选中一类后别的维度照样能选。"""

    def subset(exclude: str) -> list[dict]:
        return [item for item in materials if _matches(item, filters, exclude=exclude)]

    sources = {name: 0 for name in SOURCES}
    for item in subset("source"):
        sources[item["source"]] = sources.get(item["source"], 0) + 1

    # 平台树只显示定义过的平台：自媒体按平台码清单顺序，视频站（用户建的
    # 视频站分组名）排在自媒体之后；网页 host、RSS 等未定义来源不上树
    platform_order = {
        "dy": 0, "tt": 1, "ks": 2, "bili": 3, "xhs": 4, "wb": 5,
        "tieba": 6, "zhihu": 7, "yt": 8, "tk": 9, "fb": 10, "x": 11, "ig": 12,
        "qq": 13, "soda": 14, "netease": 15, "kugou": 16, "kuwo": 17,
    }
    platforms: dict[str, dict] = {}
    # 平台分面按「排除自身维度」口径：跟随来源/创作者等筛选收窄（选中自媒体后
    # 不再出现视频站分组），但选中某个平台时其余平台照样可见
    for item in subset("platform"):
        entry = platforms.setdefault(
            item["platform"],
            {
                "key": item["platform"],
                "label": item["platform_label"],
                "count": 0,
                "sources": set(),
            },
        )
        entry["count"] += 1
        entry["sources"].add(item["source"])

    defined: list[dict] = []
    video_site: list[dict] = []
    for entry in platforms.values():
        # 注意不要把外层的 sources 计数字典遮蔽掉（曾因此导致按来源计数全 0）
        entry_sources = entry.pop("sources")
        if entry["key"] in platform_order:
            entry["order"] = platform_order[entry["key"]]
            defined.append(entry)
        elif entry_sources == {SOURCE_VIDEO}:
            video_site.append(entry)
        # 其余（网页 host、RSS、混源未知键）不上树
    defined.sort(key=lambda item: item.pop("order"))
    for entry in video_site:
        entry.pop("sources", None)
    video_site.sort(key=lambda item: -item["count"])
    platform_facets = defined + video_site

    types = {"video": 0, "gallery": 0, "article": 0, "audio": 0}
    for item in subset("type"):
        types[item["type"]] = types.get(item["type"], 0) + 1

    # 创作者清单：自媒体素材的 author 非空去重，按计数降序（创作者下拉用）
    creators: dict[str, int] = {}
    for item in subset("author"):
        name = str(item.get("author") or "").strip()
        if item["source"] == SOURCE_SOCIAL and name:
            creators[name] = creators.get(name, 0) + 1
    creator_facets = [
        {"name": name, "count": count}
        for name, count in sorted(creators.items(), key=lambda pair: -pair[1])
    ]

    batches: dict[str, dict] = {}
    for item in subset("batch"):
        batch_id = item["batch_id"]
        if not batch_id:
            continue
        entry = batches.setdefault(
            batch_id,
            {
                "id": batch_id,
                "label": item["batch_label"],
                "source": item["source"],
                "count": 0,
            },
        )
        entry["count"] += 1

    local = {"yes": 0, "no": 0}
    for item in subset("local"):
        local["yes" if item["local"] else "no"] += 1

    tags_count: dict[str, int] = {}
    for item in subset("tag"):
        for tg in item.get("tags") or []:
            if tg:
                tags_count[tg] = tags_count.get(tg, 0) + 1
    tag_facets = [
        {"name": name, "count": count}
        for name, count in sorted(tags_count.items(), key=lambda pair: -pair[1])
    ]

    return {
        "sources": sources,
        "platforms": platform_facets,
        "types": types,
        "creators": creator_facets,
        "batches": sorted(batches.values(), key=lambda item: -item["count"]),
        "local": local,
        "tags": tag_facets,
    }


def _summary(materials: list[dict]) -> dict:
    types = {"video": 0, "gallery": 0, "article": 0, "audio": 0}
    sources = {name: 0 for name in SOURCES}
    local_count = 0
    platforms = set()
    batches = set()
    for material in materials:
        types[material["type"]] = types.get(material["type"], 0) + 1
        sources[material["source"]] = sources.get(material["source"], 0) + 1
        platforms.add(material["platform"])
        if material["batch_id"]:
            batches.add(material["batch_id"])
        if material["local"]:
            local_count += 1
    return {
        "total": len(materials),
        "sources": sources,
        "types": types,
        "local": local_count,
        "platform_count": len(platforms),
        "batch_count": len(batches),
    }


# --------------------------------------------------------------------- 隐藏


def _hidden_path() -> Path:
    return DATA_DIR / ".runtime" / "hidden_materials.json"


def _load_hidden() -> dict[str, dict]:
    path = _hidden_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def hidden_material_ids() -> set[str]:
    """被隐藏的素材 id。

    素材库列表靠它过滤；视频生成与发布直接读 ``collect_materials()``，
    也要按同一份清单剔除，否则隐藏了还能在那边被选中去合成 / 发布。
    """
    return set(_load_hidden().keys())


def _save_hidden(mapping: dict[str, dict]) -> None:
    path = _hidden_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


class HideRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)
    hidden: bool = True


@router.post("/hide")
async def hide_materials(payload: HideRequest):
    """批量隐藏/取消隐藏素材；隐藏只影响素材库列表，记录与文件都保持不动。"""
    mapping = _load_hidden()
    now = datetime.now().isoformat(timespec="seconds")
    changed = 0
    for material_id in payload.ids:
        if payload.hidden:
            if material_id not in mapping:
                mapping[material_id] = {"hidden_at": now}
                changed += 1
        elif mapping.pop(material_id, None) is not None:
            changed += 1
    if changed:
        _save_hidden(mapping)
        invalidate_materials_cache()
        try:
            from .companion import notify_vault_changed

            notify_vault_changed(payload.ids if payload.hidden else [])
        except Exception:
            pass
    return {"changed": changed, "hidden_total": len(mapping)}


@router.get("/hidden")
async def list_hidden():
    return {"ids": sorted(_load_hidden().keys())}


# --------------------------------------------------------------------- 接口


def _build_note_detail_content(
    platform: str, note_id: str, item: dict, raw: dict
) -> tuple[str, list[str]]:
    """构建文章/图文笔记的 Markdown 正文与图片列表（兼容 web/feed/tt/zhihu/wb/tieba 等全平台字段）。"""
    media_index = _local_media_index()
    local_media = media_index.get((platform, note_id)) or {}

    # 1. 收集图片列表（优先使用已落盘的本地图片 URL，避免平台 CDN 防盗链裂图）
    images: list[str] = []
    if not local_media.get("video"):
        cover_url = str((local_media.get("cover") or {}).get("url") or "").strip()
        if cover_url:
            images.append(cover_url)
    for img in local_media.get("images") or []:
        url = str((img or {}).get("url") or "").strip()
        if url and url not in images:
            images.append(url)
    if not images:
        raw_img_list = raw.get("image_list")
        if isinstance(raw_img_list, list):
            for u in raw_img_list:
                u_str = str(u or "").strip()
                if u_str.startswith(("http://", "https://", "/api/")) and u_str not in images:
                    images.append(u_str)
        elif isinstance(raw_img_list, str) and raw_img_list.strip():
            for u in raw_img_list.split(","):
                u_str = u.strip()
                if u_str.startswith(("http://", "https://", "/api/")) and u_str not in images:
                    images.append(u_str)
        for u in item.get("media") or []:
            u_str = str(u or "").strip()
            if u_str.startswith(("http://", "https://", "/api/")) and u_str not in images:
                images.append(u_str)
        cover_raw = str(raw.get("cover_url") or raw.get("cover") or "").strip()
        if cover_raw.startswith(("http://", "https://", "/api/")) and cover_raw not in images:
            images.append(cover_raw)

    # 2. 如果已有现成的 content_markdown（如 web 网页正文提取），直接返回
    markdown = str(raw.get("content_markdown") or "").strip()
    if markdown:
        return markdown, images

    # 2.5 有序图文块（头条文章）：按采集时的 DOM 顺序还原「文字—图片—文字」，
    #     否则配图只能全堆到文末。老记录没有这个字段，继续走下面的兜底逻辑。
    blocks = raw.get("body_blocks")
    if isinstance(blocks, list) and blocks:
        local_images = [
            str((img or {}).get("url") or "").strip()
            for img in (local_media.get("images") or [])
        ]
        local_images = [url for url in local_images if url]
        remote_total = sum(
            1
            for block in blocks
            if isinstance(block, dict) and str(block.get("kind") or "") == "image"
        )
        # 本地图按 001/002… 落盘，顺序与 body_images 一致。数量对得上才按下标换成
        # 本地地址（离线也能看），对不上就老实用远端地址，避免张冠李戴。
        use_local = bool(local_images) and len(local_images) == remote_total
        block_parts: list[str] = []
        image_seq = 0
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if str(block.get("kind") or "") == "image":
                url = str(block.get("url") or "").strip()
                if use_local:
                    url = local_images[image_seq]
                image_seq += 1
                if url.startswith(("http://", "https://", "/api/")):
                    block_parts.append(f"![]({url})")
                continue
            text = str(block.get("text") or "").strip()
            if text:
                block_parts.append(text)
        if block_parts:
            return "\n\n".join(block_parts), images

    # 3. 按各平台字段优先级提取正文纯文本（头条/RSS/Dev.to/Mastodon 用 body_text，知乎用 content_text，微博用 content，其余兜底 desc/title）
    text = ""
    for key in (
        "body_text",
        "content_text",
        "content",
        "summary",
        "desc",
        "description",
        "text",
        "caption",
        "abstract",
    ):
        val = str(raw.get(key) or "").strip()
        if val:
            text = val
            break
    if not text:
        text = str(item.get("desc") or item.get("title") or raw.get("title") or "").strip()

    paragraphs = [line.strip() for line in text.splitlines() if line.strip()]
    formatted_text = "\n\n".join(paragraphs)

    parts: list[str] = []
    local_video_url = str((local_media.get("video") or {}).get("url") or "").strip()
    if local_video_url:
        parts.append(f"[视频]({local_video_url})")

    if formatted_text:
        parts.append(formatted_text)

    for img_url in images:
        if img_url not in formatted_text:
            parts.append(f"![]({img_url})")

    return "\n\n".join(parts), images


@router.get("/note-detail")
def note_detail(platform: str = Query(...), note_id: str = Query(..., max_length=256)):
    """按 ref 读原始记录，文章类素材的正文从这里来（列表响应不带正文，避免膨胀）。"""
    norm_platform = PLATFORM_ALIASES.get(platform.strip().lower(), platform.strip().lower())
    collected, _groups = _collect_groups()
    item = (
        collected.get("note", {}).get(f"{norm_platform}:{note_id}")
        or collected.get("note", {}).get(f"{platform}:{note_id}")
    )
    if item is None:
        raise HTTPException(status_code=404, detail="素材不存在或已被删除")
    raw = item.get("raw") or {}
    content, images = _build_note_detail_content(norm_platform, note_id, item, raw)
    return {
        "platform": norm_platform,
        "note_id": note_id,
        "title": str(raw.get("title") or item.get("title") or ""),
        "author": str(item.get("author") or ""),
        "url": str(item.get("url") or ""),
        "published_at": item.get("published_at"),
        "content_markdown": content,
        "excerpt": str(raw.get("content_excerpt") or item.get("desc") or "")[:300],
        "notice": str(raw.get("extract_notice") or ""),
        "images": images,
    }


@router.get("/items")
async def list_materials(
    source: str = Query("all", pattern="^(all|social|video|web|music|live|compose|ebooks|local)$"),
    platform: str = Query("all"),
    type: str = Query("all", pattern="^(all|video|gallery|article|audio)$"),
    local: str = Query("all", pattern="^(all|yes|no)$"),
    favorited: str = Query("all", pattern="^(all|yes|no)$"),
    batch: str = Query("all"),
    author: str = Query("all"),
    collection: str = Query("all"),
    tag: str = Query("all"),
    hidden: str = Query("hide", pattern="^(hide|show|all)$"),
    broken: str = Query("all", pattern="^(all|yes)$"),
    min_duration: Optional[int] = Query(None, ge=0),
    max_duration: Optional[int] = Query(None, ge=0),
    min_size: Optional[int] = Query(None, ge=0),
    max_size: Optional[int] = Query(None, ge=0),
    q: Optional[str] = None,
    # 按本地文件精确找素材：任务页从摘要任务跳回所属素材时用
    path: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    sort: str = Query("time", pattern="^(time|published|likes|size)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=2000),
):
    """统一素材视图：自媒体笔记 + 视频站成品 + 网页成品。

    ``hidden`` 默认 ``hide``——素材库页不显示被隐藏的素材；
    下载列表要看全部（含已隐藏的，便于取消隐藏）时传 ``all``。
    """
    keyword = str(q or "").strip().lower()
    hidden_ids = set(_load_hidden().keys())
    fav_entries = content_favorites.load_contents()
    fav_pairs = {
        (str(item.get("platform") or "").strip(), str(item.get("note_id") or "").strip())
        for item in fav_entries
        if item.get("note_id")
    }
    fav_ids = {str(item.get("note_id") or "").strip() for item in fav_entries if item.get("note_id")}
    from ..services import library_extensions

    collection_ids = (
        library_extensions.collection_item_id_set(collection)
        if collection and collection != "all"
        else None
    )
    filters = {
        "source": source,
        "platform": platform,
        "type": type,
        "local": local,
        "favorited": favorited,
        "fav_pairs": fav_pairs,
        "fav_ids": fav_ids,
        "batch": batch,
        "author": author,
        "collection_ids": collection_ids,
        "tag": tag,
        "hidden": hidden,
        "hidden_ids": hidden_ids,
        "broken": broken,
        "min_duration": min_duration,
        "max_duration": max_duration,
        "min_size": min_size,
        "max_size": max_size,
        "keyword": keyword,
        "local_path": str(path or "").strip(),
        "since": _iso_to_epoch(since) if since else None,
        "until": _iso_to_epoch(until) if until else None,
    }

    everything = collect_materials()
    # 收藏创作者的全名映射在过滤/分面之前做：作者下拉、筛选、卡片显示全走全名
    _apply_creator_full_names(everything)
    filtered = [material for material in everything if _matches(material, filters)]
    ordered = _sorted_materials(filtered, sort)
    # 下载列表传 hidden=all 拉全量时，靠这个字段标出哪些被隐藏了
    for material in ordered:
        material["hidden"] = material["id"] in hidden_ids

    start = (page - 1) * page_size
    return {
        "items": ordered[start:start + page_size],
        "total": len(ordered),
        "page": page,
        "page_size": page_size,
        "facets": _facets(everything, {**filters, "local_path": ""}),
        "summary": _summary(everything),
        "hidden_total": len(hidden_ids),
    }


class RevealRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


@router.post("/reveal")
async def reveal_material(payload: RevealRequest):
    """在文件管理器里定位素材文件或它所在的目录。"""
    target = resolve_material_path(payload.path)
    if not target.exists():
        raise HTTPException(status_code=404, detail="本地文件不存在，可能已被移动或删除")
    try:
        if sys.platform == "win32":
            if target.is_file():
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            if target.is_file():
                subprocess.Popen(["open", "-R", str(target)])
            else:
                subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"无法打开本地目录：{exc}") from exc
    return {"status": "ok", "path": payload.path}


class DeleteRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=200)


@router.post("/delete")
async def delete_materials(payload: DeleteRequest):
    """删除素材：社交记录连同本地媒体一起删，成品文件按下载记录删。"""
    if not payload.ids:
        return {"deleted": 0, "failed": []}

    deleted = 0
    failed: list[dict] = []
    social_batch: list[tuple[str, str, str]] = []
    for material_id in payload.ids:
        source, _, remainder = str(material_id).partition(":")
        try:
            if source == SOURCE_SOCIAL:
                # 手机分享链接下载的作品也归到自媒体来源，但它的 id 是
                # social:dl_xxx，删除要按下载任务处理，不能当成作品记录。
                if remainder.startswith("dl_"):
                    await link_download_manager.delete(remainder, delete_file=True)
                else:
                    platform, _, note_id = remainder.partition(":")
                    social_batch.append((material_id, platform, note_id))
                    continue
            elif source in (SOURCE_VIDEO, SOURCE_WEB):
                job_id = remainder.partition(":")[2] or remainder
                await link_download_manager.delete(job_id, delete_file=True)
            elif source == SOURCE_MUSIC:
                # 和「采集结果 → 音乐」共用同一条删除实现：清附属文件、失效索引、
                # 摘掉歌单引用；被占用时逐条报失败，不让整个请求变成 500。
                from music.service import music_manager

                result = music_manager.delete_tracks([remainder])
                if not result["deleted"]:
                    reason = (
                        result["failed"][0]["reason"]
                        if result["failed"]
                        else "删除失败"
                    )
                    failed.append({"id": material_id, "reason": reason})
                    continue
            elif source == SOURCE_COMPOSE:
                # 删记录连成品文件一起删；合成页的成品库读的是同一份任务记录
                from ..services.video_compose import VideoComposeError, video_compose_manager

                try:
                    video_compose_manager.delete(remainder)
                except VideoComposeError as exc:
                    failed.append({"id": material_id, "reason": exc.message})
                    continue
            elif source == SOURCE_EBOOKS:
                from ..services import ebook_store

                if not ebook_store.delete_book(remainder):
                    failed.append({"id": material_id, "reason": "电子书不存在或已删除"})
                    continue
            elif material_id.startswith("local_imp:"):
                from ..services import library_extensions

                if not library_extensions.remove_local_import(material_id):
                    failed.append({"id": material_id, "reason": "本地纳管记录不存在"})
                    continue
            else:
                raise HTTPException(status_code=400, detail="未知的素材类型")
            deleted += 1
        except HTTPException as exc:
            failed.append({"id": material_id, "reason": str(exc.detail)})
        except OSError as exc:
            failed.append(
                {"id": material_id, "reason": f"无法删除文件：{exc.strerror or exc}"}
            )
        except LinkDownloadError as exc:
            failed.append({"id": material_id, "reason": exc.message})
    if social_batch:
        try:
            batch_deleted, batch_failed = await asyncio.to_thread(
                delete_records_batch, social_batch
            )
            deleted += batch_deleted
            failed.extend(batch_failed)
        except HTTPException as exc:
            for mid, _p, _rid in social_batch:
                failed.append({"id": mid, "reason": str(exc.detail)})
    if deleted > 0:
        invalidate_materials_cache()
        try:
            from ..services.event_bus import event_bus

            event_bus.publish("library.changed", {"deleted": deleted})
        except Exception:
            pass
        try:
            from .companion import notify_vault_changed

            notify_vault_changed(payload.ids)
        except Exception:
            pass
    return {"deleted": deleted, "failed": failed}


class QueueRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=200)


@router.post("/queue")
def queue_materials(payload: QueueRequest, background_tasks: BackgroundTasks):
    """把素材原链接排进下载队列：没落盘的补媒体，已落盘的重拉一遍拿更高画质。

    同步函数：``collect_materials`` 是全量重建，交给线程池；下载仍由背景任务执行。
    """
    if not payload.ids:
        return {"queued": 0, "skipped": []}

    materials = {item["id"]: item for item in collect_materials()}
    targets: list[dict] = []
    skipped: list[dict] = []
    for material_id in payload.ids:
        material = materials.get(str(material_id))
        if material is None:
            skipped.append({"id": material_id, "reason": "素材不存在或已被删除"})
            continue
        if material.get("source") == SOURCE_MUSIC:
            skipped.append({"id": material_id, "reason": "音乐成品请到音乐采集页重新下载"})
            continue
        if material.get("source") == SOURCE_COMPOSE:
            skipped.append({"id": material_id, "reason": "合成成品请到「视频生成」页重新合成"})
            continue
        if material.get("source") == SOURCE_EBOOKS:
            skipped.append({"id": material_id, "reason": "电子书请到「电子书内容」页重新下载"})
            continue
        url = str(material.get("url") or "")
        if not url:
            skipped.append({"id": material_id, "reason": "这条素材没有原始链接"})
            continue
        targets.append({"id": material_id, "url": url})

    if targets:
        background_tasks.add_task(_download_queue, targets)
    return {"queued": len(targets), "skipped": skipped}


async def _download_queue(targets: list[dict]) -> None:
    """后台逐条解析并启动下载：一次解析要十几秒，不能并发打站点。"""
    for target in targets:
        url = target["url"]
        try:
            parsed = await link_download_manager.parse(url)
            option = _pick_option(parsed)
            if option is None:
                utils.logger.warning(f"[Library] 素材没解析出可下载的媒体: {url}")
                continue
            await link_download_manager.start(parsed.parse_id, option.id, entry="web")
        except Exception as exc:  # noqa: BLE001
            utils.logger.warning(
                f"[Library] 素材入队失败 {url}: {type(exc).__name__}: {exc}"
            )


def _pick_option(parsed: Any) -> Any:
    """挑一个可下载的选项：优先清晰度最高的视频流，其次音频流。"""
    options = list(getattr(parsed, "options", None) or [])
    videos = [item for item in options if item.id != "audio"]
    if videos:
        return max(videos, key=lambda item: item.height or 0)
    if options:
        return options[0]
    sniffed = list(getattr(parsed, "sniffed", None) or [])
    return sniffed[0] if sniffed else None


# --------------------------------------------------------------------- 5 项扩展接口


class LocalImportRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=50)
    tags: list[str] = Field(default_factory=list)


class CollectionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class CollectionItemsRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    action: str = Field(default="add", pattern="^(add|remove)$")


class AutoTagRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


class TagsSetRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    tags: list[str] = Field(default_factory=list)


class BatchIdsRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


@router.get("/duplicates")
async def get_library_duplicates():
    from ..services import library_extensions

    return library_extensions.scan_duplicates_and_space(collect_materials())


@router.post("/local-import")
async def import_library_local_paths(payload: LocalImportRequest):
    from ..services import library_extensions

    res = library_extensions.import_local_paths(payload.paths, tags=payload.tags)
    invalidate_materials_cache()
    return res


@router.get("/collections")
async def list_library_collections():
    from ..services import library_extensions

    return {"collections": library_extensions.list_collections()}


@router.post("/collections")
async def create_library_collection(payload: CollectionCreateRequest):
    from ..services import library_extensions

    try:
        return library_extensions.create_collection(payload.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/collections/{col_id}")
async def delete_library_collection(col_id: str):
    from ..services import library_extensions

    if not library_extensions.delete_collection(col_id):
        raise HTTPException(status_code=404, detail="合集不存在")
    return {"status": "ok", "id": col_id}


@router.post("/collections/{col_id}/items")
async def update_library_collection_items(col_id: str, payload: CollectionItemsRequest):
    from ..services import library_extensions

    updated = library_extensions.update_collection_items(col_id, payload.ids, action=payload.action)
    if updated is None:
        raise HTTPException(status_code=404, detail="合集不存在")
    return updated


@router.post("/auto-tag")
async def auto_tag_library_items(payload: AutoTagRequest):
    from ..services import library_extensions

    target_set = set(payload.ids)
    matched = [m for m in collect_materials() if str(m.get("id") or "") in target_set]
    updated = library_extensions.auto_tag_materials(matched)
    invalidate_materials_cache()
    return {"updated": len(updated), "tags": updated}


@router.patch("/tags")
async def set_library_items_tags(payload: TagsSetRequest):
    from ..services import library_extensions

    updated = library_extensions.set_item_tags(payload.ids, payload.tags)
    invalidate_materials_cache()
    return {"updated": len(updated), "tags": updated}


@router.post("/export-zip")
async def export_library_zip(payload: BatchIdsRequest):
    from ..services import library_extensions

    target_set = set(payload.ids)
    matched = [m for m in collect_materials() if str(m.get("id") or "") in target_set]
    if not matched:
        raise HTTPException(status_code=404, detail="未找到选中的素材")
    filename, data = library_extensions.build_export_zip(matched, resolve_material_path)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/batch-knowledge")
async def batch_archive_to_knowledge(payload: BatchIdsRequest):
    from ..services import library_extensions

    target_set = set(payload.ids)
    matched = [m for m in collect_materials() if str(m.get("id") or "") in target_set]
    if not matched:
        raise HTTPException(status_code=404, detail="未找到选中的素材")
    return library_extensions.archive_to_knowledge_pool(matched)
