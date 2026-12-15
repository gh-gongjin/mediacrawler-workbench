# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘下载与后处理设置（``.runtime/pan_settings.json``）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

import paths

DEFAULTS: Dict[str, Any] = {
    "include_date_dir": True,
    "custom_dir": "",
    "auto_extract_archive": False,
    "auto_clean_archive": False,
}


class PanSettings:
    def __init__(self) -> None:
        self._data: Dict[str, Any] = dict(DEFAULTS)
        self._loaded = False

    @property
    def path(self) -> Path:
        return paths.RUNTIME_DIR / "pan_settings.json"

    def load(self) -> Dict[str, Any]:
        if self._loaded:
            return dict(self._data)
        self._loaded = True
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._data = dict(DEFAULTS)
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
        self._loaded = False
        self._data = dict(DEFAULTS)
        return self.load()

    @staticmethod
    def _normalize(raw: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "include_date_dir": bool(raw.get("include_date_dir", DEFAULTS["include_date_dir"])),
            "custom_dir": str(raw.get("custom_dir") or "").strip()[:260],
            "auto_extract_archive": bool(
                raw.get("auto_extract_archive", DEFAULTS["auto_extract_archive"])
            ),
            "auto_clean_archive": bool(
                raw.get("auto_clean_archive", DEFAULTS["auto_clean_archive"])
            ),
        }

    def _save(self) -> None:
        target = self.path
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            pass


pan_settings = PanSettings()
