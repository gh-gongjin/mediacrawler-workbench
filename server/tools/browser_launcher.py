# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import os
import platform
import subprocess
import time
import socket
import signal
import json
import shutil
from typing import Optional, List, Tuple
import asyncio
from pathlib import Path

from tools import utils
from tools.console_decode import decode_console


# ---------------------------------------------------------------------------
# 启动开关与 profile 体积治理
#
# 采集/发布共用的 Chromium profile 会被浏览器自己塞进一堆与采集无关的东西：
# 2026-12 实测单个抖音 profile 里 OptGuideManifestModel 堆到 3.5G、
# component_crx_cache 2.4G，23 个 profile 合计 9.7G，其中真正的登录态只有 0.5G。
# 处理分两端：启动参数关掉模型下载（不再产生），启动前清掉历史残留（已产生的）。
# ---------------------------------------------------------------------------

#: 统一禁用的 Chromium 特性。OptimizationGuide* 是那几 GB 模型权重的来源，
#: TranslateUI 是既有行为，合并成一条 --disable-features（Chromium 只认最后一条）。
DISABLED_CHROMIUM_FEATURES: Tuple[str, ...] = (
    "TranslateUI",
    "OptimizationGuideModelDownloading",
    "OptimizationGuideOnDeviceModel",
    "OptimizationHints",
)

#: 每次启动都清：纯 Chrome 自产垃圾，与登录态无关。
#: 注意前两项是**两个不同的目录名**——抖音采集 profile 用 OptGuideManifestModel，
#: 扫码/发布 profile 用 OptimizationGuideModelsManifest，漏一个就会漏清。
_PROFILE_ALWAYS_PURGE: Tuple[str, ...] = (
    "OptGuideManifestModel",
    "OptimizationGuideModelsManifest",
    "component_crx_cache",
    "BrowserMetrics",
)

#: 按间隔清：着色器缓存，删了自动重建
_PROFILE_PERIODIC_PURGE: Tuple[str, ...] = (
    "GrShaderCache",
    "ShaderCache",
    "DawnCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "GPUPersistentCache",
)

#: 按间隔清，位于 Default/ 下。这些删了浏览器要重新下资源，别每次启动都动
_PROFILE_PERIODIC_PURGE_IN_DEFAULT: Tuple[str, ...] = (
    "Cache",
    "Code Cache",
    "GPUCache",
    "Media Cache",
    "Service Worker/CacheStorage",
)

_PROFILE_CLEANUP_MARKER = ".mw_profile_cleanup"
_PROFILE_CLEANUP_INTERVAL_SECONDS = 7 * 24 * 60 * 60


def merge_disabled_features(args: List[str]) -> List[str]:
    """把统一禁用的特性并进已有的 ``--disable-features``，返回新的参数列表。

    Chromium 只认最后一条 ``--disable-features``，直接追加会把调用方自己写的
    特性集顶掉（例如去掉 TranslateUI 的旧写法后仍要保留其它调用方的项）。
    这里先摘掉所有同名参数，合并去重后再补一条。
    """
    merged: List[str] = []
    rest: List[str] = []
    for arg in args:
        if arg.startswith("--disable-features="):
            merged.extend(item for item in arg.split("=", 1)[1].split(",") if item)
        else:
            rest.append(arg)
    for feature in DISABLED_CHROMIUM_FEATURES:
        if feature not in merged:
            merged.append(feature)
    rest.append("--disable-features=" + ",".join(merged))
    return rest


def _remove_cache_dir(path: Path) -> str:
    """删掉一个缓存目录；被浏览器占用时静默跳过，下次启动再试。"""
    try:
        if not path.is_dir():
            return ""
        shutil.rmtree(path)
        return path.name
    except Exception:  # noqa: BLE001 - 清缓存失败不影响启动
        return ""


