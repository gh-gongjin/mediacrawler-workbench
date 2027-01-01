# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""统一的 SQLite WAL 任务状态存储（``RUNTIME_DIR/tasks_wal.sqlite3``）。

逐步替代分散的 ``*_tasks.json`` 全量读写，提供原子更新、低写入抖动与历史自动裁剪。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import paths

_LOCK = threading.RLock()


def _db_path() -> Path:
    return paths.RUNTIME_DIR / "tasks_wal.sqlite3"


def _connect() -> sqlite3.Connection:
    db_file = _db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            namespace TEXT NOT NULL,
            task_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL DEFAULT 0,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (namespace, task_id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_tasks_ns_created ON tasks(namespace, created_at DESC)"
    )
    return conn


def upsert(namespace: str, task_id: str, payload: Dict[str, Any]) -> None:
    ns = str(namespace)
    tid = str(task_id)
    status = str(payload.get("status") or "")
    created_at = str(payload.get("created_at") or "")
    encoded = json.dumps(payload, ensure_ascii=False, default=str)
    now = time.time()
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO tasks (namespace, task_id, status, created_at, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(namespace, task_id) DO UPDATE SET
                    status=excluded.status,
                    created_at=excluded.created_at,
                    updated_at=excluded.updated_at,
                    payload_json=excluded.payload_json
                """,
                (ns, tid, status, created_at, now, encoded),
            )
            conn.commit()
        finally:
            conn.close()


def get(namespace: str, task_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT payload_json FROM tasks WHERE namespace = ? AND task_id = ?",
                (str(namespace), str(task_id)),
            ).fetchone()
        finally:
            conn.close()
    if not row:
        return None
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def list_tasks(namespace: str, limit: int = 50) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 50), 500))
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT payload_json FROM tasks
                WHERE namespace = ?
                ORDER BY created_at DESC, updated_at DESC
                LIMIT ?
                """,
                (str(namespace), safe_limit),
            ).fetchall()
        finally:
            conn.close()
    out: List[Dict[str, Any]] = []
    for (raw,) in rows:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                out.append(data)
        except Exception:
            continue
    return out


def delete(namespace: str, task_id: str) -> bool:
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "DELETE FROM tasks WHERE namespace = ? AND task_id = ?",
                (str(namespace), str(task_id)),
            )
            conn.commit()
            return bool(cur.rowcount and cur.rowcount > 0)
        finally:
            conn.close()


def prune(namespace: str, keep: int = 50) -> int:
    safe_keep = max(1, int(keep or 50))
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                DELETE FROM tasks
                WHERE namespace = ?
                  AND task_id NOT IN (
                      SELECT task_id FROM tasks
                      WHERE namespace = ?
                      ORDER BY created_at DESC, updated_at DESC
                      LIMIT ?
                  )
                """,
                (str(namespace), str(namespace), safe_keep),
            )
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()
