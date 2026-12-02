# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import os
import asyncio
import socket
import json
import subprocess
import signal
import atexit
from pathlib import Path
from typing import Optional, Dict, Any
from playwright.async_api import Browser, BrowserContext, Playwright

import config
from paths import LIBS_DIR, RUNTIME_DIR
from tools.account_profile import profile_dir as account_profile_dir
from tools.browser_launcher import BrowserLauncher
from tools.console_decode import decode_console
from tools import httpx_util, utils

TRACKING_BROWSER_ENV = "MW_TRACKING_BROWSER"
TRACKING_BROWSER_MARKER = RUNTIME_DIR / "tracking_browser.json"


def tracking_browser_mode() -> str:
    """Auto-tracking runs set "reuse" so one cycle shares a single browser."""
    return os.environ.get(TRACKING_BROWSER_ENV, "").strip()


def _process_owns_port(pid: int, port: int) -> bool:
    """Guard against PID reuse before terminating a keep-alive browser."""
    if os.name == "nt":
        try:
            result = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f'(Get-CimInstance Win32_Process -Filter "ProcessId={pid}").CommandLine',
                ],
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        # PowerShell 在中文系统上输出的是 GBK，按字节取回再解码，
        # 否则文本模式会在读取线程里抛 UnicodeDecodeError（线程直接死掉）
        command = decode_console(result.stdout)
    else:
        try:
            command = Path(f"/proc/{pid}/cmdline").read_text(
                encoding="utf-8", errors="ignore"
            )
        except OSError:
            return False
    return f"--remote-debugging-port={port}" in command


def _tracking_browser_port(default_port: int) -> int:
    """上一轮跟踪浏览器实际用的端口（可能不是默认端口，残留占位时会顺延）。"""
    try:
        marker = json.loads(TRACKING_BROWSER_MARKER.read_text(encoding="utf-8"))
        port = int(marker.get("port") or 0)
    except (OSError, ValueError, TypeError):
        return default_port
    return port if port > 0 else default_port


async def _browser_headless_on_port(port: int) -> Optional[bool]:
    """端口上那个浏览器是不是无头；读不到（不是 Chrome / CDP 未起）返回 None。"""
    try:
        # 本机回环请求不经过环境代理，也避开 NO_PROXY 里 [::1] 这类 httpx 解析不了的条目
        async with httpx_util.make_async_client(timeout=5, trust_env=False) as client:
            response = await client.get(f"http://127.0.0.1:{port}/json/version")
        if response.status_code != 200:
            return None
        agent = str(response.json().get("User-Agent") or "")
    except Exception:  # noqa: BLE001 - 端口可连但不是浏览器时各种异常都有
        return None
    if not agent:
        return None
    return "HeadlessChrome" in agent


