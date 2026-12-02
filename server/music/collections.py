# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""本地歌单存储（M2-b）。

歌单只是「曲目路径的有序引用」，不复制、不移动成品文件。条目里的 ``path`` 是
M0 索引主键（``MusicManager.library()`` 的 ``track.path``）规范化后的**相对
posix 路径**：Windows 下 ``library()`` 会给出反斜杠，这里统一转正斜杠，服务层
查曲库时也用同一套规范化，避免跨平台对不上。

硬约束：
* 文件在 ``DATA_HOME/.runtime`` 下，``MW_DATA_HOME`` 切换天然隔离；绝不存绝对路径。
* 写入走 ``.tmp`` + ``os.replace`` 原子替换，线程锁包住完整的读-改-写。
* 坏 JSON / schema 漂移 / 单条脏数据一律自愈：读不出来当作空歌单，下一次
  写入即重建，接口不 500。
* 本模块只管持久化，**不查平台、不读曲库**；missing 标记与「换源恢复」在
  ``MusicManager`` 里做，那边才有 ``library()`` 的结果（B2：不发平台请求）。
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import paths
from .types import MusicError

COLLECTIONS_FILE = "music_collections.json"
COLLECTIONS_SCHEMA = "1"
MAX_COLLECTION_NAME = 40
MAX_COLLECTIONS = 60
MAX_TRACKS_PER_COLLECTION = 2000

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[/\\]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _path_key(raw: Any) -> str:
    """把曲目路径规范化成「相对 DATA_HOME 的 posix 路径」。

    绝对路径、盘符路径、UNC、含 ``..`` 上跳、空白串一律返回 ``""``（拒绝），
    调用方据此拒绝越界写入。归一化只做分隔符与 ``.`` 折叠，不做大小写转换。
    """
    value = str(raw or "").strip()
    if not value:
        return ""
    if _WINDOWS_DRIVE.match(value) or value.startswith(("/", "\\")):
        return ""
    parts = [
        part
        for part in value.replace("\\", "/").split("/")
        if part not in ("", ".")
    ]
    if not parts or any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def _clean_name(raw: Any) -> str:
    value = _CONTROL.sub(" ", str(raw or ""))
    value = re.sub(r"\s+", " ", value).strip()
    if not value:
        raise MusicError("歌单名称不能为空")
    if len(value) > MAX_COLLECTION_NAME:
        raise MusicError(
            f"歌单名称最多 {MAX_COLLECTION_NAME} 个字",
            status_code=400,
        )
    return value


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class MusicCollections:
    """``DATA_HOME/.runtime/music_collections.json`` 的 CRUD。

    每次操作都重新读文件，不缓存状态：这样用户在别处改了数据目录、或手工修了
    文件，下一次请求就能看到，不需要重启服务（与 M0 索引同一口径）。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()

    @staticmethod
    def _file() -> Path:
        return paths.RUNTIME_DIR / COLLECTIONS_FILE

    # ------------------------------------------------------------------ 对外

    def all(self) -> list[dict[str, Any]]:
        """返回全部歌单（按创建顺序）；文件不可读时返回空列表，不抛异常。"""
        with self._lock:
            return [dict(item, tracks=list(item["tracks"])) for item in self._load()]

    def create(self, name: str) -> dict[str, Any]:
        cleaned = _clean_name(name)
        return self._mutate(lambda items: self._create(items, cleaned))

    def rename(self, collection_id: str, name: str) -> dict[str, Any]:
        cleaned = _clean_name(name)

        def change(items: list[dict[str, Any]]) -> dict[str, Any]:
            item = self._require(items, collection_id)
            item["name"] = cleaned
            return dict(item, tracks=list(item["tracks"]))

        return self._mutate(change)

    def delete(self, collection_id: str) -> dict[str, Any]:
        def change(items: list[dict[str, Any]]) -> dict[str, Any]:
            item = self._require(items, collection_id)
            items.remove(item)
            return {"status": "ok", "collection_id": collection_id}

        return self._mutate(change)

    def add(self, collection_id: str, paths_value: list[str]) -> dict[str, Any]:
        keys = self._keys(paths_value)

        def change(items: list[dict[str, Any]]) -> dict[str, Any]:
            item = self._require(items, collection_id)
            tracks = item["tracks"]
            for key in keys:
                if key not in tracks and len(tracks) < MAX_TRACKS_PER_COLLECTION:
                    tracks.append(key)
            return dict(item, tracks=list(tracks))

        return self._mutate(change)

    def remove(self, collection_id: str, paths_value: list[str]) -> dict[str, Any]:
        dropped = set(self._keys(paths_value))

        def change(items: list[dict[str, Any]]) -> dict[str, Any]:
            item = self._require(items, collection_id)
            item["tracks"] = [
                key for key in item["tracks"] if key not in dropped
            ]
            return dict(item, tracks=list(item["tracks"]))

        return self._mutate(change)

    def remove_paths(self, paths_value: list[str]) -> int:
        """从所有歌单里移除这些曲目，返回被改动的歌单数。

        删除成品时调用：用户主动删掉的歌不该在歌单里留成一条「文件已丢失」，
        那样只能靠换源恢复，等于把一次确定性删除变成待办。
        """
        dropped = set(self._keys(paths_value))
        if not dropped:
            return 0

        def change(items: list[dict[str, Any]]) -> int:
            changed = 0
            for item in items:
                tracks = item["tracks"]
                kept = [key for key in tracks if key not in dropped]
                if len(kept) != len(tracks):
                    item["tracks"] = kept
                    changed += 1
            return changed

        return self._mutate(change)

    def replace(
        self, collection_id: str, old_path: str, new_path: str
    ) -> dict[str, Any]:
        old_key = _path_key(old_path)
        new_key = _path_key(new_path)
        if not old_key or not new_key:
            raise MusicError("换源恢复的曲目路径无效")

        def change(items: list[dict[str, Any]]) -> dict[str, Any]:
            item = self._require(items, collection_id)
            tracks = item["tracks"]
            if old_key not in tracks:
                raise MusicError("歌单里没有这条曲目", status_code=404)
            rebuilt: list[str] = []
            for key in tracks:
                candidate = new_key if key == old_key else key
                if candidate not in rebuilt:
                    rebuilt.append(candidate)
            item["tracks"] = rebuilt
            return dict(item, tracks=list(rebuilt))

        return self._mutate(change)

    # ------------------------------------------------------------------ 内部

    @staticmethod
    def _keys(paths_value: Any) -> list[str]:
        if not isinstance(paths_value, (list, tuple)):
            return []
        keys: list[str] = []
        for raw in paths_value:
            key = _path_key(raw)
            if key and key not in keys:
                keys.append(key)
        return keys

    @staticmethod
    def _require(
        items: list[dict[str, Any]], collection_id: str
    ) -> dict[str, Any]:
        for item in items:
            if item["collection_id"] == str(collection_id or ""):
                return item
        raise MusicError("歌单不存在或已被删除", status_code=404)

    def _create(
        self, items: list[dict[str, Any]], name: str
    ) -> dict[str, Any]:
        if len(items) >= MAX_COLLECTIONS:
            raise MusicError(f"最多只能建 {MAX_COLLECTIONS} 个歌单")
        item = {
            "collection_id": uuid.uuid4().hex[:12],
            "name": name,
            "tracks": [],
            "created_at": _now(),
        }
        items.append(item)
        return dict(item, tracks=list(item["tracks"]))

    def _mutate(self, change: Callable[[list[dict[str, Any]]], Any]) -> Any:
        """读-改-写全程持锁，避免并发写互相覆盖；失败时文件保持原样。"""
        with self._lock:
            items = self._load()
            result = change(items)
            self._write(items)
            return result

    def _load(self) -> list[dict[str, Any]]:
        try:
            payload = json.loads(self._file().read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return []
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != COLLECTIONS_SCHEMA
        ):
            return []
        raw_items = payload.get("collections")
        if not isinstance(raw_items, list):
            return []
        result: list[dict[str, Any]] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            collection_id = str(raw.get("collection_id") or "").strip()
            if not collection_id:
                continue
            raw_tracks = raw.get("tracks")
            tracks = self._keys(raw_tracks if isinstance(raw_tracks, list) else [])
            result.append(
                {
                    "collection_id": collection_id,
                    "name": str(raw.get("name") or ""),
                    "tracks": tracks[:MAX_TRACKS_PER_COLLECTION],
                    "created_at": str(raw.get("created_at") or ""),
                }
            )
        return result

    def _write(self, items: list[dict[str, Any]]) -> None:
        path = self._file()
        temp = path.with_suffix(".tmp")
        payload = {
            "schema_version": COLLECTIONS_SCHEMA,
            "collections": items,
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temp, path)
        except OSError as exc:
            raise MusicError("歌单保存失败", detail=str(exc), status_code=500) from exc
