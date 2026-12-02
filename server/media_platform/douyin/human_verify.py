# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音人机验证的人工交接。

采集窗口按 AGENTS.md 第 4 条默认在屏幕外，但抖音在识别到自动化流量或频控时
会下发「验证码中间页」/ 滑块验证 —— 这类验证只有真人能完成，窗口藏在屏幕外
就等于把整轮采集判死刑（账号明明是登录的，重新扫码也没用）。

所以这里只做一件事：检测到验证时把窗口挪回屏幕、带到前台，然后**不再重新
导航**，原地等用户拖完滑块；验证消失后返回 True，调用方重试刚才那次请求。
不自动解滑块：失败次数一多只会把会话彻底推进风控。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time

from playwright.async_api import Page

from tools import utils

# 用户在窗口里手动完成验证的最长等待时间，可用 MW_HUMAN_VERIFY_WAIT_SEC 覆盖
DEFAULT_WAIT_SECONDS = 300
POLL_INTERVAL_SECONDS = 1.0

# 最大化不可用时才用的回退位置；CDP 的 bounds 会被系统 DPI 放大，只在小屏上稳妥
REVEAL_BOUNDS = {"left": 80, "top": 60, "width": 1280, "height": 900}
# 验证结束后的窗口归位点（与 launch_persistent_context 的屏幕外参数一致）
PARK_BOUNDS = {"left": -32000, "top": -32000, "width": 1024, "height": 760}

# 「有头 + 窗口在屏幕外」的唯一一份启动参数：采集主流程（core.py）与
# 昵称搜索（douyin_resolver.py）共用，别再各抄一份字面量。
_STEALTH_ARG = "--disable-blink-features=AutomationControlled"
HEADFUL_OFFSCREEN_ARGS = (
    "--window-position=-32000,-32000",
    "--window-size=1024,760",
    _STEALTH_ARG,
)
# 用户主动选有头（扫码登录）时窗口必须留在屏幕内，只是放大一点方便操作
HEADFUL_VISIBLE_ARGS = ("--window-size=1280,900", _STEALTH_ARG)

# 页面内一次性判断：验证容器在、或标题被换成验证页
_VERIFY_DOM_JS = """
() => {
  if (document.querySelector(
      '#captcha-verify-image, #captcha_container, .captcha_verify_container')) {
    return 'dom';
  }
  const title = document.title || '';
  if (title.includes('验证码') || title.includes('安全验证')) {
    return 'title';
  }
  return '';
}
"""


async def browser_is_headless(page: Page) -> bool:
    """页面所属浏览器是否无头。

    调用方手里的 ``headless`` 是本进程的启动意图，复用到别人的浏览器时可能对不上；
    是否真的无头只能问浏览器自己。
    """
    if page is None:
        return False
    try:
        user_agent = str(await page.evaluate("() => navigator.userAgent") or "")
    except Exception:  # noqa: BLE001 - 读不到 UA 时不冒充无头
        return False
    return "HeadlessChrome" in user_agent


def wait_seconds() -> int:
    try:
        value = int(os.environ.get("MW_HUMAN_VERIFY_WAIT_SEC", ""))
    except (TypeError, ValueError):
        return DEFAULT_WAIT_SECONDS
    return value if value > 0 else DEFAULT_WAIT_SECONDS


async def detect_human_verification(page: Page) -> str:
    """页面是否在等人过验证；返回命中的标记（空串表示没有）。"""
    if page is None:
        return ""
    try:
        if page.is_closed():
            return ""
    except Exception:  # noqa: BLE001 - 页面已销毁时按「没有验证」处理
        return ""
    try:
        marker = await page.evaluate(_VERIFY_DOM_JS)
    except Exception:  # noqa: BLE001 - 导航中断/上下文销毁都算没读到
        marker = ""
    if marker:
        return str(marker)
    try:
        frames = page.frames or []
    except Exception:  # noqa: BLE001
        return ""
    for frame in frames:
        url = str(getattr(frame, "url", "") or "")
        # 无感验证（rmc-nocaptcha）是搜索页常驻的静默框架，不弹滑块、不需要人操作；
        # 把它当验证页会把每次正常搜索都拖进「等人拖滑块」的死等。
        if "nocaptcha" in url:
            continue
        if "rc-verifycenter" in url or "/captcha" in url:
            return "frame"
    return ""


