# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""应用内通知：事件存储、去重、环形保留与 WebSocket 推送。

通知只存本机 ``.runtime/notifications.json``，文案不由后端拼接：后端存
``*_key + params``，由前端按当前语言渲染。所有 emit 都是 best-effort，写入
失败只记日志，绝不影响采集/下载主流程。
"""

import asyncio
import json
import logging
import os
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from paths import RUNTIME_DIR

logger = logging.getLogger(__name__)

NOTIFICATIONS_PATH = RUNTIME_DIR / "notifications.json"
MAX_ITEMS = 500
MAX_AGE_DAYS = 7

CATEGORIES = {"crawl", "download", "account", "publish", "system"}
LEVELS = {"info", "good", "warn", "bad"}


def _now() -> datetime:
    return datetime.now().astimezone()


def _parse_ts(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _new_id(now: datetime) -> str:
    return f"ntf_{now.strftime('%Y%m%d_%H%M%S_%f')[:21]}_{uuid.uuid4().hex[:4]}"


class NotificationStore:
    def __init__(
        self,
        path: Path = NOTIFICATIONS_PATH,
        max_items: int = MAX_ITEMS,
        max_age_days: int = MAX_AGE_DAYS,
    ) -> None:
        self._path = path
        self._max_items = max_items
        self._max_age_days = max_age_days
        self._lock = threading.RLock()
        self._items: list[dict] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._subscribers: set[asyncio.Queue] = set()
        self._load()

    # ---- lifecycle -------------------------------------------------

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Remember the API event loop so worker threads can push frames."""
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    # ---- persistence ----------------------------------------------

    def _load(self) -> None:
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("load notifications failed: %s", exc)
            return
        if isinstance(data, dict):
            data = data.get("items")
        if not isinstance(data, list):
            return
        items = [item for item in data if isinstance(item, dict) and item.get("id")]
        items.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        with self._lock:
            self._items = self._trim(items)

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._path.with_name(self._path.name + ".tmp")
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(self._items, handle, ensure_ascii=False)
        os.replace(temp_path, self._path)

    def _trim(self, items: list[dict]) -> list[dict]:
        cutoff = _now() - timedelta(days=self._max_age_days)
        kept = []
        for item in items:
            created = _parse_ts(item.get("created_at"))
            if created is not None and created < cutoff:
                continue
            kept.append(item)
            if len(kept) >= self._max_items:
                break
        return kept

    # ---- writes ----------------------------------------------------

    def publish(
        self,
        type: str,
        category: str,
        level: str,
        title_key: str,
        title_params: Optional[dict] = None,
        body_key: str = "",
        body_params: Optional[dict] = None,
        detail: str = "",
        dedupe_key: str = "",
        action: Optional[dict] = None,
        origin: str = "auto",
        toast: bool = True,
    ) -> Optional[dict]:
        """Record one notification and broadcast it. Never raises."""
        try:
            return self._publish(
                type=type,
                category=category,
                level=level,
                title_key=title_key,
                title_params=title_params,
                body_key=body_key,
                body_params=body_params,
                detail=detail,
                dedupe_key=dedupe_key,
                action=action,
                origin=origin,
                toast=toast,
            )
        except Exception as exc:  # noqa: BLE001 - 通知失败不能影响主流程
            logger.warning("publish notification failed: %s", exc)
            return None

    def _publish(
        self,
        *,
        type: str,
        category: str,
        level: str,
        title_key: str,
        title_params: Optional[dict],
        body_key: str,
        body_params: Optional[dict],
        detail: str,
        dedupe_key: str,
        action: Optional[dict],
        origin: str,
        toast: bool,
    ) -> dict:
        now = _now()
        record = {
            "id": _new_id(now),
            "type": type,
            "category": category if category in CATEGORIES else "system",
            "level": level if level in LEVELS else "info",
            "created_at": now.isoformat(timespec="seconds"),
            "title_key": title_key,
            "title_params": title_params or {},
            "body_key": body_key,
            "body_params": body_params or {},
            "detail": str(detail or "")[:2000],
            "dedupe_key": dedupe_key,
            "action": action or None,
            "origin": origin,
            "toast": bool(toast),
            "read": False,
        }
        with self._lock:
            existing = None
            if dedupe_key:
                existing = next(
                    (item for item in self._items if item.get("dedupe_key") == dedupe_key),
                    None,
                )
            if existing is not None:
                # 同一事件重复上报：就地更新，保留 id/created_at/已读态
                existing.update(
                    {
                        key: record[key]
                        for key in (
                            "type",
                            "category",
                            "level",
                            "title_key",
                            "title_params",
                            "body_key",
                            "body_params",
                            "detail",
                            "action",
                            "origin",
                            "toast",
                        )
                    }
                )
                record_out = dict(existing)
            else:
                self._items.insert(0, record)
                self._items = self._trim(self._items)
                record_out = record
            try:
                self._save()
            except OSError as exc:
                logger.warning("save notifications failed: %s", exc)
        self._broadcast({"type": "notification", "data": record_out})
        return record_out

    def mark_read(self, ids: list[str]) -> int:
        wanted = {str(item) for item in ids if str(item or "").strip()}
        if not wanted:
            return self.unread_count()
        with self._lock:
            changed = False
            for item in self._items:
                if item.get("id") in wanted and not item.get("read"):
                    item["read"] = True
                    changed = True
            if changed:
                try:
                    self._save()
                except OSError as exc:
                    logger.warning("save notifications failed: %s", exc)
        return self.unread_count()

    def mark_all_read(self) -> int:
        with self._lock:
            changed = False
            for item in self._items:
                if not item.get("read"):
                    item["read"] = True
                    changed = True
            if changed:
                try:
                    self._save()
                except OSError as exc:
                    logger.warning("save notifications failed: %s", exc)
        return 0

    # ---- reads -----------------------------------------------------

    def unread_count(self) -> int:
        with self._lock:
            return sum(1 for item in self._items if not item.get("read"))

    def unread_counts(self) -> dict[str, int]:
        counts = {category: 0 for category in CATEGORIES}
        with self._lock:
            for item in self._items:
                if not item.get("read"):
                    category = str(item.get("category") or "system")
                    counts[category] = counts.get(category, 0) + 1
        return counts

    def last_id(self) -> Optional[str]:
        with self._lock:
            return self._items[0]["id"] if self._items else None

    def _index_of(self, items: list[dict], item_id: str) -> Optional[int]:
        for index, item in enumerate(items):
            if item.get("id") == item_id:
                return index
        return None

    def list(
        self,
        limit: int = 50,
        before_id: Optional[str] = None,
        since_id: Optional[str] = None,
        unread_only: bool = False,
    ) -> dict:
        with self._lock:
            items = list(self._items)
        if since_id:
            index = self._index_of(items, str(since_id))
            if index is not None:
                items = items[:index]
        elif before_id:
            index = self._index_of(items, str(before_id))
            if index is not None:
                items = items[index + 1:]
        if unread_only:
            items = [item for item in items if not item.get("read")]
        limit = max(1, min(int(limit or 50), 200))
        has_more = len(items) > limit
        return {
            "items": items[:limit],
            "unread_count": self.unread_count(),
            "unread_counts": self.unread_counts(),
            "last_id": self.last_id(),
            "has_more": has_more,
        }

    def summary(self) -> dict:
        return {
            "unread_count": self.unread_count(),
            "unread_counts": self.unread_counts(),
            "last_id": self.last_id(),
        }

    # ---- broadcast -------------------------------------------------

    def _broadcast(self, frame: dict) -> None:
        if not self._subscribers:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        for queue in list(self._subscribers):
            try:
                loop.call_soon_threadsafe(queue.put_nowait, frame)
            except RuntimeError:
                self._subscribers.discard(queue)


notification_store = NotificationStore()


def emit(*args: Any, **kwargs: Any) -> Optional[dict]:
    """Module-level shorthand used by task call sites."""
    return notification_store.publish(*args, **kwargs)
