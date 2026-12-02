# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载通道设置：并发槽位、排队容量与失败重试策略。

设置随数据目录落盘（``.runtime/download_settings.json``）；「暂停取新任务」
只影响本进程的派发，不写盘，重启后恢复为运行状态。``history_limit``
同时决定自媒体整理记录（``crawler_runs.json``）保留的条数。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    "concurrency": 3,
    "queue_capacity": 20,
    "same_site": 0,
    "priority_manual": True,
    "queue_timeout_minutes": 0,
    "retry": 1,
    "history_limit": 500,
    # 按站点限速反馈自动调整分片并发：默认关，关闭时保持原有的 4 路固定值
    "adaptive_concurrency": False,
    # 单个直链文件同时开几条连接分段下载；1 = 退回旧的单连接流式下载
    "direct_connections": 4,
    # 媒体下载代理（yt-dlp / gallery-dl / 嗅探下载共用）：空 = 跟随
    # 环境变量或 Windows 系统代理；填了就优先用（如 http://127.0.0.1:7897）
    "proxy": "",
}

_RANGES: Dict[str, tuple[int, int]] = {
    "concurrency": (1, 8),
    "queue_capacity": (0, 100),
    "same_site": (0, 8),
    "queue_timeout_minutes": (0, 1440),
    "retry": (0, 3),
    "history_limit": (100, 5000),
    "direct_connections": (1, 8),
}


def _clamp_int(value: Any, low: int, high: int, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def _as_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "off", "no", "")
    if isinstance(value, (int, float)):
        return bool(value)
    return fallback


class DownloadSettings:
    def __init__(self) -> None:
        self._data: Dict[str, Any] = dict(DEFAULTS)
        self._paused = False
        self._loaded = False

    @property
    def path(self) -> Path:
        import paths

        return paths.RUNTIME_DIR / "download_settings.json"

    def load(self) -> Dict[str, Any]:
        if self._loaded:
            return dict(self._data)
        self._loaded = True
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return dict(self._data)
        if isinstance(raw, dict):
            self._data = self._normalize(raw)
        return dict(self._data)

    def get(self) -> Dict[str, Any]:
        return self.load()

    def update(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        merged = {**self.load(), **(payload or {})}
        self._data = self._normalize(merged)
        self._save()
        return dict(self._data)

    def reload(self) -> Dict[str, Any]:
        """数据目录切换后重新读取新目录下的设置。"""
        self._loaded = False
        self._data = dict(DEFAULTS)
        return self.load()

    @property
    def paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> bool:
        self._paused = bool(paused)
        return self._paused

    def _normalize(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        for key, default in DEFAULTS.items():
            if isinstance(default, bool):
                data[key] = _as_bool(raw.get(key, default), default)
                continue
            if isinstance(default, str):
                data[key] = str(raw.get(key, default) or "").strip()
                continue
            low, high = _RANGES[key]
            data[key] = _clamp_int(raw.get(key, default), low, high, default)
        return data

    def _save(self) -> None:
        path = self.path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = path.with_name(path.name + ".tmp")
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, ensure_ascii=False, indent=2)
            os.replace(temp_path, path)
        except OSError:
            pass


download_settings = DownloadSettings()
