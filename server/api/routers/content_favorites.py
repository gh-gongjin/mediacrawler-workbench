# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Local content favorites: saved notes/videos shown in the favorites page."""

from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query

from ..schemas import (
    ContentCreatorResolve,
    ContentFavorite,
    ContentFavoriteCreate,
    ContentFavoriteListResponse,
    ContentOnlineCollect,
    PlatformEnum,
)
from ..services import content_favorites, cover_cache, content_online, crawler_manager, creator_favorites
from ..services import douyin_resolver
from ..services.douyin_resolver import ResolverUnavailable, resolver_status_code
from ..services.link_download import link_download_manager
from .data import _collect_records, _local_media_index

router = APIRouter(prefix="/contents", tags=["contents"])


def _host_of(url: str) -> str:
    if not url:
        return ""
    host = urlsplit(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _localize_cover(platform: str, note_id: str, cover: str) -> str:
    """远端图床直链转成本地封面缓存端点；本地端点原样保留。"""
    if str(cover or "").startswith("http"):
        return cover_cache.cache_url(platform, note_id, cover)
    return str(cover or "")


def _versioned_cover(media: Optional[dict]) -> str:
    """本地封面 URL 带上文件版本号：重采会原地覆盖同名文件，不换 URL 卡片就用旧缓存。"""
    cover = (media or {}).get("cover") or {}
    url = str(cover.get("url") or "")
    version = int(cover.get("version") or 0)
    if url and version:
        return f"{url}{'&' if '?' in url else '?'}v={version}"
    return url


def _download_job_snapshot(job) -> dict:
    title = str(getattr(job, "title", "") or getattr(job, "filename", "") or "").strip() or "未命名素材"
    url = str(getattr(job, "url", "") or "").strip()
    entry_kind = str(getattr(job, "entry", "") or "video")
    raw_source = str(getattr(job, "source", "") or "").strip()
    generic_sources = {"", "网页下载", "视频站下载", "独立链接", "mobile", "web", "video"}
    author = (
        raw_source
        if raw_source not in generic_sources
        else (_host_of(url) or ("视频站下载" if entry_kind == "video" else "网页下载"))
    )
    job_id = str(getattr(job, "id", "") or "")
    path = str(getattr(job, "path", "") or "")
    cover = f"/api/download/cover/{job_id}" if job_id else ""
    return {
        "title": title,
        "desc": str(getattr(job, "quality", "") or ""),
        "author": author,
        "likes": 0,
        "collected": 0,
        "comments": 0,
        "shares": 0,
        "keyword": "",
        "url": url,
        "published_at": str(getattr(job, "finished_at", "") or getattr(job, "created_at", "") or ""),
        "media": [cover] if cover else [],
        "tags": [entry_kind],
        "source_file": f"download:{job_id}",
        "creator_hash": "",
    }


def _download_jobs_by_id() -> dict:
    try:
        return {str(job.id): job for job in link_download_manager.list_jobs().jobs}
    except Exception:
        return {}


def _note_snapshot(note: dict) -> dict:
    snapshot = {}
    for field in content_favorites.SNAPSHOT_FIELDS:
        value = note.get(field)
        if value is None and field != "published_at":
            continue
        snapshot[field] = value
    raw = note.get("raw") or {}
    creator_hash = str(raw.get("creator_hash") or "").strip().lower()
    if creator_hash:
        snapshot["creator_hash"] = creator_hash
    return snapshot


def _favorited_hashes(platform: str) -> set[str]:
    return {
        str(item.get("creator_hash") or "").strip().lower()
        for item in creator_favorites.load_favorites(platform)
        if item.get("creator_hash")
    }


def _merge_entry(
    entry: dict,
    notes: dict[str, dict],
    media_index: dict,
    favorited_hashes: set[str] | None = None,
    download_jobs: dict | None = None,
) -> dict:
    platform = str(entry.get("platform") or "")
    note_id = str(entry.get("note_id") or "")
    note = notes.get(f"{platform}:{note_id}")
    jobs = download_jobs or {}
    # 早期收藏把下载 id 的 dl_ 前缀裁掉后才落库，补一次带前缀的查找，旧记录才能回链到成品。
    job = jobs.get(note_id) or (jobs.get(f"dl_{note_id}") if note_id else None)
    if note is None and job is not None:
        job_title = str(getattr(job, "title", "") or entry.get("title") or "").strip()
        if job_title:
            for cand_note in notes.values():
                if str(cand_note.get("title") or "").strip() == job_title:
                    note = cand_note
                    break
    merged = {
        key: value
        for key, value in entry.items()
        if key not in ("created_at",)
    }
    if note is not None:
        merged.update(_note_snapshot(note))
        merged["available"] = True
        media = media_index.get((platform, note_id)) or media_index.get((str(note.get("platform") or platform), str(note.get("id") or note_id)))
        if not media and job is not None:
            job_path = str(getattr(job, "path", "") or "")
            cover = f"/api/download/cover/{job.id}"
            media = {
                "video": {"path": job_path, "url": f"/api/download/media/{job.id}"} if job_path else None,
                "images": [],
                "cover": {"url": cover} if cover else None,
            }
        merged["local_media"] = media
        cover = _versioned_cover(media)
        if not cover:
            images = merged.get("media") or []
            cover = images[0] if images else ""
        merged["cover"] = _localize_cover(platform, note_id, cover)
    elif job is not None:
        prev_author = str(entry.get("author") or "").strip()
        snap = _download_job_snapshot(job)
        if prev_author and prev_author not in ("网页下载", "视频站下载", _host_of(str(getattr(job, "url", "") or ""))):
            snap["author"] = prev_author
        for stat_k in ("likes", "collected", "comments", "shares"):
            if int(entry.get(stat_k) or 0) > 0:
                snap[stat_k] = int(entry.get(stat_k) or 0)
        merged.update(snap)
        merged["available"] = True
        job_path = str(getattr(job, "path", "") or "")
        cover = f"/api/download/cover/{job.id}"
        merged["cover"] = cover
        merged["local_media"] = {
            "video": {"path": job_path, "url": f"/api/download/media/{job.id}"} if job_path else None,
            "images": [],
            "cover": {"url": cover} if cover else None,
        }
    else:
        merged["available"] = False
        media = media_index.get((platform, note_id))
        merged["local_media"] = media
        cover = _versioned_cover(media)
        if not cover:
            images = merged.get("media") or []
            cover = images[0] if images else ""
        merged["cover"] = _localize_cover(platform, note_id, cover)
    creator_hash = str(merged.get("creator_hash") or "").strip().lower()
    merged["creator_hash"] = creator_hash
    merged["creator_favorited"] = bool(
        creator_hash and favorited_hashes and creator_hash in favorited_hashes
    )
    return merged


@router.get("/favorites", response_model=ContentFavoriteListResponse)
def list_content_favorites(platform: Optional[str] = None):
    """Saved notes/videos, newest first, enriched with live local data."""
    plat = platform.strip() if platform else None
    entries = content_favorites.load_contents(plat)
    notes = _collect_records().get("note", {})
    media_index = _local_media_index()
    download_jobs = _download_jobs_by_id()
    hashes = _favorited_hashes(plat or "")
    items = [_merge_entry(entry, notes, media_index, hashes, download_jobs) for entry in entries]
    items = [item for item in items if item["platform"] and item["note_id"]]
    return {"favorites": items, "total": len(items)}


@router.post("/favorites", response_model=ContentFavorite)
async def save_content_favorite(payload: ContentFavoriteCreate):
    """Favorite one locally collected note or downloaded video/media by platform + id."""
    plat = payload.platform.strip()
    raw_nid = payload.note_id.strip()
    nid = raw_nid
    if nid.startswith("dl_"):
        nid = nid[3:]
    elif nid.startswith(f"{plat}_"):
        nid = nid[len(plat) + 1 :]
    notes = _collect_records().get("note", {})
    note = notes.get(f"{plat}:{nid}")
    if note is None and nid != raw_nid:
        note = notes.get(f"{plat}:{raw_nid}")
    if note is None:
        for k, v in notes.items():
            if k.endswith(f":{nid}"):
                note = v
                plat = str(v.get("platform") or plat)
                break
    download_jobs = _download_jobs_by_id()
    # 下载记录的 id 本身带 dl_ 前缀；裁前缀是为了兼容手机端传的裸哈希 / 带平台前缀 id，
    # 但查下载记录两种写法都得试，否则素材库里的成品永远落到「找不到该内容」。
    job = download_jobs.get(raw_nid) or download_jobs.get(nid)
    if job is None:
        for cand_job in download_jobs.values():
            j_url = str(getattr(cand_job, "url", "") or "").rstrip("/")
            j_tail = j_url.split("/")[-1].split("?")[0] if j_url else ""
            if j_tail and j_tail == nid:
                job = cand_job
                break
    if job is not None and note is None:
        nid = str(job.id)
    if note is not None:
        snapshot = _note_snapshot(note)
    elif job is not None:
        snapshot = _download_job_snapshot(job)
    elif payload.title or payload.desc or payload.author or payload.nickname:
        cover_val = str(payload.cover_url or "").strip()
        snapshot = {
            "title": str(payload.title or payload.desc or "收藏作品").strip(),
            "desc": str(payload.desc or payload.title or "").strip(),
            "author": str(payload.author or payload.nickname or "@创作者").strip(),
            "likes": 0,
            "collected": 0,
            "comments": 0,
            "shares": 0,
            "keyword": "",
            "url": "",
            "published_at": "",
            "media": [cover_val] if cover_val else [],
            "tags": [str(payload.type or "video")],
            "source_file": f"mobile:{nid}",
            "creator_hash": "",
        }
    else:
        raise HTTPException(status_code=404, detail="本地数据中找不到该内容，请先整理后再收藏")
    entry = content_favorites.save_content(
        plat,
        nid,
        snapshot,
    )
    media_index = _local_media_index()
    return _merge_entry(
        entry,
        notes,
        media_index,
        _favorited_hashes(plat),
        download_jobs,
    )


@router.post("/favorites/online", response_model=ContentFavorite)
async def collect_content_online(payload: ContentOnlineCollect):
    """Collect one post online (detail mode), persist it, then favorite it."""
    if payload.platform != PlatformEnum.DOUYIN:
        raise HTTPException(status_code=400, detail="在线整理目前仅支持抖音")
    if crawler_manager.is_running("dy"):
        raise HTTPException(
            status_code=409,
            detail="抖音整理正在运行，请先停止任务再在线整理",
        )
    try:
        note_id = await content_online.collect_douyin_note(
            payload.target,
            enable_comments=payload.enable_comments,
            enable_sub_comments=payload.enable_sub_comments,
            max_comments=payload.max_comments,
        )
    except content_online.OnlineCollectError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ResolverUnavailable as exc:
        raise HTTPException(status_code=resolver_status_code(exc), detail=str(exc)) from exc

    notes = _collect_records().get("note", {})
    note = notes.get(f"dy:{note_id}")
    if note is None:
        raise HTTPException(status_code=502, detail="作品已读取，但写入本地数据失败")
    entry = content_favorites.save_content("dy", note_id, _note_snapshot(note))
    return _merge_entry(
        entry,
        notes,
        _local_media_index(),
        _favorited_hashes("dy"),
    )


@router.get("/favorites/creator", response_model=ContentCreatorResolve)
async def resolve_content_creator(
    platform: PlatformEnum = PlatformEnum.DOUYIN,
    note_id: str = Query(..., min_length=1, max_length=256),
):
    """Find the creator behind one saved note so the user can favorite them."""
    if platform != PlatformEnum.DOUYIN:
        raise HTTPException(status_code=400, detail="该平台暂不支持通过作品解析创作者")
    note_id = note_id.strip()
    entries = content_favorites.load_contents(platform.value)
    entry = next((item for item in entries if item.get("note_id") == note_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="收藏不存在")

    notes = _collect_records().get("note", {})
    note = notes.get(f"{platform.value}:{note_id}")
    raw = note.get("raw") if note else {}
    creator_hash = str(
        (raw or {}).get("creator_hash") or entry.get("creator_hash") or ""
    ).strip().lower()

    favorites = creator_favorites.load_favorites(platform.value)
    if creator_hash:
        for item in favorites:
            if str(item.get("creator_hash") or "").lower() == creator_hash:
                return {
                    "platform": platform.value,
                    "creator_id": item["creator_id"],
                    "nickname": item.get("nickname") or "",
                    "unique_id": item.get("unique_id") or "",
                    "avatar": item.get("avatar") or "",
                    "creator_hash": creator_hash,
                    "source": item.get("source")
                    or f"https://www.douyin.com/user/{item['creator_id']}",
                    "favorited": True,
                }

    if crawler_manager.is_running("dy"):
        raise HTTPException(
            status_code=409,
            detail="抖音整理正在运行，请先停止任务再读取创作者",
        )
    try:
        creator = await douyin_resolver.resolve_douyin_creator_from_note(note_id)
    except douyin_resolver.CreatorResolveError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ResolverUnavailable as exc:
        raise HTTPException(status_code=resolver_status_code(exc), detail=str(exc)) from exc

    resolved_hash = str(creator.get("creator_hash") or "").lower()
    creator["favorited"] = any(
        str(item.get("creator_id") or "") == creator["creator_id"]
        or (
            resolved_hash
            and str(item.get("creator_hash") or "").lower() == resolved_hash
        )
        for item in favorites
    )
    return creator


@router.delete("/favorites")
async def delete_content_favorite(
    platform: str = Query(default="dy", max_length=120),
    note_id: str = Query(default="", max_length=256),
):
    """Remove one saved note from the favorites list."""
    plat = platform.strip()
    nid = note_id.strip()
    if nid:
        removed = content_favorites.delete_content(plat, nid)
        # 旧记录存的是裁掉 dl_ 前缀的下载 id，取消收藏时两种写法都要试。
        if not removed and nid.startswith("dl_"):
            removed = content_favorites.delete_content(plat, nid[3:])
        if not removed:
            raise HTTPException(status_code=404, detail="收藏不存在或已删除")
    return {"status": "ok"}
