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
from typing import Optional, List, Tuple
import asyncio
from pathlib import Path

from tools import utils
from tools.console_decode import decode_console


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
            "--disable-features=TranslateUI",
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

        # User data directory
        if user_data_dir:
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
            return await orig_launch_persistent(self, userDataDir, *args, **kwargs)

        BrowserType.launch = _patched_launch
        BrowserType.launch_persistent_context = _patched_launch_persistent
        _PLAYWRIGHT_FALLBACK_INSTALLED = True
    except Exception:
        pass


ensure_playwright_chromium_fallback()

