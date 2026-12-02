# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Local content favorites shared by the WebUI and the data views.

Single-user, file-backed: entries are keyed by (platform, note_id) and keep a
snapshot of the note so the favorites view can still show what was saved after
the crawl files are cleaned up. Saving an existing key refreshes the snapshot.
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

import paths


def _contents_path() -> Path:
    # 跟随 set_data_home 迁移后的数据目录，不能在导入时固化成常量。
    return paths.RUNTIME_DIR / "content_favorites.json"
MAX_CONTENTS = 1000
SNAPSHOT_FIELDS = (
    "title",
    "desc",
    "author",
    "likes",
    "collected",
    "comments",
    "shares",
    "keyword",
    "url",
    "published_at",
    "media",
    "tags",
    "source_file",
    "creator_hash",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _next_saved_at(favorites: list[dict]) -> str:
    """A timestamp newer than every entry already stored.

    The system clock can report the same microsecond for two saves in a row,
    which leaves the newest-first order ambiguous.
    """
    now = _now()
    latest = max((str(item.get("saved_at") or "") for item in favorites), default="")
    if not latest or now > latest:
        return now
    try:
        bumped = datetime.fromisoformat(latest) + timedelta(microseconds=1)
    except ValueError:
        return now
    return bumped.isoformat(timespec="microseconds")


def _read_all() -> list[dict]:
    target_path = _contents_path()
    try:
        with open(target_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _write_all(items: list[dict]) -> None:
    target_path = _contents_path()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.with_name(target_path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False)
    os.replace(temp_path, target_path)


def _key(item: dict) -> tuple[str, str]:
    return str(item.get("platform") or ""), str(item.get("note_id") or "")


def load_contents(platform: Optional[str] = None) -> list[dict]:
    favorites = _read_all()
    if platform:
        favorites = [item for item in favorites if item.get("platform") == platform]
    favorites.sort(key=lambda item: str(item.get("saved_at") or ""), reverse=True)
    return favorites


def save_content(platform: str, note_id: str, snapshot: dict) -> dict:
    platform = platform.strip()
    note_id = note_id.strip()
    if not platform or not note_id:
        raise ValueError("platform and note_id are required")

    favorites = _read_all()
    existing = next(
        (item for item in favorites if _key(item) == (platform, note_id)),
        None,
    )
    now = _now()
    entry = {"platform": platform, "note_id": note_id}
    for field in SNAPSHOT_FIELDS:
        if field in snapshot and snapshot[field] is not None:
            entry[field] = snapshot[field]
    entry["created_at"] = existing.get("created_at") if existing else now
    entry["saved_at"] = _next_saved_at(favorites)
    favorites = [item for item in favorites if _key(item) != (platform, note_id)]
    favorites.append(entry)
    favorites.sort(key=lambda item: str(item.get("saved_at") or ""), reverse=True)
    _write_all(favorites[:MAX_CONTENTS])
    return entry


def delete_content(platform: str, note_id: str) -> bool:
    favorites = _read_all()
    raw_nid = note_id.strip()
    clean_nid = raw_nid[3:] if raw_nid.startswith("dl_") else raw_nid
    target_nids = {raw_nid, clean_nid, f"dl_{clean_nid}"}
    remaining = [
        item
        for item in favorites
        if _key(item) != (platform, raw_nid)
        and _key(item) != (platform, clean_nid)
        and str(item.get("note_id") or "") not in target_nids
    ]
    if len(remaining) == len(favorites):
        return False
    _write_all(remaining)
    return True


def remove_contents(platform: str, note_ids: Iterable[str]) -> int:
    """Drop favorites for notes deleted from the local data files."""
    targets = {str(note_id).strip() for note_id in note_ids if str(note_id).strip()}
    if not targets:
        return 0
    favorites = _read_all()
    remaining = [
        item
        for item in favorites
        if not (item.get("platform") == platform and str(item.get("note_id") or "") in targets)
    ]
    removed = len(favorites) - len(remaining)
    if removed:
        _write_all(remaining)
    return removed
