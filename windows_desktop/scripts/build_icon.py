# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""把 build/icon.svg 渲染成 electron-builder 需要的 build/icon.png。

用仓库 .venv 里的 Playwright + 系统 Chrome 渲染，保证与启动页同一个矢量源。
用法：.venv/Scripts/python.exe windows_desktop/scripts/build_icon.py
"""

from __future__ import annotations

import struct
from pathlib import Path

from playwright.sync_api import sync_playwright

DESKTOP_DIR = Path(__file__).resolve().parent.parent
SVG_PATH = DESKTOP_DIR / "build" / "icon.svg"
PNG_PATH = DESKTOP_DIR / "build" / "icon.png"
ICON_SIZE = 512


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit(f"{path} 不是 PNG")
    width, height = struct.unpack(">II", head[16:24])
    return width, height


def main() -> None:
    svg = SVG_PATH.read_text(encoding="utf-8")
    html = (
        "<!doctype html><html><head><meta charset='utf-8'></head>"
        f"<body style='margin:0;background:transparent'>{svg}</body></html>"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(
            viewport={"width": ICON_SIZE, "height": ICON_SIZE},
            device_scale_factor=1,
        )
        page.set_content(html)
        page.screenshot(path=str(PNG_PATH), omit_background=True)
        browser.close()

    width, height = png_size(PNG_PATH)
    if (width, height) != (ICON_SIZE, ICON_SIZE):
        raise SystemExit(f"图标尺寸不符：{width}x{height}，期望 {ICON_SIZE}x{ICON_SIZE}")
    print(f"icon ok: {PNG_PATH} ({width}x{height}, {PNG_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
