# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""内容记录的只读 SQLite 索引。

JSONL 仍是唯一数据源，这里只保存从 ``_collect_records()`` 归一化出来的查询副本，
不参与采集写入。索引按记录指纹校验：记录没变就直接走 SQL，不再逐条遍历；
记录变了整表重建（当前两千条量级约几十毫秒），避免增量同步的边界问题。

建在 ``<DATA_HOME>/.runtime/content_index.sqlite3``，切换数据目录时随之切换。
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from pathlib import Path

import paths

_LOCK = threading.Lock()
_LAST: dict[str, object] = {
    "path": "",
    "fingerprint": "",
    "rows": 0,
    "records_id": 0,
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    platform TEXT NOT NULL,
    note_id TEXT NOT NULL,
    creator_hash TEXT NOT NULL DEFAULT '',
    author_lc TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    likes INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    published_at INTEGER NOT NULL DEFAULT 0,
    sort_ts INTEGER NOT NULL DEFAULT 0,
    source_file TEXT NOT NULL DEFAULT '',
    remote_media TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (platform, note_id)
);
CREATE TABLE IF NOT EXISTS note_keys (
    platform TEXT NOT NULL,
    note_id TEXT NOT NULL,
    key_value TEXT NOT NULL,
    PRIMARY KEY (platform, note_id, key_value)
);
CREATE INDEX IF NOT EXISTS ix_notes_creator
    ON notes(platform, creator_hash, sort_ts DESC);
CREATE INDEX IF NOT EXISTS ix_notes_sort
    ON notes(platform, sort_ts DESC);
CREATE INDEX IF NOT EXISTS ix_note_keys_value
    ON note_keys(platform, key_value);
CREATE INDEX IF NOT EXISTS ix_notes_source_file
    ON notes(source_file);
