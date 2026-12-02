# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""知识库文件型存储（单用户，跟随数据目录）。

布局（`RUNTIME_DIR/knowledge`）::

    creators.json                         订阅博主索引
    works_{platform}_{creator_id}.json    该博主全部作品（按 content_id 索引）
    cards_{platform}_{creator_id}.json    该博主全部知识卡（按 content_id 索引）
    analysis_{platform}_{creator_id}.json 分析结果缓存（带作品指纹）
    pool.json                             选题池

写入一律 ``.tmp`` 后 ``os.replace``，与 ``creator_favorites`` 保持一致。
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import paths

_LOCK = threading.RLock()
_SAFE_RE = re.compile(r"[^0-9A-Za-z._-]+")
_ID_LIMIT = 120
MAX_CREATORS = 200
MAX_POOL = 500


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def kb_dir() -> Path:
    return paths.RUNTIME_DIR / "knowledge"


def _creators_path() -> Path:
    return kb_dir() / "creators.json"


def _pool_path() -> Path:
    return kb_dir() / "pool.json"


def _safe_id(value: str) -> str:
    text = _SAFE_RE.sub("_", str(value or "").strip())[:_ID_LIMIT]
    return text.strip("._") or "unknown"


def _shard(name: str, platform: str, creator_id: str) -> Path:
    return kb_dir() / f"{name}_{_safe_id(platform)}__{_safe_id(creator_id)}.json"


def works_path(platform: str, creator_id: str) -> Path:
    return _shard("works", platform, creator_id)


def cards_path(platform: str, creator_id: str) -> Path:
    return _shard("cards", platform, creator_id)


def analysis_path(platform: str, creator_id: str) -> Path:
    return _shard("analysis", platform, creator_id)


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    os.replace(temp_path, path)


def _creator_key(platform: str, creator_id: str) -> tuple[str, str]:
    return str(platform or ""), str(creator_id or "")


# ---------------------------------------------------------------- creators


def list_creators() -> List[Dict[str, Any]]:
    rows = _read_json(_creators_path(), [])
    if not isinstance(rows, list):
        return []
    rows = [item for item in rows if isinstance(item, dict)]
    return sorted(rows, key=lambda item: int(item.get("position") or 0))


def get_creator(platform: str, creator_id: str) -> Optional[Dict[str, Any]]:
    key = _creator_key(platform, creator_id)
    for item in list_creators():
        if _creator_key(item.get("platform"), item.get("creator_id")) == key:
            return item
    return None


def upsert_creator(payload: Dict[str, Any]) -> Dict[str, Any]:
    platform = str(payload.get("platform") or "").strip()
    creator_id = str(payload.get("creator_id") or "").strip()
    if not platform or not creator_id:
        raise ValueError("platform 与 creator_id 均为必填")
    with _LOCK:
        rows = list_creators()
        now = now_iso()
        target = None
        for item in rows:
            if _creator_key(item.get("platform"), item.get("creator_id")) == (
                platform,
                creator_id,
            ):
                target = item
                break
        if target is None:
            entry: Dict[str, Any] = {
                "platform": platform,
                "creator_id": creator_id,
                "position": 0,
                "created_at": now,
            }
            rows.insert(0, entry)
        else:
            entry = target
        for field, value in payload.items():
            if field in ("platform", "creator_id", "position", "created_at"):
                continue
            if value is not None:
                entry[field] = value
        entry["updated_at"] = now
        for index, item in enumerate(rows):
            item["position"] = index
        _write_json(_creators_path(), rows[:MAX_CREATORS])
        return dict(entry)


def update_creator(platform: str, creator_id: str, **patch: Any) -> Optional[Dict[str, Any]]:
    with _LOCK:
        rows = list_creators()
        key = _creator_key(platform, creator_id)
        for item in rows:
            if _creator_key(item.get("platform"), item.get("creator_id")) != key:
                continue
            for field, value in patch.items():
                item[field] = value
            item["updated_at"] = now_iso()
            _write_json(_creators_path(), rows)
            return dict(item)
    return None


