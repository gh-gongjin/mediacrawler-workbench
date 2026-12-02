# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Python 文件版权头检查与自动补齐。

pre-commit 会把暂存的文件名追加在 entry 之后，因此两种调用都支持：

    python tools/file_header_manager.py --check [文件...]
    python tools/file_header_manager.py [文件...]

不带文件名时扫描仓库主代码目录（server / tests / tools）。
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path
from typing import Iterable, List

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIRS = ("server", "tests", "tools")
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache"}
HEADER_MARKER = "This file is part of MediaCrawler Workbench project."
LICENSE_MARKER = "Licensed under the Non-Commercial Learning License. See LICENSE in the project root."
CODING_RE = re.compile(r"^#.*coding[:=]\s*[-\w.]+")


def header_lines(year: int, include_coding: bool = True) -> List[str]:
    lines = [
        f"# Copyright (c) {year} 龚进",
        "#",
        f"# {HEADER_MARKER}",
        f"# {LICENSE_MARKER}",
    ]
    if include_coding:
        lines.insert(0, "# -*- coding: utf-8 -*-")
    return lines


def has_header(text: str) -> bool:
    head = "\n".join(text.splitlines()[:15])
    return HEADER_MARKER in head and LICENSE_MARKER in head


def iter_python_files(targets: Iterable[str]) -> Iterable[Path]:
    for target in targets:
        path = Path(target)
        if path.is_file():
            if path.suffix == ".py":
                yield path
            continue
        if not path.is_dir():
            print(f"跳过不存在的路径：{target}", file=sys.stderr)
            continue
        for item in sorted(path.rglob("*.py")):
            if any(part in SKIP_DIRS for part in item.parts):
                continue
            yield item


def display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig")


def ensure_header(path: Path) -> bool:
    """补齐版权头，返回文件是否被修改。"""
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    if has_header(text):
        return False

    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()

    insert_at = 1 if lines and lines[0].startswith("#!") else 0
    has_coding = any(CODING_RE.match(line) for line in lines[:5])
    if insert_at < len(lines) and CODING_RE.match(lines[insert_at]):
        insert_at += 1

    head = header_lines(date.today().year, include_coding=not has_coding)
    tail = lines[insert_at:]
    # 已有空行时不再补，避免插入后出现连续两个空行
    if tail and tail[0].strip():
        tail = [""] + tail

    body = newline.join(lines[:insert_at] + head + tail) + newline

    data = body.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    path.write_bytes(data)
    return True


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="检查或补齐 Python 文件版权头")
    parser.add_argument("--check", action="store_true", help="只检查，不修改文件")
    parser.add_argument("files", nargs="*", help="待处理的 Python 文件或目录")
    args = parser.parse_args()

    targets = args.files or [str(REPO_ROOT / name) for name in DEFAULT_DIRS]
    files = list(iter_python_files(targets))
    failures = 0

    if args.check:
        missing = []
        for path in files:
            try:
                if not has_header(read_text(path)):
                    missing.append(path)
            except (OSError, UnicodeDecodeError) as exc:
                print(f"无法读取：{display_path(path)}（{exc}）", file=sys.stderr)
                failures += 1
        for path in missing:
            print(f"缺少版权头：{display_path(path)}")
        return 1 if missing or failures else 0

    changed = 0
    for path in files:
        try:
            if ensure_header(path):
                print(f"已补齐版权头：{display_path(path)}")
                changed += 1
        except (OSError, UnicodeDecodeError) as exc:
            print(f"处理失败：{display_path(path)}（{exc}）", file=sys.stderr)
            failures += 1

    if not failures:
        print(f"检查完成：共 {len(files)} 个文件，补齐 {changed} 个。")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