CREATE TABLE IF NOT EXISTS indexed_files (
    source_file TEXT PRIMARY KEY,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _db_path() -> Path:
    return paths.RUNTIME_DIR / "content_index.sqlite3"


def _seconds(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    number = int(value)
    return number // 1000 if number > 1_000_000_000_000 else number


def _creator_keys(raw: dict, author_lc: str) -> list[str]:
    """创作者可匹配值：平台 uid 原样 + 小写，作者昵称小写。"""
    values: list[str] = []
    for field in ("user_id", "sec_uid", "author_user_id", "uid", "creator_id", "unique_id"):
        text = str(raw.get(field) or "").strip()
        if text:
            values.append(text)
            lower = text.lower()
            if lower != text:
                values.append(lower)
    raw_nickname = str(raw.get("nickname") or "").strip().lstrip("@").lower()
    if raw_nickname:
        values.append(raw_nickname)
    if author_lc:
        values.append(author_lc)
    # 去重，顺序无所谓
    return list(dict.fromkeys(values))


def _item_to_row_and_keys(item: dict) -> tuple[tuple, list[tuple]] | None:
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    platform = str(item.get("platform") or "").strip().lower()
    note_id = str(item.get("id") or "").strip()
    if not platform or not note_id:
        return None
    creator_hash = str(raw.get("creator_hash") or "").strip().lower()
    author_lc = (
        str(item.get("author") or raw.get("nickname") or "").strip().lstrip("@").lower()
    )
    published = _seconds(item.get("published_at"))
    # 与原接口一致：没有发布时间的整理记录排在最后，不拿入库时间顶替
    sort_ts = published
    title = str(item.get("title") or "")
    url = str(item.get("url") or "").strip()
    if not url and platform == "dy":
        url = f"https://www.douyin.com/video/{note_id}"
    media = item.get("media") or []
    remote_media = str(media[0] or "") if isinstance(media, list) and media else ""
    row = (
        platform,
        note_id,
        creator_hash,
        author_lc,
        title,
        url,
        int(item.get("likes") or 0),
        int(item.get("comments") or 0),
        published,
        sort_ts,
        str(item.get("source_file") or ""),
        remote_media,
    )
    keys = [(platform, note_id, key_value) for key_value in _creator_keys(raw, author_lc)]
    return row, keys


def _build_rows(records: dict) -> tuple[list[tuple], list[tuple], str]:
    notes = records.get("note") or {}
    rows: list[tuple] = []
    keys: list[tuple] = []
    fingerprint = hashlib.blake2b(digest_size=16)
    for item in notes.values():
        built = _item_to_row_and_keys(item)
        if built is None:
            continue
        row, item_keys = built
        rows.append(row)
        keys.extend(item_keys)
        # 指纹覆盖所有会进入索引的字段，避免「内容改了但索引没变」
        fingerprint.update(repr(row).encode("utf-8", "ignore"))
        fingerprint.update(b"\x1f")

    rows.sort(key=lambda row: (row[0], row[1]))
    keys.sort()
    return rows, keys, fingerprint.hexdigest()


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _fingerprint_in_db(conn: sqlite3.Connection) -> tuple[str, int]:
    try:
        value = conn.execute(
            "SELECT value FROM meta WHERE key='fingerprint'"
        ).fetchone()
        count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    except sqlite3.DatabaseError:
        return "", 0
    return (str(value[0]) if value else "", int(count or 0))


def _rebuild(path: Path, rows: list[tuple], keys: list[tuple], fingerprint: str) -> None:
    conn = _connect(path)
    try:
        conn.executescript(_SCHEMA)
        with conn:
            conn.execute("DELETE FROM notes")
            conn.execute("DELETE FROM note_keys")
            conn.executemany(
                "INSERT OR REPLACE INTO notes "
                "(platform, note_id, creator_hash, author_lc, title, url, likes, "
                "comments, published_at, sort_ts, source_file, remote_media) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            conn.executemany(
                "INSERT OR IGNORE INTO note_keys (platform, note_id, key_value) "
                "VALUES (?, ?, ?)",
                keys,
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('fingerprint', ?)",
                (fingerprint,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('rows', ?)",
                (str(len(rows)),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('mode', 'records')"
            )
            conn.execute("DELETE FROM indexed_files")
    finally:
        conn.close()


def _sync_from_disk_once(path: Path) -> None:
    from ..routers import data as data_router

    disk_files: dict[str, tuple[Path, int, int]] = {}
    if data_router.DATA_DIR.exists():
        for root, filenames in data_router._walk_data():
            for filename in filenames:
                file_path = Path(root) / filename
                if not data_router._is_record_file(file_path):
                    continue
                try:
                    stat = file_path.stat()
                    rel_path = str(file_path.relative_to(data_router.DATA_DIR))
                except OSError:
                    continue
                disk_files[rel_path] = (file_path, stat.st_mtime_ns, stat.st_size)

    conn = _connect(path)
    try:
        conn.executescript(_SCHEMA)
        mode_row = conn.execute(
            "SELECT value FROM meta WHERE key='mode'"
        ).fetchone()
        mode = str(mode_row[0]) if mode_row else ""
        reset_tables = mode != "disk"
        if reset_tables:
            stored_files: dict[str, tuple[int, int]] = {}
        else:
            stored_files = {
                str(row[0]): (int(row[1]), int(row[2]))
                for row in conn.execute(
                    "SELECT source_file, mtime_ns, size FROM indexed_files"
                ).fetchall()
            }

        deleted = [sf for sf in stored_files if sf not in disk_files]
        changed = [
            (sf, fp, mtime, size)
            for sf, (fp, mtime, size) in disk_files.items()
            if stored_files.get(sf) != (mtime, size)
        ]
        if not reset_tables and not deleted and not changed:
            return

        rows_to_insert: list[tuple] = []
        keys_to_insert: list[tuple] = []
        files_to_upsert: list[tuple[str, int, int]] = []
        for sf, fp, mtime, size in changed:
            try:
                kind, items = data_router._cached_items(fp)
            except (OSError, ValueError):
                continue
            files_to_upsert.append((sf, mtime, size))
            if kind != "note":
                continue
            for item in items:
                built = _item_to_row_and_keys(item)
                if built is None:
                    continue
                row, item_keys = built
                rows_to_insert.append(row)
                keys_to_insert.extend(item_keys)

        with conn:
            if reset_tables:
                conn.execute("DELETE FROM notes")
                conn.execute("DELETE FROM note_keys")
                conn.execute("DELETE FROM indexed_files")
            else:
                stale = [(sf,) for sf in deleted] + [(sf,) for sf, *_ in changed]
                if stale:
                    conn.executemany(
                        "DELETE FROM note_keys WHERE (platform, note_id) IN ("
                        "SELECT platform, note_id FROM notes WHERE source_file = ?)",
                        stale,
                    )
                    conn.executemany(
                        "DELETE FROM notes WHERE source_file = ?", stale
                    )
                    conn.executemany(
                        "DELETE FROM indexed_files WHERE source_file = ?", stale
                    )
            if rows_to_insert:
                conn.executemany(
                    "INSERT OR REPLACE INTO notes "
                    "(platform, note_id, creator_hash, author_lc, title, url, likes, "
                    "comments, published_at, sort_ts, source_file, remote_media) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows_to_insert,
                )
            if keys_to_insert:
                conn.executemany(
                    "INSERT OR IGNORE INTO note_keys (platform, note_id, key_value) "
                    "VALUES (?, ?, ?)",
                    keys_to_insert,
                )
            if files_to_upsert:
                conn.executemany(
                    "INSERT OR REPLACE INTO indexed_files (source_file, mtime_ns, size) "
                    "VALUES (?, ?, ?)",
                    files_to_upsert,
                )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('mode', 'disk')"
            )
            conn.execute("DELETE FROM meta WHERE key='fingerprint'")
    finally:
        conn.close()


def sync_from_disk() -> Path:
    """增量同步磁盘记录文件到 SQLite 索引（未变动文件零解析）。"""
    from ..routers import data as data_router

    if getattr(data_router, "_collect_records", None) is not getattr(
        data_router, "_ORIGINAL_COLLECT_RECORDS", None
    ):
        return ensure_index(data_router._collect_records())

    path = _db_path()
    with _LOCK:
        try:
            _sync_from_disk_once(path)
        except sqlite3.DatabaseError:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            _sync_from_disk_once(path)
        _LAST.update(path=str(path), fingerprint="", rows=0, records_id=0)
        return path


def ensure_index(records: dict) -> Path:
    """确保磁盘索引与当前记录一致，返回数据库路径。"""
    path = _db_path()
    # 同一份记录对象（_collect_records 的进程内缓存）不必每次重新展开和算指纹
    if (
        _LAST["path"] == str(path)
        and _LAST["records_id"] == id(records)
        and path.is_file()
    ):
        return path
    rows, keys, fingerprint = _build_rows(records)
    if (
        _LAST["path"] == str(path)
        and _LAST["fingerprint"] == fingerprint
        and _LAST["rows"] == len(rows)
        and path.is_file()
    ):
        _LAST["records_id"] = id(records)
        return path
    with _LOCK:
        if (
            _LAST["path"] == str(path)
            and _LAST["fingerprint"] == fingerprint
            and _LAST["rows"] == len(rows)
            and path.is_file()
        ):
            _LAST["records_id"] = id(records)
            return path
        existing = ("", 0)
        if path.is_file():
            conn = None
            try:
                conn = _connect(path)
                existing = _fingerprint_in_db(conn)
            except sqlite3.DatabaseError:
                existing = ("", 0)
            finally:
                if conn is not None:
                    conn.close()
        if existing != (fingerprint, len(rows)):
            try:
                _rebuild(path, rows, keys, fingerprint)
            except sqlite3.DatabaseError:
                # 索引损坏就删掉重来，JSONL 是唯一数据源，不存在数据丢失
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
                _rebuild(path, rows, keys, fingerprint)
        _LAST.update(
            path=str(path),
            fingerprint=fingerprint,
            rows=len(rows),
            records_id=id(records),
        )
        return path


def _query_db(
    path: Path,
    platform: str,
    creator_hash: str = "",
    creator_id: str = "",
    nickname: str = "",
    unique_id: str = "",
    extra_hashes: list[str] | None = None,
    extra_creator_ids: list[str] | None = None,
) -> list[dict]:
    key_values: list[str] = []
    for value in (creator_id, *(extra_creator_ids or []), nickname, unique_id):
        text = str(value or "").strip().lstrip("@")
        if not text:
            continue
        key_values.append(text)
        lower = text.lower()
        if lower != text:
            key_values.append(lower)
    key_values = list(dict.fromkeys(key_values))
    all_hashes = list(
        dict.fromkeys(
            h
            for h in (
                str(v or "").strip().lower()
                for v in (creator_hash, *(extra_hashes or []))
            )
            if h
        )
    )
    extra_id_keys = list(
        dict.fromkeys(
            t
            for value in (extra_creator_ids or [])
            for t in (
                str(value or "").strip().lstrip("@"),
                str(value or "").strip().lstrip("@").lower(),
            )
            if t
        )
    )

    if all_hashes and extra_id_keys:
        h_placeholders = ",".join("?" for _ in all_hashes)
        k_placeholders = ",".join("?" for _ in extra_id_keys)
        sql = (
            "SELECT n.note_id, n.title, n.url, n.likes, n.comments, n.published_at, "
            "n.source_file, n.remote_media, n.creator_hash "
            f"FROM notes n WHERE n.platform = ? AND (n.creator_hash IN ({h_placeholders}) "
            "OR EXISTS ("
            "SELECT 1 FROM note_keys k WHERE k.platform = n.platform "
            "AND k.note_id = n.note_id "
            f"AND k.key_value IN ({k_placeholders}))) "
            "ORDER BY n.sort_ts DESC, n.note_id DESC"
        )
        params: list[object] = [platform, *all_hashes, *extra_id_keys]
    elif all_hashes:
        placeholders = ",".join("?" for _ in all_hashes)
        sql = (
            "SELECT n.note_id, n.title, n.url, n.likes, n.comments, n.published_at, "
            "n.source_file, n.remote_media, n.creator_hash "
            f"FROM notes n WHERE n.platform = ? AND n.creator_hash IN ({placeholders}) "
            "ORDER BY n.sort_ts DESC, n.note_id DESC"
        )
        params = [platform, *all_hashes]
    elif key_values:
        placeholders = ",".join("?" for _ in key_values)
        sql = (
            "SELECT n.note_id, n.title, n.url, n.likes, n.comments, n.published_at, "
            "n.source_file, n.remote_media, n.creator_hash "
            "FROM notes n WHERE n.platform = ? AND EXISTS ("
            "SELECT 1 FROM note_keys k WHERE k.platform = n.platform "
            "AND k.note_id = n.note_id "
            f"AND k.key_value IN ({placeholders})) "
            "ORDER BY n.sort_ts DESC, n.note_id DESC"
        )
        params = [platform, *key_values]
    else:
        return []
    conn = sqlite3.connect(path, timeout=10)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": row[0],
            "title": row[1],
            "url": row[2],
            "likes": row[3],
            "comments": row[4],
            "published_at": row[5],
            "source_file": row[6],
            "remote_media": row[7],
            "creator_hash": row[8],
        }
        for row in rows
    ]


def query(
    records: dict,
    platform: str,
    creator_hash: str = "",
    creator_id: str = "",
    nickname: str = "",
    unique_id: str = "",
    extra_hashes: list[str] | None = None,
    extra_creator_ids: list[str] | None = None,
) -> list[dict]:
    """按创作者查已采集作品，返回按发布时间倒序的索引行。"""
    path = ensure_index(records)
    return _query_db(
        path,
        platform,
        creator_hash=creator_hash,
        creator_id=creator_id,
        nickname=nickname,
        unique_id=unique_id,
        extra_hashes=extra_hashes,
        extra_creator_ids=extra_creator_ids,
    )


def query_from_disk(
    platform: str,
    creator_hash: str = "",
    creator_id: str = "",
    nickname: str = "",
    unique_id: str = "",
    extra_hashes: list[str] | None = None,
    extra_creator_ids: list[str] | None = None,
) -> list[dict]:
    """直接基于磁盘增量索引按创作者查已采集作品，避免 _COLLECT_LOCK 与整表重建。"""
    path = sync_from_disk()
    return _query_db(
        path,
        platform,
        creator_hash=creator_hash,
        creator_id=creator_id,
        nickname=nickname,
        unique_id=unique_id,
        extra_hashes=extra_hashes,
        extra_creator_ids=extra_creator_ids,
    )


def get_creator_published_seconds() -> dict[tuple[str, str], list[float]]:
    """直接从增量 SQLite 索引聚合各创作者作品发布时间轴，供未读角标秒级查询。"""
    path = sync_from_disk()
    grouped: dict[tuple[str, str], list[float]] = {}
    conn = sqlite3.connect(path, timeout=10)
    try:
        rows = conn.execute(
            "SELECT platform, creator_hash, published_at FROM notes "
            "WHERE creator_hash != '' AND published_at > 0"
        ).fetchall()
    finally:
        conn.close()
    for platform, creator_hash, published_at in rows:
        grouped.setdefault((str(platform), str(creator_hash).strip().lower()), []).append(
            float(published_at)
        )
    return grouped


def get_collected_note_ids(platform: str, creator_hashes: set[str]) -> set[str]:
    """直接从 SQLite 索引查询指定创作者已采集的作品 ID，免去全盘扫描。"""
    hashes = sorted({h.strip().lower() for h in creator_hashes if str(h).strip()})
    if not hashes:
        return set()
    path = sync_from_disk()
    placeholders = ",".join("?" for _ in hashes)
    sql = (
        "SELECT note_id FROM notes WHERE platform = ? "
        f"AND creator_hash IN ({placeholders})"
    )
    conn = sqlite3.connect(path, timeout=10)
    try:
        rows = conn.execute(sql, [platform.strip().lower(), *hashes]).fetchall()
    finally:
        conn.close()
    return {str(row[0]) for row in rows if row and row[0]}


def get_latest_creator_boundary(platform: str, creator_hash: str) -> dict | None:
    """直接从 SQLite 索引查询创作者最新一条作品的发布时间边界。"""
    hash_value = str(creator_hash or "").strip().lower()
    if not hash_value:
        return None
    path = sync_from_disk()
    sql = (
        "SELECT note_id, published_at FROM notes "
        "WHERE platform = ? AND creator_hash = ? AND published_at > 0 "
        "ORDER BY sort_ts DESC, note_id DESC LIMIT 1"
    )
    conn = sqlite3.connect(path, timeout=10)
    try:
        row = conn.execute(sql, [platform.strip().lower(), hash_value]).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {"creator_boundary": int(row[1]), "creator_boundary_id": str(row[0] or "")}


def reset_cache() -> None:
    """测试或切换数据目录后清掉进程内的命中标记。"""
    _LAST.update(path="", fingerprint="", rows=0, records_id=0)
