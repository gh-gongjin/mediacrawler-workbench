# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐成品本地索引（M0）。

把 ``MusicManager.library()`` 每次请求的「全盘 glob + 逐个读 .json + 逐目录找封面」
换成按叶子目录签名的增量索引。索引只缓存「曲目记录」，分组与排序仍由
``MusicManager`` 唯一一份逻辑完成，因此 ``GET /api/music/library`` 的响应结构不变。

硬约束：
* 库文件放在 ``DATA_HOME/.runtime`` 下，切换 ``MW_DATA_HOME`` 天然隔离；
  库里只存相对路径与数据目录指纹，绝不存绝对路径。
* 任何异常（文件损坏、schema 漂移、磁盘不可读）都返回 ``None`` 让调用方回落
  glob 扫描，``library()`` 永不因索引 500。
* 每次请求按叶子目录签名校对磁盘，新落盘 / 删成品 / 改元数据都当场可见，
  不引入后台任务的滞后与竞态。
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable

import paths

INDEX_DB_NAME = "music_index.sqlite3"
SCHEMA_VERSION = "1"

_DDL = (
    """CREATE TABLE IF NOT EXISTS music_tracks (
        path TEXT PRIMARY KEY,
        dir_key TEXT NOT NULL,
        payload TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_music_tracks_dir ON music_tracks(dir_key)",
    """CREATE TABLE IF NOT EXISTS music_dirs (
        dir_key TEXT PRIMARY KEY,
        sig TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS music_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
)

Record = dict[str, Any]
Builder = Callable[[Path], list[Record]]


class MusicIndex:
    """按歌手目录增量维护曲目记录。

    ``builder`` 由 ``MusicManager`` 注入，输入一个歌手目录，输出与
    ``_iter_meta_records()`` 同构的 record 列表；解析逻辑不在这里重复实现。
    """

    def __init__(self, builder: Builder) -> None:
        self._builder = builder
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------ 对外

    def records(self) -> list[Record] | None:
        """返回全部曲目记录；``None`` 表示索引不可用，调用方须回落 glob。"""
        try:
            with self._lock:
                return self._records()
        except Exception:  # noqa: BLE001 - 索引任何异常都不能冒泡到接口
            return None

    def invalidate_dir(self, directory: Path) -> bool:
        """主动让某个叶子目录的缓存失效，下次 ``records()`` 强制重扫。

        M2-c2 内嵌元数据会原子替换音频文件；目录签名依赖 ``mtime_ns``，在
        Windows 上同一毫秒内「改写后签名仍相同」是真实存在的竞态。这里直接
        删掉该目录的签名与记录，让下次请求无条件重建，不依赖时间戳精度。
        """
        try:
            root = self._music_root().resolve()
            target = Path(directory).resolve()
            if target == root:
                return False
            dir_key = target.relative_to(root).as_posix()
        except (OSError, ValueError):
            return False
        try:
            with self._lock:
                conn = self._connect()
                if conn is None:
                    return False
                try:
                    if not self._ensure(conn, self._home_id()):
                        return False
                    conn.execute(
                        "DELETE FROM music_tracks WHERE dir_key = ?", (dir_key,)
                    )
                    conn.execute(
                        "DELETE FROM music_dirs WHERE dir_key = ?", (dir_key,)
                    )
                    conn.commit()
                    return True
                finally:
                    conn.close()
        except Exception:  # noqa: BLE001 - 失效失败只影响缓存新鲜度，不抛给下载任务
            return False

    # ------------------------------------------------------------------ 路径

    @staticmethod
    def _db_path() -> Path:
        return paths.RUNTIME_DIR / INDEX_DB_NAME

    @staticmethod
    def _music_root() -> Path:
        return paths.DOWNLOADS_DIR / paths.MUSIC_DIR_NAME

    @staticmethod
    def _home_id() -> str:
        # 只存指纹，不把绝对路径写进索引（B5）
        return hashlib.sha256(
            str(paths.DATA_HOME.resolve()).encode("utf-8")
        ).hexdigest()[:16]

    # ------------------------------------------------------------------ 内部

    def _connect(self) -> sqlite3.Connection | None:
        db_path = self._db_path()
        # 第一次连不上（文件被写坏）就删掉坏文件再建一次，本次请求即可重建索引，
        # 不必等下一次 library() 才恢复。
        for attempt in range(2):
            conn: sqlite3.Connection | None = None
            try:
                db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(db_path, timeout=2.0)
                # 非 sqlite 文件在这里就会暴露
                conn.execute("PRAGMA quick_check")
                return conn
            except (sqlite3.DatabaseError, OSError):
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                try:
                    db_path.unlink(missing_ok=True)
                except OSError:
                    return None
        return None

    def _ensure(self, conn: sqlite3.Connection, home_id: str) -> bool:
        try:
            for statement in _DDL:
                conn.execute(statement)
            meta = dict(conn.execute("SELECT key, value FROM music_meta").fetchall())
            if meta.get("schema_version") != SCHEMA_VERSION or meta.get(
                "data_home_id"
            ) != home_id:
                self._reset(conn, home_id)
            conn.commit()
            return True
        except sqlite3.DatabaseError:
            return False

    @staticmethod
    def _reset(conn: sqlite3.Connection, home_id: str) -> None:
        conn.execute("DELETE FROM music_tracks")
        conn.execute("DELETE FROM music_dirs")
        conn.execute("DELETE FROM music_meta")
        conn.executemany(
            "INSERT INTO music_meta(key, value) VALUES(?, ?)",
            [("schema_version", SCHEMA_VERSION), ("data_home_id", home_id)],
        )

    def _records(self) -> list[Record] | None:
        conn = self._connect()
        if conn is None:
            return None
        self._conn = conn
        try:
            if not self._ensure(conn, self._home_id()):
                return None

            root = self._music_root()
            current = self._leaf_dir_signatures(root)
            saved = dict(conn.execute("SELECT dir_key, sig FROM music_dirs").fetchall())

            for stale in set(saved) - set(current):
                conn.execute("DELETE FROM music_tracks WHERE dir_key = ?", (stale,))
                conn.execute("DELETE FROM music_dirs WHERE dir_key = ?", (stale,))

            for dir_key, signature in current.items():
                if saved.get(dir_key) != signature:
                    self._rebuild_dir(root / dir_key, signature)

            conn.commit()
            rows = conn.execute(
                "SELECT payload FROM music_tracks ORDER BY dir_key, path"
            ).fetchall()
            records: list[Record] = []
            for (payload,) in rows:
                record = json.loads(payload)
                if isinstance(record, dict) and (
                    paths.DATA_HOME / str(record.get("track", {}).get("path") or "")
                ).is_file():
                    records.append(record)
            return records
        finally:
            self._conn = None
            conn.close()

    def _rebuild_dir(self, directory: Path, signature: str) -> None:
        conn = self._conn
        if conn is None:  # pragma: no cover - 仅由 _records 内部调用
            raise RuntimeError("索引连接未就绪")
        dir_key = directory.relative_to(self._music_root()).as_posix()
        records = self._builder(directory)
        conn.execute("DELETE FROM music_tracks WHERE dir_key = ?", (dir_key,))
        for record in records:
            conn.execute(
                "INSERT OR REPLACE INTO music_tracks(path, dir_key, payload) VALUES(?, ?, ?)",
                (
                    str(record["track"]["path"]),
                    dir_key,
                    json.dumps(record, ensure_ascii=False),
                ),
            )
        conn.execute(
            "INSERT OR REPLACE INTO music_dirs(dir_key, sig) VALUES(?, ?)",
            (dir_key, signature),
        )

    def _leaf_dir_signatures(self, root: Path) -> dict[str, str]:
        result: dict[str, str] = {}
        if not root.is_dir():
            return result
        try:
            platform_dirs = sorted(
                (entry for entry in root.iterdir() if entry.is_dir()),
                key=lambda entry: entry.name,
            )
        except OSError:
            return result
        for platform_dir in platform_dirs:
            try:
                artist_dirs = sorted(
                    (entry for entry in platform_dir.iterdir() if entry.is_dir()),
                    key=lambda entry: entry.name,
                )
            except OSError:
                continue
            for artist_dir in artist_dirs:
                dir_key = artist_dir.relative_to(root).as_posix()
                result[dir_key] = self._dir_signature(artist_dir)
        return result

    @staticmethod
    def _dir_signature(directory: Path) -> str:
        """目录内容指纹：目录 mtime + 每个条目的 (名字, 体积, mtime_ns)。

        用 ``os.scandir`` 的 DirEntry.stat（Windows 上复用目录枚举缓存），
        只做 stat，不读文件内容；条目增删改与 .json 重写都能被检出。
        """
        try:
            entries: list[tuple[str, int, int]] = []
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    stat = entry.stat(follow_symlinks=False)
                    entries.append(
                        (entry.name, int(stat.st_size), int(stat.st_mtime_ns))
                    )
            entries.sort()
            stat = directory.stat()
            blob = repr((int(stat.st_mtime_ns), entries)).encode(
                "utf-8", "surrogatepass"
            )
            return hashlib.sha256(blob).hexdigest()[:24]
        except OSError:
            return ""
