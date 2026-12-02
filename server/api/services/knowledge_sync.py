# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""知识库同步：订阅博主 → 归档作品 → 生成知识卡。

取数顺序：

1. 先收本机已采集到的作品（零风控、秒级）；
2. 本地不足且允许远端时，复用现有整理进程（``crawler_manager``）以
   creator 模式拉一次，进度写进订阅记录，前端轮询即可看到；
3. 作品就位后逐条生成知识卡（规则先落盘，模型可用时再精修），最后为
   本地已有视频的作品补口播转写。转写失败只标注，不影响卡片。
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

from ..schemas.crawler import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
from . import (
    crawler_manager,
    knowledge_analysis,
    knowledge_card,
    knowledge_store,
    platform_auth,
    run_history,
)
from .login_probe import has_local_profile_login_marker, probe_login_state

KB_PLATFORMS = ("dy", "xhs", "bili", "zhihu")
SCOPE_VALUES = ("all", "since90", "latest100", "custom")
CUSTOM_DAYS_MAX = 3650
CUSTOM_COUNT_MAX = 10000
SEARCH_PLATFORMS = ("dy", "bili")

_FETCH_TIMEOUT_SECONDS = 4 * 3600
_TRANSCRIBE_BUDGET_SECONDS = 45 * 60
_RUNNING: Dict[Tuple[str, str], asyncio.Task] = {}

_URL_PATTERNS = (
    ("dy", re.compile(r"(?:douyin|iesdouyin)\.com/(?:share/)?user/([A-Za-z0-9_-]+)", re.I)),
    ("dy", re.compile(r"sec_uid=([A-Za-z0-9_-]+)", re.I)),
    ("xhs", re.compile(r"xiaohongshu\.com/user/profile/([A-Za-z0-9]+)", re.I)),
    ("bili", re.compile(r"space\.bilibili\.com/(\d+)", re.I)),
    ("zhihu", re.compile(r"zhihu\.com/people/([A-Za-z0-9_-]+)", re.I)),
)
_VIDEO_SUFFIXES = (".mp4", ".m4v", ".mov", ".webm", ".flv", ".mkv", ".m3u8")


class SyncError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def parse_profile_url(url: str) -> Tuple[str, str]:
    """Return (platform, creator_id) from a creator profile URL."""
    text = str(url or "").strip()
    if not text:
        raise SyncError("请填写博主主页链接")
    for platform, pattern in _URL_PATTERNS:
        match = pattern.search(text)
        if match and match.group(1):
            return platform, match.group(1)[:300]
    raise SyncError("暂不支持这个链接，请粘贴抖音 / 小红书 / B站 / 知乎的博主主页")


async def expand_short_url(url: str) -> str:
    """Follow douyin / xhs / bilibili short links when the user pastes one."""
    lower = str(url or "").lower()
    if not any(host in lower for host in ("v.douyin.com", "xhslink.com", "b23.tv")):
        return url
    try:
        from ..routers.creators import _expand_short_url_if_needed  # noqa: PLC0415

        return await _expand_short_url_if_needed(url)
    except Exception:  # noqa: BLE001 - 展开失败就走原链接
        return url


async def resolve_nickname(
    platform: str, query: str
) -> List[Dict[str, Any]]:
    if platform not in SEARCH_PLATFORMS:
        raise SyncError("该平台暂不支持昵称搜索，请先用主页链接添加")
    text = str(query or "").strip()
    if not text:
        raise SyncError("请输入博主昵称")
    from . import creator_resolver  # noqa: PLC0415

    results = await creator_resolver.resolve_creators(platform, [text])
    if not results:
        return []
    first = results[0]
    if first.get("error"):
        raise SyncError(str(first["error"])[:200])
    return list(first.get("candidates") or [])


def _progress(
    platform: str,
    creator_id: str,
    *,
    phase: str,
    label: str,
    done: int = 0,
    total: int = 0,
) -> None:
    knowledge_store.update_creator(
        platform,
        creator_id,
        sync_progress={
            "phase": phase,
            "label": label,
            "done": done,
            "total": total,
            "updated_at": knowledge_store.now_iso(),
        },
    )


