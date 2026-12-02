# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Per-platform crawl run options, persisted in the runtime directory.

平台设置页里维护的「运行选项」（登录方式 / 浏览器窗口 / 起始页 / 保存格式）
按平台各存一份。前端启动整理时把它们合并进配置，所以这里落盘的值
就是下次运行真正生效的值。

The store is a single JSON file next to the other runtime state, so it
follows MW_DATA_HOME when the user moves the data directory.
"""

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

import paths

STORE_FILENAME = "platform_run_options.json"

VALID_LOGIN_TYPES = ("qrcode", "cookie")
VALID_HEADLESS = ("auto", "headless", "headed")
VALID_SAVE_OPTIONS = ("jsonl", "json", "csv", "excel", "sqlite", "db", "mongodb")

_OPTION_KEYS = ("login_type", "headless", "start_page", "save_option")

_LOCK = threading.RLock()


def _store_path() -> Path:
    return paths.RUNTIME_DIR / STORE_FILENAME


def _read_all() -> Dict[str, Dict[str, Any]]:
    try:
        with open(_store_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, dict)}


def _write_all(items: Dict[str, Dict[str, Any]]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, path)


def _sanitize(raw: Dict[str, Any]) -> Dict[str, Any]:
    """只收认识的键并压到合法值域；不认识/非法的一律丢掉。"""
    clean: Dict[str, Any] = {}
    if "login_type" in raw:
        value = str(raw["login_type"] or "").strip()
        if value in VALID_LOGIN_TYPES:
            clean["login_type"] = value
    if "headless" in raw:
        value = str(raw["headless"] or "").strip()
        if value in VALID_HEADLESS:
            clean["headless"] = value
    if "start_page" in raw:
        try:
            value = int(raw["start_page"])
        except (TypeError, ValueError):
            value = 1
        clean["start_page"] = max(1, value)
    if "save_option" in raw:
        value = str(raw["save_option"] or "").strip()
        if value in VALID_SAVE_OPTIONS:
            clean["save_option"] = value
    return clean


def load_options() -> Dict[str, Dict[str, Any]]:
    with _LOCK:
        return _read_all()


def save_options(platform: str, options: Dict[str, Any]) -> Dict[str, Any]:
    key = str(platform or "").strip().lower()
    clean = _sanitize(options)
    with _LOCK:
        items = _read_all()
        if clean:
            merged = dict(items.get(key) or {})
            merged.update(clean)
            items[key] = merged
        else:
            items.pop(key, None)
        _write_all(items)
        return dict(items.get(key) or {})
