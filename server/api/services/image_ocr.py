# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""纯 ONNX 图文 OCR 服务（RapidOCR + SQLite 持久缓存）。

- 使用 ``rapidocr-onnxruntime``，不引入 ``torch`` / ``paddle`` 重依赖。
- 识别结果按 ``(resolved_path, mtime_ns, size)`` 缓存在 ``RUNTIME_DIR/ocr_cache.sqlite3``，
  避免语义索引重建时重复识别同一张图片。
- 对 HTTP / MCP 调用支持 ``allowed_roots`` 路径白名单校验，防止目录穿越。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import paths

_LOCK = threading.RLock()
_OCR_INSTANCE: Any = None
_OCR_FAILED = False
IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp"})


def ocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


def _get_ocr() -> Any:
    global _OCR_INSTANCE, _OCR_FAILED
    if _OCR_INSTANCE is not None:
        return _OCR_INSTANCE
    if _OCR_FAILED:
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-untyped]

        _OCR_INSTANCE = RapidOCR()
        return _OCR_INSTANCE
    except Exception:  # noqa: BLE001
        _OCR_FAILED = True
        return None


def _cache_db_path() -> Path:
    return paths.RUNTIME_DIR / "ocr_cache.sqlite3"


def _connect_cache() -> sqlite3.Connection:
    db_file = _cache_db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=15.0)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ocr_cache (
            path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            text TEXT NOT NULL DEFAULT '',
            lines_json TEXT NOT NULL DEFAULT '[]',
            updated_at REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    return conn


def _ensure_within_roots(target: Path, allowed_roots: Tuple[Path, ...]) -> Path:
    resolved = target.expanduser().resolve(strict=False)
    for root in allowed_roots:
        root_resolved = root.expanduser().resolve(strict=False)
        try:
            resolved.relative_to(root_resolved)
            return resolved
        except ValueError:
            continue
    raise PermissionError(f"路径超出允许范围: {target}")


def extract_image_text(
    image_path: Path | str,
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """识别单张本地图片中的文字，并按 mtime/size 缓存结果。"""
    target = Path(image_path)
    if allowed_roots is not None:
        target = _ensure_within_roots(target, allowed_roots)
    else:
        target = target.expanduser().resolve(strict=False)

    if not target.is_file():
        raise FileNotFoundError(f"图片文件不存在: {target}")

    stat = target.stat()
    key = str(target)

    if use_cache:
        with _LOCK:
            conn = _connect_cache()
            try:
                row = conn.execute(
                    "SELECT mtime_ns, size, text, lines_json FROM ocr_cache WHERE path = ?",
                    (key,),
                ).fetchone()
                if row and int(row[0]) == stat.st_mtime_ns and int(row[1]) == stat.st_size:
                    try:
                        lines = json.loads(row[3] or "[]")
                    except Exception:
                        lines = []
                    return {
                        "path": key,
                        "text": str(row[2] or ""),
                        "lines": lines,
                        "cached": True,
                        "engine": "rapidocr-onnxruntime",
                    }
            finally:
                conn.close()

    engine = _get_ocr()
    if engine is None:
        raise RuntimeError("RapidOCR 引擎不可用，请确认已安装 rapidocr-onnxruntime")

    raw_result, _ = engine(key)
    lines: List[str] = []
    if isinstance(raw_result, list):
        for entry in raw_result:
            # RapidOCR 返回项格式：[box, text, score]
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                txt = str(entry[1] or "").strip()
                if txt:
                    lines.append(txt)
    full_text = "\n".join(lines).strip()

    with _LOCK:
        conn = _connect_cache()
        try:
            conn.execute(
                """
                INSERT INTO ocr_cache (path, mtime_ns, size, text, lines_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    mtime_ns=excluded.mtime_ns,
                    size=excluded.size,
                    text=excluded.text,
                    lines_json=excluded.lines_json,
                    updated_at=excluded.updated_at
                """,
                (
                    key,
                    stat.st_mtime_ns,
                    stat.st_size,
                    full_text,
                    json.dumps(lines, ensure_ascii=False),
                    time.time(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "path": key,
        "text": full_text,
        "lines": lines,
        "cached": False,
        "engine": "rapidocr-onnxruntime",
    }


def extract_images_text(
    image_paths: Sequence[str],
    *,
    max_images: int = 4,
    max_chars: int = 3000,
) -> str:
    """批量识别多张本地图片并拼接文字（跳过不存在或不可读文件）。"""
    if not image_paths or not ocr_available():
        return ""
    chunks: List[str] = []
    seen: set[str] = set()
    used = 0
    for raw in image_paths:
        if used >= max_images:
            break
        if not raw or raw in seen:
            continue
        seen.add(raw)
        path = Path(raw)
        if path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
            continue
        try:
            res = extract_image_text(path, use_cache=True)
            txt = str(res.get("text") or "").strip()
            if txt:
                chunks.append(txt)
            used += 1
        except Exception:  # noqa: BLE001 - 单张图片失败不阻断整体索引
            continue
    return "\n".join(chunks)[:max_chars]


def cache_stats() -> Dict[str, Any]:
    db_file = _cache_db_path()
    if not db_file.is_file():
        return {"entries": 0, "size_bytes": 0, "db_path": str(db_file)}
    with _LOCK:
        conn = _connect_cache()
        try:
            entries = int(conn.execute("SELECT COUNT(*) FROM ocr_cache").fetchone()[0])
        finally:
            conn.close()
    try:
        size_bytes = int(db_file.stat().st_size)
    except OSError:
        size_bytes = 0
    return {"entries": entries, "size_bytes": size_bytes, "db_path": str(db_file)}


def clear_cache() -> Dict[str, Any]:
    db_file = _cache_db_path()
    if not db_file.is_file():
        return {"cleared": 0}
    with _LOCK:
        conn = _connect_cache()
        try:
            cur = conn.execute("DELETE FROM ocr_cache")
            conn.commit()
            cleared = int(cur.rowcount or 0)
        finally:
            conn.close()
    return {"cleared": cleared}
