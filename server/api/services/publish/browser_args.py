# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布侧浏览器启动参数的唯一事实源。

AGENTS.md §4：起浏览器做事的路径只能用有头浏览器，并把窗口挪到屏幕外；
共用的启动参数只写一份常量，禁止复制字面量。发布侧（YouTube Studio 与
B站创作中心投稿）共用 ``PUBLISH_HEADFUL_ARGS``，不要与抖音取数侧的
``_DOUYIN_HEADFUL_ARGS`` 合并 —— 两边窗口尺寸与用途不同，合并过一次就会
出现「改了一边、另一边悄悄分叉」的老问题。

上传通道在 M2 落地，本文件提前定义常量是为了让机械守卫从第一行代码起生效。
"""

from __future__ import annotations

# 窗口位置字面量在 services/publish/ 下只允许出现在这一处。
PUBLISH_HEADFUL_ARGS: tuple[str, ...] = (
    "--window-position=-32000,-32000",
    "--window-size=1280,900",
    "--disable-blink-features=AutomationControlled",
)

# 上传通道用 launch_persistent_context(headless=PUBLISH_HEADFUL,
# args=list(PUBLISH_HEADFUL_ARGS)) 直接控；不要走
# BrowserLauncher.launch_browser(headless=False)：它在有头分支会追加
# --start-maximized，窗口会真的弹到用户屏幕上。
PUBLISH_HEADFUL = False


def chrome_executable() -> str:
    """发布侧使用的浏览器可执行文件：本机系统 Chrome/Edge，优先 Chrome。

    为什么不用 Playwright 自带 Chromium：项目里所有起浏览器的链路（抖音、
    B站、快手采集）都走 ``channel="chrome"`` 的系统浏览器；Playwright 自带
    Chromium 的版本号跟 ``playwright`` 包绑定，venv 里的版本一变就要重新
    ``playwright install``（本机实测缺 chromium-1248），装系统 Chrome 之后就
    不必为发布单独下一份几百 MB 的浏览器。

    探测不到任何浏览器时返回空串，由 Playwright 回落到自带 Chromium，
    让调用方拿到原生报错，而不是在这里吞掉。
    """
    try:
        from tools.browser_launcher import BrowserLauncher

        candidates = BrowserLauncher().detect_browser_paths()
    except Exception:  # noqa: BLE001 - 探测失败只影响能否落到系统浏览器
        return ""
    return candidates[0] if candidates else ""


__all__ = ["PUBLISH_HEADFUL_ARGS", "PUBLISH_HEADFUL", "chrome_executable"]
