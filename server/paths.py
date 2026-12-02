# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""运行期路径：代码目录、数据目录与随包资源。

默认把可变数据放在仓库根，开发时行为与改造前一致。设置 ``MW_DATA_HOME``
可以把下载、日志、浏览器 profile 与 SQLite 挪到用户目录——安装目录只读
（macOS .app、Windows Program Files）时仍然能运行。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

# 代码目录：所有 Python 包与随包静态资源（libs/、api/webui/）都在这里
SERVER_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVER_DIR.parent

_USER_CONFIG_FILE = Path.home() / ".media-workbench" / "storage_config.json"
_REPO_CONFIG_FILE = REPO_ROOT / ".runtime" / "storage_config.json"


def _load_persisted_value(key: str) -> str:
    for cfg_file in (_USER_CONFIG_FILE, _REPO_CONFIG_FILE):
        try:
            if cfg_file.is_file():
                payload = json.loads(cfg_file.read_text(encoding="utf-8"))
                val = str(payload.get(key) or "").strip()
                if val:
                    return val
        except Exception:
            continue
    return ""


def _load_persisted_data_home() -> str:
    return _load_persisted_value("data_home")


def _persist_storage_value(key: str, value: str) -> None:
    """写入一个存储配置项，保留另一个文件的其它配置。"""
    for cfg_file in (_USER_CONFIG_FILE, _REPO_CONFIG_FILE):
        try:
            payload: Dict[str, Any] = {}
            if cfg_file.is_file():
                payload = json.loads(cfg_file.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    payload = {}
            payload[key] = value
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            cfg_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            continue


def _resolve_models_dir(data_home: Path) -> Tuple[Path, bool]:
    """模型目录优先级：MW_MODELS_DIR > 持久化配置 > <数据目录>/models。"""
    env_val = os.environ.get("MW_MODELS_DIR", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve(), True
    persisted = _load_persisted_value("models_dir")
    if persisted:
        return Path(persisted).expanduser().resolve(), True
    return (data_home / "models").resolve(), False


def _resolve_initial_data_home() -> Path:
    env_val = os.environ.get("MW_DATA_HOME", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    persisted = _load_persisted_data_home()
    if persisted:
        return Path(persisted).expanduser().resolve()
    if ".app/Contents/" in str(REPO_ROOT):
        return (Path.home() / "Library" / "Application Support" / "MediaWorkbench").resolve()
    if os.access(REPO_ROOT, os.W_OK):
        return REPO_ROOT
    return (Path.home() / "Library" / "Application Support" / "MediaWorkbench").resolve()


DATA_HOME = _resolve_initial_data_home()

RUNTIME_DIR = DATA_HOME / ".runtime"
CRAWLER_LOG_DIR = RUNTIME_DIR / "crawler_logs"
BROWSER_DATA_DIR = DATA_HOME / "browser_data"
DATA_DIR = DATA_HOME / "data"
DOWNLOADS_DIR = DATA_DIR / "downloads"
SQLITE_DB_PATH = DATA_DIR / "sqlite_tables.db"
TEMP_IMAGE_DIR = DATA_HOME / "temp_image"
# 本地模型统一放这里（Whisper / M2M100 各一个子目录），多个功能可共用同一份权重；
# 默认随数据目录，可在设置页改到任意磁盘，或用 MW_MODELS_DIR 环境变量指定
MODELS_DIR, MODELS_DIR_CUSTOM = _resolve_models_dir(DATA_HOME)

# 音乐采集成品有独立目录与元数据，素材库按「音乐采集」来源单独收录；
# 链接下载的孤儿文件对账必须跳过它，否则会把歌与封面误收成网页成品。
MUSIC_DIR_NAME = "音乐"


def is_music_download_path(path_value: str) -> bool:
    """下载记录 / 素材路径是否属于音乐采集成品（相对 DATA_HOME 或绝对路径都认）。"""
    posix = str(path_value or "").strip().replace("\\", "/")
    if posix.startswith("./"):
        posix = posix[2:]
    return f"downloads/{MUSIC_DIR_NAME}/" in f"/{posix}/"


LIBS_DIR = SERVER_DIR / "libs"
WEBUI_DIR = SERVER_DIR / "api" / "webui"


def ensure_dirs() -> None:
    """创建运行期目录；可在服务启动与爬虫入口各调用一次。"""
    for path in (RUNTIME_DIR, CRAWLER_LOG_DIR, BROWSER_DATA_DIR, DOWNLOADS_DIR, MODELS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def get_storage_config() -> Dict[str, Any]:
    """返回当前生效的数据与素材存储目录配置。"""
    return {
        "data_home": str(DATA_HOME),
        "data_dir": str(DATA_DIR),
        "downloads_dir": str(DOWNLOADS_DIR),
        "runtime_dir": str(RUNTIME_DIR),
        "models_dir": str(MODELS_DIR),
        "default_models_dir": str(DATA_HOME / "models"),
        "is_models_custom": MODELS_DIR_CUSTOM,
        "browser_data_dir": str(BROWSER_DATA_DIR),
        "default_data_home": str(REPO_ROOT),
        "is_custom": DATA_HOME.resolve() != REPO_ROOT.resolve(),
    }


def resolve_models_dir(value: str) -> Tuple[Path, bool]:
    """把用户输入解析成模型目录；空字符串表示恢复默认（<数据目录>/models）。"""
    cleaned = str(value or "").strip()
    if not cleaned:
        return (DATA_HOME / "models").resolve(), False
    return Path(cleaned).expanduser().resolve(), True


def set_models_dir(new_path: Optional[str]) -> Dict[str, Any]:
    """更新并持久化模型下载目录；留空恢复随数据目录的默认位置。"""
    global MODELS_DIR, MODELS_DIR_CUSTOM

    target, custom = resolve_models_dir(new_path or "")
    target.mkdir(parents=True, exist_ok=True)
    MODELS_DIR = target
    MODELS_DIR_CUSTOM = custom
    ensure_dirs()
    _persist_storage_value("models_dir", str(target) if custom else "")
    return get_storage_config()


def set_data_home(new_path: Optional[str]) -> Dict[str, Any]:
    """动态更新并持久化用户指定的数据与素材存储根目录（MW_DATA_HOME）。"""
    global DATA_HOME, RUNTIME_DIR, CRAWLER_LOG_DIR, BROWSER_DATA_DIR
    global DATA_DIR, DOWNLOADS_DIR, SQLITE_DB_PATH, TEMP_IMAGE_DIR, MODELS_DIR
    global MODELS_DIR_CUSTOM

    cleaned = (new_path or "").strip()
    if not cleaned:
        target = REPO_ROOT
        persisted_value = ""
    else:
        target = Path(cleaned).expanduser().resolve()
        persisted_value = str(target)

    DATA_HOME = target
    RUNTIME_DIR = DATA_HOME / ".runtime"
    CRAWLER_LOG_DIR = RUNTIME_DIR / "crawler_logs"
    BROWSER_DATA_DIR = DATA_HOME / "browser_data"
    DATA_DIR = DATA_HOME / "data"
    DOWNLOADS_DIR = DATA_DIR / "downloads"
    SQLITE_DB_PATH = DATA_DIR / "sqlite_tables.db"
    TEMP_IMAGE_DIR = DATA_HOME / "temp_image"
    if not MODELS_DIR_CUSTOM:
        MODELS_DIR = (DATA_HOME / "models").resolve()

    ensure_dirs()
    os.environ["MW_DATA_HOME"] = str(DATA_HOME)

    _persist_storage_value("data_home", persisted_value)

    return get_storage_config()