def close_tracking_browser() -> bool:
    """Terminate the Chrome kept alive across one auto-tracking cycle."""
    try:
        marker = json.loads(TRACKING_BROWSER_MARKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False

    try:
        pid = int(marker.get("pid") or 0)
        port = int(marker.get("port") or 0)
    except (TypeError, ValueError):
        pid, port = 0, 0

    closed = False
    try:
        if pid > 0 and port > 0 and _process_owns_port(pid, port):
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                os.kill(pid, signal.SIGTERM)
            utils.logger.info(
                f"[CDPBrowserManager] Tracking browser {pid} closed"
            )
            closed = True
    except OSError as exc:
        utils.logger.warning(
            f"[CDPBrowserManager] Failed to close tracking browser: {exc}"
        )
    finally:
        try:
            TRACKING_BROWSER_MARKER.unlink()
        except OSError:
            pass
    return closed


class CDPBrowserManager:
    """
    CDP browser manager, responsible for launching and managing browsers connected via CDP
    """

    def __init__(self):
        self.launcher = BrowserLauncher()
        self.browser: Optional[Browser] = None
        self.browser_context: Optional[BrowserContext] = None
        self.debug_port: Optional[int] = None
        self._cleanup_registered = False
        self.reused_tracking_browser = False

    def _register_cleanup_handlers(self):
        """
        Register cleanup handlers to ensure browser process cleanup on program exit
        """
        if self._cleanup_registered:
            return
        if tracking_browser_mode() == "reuse":
            # 复用模式要跨 run 保活，退出时由自动跟踪调度器统一关闭
            return

        def sync_cleanup():
            """Synchronous cleanup function for atexit"""
            if self.launcher and self.launcher.browser_process:
                utils.logger.info("[CDPBrowserManager] atexit: Cleaning up browser process")
                self.launcher.cleanup()

        # Register atexit cleanup
        atexit.register(sync_cleanup)

        # Register signal handlers (only when no custom handlers exist, to avoid overriding main entry signal handling logic)
        prev_sigint = signal.getsignal(signal.SIGINT)
        prev_sigterm = signal.getsignal(signal.SIGTERM)

        def signal_handler(signum, frame):
            """Signal handler"""
            utils.logger.info(f"[CDPBrowserManager] Received signal {signum}, cleaning up browser process")
            if self.launcher and self.launcher.browser_process:
                self.launcher.cleanup()

            if signum == signal.SIGINT:
                if prev_sigint == signal.default_int_handler:
                    return prev_sigint(signum, frame)
                raise KeyboardInterrupt

            raise SystemExit(0)

        install_sigint = prev_sigint in (signal.default_int_handler, signal.SIG_DFL)
        install_sigterm = prev_sigterm == signal.SIG_DFL

        # Register SIGINT (Ctrl+C) and SIGTERM
        if install_sigint:
            signal.signal(signal.SIGINT, signal_handler)
        else:
            utils.logger.info("[CDPBrowserManager] SIGINT handler already exists, skipping registration to avoid override")

        if install_sigterm:
            signal.signal(signal.SIGTERM, signal_handler)
        else:
            utils.logger.info("[CDPBrowserManager] SIGTERM handler already exists, skipping registration to avoid override")

        self._cleanup_registered = True
        utils.logger.info("[CDPBrowserManager] Cleanup handlers registered")

    async def launch_and_connect(
        self,
        playwright: Playwright,
        playwright_proxy: Optional[Dict] = None,
        user_agent: Optional[str] = None,
        headless: bool = False,
    ) -> BrowserContext:
        """
        Launch browser and connect via CDP
        """
        try:
            if config.CDP_CONNECT_EXISTING:
                # Connect to an existing browser that already has remote debugging enabled
                return await self._connect_existing_browser(playwright, playwright_proxy, user_agent)

            if tracking_browser_mode() == "reuse":
                reuse_port = _tracking_browser_port(config.CDP_DEBUG_PORT)
                if await self._test_cdp_connection(reuse_port):
                    existing_headless = await _browser_headless_on_port(reuse_port)
                    if existing_headless is None:
                        utils.logger.warning(
                            f"[CDPBrowserManager] 端口 {reuse_port} 上的浏览器读不到 User-Agent，"
                            "无法确认能否复用，改为新起一个"
                        )
                    elif existing_headless != headless:
                        # 复用前必须核对窗口形态：无头实例没法交出人机验证窗口，
                        # 按「有头」接上去只会盲等，直到超时。
                        utils.logger.warning(
                            f"[CDPBrowserManager] 端口 {reuse_port} 上的浏览器是"
                            f"{'无头' if existing_headless else '有头'}模式，本次需要"
                            f"{'无头' if headless else '有头'}模式，不复用，改为新起一个"
                        )
                        if existing_headless and not headless:
                            # 遗留的无头跟踪浏览器没人能操作、也不会再被复用，先按
                            # marker 精确关掉释放端口；有头遗留不关，可能是用户正在用的窗口
                            await asyncio.to_thread(close_tracking_browser)
                    else:
                        self.reused_tracking_browser = True
                        utils.logger.info(
                            f"[CDPBrowserManager] Reusing tracking browser on port {reuse_port}"
                        )
                        return await self._connect_existing_browser(
                            playwright, playwright_proxy, user_agent, port=reuse_port
                        )

            # 1. Detect browser path
            browser_path = await self._get_browser_path()

            # 2. Get available port
            self.debug_port = self.launcher.find_available_port(config.CDP_DEBUG_PORT)

            # 3. Launch browser
            await self._launch_browser(browser_path, headless)

            # 4. Register cleanup handlers (ensure cleanup on abnormal exit)
            self._register_cleanup_handlers()

            # 5. Connect via CDP
            await self._connect_via_cdp(playwright)

            # 6. Create browser context
            browser_context = await self._create_browser_context(
                playwright_proxy, user_agent
            )

            self.browser_context = browser_context
            return browser_context

        except Exception as e:
            utils.logger.error(f"[CDPBrowserManager] CDP browser launch failed: {e}")
            await self.cleanup()
            raise

    async def _connect_existing_browser(
        self,
        playwright: Playwright,
        playwright_proxy: Optional[Dict] = None,
        user_agent: Optional[str] = None,
        port: Optional[int] = None,
    ) -> BrowserContext:
        """
        Connect to an existing browser that already has remote debugging enabled.
        User needs to enable remote debugging via chrome://inspect/#remote-debugging
        or launch Chrome with --remote-debugging-port flag.
        """
        self.debug_port = int(port or config.CDP_DEBUG_PORT)
        utils.logger.info(
            f"[CDPBrowserManager] Connecting to existing browser on port {self.debug_port}..."
        )
        utils.logger.info(
            "[CDPBrowserManager] Make sure remote debugging is enabled in your browser: "
            "chrome://inspect/#remote-debugging"
        )

        # Wait for the browser's CDP port to become available
        # The user may need time to enable remote debugging or confirm the connection dialog
        timeout = config.BROWSER_LAUNCH_TIMEOUT
        utils.logger.info(
            f"[CDPBrowserManager] Waiting up to {timeout}s for browser CDP connection..."
        )
        connected = False
        for i in range(timeout):
            if await self._test_cdp_connection(self.debug_port):
                connected = True
                break
            if i % 5 == 0 and i > 0:
                utils.logger.info(
                    f"[CDPBrowserManager] Still waiting for browser... ({i}s elapsed) "
                    "Please enable remote debugging: chrome://inspect/#remote-debugging"
                )
            await asyncio.sleep(1)

        if not connected:
            raise RuntimeError(
                f"Cannot connect to existing browser on port {self.debug_port} "
                f"after waiting {timeout}s. Please ensure:\n"
                "  1. Your browser is running\n"
                "  2. Remote debugging is enabled (chrome://inspect/#remote-debugging)\n"
                f"  3. The debug port is {self.debug_port} (configure via CDP_DEBUG_PORT)"
            )

        # Connect via CDP (reuse existing method)
        await self._connect_via_cdp(playwright)

        # Create browser context (reuse existing method, will prefer existing context)
        browser_context = await self._create_browser_context(playwright_proxy, user_agent)
        self.browser_context = browser_context

        utils.logger.info("[CDPBrowserManager] Successfully connected to existing browser")
        return browser_context

    async def _get_browser_path(self) -> str:
        """
        Get browser path
        """
        # Prefer user-defined path
        if config.CUSTOM_BROWSER_PATH and os.path.isfile(config.CUSTOM_BROWSER_PATH):
            utils.logger.info(
                f"[CDPBrowserManager] Using custom browser path: {config.CUSTOM_BROWSER_PATH}"
            )
            return config.CUSTOM_BROWSER_PATH

        # Auto-detect browser path
        browser_paths = self.launcher.detect_browser_paths()

        if not browser_paths:
            raise RuntimeError(
                "No available browser found. Please ensure Chrome or Edge browser is installed, "
                "or set CUSTOM_BROWSER_PATH in config file to specify browser path."
            )

        browser_path = browser_paths[0]  # Use the first browser found
        browser_name, browser_version = self.launcher.get_browser_info(browser_path)

        utils.logger.info(
            f"[CDPBrowserManager] Detected browser: {browser_name} ({browser_version})"
        )
        utils.logger.info(f"[CDPBrowserManager] Browser path: {browser_path}")

        return browser_path

    async def _test_cdp_connection(self, debug_port: int) -> bool:
        """
        Test if CDP connection is available
        """
        try:
            # Simple socket connection test
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(5)
                result = s.connect_ex(("127.0.0.1", debug_port))
                if result == 0:
                    utils.logger.info(
                        f"[CDPBrowserManager] CDP port {debug_port} is accessible"
                    )
                    return True
                else:
                    utils.logger.warning(
                        f"[CDPBrowserManager] CDP port {debug_port} is not accessible"
                    )
                    return False
        except Exception as e:
            utils.logger.warning(f"[CDPBrowserManager] CDP connection test failed: {e}")
            return False

    async def _launch_browser(self, browser_path: str, headless: bool):
        """
        Launch browser process
        """
        # Set user data directory (if save login state is enabled)
        user_data_dir = None
        if config.SAVE_LOGIN_STATE:
            user_data_dir = str(
                account_profile_dir(config.PLATFORM, config.ACCOUNT_ID, cdp=True)
            )
            os.makedirs(user_data_dir, exist_ok=True)
            utils.logger.info(f"[CDPBrowserManager] User data directory: {user_data_dir}")

        # Launch browser；有头整理窗口按 MW_HEADED_OFFSCREEN 挪到屏幕外（AGENTS.md 第 4 条）
        self.launcher.browser_process = self.launcher.launch_browser(
            browser_path=browser_path,
            debug_port=self.debug_port,
            headless=headless,
            user_data_dir=user_data_dir,
            offscreen=(not headless and os.environ.get("MW_HEADED_OFFSCREEN") == "1"),
        )

        # Wait for browser to be ready (cap at 15s so fallback is fast if CDP port is blocked)
        if not self.launcher.wait_for_browser_ready(
            self.debug_port, min(int(config.BROWSER_LAUNCH_TIMEOUT or 15), 15)
        ):
            raise RuntimeError("Browser CDP port failed to start within 15 seconds")

        if tracking_browser_mode() == "reuse":
            # 保持进程存活供本轮后续创作者复用；由调度器在轮次结束时关闭
            config.AUTO_CLOSE_BROWSER = False
            self._write_tracking_marker()

        # Extra wait for CDP service to fully start
        await asyncio.sleep(1)

        # Test CDP connection
        if not await self._test_cdp_connection(self.debug_port):
            utils.logger.warning(
                "[CDPBrowserManager] CDP connection test failed, but will continue to try connecting"
            )

    def _write_tracking_marker(self) -> None:
        process = self.launcher.browser_process
        if process is None or not self.debug_port:
            return
        try:
            TRACKING_BROWSER_MARKER.parent.mkdir(parents=True, exist_ok=True)
            TRACKING_BROWSER_MARKER.write_text(
                json.dumps({"pid": process.pid, "port": self.debug_port}),
                encoding="utf-8",
            )
        except OSError as exc:
            utils.logger.warning(
                f"[CDPBrowserManager] Failed to record tracking browser: {exc}"
            )

    async def _get_browser_websocket_url(self, debug_port: int) -> str:
        """
        Get browser WebSocket connection URL
        """
        try:
            # 同 _browser_headless_on_port：本地回环不走代理，并摘掉 NO_PROXY 里
            # httpx 解析不了的 [::1]，否则请求在发出去之前就抛 InvalidURL
            async with httpx_util.make_async_client(
                timeout=10, trust_env=False
            ) as client:
                response = await client.get(
                    f"http://127.0.0.1:{debug_port}/json/version"
                )
                if response.status_code == 200:
                    data = response.json()
                    ws_url = data.get("webSocketDebuggerUrl")
                    if ws_url:
                        utils.logger.info(
                            f"[CDPBrowserManager] Got browser WebSocket URL: {ws_url}"
                        )
                        return ws_url
                    else:
                        raise RuntimeError("webSocketDebuggerUrl not found")
                else:
                    raise RuntimeError(f"HTTP {response.status_code}: {response.text}")
        except Exception as e:
            utils.logger.error(f"[CDPBrowserManager] Failed to get WebSocket URL: {e}")
            raise

    async def _connect_via_cdp(self, playwright: Playwright):
        """
        Connect to browser via CDP
        """
        try:
            if config.CDP_CONNECT_EXISTING:
                # Existing browser remote debugging in Chrome 136+ does not expose
                # /json/version. Connect directly and wait for user confirmation.
                ws_url = f"ws://127.0.0.1:{self.debug_port}/devtools/browser"
                utils.logger.info(f"[CDPBrowserManager] Connecting to existing browser via CDP: {ws_url}")
                utils.logger.info(
                    "[CDPBrowserManager] Please check your browser for a confirmation dialog and accept it"
                )
                try:
                    self.browser = await playwright.chromium.connect_over_cdp(
                        ws_url, timeout=config.BROWSER_LAUNCH_TIMEOUT * 1000
                    )
                except Exception as direct_error:
                    utils.logger.warning(
                        "[CDPBrowserManager] Direct existing-browser CDP connection failed: "
                        f"{direct_error}. Trying /json/version discovery..."
                    )
                    ws_url = await self._get_browser_websocket_url(self.debug_port)
                    utils.logger.info(
                        f"[CDPBrowserManager] Connecting to existing browser via discovered CDP: {ws_url}"
                    )
                    self.browser = await playwright.chromium.connect_over_cdp(
                        ws_url, timeout=config.BROWSER_LAUNCH_TIMEOUT * 1000
                    )
            else:
                # For launched browser, get WebSocket URL first
                ws_url = await self._get_browser_websocket_url(self.debug_port)
                utils.logger.info(f"[CDPBrowserManager] Connecting to browser via CDP: {ws_url}")
                self.browser = await playwright.chromium.connect_over_cdp(ws_url)

            if self.browser.is_connected():
                utils.logger.info("[CDPBrowserManager] Successfully connected to browser")
                utils.logger.info(
                    f"[CDPBrowserManager] Browser contexts count: {len(self.browser.contexts)}"
                )
            else:
                raise RuntimeError("CDP connection failed")

        except Exception as e:
            utils.logger.error(f"[CDPBrowserManager] CDP connection failed: {e}")
            raise

    async def _create_browser_context(
        self, playwright_proxy: Optional[Dict] = None, user_agent: Optional[str] = None
    ) -> BrowserContext:
        """
        Create or get browser context
        """
        if not self.browser:
            raise RuntimeError("Browser not connected")

        # Get existing context or create new context
        contexts = self.browser.contexts

        if contexts:
            # Use existing first context
            browser_context = contexts[0]
            utils.logger.info("[CDPBrowserManager] Using existing browser context")
            # 只关连接时刻就存在的空白页（Chrome 自己开的启动页）；空白页集合
            # 不能在每次 new_page 时重算，否则平台代码先建后导航的页面会被误杀
            startup_blanks = [
                p
                for p in list(browser_context.pages)
                if (p.url or "") in ("", "about:blank", "chrome://newtab/")
            ]
            orig_new_page = browser_context.new_page

            async def _new_page_and_close_blank(*args, **kwargs):
                page = await orig_new_page(*args, **kwargs)
                for blank_p in startup_blanks:
                    if blank_p != page and not blank_p.is_closed():
                        try:
                            await blank_p.close()
                        except Exception:
                            pass
                return page

            browser_context.new_page = _new_page_and_close_blank  # type: ignore[method-assign]
        else:
            # Create new context
            context_options = {
                "viewport": {"width": 1920, "height": 1080},
                "accept_downloads": True,
            }

            # Set user agent
            if user_agent:
                context_options["user_agent"] = user_agent
                utils.logger.info(f"[CDPBrowserManager] Setting user agent: {user_agent}")

            # Note: Proxy settings may not work in CDP mode since browser is already launched
            if playwright_proxy:
                utils.logger.warning(
                    "[CDPBrowserManager] Warning: Proxy settings may not work in CDP mode, "
                    "recommend configuring system proxy or browser proxy extension before launching browser"
                )

            browser_context = await self.browser.new_context(**context_options)
            utils.logger.info("[CDPBrowserManager] Created new browser context")

        return browser_context

    async def add_stealth_script(self, script_path: str | None = None):
        """
        Add anti-detection script
        """
        script_path = script_path or str(LIBS_DIR / "stealth.min.js")
        if self.browser_context and os.path.exists(script_path):
            try:
                await self.browser_context.add_init_script(path=script_path)
                utils.logger.info(
                    f"[CDPBrowserManager] Added anti-detection script: {script_path}"
                )
            except Exception as e:
                utils.logger.warning(f"[CDPBrowserManager] Failed to add anti-detection script: {e}")

    async def add_cookies(self, cookies: list):
        """
        Add cookies
        """
        if self.browser_context:
            try:
                await self.browser_context.add_cookies(cookies)
                utils.logger.info(f"[CDPBrowserManager] Added {len(cookies)} cookies")
            except Exception as e:
                utils.logger.warning(f"[CDPBrowserManager] Failed to add cookies: {e}")

    async def get_cookies(self) -> list:
        """
        Get current cookies
        """
        if self.browser_context:
            try:
                cookies = await self.browser_context.cookies()
                return cookies
            except Exception as e:
                utils.logger.warning(f"[CDPBrowserManager] Failed to get cookies: {e}")
                return []
        return []

    async def cleanup(self, force: bool = False):
        """
        Cleanup resources

        Args:
            force: Whether to force cleanup browser process (ignoring AUTO_CLOSE_BROWSER config)
        """
        try:
            # Close browser context
            if self.browser_context:
                try:
                    # Check if context is already closed
                    # Try to get page list, if fails means already closed
                    try:
                        pages = self.browser_context.pages
                        if pages is not None:
                            await self.browser_context.close()
                            utils.logger.info("[CDPBrowserManager] Browser context closed")
                    except:
                        utils.logger.debug("[CDPBrowserManager] Browser context already closed")
                except Exception as context_error:
                    # Only log warning if error is not due to already being closed
                    error_msg = str(context_error).lower()
                    if "closed" not in error_msg and "disconnected" not in error_msg:
                        utils.logger.warning(
                            f"[CDPBrowserManager] Failed to close browser context: {context_error}"
                        )
                    else:
                        utils.logger.debug(f"[CDPBrowserManager] Browser context already closed: {context_error}")
                finally:
                    self.browser_context = None

            # Disconnect browser
            if self.browser:
                try:
                    # Check if browser is still connected
                    if self.browser.is_connected():
                        await self.browser.close()
                        utils.logger.info("[CDPBrowserManager] Browser connection disconnected")
                    else:
                        utils.logger.debug("[CDPBrowserManager] Browser connection already disconnected")
                except Exception as browser_error:
                    # Only log warning if error is not due to already being closed
                    error_msg = str(browser_error).lower()
                    if "closed" not in error_msg and "disconnected" not in error_msg:
                        utils.logger.warning(
                            f"[CDPBrowserManager] Failed to close browser connection: {browser_error}"
                        )
                    else:
                        utils.logger.debug(f"[CDPBrowserManager] Browser connection already closed: {browser_error}")
                finally:
                    self.browser = None

            # Close browser process (skip if connected to existing browser - we didn't launch it)
            if config.CDP_CONNECT_EXISTING:
                utils.logger.info(
                    "[CDPBrowserManager] Connected to existing browser, skipping process cleanup"
                )
            elif force or config.AUTO_CLOSE_BROWSER:
                # force=True means force close, ignoring AUTO_CLOSE_BROWSER config
                # Used for handling abnormal exit or manual cleanup
                if self.launcher and self.launcher.browser_process:
                    self.launcher.cleanup()
                else:
                    utils.logger.debug("[CDPBrowserManager] No browser process to cleanup")
            else:
                utils.logger.info(
                    "[CDPBrowserManager] Browser process kept running (AUTO_CLOSE_BROWSER=False)"
                )

        except Exception as e:
            utils.logger.error(f"[CDPBrowserManager] Error during resource cleanup: {e}")

    def is_connected(self) -> bool:
        """
        Check if connected to browser
        """
        return self.browser is not None and self.browser.is_connected()

    async def get_browser_info(self) -> Dict[str, Any]:
        """
        Get browser info
        """
        if not self.browser:
            return {}

        try:
            version = self.browser.version
            contexts_count = len(self.browser.contexts)

            return {
                "version": version,
                "contexts_count": contexts_count,
                "debug_port": self.debug_port,
                "is_connected": self.is_connected(),
            }
        except Exception as e:
            utils.logger.warning(f"[CDPBrowserManager] Failed to get browser info: {e}")
            return {}