def delete_creator(platform: str, creator_id: str) -> bool:
    with _LOCK:
        rows = list_creators()
        key = _creator_key(platform, creator_id)
        remaining = [
            item
            for item in rows
            if _creator_key(item.get("platform"), item.get("creator_id")) != key
        ]
        if len(remaining) == len(rows):
            return False
        for index, item in enumerate(remaining):
            item["position"] = index
        _write_json(_creators_path(), remaining)
        for path in (
            works_path(platform, creator_id),
            cards_path(platform, creator_id),
            analysis_path(platform, creator_id),
        ):
            try:
                path.unlink()
            except OSError:
                pass
        return True


# ------------------------------------------------------------------- works


def load_works(platform: str, creator_id: str) -> Dict[str, Dict[str, Any]]:
    data = _read_json(works_path(platform, creator_id), {})
    return data if isinstance(data, dict) else {}


def merge_works(
    platform: str, creator_id: str, works: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Upsert works by content_id. Existing metrics refresh, nothing is removed."""
    with _LOCK:
        existing = load_works(platform, creator_id)
        now = now_iso()
        added = 0
        updated = 0
        for work in works:
            content_id = str(work.get("content_id") or "").strip()
            if not content_id:
                continue
            previous = existing.get(content_id)
            if previous is None:
                added += 1
            else:
                updated += 1
            merged = dict(previous or {})
            for field, value in work.items():
                if value is not None:
                    merged[field] = value
            merged.setdefault("first_seen_at", now)
            merged["updated_at"] = now
            existing[content_id] = merged
        _write_json(works_path(platform, creator_id), existing)
        return {"added": added, "updated": updated, "total": len(existing)}


def get_work(platform: str, creator_id: str, content_id: str) -> Optional[Dict[str, Any]]:
    return load_works(platform, creator_id).get(str(content_id))


def find_work(platform: str, content_id: str) -> Optional[Dict[str, Any]]:
    """Locate one work without knowing its creator (card endpoint contract)."""
    for creator in list_creators():
        if str(creator.get("platform") or "") != str(platform or ""):
            continue
        work = get_work(platform, str(creator.get("creator_id") or ""), content_id)
        if work is not None:
            return work
    return None


def delete_works(platform: str, creator_id: str, content_ids: List[str]) -> int:
    with _LOCK:
        existing = load_works(platform, creator_id)
        removed = 0
        for content_id in content_ids:
            if existing.pop(str(content_id), None) is not None:
                removed += 1
        if removed:
            _write_json(works_path(platform, creator_id), existing)
        return removed


def works_fingerprint(platform: str, creator_id: str) -> str:
    """Cheap change detector: count + newest updated_at of the work index."""
    works = load_works(platform, creator_id)
    newest = max((str(item.get("updated_at") or "") for item in works.values()), default="")
    return f"{len(works)}:{newest}"


# ------------------------------------------------------------------- cards


def load_cards(platform: str, creator_id: str) -> Dict[str, Dict[str, Any]]:
    data = _read_json(cards_path(platform, creator_id), {})
    return data if isinstance(data, dict) else {}


def get_card(platform: str, creator_id: str, content_id: str) -> Optional[Dict[str, Any]]:
    return load_cards(platform, creator_id).get(str(content_id))


def find_card(platform: str, content_id: str) -> Optional[Dict[str, Any]]:
    for creator in list_creators():
        if str(creator.get("platform") or "") != str(platform or ""):
            continue
        card = get_card(platform, str(creator.get("creator_id") or ""), content_id)
        if card is not None:
            return card
    return None


def upsert_card(platform: str, creator_id: str, card: Dict[str, Any]) -> Dict[str, Any]:
    content_id = str(card.get("content_id") or "").strip()
    if not content_id:
        raise ValueError("card.content_id 必填")
    with _LOCK:
        cards = load_cards(platform, creator_id)
        merged = dict(cards.get(content_id) or {})
        merged.update(card)
        merged["content_id"] = content_id
        merged["updated_at"] = now_iso()
        cards[content_id] = merged
        _write_json(cards_path(platform, creator_id), cards)
        return merged


def delete_cards(platform: str, creator_id: str, content_ids: List[str]) -> int:
    with _LOCK:
        cards = load_cards(platform, creator_id)
        removed = 0
        for content_id in content_ids:
            if cards.pop(str(content_id), None) is not None:
                removed += 1
        if removed:
            _write_json(cards_path(platform, creator_id), cards)
        return removed


# ---------------------------------------------------------------- analysis


def load_analysis(platform: str, creator_id: str) -> Optional[Dict[str, Any]]:
    data = _read_json(analysis_path(platform, creator_id), None)
    return data if isinstance(data, dict) else None


def save_analysis(platform: str, creator_id: str, payload: Dict[str, Any]) -> None:
    with _LOCK:
        _write_json(analysis_path(platform, creator_id), payload)


# -------------------------------------------------------------------- pool


def list_pool() -> List[Dict[str, Any]]:
    data = _read_json(_pool_path(), [])
    if not isinstance(data, list):
        return []
    rows = [item for item in data if isinstance(item, dict)]
    return sorted(rows, key=lambda item: str(item.get("created_at") or ""), reverse=True)


def _pool_ref_id(item: Dict[str, Any]) -> str:
    refs = item.get("refs")
    if not isinstance(refs, list) or not refs:
        return ""
    first = refs[0] if isinstance(refs[0], dict) else {}
    return str(first.get("content_id") or "")


def upsert_pool(item: Dict[str, Any]) -> Dict[str, Any]:
    pool_id = str(item.get("id") or "").strip()
    with _LOCK:
        rows = list_pool()
        now = now_iso()
        entry: Optional[Dict[str, Any]] = None
        if pool_id:
            entry = next((row for row in rows if str(row.get("id")) == pool_id), None)
        else:
            # 同一作品重复点「加入选题池」按引用去重，保留已有状态
            ref_id = _pool_ref_id(item)
            creator = str(item.get("creator") or "")
            if ref_id:
                entry = next(
                    (
                        row
                        for row in rows
                        if _pool_ref_id(row) == ref_id
                        and str(row.get("creator") or "") == creator
                    ),
                    None,
                )
        created = entry is None
        if created:
            pool_id = pool_id or f"pool_{int(datetime.now(timezone.utc).timestamp() * 1000)}"
            entry = {"id": pool_id, "status": "todo", "created_at": now}
            rows.insert(0, entry)
        for field, value in item.items():
            if field in ("id", "created_at"):
                continue
            # 去重命中已有条目时状态由用户维护，不能被请求体的默认 todo 打回
            if field == "status" and not created:
                continue
            if value is not None:
                entry[field] = value
        entry["updated_at"] = now
        _write_json(_pool_path(), rows[:MAX_POOL])
        return dict(entry)


def update_pool(pool_id: str, **patch: Any) -> Optional[Dict[str, Any]]:
    with _LOCK:
        rows = list_pool()
        for entry in rows:
            if str(entry.get("id")) != str(pool_id):
                continue
            for field, value in patch.items():
                entry[field] = value
            entry["updated_at"] = now_iso()
            _write_json(_pool_path(), rows)
            return dict(entry)
    return None


def delete_pool(pool_id: str) -> bool:
    with _LOCK:
        rows = list_pool()
        remaining = [entry for entry in rows if str(entry.get("id")) != str(pool_id)]
        if len(remaining) == len(rows):
            return False
        _write_json(_pool_path(), remaining)
        return True


def delete_pool_by_status(status: str) -> int:
    with _LOCK:
        rows = list_pool()
        remaining = [entry for entry in rows if str(entry.get("status")) != status]
        removed = len(rows) - len(remaining)
        if removed:
            _write_json(_pool_path(), remaining)
        return removed


# ------------------------------------------------------------------ stats


def storage_stats() -> Dict[str, Any]:
    """Subscription count, work count and on-disk footprint for the rail footer."""
    total_works = 0
    creators = list_creators()
    for creator in creators:
        platform = str(creator.get("platform") or "")
        creator_id = str(creator.get("creator_id") or "")
        total_works += len(load_works(platform, creator_id))
    size = 0
    folder = kb_dir()
    if folder.is_dir():
        for path in folder.glob("*.json"):
            try:
                size += path.stat().st_size
            except OSError:
                continue
    return {"creators": len(creators), "works": total_works, "bytes": size}
