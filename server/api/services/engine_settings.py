# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""统一的引擎与反风控运行时配置（``RUNTIME_DIR/engine_settings.json``）。

环境变量（若显式设置）优先级高于此文件，方便部署脚本或调试临时覆盖：
- ``MW_BROWSER_ENGINE`` / ``browser_engine``: ``auto | patchright | camoufox | playwright``
- ``MW_HTTP_ENGINE`` / ``http_engine``: ``auto | curl_cffi | httpx``
- ``MW_DISABLE_M3U8DL`` / ``m3u8dl_enabled``
- ``MW_M3U8DL_PATH`` / ``m3u8dl_path``
- ``MW_EMBEDDING_MODEL`` / ``semantic_embedding_mode``: ``local_hash | fastembed | remote``
- ``subtitle_refine_mode``: ``standard | netflix_3step``
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

import paths

_LOCK = threading.RLock()

VALID_BROWSER_ENGINES = frozenset({"auto", "patchright", "camoufox", "playwright"})
VALID_HTTP_ENGINES = frozenset({"auto", "curl_cffi", "httpx"})
VALID_EMBEDDING_MODES = frozenset({"auto", "local_hash", "fastembed", "remote"})
VALID_SUBTITLE_REFINE_MODES = frozenset({"auto", "standard", "netflix_3step"})

DEFAULT_SETTINGS: Dict[str, Any] = {
    "browser_engine": "auto",
    "http_engine": "auto",
    "m3u8dl_enabled": True,
    "m3u8dl_path": "",
    "semantic_embedding_mode": "auto",
    "semantic_embedding_model": "BAAI/bge-small-zh-v1.5",
    "subtitle_refine_mode": "auto",
}


def _settings_path() -> Path:
    return paths.RUNTIME_DIR / "engine_settings.json"


def _normalize(raw: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    be = str(raw.get("browser_engine", out["browser_engine"]) or "auto").strip().lower()
    if be in VALID_BROWSER_ENGINES:
        out["browser_engine"] = be

    he = str(raw.get("http_engine", out["http_engine"]) or "auto").strip().lower()
    if he in VALID_HTTP_ENGINES:
        out["http_engine"] = he

    if "m3u8dl_enabled" in raw:
        out["m3u8dl_enabled"] = bool(raw.get("m3u8dl_enabled"))

    if "m3u8dl_path" in raw:
        out["m3u8dl_path"] = str(raw.get("m3u8dl_path") or "").strip()

    em = str(raw.get("semantic_embedding_mode", out["semantic_embedding_mode"]) or "local_hash").strip().lower()
    if em in VALID_EMBEDDING_MODES:
        out["semantic_embedding_mode"] = em

    if "semantic_embedding_model" in raw:
        model = str(raw.get("semantic_embedding_model") or "").strip()
        if model:
            out["semantic_embedding_model"] = model

    sr = str(raw.get("subtitle_refine_mode", out["subtitle_refine_mode"]) or "standard").strip().lower()
    if sr in VALID_SUBTITLE_REFINE_MODES:
        out["subtitle_refine_mode"] = sr

    return out


def get_settings() -> Dict[str, Any]:
    cfg = _settings_path()
    try:
        if cfg.is_file():
            loaded = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return _normalize(loaded)
    except Exception:
        pass
    return dict(DEFAULT_SETTINGS)


def update_settings(patch: Dict[str, Any]) -> Dict[str, Any]:
    with _LOCK:
        merged = get_settings()
        for key, value in (patch or {}).items():
            if key in DEFAULT_SETTINGS and value is not None:
                merged[key] = value
        normalized = _normalize(merged)
        cfg = _settings_path()
        cfg.parent.mkdir(parents=True, exist_ok=True)
        tmp = cfg.with_name(cfg.name + ".tmp")
        tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, cfg)
        return normalized


def reset_settings() -> Dict[str, Any]:
    with _LOCK:
        cfg = _settings_path()
        try:
            if cfg.is_file():
                cfg.unlink()
        except OSError:
            pass
        return dict(DEFAULT_SETTINGS)
