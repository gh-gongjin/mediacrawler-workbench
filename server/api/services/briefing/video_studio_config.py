# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报短视频 V2 扩展配置：动态 B-roll 素材源、拟真云端配音与自定义 BGM。"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List

import paths

VALID_TTS_PROVIDERS = ("edge", "volcengine", "minimax", "openai_compat")
VALID_BGM_STYLES = ("auto", "news_pulse", "tech_drive", "deep_focus", "custom")
ALLOWED_BGM_EXTS = (".mp3", ".m4a", ".wav")
MAX_BGM_BYTES = 20 * 1024 * 1024
MIN_BGM_BYTES = 1024

_SAFE_NAME_RE = re.compile(r"[^\w\u4e00-\u9fff.\-]+")

DEFAULT_CONFIG: Dict[str, Any] = {
    "pexels_api_key": "",
    "pixabay_api_key": "",
    "tts_provider": "edge",
    "tts_api_key": "",
    "tts_app_id": "",
    "tts_endpoint": "",
    "tts_voice_id": "",
    "tts_model": "",
    "bgm_style": "auto",
    "custom_bgm_file": "",
}


def config_path() -> Path:
    return Path(paths.DATA_DIR) / "briefing_video_studio.json"


def bgm_dir() -> Path:
    return Path(paths.DATA_DIR) / "briefing_bgm"


def broll_cache_dir() -> Path:
    return Path(paths.DATA_DIR) / "briefing_broll_cache"


def _mask_key(api_key: str) -> str:
    key = str(api_key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}****{key[-4:]}"


def list_custom_bgm_files() -> List[str]:
    d = bgm_dir()
    if not d.is_dir():
        return []
    files: List[str] = []
    for p in sorted(d.iterdir()):
        if p.is_file() and p.suffix.lower() in ALLOWED_BGM_EXTS and p.stat().st_size >= MIN_BGM_BYTES:
            files.append(p.name)
    return files


def _sanitize_bgm_filename(filename: str) -> str:
    base = Path(str(filename or "").strip()).name
    if not base:
        raise ValueError("文件名不能为空")
    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_BGM_EXTS:
        raise ValueError(f"仅支持 {', '.join(ALLOWED_BGM_EXTS)} 格式的音频文件")
    stem = _SAFE_NAME_RE.sub("_", Path(base).stem).strip("._-") or "custom_bgm"
    return f"{stem[:64]}{ext}"


def save_custom_bgm(filename: str, data: bytes) -> str:
    if not data or len(data) < MIN_BGM_BYTES:
        raise ValueError("音频文件为空或过小（至少 1KB）")
    if len(data) > MAX_BGM_BYTES:
        raise ValueError("音频文件过大（上限 20MB）")
    safe_name = _sanitize_bgm_filename(filename)
    d = bgm_dir()
    d.mkdir(parents=True, exist_ok=True)
    target = d / safe_name
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    save_config({"custom_bgm_file": safe_name, "bgm_style": "custom"})
    return safe_name


def load_config() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    p = config_path()
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg["pexels_api_key"] = str(raw.get("pexels_api_key") or "").strip()
                cfg["pixabay_api_key"] = str(raw.get("pixabay_api_key") or "").strip()
                tts_provider = str(raw.get("tts_provider") or cfg["tts_provider"]).strip()
                if tts_provider in VALID_TTS_PROVIDERS:
                    cfg["tts_provider"] = tts_provider
                cfg["tts_api_key"] = str(raw.get("tts_api_key") or "").strip()
                cfg["tts_app_id"] = str(raw.get("tts_app_id") or "").strip()
                cfg["tts_endpoint"] = str(raw.get("tts_endpoint") or "").strip()
                cfg["tts_voice_id"] = str(raw.get("tts_voice_id") or "").strip()
                cfg["tts_model"] = str(raw.get("tts_model") or "").strip()
                bgm_style = str(raw.get("bgm_style") or cfg["bgm_style"]).strip()
                if bgm_style in VALID_BGM_STYLES:
                    cfg["bgm_style"] = bgm_style
                custom_file = Path(str(raw.get("custom_bgm_file") or "")).name
                cfg["custom_bgm_file"] = custom_file if custom_file else ""
        except (OSError, ValueError):
            pass
    return cfg


