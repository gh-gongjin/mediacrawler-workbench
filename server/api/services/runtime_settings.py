# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""本地采集运行参数（休眠间隔 / 并发 / 默认画质）。

社区版没有账号与订阅体系，原先挂在权益引擎里的这几项运行设置单独落到
``data/runtime_settings.json``，由采集子进程与设置页共用。所有参数只影响
本机采集行为，与任何云端策略无关。
"""
from __future__ import annotations

import json
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Optional

try:
    from paths import DATA_DIR
    DEFAULT_SETTINGS_FILE = DATA_DIR / "runtime_settings.json"
except ImportError:  # 以 server/ 为根导入时
    PROJECT_ROOT = Path(__file__).resolve().parents[3]
    DEFAULT_SETTINGS_FILE = PROJECT_ROOT / "data" / "runtime_settings.json"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "sleep_interval_sec": 3.5,
    "max_concurrency": 2,
    "preferred_video_quality": "1080p",
    "remux_to_mp4": True,
}


class RuntimeSettings:
    """线程安全的本地运行参数存储（读不到就回落默认值）。"""

    def __init__(self, storage_path: Optional[Path] = None) -> None:
        self._path = storage_path or DEFAULT_SETTINGS_FILE
        self._lock = RLock()
        self._data: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self._path.exists():
                return
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
            except Exception:
                return
            if isinstance(payload, dict):
                for key in DEFAULT_SETTINGS:
                    if key in payload:
                        self._data[key] = payload[key]

    def _save(self) -> None:
        with self._lock:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.write_text(
                    json.dumps(self._data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def update(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for key in DEFAULT_SETTINGS:
                if key in updates and updates[key] is not None:
                    self._data[key] = updates[key]
            self._save()
            return self.get()


runtime_settings = RuntimeSettings()

__all__ = ["DEFAULT_SETTINGS", "RuntimeSettings", "runtime_settings"]
