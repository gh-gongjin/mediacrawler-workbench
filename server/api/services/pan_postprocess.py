# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘下载完成后处理：安全解压常见归档文件（.zip / .tar / .tar.gz / .tgz）。"""

from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path
from typing import Dict

SUPPORTED_ARCHIVE_SUFFIXES = (".zip", ".tar", ".tgz", ".tar.gz")


def is_supported_archive(path: Path) -> bool:
    name = Path(path).name.lower()
    return any(name.endswith(ext) for ext in SUPPORTED_ARCHIVE_SUFFIXES)


def _safe_target(root: Path, member_name: str) -> Path | None:
    rel = Path(member_name)
    if rel.is_absolute() or ".." in rel.parts:
        return None
    dest = (root / rel).resolve()
    if root != dest and root not in dest.parents:
        return None
    return dest


def extract_archive(archive_path: Path, *, clean_source: bool = False) -> Dict[str, object]:
    """安全解压到同级 ``<stem>/`` 目录，防止路径穿越。"""
    src = Path(archive_path)
    if not src.is_file():
        raise FileNotFoundError(f"压缩包不存在: {src}")
    if not is_supported_archive(src):
        raise ValueError(f"暂不支持自动解压该格式: {src.suffix}")

    lower_name = src.name.lower()
    stem = src.name[:-7] if lower_name.endswith(".tar.gz") else src.stem
    dest_root = (src.parent / stem).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    count = 0
    if lower_name.endswith(".zip"):
        with zipfile.ZipFile(src, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                target = _safe_target(dest_root, info.filename)
                if target is None:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as fin, open(target, "wb") as fout:
                    fout.write(fin.read())
                count += 1
    else:
        with tarfile.open(src, "r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                target = _safe_target(dest_root, member.name)
                if target is None:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                fin = tf.extractfile(member)
                if fin is None:
                    continue
                with fin, open(target, "wb") as fout:
                    fout.write(fin.read())
                count += 1

    if clean_source and count > 0:
        try:
            src.unlink(missing_ok=True)
        except OSError:
            pass

    return {"extracted_dir": str(dest_root), "files": count}