def _creator_ids_of(note: Dict[str, Any]) -> set[str]:
    raw = note.get("raw") or {}
    values = {
        str(raw.get(key) or "").strip()
        for key in (
            "user_id",
            "sec_uid",
            "author_user_id",
            "uid",
            "creator_id",
            "mid",
            "url_token",
            "user_token",
        )
    }
    values.discard("")
    return values


def _matches_creator(note: Dict[str, Any], creator: Dict[str, Any]) -> bool:
    creator_id = str(creator.get("creator_id") or "").strip()
    if creator_id and creator_id in _creator_ids_of(note):
        return True
    names = {
        str(creator.get(field) or "").strip().lstrip("@").casefold()
        for field in ("nickname", "unique_id")
    }
    names.discard("")
    author = str(note.get("author") or "").strip().lstrip("@").casefold()
    if author and author in names:
        return True
    return False


def _kind_of(note: Dict[str, Any]) -> str:
    raw = note.get("raw") or {}
    media = note.get("media") or []
    if any(str(url).lower().split("?")[0].endswith(_VIDEO_SUFFIXES) for url in media):
        return "video"
    if isinstance(raw.get("video"), dict) or raw.get("video_url") or raw.get("play_url"):
        return "video"
    if str(note.get("platform") or "") == "zhihu":
        return "answer" if raw.get("answer_id") or raw.get("answer_type") else "article"
    return "image"


def _duration_of(raw: Dict[str, Any]) -> int:
    for key in ("duration", "video_duration", "duration_ms"):
        value = raw.get(key)
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number // 1000 if number > 10000 else number
    return 0


def _series_of(raw: Dict[str, Any]) -> str:
    for key in ("mix_info", "mixInfo", "series", "season", "collection", "合集"):
        value = raw.get(key)
        if isinstance(value, dict):
            name = value.get("mix_name") or value.get("name") or value.get("title")
            if name:
                return str(name)[:80]
        elif isinstance(value, str) and value.strip():
            return value.strip()[:80]
    return ""


def _cover_of(note: Dict[str, Any], media_entry: Dict[str, Any]) -> str:
    cover = (media_entry.get("cover") or {}).get("url")
    if cover:
        return str(cover)
    raw = note.get("raw") or {}
    for key in ("cover", "cover_url", "video_cover", "pic"):
        value = raw.get(key)
        if isinstance(value, str) and value.startswith("http"):
            return value[:500]
    media = note.get("media") or []
    return str(media[0])[:500] if media else ""


def _work_from_note(
    note: Dict[str, Any], media_entry: Dict[str, Any]
) -> Dict[str, Any]:
    raw = note.get("raw") or {}
    content_id = str(note.get("id") or "").strip()
    video = media_entry.get("video") or {}
    return {
        "content_id": content_id,
        "kind": _kind_of(note),
        "title": str(note.get("title") or "").strip()[:300],
        "desc": str(note.get("desc") or "").strip(),
        "tags": [str(tag) for tag in (note.get("tags") or [])][:12],
        "duration": _duration_of(raw),
        "published_at": int(note.get("published_at") or 0),
        "likes": int(note.get("likes") or 0),
        "collects": int(note.get("collected") or 0),
        "comments": int(note.get("comments") or 0),
        "shares": int(note.get("shares") or 0),
        "cover": _cover_of(note, media_entry),
        "media_path": str(video.get("path") or ""),
        "url": str(note.get("url") or "").strip(),
        "series": _series_of(raw),
        "source": "note",
        "author": str(note.get("author") or "").strip(),
        "author_avatar": str(raw.get("avatar") or raw.get("author_avatar") or "")[:500],
    }


