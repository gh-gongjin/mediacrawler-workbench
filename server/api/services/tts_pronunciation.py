# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发音词典：把「重庆」写成「崇庆」这类纯文本替换，合成前生效。

条目分两档作用域：``voice_id`` 为空是全局，否则只对这个音色生效；同一串文字
两档都有时以音色档为准。替换按原文长度从长到短一次扫完，短词不会把长词拆坏。
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths

MAX_ENTRIES = 500
MAX_FROM = 100
MAX_TO = 200
MAX_APPLY_CHARS = 20000

_lock = threading.Lock()


class PronunciationError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def _store_path() -> Path:
    return Path(paths.DATA_DIR) / "pronunciation.json"


def _clean(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    entry_id = str(raw.get("id") or "").strip()
    from_text = str(raw.get("from") or "").strip()
    if not entry_id or not from_text:
        return None
    return {
        "id": entry_id,
        "from": from_text[:MAX_FROM],
        "to": str(raw.get("to") or "")[:MAX_TO],
        "voice_id": str(raw.get("voice_id") or "").strip(),
        "enabled": bool(raw.get("enabled", True)),
        "created_at": str(raw.get("created_at") or ""),
    }


def _load() -> List[Dict[str, Any]]:
    try:
        with open(_store_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    result = [entry for entry in (_clean(item) for item in data) if entry]
    return result


def _save(entries: List[Dict[str, Any]]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".part")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False, indent=1)
    os.replace(temp, path)


def _validate(from_text: str, to_text: str) -> Tuple[str, str]:
    clean_from = (from_text or "").strip()
    if not clean_from:
        raise PronunciationError("请填写要替换的文字", status_code=400)
    if len(clean_from) > MAX_FROM:
        raise PronunciationError("原文太长", f"一条最多 {MAX_FROM} 字", status_code=400)
    clean_to = (to_text or "").strip()
    if len(clean_to) > MAX_TO:
        raise PronunciationError("读音太长", f"一条最多 {MAX_TO} 字", status_code=400)
    if clean_to == clean_from:
        raise PronunciationError("替换前后一样", "改一下读音再保存", status_code=400)
    return clean_from, clean_to


def entries(voice_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """列出条目；带 ``voice_id`` 时含全局条目与这个音色自己的条目。"""
    with _lock:
        items = _load()
    if voice_id is None:
        return items
    return [item for item in items if item["voice_id"] in ("", voice_id)]


def add(from_text: str, to_text: str, voice_id: str = "", enabled: bool = True) -> Dict[str, Any]:
    clean_from, clean_to = _validate(from_text, to_text)
    scope = (voice_id or "").strip()
    with _lock:
        items = _load()
        if len(items) >= MAX_ENTRIES:
            raise PronunciationError("词典条目太多", f"最多 {MAX_ENTRIES} 条", status_code=409)
        for item in items:
            if item["from"] == clean_from and item["voice_id"] == scope:
                raise PronunciationError("这条已经存在", clean_from, status_code=409)
        entry = {
            "id": f"pn_{uuid.uuid4().hex[:10]}",
            "from": clean_from,
            "to": clean_to,
            "voice_id": scope,
            "enabled": enabled,
            "created_at": _now(),
        }
        items.append(entry)
        _save(items)
    return entry


def update(
    entry_id: str,
    from_text: Optional[str] = None,
    to_text: Optional[str] = None,
    voice_id: Optional[str] = None,
    enabled: Optional[bool] = None,
) -> Dict[str, Any]:
    with _lock:
        items = _load()
        target = next((item for item in items if item["id"] == entry_id), None)
        if target is None:
            raise PronunciationError("找不到这条词典", entry_id, status_code=404)
        current_from = from_text if from_text is not None else target["from"]
        current_to = to_text if to_text is not None else target["to"]
        clean_from, clean_to = _validate(current_from, current_to)
        scope = target["voice_id"] if voice_id is None else (voice_id or "").strip()
        for item in items:
            if item is target:
                continue
            if item["from"] == clean_from and item["voice_id"] == scope:
                raise PronunciationError("这条已经存在", clean_from, status_code=409)
        target["from"] = clean_from
        target["to"] = clean_to
        target["voice_id"] = scope
        if enabled is not None:
            target["enabled"] = bool(enabled)
        _save(items)
    return target


def delete(entry_id: str) -> None:
    with _lock:
        items = _load()
        remaining = [item for item in items if item["id"] != entry_id]
        if len(remaining) == len(items):
            raise PronunciationError("找不到这条词典", entry_id, status_code=404)
        _save(remaining)


def _rules(voice_id: str) -> Dict[str, str]:
    """音色档覆盖全局档，同一串只留一条。"""
    selected: Dict[str, str] = {}
    for item in entries(voice_id or None):
        if not item["enabled"]:
            continue
        if item["voice_id"] and item["voice_id"] != (voice_id or ""):
            continue
        if item["voice_id"]:
            selected[item["from"]] = item["to"]
        else:
            selected.setdefault(item["from"], item["to"])
    return selected


def apply(text: str, voice_id: str = "") -> Tuple[str, List[Dict[str, Any]]]:
    """返回替换后的文本与命中明细；没有规则时原样返回。"""
    body = text or ""
    if not body.strip() or len(body) > MAX_APPLY_CHARS:
        return body, []
    rules = _rules(voice_id)
    if not rules:
        return body, []
    pattern = re.compile("|".join(re.escape(key) for key in sorted(rules, key=len, reverse=True)))
    counts: Dict[str, int] = {}

    def replace(match: re.Match) -> str:
        key = match.group(0)
        counts[key] = counts.get(key, 0) + 1
        return rules[key]

    result = pattern.sub(replace, body)
    hits = [
        {"from": key, "to": rules[key], "count": count}
        for key, count in sorted(counts.items(), key=lambda pair: -len(pair[0]))
    ]
    return result, hits


def _now() -> str:
    from .tts_common import now

    return now()