async def _set_window_bounds(page: Page, bounds: dict) -> bool:
    try:
        session = await page.context.new_cdp_session(page)
    except Exception as exc:  # noqa: BLE001 - 无头模式没有可分配的窗口
        utils.logger.warning(f"[DouYinHumanVerify] 无法获取浏览器窗口句柄: {exc}")
        return False
    try:
        info = await session.send("Browser.getWindowForTarget")
        window_id = int(info.get("windowId"))
        state = str((info.get("bounds") or {}).get("windowState") or "normal")
        if state != "normal":
            await session.send(
                "Browser.setWindowBounds",
                {"windowId": window_id, "bounds": {"windowState": "normal"}},
            )
        await session.send(
            "Browser.setWindowBounds",
            {"windowId": window_id, "bounds": dict(bounds)},
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 无头窗口会在这里报错
        utils.logger.warning(f"[DouYinHumanVerify] 无法调整验证窗口位置: {exc}")
        return False
    finally:
        with contextlib.suppress(Exception):
            await session.detach()


async def _maximize_window(page: Page) -> bool:
    try:
        session = await page.context.new_cdp_session(page)
    except Exception as exc:  # noqa: BLE001 - 无头模式没有可分配的窗口
        utils.logger.warning(f"[DouYinHumanVerify] 无法获取浏览器窗口句柄: {exc}")
        return False
    try:
        info = await session.send("Browser.getWindowForTarget")
        window_id = int(info.get("windowId"))
        await session.send(
            "Browser.setWindowBounds",
            {"windowId": window_id, "bounds": {"windowState": "normal"}},
        )
        await session.send(
            "Browser.setWindowBounds",
            {"windowId": window_id, "bounds": {"windowState": "maximized"}},
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 个别窗口管理器不支持最大化
        utils.logger.warning(f"[DouYinHumanVerify] 无法最大化验证窗口: {exc}")
        return False
    finally:
        with contextlib.suppress(Exception):
            await session.detach()


async def reveal_window(page: Page) -> bool:
    """把采集窗口挪回屏幕内并带到前台。

    优先最大化：CDP 给的 left/top/width/height 会被系统 DPI 放大，实测 150% 缩放
    下请求 1280×900 得到 2880×1466 的物理窗口、大半落在屏幕外 —— 这时 Windows 和
    Chrome 都会丢弃屏幕外的真实鼠标输入，表现成「验证码窗口看得见但拖不动」。
    最大化后的窗口一定在工作区内；不支持最大化的环境再退回挪窗。
    """
    visible = await _maximize_window(page)
    if not visible:
        visible = await _set_window_bounds(page, REVEAL_BOUNDS)
    if not visible:
        return False
    with contextlib.suppress(Exception):
        await page.bring_to_front()
    return True


async def park_window(page: Page) -> bool:
    """验证完成后把窗口收回屏幕外，别一直挡着用户桌面。"""
    return await _set_window_bounds(page, PARK_BOUNDS)


async def wait_for_human_verification(page: Page) -> bool:
    """显示验证窗口并原地等待用户完成验证；通过返回 True，超时/关窗返回 False。

    只观察、不重新导航：重载会把用户正在拖的滑块和验证结果一起丢掉，
    这正是之前「窗口一直晃、验证永远过不去」的根因。
    """
    if not await detect_human_verification(page):
        return False
    if await browser_is_headless(page):
        # 无头窗口没有可操作的手柄，显示不出来也拖不动；交给上层按「无头无法人机验证」
        # 处理（降级有头重跑），别在这里盲等满 5 分钟。
        utils.logger.warning(
            "[DouYinHumanVerify] 当前浏览器是无头模式（复用到的是后台无头实例），"
            "验证窗口无法交给用户操作"
        )
        return False

    timeout = wait_seconds()
    if not await reveal_window(page):
        utils.logger.warning(
            "[DouYinHumanVerify] 抖音要求人机验证，但当前窗口无法显示（多为后台无头模式），"
            "真人无法完成验证"
        )
        return False

    utils.logger.warning(
        "[DouYinHumanVerify] 抖音要求人机验证：请在刚弹出的浏览器窗口里拖动滑块完成验证，"
        f"完成后会自动继续（最多等待 {timeout // 60} 分钟）。等到验证结束前不要关闭窗口"
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        try:
            if page.is_closed():
                return False
        except Exception:  # noqa: BLE001
            return False
        if not await detect_human_verification(page):
            utils.logger.info("[DouYinHumanVerify] 人机验证已通过，自动继续")
            await park_window(page)
            return True
    utils.logger.error(
        f"[DouYinHumanVerify] 等待人机验证超时（{timeout // 60} 分钟），本次采集先停下"
    )
    return False


__all__ = [
    "DEFAULT_WAIT_SECONDS",
    "HEADFUL_OFFSCREEN_ARGS",
    "HEADFUL_VISIBLE_ARGS",
    "PARK_BOUNDS",
    "POLL_INTERVAL_SECONDS",
    "REVEAL_BOUNDS",
    "browser_is_headless",
    "detect_human_verification",
    "park_window",
    "reveal_window",
    "wait_for_human_verification",
    "wait_seconds",
]
