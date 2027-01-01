# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Async background task manager for private content offline caching with live progress."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

import paths
from . import gallery_archive, source_runtime

TaskKind = Literal["gallery", "novel", "video", "audio"]
TaskStatus = Literal["queued", "running", "completed", "failed", "cancelled"]

_LOCK = threading.RLock()
_TASKS: dict[str, dict[str, Any]] = {}
_HANDLES: dict[str, asyncio.Task[Any]] = {}
_LOOPS: dict[str, asyncio.AbstractEventLoop] = {}
_SEMAPHORES: dict[int, asyncio.Semaphore] = {}
_MAX_HISTORY = 100
_LOADED_KEY = ""
_SEQ_COUNTER = 0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tasks_path() -> Path:
    return paths.RUNTIME_DIR / "private_offline_tasks.json"


def _persist_locked() -> None:
    """Persist task rows (excluding runtime-only internals) so history survives restarts."""
    try:
        target = _tasks_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = [dict(t) for t in _TASKS.values()]
        tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except OSError:
        pass


def _ensure_loaded() -> None:
    """Load persisted task history once per RUNTIME_DIR; interrupted tasks become failed."""
    global _LOADED_KEY, _SEQ_COUNTER
    key = str(_tasks_path())
    if _LOADED_KEY == key:
        return
    _LOADED_KEY = key
    rows: list[dict[str, Any]] = []
    try:
        with open(_tasks_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            rows = [r for r in data if isinstance(r, dict)]
    except (OSError, json.JSONDecodeError):
        rows = []
    with _LOCK:
        _TASKS.clear()
        _HANDLES.clear()
        _LOOPS.clear()
        now = _now_iso()
        for row in rows:
            tid = str(row.get("task_id") or "")
            if not tid:
                continue
            if row.get("status") in ("queued", "running"):
                row["status"] = "failed"
                row["stage"] = "服务重启，任务已中断"
                row["error"] = "服务重启导致离线任务中断，请重新发起缓存"
                row["finished_at"] = now
                row["updated_at"] = now
            _TASKS[tid] = row
        _SEQ_COUNTER = max((int(t.get("_seq") or 0) for t in _TASKS.values()), default=0)


def _get_sem() -> asyncio.Semaphore:
    """Per-event-loop Semaphore(2) so tests / multiple loops never cross-bind."""
    loop = asyncio.get_running_loop()
    key = id(loop)
    sem = _SEMAPHORES.get(key)
    if sem is None:
        sem = asyncio.Semaphore(2)
        _SEMAPHORES[key] = sem
    return sem


def _snapshot(task: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in task.items() if not str(k).startswith("_")}


def _update(task_id: str, **fields: Any) -> None:
    if not task_id:
        return
    with _LOCK:
        row = _TASKS.get(task_id)
        if not row:
            return
        row.update(fields)
        row["updated_at"] = _now_iso()
        _persist_locked()


def _prune_old_locked() -> None:
    if len(_TASKS) <= _MAX_HISTORY:
        return
    finished = [
        (tid, t.get("updated_at") or "")
        for tid, t in _TASKS.items()
        if t.get("status") in ("completed", "failed", "cancelled")
    ]
    finished.sort(key=lambda x: x[1])
    for tid, _ in finished[: max(0, len(_TASKS) - _MAX_HISTORY)]:
        _TASKS.pop(tid, None)
        _HANDLES.pop(tid, None)
        _LOOPS.pop(tid, None)


def list_tasks() -> dict[str, Any]:
    _ensure_loaded()
    with _LOCK:
        items = [_snapshot(t) for t in _TASKS.values()]
    status_order = {"running": 0, "queued": 1, "failed": 2, "completed": 3, "cancelled": 4}
    items.sort(
        key=lambda t: (status_order.get(str(t.get("status")), 9), -(int(t.get("_seq") or 0))),
    )
    for it in items:
        it.pop("_seq", None)
    running_count = sum(1 for t in items if t["status"] == "running")
    queued_count = sum(1 for t in items if t["status"] == "queued")
    completed_count = sum(1 for t in items if t["status"] == "completed")
    failed_count = sum(1 for t in items if t["status"] == "failed")
    return {
        "tasks": items,
        "running_count": running_count,
        "queued_count": queued_count,
        "active_count": running_count + queued_count,
        "completed_count": completed_count,
        "failed_count": failed_count,
    }


def cancel_task(task_id: str) -> bool:
    """Cancel a queued/running task. Safe to call from any thread."""
    _ensure_loaded()
    with _LOCK:
        row = _TASKS.get(task_id)
        if not row:
            return False
        if row["status"] not in ("queued", "running"):
            return False
        row["status"] = "cancelled"
        row["stage"] = "已取消"
        row["finished_at"] = _now_iso()
        row["updated_at"] = row["finished_at"]
        handle = _HANDLES.get(task_id)
        loop = _LOOPS.get(task_id)
        _persist_locked()
    if handle is not None and not handle.done():
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is not None and running_loop is loop:
            handle.cancel()
        elif loop is not None and loop.is_running():
            loop.call_soon_threadsafe(handle.cancel)
        elif running_loop is not None:
            handle.cancel()
    return True


def delete_task(task_id: str) -> bool:
    _ensure_loaded()
    with _LOCK:
        row = _TASKS.get(task_id)
        if not row:
            return False
        if row["status"] in ("queued", "running"):
            return False
        _TASKS.pop(task_id, None)
        _HANDLES.pop(task_id, None)
        _LOOPS.pop(task_id, None)
        _persist_locked()
    return True


def retry_task(task_id: str) -> Optional[dict[str, Any]]:
    """Re-enqueue a failed/cancelled task with its original launch parameters.

    The stale record is removed so the task list doesn't accumulate duplicates.
    For video/audio sources the stale direct stream URL is discarded and
    re-resolved by the plugin (stream links are usually short-lived).
    """
    _ensure_loaded()
    with _LOCK:
        row = _TASKS.get(task_id)
        if not row:
            return None
        if row.get("status") not in ("failed", "cancelled"):
            return None
        launch = row.get("_launch") if isinstance(row.get("_launch"), dict) else {}
        kind = str(row.get("kind") or "gallery")
        source_id = str(row.get("source_id") or "")
        item_id = str(row.get("item_id") or "")
        media_url = str(launch.get("media_url") or "")
        if kind in ("video", "audio") and source_id and item_id:
            media_url = ""
        params: dict[str, Any] = {
            "kind": kind,
            "title": str(row.get("title") or ""),
            "item_key": str(row.get("item_key") or ""),
            "source_id": source_id,
            "source_name": str(row.get("source_name") or ""),
            "item_id": item_id,
            "episode_id": str(launch.get("episode_id") or ""),
            "urls": list(launch.get("urls") or []),
            "media_url": media_url,
            "stream_headers": launch.get("stream_headers") or None,
            "max_pages": int(launch.get("max_pages") or 80),
            "max_chapters": int(launch.get("max_chapters") or 50),
        }
    if not delete_task(task_id):
        return None
    return enqueue_task(**params)


def clear_finished_tasks() -> int:
    _ensure_loaded()
    removed = 0
    with _LOCK:
        to_remove = [
            tid
            for tid, t in _TASKS.items()
            if t.get("status") in ("completed", "failed", "cancelled")
        ]
        for tid in to_remove:
            _TASKS.pop(tid, None)
            _HANDLES.pop(tid, None)
            _LOOPS.pop(tid, None)
            removed += 1
        if removed:
            _persist_locked()
    return removed


# --- Gallery offline task helpers ---


def _extract_direct_pages(ch_dict: dict[str, Any], max_pages: int) -> list[str]:
    page_items = ch_dict.get("pageItems") if isinstance(ch_dict.get("pageItems"), list) else []
    direct_pages = [
        str(p.get("url") or "").strip()
        for p in page_items
        if isinstance(p, dict) and str(p.get("url") or "").strip()
    ]
    if not direct_pages and isinstance(ch_dict.get("pages"), list):
        direct_pages = [str(u).strip() for u in ch_dict["pages"] if str(u).strip()]
    return direct_pages[:max_pages]


async def _resolve_chapter_pages(
    task_id: str,
    source_id: str,
    item_id: str,
    chapter_id: str,
    ch_dict: dict[str, Any],
    allowed: list[str],
    max_pages: int,
    *,
    chapter_label: str = "",
    chapter_index: int = 0,
    chapter_total: int = 0,
    on_progress: Optional[Any] = None,
) -> list[str]:
    """Collect downloadable image URLs for a single chapter (direct or via resolveImage)."""
    direct = _extract_direct_pages(ch_dict, max_pages)
    if direct:
        return direct
    page_items = ch_dict.get("pageItems") if isinstance(ch_dict.get("pageItems"), list) else []
    if not (ch_dict.get("hasResolveImage") and page_items):
        return []
    slice_items = [p for p in page_items[:max_pages] if isinstance(p, dict)]
    total_resolve = len(slice_items)
    resolved_urls: list[str] = []
    batch_size = 4
    for start in range(0, total_resolve, batch_size):
        chunk = slice_items[start : start + batch_size]
        if callable(on_progress):
            try:
                on_progress(
                    start,
                    total_resolve,
                    len(resolved_urls),
                    chapter_label,
                    chapter_index,
                    chapter_total,
                )
            except Exception:
                pass
        coros = [
            source_runtime.invoke_plugin(
                source_id,
                "resolveImage",
                {
                    "id": item_id,
                    **({"chapterId": chapter_id} if chapter_id else {}),
                    "index": int(p.get("index", start + offset)),
                    "token": str(p.get("token") or ""),
                },
                allowed_domains=allowed,
                timeout_sec=25.0,
            )
            for offset, p in enumerate(chunk)
        ]
        settled = await asyncio.gather(*coros, return_exceptions=True)
        for item_res in settled:
            if isinstance(item_res, dict):
                u = str(item_res.get("url") or "").strip()
                if u:
                    resolved_urls.append(u)
        if callable(on_progress):
            try:
                on_progress(
                    min(start + batch_size, total_resolve),
                    total_resolve,
                    len(resolved_urls),
                    chapter_label,
                    chapter_index,
                    chapter_total,
                )
            except Exception:
                pass
    return resolved_urls


_MAX_TOTAL_OFFLINE_PAGES = 2000
_MAX_OFFLINE_CHAPTERS = 200


async def _run_gallery_task(
    task_id: str,
    *,
    item_key: str,
    title: str,
    source_id: str,
    item_id: str,
    urls: list[str],
    max_pages: int,
) -> Optional[str]:
    headers: dict[str, str] = {}
    allowed: list[str] = []
    if source_id:
        headers = await source_runtime.build_plugin_request_headers(source_id)
        proxy_url = source_runtime.effective_proxy_url(source_id)
        try:
            allowed = await source_runtime.get_plugin_allowed_domains(source_id)
        except Exception:
            allowed = []
    else:
        proxy_url = source_runtime.effective_global_proxy_url()

    target_urls = [str(u).strip() for u in urls if str(u).strip()]

    if source_id and item_id and not target_urls:
        _update(task_id, stage="正在获取作品详情与章节列表...", percent=5)
        detail = await source_runtime.invoke_plugin(
            source_id,
            "detail",
            {"id": item_id},
            allowed_domains=allowed,
            timeout_sec=25.0,
        )
        detail_dict = detail if isinstance(detail, dict) else {}
        chapters_raw = detail_dict.get("chapters") or []
        chapters: list[tuple[str, str]] = []
        if isinstance(chapters_raw, list):
            for idx, c in enumerate(chapters_raw, start=1):
                if isinstance(c, dict):
                    cid = str(c.get("id") or c.get("chapterId") or "").strip()
                    ctitle = str(c.get("title") or c.get("name") or "").strip()
                else:
                    cid = str(c or "").strip()
                    ctitle = ""
                if cid:
                    chapters.append((cid, ctitle or f"第 {idx} 话"))
        single_cid = str(detail_dict.get("singleChapterId") or "").strip()
        collected: list[str] = []

        if detail_dict.get("hasChapter") and chapters:
            # Multi-chapter comics: cache every chapter, not just the first one.
            chapters = chapters[:_MAX_OFFLINE_CHAPTERS]
            total_ch = len(chapters)
            for ci, (cid, ctitle) in enumerate(chapters, start=1):
                if len(collected) >= _MAX_TOTAL_OFFLINE_PAGES:
                    break
                _update(
                    task_id,
                    stage=f"正在解析章节 ({ci}/{total_ch})：{ctitle[:20]}",
                    percent=5 + int(((ci - 1) / max(1, total_ch)) * 40),
                )
                try:
                    ch_res = await source_runtime.invoke_plugin(
                        source_id,
                        "chapter",
                        {"id": item_id, "chapterId": cid},
                        allowed_domains=allowed,
                        timeout_sec=25.0,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    continue
                ch_dict = ch_res if isinstance(ch_res, dict) else {}

                def _res_progress(
                    done: int,
                    total: int,
                    got: int,
                    label: str,
                    ch_idx: int,
                    ch_total: int,
                ) -> None:
                    _update(
                        task_id,
                        stage=(
                            f"正在解析高清原图 {ch_idx}/{ch_total}：{label[:14]}"
                            f"（{done}/{total}，已获取 {len(collected) + got} 页）"
                        ),
                        percent=5 + int(((ch_idx - 1) / max(1, ch_total)) * 40),
                    )

                pages = await _resolve_chapter_pages(
                    task_id,
                    source_id,
                    item_id,
                    cid,
                    ch_dict,
                    allowed,
                    max_pages,
                    chapter_label=ctitle,
                    chapter_index=ci,
                    chapter_total=total_ch,
                    on_progress=_res_progress,
                )
                remaining = _MAX_TOTAL_OFFLINE_PAGES - len(collected)
                if remaining > 0:
                    collected.extend(pages[:remaining])
        else:
            cid = single_cid or (chapters[0][0] if chapters else "")
            ch_res: Any = None
            if cid:
                try:
                    ch_res = await source_runtime.invoke_plugin(
                        source_id,
                        "chapter",
                        {"id": item_id, "chapterId": cid},
                        allowed_domains=allowed,
                        timeout_sec=25.0,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    ch_res = None
            if isinstance(ch_res, dict):
                collected.extend(
                    await _resolve_chapter_pages(
                        task_id,
                        source_id,
                        item_id,
                        cid,
                        ch_res,
                        allowed,
                        max_pages,
                    )
                )
            if not collected and isinstance(detail_dict.get("pages"), list):
                collected = [str(u).strip() for u in detail_dict["pages"] if str(u).strip()][:max_pages]

        target_urls = collected

    if not target_urls:
        raise ValueError("未获取到可下载的高清图片链接")

    total_imgs = len(target_urls)
    _update(
        task_id,
        stage=f"正在下载图片 (0/{total_imgs})",
        completed=0,
        total=total_imgs,
        percent=45,
    )

    def _on_img_progress(done: int, total: int) -> None:
        pct = 45 + int((done / max(1, total)) * 54)
        _update(
            task_id,
            stage=f"正在下载图片 ({done}/{total})",
            completed=done,
            total=total,
            percent=min(99, pct),
        )

    stats: dict[str, Any] = {}
    await gallery_archive.download_gallery_to_local(
        item_key,
        title,
        target_urls,
        headers=headers or None,
        proxy_url=proxy_url,
        on_progress=_on_img_progress,
        allowed_domains=allowed or None,
        stats=stats,
    )
    failed = int(stats.get("failed") or 0)
    downloaded = int(stats.get("downloaded") or len(target_urls) - failed)
    _update(task_id, failed=failed, completed=downloaded, total=total_imgs)
    if failed > 0:
        return f"共 {total_imgs} 页，成功缓存 {downloaded} 页，{failed} 页下载失败或返回内容无效"
    return None


_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
_TRAILING_RANGE_RE = re.compile(
    r"([（(【\[])\s*([0-9０-９]+)\s*[-–—~～]\s*([0-9０-９]+)\s*([）)】\]])\s*$"
)
_SINGLE_NUM_RE = re.compile(
    r"(?:[（(【\[]\s*([0-9０-９]+)\s*[）)】\]]|第\s*([0-9０-９]+)\s*[章节话回])\s*$"
)


def _merge_chapter_range_title(title: str, chapters: Any) -> str:
    """When a multi-chapter novel's title ends in a narrow range like （1-2）,
    expand it to cover the highest chapter number found in the chapter list."""
    clean = str(title or "").strip()
    if not clean or not isinstance(chapters, list) or len(chapters) <= 1:
        return clean
    match = _TRAILING_RANGE_RE.search(clean)
    if not match:
        return clean
    open_b, start_s, end_s, close_b = match.groups()
    start_num = int(start_s.translate(_FULLWIDTH_DIGITS))
    end_num = int(end_s.translate(_FULLWIDTH_DIGITS))
    max_end = end_num
    for ch in chapters:
        ch_title = str(ch.get("title") if isinstance(ch, dict) else ch or "").strip()
        if not ch_title:
            continue
        rm = _TRAILING_RANGE_RE.search(ch_title)
        if rm:
            c_end = int(rm.group(3).translate(_FULLWIDTH_DIGITS))
            if c_end > max_end:
                max_end = c_end
            continue
        sm = _SINGLE_NUM_RE.search(ch_title)
        if sm:
            c_num = int((sm.group(1) or sm.group(2)).translate(_FULLWIDTH_DIGITS))
            if c_num > max_end:
                max_end = c_num
    if max_end <= end_num:
        return clean
    return f"{clean[:match.start()]}{open_b}{start_num}-{max_end}{close_b}"


def _chapter_text_from_res(ch_res: Any) -> str:
    if not isinstance(ch_res, dict):
        return ""
    ch_text = str(ch_res.get("text") or "").strip()
    if not ch_text and isinstance(ch_res.get("paragraphs"), list):
        ch_text = "\n\n".join(str(p).strip() for p in ch_res["paragraphs"] if str(p).strip())
    return ch_text


async def _run_novel_task(
    task_id: str,
    *,
    item_key: str,
    title: str,
    source_id: str,
    item_id: str,
    max_chapters: int,
) -> tuple[dict[str, Any], Optional[str]]:
    """Fetch novel chapters and save an offline TXT entry.

    Returns ``(entry, warning)``; ``warning`` is set when some chapters failed
    but the rest were saved successfully.
    """
    _update(task_id, stage="正在获取小说目录...", percent=5)
    allowed = await source_runtime.get_plugin_allowed_domains(source_id)

    detail = await source_runtime.invoke_plugin(
        source_id,
        "detail",
        {"id": item_id},
        allowed_domains=allowed,
        timeout_sec=30.0,
    )
    detail_dict = detail if isinstance(detail, dict) else {}
    resolved_title = str(title or detail_dict.get("title") or item_id).strip()
    raw_authors = detail_dict.get("authors")
    if isinstance(raw_authors, list) and raw_authors:
        author = ", ".join(str(a) for a in raw_authors if a)
    else:
        author = str(detail_dict.get("author") or "").strip()

    raw_chapters = detail_dict.get("chapters") or detail_dict.get("episodes")
    resolved_title = _merge_chapter_range_title(resolved_title, raw_chapters)
    sections: list[str] = []
    chapter_count = 0
    failed_chapters = 0

    if isinstance(raw_chapters, list) and len(raw_chapters) > 0:
        targets = raw_chapters[:max_chapters]
        total_ch = len(targets)
        for idx, ch in enumerate(targets, start=1):
            ch_id = str(ch.get("id") if isinstance(ch, dict) else ch or "").strip()
            ch_title = str((ch.get("title") if isinstance(ch, dict) else "") or f"第 {idx} 章").strip()
            if not ch_id:
                continue
            _update(
                task_id,
                stage=f"正在抓取章节 ({idx}/{total_ch})：{ch_title[:20]}",
                completed=idx - 1,
                total=total_ch,
                percent=10 + int(((idx - 1) / max(1, total_ch)) * 85),
            )
            try:
                ch_res = await source_runtime.invoke_plugin(
                    source_id,
                    "textChapter",
                    {"id": item_id, "chapterId": ch_id},
                    allowed_domains=allowed,
                    timeout_sec=30.0,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                failed_chapters += 1
                continue
            ch_text = _chapter_text_from_res(ch_res)
            if ch_text:
                sections.append(f"=== {ch_title} ===\n\n{ch_text}")
                chapter_count += 1
            else:
                failed_chapters += 1
    else:
        _update(task_id, stage="正在抓取正文...", completed=0, total=1, percent=40)
        single_cid = str(detail_dict.get("singleChapterId") or item_id)
        try:
            ch_res = await source_runtime.invoke_plugin(
                source_id,
                "textChapter",
                {"id": item_id, "chapterId": single_cid},
                allowed_domains=allowed,
                timeout_sec=30.0,
            )
            ch_text = _chapter_text_from_res(ch_res)
            if ch_text:
                sections.append(ch_text)
                chapter_count = 1
            else:
                failed_chapters += 1
        except asyncio.CancelledError:
            raise
        except source_runtime.SourcePluginError:
            failed_chapters += 1
            fallback = str(
                detail_dict.get("text")
                or detail_dict.get("content")
                or detail_dict.get("description")
                or ""
            ).strip()
            if fallback:
                sections.append(fallback)
                chapter_count = 1
                failed_chapters = 0

    if not sections:
        raise ValueError("未能抓取到小说正文内容")

    _update(task_id, stage="正在写入本地 TXT...", completed=chapter_count, total=max(1, chapter_count), percent=95)
    entry = gallery_archive.save_offline_novel(
        item_key=item_key or f"{source_id}:{item_id}",
        title=resolved_title,
        content="\n\n\n".join(sections),
        author=author,
        chapter_count=chapter_count or 1,
    )
    warning = (
        f"共 {chapter_count + failed_chapters} 章，成功 {chapter_count} 章，{failed_chapters} 章抓取失败"
        if failed_chapters > 0
        else None
    )
    return entry, warning


async def _resolve_media_stream(
    source_id: str,
    item_key: str,
    media_kind: Literal["video", "audio"],
    allowed: list[str],
    *,
    item_id: str = "",
    episode_id: str = "",
) -> tuple[str, dict[str, str]]:
    resolved_item_id = (item_id or "").strip() or (item_key.split(":", 1)[1] if ":" in item_key else item_key)
    if ":ep:" in resolved_item_id:
        resolved_item_id = resolved_item_id.split(":ep:", 1)[0]
    invoke_params: dict[str, Any] = {"id": resolved_item_id}
    if episode_id:
        invoke_params["episodeId"] = episode_id
        invoke_params["chapterId"] = episode_id
    media_res = await source_runtime.invoke_plugin(
        source_id,
        "media",
        invoke_params,
        allowed_domains=allowed,
        timeout_sec=30.0,
    )
    media_dict = media_res if isinstance(media_res, dict) else {}
    streams = media_dict.get("streams") if isinstance(media_dict.get("streams"), list) else []
    wanted_audio = media_kind == "audio"
    picked: Optional[dict[str, Any]] = None
    for s in streams:
        if not isinstance(s, dict):
            continue
        su = str(s.get("url") or "").strip()
        if not su:
            continue
        skind = str(s.get("kind") or "").lower()
        if picked is None:
            picked = s
        if wanted_audio and skind == "audio":
            picked = s
            break
        if not wanted_audio and skind == "video":
            picked = s
            break
    picked_headers: dict[str, str] = {}
    target_url = str(media_dict.get("url") or "").strip()
    if picked is not None:
        target_url = str(picked.get("url") or "").strip()
        raw_headers = picked.get("headers")
        if isinstance(raw_headers, dict):
            for k, v in raw_headers.items():
                if k and v:
                    picked_headers[str(k)] = str(v)
    return target_url, picked_headers


async def _run_media_task(
    task_id: str,
    *,
    item_key: str,
    title: str,
    url: str,
    media_kind: Literal["video", "audio"],
    source_id: str,
    item_id: str = "",
    episode_id: str = "",
    stream_headers: Optional[dict[str, str]] = None,
) -> Optional[str]:
    allowed: list[str] = []
    if source_id:
        proxy_url = source_runtime.effective_proxy_url(source_id)
        try:
            allowed = await source_runtime.get_plugin_allowed_domains(source_id)
        except Exception:
            allowed = []
    else:
        proxy_url = source_runtime.effective_global_proxy_url()

    initial_headers: dict[str, str] = dict(stream_headers or {})
    target_url = str(url or "").strip()
    if not target_url and source_id:
        _update(task_id, stage="正在解析媒体播放地址...", percent=10)
        target_url, picked_headers = await _resolve_media_stream(
            source_id,
            item_key,
            media_kind,
            allowed,
            item_id=item_id,
            episode_id=episode_id,
        )
        initial_headers.update(picked_headers)
    if not target_url:
        raise ValueError("未获取到可播放的媒体地址")

    label = "音频" if media_kind == "audio" else "视频"
    # Signed CDN URLs can expire or fail on a specific edge; re-resolve the
    # stream when a download attempt exhausts its in-attempt retries. The
    # deterministic destination + retained .part let later rounds resume.
    max_rounds = 3 if source_id else 1
    last_exc: Optional[Exception] = None
    for round_index in range(max_rounds):
        if round_index > 0:
            if not source_id:
                break
            _update(task_id, stage="播放地址失效，正在重新解析...", percent=15)
            try:
                fresh_url, fresh_headers = await _resolve_media_stream(
                    source_id,
                    item_key,
                    media_kind,
                    allowed,
                    item_id=item_id,
                    episode_id=episode_id,
                )
            except Exception:
                fresh_url, fresh_headers = "", {}
            if fresh_url:
                target_url = fresh_url
                initial_headers.update(fresh_headers)
            await asyncio.sleep(2.0)

        resolved_headers = dict(initial_headers)
        if source_id:
            headers = await source_runtime.build_plugin_request_headers(source_id, target_url=target_url)
        else:
            headers = {}
        for k, v in resolved_headers.items():
            if k and v:
                headers[str(k)] = str(v)

        _update(task_id, stage=f"正在下载并封装{label}...", completed=0, total=1, percent=25)
        last_progress = {"at": 0.0, "percent": -1, "stage": ""}

        def _on_progress(downloaded: int, total: int) -> None:
            now = time.monotonic()
            mb = downloaded / (1024 * 1024)
            percent = 25
            stage = f"正在下载{label}... 已接收 {mb:.1f} MB"
            if total > 0:
                ratio = max(0.0, min(1.0, downloaded / total))
                percent = 25 + int(ratio * 70)
                stage = f"正在下载{label}... {mb:.1f}/{total / (1024 * 1024):.1f} MB"
            if now - last_progress["at"] < 0.8 and percent == last_progress["percent"]:
                return
            if percent == last_progress["percent"] and stage == last_progress["stage"]:
                return
            last_progress["at"] = now
            last_progress["percent"] = percent
            last_progress["stage"] = stage
            _update(task_id, stage=stage, percent=min(95, percent))

        try:
            await gallery_archive.download_media_to_local(
                item_key,
                title,
                target_url,
                media_kind=media_kind,
                headers=headers or None,
                proxy_url=proxy_url,
                allowed_domains=allowed or None,
                progress_callback=_on_progress,
            )
            _update(task_id, completed=1, total=1)
            return None
        except Exception as exc:
            last_exc = exc
            if round_index + 1 >= max_rounds:
                raise
    if last_exc is not None:
        raise last_exc
    return None


def enqueue_task(
    *,
    kind: TaskKind,
    title: str,
    item_key: str = "",
    source_id: str = "",
    source_name: str = "",
    item_id: str = "",
    episode_id: str = "",
    urls: Optional[list[str]] = None,
    media_url: str = "",
    stream_headers: Optional[dict[str, str]] = None,
    max_pages: int = 80,
    max_chapters: int = 50,
) -> dict[str, Any]:
    global _SEQ_COUNTER
    _ensure_loaded()
    norm_key = item_key.strip() or (f"{source_id}:{item_id}" if source_id and item_id else f"{kind}:{uuid.uuid4().hex[:8]}")

    with _LOCK:
        for existing in _TASKS.values():
            if existing.get("item_key") == norm_key and existing.get("status") in ("queued", "running"):
                snap = _snapshot(existing)
                snap.pop("_seq", None)
                return snap

        _SEQ_COUNTER += 1
        task_id = f"dl_{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        record: dict[str, Any] = {
            "task_id": task_id,
            "item_key": norm_key,
            "source_id": source_id,
            "source_name": source_name or source_id,
            "item_id": item_id,
            "title": title or item_id or "离线任务",
            "kind": kind,
            "status": "queued",
            "stage": "排队等待中...",
            "completed": 0,
            "failed": 0,
            "total": 0,
            "percent": 0,
            "error": "",
            "created_at": now,
            "updated_at": now,
            "finished_at": "",
            "_seq": _SEQ_COUNTER,
            "_launch": {
                "episode_id": episode_id,
                "urls": list(urls or []),
                "media_url": media_url,
                "stream_headers": dict(stream_headers or {}),
                "max_pages": max_pages,
                "max_chapters": max_chapters,
            },
        }
        _TASKS[task_id] = record
        _prune_old_locked()
        _persist_locked()

    async def _runner() -> None:
        try:
            async with _get_sem():
                with _LOCK:
                    if _TASKS.get(task_id, {}).get("status") == "cancelled":
                        return
                _update(task_id, status="running", stage="准备开始...", percent=2)
                warning: Optional[str] = None
                if kind == "gallery":
                    warning = await _run_gallery_task(
                        task_id,
                        item_key=norm_key,
                        title=title or item_id or "gallery",
                        source_id=source_id,
                        item_id=item_id,
                        urls=list(urls or []),
                        max_pages=max_pages,
                    )
                elif kind == "novel":
                    _entry, warning = await _run_novel_task(
                        task_id,
                        item_key=norm_key,
                        title=title or item_id or "novel",
                        source_id=source_id,
                        item_id=item_id,
                        max_chapters=max_chapters,
                    )
                else:
                    warning = await _run_media_task(
                        task_id,
                        item_key=norm_key,
                        title=title or item_id or "media",
                        url=media_url,
                        media_kind="audio" if kind == "audio" else "video",
                        source_id=source_id,
                        item_id=item_id,
                        episode_id=episode_id,
                        stream_headers=stream_headers,
                    )
                with _LOCK:
                    if _TASKS.get(task_id, {}).get("status") == "cancelled":
                        return
                if warning:
                    _update(
                        task_id,
                        status="completed",
                        stage="离线缓存已完成（部分内容失败）",
                        error=str(warning)[:240],
                        percent=100,
                        finished_at=_now_iso(),
                    )
                else:
                    _update(
                        task_id,
                        status="completed",
                        stage="离线缓存已完成",
                        percent=100,
                        finished_at=_now_iso(),
                    )
        except asyncio.CancelledError:
            _update(
                task_id,
                status="cancelled",
                stage="已取消",
                finished_at=_now_iso(),
            )
        except Exception as exc:
            _update(
                task_id,
                status="failed",
                stage="下载失败",
                error=str(exc)[:240],
                finished_at=_now_iso(),
            )

    loop = asyncio.get_running_loop()
    handle = loop.create_task(_runner())
    with _LOCK:
        _HANDLES[task_id] = handle
        _LOOPS[task_id] = loop
        snap = _snapshot(_TASKS[task_id])
    snap.pop("_seq", None)
    return snap


def enqueue_series_media_tasks(
    *,
    source_id: str,
    source_name: str = "",
    item_id: str,
    title: str = "",
    media_kind: Literal["video", "audio"] = "video",
    episodes: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Enqueue individual offline download tasks for each episode of a series."""
    created: list[dict[str, Any]] = []
    base_title = str(title or item_id or "合集").strip()
    for idx, ep in enumerate(episodes[:100], start=1):
        ep_id = str(ep.get("id") or "").strip()
        if not ep_id:
            continue
        ep_title = str(ep.get("title") or f"第{idx}集").strip()
        ep_url = str(ep.get("url") or "").strip()
        task = enqueue_task(
            kind=media_kind,
            title=f"{base_title} · {ep_title}",
            item_key=f"{source_id}:{item_id}:ep:{ep_id}",
            source_id=source_id,
            source_name=source_name or source_id,
            item_id=item_id,
            episode_id=ep_id,
            media_url=ep_url,
        )
        created.append(task)
    return created