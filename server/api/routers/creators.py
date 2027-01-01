# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Local creator favorites and collected-work endpoints."""

import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from paths import DATA_DIR
from ..schemas import (
    CollectedCreatorPostsResponse,
    CreatorFavorite,
    CreatorFavoriteCreate,
    CreatorFavoriteListResponse,
    CreatorFavoriteReorderRequest,
    CreatorReadRequest,
    PlatformEnum,
)
from ..schemas.crawler import (
    CreatorFavoriteImportRequest,
    CreatorFavoriteRebindRequest,
    CreatorFavoriteTagsRequest,
)
from ..services import (
    auto_tracking,
    content_index,
    cover_cache,
    creator_favorites,
    creator_read_state,
    video_cover,
)
from ..services.link_download import link_download_manager, social_platform_of_url
from .data import _collect_records, _local_media_entries, _local_media_index

router = APIRouter(prefix="/creators", tags=["creators"])

_CREATOR_HASH_RE = re.compile(r"^[0-9a-f]{16}$")
_ORIGINAL_COLLECT_RECORDS = _collect_records
_ORIGINAL_LOCAL_MEDIA_INDEX = _local_media_index


def _local_media_file(rel_path: str) -> Optional[Path]:
    if not rel_path or ".." in Path(rel_path).parts:
        return None
    return DATA_DIR / rel_path


def _collected_cover(platform: str, note_id: str, media: dict, remote: str) -> str:
    """按「本地封面 → 本地首图 → 本地视频抽帧 → 远端地址」的顺序挑封面。

    图集作品在本地索引里没有 cover（首图只在「也带视频」时才顶成封面），以前
    直接退回记录里的远端签名地址 —— 签名过期后卡片就是黑块；平台下发的封面
    本身也可能是纯黑图。这两种情况都优先用本地能展示的图。
    """
    cover = media.get("cover") or {}
    video = media.get("video") or {}
    cover_url = str(cover.get("url") or "")
    cover_version = int(cover.get("version") or 0)
    if cover_url and cover_version:
        # 重采会原地覆盖同名封面文件：URL 带版本号，列表卡片才会换掉浏览器缓存
        cover_url = f"{cover_url}{'&' if '?' in cover_url else '?'}v={cover_version}"
    cover_file = _local_media_file(str(cover.get("path") or ""))
    # 有视频可抽帧时才值得判黑；没有视频时本地黑封面也没得换，别白解一遍图
    has_video = bool(video.get("path"))
    if cover_url and not (
        has_video
        and cover_file is not None
        and video_cover.is_blank_cover(cover_file)
    ):
        return cover_url

    for image in media.get("images") or []:
        image_url = str((image or {}).get("url") or "")
        if not image_url:
            continue
        image_file = _local_media_file(str((image or {}).get("path") or ""))
        if image_file is None or not video_cover.is_blank_cover(image_file):
            return image_url

    if has_video:
        return f"/api/data/video-cover/{platform}/{note_id}"
    # 本地没有可用封面 / 图集 / 视频：走本地封面缓存端点，由服务端按需把远端图抓落盘；
    # 不再把会过期的图床签名地址直接抛给浏览器。没有远端地址时留空，前端走占位。
    if str(remote or "").startswith(("http://", "https://")):
        return cover_cache.cache_url(platform, note_id, remote)
    return ""


