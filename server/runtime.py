# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""多端运行模式适配与自包含环境引导器。

产品具备四种运行形态，环境依赖策略各不相同：
1. ``web_standalone`` (Web 独立服务模式)：
   面向自建/开发者部署，依赖宿主机自行安装的环境（uv/Python、Node.js、FFmpeg、Playwright/Chrome），
   前端启动时执行环境检测并提供安装指引。
2. ``macos_sidecar`` (macOS 桌面端开箱即用模式)：
   内嵌于 ``MediaCrawler Workbench.app``，自带 Python 虚拟环境、Playwright 内置 Node 运行时、
   内置 ``ffmpeg``/``ffprobe``/``yt-dlp``/``gallery-dl``，并自动复用本机或内置浏览器，
   100% 零配置开箱即用，不依赖用户本机开发工具链。
3. ``windows_sidecar`` (Windows 桌面端开箱即用模式)：
   内嵌于 Electron 壳的 ``resources/sidecar``，结构同 macOS，用 ``server/bin`` 下的
   Windows 版 ``ffmpeg``/``ffprobe``，由 Electron 主进程注入 ``MW_RUNTIME_MODE`` 声明身份。
4. ``ios_companion`` (iOS 移动端随身协同模式)：
   手机端不运行本地爬虫或 Python/FFmpeg，作为轻量级遥控与系统分享投递端，通过局域网
   ``X-Local-Token`` 或云端 WebSocket 将任务投递至已配对的桌面端算力节点执行。
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, Literal, Optional

from paths import REPO_ROOT, SERVER_DIR

RuntimeMode = Literal["web_standalone", "macos_sidecar", "windows_sidecar", "ios_companion"]

DESKTOP_SIDECAR_MODES: tuple[RuntimeMode, ...] = ("macos_sidecar", "windows_sidecar")

# 客户端/环境变量传来的模式别名，统一收敛到 RuntimeMode
_MODE_ALIASES: Dict[str, RuntimeMode] = {
    "ios": "ios_companion",
    "ios_companion": "ios_companion",
    "mobile": "ios_companion",
    "app": "ios_companion",
    "companion": "ios_companion",
    "macos": "macos_sidecar",
    "macos_sidecar": "macos_sidecar",
    "tauri": "macos_sidecar",
    "app_bundle": "macos_sidecar",
    "windows": "windows_sidecar",
    "win": "windows_sidecar",
    "win32": "windows_sidecar",
    "windows_sidecar": "windows_sidecar",
    "windows_desktop": "windows_sidecar",
}


def _discover_playwright_driver_dir() -> Optional[Path]:
    """定位当前 Python 环境内 Playwright 轮子自带的 driver 目录（内含独立 node 可执行文件）。"""
    try:
        import importlib.util

        spec = importlib.util.find_spec("playwright")
        if spec and spec.origin:
            driver_dir = Path(spec.origin).resolve().parent / "driver"
            if driver_dir.is_dir():
                return driver_dir
    except Exception:
        pass

    # 兜底扫描常见 site-packages 路径
    for base in (
        Path(sys.executable).resolve().parent.parent,
        REPO_ROOT / ".venv",
    ):
        for cand in base.glob("lib/python*/site-packages/playwright/driver"):
            if cand.is_dir():
                return cand
    return None


def _discover_embedded_bin_dirs() -> list[Path]:
    """按优先级返回项目内置的二进制工具目录列表。"""
    candidates: list[Path] = [
        SERVER_DIR / "bin",
        Path(sys.executable).resolve().parent,
    ]
    pw_driver = _discover_playwright_driver_dir()
    if pw_driver is not None:
        candidates.append(pw_driver)

    result: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        try:
            resolved = str(path.resolve())
        except Exception:
            resolved = str(path)
        if resolved not in seen and path.is_dir():
            seen.add(resolved)
            result.append(path)
    return result


