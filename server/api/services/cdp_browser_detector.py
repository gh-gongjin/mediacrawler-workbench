# -*- coding: utf-8 -*-
"""
Local Chrome / Edge / Brave CDP Browser Detector & Reuse Service.
Solves the pain point where creators do not know how to install Playwright's
multi-hundred-MB standalone Chromium binary by automatically locating and
reusing the host OS's installed Chromium-based browsers via CDP.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional

from tools.console_decode import decode_console

MACOS_CANDIDATES = [
    (
        "chrome",
        "Google Chrome",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ),
    (
        "edge",
        "Microsoft Edge",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ),
    (
        "brave",
        "Brave Browser",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    ),
    (
        "chromium",
        "Chromium",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ),
]

WINDOWS_CANDIDATES = [
    (
        "chrome",
        "Google Chrome",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ),
    (
        "edge",
        "Microsoft Edge",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ),
]

LINUX_CANDIDATES = [
    ("chrome", "Google Chrome", "google-chrome"),
    ("edge", "Microsoft Edge", "microsoft-edge"),
    ("chromium", "Chromium", "chromium-browser"),
]


_VERSION_CACHE: Dict[str, str] = {}


def _probe_version(executable_path: str) -> Optional[str]:
    """Read the browser version without ever launching a window.

    Windows 上的 Chrome/Edge **没有** ``--version`` 这个命令行开关：执行
    ``chrome.exe --version`` 会被当成一次普通启动，浏览器已在运行时则转交给已有实例
    并弹出一个新的「新标签页」窗口。历史上每次 ``/api/env/check`` 都会因此多出空白窗口。
    所以 Windows 改为直接读 exe 的版本资源（不创建进程），与
    ``tools.browser_launcher.BrowserLauncher.get_browser_info`` 的处理保持一致。
    """
    cached = _VERSION_CACHE.get(executable_path)
    if cached:
        return cached

    if sys.platform == "win32":
        try:
            from tools.browser_launcher import BrowserLauncher

            version = BrowserLauncher._windows_file_version(executable_path) or "Detected"
        except Exception:
            version = "Detected"
        _VERSION_CACHE[executable_path] = version
        return version

    try:
        # 按字节取回再解码：text=True 会在读取线程里解码，遇到本地化输出
        # （GBK）的字节就抛 UnicodeDecodeError 把线程打死，输出全丢。
        res = subprocess.run(
            [executable_path, "--version"],
            capture_output=True,
            timeout=2.5,
            check=False,
        )
        out = decode_console(res.stdout or res.stderr).strip()
        version = out.splitlines()[0] if out else "Detected"
    except Exception:
        version = "Detected"
    _VERSION_CACHE[executable_path] = version
    return version


def detect_local_cdp_browsers() -> List[Dict[str, Any]]:
    """Scan the host machine for installed Chrome / Edge / Brave / Chromium binaries."""
    found: List[Dict[str, Any]] = []

    if sys.platform == "darwin":
        candidates = MACOS_CANDIDATES
    elif sys.platform == "win32":
        candidates = WINDOWS_CANDIDATES
    else:
        candidates = LINUX_CANDIDATES

    for browser_id, display_name, raw_path in candidates:
        resolved_path: Optional[str] = None
        if os.path.isabs(raw_path):
            if Path(raw_path).exists() and os.access(raw_path, os.X_OK):
                resolved_path = raw_path
        else:
            resolved_path = shutil.which(raw_path)

        if resolved_path:
            found.append(
                {
                    "id": browser_id,
                    "name": display_name,
                    "executable_path": resolved_path,
                    "version": _probe_version(resolved_path),
                    "cdp_ready": True,
                    "recommended_cdp_args": [
                        "--remote-debugging-port=9222",
                        "--no-first-run",
                        "--no-default-browser-check",
                    ],
                }
            )

    return found


CHROME_OFFICIAL_DOWNLOAD_URL = "https://www.google.cn/chrome/"
CHROME_GLOBAL_DOWNLOAD_URL = "https://www.google.com/chrome/"
BROWSER_REQUIRED_PLATFORMS = {
    "dy",
    "tt",
    "ks",
    "bili",
    "xhs",
    "wb",
    "tieba",
    "zhihu",
    "fb",
}


def get_preferred_cdp_browser() -> Optional[Dict[str, Any]]:
    """Return the highest-priority local CDP browser (Chrome > Edge > Brave > Chromium)."""
    browsers = detect_local_cdp_browsers()
    return browsers[0] if browsers else None


def check_chrome_available_for_platform(platform: str) -> Dict[str, Any]:
    """检查指定平台整理前是否已安装可用的 Chrome/Chromium 内核浏览器。"""
    plat = (platform or "").strip().lower()
    if plat not in BROWSER_REQUIRED_PLATFORMS:
        return {
            "ok": True,
            "available": True,
            "requires_browser": False,
            "download_url": CHROME_OFFICIAL_DOWNLOAD_URL,
            "global_download_url": CHROME_GLOBAL_DOWNLOAD_URL,
        }

    browsers = detect_local_cdp_browsers()
    if browsers:
        return {
            "ok": True,
            "available": True,
            "requires_browser": True,
            "preferred_browser": browsers[0],
            "download_url": CHROME_OFFICIAL_DOWNLOAD_URL,
            "global_download_url": CHROME_GLOBAL_DOWNLOAD_URL,
        }

    return {
        "ok": False,
        "available": False,
        "requires_browser": True,
        "platform": plat,
        "code": "CHROME_BROWSER_REQUIRED",
        "message": (
            "未检测到 Google Chrome 浏览器。自媒体整理与扫码登录依赖 Chrome (CDP) 内核，"
            "请先下载并安装 Google Chrome 浏览器（https://www.google.cn/chrome/）后再开始抓取。"
        ),
        "download_url": CHROME_OFFICIAL_DOWNLOAD_URL,
        "global_download_url": CHROME_GLOBAL_DOWNLOAD_URL,
        "fallback_download_url": CHROME_GLOBAL_DOWNLOAD_URL,
    }


def detect_sidecar_binaries(
    project_root: Optional[Path] = None,
    client_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Check status of Python runtime, Node.js, ffmpeg, yt-dlp, gallery-dl, and browser mode."""
    from runtime import (
        _discover_playwright_driver_dir,
        bootstrap_runtime_env,
        detect_runtime_mode,
    )

    bootstrap_runtime_env()
    mode = detect_runtime_mode(client_mode)

    root = project_root or Path(__file__).resolve().parents[3]
    server_bin_dir = root / "server" / "bin"
    venv_bin_dir = Path(sys.executable).resolve().parent
    pw_driver_dir = _discover_playwright_driver_dir()

    embedded_dirs = [
        d
        for d in (server_bin_dir, venv_bin_dir, pw_driver_dir)
        if d is not None and d.exists()
    ]

    def _find_tool(name: str) -> Dict[str, Any]:
        for bdir in embedded_dirs:
            cand = bdir / name
            if cand.exists():
                return {
                    "available": True,
                    "source": "embedded_sidecar",
                    "path": str(cand),
                }
        sys_bin = shutil.which(name)
        if sys_bin:
            return {
                "available": True,
                "source": "system_path",
                "path": sys_bin,
            }
        return {"available": False, "source": "missing", "path": None}

    browsers = detect_local_cdp_browsers()
    out_of_the_box = mode in ("macos_sidecar", "windows_sidecar", "ios_companion")
    from media_downloader.m3u8dl import m3u8dl_path
    from tools.stealth_http import active_http_engine
    from tools.stealth_playwright import active_engine_name
    from .image_ocr import ocr_available

    n_m3u8dl_bin = m3u8dl_path()
    return {
        "runtime_mode": mode,
        "out_of_the_box": out_of_the_box,
        "requires_manual_env_setup": mode == "web_standalone",
        "python": {
            "available": True,
            "version": sys.version.split()[0],
            "executable": sys.executable,
            "source": "embedded_sidecar" if out_of_the_box else "local_env",
        },
        "node_js": _find_tool("node"),
        "ffmpeg": _find_tool("ffmpeg"),
        "ffprobe": _find_tool("ffprobe"),
        "yt_dlp": _find_tool("yt-dlp"),
        "gallery_dl": _find_tool("gallery-dl"),
        "n_m3u8dl_re": {
            "available": bool(n_m3u8dl_bin),
            "source": "detected" if n_m3u8dl_bin else "missing",
            "path": n_m3u8dl_bin,
        },
        "browser_engine": active_engine_name(),
        "http_engine": active_http_engine(),
        "rapidocr_available": ocr_available(),
        "cdp_browsers": browsers,
        "preferred_cdp_browser": browsers[0] if browsers else None,
        "cdp_reuse_enabled": len(browsers) > 0,
        "chrome_installed": len(browsers) > 0,
        "chrome_download_url": CHROME_OFFICIAL_DOWNLOAD_URL,
        "chrome_global_download_url": CHROME_GLOBAL_DOWNLOAD_URL,
        "playwright_fallback_ready": len(browsers) > 0,
        "mode_matrix": {
            "web_standalone": {
                "description": "Web 独立服务模式（需用户本机配置 Python/uv/FFmpeg/浏览器环境）",
                "requires_local_env": True,
                "out_of_the_box": False,
            },
            "macos_sidecar": {
                "description": "macOS 桌面端内嵌 Sidecar 模式（内置 Python/Node/FFmpeg/yt-dlp 与浏览器自动复用，开箱即用）",
                "requires_local_env": False,
                "out_of_the_box": True,
            },
            "windows_sidecar": {
                "description": "Windows 桌面端内嵌 Sidecar 模式（Electron 壳自带 Python/Node/FFmpeg/yt-dlp 与浏览器自动复用，开箱即用）",
                "requires_local_env": False,
                "out_of_the_box": True,
            },
            "ios_companion": {
                "description": "iOS 移动协同端模式（无本地算力依赖，通过局域网/云端 WebSocket 投递至 macOS 节点执行）",
                "requires_local_env": False,
                "out_of_the_box": True,
            },
        },
    }