def _published_seconds(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    number = int(value)
    return number // 1000 if number > 1_000_000_000_000 else number


def _creator_published_seconds() -> dict[tuple[str, str], list[float]]:
    """按创作者归拢本地作品的时间轴：{(platform, creator_hash): [秒, ...]}。

    时间优先取作品发布时间，缺了退回采集入库时间（``raw.last_modify_ts``，
    毫秒）。下载成品没有发布时间，入库时间就是它进本机的时刻，正好等价。
    """
    if _collect_records is _ORIGINAL_COLLECT_RECORDS:
        return content_index.get_creator_published_seconds()
    notes = _collect_records().get("note") or {}
    grouped: dict[tuple[str, str], list[float]] = {}
    for item in notes.values():
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        creator_hash = str(raw.get("creator_hash") or "").strip().lower()
        if not _CREATOR_HASH_RE.fullmatch(creator_hash):
            continue
        platform = str(item.get("platform") or "").strip()
        seconds = _published_seconds(item.get("published_at")) or _published_seconds(
            raw.get("last_modify_ts")
        )
        if seconds <= 0:
            continue
        grouped.setdefault((platform, creator_hash), []).append(float(seconds))
    return grouped


def _favorite_hash(favorite: dict) -> str:
    """收藏行对应的 creator_hash，缺失时按 platform + creator_id 反查。"""
    creator_hash = str(favorite.get("creator_hash") or "").strip().lower()
    if _CREATOR_HASH_RE.fullmatch(creator_hash):
        return creator_hash
    platform = str(favorite.get("platform") or "").strip()
    creator_id = str(favorite.get("creator_id") or "").strip()
    if not platform or not creator_id:
        return ""
    resolved = (creator_favorites.get_creator_hash(platform, creator_id) or "").strip().lower()
    return resolved if _CREATOR_HASH_RE.fullmatch(resolved) else ""


def _iso_seconds(value) -> int:
    from datetime import datetime

    text = str(value or "").strip()
    if not text:
        return 0
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except ValueError:
        return 0


_URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"'，。！？、；：）】》\]]+", re.IGNORECASE)
_CREATOR_URL_PATTERNS = [
    re.compile(r"(?:douyin|iesdouyin)\.com/(?:share/)?user/([A-Za-z0-9_-]+)", re.IGNORECASE),
    re.compile(r"sec_uid=([A-Za-z0-9_-]+)", re.IGNORECASE),
    re.compile(r"xiaohongshu\.com/user/profile/([A-Za-z0-9]+)", re.IGNORECASE),
    re.compile(r"space\.bilibili\.com/(\d+)", re.IGNORECASE),
    re.compile(r"kuaishou\.com/profile/([A-Za-z0-9_-]+)", re.IGNORECASE),
    re.compile(r"weibo\.com/u/(\d+)", re.IGNORECASE),
    re.compile(r"toutiao\.com/c/user/token/([A-Za-z0-9_=-]+)", re.IGNORECASE),
    re.compile(r"toutiao\.com/c/user/(\d+)", re.IGNORECASE),
    re.compile(r"zhihu\.com/people/([A-Za-z0-9_-]+)", re.IGNORECASE),
    re.compile(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{22})", re.IGNORECASE),
    re.compile(r"youtube\.com/@([A-Za-z0-9_.-]+)", re.IGNORECASE),
    re.compile(r"tiktok\.com/@([A-Za-z0-9._]+)", re.IGNORECASE),
]


async def _expand_short_url_if_needed(url: str) -> str:
    lower = (url or "").lower()
    if not any(h in lower for h in ("v.douyin.com", "xhslink.com", "b23.tv", "v.kuaishou.com")):
        return url
    try:
        import httpx

        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=1.8,
            headers={
                "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
            },
        ) as client:
            resp = await client.head(url)
            final_u = str(resp.url or "")
            if final_u and final_u != url:
                return final_u
            resp_get = await client.get(url)
            return str(resp_get.url or url)
    except Exception:
        return url


async def _extract_creator_id_and_source(raw_id: str, raw_source: str) -> tuple[str, str]:
    cid = (raw_id or "").strip()
    src = (raw_source or "").strip()
    combined = src or cid
    url_match = _URL_EXTRACT_RE.search(combined)
    extracted_url = url_match.group(0) if url_match else ""
    if extracted_url:
        expanded_url = await _expand_short_url_if_needed(extracted_url)
        for pat in _CREATOR_URL_PATTERNS:
            m = pat.search(expanded_url)
            if m and m.group(1):
                return m.group(1)[:300], expanded_url
        if not cid or cid == combined or cid.startswith("http"):
            cid = expanded_url.split("?")[0]
        if not src:
            src = expanded_url
    elif not cid and src:
        cid = src
    return cid[:300], src


