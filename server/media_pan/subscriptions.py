# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘分享合集追更订阅持久化（``.runtime/pan_subscriptions.json``）。"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

import paths
from .base import PanError

MAX_KNOWN_FIDS = 10000


def _now() -> float:
    return round(time.time(), 3)


class PanSubscriptions:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded_from: Path | None = None
        self._items: List[Dict[str, Any]] = []

    def _file(self) -> Path:
        return paths.RUNTIME_DIR / "pan_subscriptions.json"

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            self._load()
            return [self._public(item) for item in self._items]

    def get(self, sub_id: str) -> Dict[str, Any]:
        with self._lock:
            self._load()
            for item in self._items:
                if item.get("id") == sub_id:
                    return dict(item)
        raise PanError("网盘订阅不存在或已被删除", "not_found", status_code=404)

    def create(
        self,
        *,
        provider: str,
        provider_name: str,
        url: str,
        code: str = "",
        title: str = "",
        known_fids: List[str] | None = None,
    ) -> Dict[str, Any]:
        clean_url = str(url or "").strip()
        if not provider or not clean_url:
            raise PanError("缺少网盘平台或分享链接", "invalid", status_code=400)
        with self._lock:
            self._load()
            for item in self._items:
                if item.get("provider") == provider and item.get("url") == clean_url:
                    return self._public(item)
            now = _now()
            fids = list(dict.fromkeys(str(x) for x in (known_fids or []) if x))[:MAX_KNOWN_FIDS]
            entry: Dict[str, Any] = {
                "id": f"psub_{uuid.uuid4().hex[:10]}",
                "provider": provider,
                "provider_name": provider_name,
                "url": clean_url,
                "code": str(code or "").strip(),
                "title": str(title or clean_url).strip()[:160],
                "known_fids": fids,
                "last_synced_at": now if fids else 0.0,
                "last_added": 0,
                "created_at": now,
            }
            self._items.insert(0, entry)
            self._write()
            return self._public(entry)

    def mark_synced(
        self,
        sub_id: str,
        *,
        known_fids: List[str],
        added: int,
        title: str = "",
    ) -> Dict[str, Any]:
        with self._lock:
            self._load()
            for item in self._items:
                if item.get("id") == sub_id:
                    merged = list(
                        dict.fromkeys(
                            [*(item.get("known_fids") or []), *(str(x) for x in known_fids if x)]
                        )
                    )[-MAX_KNOWN_FIDS:]
                    item["known_fids"] = merged
                    item["last_synced_at"] = _now()
                    item["last_added"] = int(added)
                    if title.strip():
                        item["title"] = title.strip()[:160]
                    self._write()
                    return self._public(item)
        raise PanError("网盘订阅不存在或已被删除", "not_found", status_code=404)

    def delete(self, sub_id: str) -> Dict[str, Any]:
        with self._lock:
            self._load()
            before = len(self._items)
            self._items = [item for item in self._items if item.get("id") != sub_id]
            if len(self._items) == before:
                raise PanError("网盘订阅不存在或已被删除", "not_found", status_code=404)
            self._write()
            return {"status": "ok", "id": sub_id}

    @staticmethod
    def _public(item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": str(item.get("id") or ""),
            "provider": str(item.get("provider") or ""),
            "provider_name": str(item.get("provider_name") or ""),
            "url": str(item.get("url") or ""),
            "code": str(item.get("code") or ""),
            "title": str(item.get("title") or ""),
            "known_count": len(item.get("known_fids") or []),
            "last_synced_at": float(item.get("last_synced_at") or 0.0),
            "last_added": int(item.get("last_added") or 0),
            "created_at": float(item.get("created_at") or 0.0),
        }

    def _load(self) -> None:
        target = self._file()
        if self._loaded_from == target:
            return
        self._loaded_from = target
        self._items = []
        if not target.is_file():
            return
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        items = raw.get("subscriptions") if isinstance(raw, dict) else None
        if isinstance(items, list):
            self._items = [dict(x) for x in items if isinstance(x, dict)]

    def _write(self) -> None:
        target = self._file()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_text(
                json.dumps({"subscriptions": self._items}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, target)
        except OSError:
            pass
