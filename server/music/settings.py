# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐采集设置：成品内嵌元数据等，随数据目录落盘（``.runtime/music_settings.json``）。

开关是**页面配置、即时生效**：每次下载前都会重新读这里，改完不需要重启服务。
早先只认环境变量 ``MW_MUSIC_EMBED_METADATA=1``，改一次就得重启一次，等于没有配置。

环境变量只在**配置文件还不存在**时充当初始默认；文件一旦存在，就完全以文件为准
—— 否则会出现「页面里明明关了，成品里照样被写进 tag」的矛盾。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

EMBED_ENV = "MW_MUSIC_EMBED_METADATA"

DEFAULTS: Dict[str, Any] = {
    # 下载完成后把歌名 / 歌手 / 专辑 / 歌词 / 封面写进音频文件自身
    "embed_metadata": False,
    # 最大并发下载数（1..6）
    "max_concurrency": 3,
    # 默认请求音质（auto / flac / mp3_320 / mp3_128）
    "default_quality": "auto",
    # 高音质不可用时自动降级到下一档（320K / 128K）
    "auto_fallback_quality": True,
    # 落盘命名模板：artist_dir（平台/歌手/歌名）| flat_dash（平台/歌手 - 歌名）
    "filename_template": "artist_dir",
}


def _as_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "on", "yes")
    if isinstance(value, (int, float)):
        return bool(value)
    return fallback


def _env_seed() -> Dict[str, Any]:
    """老部署的 ``MW_MUSIC_EMBED_METADATA``：只有 ``1`` 算开，其它任何值都算关。"""
    return {"embed_metadata": os.environ.get(EMBED_ENV, "").strip() == "1"}


class MusicSettings:
    def __init__(self) -> None:
        self._data: Dict[str, Any] = dict(DEFAULTS)
        self._loaded = False

    @property
    def path(self) -> Path:
        import paths

        return paths.RUNTIME_DIR / "music_settings.json"

    def load(self) -> Dict[str, Any]:
        if self._loaded:
            return dict(self._data)
        self._loaded = True
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError):
            # 没有配置文件（或写坏了）：退回环境变量作初始默认，不因此抛错
            self._data = self._normalize(_env_seed())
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
    def embed_metadata(self) -> bool:
        return bool(self.load()["embed_metadata"])

    @property
    def max_concurrency(self) -> int:
        return int(self.load()["max_concurrency"])

    @property
    def default_quality(self) -> str:
        return str(self.load()["default_quality"])

    @property
    def auto_fallback_quality(self) -> bool:
        return bool(self.load()["auto_fallback_quality"])

    @property
    def filename_template(self) -> str:
        return str(self.load()["filename_template"])

    def _normalize(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        fallback_embed = bool(DEFAULTS["embed_metadata"])
        fallback_auto = bool(DEFAULTS["auto_fallback_quality"])
        try:
            conc = int(raw.get("max_concurrency", DEFAULTS["max_concurrency"]))
        except (TypeError, ValueError):
            conc = int(DEFAULTS["max_concurrency"])
        conc = max(1, min(6, conc))
        quality = str(raw.get("default_quality") or DEFAULTS["default_quality"]).strip()
        if quality not in ("auto", "flac", "mp3_320", "mp3_128"):
            quality = str(DEFAULTS["default_quality"])
        tpl = str(raw.get("filename_template") or DEFAULTS["filename_template"]).strip()
        if tpl not in ("artist_dir", "flat_dash"):
            tpl = str(DEFAULTS["filename_template"])
        return {
            "embed_metadata": _as_bool(raw.get("embed_metadata", fallback_embed), fallback_embed),
            "max_concurrency": conc,
            "default_quality": quality,
            "auto_fallback_quality": _as_bool(
                raw.get("auto_fallback_quality", fallback_auto), fallback_auto
            ),
            "filename_template": tpl,
        }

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


music_settings = MusicSettings()