@router.get("/favorites", response_model=CreatorFavoriteListResponse)
def list_favorites(platform: Optional[PlatformEnum] = None):
    """List saved creators, newest first.

    同步函数：未读角标要全量收集作品时间轴，交给线程池执行。
    """
    rows = creator_favorites.load_favorites(
        platform.value if platform else None
    )
    # 未读角标：作品发布时间晚于「上次查看」就算新。水位缺失时按当前最新作品
    # 落基线，所以功能上线不会让老收藏一起变红。
    published = _creator_published_seconds()
    resolved: list[tuple[dict, list[float]]] = []
    baselines: list[tuple[str, str, float]] = []
    for row in rows:
        plat = str(row.get("platform") or "").strip()
        cid = str(row.get("creator_id") or "").strip()
        creator_hash = _favorite_hash(row)
        all_hashes: list[str] = []
        if creator_hash:
            all_hashes.append(creator_hash)
        for lh in row.get("legacy_creator_hashes") or []:
            lh_clean = str(lh or "").strip().lower()
            if _CREATOR_HASH_RE.fullmatch(lh_clean) and lh_clean not in all_hashes:
                all_hashes.append(lh_clean)
        times: list[float] = []
        for h in all_hashes:
            times.extend(published.get((plat, h), []))
        baselines.append((plat, cid, max(times) if times else 0.0))
        resolved.append((row, times))
    seen_map = creator_read_state.ensure_baseline(baselines)
    for row, times in resolved:
        key = f"{str(row.get('platform') or '').strip()}:{str(row.get('creator_id') or '').strip()}"
        seen = seen_map.get(key, 0.0)
        fresh = [seconds for seconds in times if seconds > seen]
        row["unread_count"] = len(fresh)
        row["latest_unread_at"] = max(fresh) if fresh else 0
    return {
        "favorites": rows,
        "items": rows,
    }


@router.post("/favorites/read")
def mark_favorite_read(payload: CreatorReadRequest):
    """打开某个创作者就算已读：把水位推到它最新作品的时间（或现在）。"""
    platform = payload.platform.value
    creator_id = payload.creator_id.strip()
    creator_hash = _favorite_hash({"platform": platform, "creator_id": creator_id})
    times = _creator_published_seconds().get((platform, creator_hash), []) if creator_hash else []
    seen = creator_read_state.mark_read(
        platform, creator_id, max(times) if times else 0.0
    )
    return {"status": "ok", "seen_at": seen}


