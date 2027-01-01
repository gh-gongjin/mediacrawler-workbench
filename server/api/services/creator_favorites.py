# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Local creator favorites shared by the WebUI and the crawler.

Single-user, file-backed: favorites survive restarts and browser changes.
Entries are keyed by (platform, creator_id); saving an existing key refreshes
its metadata instead of creating a duplicate. The list order is user-owned:
each entry carries a `position` and the WebUI can reorder it.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from paths import RUNTIME_DIR
from tools.creator_hash_map import lookup as lookup_creator_hash
from tools.creator_resolution_cache import lookup as lookup_resolution

FAVORITES_PATH = RUNTIME_DIR / "creator_favorites.json"
MAX_FAVORITES = 200
_CREATOR_HASH_RE = re.compile(r"^[0-9a-f]{16}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _read_all() -> list[dict]:
    try:
        with open(FAVORITES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _write_all(items: list[dict]) -> None:
    FAVORITES_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = FAVORITES_PATH.with_name(FAVORITES_PATH.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False)
    os.replace(temp_path, FAVORITES_PATH)


def _key(item: dict) -> tuple[str, str]:
    return str(item.get("platform") or ""), str(item.get("creator_id") or "")


def _row_id(item: dict) -> str:
    return str(item.get("creator_id") or "").strip()


def _normalize_name(value: str) -> str:
    return str(value or "").strip().casefold()


def _looks_like_account_id(platform: str, value: str) -> bool:
    """Whether the value already points at one account of that platform."""
    text = str(value or "").strip()
    if not text:
        return False
    if platform == "dy":
        return text.startswith("MS4wLjABAAAA")
    if platform == "bili":
        return text.isdigit()
    if platform == "zhihu":
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{6,64}", text))
    return False


def _cached_creator_id(platform: str, value: str) -> str:
    """Account id a name was resolved to on this machine."""
    try:
        record = lookup_resolution(platform, value)
    except Exception:  # noqa: BLE001 - a missing cache must not break a save
        return ""
    if not isinstance(record, dict):
        return ""
    return str(record.get("sec_uid") or "").strip()


def _match_existing(
    favorites: list[dict],
    platform: str,
    creator_id: str,
    nickname: str,
    unique_id: str,
) -> tuple[str, Optional[dict], list[dict]]:
    """Find the row that already stands for this creator.

    The same creator can sit in the list under two ids: the account id once it
    is known, and the plain name while it is still unresolved. Those rows have
    to collapse into one, otherwise the person shows up twice.

    Returns the match kind, the row to update and the rows it replaces.
    """
    same_platform = [item for item in favorites if item.get("platform") == platform]
    names = {
        _normalize_name(value)
        for value in (nickname, unique_id)
        if value and value.strip()
    }
    if not _looks_like_account_id(platform, creator_id):
        names.add(_normalize_name(creator_id))

    exact = [item for item in same_platform if _row_id(item) == creator_id]
    # Rows saved under a plain name before the account id was known.
    placeholders = [
        item
        for item in same_platform
        if _row_id(item) != creator_id and _normalize_name(_row_id(item)) in names
    ]
    if _looks_like_account_id(platform, creator_id):
        for item in same_platform:
            row_id = _row_id(item)
            if not row_id or row_id == creator_id or item in placeholders:
                continue
            if _looks_like_account_id(platform, row_id):
                continue
            # The name was resolved to this account before, or the account
            # carries the name as its prefix ("张三" -> "张三丰").
            if _cached_creator_id(platform, row_id) == creator_id or (
                len(row_id) >= 2 and nickname and nickname.startswith(row_id)
            ):
                placeholders.append(item)
    if exact:
        return "exact", exact[0], placeholders
    if placeholders:
        return "legacy", placeholders[0], placeholders
    if names and not _looks_like_account_id(platform, creator_id):
        cached_id = _cached_creator_id(platform, creator_id)
        if cached_id:
            by_cached = [item for item in same_platform if _row_id(item) == cached_id]
            if by_cached:
                return "by_cached", by_cached[0], []
        by_unique = [
            item
            for item in same_platform
            if _normalize_name(item.get("unique_id")) in names
        ]
        by_nickname = [
            item
            for item in same_platform
            if _normalize_name(item.get("nickname")) in names
        ]
        for kind, rows in (("by_unique", by_unique), ("by_nickname", by_nickname)):
            if not rows:
                continue
            resolved = [
                item
                for item in rows
                if _looks_like_account_id(platform, _row_id(item))
            ]
            target = resolved[0] if resolved else rows[0]
            drop = [
                item
                for item in rows
                if not _looks_like_account_id(platform, _row_id(item))
            ]
            return kind, target, drop
    return "", None, []


def _migrate_tracking(platform: str, old_id: str, new_id: str) -> None:
    """Move a tracked creator over to the id its row now uses."""
    if not old_id or not new_id or old_id == new_id:
        return
    try:
        from . import auto_tracking

        state = auto_tracking.load_state()
        creators = list(state.get("creators") or [])
        if not any(
            item.get("platform") == platform and item.get("creator_id") == old_id
            for item in creators
        ):
            return
        migrated: list[dict] = []
        for item in creators:
            entry = {
                "platform": item.get("platform"),
                "creator_id": item.get("creator_id"),
            }
            if entry["platform"] == platform and entry["creator_id"] == old_id:
                entry["creator_id"] = new_id
            if entry not in migrated:
                migrated.append(entry)
        known = {_key(item) for item in load_favorites()}
        migrated = [
            item
            for item in migrated
            if (item["platform"], item["creator_id"]) in known
        ]
        settings = dict(state.get("settings") or {})
        if not migrated:
            settings["enabled"] = False
        auto_tracking.update_tracking(
            settings,
            [(item["platform"], item["creator_id"]) for item in migrated],
        )
    except Exception:  # noqa: BLE001 - tracking state is not worth a failed save
        pass


def _ordered(items: list[dict]) -> list[dict]:
    """Sort by the stored position and renumber every entry from 0.

    Files written before manual ordering existed have no position, so they keep
    the legacy order (newest updated first) until the next write.
    """
    if items and all(isinstance(item.get("position"), int) for item in items):
        ordered = sorted(items, key=lambda item: item["position"])
    else:
        ordered = sorted(items, key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    for index, item in enumerate(ordered):
        item["position"] = index
    return ordered


def load_favorites(platform: Optional[str] = None) -> list[dict]:
    favorites = _ordered(_read_all())
    if platform:
        favorites = [item for item in favorites if item.get("platform") == platform]
    return favorites


def _normalize_tags(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        tag = str(item or "").strip()[:32]
        if not tag or tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
        if len(out) >= 10:
            break
    return out


def save_favorite(payload: dict) -> dict:
    platform = str(payload.get("platform") or "dy")
    creator_id = str(payload.get("creator_id") or "").strip()
    if not creator_id:
        raise ValueError("creator_id is required")

    favorites = _ordered(_read_all())
    now = _now()
    nickname = str(payload.get("nickname") or "").strip()
    unique_id = str(payload.get("unique_id") or "").strip()
    incoming_hash = str(payload.get("creator_hash") or "").strip().lower()
    if incoming_hash and not _CREATOR_HASH_RE.fullmatch(incoming_hash):
        raise ValueError("无效的创作者哈希")

    kind, target, replaced = _match_existing(
        favorites, platform, creator_id, nickname, unique_id
    )
    incoming_tags = _normalize_tags(payload.get("tags"))
    existing_tags = _normalize_tags(target.get("tags")) if target else []
    merged_tags = incoming_tags or existing_tags
    entry = {
        "platform": platform,
        "creator_id": creator_id,
        "nickname": nickname,
        "unique_id": unique_id,
        "avatar": str(payload.get("avatar") or "").strip(),
        "source": str(payload.get("source") or "").strip(),
        "creator_hash": incoming_hash
        or (str(target.get("creator_hash") or "") if target else ""),
        "tags": merged_tags,
        "legacy_creator_ids": list(target.get("legacy_creator_ids") or []) if target else [],
        "legacy_creator_hashes": list(target.get("legacy_creator_hashes") or []) if target else [],
        "account_status": str(payload.get("account_status") or "").strip()
        or (str(target.get("account_status") or "").strip() if target else ""),
        "created_at": target.get("created_at") if target else now,
        "updated_at": now,
    }
    renamed: list[str] = []
    if target:
        # Keep previously resolved metadata when the client only sends an ID.
        for field in ("nickname", "unique_id", "avatar", "source"):
            if not entry[field]:
                entry[field] = str(target.get(field) or "")
        if kind in ("by_cached", "by_unique", "by_nickname"):
            # The list already knows this person under a real account id.
            entry["creator_id"] = _row_id(target)
        drop_keys = {_key(item) for item in [target, *replaced]}
        slot = next(
            index
            for index, item in enumerate(favorites)
            if _key(item) == _key(target)
        )
        insert_at = sum(
            1
            for index, item in enumerate(favorites)
            if index < slot and _key(item) not in drop_keys
        )
        favorites = [item for item in favorites if _key(item) not in drop_keys]
        favorites.insert(insert_at, entry)
        renamed = [
            _row_id(item)
            for item in [target, *replaced]
            if _row_id(item) and _row_id(item) != entry["creator_id"]
        ]
    else:
        favorites.insert(0, entry)
    for index, item in enumerate(favorites):
        item["position"] = index
    _write_all(favorites[:MAX_FAVORITES])
    for old_id in renamed:
        _migrate_tracking(platform, old_id, entry["creator_id"])
    return entry


def reorder_favorites(order: list[tuple[str, str]]) -> list[dict]:
    """Apply a user-chosen order; entries left out keep their relative order."""
    favorites = _ordered(_read_all())
    remaining = {_key(item): item for item in favorites}
    ordered = []
    for key in order:
        item = remaining.pop(key, None)
        if item is not None:
            ordered.append(item)
    ordered.extend(item for item in favorites if _key(item) in remaining)
    for index, item in enumerate(ordered):
        item["position"] = index
    _write_all(ordered)
    return ordered


def get_creator_hash(platform: str, creator_id: str) -> str:
    creator_id = creator_id.strip()
    for item in _read_all():
        if _key(item) != (platform, creator_id):
            continue
        value = str(item.get("creator_hash") or "").strip().lower()
        if _CREATOR_HASH_RE.fullmatch(value):
            return value
        break
    return lookup_creator_hash(platform, creator_id)


def set_creator_hash(platform: str, creator_id: str, creator_hash: str) -> bool:
    creator_hash = creator_hash.strip().lower()
    if not _CREATOR_HASH_RE.fullmatch(creator_hash):
        return False
    creator_id = creator_id.strip()
    favorites = _ordered(_read_all())
    for item in favorites:
        if _key(item) != (platform, creator_id):
            continue
        if item.get("creator_hash") == creator_hash:
            return True
        item["creator_hash"] = creator_hash
        _write_all(favorites)
        return True
    return False


def delete_favorite(platform: str, creator_id: str) -> bool:
    creator_id = creator_id.strip()
    favorites = _ordered(_read_all())
    remaining = [item for item in favorites if _key(item) != (platform, creator_id)]
    if len(remaining) == len(favorites):
        return False
    for index, item in enumerate(remaining):
        item["position"] = index
    _write_all(remaining)
    return True


def update_favorite_tags(platform: str, creator_id: str, tags: list[str]) -> Optional[dict]:
    creator_id = creator_id.strip()
    favorites = _ordered(_read_all())
    cleaned = _normalize_tags(tags)
    for item in favorites:
        if _key(item) != (platform, creator_id):
            continue
        item["tags"] = cleaned
        item["updated_at"] = _now()
        _write_all(favorites)
        return item
    return None


def _unique_clean_ids(values: list[object], exclude: set[str] | None = None) -> list[str]:
    blocked = exclude or set()
    out: list[str] = []
    seen: set[str] = set()
    for val in values:
        s = str(val or "").strip()
        if not s or s in blocked or s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def _unique_clean_hashes(values: list[object], exclude: set[str] | None = None) -> list[str]:
    blocked = {h.lower() for h in (exclude or set()) if h}
    out: list[str] = []
    seen: set[str] = set()
    for val in values:
        h = str(val or "").strip().lower()
        if not _CREATOR_HASH_RE.fullmatch(h) or h in blocked or h in seen:
            continue
        seen.add(h)
        out.append(h)
    return out


def rebind_favorite(platform: str, old_creator_id: str, new_payload: dict) -> dict:
    """Rebind an existing creator favorite to a new account while keeping legacy IDs/hashes."""
    old_id = str(old_creator_id or "").strip()
    new_id = str(new_payload.get("creator_id") or "").strip()
    if not old_id:
        raise ValueError("缺少原创作者 ID")
    if not new_id:
        raise ValueError("缺少新账号 ID")
    if new_id == old_id:
        raise ValueError("新账号不能与当前账号相同")

    incoming_hash = str(new_payload.get("creator_hash") or "").strip().lower()
    if incoming_hash and not _CREATOR_HASH_RE.fullmatch(incoming_hash):
        raise ValueError("无效的创作者哈希")

    favorites = _ordered(_read_all())
    old_index = next(
        (i for i, item in enumerate(favorites) if _key(item) == (platform, old_id)),
        -1,
    )
    if old_index < 0:
        raise ValueError("未找到原收藏创作者")

    old_item = favorites[old_index]
    existing_new = next(
        (item for item in favorites if _key(item) == (platform, new_id)),
        None,
    )

    new_hash = (
        incoming_hash
        or str((existing_new or {}).get("creator_hash") or "").strip().lower()
        or (lookup_creator_hash(platform, new_id) or "").strip().lower()
    )
    if new_hash and not _CREATOR_HASH_RE.fullmatch(new_hash):
        new_hash = ""

    old_hash = (
        str(old_item.get("creator_hash") or "").strip().lower()
        or (lookup_creator_hash(platform, old_id) or "").strip().lower()
    )
    legacy_ids = _unique_clean_ids(
        [
            old_id,
            *(old_item.get("legacy_creator_ids") or []),
            *((existing_new or {}).get("legacy_creator_ids") or []),
        ],
        exclude={new_id},
    )
    legacy_hashes = _unique_clean_hashes(
        [
            old_hash,
            *(old_item.get("legacy_creator_hashes") or []),
            *((existing_new or {}).get("legacy_creator_hashes") or []),
        ],
        exclude={new_hash} if new_hash else set(),
    )

    merged_tags = _normalize_tags(
        list(old_item.get("tags") or []) + list((existing_new or {}).get("tags") or [])
    )
    now = _now()
    entry = {
        "platform": platform,
        "creator_id": new_id,
        "nickname": str(new_payload.get("nickname") or "").strip()
        or str((existing_new or {}).get("nickname") or "").strip()
        or str(old_item.get("nickname") or "").strip(),
        "unique_id": str(new_payload.get("unique_id") or "").strip()
        or str((existing_new or {}).get("unique_id") or "").strip(),
        "avatar": str(new_payload.get("avatar") or "").strip()
        or str((existing_new or {}).get("avatar") or "").strip()
        or str(old_item.get("avatar") or "").strip(),
        "source": str(new_payload.get("source") or "").strip()
        or str((existing_new or {}).get("source") or "").strip()
        or (f"https://www.douyin.com/user/{new_id}" if platform == "dy" and new_id.startswith("MS4wLjABAAAA") else ""),
        "creator_hash": new_hash,
        "tags": merged_tags,
        "legacy_creator_ids": legacy_ids,
        "legacy_creator_hashes": legacy_hashes,
        "account_status": "active",
        "created_at": old_item.get("created_at") or now,
        "updated_at": now,
    }

    drop_keys = {(platform, old_id), (platform, new_id)}
    insert_at = sum(
        1
        for i, item in enumerate(favorites)
        if i < old_index and _key(item) not in drop_keys
    )
    updated_list = [item for item in favorites if _key(item) not in drop_keys]
    updated_list.insert(insert_at, entry)
    for i, item in enumerate(updated_list):
        item["position"] = i
    _write_all(updated_list[:MAX_FAVORITES])
    _migrate_tracking(platform, old_id, new_id)
    return entry


_VALID_ACCOUNT_STATUSES = ("", "active", "deactivated", "private")


def set_account_status(platform: str, creator_id: str, account_status: str) -> bool:
    """持久化标记创作者账号状态（active / deactivated / private）。"""
    status = str(account_status or "").strip()
    if status not in _VALID_ACCOUNT_STATUSES:
        return False
    cid = str(creator_id or "").strip()
    if not cid:
        return False
    favorites = _ordered(_read_all())
    for item in favorites:
        if _key(item) != (platform, cid):
            continue
        if str(item.get("account_status") or "") == status:
            return True
        item["account_status"] = status
        _write_all(favorites)
        return True
    return False
