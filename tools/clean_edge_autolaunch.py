# -*- coding: utf-8 -*-
"""清理 Microsoft Edge 启动增强残留的 ``MicrosoftEdgeAutoLaunch_*`` 自启项。

背景：Edge 的「启动增强」会在
``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`` 下写入
``MicrosoftEdgeAutoLaunch_<hash>``，指向 ``msedge.exe --win-session-start``。
它每次注册只加不删，机器上堆积过多后，Windows 会话启动时会并发开出多个
「新建标签页」空白窗口。

用法::

    python tools/clean_edge_autolaunch.py            # 清理全部，保留最新一个
    python tools/clean_edge_autolaunch.py --all      # 全部删除（推荐）
    python tools/clean_edge_autolaunch.py --dry-run  # 只看不动

彻底根治仍建议在 Edge 设置 › 系统和性能 关闭「启动增强」
与「关闭 Microsoft Edge 后继续运行后台扩展和应用」；本脚本用于清掉历史残留。
"""
from __future__ import annotations

import argparse
import sys

try:
    import winreg
except ImportError:  # 非 Windows
    winreg = None  # type: ignore[assignment]

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
PREFIX = "MicrosoftEdgeAutoLaunch_"


def list_edge_autolaunch() -> list[tuple[str, str]]:
    if winreg is None:
        return []
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
        count = winreg.QueryInfoKey(key)[1]
        items: list[tuple[str, str]] = []
        for index in range(count):
            name, value, _ = winreg.EnumValue(key, index)
            if name.startswith(PREFIX):
                items.append((name, value))
        return items


def clean(remove_all: bool, dry_run: bool) -> int:
    if winreg is None:
        print("仅支持 Windows")
        return 1

    items = list_edge_autolaunch()
    print(f"发现 {len(items)} 个 Edge 自启项")
    if not items:
        return 0

    keep = set() if remove_all else {items[0][0]}
    removed = 0
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        for name, value in items:
            if name in keep:
                print(f"  保留 {name}")
                continue
            print(f"  {'将删除' if dry_run else '删除'} {name}")
            if not dry_run:
                winreg.DeleteValue(key, name)
            removed += 1

    print(f"{'预演' if dry_run else '实际'}删除 {removed} 个")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="清理 Edge 启动增强残留自启项")
    parser.add_argument("--all", action="store_true", help="全部删除（默认保留一个）")
    parser.add_argument("--dry-run", action="store_true", help="只列出，不删除")
    args = parser.parse_args()
    return clean(args.all, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