@router.post("/favorites", response_model=CreatorFavorite)
async def save_favorite(payload: CreatorFavoriteCreate):
    """Add a creator to the favorites list (upserts by platform + creator_id)"""
    try:
        data = payload.model_dump(mode="json")
        raw_id = str(data.get("creator_id") or "")
        raw_src = str(data.get("source") or "")
        cid, src = await _extract_creator_id_and_source(raw_id, raw_src)
        plat = str(data.get("platform") or "dy").lower()

        # 若抖音输入的不是 MS4wLjABAAAA 形式的 sec_uid（如昵称、抖音号或短链），尝试快速解析真实账号信息
        if plat == "dy" and cid and not cid.startswith("MS4wLjABAAAA"):
            try:
                import asyncio
                from ..services import creator_resolver

                query_str = src or raw_src or raw_id or cid
                resolved_list = await asyncio.wait_for(
                    creator_resolver.resolve_creators("dy", [query_str]),
                    timeout=2.2,
                )
                if resolved_list and resolved_list[0].get("candidates"):
                    best = resolved_list[0]["candidates"][0]
                    best_id = str(best.get("creator_id") or best.get("sec_uid") or "").strip()
                    if best_id:
                        cid = best_id[:300]
                    if not data.get("nickname") and best.get("nickname"):
                        data["nickname"] = str(best["nickname"]).strip()
                    if not data.get("unique_id") and best.get("unique_id"):
                        data["unique_id"] = str(best["unique_id"]).strip()
                    if not data.get("avatar") and best.get("avatar"):
                        data["avatar"] = str(best["avatar"]).strip()
                    if cid.startswith("MS4wLjABAAAA") and not src:
                        src = f"https://www.douyin.com/user/{cid}"
            except Exception:
                pass

        data["creator_id"] = cid[:300]
        if src:
            data["source"] = src
        return creator_favorites.save_favorite(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/favorites")
async def delete_favorite(platform: PlatformEnum, creator_id: str):
    """Remove a creator from the favorites list"""
    if not creator_favorites.delete_favorite(platform.value, creator_id):
        raise HTTPException(status_code=404, detail="Favorite not found")
    auto_tracking.forget_creator(platform.value, creator_id)
    return {"status": "ok"}


@router.post("/favorites/reorder", response_model=CreatorFavoriteListResponse)
async def reorder_favorites(payload: CreatorFavoriteReorderRequest):
    """Store a new favorites order, top to bottom"""
    order = [(item.platform.value, item.creator_id) for item in payload.order]
    return {"favorites": creator_favorites.reorder_favorites(order)}


@router.patch("/favorites/tags", response_model=CreatorFavorite)
async def update_favorite_tags(payload: CreatorFavoriteTagsRequest):
    """更新收藏创作者的分组标签。"""
    updated = creator_favorites.update_favorite_tags(
        payload.platform.value, payload.creator_id, payload.tags
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Favorite not found")
    return updated


@router.post("/favorites/rebind", response_model=CreatorFavorite)
async def rebind_favorite(payload: CreatorFavoriteRebindRequest):
    """将收藏创作者衔接至新账号，自动保留旧号已采集作品并迁移追更。"""
    try:
        plat = payload.platform.value
        raw_id = str(payload.new_creator_id or "")
        raw_src = str(payload.source or "")
        cid, src = await _extract_creator_id_and_source(raw_id, raw_src)
        data: dict = {
            "creator_id": cid[:300],
            "nickname": str(payload.nickname or "").strip(),
            "unique_id": str(payload.unique_id or "").strip(),
            "avatar": str(payload.avatar or "").strip(),
            "source": src,
            "creator_hash": str(payload.creator_hash or "").strip().lower(),
        }
        if plat == "dy" and cid and not cid.startswith("MS4wLjABAAAA"):
            try:
                import asyncio
                from ..services import creator_resolver

                query_str = src or raw_src or raw_id or cid
                resolved_list = await asyncio.wait_for(
                    creator_resolver.resolve_creators("dy", [query_str]),
                    timeout=2.2,
                )
                if resolved_list and resolved_list[0].get("candidates"):
                    best = resolved_list[0]["candidates"][0]
                    best_id = str(best.get("creator_id") or best.get("sec_uid") or "").strip()
                    if best_id:
                        data["creator_id"] = best_id[:300]
                    if not data["nickname"] and best.get("nickname"):
                        data["nickname"] = str(best["nickname"]).strip()
                    if not data["unique_id"] and best.get("unique_id"):
                        data["unique_id"] = str(best["unique_id"]).strip()
                    if not data["avatar"] and best.get("avatar"):
                        data["avatar"] = str(best["avatar"]).strip()
                    if data["creator_id"].startswith("MS4wLjABAAAA") and not data["source"]:
                        data["source"] = f"https://www.douyin.com/user/{data['creator_id']}"
            except Exception:
                pass
        if plat == "dy" and not str(data["creator_id"] or "").startswith("MS4wLjABAAAA"):
            raise ValueError(
                "未解析到有效的抖音新账号，请先搜索并选择候选账号，或粘贴主页链接 / sec_uid"
            )
        return creator_favorites.rebind_favorite(plat, payload.old_creator_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/favorites/import")
async def import_favorites(payload: CreatorFavoriteImportRequest):
    """批量导入创作者（支持 ID / 主页链接 / 昵称）。"""
    plat = payload.platform.value
    tags = [str(t).strip() for t in payload.tags if str(t).strip()]
    saved = 0
    failed = 0
    items = []
    for raw in payload.entries[:100]:
        entry = (raw or "").strip()
        if not entry:
            continue
        try:
            cid, src = await _extract_creator_id_and_source(entry, entry if entry.startswith("http") else "")
            if not cid:
                failed += 1
                continue
            saved_item = creator_favorites.save_favorite(
                {
                    "platform": plat,
                    "creator_id": cid[:300],
                    "source": src,
                    "tags": tags,
                }
            )
            items.append(saved_item)
            saved += 1
        except Exception:  # noqa: BLE001
            failed += 1
    return {"saved": saved, "failed": failed, "favorites": items}


@router.get("/favorites/export")
async def export_favorites(
    platform: Optional[PlatformEnum] = None,
    format: str = Query("json", pattern="^(json|txt)$"),
):
    """导出收藏创作者列表为 JSON 或纯文本清单。"""
    items = creator_favorites.load_favorites(platform.value if platform else None)
    if format == "txt":
        lines = [
            f"{item.get('platform', '')}\t{item.get('creator_id', '')}\t{item.get('nickname', '')}\t{','.join(item.get('tags') or [])}"
            for item in items
        ]
        return Response(
            content="\n".join(lines).encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=creator_favorites.txt"},
        )
    import json

    return Response(
        content=json.dumps({"favorites": items}, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=creator_favorites.json"},
    )


@router.get("/collected", response_model=CollectedCreatorPostsResponse)
def list_collected_posts(
    platform: PlatformEnum,
    creator_id: Optional[str] = Query(None, max_length=300),
    creator_hash: Optional[str] = Query(None, min_length=16, max_length=16),
    page: int = Query(1, ge=1),
    # 0 表示返回全部，兼容旧调用方；收藏页按屏幕分页传 9，首屏不再扫全部作品目录。
    page_size: int = Query(0, ge=0, le=500),
):
    """Locally collected works that belong to one creator (matches creator_hash, creator_id, or nickname)."""
    clean_cid = (creator_id or "").strip()
    fav_nickname = ""
    fav_unique_id = ""
    legacy_ids: list[str] = []
    legacy_hashes: list[str] = []
    if clean_cid:
        for fav in creator_favorites.load_favorites(platform.value):
            if str(fav.get("creator_id") or "").strip() == clean_cid:
                fav_nickname = str(fav.get("nickname") or "").strip().lstrip("@").lower()
                fav_unique_id = str(fav.get("unique_id") or "").strip().lstrip("@").lower()
                if not creator_hash and fav.get("creator_hash"):
                    creator_hash = str(fav["creator_hash"]).strip().lower()
                for lid in fav.get("legacy_creator_ids") or []:
                    lid_s = str(lid or "").strip()
                    if lid_s and lid_s not in legacy_ids:
                        legacy_ids.append(lid_s)
                for lh in fav.get("legacy_creator_hashes") or []:
                    lh_s = str(lh or "").strip().lower()
                    if _CREATOR_HASH_RE.fullmatch(lh_s) and lh_s not in legacy_hashes:
                        legacy_hashes.append(lh_s)
                for lid_s in legacy_ids:
                    resolved = (creator_favorites.get_creator_hash(platform.value, lid_s) or "").strip().lower()
                    if _CREATOR_HASH_RE.fullmatch(resolved) and resolved not in legacy_hashes:
                        legacy_hashes.append(resolved)
                break

    if creator_hash:
        creator_hash = creator_hash.strip().lower()
        if not _CREATOR_HASH_RE.fullmatch(creator_hash):
            creator_hash = ""
    elif clean_cid:
        creator_hash = (
            creator_favorites.get_creator_hash(platform.value, clean_cid) or ""
        ).strip().lower()
    else:
        raise HTTPException(status_code=400, detail="缺少创作者标识")

    if _collect_records is _ORIGINAL_COLLECT_RECORDS:
        indexed = content_index.query_from_disk(
            platform.value,
            creator_hash=creator_hash or "",
            creator_id=clean_cid,
            nickname=fav_nickname,
            unique_id=fav_unique_id,
            extra_hashes=legacy_hashes,
            extra_creator_ids=legacy_ids,
        )
    else:
        collected = _collect_records()
        indexed = content_index.query(
            collected,
            platform.value,
            creator_hash=creator_hash or "",
            creator_id=clean_cid,
            nickname=fav_nickname,
            unique_id=fav_unique_id,
            extra_hashes=legacy_hashes,
            extra_creator_ids=legacy_ids,
        )
    # 先把「有哪些作品」和排序算出来，但只给当前页作品扫本地媒体目录。
    # 作品多的大号有 200–300 条，之前每打开一次都要扫完整批目录、构造完整列表，
    # 前端却只显示 9 条；分页后首屏只做 9 次目录扫描。
    candidates: list[dict] = [
        {
            "sort": int(entry.get("published_at") or 0),
            "id": str(entry.get("id") or ""),
            "indexed": entry,
        }
        for entry in indexed
    ]

    # 链接下载的成品没有整理记录，但反查过作者后会挂上创作者；
    # 已采集按这份关联把它们也算进来，否则「下载了却显示 0」。
    seen_ids = {entry["id"] for entry in indexed}
    for job in link_download_manager.raw_jobs():
        if str(job.get("status") or "") != "completed":
            continue
        job_url = str(job.get("url") or "").strip()
        if social_platform_of_url(job_url) != platform.value:
            continue
        job_hash = str(job.get("creator_hash") or "").strip().lower()
        job_creator = str(job.get("creator_id") or "").strip()
        job_nickname = (
            str(job.get("creator_nickname") or "").strip().lstrip("@").lower()
        )
        all_match_hashes = {h for h in (creator_hash, *legacy_hashes) if h}
        all_match_ids = {cid for cid in (clean_cid, *legacy_ids) if cid}
        matched = bool(job_hash and job_hash in all_match_hashes) or bool(
            job_creator and job_creator in all_match_ids
        ) or bool(fav_nickname and job_nickname == fav_nickname)
        if not matched:
            continue
        item_id = str(job.get("note_id") or "").strip() or str(job.get("id") or "")
        if not item_id or item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        candidates.append(
            {
                "sort": _iso_seconds(job.get("finished_at"))
                or _iso_seconds(job.get("created_at")),
                "id": item_id,
                "download": job,
            }
        )

    candidates.sort(key=lambda candidate: candidate["sort"], reverse=True)
    dated = [
        candidate["indexed"]
        for candidate in candidates
        if "indexed" in candidate
        and int(candidate["indexed"].get("published_at") or 0) > 0
    ]
    newest_entry = (
        max(dated, key=lambda entry: int(entry.get("published_at") or 0))
        if dated
        else None
    )
    oldest_entry = (
        min(dated, key=lambda entry: int(entry.get("published_at") or 0))
        if dated
        else None
    )
    newest_published_at = int(newest_entry.get("published_at") or 0) if newest_entry else 0
    oldest_published_at = int(oldest_entry.get("published_at") or 0) if oldest_entry else 0
    all_ids = [str(candidate.get("id") or "") for candidate in candidates]
    total = len(candidates)
    if page_size:
        start = (page - 1) * page_size
        selected = candidates[start : start + page_size]
    else:
        selected = candidates

    page_note_ids = [
        str(candidate["id"]) for candidate in selected if "indexed" in candidate
    ]
    if _local_media_index is not _ORIGINAL_LOCAL_MEDIA_INDEX:
        media_index = _local_media_index()
    else:
        # 生产路径只按命中的 note_ids 精确查本地媒体目录，不再退回扫描全盘 1800+ 目录。
        media_index = _local_media_entries(platform.value, page_note_ids) if page_note_ids else {}

    items: list[dict] = []
    for candidate in selected:
        if "download" in candidate:
            job = candidate["download"]
            job_path = str(job.get("path") or "").replace("\\", "/")
            local_path = job_path[len("data/"):] if job_path.startswith("data/") else job_path
            has_file = bool(local_path)
            media_url = f"/api/download/media/{job['id']}"
            items.append(
                {
                    "id": str(job.get("note_id") or "").strip() or str(job.get("id") or ""),
                    "title": str(job.get("title") or ""),
                    "url": str(job.get("url") or "").strip(),
                    "cover": f"/api/download/cover/{job['id']}?thumb=1",
                    "likes": 0,
                    "comments": 0,
                    # 下载成品没有作品发布时间，留空，别让详情把 0 显示成 1970 年
                    "published_at": None,
                    "local_video": media_url if has_file else "",
                    "local_download": f"{media_url}?download=1" if has_file else "",
                    "local_path": local_path if has_file else "",
                    "video_bytes": int(job.get("size") or 0),
                    "source_file": f"download:{job['id']}",
                }
            )
            continue

        entry = candidate["indexed"]
        note_id = entry["id"]
        media = media_index.get((platform.value, note_id)) or {}
        video = media.get("video") or {}
        cover = _collected_cover(
            platform.value, note_id, media, entry.get("remote_media") or ""
        )
        items.append(
            {
                "id": note_id,
                "title": entry.get("title") or "",
                "url": entry.get("url") or "",
                "cover": cover,
                "likes": int(entry.get("likes") or 0),
                "comments": int(entry.get("comments") or 0),
                "published_at": int(entry.get("published_at") or 0),
                "local_video": video.get("url") or "",
                "local_download": video.get("download_url") or "",
                "video_bytes": int(video.get("size") or 0),
                "source_file": entry.get("source_file") or "",
            }
        )

    return {
        "creator_hash": creator_hash or "0000000000000000",
        "total": total,
        "ids": all_ids,
        "newest_published_at": newest_published_at,
        "oldest_published_at": oldest_published_at,
        "newest_published_id": str((newest_entry or {}).get("id") or ""),
        "oldest_published_id": str((oldest_entry or {}).get("id") or ""),
        "items": items,
    }