def bootstrap_runtime_env() -> Dict[str, Optional[str]]:
    """把内置的 ffmpeg/ffprobe/yt-dlp/node 注入当前进程与子进程的 PATH 及环境变量。

    这样无论从 Tauri Sidecar、双击 .app、还是直接拉起 ``main.py`` 爬虫子进程，
    即使裸机没有安装 Homebrew / Node.js / FFmpeg，``execjs``（抖音/知乎签名）
    与音视频合流也能直接调用内置二进制，做到真正的开箱即用。
    """
    current_path = os.environ.get("PATH", "")
    path_parts = [p for p in current_path.split(os.pathsep) if p]

    for bdir in reversed(_discover_embedded_bin_dirs()):
        bdir_str = str(bdir)
        if bdir_str not in path_parts:
            path_parts.insert(0, bdir_str)

    # 在 macOS 下补充常见系统路径兜底（不影响内置优先级）
    if sys.platform == "darwin":
        for sys_dir in ("/opt/homebrew/bin", "/usr/local/bin"):
            if os.path.isdir(sys_dir) and sys_dir not in path_parts:
                path_parts.append(sys_dir)

    os.environ["PATH"] = os.pathsep.join(path_parts)

    # 自动绑定 PyExecJS 的 Node 运行时（优先使用内置 node 或 playwright/driver/node）
    node_bin = shutil.which("node")
    if node_bin:
        os.environ.setdefault("EXECJS_RUNTIME", "Node")

    # 自动绑定内置 ffmpeg 路径
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        os.environ.setdefault("MW_FFMPEG_PATH", ffmpeg_bin)

    return {
        "python": sys.executable,
        "node": node_bin,
        "ffmpeg": ffmpeg_bin,
        "yt_dlp": shutil.which("yt-dlp"),
    }


def _parse_mode(value: Optional[str]) -> Optional[RuntimeMode]:
    key = (value or "").strip().lower()
    # 泛称 desktop 按宿主平台落位，避免 Windows 客户端被归到 macOS
    if key == "desktop":
        return "windows_sidecar" if sys.platform == "win32" else "macos_sidecar"
    return _MODE_ALIASES.get(key)


def detect_runtime_mode(client_hint: Optional[str] = None) -> RuntimeMode:
    """判定当前能力服务的运行模式：
    - ``ios_companion``: 手机 App / Share Extension 远程投递与流媒体协同模式
    - ``windows_sidecar``: Windows 桌面客户端（Electron）内嵌自包含模式
    - ``macos_sidecar``: macOS 桌面客户端内嵌自包含模式（开箱即用，免装环境）
    - ``web_standalone``: 独立 Web 服务模式（需检测宿主机本地环境）

    客户端显式声明的模式优先；但 ``web_standalone`` 这种“缺省值”不能盖掉桌面壳自己的
    环境标记，否则 Electron 里的浏览器页面会把 Windows 引擎误报成 Web 独立服务。
    """
    hint_mode = _parse_mode(client_hint)
    if hint_mode is not None:
        return hint_mode

    env_mode = _parse_mode(os.environ.get("MW_RUNTIME_MODE"))
    if env_mode is not None:
        return env_mode

    if os.environ.get("MW_DESKTOP_SIDECAR") == "1" or getattr(sys, "frozen", False):
        return "windows_sidecar" if sys.platform == "win32" else "macos_sidecar"
    if ".app/Contents/" in str(SERVER_DIR):
        return "macos_sidecar"

    return "web_standalone"


def is_macos_sidecar_mode(client_hint: Optional[str] = None) -> bool:
    """当前是否处于 macOS 桌面端内嵌开箱即用模式。"""
    return detect_runtime_mode(client_hint) == "macos_sidecar"


def is_desktop_sidecar_mode(client_hint: Optional[str] = None) -> bool:
    """当前是否处于桌面端（macOS / Windows）内嵌开箱即用模式。"""
    return detect_runtime_mode(client_hint) in DESKTOP_SIDECAR_MODES


def crawler_command(*args: str) -> list[str]:
    """返回启动 ``main.py`` 的命令行前缀。"""
    bootstrap_runtime_env()
    if getattr(sys, "frozen", False):
        # PyInstaller 等打包形态：可执行文件自身就是入口
        return [sys.executable, *args]
    # 桌面端 Sidecar 模式或当前已在虚拟环境 (.venv) 内运行时，直接使用内置解释器，跳过 uv run
    if is_desktop_sidecar_mode() or sys.prefix != sys.base_prefix:
        return [sys.executable, "main.py", *args]
    if shutil.which("uv"):
        return ["uv", "run", "python", "main.py", *args]
    return [sys.executable, "main.py", *args]


def crawler_cwd() -> str:
    """爬虫子进程的工作目录：随包资源（libs/）相对它定位。"""
    return str(SERVER_DIR)


# 模块导入即完成一次内置环境引导
bootstrap_runtime_env()

