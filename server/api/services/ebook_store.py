# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""电子书书架存储与索引服务（SQLite + 本地文件归档）。"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths
from .ebook_parser import (
    SUPPORTED_EBOOK_EXTS,
    detect_format,
    parse_ebook_metadata,
    sha256_file,
    validate_magic_bytes,
)

_DB_LOCK = threading.RLock()

DEFAULT_OPDS_SOURCES = [
    {
        "id": "builtin-gutendex",
        "name": "Project Gutenberg（古腾堡公版书库）",
        "url": "https://gutendex.com/books/",
        "kind": "gutendex",
    },
    {
        "id": "builtin-openlibrary",
        "name": "Open Library（开放图书馆）",
        "url": "https://openlibrary.org/search.json",
        "kind": "openlibrary",
    },
    {
        "id": "builtin-archive",
        "name": "Internet Archive（互联网档案馆）",
        "url": "https://archive.org/advancedsearch.php",
        "kind": "archive",
    },
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ebooks_root_dir() -> Path:
    root = paths.DATA_DIR / "ebooks"
    root.mkdir(parents=True, exist_ok=True)
    return root


def books_dir() -> Path:
    d = ebooks_root_dir() / "books"
    d.mkdir(parents=True, exist_ok=True)
    return d


def covers_dir() -> Path:
    d = ebooks_root_dir() / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bilingual_exports_dir() -> Path:
    d = ebooks_root_dir() / "bilingual_exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _db_path() -> Path:
    return ebooks_root_dir() / "ebooks.db"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def ensure_schema() -> None:
    with _DB_LOCK:
        with _connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ebooks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    publisher TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    language TEXT NOT NULL DEFAULT '',
                    format TEXT NOT NULL,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    file_hash TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    cover_path TEXT NOT NULL DEFAULT '',
                    source_type TEXT NOT NULL DEFAULT 'local',
                    source_url TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    last_read_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_ebooks_hash ON ebooks(file_hash);
                CREATE INDEX IF NOT EXISTS idx_ebooks_last_read ON ebooks(last_read_at DESC, created_at DESC);

                CREATE TABLE IF NOT EXISTS ebook_progress (
                    book_id TEXT PRIMARY KEY REFERENCES ebooks(id) ON DELETE CASCADE,
                    cfi TEXT,
                    page INTEGER,
                    scroll_offset REAL,
                    percent REAL NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ebook_bookmarks (
                    id TEXT PRIMARY KEY,
                    book_id TEXT NOT NULL REFERENCES ebooks(id) ON DELETE CASCADE,
                    location TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    excerpt TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT 'amber',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ebook_bookmarks_book ON ebook_bookmarks(book_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS ebook_download_tasks (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    source_type TEXT NOT NULL DEFAULT 'url',
                    status TEXT NOT NULL DEFAULT 'queued',
                    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '',
                    book_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ebook_opds_sources (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'opds',
                    username TEXT NOT NULL DEFAULT '',
                    password TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    builtin INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ebook_translations (
                    text_hash TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (text_hash, source_lang, target_lang, engine)
                );

                CREATE TABLE IF NOT EXISTS ebook_bilingual_exports (
                    id TEXT PRIMARY KEY,
                    book_id TEXT NOT NULL REFERENCES ebooks(id) ON DELETE CASCADE,
                    title TEXT NOT NULL DEFAULT '',
                    source_lang TEXT NOT NULL DEFAULT 'auto',
                    target_lang TEXT NOT NULL DEFAULT 'zh',
                    engine TEXT NOT NULL DEFAULT 'auto',
                    auto_ingest INTEGER NOT NULL DEFAULT 1,
                    glossary_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'queued',
                    total_chapters INTEGER NOT NULL DEFAULT 0,
                    done_chapters INTEGER NOT NULL DEFAULT 0,
                    total_segments INTEGER NOT NULL DEFAULT 0,
                    done_segments INTEGER NOT NULL DEFAULT 0,
                    progress REAL NOT NULL DEFAULT 0,
                    output_path TEXT NOT NULL DEFAULT '',
                    output_filename TEXT NOT NULL DEFAULT '',
                    output_book_id TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ebook_bilingual_book ON ebook_bilingual_exports(book_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS ebook_ai_chunks (
                    book_id TEXT NOT NULL REFERENCES ebooks(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    chapter_title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (book_id, chunk_index)
                );
                """
            )
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(ebook_bilingual_exports)").fetchall()
            }
            if "auto_ingest" not in existing_cols:
                conn.execute(
                    "ALTER TABLE ebook_bilingual_exports ADD COLUMN auto_ingest INTEGER NOT NULL DEFAULT 1"
                )
            if "glossary_json" not in existing_cols:
                conn.execute(
                    "ALTER TABLE ebook_bilingual_exports ADD COLUMN glossary_json TEXT NOT NULL DEFAULT '{}'"
                )
            if "output_book_id" not in existing_cols:
                conn.execute(
                    "ALTER TABLE ebook_bilingual_exports ADD COLUMN output_book_id TEXT NOT NULL DEFAULT ''"
                )
            now = _now_iso()
            # 移除已改为付费/需认证(401)的旧内置 Standard Ebooks 源
            conn.execute(
                "DELETE FROM ebook_opds_sources WHERE id = 'builtin-standard-ebooks' AND builtin = 1 AND username = ''"
            )
            for item in DEFAULT_OPDS_SOURCES:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO ebook_opds_sources
                    (id, name, url, kind, username, password, enabled, builtin, created_at)
                    VALUES (?, ?, ?, ?, '', '', 1, 1, ?)
                    """,
                    (item["id"], item["name"], item["url"], item["kind"], now),
                )


def _book_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["tags"] = json.loads(d.get("tags") or "[]")
    except Exception:
        d["tags"] = []
    book_id = d["id"]
    d["has_cover"] = bool(d.get("cover_path"))
    d["cover_url"] = f"/api/ebooks/{book_id}/cover" if d.get("cover_path") else ""
    d["file_url"] = f"/api/ebooks/{book_id}/file"
    d["download_url"] = f"/api/ebooks/{book_id}/file?download=1"
    d["progress"] = {
        "cfi": d.pop("progress_cfi", None),
        "page": d.pop("progress_page", None),
        "scroll_offset": d.pop("progress_scroll_offset", None),
        "percent": float(d.pop("progress_percent", 0.0) or 0.0),
        "updated_at": d.pop("progress_updated_at", None),
    }
    return d


def list_books(
    q: str = "",
    fmt: str = "",
    source_type: str = "",
    read_status: str = "",
    sort: str = "recent",
    page: int = 1,
    page_size: int = 40,
) -> Dict[str, Any]:
    ensure_schema()
    where: List[str] = []
    params: List[Any] = []
    if q.strip():
        like = f"%{q.strip()}%"
        where.append(
            "(e.title LIKE ? OR e.author LIKE ? OR e.publisher LIKE ? OR e.description LIKE ? OR e.tags LIKE ?)"
        )
        params.extend([like, like, like, like, like])
    if fmt.strip():
        where.append("e.format = ?")
        params.append(fmt.strip().lower())
    if source_type.strip():
        where.append("e.source_type = ?")
        params.append(source_type.strip().lower())
    rs = read_status.strip().lower()
    if rs == "unread":
        where.append(
            "COALESCE(p.percent, 0) <= 0 AND e.last_read_at IS NULL AND p.cfi IS NULL AND p.page IS NULL"
        )
    elif rs == "reading":
        where.append(
            "(COALESCE(p.percent, 0) > 0 OR e.last_read_at IS NOT NULL OR p.cfi IS NOT NULL OR p.page IS NOT NULL) "
            "AND COALESCE(p.percent, 0) < 99"
        )
    elif rs == "finished":
        where.append("COALESCE(p.percent, 0) >= 99")

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    order_sql = (
        "ORDER BY COALESCE(e.last_read_at, e.created_at) DESC, e.created_at DESC"
        if sort == "recent"
        else "ORDER BY e.created_at DESC"
        if sort == "created"
        else "ORDER BY e.title COLLATE NOCASE ASC"
    )
    offset = max(0, (page - 1) * page_size)
    with _DB_LOCK, _connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM ebooks e LEFT JOIN ebook_progress p ON p.book_id = e.id {where_sql}",
            params,
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT e.*,
                   p.cfi AS progress_cfi,
                   p.page AS progress_page,
                   p.scroll_offset AS progress_scroll_offset,
                   p.percent AS progress_percent,
                   p.updated_at AS progress_updated_at
            FROM ebooks e
            LEFT JOIN ebook_progress p ON p.book_id = e.id
            {where_sql}
            {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*params, page_size, offset],
        ).fetchall()

        fmt_counts_rows = conn.execute(
            "SELECT format, COUNT(*) AS cnt FROM ebooks GROUP BY format"
        ).fetchall()
        formats = {r["format"]: r["cnt"] for r in fmt_counts_rows}

    return {
        "items": [_book_row_to_dict(r) for r in rows],
        "total": int(total),
        "page": page,
        "page_size": page_size,
        "formats": formats,
    }


def find_existing_book_index() -> Tuple[Dict[str, str], Dict[str, str]]:
    """返回 (by_source_url, by_title_lower) 映射，供在线搜书标记已入库状态。"""
    ensure_schema()
    by_url: Dict[str, str] = {}
    by_title: Dict[str, str] = {}
    with _DB_LOCK, _connect() as conn:
        rows = conn.execute("SELECT id, title, source_url FROM ebooks").fetchall()
    for r in rows:
        if r["source_url"]:
            by_url[str(r["source_url"])] = str(r["id"])
        if r["title"]:
            by_title[str(r["title"]).strip().lower()] = str(r["id"])
    return by_url, by_title


def get_book(book_id: str) -> Optional[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        row = conn.execute(
            """
            SELECT e.*,
                   p.cfi AS progress_cfi,
                   p.page AS progress_page,
                   p.scroll_offset AS progress_scroll_offset,
                   p.percent AS progress_percent,
                   p.updated_at AS progress_updated_at
            FROM ebooks e
            LEFT JOIN ebook_progress p ON p.book_id = e.id
            WHERE e.id = ?
            """,
            (book_id,),
        ).fetchone()
    return _book_row_to_dict(row) if row else None


def ingest_file(
    src_path: Path,
    *,
    original_filename: str = "",
    source_type: str = "local",
    source_url: str = "",
    title_override: Optional[str] = None,
    author_override: Optional[str] = None,
    cover_bytes_override: Optional[bytes] = None,
    copy_mode: bool = True,
) -> Tuple[Dict[str, Any], bool]:
    """将本地文件校验、去重、解析并归档进书架。返回 (book_dict, created)。"""
    ensure_schema()
    if not src_path.is_file():
        raise ValueError("电子书源文件不存在")
    filename = original_filename or src_path.name
    fmt = detect_format(filename)
    if not fmt:
        raise ValueError(f"不支持的电子书格式: {Path(filename).suffix or '未知'}")
    if not validate_magic_bytes(src_path, fmt):
        raise ValueError(f"文件内容与 {fmt.upper()} 格式不匹配")

    file_hash = sha256_file(src_path)
    with _DB_LOCK, _connect() as conn:
        existing = conn.execute("SELECT id FROM ebooks WHERE file_hash = ?", (file_hash,)).fetchone()
        if existing:
            book = get_book(existing["id"])
            assert book is not None
            return book, False

    meta = parse_ebook_metadata(src_path, fmt, original_filename=filename)
    book_id = uuid.uuid4().hex[:12]
    ext = Path(filename).suffix.lower() or f".{fmt}"
    dest_name = f"{book_id}{ext}"
    dest_path = books_dir() / dest_name
    if copy_mode:
        shutil.copy2(src_path, dest_path)
    else:
        shutil.move(str(src_path), str(dest_path))

    cover_rel = ""
    cover_raw = cover_bytes_override or meta.cover_bytes
    if cover_raw:
        cover_name = f"{book_id}{meta.cover_ext or '.jpg'}"
        cover_file = covers_dir() / cover_name
        cover_file.write_bytes(cover_raw)
        cover_rel = f"covers/{cover_name}"

    title = (title_override or meta.title or Path(filename).stem).strip()[:300]
    author = (author_override or meta.author or "").strip()[:200]
    now = _now_iso()
    file_size = dest_path.stat().st_size

    with _DB_LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO ebooks (
                id, title, author, publisher, description, language, format,
                file_size, file_hash, file_path, cover_path, source_type, source_url,
                tags, created_at, last_read_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, NULL)
            """,
            (
                book_id,
                title,
                author,
                meta.publisher[:200],
                meta.description[:4000],
                meta.language[:32],
                fmt,
                file_size,
                file_hash,
                f"books/{dest_name}",
                cover_rel,
                source_type,
                source_url[:2048],
                now,
            ),
        )
    book = get_book(book_id)
    assert book is not None
    return book, True


def scan_directory(directory: Path, recursive: bool = True) -> Dict[str, Any]:
    if not directory.is_dir():
        raise ValueError("指定目录不存在")
    pattern = "**/*" if recursive else "*"
    added: List[Dict[str, Any]] = []
    skipped = 0
    errors: List[str] = []
    for path in sorted(directory.glob(pattern)):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EBOOK_EXTS:
            continue
        try:
            book, created = ingest_file(path, original_filename=path.name, source_type="local", copy_mode=True)
            if created:
                added.append(book)
            else:
                skipped += 1
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
    return {"added": added, "added_count": len(added), "skipped_count": skipped, "errors": errors[:20]}


def update_book(book_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ensure_schema()
    allowed = {"title", "author", "publisher", "description", "tags", "cover_path"}
    updates: List[str] = []
    params: List[Any] = []
    for k, v in fields.items():
        if k not in allowed or v is None:
            continue
        if k == "tags":
            updates.append("tags = ?")
            params.append(json.dumps([str(t).strip() for t in v if str(t).strip()], ensure_ascii=False))
        else:
            updates.append(f"{k} = ?")
            params.append(str(v).strip())
    if not updates:
        return get_book(book_id)
    params.append(book_id)
    with _DB_LOCK, _connect() as conn:
        cur = conn.execute(f"UPDATE ebooks SET {', '.join(updates)} WHERE id = ?", params)
        if cur.rowcount == 0:
            return None
    return get_book(book_id)


def delete_book(book_id: str) -> bool:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        row = conn.execute("SELECT file_path, cover_path FROM ebooks WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM ebooks WHERE id = ?", (book_id,))
    root = ebooks_root_dir().resolve()
    for rel in (row["file_path"], row["cover_path"]):
        if rel:
            target = (root / rel).resolve()
            if root in target.parents and target.is_file():
                try:
                    target.unlink()
                except OSError:
                    pass
    return True


def resolve_book_file(book_id: str) -> Optional[Tuple[Path, Dict[str, Any]]]:
    book = get_book(book_id)
    if not book:
        return None
    root = ebooks_root_dir().resolve()
    target = (root / book["file_path"]).resolve()
    if root not in target.parents or not target.is_file():
        return None
    return target, book


def resolve_cover_file(book_id: str) -> Optional[Path]:
    book = get_book(book_id)
    if not book or not book.get("cover_path"):
        return None
    root = ebooks_root_dir().resolve()
    target = (root / book["cover_path"]).resolve()
    if root not in target.parents or not target.is_file():
        return None
    return target


def save_progress(
    book_id: str,
    *,
    cfi: Optional[str] = None,
    page: Optional[int] = None,
    scroll_offset: Optional[float] = None,
    percent: float = 0.0,
) -> Optional[Dict[str, Any]]:
    ensure_schema()
    now = _now_iso()
    with _DB_LOCK, _connect() as conn:
        exists = conn.execute("SELECT 1 FROM ebooks WHERE id = ?", (book_id,)).fetchone()
        if not exists:
            return None
        conn.execute(
            """
            INSERT INTO ebook_progress (book_id, cfi, page, scroll_offset, percent, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id) DO UPDATE SET
                cfi = COALESCE(excluded.cfi, ebook_progress.cfi),
                page = COALESCE(excluded.page, ebook_progress.page),
                scroll_offset = COALESCE(excluded.scroll_offset, ebook_progress.scroll_offset),
                percent = excluded.percent,
                updated_at = excluded.updated_at
            """,
            (book_id, cfi, page, scroll_offset, float(percent), now),
        )
        conn.execute("UPDATE ebooks SET last_read_at = ? WHERE id = ?", (now, book_id))
    return get_book(book_id)


def list_bookmarks(book_id: str) -> List[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ebook_bookmarks WHERE book_id = ? ORDER BY created_at DESC",
            (book_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def add_bookmark(
    book_id: str,
    *,
    location: str,
    label: str = "",
    excerpt: str = "",
    note: str = "",
    color: str = "amber",
) -> Optional[Dict[str, Any]]:
    ensure_schema()
    bid = uuid.uuid4().hex[:12]
    now = _now_iso()
    with _DB_LOCK, _connect() as conn:
        exists = conn.execute("SELECT 1 FROM ebooks WHERE id = ?", (book_id,)).fetchone()
        if not exists:
            return None
        conn.execute(
            """
            INSERT INTO ebook_bookmarks (id, book_id, location, label, excerpt, note, color, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (bid, book_id, location, label, excerpt, note, color, now),
        )
        row = conn.execute("SELECT * FROM ebook_bookmarks WHERE id = ?", (bid,)).fetchone()
    return dict(row) if row else None


def delete_bookmark(book_id: str, bookmark_id: str) -> bool:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        cur = conn.execute(
            "DELETE FROM ebook_bookmarks WHERE id = ? AND book_id = ?",
            (bookmark_id, book_id),
        )
        return cur.rowcount > 0


# ---------- 下载任务持久化 ----------

def create_download_task(
    url: str,
    *,
    title: str = "",
    author: str = "",
    cover_url: str = "",
    source_type: str = "url",
) -> Dict[str, Any]:
    ensure_schema()
    tid = uuid.uuid4().hex[:12]
    now = _now_iso()
    with _DB_LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO ebook_download_tasks
            (id, url, title, author, cover_url, source_type, status, downloaded_bytes, total_bytes, error, book_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'queued', 0, 0, '', NULL, ?, ?)
            """,
            (tid, url, title, author, cover_url, source_type, now, now),
        )
        row = conn.execute("SELECT * FROM ebook_download_tasks WHERE id = ?", (tid,)).fetchone()
    return dict(row)


def update_download_task(task_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    ensure_schema()
    if not fields:
        return get_download_task(task_id)
    fields["updated_at"] = _now_iso()
    cols = [f"{k} = ?" for k in fields]
    vals = list(fields.values()) + [task_id]
    with _DB_LOCK, _connect() as conn:
        conn.execute(f"UPDATE ebook_download_tasks SET {', '.join(cols)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM ebook_download_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def get_download_task(task_id: str) -> Optional[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        row = conn.execute("SELECT * FROM ebook_download_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def list_download_tasks(limit: int = 50) -> List[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ebook_download_tasks ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_download_task(task_id: str) -> bool:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        cur = conn.execute("DELETE FROM ebook_download_tasks WHERE id = ?", (task_id,))
        return cur.rowcount > 0


# ---------- OPDS 书源管理 ----------

def list_opds_sources() -> List[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT id, name, url, kind, username, enabled, builtin, created_at FROM ebook_opds_sources ORDER BY builtin DESC, created_at ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_opds_source(source_id: str) -> Optional[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        row = conn.execute("SELECT * FROM ebook_opds_sources WHERE id = ?", (source_id,)).fetchone()
    return dict(row) if row else None


def add_opds_source(name: str, url: str, username: str = "", password: str = "") -> Dict[str, Any]:
    ensure_schema()
    sid = uuid.uuid4().hex[:12]
    now = _now_iso()
    kind = "gutendex" if "gutendex.com" in url.lower() else "opds"
    with _DB_LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO ebook_opds_sources (id, name, url, kind, username, password, enabled, builtin, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?)
            """,
            (sid, name.strip(), url.strip(), kind, username.strip(), password, now),
        )
        row = conn.execute(
            "SELECT id, name, url, kind, username, enabled, builtin, created_at FROM ebook_opds_sources WHERE id = ?",
            (sid,),
        ).fetchone()
    return dict(row)


def delete_opds_source(source_id: str) -> bool:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        cur = conn.execute("DELETE FROM ebook_opds_sources WHERE id = ? AND builtin = 0", (source_id,))
        return cur.rowcount > 0


# ---------- 电子书译文缓存 ----------

def get_cached_translations(
    hashes: List[str],
    source_lang: str,
    target_lang: str,
    engine: str,
) -> Dict[str, str]:
    if not hashes:
        return {}
    ensure_schema()
    unique = list(dict.fromkeys(hashes))
    placeholders = ",".join("?" for _ in unique)
    with _DB_LOCK, _connect() as conn:
        rows = conn.execute(
            f"""
            SELECT text_hash, translated_text
            FROM ebook_translations
            WHERE source_lang = ? AND target_lang = ? AND engine = ?
              AND text_hash IN ({placeholders})
            """,
            [source_lang, target_lang, engine, *unique],
        ).fetchall()
    return {str(r["text_hash"]): str(r["translated_text"]) for r in rows}


def save_cached_translations(
    pairs: List[Tuple[str, str]],
    source_lang: str,
    target_lang: str,
    engine: str,
) -> None:
    if not pairs:
        return
    ensure_schema()
    now = _now_iso()
    with _DB_LOCK, _connect() as conn:
        conn.executemany(
            """
            INSERT OR REPLACE INTO ebook_translations
            (text_hash, source_lang, target_lang, engine, translated_text, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [(h, source_lang, target_lang, engine, txt, now) for h, txt in pairs],
        )


# ---------- 整本双语 EPUB 导出任务 ----------

def _export_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["auto_ingest"] = bool(d.get("auto_ingest", 1))
    try:
        d["glossary"] = json.loads(d.pop("glossary_json", "{}") or "{}")
    except Exception:
        d["glossary"] = {}
    d["download_url"] = f"/api/ebooks/bilingual-exports/{d['id']}/download" if d.get("output_path") else ""
    return d


def create_bilingual_export_job(
    book_id: str,
    title: str,
    *,
    source_lang: str = "auto",
    target_lang: str = "zh",
    engine: str = "auto",
    output_filename: str = "",
    auto_ingest: bool = True,
    glossary: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    ensure_schema()
    job_id = uuid.uuid4().hex
    now = _now_iso()
    clean_glossary = {
        str(k).strip(): str(v).strip()
        for k, v in (glossary or {}).items()
        if str(k).strip() and str(v).strip()
    }
    with _DB_LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO ebook_bilingual_exports
            (id, book_id, title, source_lang, target_lang, engine, auto_ingest, glossary_json, status,
             total_chapters, done_chapters, total_segments, done_segments, progress,
             output_path, output_filename, output_book_id, error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, 0, 0, 0, 0, '', ?, '', '', ?, ?)
            """,
            (
                job_id,
                book_id,
                title,
                source_lang,
                target_lang,
                engine,
                1 if auto_ingest else 0,
                json.dumps(clean_glossary, ensure_ascii=False),
                output_filename,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM ebook_bilingual_exports WHERE id = ?", (job_id,)).fetchone()
    assert row is not None
    return _export_row_to_dict(row)


def update_bilingual_export_job(job_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    if not fields:
        return get_bilingual_export_job(job_id)
    ensure_schema()
    allowed = {
        "status",
        "total_chapters",
        "done_chapters",
        "total_segments",
        "done_segments",
        "progress",
        "output_path",
        "output_filename",
        "output_book_id",
        "error",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_bilingual_export_job(job_id)
    updates["updated_at"] = _now_iso()
    set_sql = ", ".join(f"{k} = ?" for k in updates.keys())
    with _DB_LOCK, _connect() as conn:
        conn.execute(
            f"UPDATE ebook_bilingual_exports SET {set_sql} WHERE id = ?",
            [*updates.values(), job_id],
        )
        row = conn.execute("SELECT * FROM ebook_bilingual_exports WHERE id = ?", (job_id,)).fetchone()
    return _export_row_to_dict(row) if row else None


def get_bilingual_export_job(job_id: str) -> Optional[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        row = conn.execute("SELECT * FROM ebook_bilingual_exports WHERE id = ?", (job_id,)).fetchone()
    return _export_row_to_dict(row) if row else None


def list_bilingual_export_jobs(book_id: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        if book_id:
            rows = conn.execute(
                "SELECT * FROM ebook_bilingual_exports WHERE book_id = ? ORDER BY created_at DESC LIMIT ?",
                (book_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ebook_bilingual_exports ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [_export_row_to_dict(r) for r in rows]


def delete_bilingual_export_job(job_id: str) -> bool:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        row = conn.execute("SELECT output_path FROM ebook_bilingual_exports WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return False
        out_path = str(row["output_path"] or "")
        if out_path:
            try:
                Path(out_path).unlink(missing_ok=True)
            except OSError:
                pass
        conn.execute("DELETE FROM ebook_bilingual_exports WHERE id = ?", (job_id,))
        return True


# ---------- 电子书 AI 文本切片缓存 ----------

def get_ai_chunks(book_id: str) -> List[Dict[str, Any]]:
    ensure_schema()
    with _DB_LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT chunk_index, chapter_title, content FROM ebook_ai_chunks WHERE book_id = ? ORDER BY chunk_index ASC",
            (book_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_ai_chunks(book_id: str, chunks: List[Tuple[str, str]]) -> None:
    if not chunks:
        return
    ensure_schema()
    now = _now_iso()
    with _DB_LOCK, _connect() as conn:
        conn.execute("DELETE FROM ebook_ai_chunks WHERE book_id = ?", (book_id,))
        conn.executemany(
            """
            INSERT INTO ebook_ai_chunks (book_id, chunk_index, chapter_title, content, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [(book_id, idx, ch, txt, now) for idx, (ch, txt) in enumerate(chunks)],
        )