def collect_local_works(
    platform: str, creator: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """Works already collected on this machine for one creator."""
    from ..routers.data import _collect_records, _local_media_index  # noqa: PLC0415

    notes = _collect_records().get("note", {})
    media_index = _local_media_index()
    works: List[Dict[str, Any]] = []
    for note in notes.values():
        if str(note.get("platform") or "") != platform:
            continue
        if not _matches_creator(note, creator):
            continue
        media_entry = media_index.get((platform, str(note.get("id") or ""))) or {}
        work = _work_from_note(note, media_entry)
        if work["content_id"]:
            works.append(work)
    return works


def _refresh_metrics(works: List[Dict[str, Any]]) -> float:
    """Recompute rate / vs against the median of this creator's works."""
    median = knowledge_card.median_rate(works)
    for work in works:
        current = knowledge_card.rate_of(work)
        work["rate"] = current
        work["vs"] = round(current / median, 2) if median > 0 else 0.0
    return median


def normalize_custom_scope(custom_days: Any, custom_count: Any) -> Tuple[int, int]:
    """Normalise the custom window: exactly one of days / count, both bounded."""
    days = int(custom_days or 0)
    count = int(custom_count or 0)
    if (days > 0) == (count > 0):
        raise SyncError("自定义范围请只填天数或条数其中一项")
    if days and not 1 <= days <= CUSTOM_DAYS_MAX:
        raise SyncError(f"自定义天数需在 1~{CUSTOM_DAYS_MAX} 之间")
    if count and not 1 <= count <= CUSTOM_COUNT_MAX:
        raise SyncError(f"自定义条数需在 1~{CUSTOM_COUNT_MAX} 之间")
    return days, count


def _needs_fetch(
    creator: Dict[str, Any], local_count: int, scope: str
) -> bool:
    if local_count <= 0 or not creator.get("last_sync_at"):
        return True
    if scope == "custom":
        # 自定义窗口是滚动口径：每次同步都要按当前时间/条数重新取一次
        return True
    expected = int(creator.get("work_count") or 0)
    if scope == "latest100":
        return local_count < min(expected or 100, 100)
    if expected and local_count < expected:
        return True
    return False


async def _wait_for_slot(platform: str) -> None:
    manager = crawler_manager.get(platform)
    while manager.is_running or manager.pending_queue:
        await asyncio.sleep(2)


def _crawler_request(
    platform: str,
    creator_id: str,
    scope: str,
    custom_days: int = 0,
    custom_count: int = 0,
) -> CrawlerStartRequest:
    creator_scope = {"all": "all", "since90": "since", "latest100": "latest"}.get(
        scope, "latest"
    )
    payload: Dict[str, Any] = {
        "platform": PlatformEnum(platform),
        "crawler_type": CrawlerTypeEnum.CREATOR,
        "creator_ids": creator_id,
        "creator_scope": creator_scope,
        "enable_comments": False,
        "enable_sub_comments": False,
        # 知识库默认只留文案与封面，视频不落地（与原型底部说明一致）
        "enable_media": False,
        "save_option": "jsonl",
        "origin": "auto",
    }
    if scope == "since90":
        since = datetime.now(timezone.utc) - timedelta(days=90)
        payload["creator_since_date"] = since.date().isoformat()
    if scope == "latest100":
        payload["max_notes_count"] = 100
    if scope == "custom" and custom_days:
        payload["creator_scope"] = "since"
        since = datetime.now(timezone.utc) - timedelta(days=custom_days)
        payload["creator_since_date"] = since.date().isoformat()
    if scope == "custom" and custom_count:
        payload["creator_scope"] = "latest"
        payload["max_notes_count"] = custom_count
    return CrawlerStartRequest(**payload)


async def _login_ready(platform: str) -> bool:
    """同步前确认登录态；缺凭证时不开整理进程（有头整理窗口用户操作不了）。"""
    if platform_auth.get_cookies(platform):
        return True
    if has_local_profile_login_marker(platform):
        return True
    try:
        return await probe_login_state(platform)
    except Exception:  # noqa: BLE001 - 探测失败按未登录处理，宁可提示登录
        return False


async def _fetch_remote(
    platform: str,
    creator_id: str,
    scope: str,
    on_progress,
    custom_days: int = 0,
    custom_count: int = 0,
) -> str:
    """Run one creator-mode crawl and wait for the slot to go idle."""
    if not await _login_ready(platform):
        return (
            "未检测到平台登录态，本次未拉取新作品：已用本地已归档作品生成知识卡；"
            "如需拉取请在「系统管理 › 平台配置」登录该平台后重新同步"
        )
    await _wait_for_slot(platform)
    config = _crawler_request(platform, creator_id, scope, custom_days, custom_count)
    await crawler_manager.enqueue(config)
    manager = crawler_manager.get(platform)
    deadline = time.monotonic() + _FETCH_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        await asyncio.sleep(3)
        progress = manager._read_progress() or {}  # noqa: SLF001 - 进度快照只在这里读
        done = int((progress.get("counts") or {}).get("contents") or 0)
        on_progress(done, 0)
        if not manager.is_running and not manager.pending_queue:
            break
    else:
        return "拉取超时，已用本地已归档作品生成知识卡"
    progress = manager._read_progress() or {}  # noqa: SLF001
    reason = str(progress.get("stop_reason") or "")
    if reason in run_history.FAILURE_REASONS:
        detail = str(progress.get("stop_detail") or "").strip()
        return (
            f"拉取失败：{detail[:160]}"
            if detail
            else "拉取失败，已用本地已归档作品生成知识卡"
        )
    return ""


async def _run_sync(
    platform: str,
    creator_id: str,
    scope: str,
    fetch: bool,
    custom_days: int = 0,
    custom_count: int = 0,
) -> None:
    key = (platform, creator_id)
    try:
        creator = knowledge_store.get_creator(platform, creator_id)
        if creator is None:
            raise SyncError("订阅博主不存在", status_code=404)
        knowledge_store.update_creator(
            platform,
            creator_id,
            state="syncing",
            error="",
        )
        _progress(
            platform,
            creator_id,
            phase="collect",
            label="正在读取本机已采集作品",
        )
        local = await asyncio.to_thread(collect_local_works, platform, creator)
        knowledge_store.merge_works(platform, creator_id, local)

        warning = ""
        if fetch:
            _progress(
                platform,
                creator_id,
                phase="fetch",
                label="正在拉取博主作品",
                done=len(local),
            )

            def on_fetch(done: int, total: int) -> None:
                _progress(
                    platform,
                    creator_id,
                    phase="fetch",
                    label="正在拉取博主作品",
                    done=done,
                    total=total,
                )

            warning = await _fetch_remote(
                platform, creator_id, scope, on_fetch, custom_days, custom_count
            )
            local = await asyncio.to_thread(collect_local_works, platform, creator)
            knowledge_store.merge_works(platform, creator_id, local)

        works = list(knowledge_store.load_works(platform, creator_id).values())
        works.sort(
            key=lambda item: knowledge_analysis.published_seconds(item.get("published_at")),
            reverse=True,
        )
        median = _refresh_metrics(works)
        knowledge_store.merge_works(platform, creator_id, works)
        total = len(works)

        llm_ready = True
        try:
            from .model_settings import resolve_settings  # noqa: PLC0415

            resolve_settings()
        except Exception:  # noqa: BLE001 - 未配置模型就只走规则抽取
            llm_ready = False

        _progress(
            platform,
            creator_id,
            phase="cards",
            label="正在生成知识卡",
            done=0,
            total=total,
        )
        cards = knowledge_store.load_cards(platform, creator_id)
        llm_failures = 0
        for index, work in enumerate(works, start=1):
            if not knowledge_card.card_needs_build(cards.get(work["content_id"]), work):
                if index % 20 == 0 or index == total:
                    _progress(
                        platform,
                        creator_id,
                        phase="cards",
                        label="正在生成知识卡",
                        done=index,
                        total=total,
                    )
                continue
            stored, origin = await knowledge_card.build_card(
                platform,
                creator_id,
                work,
                median,
                use_llm=llm_ready,
                transcribe=False,
            )
            if llm_ready:
                if origin == "llm":
                    llm_failures = 0
                else:
                    llm_failures += 1
                    if llm_failures >= 3:
                        # 模型连不上时逐条等超时会把整轮拖成小时级，先关掉
                        llm_ready = False
                        warning = warning or "模型连续调用失败，本次只生成规则知识卡"
            cards[work["content_id"]] = stored
            if index % 5 == 0 or index == total:
                _progress(
                    platform,
                    creator_id,
                    phase="cards",
                    label="正在生成知识卡",
                    done=index,
                    total=total,
                )

        # 口播段单独补：只处理本地已有视频的作品，失败/超时不影响卡片
        pending_transcript = [
            work
            for work in works
            if work.get("media_path")
            and (cards.get(work["content_id"]) or {}).get("text", {}).get("status")
            in (None, "skipped", "pending")
        ]
        if pending_transcript:
            budget_end = time.monotonic() + _TRANSCRIBE_BUDGET_SECONDS
            for index, work in enumerate(pending_transcript, start=1):
                if time.monotonic() > budget_end:
                    remaining = len(pending_transcript) - index + 1
                    warning = warning or f"还有 {remaining} 条作品未转写，下次同步会继续"
                    break
                _progress(
                    platform,
                    creator_id,
                    phase="transcribe",
                    label="正在转写口播",
                    done=index - 1,
                    total=len(pending_transcript),
                )
                card = cards.get(work["content_id"]) or {}
                try:
                    updated = await knowledge_card.attach_transcript(
                        platform, work, card
                    )
                    knowledge_store.upsert_card(platform, creator_id, updated)
                    cards[work["content_id"]] = updated
                except Exception:  # noqa: BLE001 - 单条失败不拖累整轮
                    continue

        sample = works[0] if works else {}
        knowledge_store.update_creator(
            platform,
            creator_id,
            state="idle",
            error="",
            warning=warning,
            work_count=total,
            synced_count=total,
            nickname=creator.get("nickname")
            or str(sample.get("author") or ""),
            avatar=creator.get("avatar") or str(sample.get("author_avatar") or ""),
            last_sync_at=knowledge_store.now_iso(),
            last_sync_label=datetime.now().strftime("%m-%d %H:%M"),
            sync_progress=None,
        )
    except asyncio.CancelledError:
        knowledge_store.update_creator(
            platform,
            creator_id,
            state="idle",
            error="同步已取消",
            sync_progress=None,
        )
        raise
    except Exception as exc:  # noqa: BLE001 - 失败可见，不把订阅卡在 syncing
        knowledge_store.update_creator(
            platform,
            creator_id,
            state="error",
            error=str(exc)[:300],
            sync_progress=None,
        )
    finally:
        _RUNNING.pop(key, None)


def start_sync(
    platform: str,
    creator_id: str,
    scope: str,
    *,
    fetch: bool = True,
    custom_days: Any = None,
    custom_count: Any = None,
) -> Dict[str, Any]:
    """Schedule one sync. Returns the running flag so the route can answer fast."""
    if platform not in KB_PLATFORMS:
        raise SyncError("知识库暂只支持抖音 / 小红书 / B站 / 知乎")
    if scope not in SCOPE_VALUES:
        raise SyncError("生成范围不合法")
    days, count = 0, 0
    if scope == "custom":
        days, count = normalize_custom_scope(custom_days, custom_count)
    key = (platform, creator_id)
    task = _RUNNING.get(key)
    if task is not None and not task.done():
        raise SyncError("这个博主正在同步，请等这一轮结束", status_code=409)
    creator = knowledge_store.get_creator(platform, creator_id)
    if creator is None:
        raise SyncError("订阅博主不存在", status_code=404)
    # 把本次窗口记住，后续「立即同步」不带参数也能沿用
    remembered: Dict[str, Any] = {"scope": scope}
    if scope == "custom":
        remembered["custom_days"] = days
        remembered["custom_count"] = count
    knowledge_store.update_creator(platform, creator_id, **remembered)
    creator = knowledge_store.get_creator(platform, creator_id) or creator
    local_count = len(knowledge_store.load_works(platform, creator_id))
    should_fetch = fetch and _needs_fetch(creator, local_count, scope)
    _RUNNING[key] = asyncio.create_task(
        _run_sync(platform, creator_id, scope, should_fetch, days, count)
    )
    return {
        "started": True,
        "fetch": should_fetch,
        "local_works": local_count,
    }


def cancel_sync(platform: str, creator_id: str) -> bool:
    task = _RUNNING.get((platform, creator_id))
    if task is None or task.done():
        return False
    task.cancel()
    return True


def is_syncing(platform: str, creator_id: str) -> bool:
    task = _RUNNING.get((platform, creator_id))
    return task is not None and not task.done()
