# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""引擎与反风控运行时控制台接口（``/api/engines``）。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from media_downloader import m3u8dl
from tools import engine_health, stealth_http, stealth_playwright

from ..services import (
    engine_settings,
    event_bus,
    image_ocr,
    semantic_index,
    tts_providers,
    vocal_separator,
)

router = APIRouter(prefix="/engines", tags=["engines"])


class EngineSettingsPatch(BaseModel):
    browser_engine: Optional[str] = None
    http_engine: Optional[str] = None
    m3u8dl_enabled: Optional[bool] = None
    m3u8dl_path: Optional[str] = None
    semantic_embedding_mode: Optional[str] = None
    semantic_embedding_model: Optional[str] = None
    subtitle_refine_mode: Optional[str] = None


def _active_subtitle_refine_mode(settings: Dict[str, Any]) -> str:
    mode = str(settings.get("subtitle_refine_mode") or "auto")
    return "netflix_3step" if mode in ("auto", "netflix_3step") else "standard"


@router.get("/status")
def get_engines_status() -> Dict[str, Any]:
    settings = engine_settings.get_settings()
    sem_status = semantic_index.status()
    m3u8_bin = m3u8dl.m3u8dl_path()
    return {
        "settings": settings,
        "capabilities": {
            "patchright": stealth_playwright.patchright_available(),
            "camoufox": stealth_playwright.camoufox_available(),
            "curl_cffi": stealth_http.curl_cffi_available(),
            "n_m3u8dl_re": bool(m3u8_bin),
            "n_m3u8dl_re_path": m3u8_bin,
            "sqlite_vec": sem_status["sqlite_vec_available"],
            "fastembed": sem_status.get("fastembed_available", False),
            "rapidocr": image_ocr.ocr_available(),
            "kokoro_onnx": tts_providers.kokoro_available(),
            "vocal_separator_onnx": vocal_separator.onnx_separator_available(),
        },
        "active": {
            "browser_engine": stealth_playwright.active_engine_name(),
            "http_engine": stealth_http.active_http_engine(),
            "embedding_mode": sem_status["embedding_mode"],
            "subtitle_refine_mode": _active_subtitle_refine_mode(settings),
            "m3u8dl_enabled": m3u8dl.is_m3u8dl_enabled(),
        },
        "ocr_cache": image_ocr.cache_stats(),
        "health": engine_health.snapshot(),
    }


@router.put("/settings")
def update_engines_settings(payload: EngineSettingsPatch) -> Dict[str, Any]:
    patch = payload.model_dump(exclude_none=True)
    updated = engine_settings.update_settings(patch)
    m3u8dl.m3u8dl_path.cache_clear()
    event_bus.event_bus.publish("engine.updated", {"settings": updated})
    return {
        "settings": updated,
        "active": {
            "browser_engine": stealth_playwright.active_engine_name(),
            "http_engine": stealth_http.active_http_engine(),
            "embedding_mode": semantic_index.status()["embedding_mode"],
            "subtitle_refine_mode": _active_subtitle_refine_mode(updated),
            "m3u8dl_enabled": m3u8dl.is_m3u8dl_enabled(),
        },
    }


@router.post("/reset")
def reset_engines_settings() -> Dict[str, Any]:
    updated = engine_settings.reset_settings()
    m3u8dl.m3u8dl_path.cache_clear()
    event_bus.event_bus.publish("engine.updated", {"settings": updated})
    return {
        "settings": updated,
        "active": {
            "browser_engine": stealth_playwright.active_engine_name(),
            "http_engine": stealth_http.active_http_engine(),
            "embedding_mode": semantic_index.status()["embedding_mode"],
            "subtitle_refine_mode": _active_subtitle_refine_mode(updated),
            "m3u8dl_enabled": m3u8dl.is_m3u8dl_enabled(),
        },
    }


@router.post("/ocr-cache/clear")
def clear_ocr_cache() -> Dict[str, Any]:
    return image_ocr.clear_cache()
