# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Local nickname -> sec_uid cache, backfilled from crawl logs when possible.

Douyin's user-search endpoint is frequently gated by a captcha. When this
machine has already resolved a creator (during a crawl), reuse that result
instead of searching again.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from paths import CRAWLER_LOG_DIR, RUNTIME_DIR

CACHE_PATH = RUNTIME_DIR / "creator_resolutions.json"
LOG_DIR = CRAWLER_LOG_DIR

_RESOLVED_RE = re.compile(
    r"resolve_creator_id\] Resolved '(?P<query>[^']*)' -> .*?\((?P<sec_uid>MS4wLjAB[A-Za-z0-9_-]+)\)"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _key(platform: str, value: str) -> str:
    return f"{platform}:{value.strip().casefold()}"


def _read_cache() -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_cache(data: Dict[str, Dict[str, Any]]) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_PATH.with_name(CACHE_PATH.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CACHE_PATH)


def remember(
    platform: str,
    query: str,
    sec_uid: str,
    nickname: str = "",
    aliases: Iterable[str] = (),
) -> None:
    if not query.strip() or not sec_uid:
        return
    entries = [query, nickname, *aliases]
    data = _read_cache()
    record = {
        "platform": platform,
        "sec_uid": sec_uid,
        "nickname": nickname or query.strip(),
        "updated_at": _now(),
    }
    changed = False
    for value in entries:
        if not value or not value.strip():
            continue
        key = _key(platform, value)
        if data.get(key, {}).get("sec_uid") == sec_uid:
            continue
        data[key] = record
        changed = True
    if not changed:
        return
    try:
        _write_cache(data)
    except OSError:
        pass


def _scan_logs(platform: str, query: str) -> Optional[Dict[str, Any]]:
    if platform != "dy" or not LOG_DIR.is_dir():
        return None
    target = query.strip().casefold()
    try:
        logs = sorted(LOG_DIR.glob("*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for path in logs:
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line in lines:
            match = _RESOLVED_RE.search(line)
            if not match:
                continue
            if match.group("query").strip().casefold() != target:
                continue
            nickname = query.strip()
            return {
                "platform": platform,
                "sec_uid": match.group("sec_uid"),
                "nickname": nickname,
                "updated_at": _now(),
            }
    return None


def lookup(platform: str, query: str) -> Optional[Dict[str, Any]]:
    value = query.strip()
    if not value:
        return None
    record = _read_cache().get(_key(platform, value))
    if record and record.get("sec_uid"):
        return record
    record = _scan_logs(platform, value)
    if record:
        remember(platform, value, record["sec_uid"], record["nickname"])
        return record
    return None