def get_public_config() -> Dict[str, Any]:
    cfg = load_config()
    pexels = cfg["pexels_api_key"]
    pixabay = cfg["pixabay_api_key"]
    tts_key = cfg["tts_api_key"]
    return {
        "has_pexels_key": bool(pexels),
        "pexels_key_masked": _mask_key(pexels),
        "has_pixabay_key": bool(pixabay),
        "pixabay_key_masked": _mask_key(pixabay),
        "tts_provider": cfg["tts_provider"],
        "has_tts_key": bool(tts_key),
        "tts_key_masked": _mask_key(tts_key),
        "tts_app_id": cfg["tts_app_id"],
        "tts_endpoint": cfg["tts_endpoint"],
        "tts_voice_id": cfg["tts_voice_id"],
        "tts_model": cfg["tts_model"],
        "bgm_style": cfg["bgm_style"],
        "custom_bgm_file": cfg["custom_bgm_file"],
        "bgm_files": list_custom_bgm_files(),
    }


def save_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()

    if patch.get("clear_pexels_key"):
        cfg["pexels_api_key"] = ""
    elif "pexels_api_key" in patch and patch["pexels_api_key"] is not None:
        val = str(patch["pexels_api_key"]).strip()
        if val:
            cfg["pexels_api_key"] = val

    if patch.get("clear_pixabay_key"):
        cfg["pixabay_api_key"] = ""
    elif "pixabay_api_key" in patch and patch["pixabay_api_key"] is not None:
        val = str(patch["pixabay_api_key"]).strip()
        if val:
            cfg["pixabay_api_key"] = val

    if patch.get("clear_tts_key"):
        cfg["tts_api_key"] = ""
    elif "tts_api_key" in patch and patch["tts_api_key"] is not None:
        val = str(patch["tts_api_key"]).strip()
        if val:
            cfg["tts_api_key"] = val

    if "tts_provider" in patch and patch["tts_provider"] is not None:
        provider = str(patch["tts_provider"]).strip()
        if provider not in VALID_TTS_PROVIDERS:
            raise ValueError(f"不支持的配音服务商：{provider}")
        cfg["tts_provider"] = provider

    if "tts_app_id" in patch and patch["tts_app_id"] is not None:
        cfg["tts_app_id"] = str(patch["tts_app_id"]).strip()

    if "tts_endpoint" in patch and patch["tts_endpoint"] is not None:
        endpoint = str(patch["tts_endpoint"]).strip()
        if endpoint and not endpoint.startswith(("http://", "https://")):
            raise ValueError("TTS 接口地址必须以 http:// 或 https:// 开头")
        cfg["tts_endpoint"] = endpoint

    if "tts_voice_id" in patch and patch["tts_voice_id"] is not None:
        cfg["tts_voice_id"] = str(patch["tts_voice_id"]).strip()

    if "tts_model" in patch and patch["tts_model"] is not None:
        cfg["tts_model"] = str(patch["tts_model"]).strip()

    if "bgm_style" in patch and patch["bgm_style"] is not None:
        bgm_style = str(patch["bgm_style"]).strip()
        if bgm_style not in VALID_BGM_STYLES:
            raise ValueError(f"不支持的背景音乐风格：{bgm_style}")
        cfg["bgm_style"] = bgm_style

    if "custom_bgm_file" in patch and patch["custom_bgm_file"] is not None:
        raw_name = str(patch["custom_bgm_file"]).strip()
        cfg["custom_bgm_file"] = Path(raw_name).name if raw_name else ""

    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return get_public_config()