def _periodic_purge_due(marker: Path, now: float) -> bool:
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
        last = float(payload.get("last_periodic_purge") or 0)
    except Exception:  # noqa: BLE001 - 标记损坏按「该清了」处理
        last = 0.0
    return (now - last) >= _PROFILE_CLEANUP_INTERVAL_SECONDS


def purge_profile_cache(user_data_dir: Optional[str], *, now: Optional[float] = None) -> List[str]:
    """清理 profile 里与登录态无关的缓存，返回被删掉的目录名。

    只动白名单路径：Cookies / Local Storage / IndexedDB / Web Data / Login Data /
    Preferences 一律不碰。目录被占用就跳过，不抛异常、不阻塞启动。
    """
    if not user_data_dir:
        return []
    root = Path(user_data_dir)
    if not root.is_dir():
        return []

    timestamp = time.time() if now is None else now
    removed: List[str] = []

    for name in _PROFILE_ALWAYS_PURGE:
        hit = _remove_cache_dir(root / name)
        if hit:
            removed.append(hit)

    marker = root / _PROFILE_CLEANUP_MARKER
    if _periodic_purge_due(marker, timestamp):
        for name in _PROFILE_PERIODIC_PURGE:
            hit = _remove_cache_dir(root / name)
            if hit:
                removed.append(hit)
        for name in _PROFILE_PERIODIC_PURGE_IN_DEFAULT:
            hit = _remove_cache_dir(root / "Default" / Path(*name.split("/")))
            if hit:
                removed.append(name)
        try:
            marker.write_text(
                json.dumps({"last_periodic_purge": timestamp}),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001 - 写不了标记只会多清一次
            pass

    if removed:
        utils.logger.info(
            f"[ProfileCache] 已清理 {root.name}: {', '.join(removed)}"
        )
    return removed


class BrowserLauncher:
    """
    Browser launcher for detecting and launching user's Chrome/Edge browser
    Supports Windows and macOS systems
    """

    def __init__(self):
        self.system = platform.system()
        self.browser_process = None
        self.debug_port = None

    def detect_browser_paths(self) -> List[str]:
        """
        Detect available browser paths in system
        Returns list of browser paths sorted by priority
        """
        paths = []

        if self.system == "Windows":
            # Common Chrome/Edge installation paths on Windows
            possible_paths = [
                # Chrome paths
                os.path.expandvars(r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe"),
                os.path.expandvars(r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
                # Edge paths
                os.path.expandvars(r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe"),
                os.path.expandvars(r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe"),
                # Chrome Beta/Dev/Canary
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome Beta\Application\chrome.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome Dev\Application\chrome.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome SxS\Application\chrome.exe"),
            ]
        elif self.system == "Darwin":  # macOS
            # Common Chrome/Edge installation paths on macOS
            possible_paths = [
                # Chrome paths
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Google Chrome Beta.app/Contents/MacOS/Google Chrome Beta",
                "/Applications/Google Chrome Dev.app/Contents/MacOS/Google Chrome Dev",
                "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
                # Edge paths
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Microsoft Edge Beta.app/Contents/MacOS/Microsoft Edge Beta",
                "/Applications/Microsoft Edge Dev.app/Contents/MacOS/Microsoft Edge Dev",
                "/Applications/Microsoft Edge Canary.app/Contents/MacOS/Microsoft Edge Canary",
            ]
        else:
            # Linux and other systems
            possible_paths = [
                "/usr/bin/google-chrome",
                "/usr/bin/google-chrome-stable",
                "/usr/bin/google-chrome-beta",
                "/usr/bin/google-chrome-unstable",
                "/usr/bin/chromium-browser",
                "/usr/bin/chromium",
                "/snap/bin/chromium",
                "/usr/bin/microsoft-edge",
                "/usr/bin/microsoft-edge-stable",
                "/usr/bin/microsoft-edge-beta",
                "/usr/bin/microsoft-edge-dev",
            ]

        # Check if path exists and is executable
        for path in possible_paths:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                paths.append(path)

        return paths

    def find_available_port(self, start_port: int = 9222) -> int:
        """
        Find available port
        """
        port = start_port
        while port < start_port + 100:  # Try up to 100 ports
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(('127.0.0.1', port))
                    return port
            except OSError:
                port += 1

        raise RuntimeError(f"Cannot find available port, tried {start_port} to {port-1}")

    def launch_browser(self, browser_path: str, debug_port: int, headless: bool = False,
                      user_data_dir: Optional[str] = None, offscreen: bool = False) -> subprocess.Popen:
        """
        Launch browser process

        ``offscreen`` 只对有头模式生效：窗口挪到屏幕外并且不铺满屏幕。整理端
        的窗口是自动化在用的，用户既操作不了也看不清验证码，弹到面前只会挡住
        正常使用（见 AGENTS.md 第 4 条铁律）。
        """
        # Basic launch arguments (aligned with Chrome 136+ security rules & macOS clean UI)
        args = [
            browser_path,
            f"--remote-debugging-port={debug_port}",
            "--remote-debugging-address=127.0.0.1",  # Chrome 136+ requires loopback address
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-ipc-flooding-protection",
            "--disable-hang-monitor",
            "--disable-prompt-on-repost",
            "--disable-sync",
            "--disable-dev-shm-usage",
            "--test-type",  # Suppress Chrome "unsupported command-line flag" warning banner
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
        ]
        # Only pass --no-sandbox when running as root inside Linux containers
        if self.system == "Linux" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args.append("--no-sandbox")
        elif self.system == "Darwin":
            # Keep cookie encryption key identical to Playwright's launch_persistent_context
            # on macOS so cookies in Default/Network/Cookies persist across scan & CDP runs
            # without triggering macOS Keychain prompts or failing under setsid.
            args.extend([
                "--use-mock-keychain",
                "--password-store=basic",
            ])

        # Headless mode
        if headless:
            args.extend([
                "--headless=new",  # Use new headless mode
                "--disable-gpu",
            ])
        elif offscreen:
            # 有头但不在用户眼前出现；尺寸写死，避免继承上一次的最大化状态
            args.extend([
                "--window-position=-32000,-32000",
                "--window-size=1024,760",
            ])
        else:
            # Extra arguments for non-headless mode
            args.extend([
                "--start-maximized",  # Maximize window, more like real user
            ])

        # 统一禁用特性（只留一条 --disable-features）并清掉 profile 里的历史缓存
        args = merge_disabled_features(args)

        # User data directory
        if user_data_dir:
            purge_profile_cache(user_data_dir)
            args.append(f"--user-data-dir={user_data_dir}")

        utils.logger.info(f"[BrowserLauncher] Launching browser: {browser_path}")
        utils.logger.info(f"[BrowserLauncher] Debug port: {debug_port}")
        utils.logger.info(
            f"[BrowserLauncher] Headless mode: {headless}"
            + (" (headed, offscreen)" if offscreen and not headless else "")
        )

        try:
            # On Windows, use CREATE_NEW_PROCESS_GROUP to prevent Ctrl+C from affecting subprocess
            if self.system == "Windows":
                process = subprocess.Popen(
                    args,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                process = subprocess.Popen(
                    args,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    preexec_fn=os.setsid  # Create new process group
                )

            self.browser_process = process
            return process

        except Exception as e:
            utils.logger.error(f"[BrowserLauncher] Failed to launch browser: {e}")
            raise

    def wait_for_browser_ready(self, debug_port: int, timeout: int = 30) -> bool:
        """
        Wait for browser to be ready
        """
        utils.logger.info(f"[BrowserLauncher] Waiting for browser to be ready on port {debug_port}...")

        start_time = time.time()
        while time.time() - start_time < timeout:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(1)
                    result = s.connect_ex(('127.0.0.1', debug_port))
                    if result == 0:
                        utils.logger.info(f"[BrowserLauncher] Browser is ready on port {debug_port}")
                        return True
            except Exception:
                pass

            time.sleep(0.5)

        utils.logger.error(f"[BrowserLauncher] Browser failed to be ready within {timeout} seconds")
        return False

    def get_browser_info(self, browser_path: str) -> Tuple[str, str]:
        """
        Get browser info (name and version)
        """
        try:
            if "chrome" in browser_path.lower():
                name = "Google Chrome"
            elif "edge" in browser_path.lower() or "msedge" in browser_path.lower():
                name = "Microsoft Edge"
            elif "chromium" in browser_path.lower():
                name = "Chromium"
            else:
                name = "Unknown Browser"

            # Try to get version info
            try:
                if self.system == "Windows":
                    # Running `chrome.exe --version` while Chrome is already open
                    # hands off to the running instance and pops a New Tab window.
                    version = self._windows_file_version(browser_path) or "Unknown Version"
                else:
                    result = subprocess.run([browser_path, "--version"],
                                          capture_output=True, timeout=5)
                    version = decode_console(result.stdout).strip() or "Unknown Version"
            except:
                version = "Unknown Version"

            return name, version

        except Exception:
            return "Unknown Browser", "Unknown Version"

    @staticmethod
    def _windows_file_version(browser_path: str) -> Optional[str]:
        """Read ProductVersion from the exe metadata without launching the browser."""
        try:
            import ctypes
            from ctypes import wintypes

            version_dll = ctypes.WinDLL("version")
            version_dll.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
            version_dll.GetFileVersionInfoSizeW.restype = wintypes.DWORD
            version_dll.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                                        wintypes.DWORD, ctypes.c_void_p]
            version_dll.GetFileVersionInfoW.restype = wintypes.BOOL
            version_dll.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                                   ctypes.POINTER(ctypes.c_void_p),
                                                   ctypes.POINTER(wintypes.UINT)]
            version_dll.VerQueryValueW.restype = wintypes.BOOL

            size = version_dll.GetFileVersionInfoSizeW(browser_path, None)
            if not size:
                return None
            data = ctypes.create_string_buffer(size)
            if not version_dll.GetFileVersionInfoW(browser_path, 0, size, data):
                return None
            info = ctypes.c_void_p()
            length = wintypes.UINT()
            if not version_dll.VerQueryValueW(data, "\\", ctypes.byref(info), ctypes.byref(length)):
                return None

            class VS_FIXEDFILEINFO(ctypes.Structure):
                _fields_ = [
                    ("dwSignature", wintypes.DWORD),
                    ("dwStrucVersion", wintypes.DWORD),
                    ("dwFileVersionMS", wintypes.DWORD),
                    ("dwFileVersionLS", wintypes.DWORD),
                    ("dwProductVersionMS", wintypes.DWORD),
                    ("dwProductVersionLS", wintypes.DWORD),
                    ("dwFileFlagsMask", wintypes.DWORD),
                    ("dwFileFlags", wintypes.DWORD),
                    ("dwFileOS", wintypes.DWORD),
                    ("dwFileType", wintypes.DWORD),
                    ("dwFileSubtype", wintypes.DWORD),
                    ("dwFileDateMS", wintypes.DWORD),
                    ("dwFileDateLS", wintypes.DWORD),
                ]

            fixed = ctypes.cast(info, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
            return "{}.{}.{}.{}".format(
                fixed.dwProductVersionMS >> 16,
                fixed.dwProductVersionMS & 0xFFFF,
                fixed.dwProductVersionLS >> 16,
                fixed.dwProductVersionLS & 0xFFFF,
            )
        except Exception:
            return None

    def cleanup(self):
        """
        Cleanup resources, close browser process
        """
        if not self.browser_process:
            return

        process = self.browser_process

        if process.poll() is not None:
            utils.logger.info("[BrowserLauncher] Browser process already exited, no cleanup needed")
            self.browser_process = None
            return

        utils.logger.info("[BrowserLauncher] Closing browser process...")

        try:
            if self.system == "Windows":
                # First try normal termination
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    utils.logger.warning("[BrowserLauncher] Normal termination timeout, using taskkill to force kill")
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                        capture_output=True,
                        check=False,
                        encoding='utf-8',
                        errors='ignore'
                    )
                    process.wait(timeout=5)
            else:
                pgid = os.getpgid(process.pid)
                try:
                    os.killpg(pgid, signal.SIGTERM)
                except ProcessLookupError:
                    utils.logger.info("[BrowserLauncher] Browser process group does not exist, may have exited")
                else:
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        utils.logger.warning("[BrowserLauncher] Graceful shutdown timeout, sending SIGKILL")
                        os.killpg(pgid, signal.SIGKILL)
                        process.wait(timeout=5)

            utils.logger.info("[BrowserLauncher] Browser process closed")
        except Exception as e:
            utils.logger.warning(f"[BrowserLauncher] Error closing browser process: {e}")
        finally:
            self.browser_process = None


_PLAYWRIGHT_FALLBACK_INSTALLED = False


def ensure_playwright_chromium_fallback() -> None:
    """
    当本机未安装 ms-playwright 独立 Chromium 缓存时，自动将 Playwright 的
    chromium.launch / chromium.launch_persistent_context 回退指向本机已安装的
    Google Chrome 或 Microsoft Edge 可执行文件，避免 Executable doesn't exist 报错。
    """
    global _PLAYWRIGHT_FALLBACK_INSTALLED
    if _PLAYWRIGHT_FALLBACK_INSTALLED:
        return
    try:
        from playwright._impl._browser_type import BrowserType

        orig_launch = BrowserType.launch
        orig_launch_persistent = BrowserType.launch_persistent_context

        def _inject_system_browser_if_needed(bt_self, kwargs: dict) -> None:
            if getattr(bt_self, "name", "") != "chromium":
                return
            # Suppress Chrome "unsupported command-line flag (--no-sandbox)" and automation banner
            kwargs.setdefault("ignoreDefaultArgs", ["--enable-automation", "--no-sandbox"])
            extra_args = list(kwargs.get("args") or [])
            default_flags = [
                "--test-type",
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            if platform.system() == "Darwin":
                default_flags.extend(["--use-mock-keychain", "--password-store=basic"])
            for flag in default_flags:
                if flag not in extra_args:
                    extra_args.append(flag)
            # 关掉优化指南模型下载等无用户价值、却会把 profile 撑到 GB 级的特性
            extra_args = merge_disabled_features(extra_args)
            kwargs["args"] = extra_args

            if kwargs.get("executablePath") or kwargs.get("channel"):
                return
            try:
                default_exe = bt_self.executable_path
                if default_exe and os.path.isfile(default_exe):
                    return
            except Exception:
                pass
            detected = BrowserLauncher().detect_browser_paths()
            if detected:
                kwargs["executablePath"] = detected[0]
                utils.logger.info(
                    f"[BrowserLauncher] Playwright bundled Chromium not found; "
                    f"falling back to system browser: {detected[0]}"
                )

        async def _patched_launch(self, *args, **kwargs):
            _inject_system_browser_if_needed(self, kwargs)
            return await orig_launch(self, *args, **kwargs)

        async def _patched_launch_persistent(self, userDataDir, *args, **kwargs):
            _inject_system_browser_if_needed(self, kwargs)
            # 持久 profile 起之前先清缓存：登录态在 Cookies/IndexedDB 里，不受影响
            if getattr(self, "name", "") == "chromium" and userDataDir:
                purge_profile_cache(str(userDataDir))
            return await orig_launch_persistent(self, userDataDir, *args, **kwargs)

        BrowserType.launch = _patched_launch
        BrowserType.launch_persistent_context = _patched_launch_persistent
        _PLAYWRIGHT_FALLBACK_INSTALLED = True
    except Exception:
        pass


ensure_playwright_chromium_fallback()

