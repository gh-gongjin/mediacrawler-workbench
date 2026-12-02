# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Map creator ids to the anonymized hash stored on local notes.

The favorites page lists collected works by creator_hash, which is normally
persisted only after a successful posts API call. A crawl on this machine
knows the real uid, so record the mapping there and let the page resolve it
without talking to the platform.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from paths import RUNTIME_DIR

MAP_PATH = RUNTIME_DIR / "creator_hash_map.json"
MAX_ENTRIES = 500
_HASH_RE = re.compile(r"^[0-9a-f]{16}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _key(platform: str, creator_id: str) -> str:
    return f"{platform}:{creator_id.strip()}"


def _read() -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(MAP_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: Dict[str, Dict[str, Any]]) -> None:
    MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MAP_PATH.with_name(MAP_PATH.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, MAP_PATH)


def remember(platform: str, creator_id: str, creator_hash: str) -> bool:
    creator_id = str(creator_id or "").strip()
    creator_hash = str(creator_hash or "").strip().lower()
    if not creator_id or not _HASH_RE.fullmatch(creator_hash):
        return False
    data = _read()
    key = _key(platform, creator_id)
    if data.get(key, {}).get("creator_hash") == creator_hash:
        return False
    data[key] = {
        "platform": platform,
        "creator_id": creator_id,
        "creator_hash": creator_hash,
        "updated_at": _now(),
    }
    if len(data) > MAX_ENTRIES:
        keep = sorted(data.items(), key=lambda item: item[1].get("updated_at") or "")[-MAX_ENTRIES:]
        data = dict(keep)
    try:
        _write(data)
    except OSError:
        return False
    return True


def lookup(platform: str, creator_id: str) -> str:
    creator_id = str(creator_id or "").strip()
    if not creator_id:
        return ""
    record = _read().get(_key(platform, creator_id))
    if not isinstance(record, dict):
        return ""
    value = str(record.get("creator_hash") or "").strip().lower()
    return value if _HASH_RE.fullmatch(value) else ""
