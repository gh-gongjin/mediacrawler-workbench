# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import asyncio
import base64
import csv
import io
import json
import os
import re
import shutil
import threading
from datetime import datetime
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from paths import DATA_DIR
from media_platform.bilibili.help import bvid_to_aid
from ..services import backup_archive, content_favorites, cover_cache, crawler_manager, run_history, thumbnails, video_cover

router = APIRouter(prefix="/data", tags=["data"])

SUPPORTED_EXTENSIONS = {".json", ".jsonl", ".csv", ".xlsx", ".xls"}
RECORD_FILE_HINTS = ("content", "comment", "note", "post", "video", "article")
PLATFORMS = ("dy", "tt", "ks", "bili", "xhs", "wb", "tieba", "zhihu", "yt", "rdt", "bsy", "dvt", "mst", "feed", "web", "ig", "x", "tk", "fb")

VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MEDIA_MIME_TYPES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ape": "audio/x-ape",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

# Crawler stores use full platform names as folder names on some platforms.
PLATFORM_ALIASES = {
    "xhs": "xhs",
    "xiaohongshu": "xhs",
    "dy": "dy",
    "douyin": "dy",
    "tt": "tt",
    "toutiao": "tt",
    "ks": "ks",
    "kuaishou": "ks",
    "bili": "bili",
    "bilibili": "bili",
    "wb": "wb",
    "weibo": "wb",
    "tieba": "tieba",
    "zhihu": "zhihu",
    "yt": "yt",
    "youtube": "yt",
    "reddit": "rdt",
    "bsy": "bsy",
    "bluesky": "bsy",
    "dvt": "dvt",
    "dev.to": "dvt",
    "devto": "dvt",
    "mst": "mst",
    "mastodon": "mst",
    "feed": "feed",
    "rss": "feed",
    "web": "web",
    "ig": "ig",
    "instagram": "ig",
    "x": "x",
    "twitter": "x",
    "tk": "tk",
    "tiktok": "tk",
    "fb": "fb",
    "facebook": "fb",
}

NOTE_ID_KEYS = ("note_id", "post_id", "aweme_id", "video_id", "bvid", "photo_id", "article_id", "content_id", "item_id", "id")
NOTE_TITLE_KEYS = ("title", "desc", "body_text", "content_text", "content", "caption", "text", "abstract")
NOTE_DESC_KEYS = ("body_text", "content_text", "desc", "description", "content", "content_excerpt", "text")
NOTE_AUTHOR_KEYS = ("nickname", "author_name", "user_name", "username", "author", "user_nickname", "creator_nickname")
NOTE_LIKE_KEYS = ("liked_count", "like_count", "digg_count", "voteup_count", "likes", "attitudes_count", "praise_count", "like_cnt")
NOTE_COLLECT_KEYS = ("collected_count", "collect_count", "favorite_count", "fav_count", "collect_cnt", "bookmark_count", "mark_count", "collected")
NOTE_COMMENT_KEYS = ("comment_count", "comments_count", "reply_count", "video_comment", "comment_cnt", "comments")
NOTE_SHARE_KEYS = ("share_count", "share_cnt", "repost_count", "forward_count", "shares", "shared_count")
NOTE_URL_KEYS = ("note_url", "post_url", "aweme_url", "share_url", "content_url", "article_url", "url", "video_url")
NOTE_KEYWORD_KEYS = ("source_keyword", "keyword", "search_keyword")
NOTE_TIME_KEYS = ("time", "create_time", "publish_time", "created_time", "created_at", "pub_time", "last_update_time")
NOTE_MEDIA_KEYS = ("image_list", "img_urls", "images", "pictures", "note_download_url", "cover_url")
NOTE_TAG_KEYS = ("tag_list", "tags", "topics")
# 图集作品一批最多 18 张图，别按普通封面那样只留几张
NOTE_MEDIA_LIMIT = 18

COMMENT_ID_KEYS = ("comment_id", "id")
COMMENT_CONTENT_KEYS = ("content", "text", "comment", "desc", "body")
COMMENT_AUTHOR_KEYS = ("nickname", "author_name", "user_name", "username", "author", "user_nickname")
COMMENT_LIKE_KEYS = ("like_count", "liked_count", "digg_count", "voteup_count", "likes", "praise_count", "comment_like_count", "score")
COMMENT_NOTE_KEYS = ("note_id", "post_id", "aweme_id", "video_id", "bvid", "photo_id", "article_id", "content_id", "item_id")
COMMENT_PARENT_KEYS = ("parent_comment_id", "parent_id", "reply_comment_id")
COMMENT_SUB_COUNT_KEYS = ("sub_comment_count", "reply_count", "child_comment_count")
COMMENT_TIME_KEYS = ("create_time", "time", "created_time", "created_at", "publish_time")

# Parsed-record cache: path -> (mtime_ns, size, kind, platform, records)
_RECORD_CACHE: dict[str, tuple[int, int, str, str, list[dict]]] = {}

# 归一化结果按文件缓存：追更只写几个文件时，其余文件的条目直接复用，
# 不必每次把全库重新归一化一遍。值为 (mtime_ns, size, kind, items)。
_ITEM_CACHE: dict[str, tuple[int, int, str, list[dict]]] = {}
_ITEM_LOCK = threading.Lock()

# Normalized collections keyed by a cheap signature of the record files. The
# signature covers every record file's mtime/size plus crawler_runs.json, so
# any crawl, delete or manual file edit re-derives the cache automatically.
_COLLECT_CACHE: dict[str, Any] = {"key": None, "collected": None, "counts": None, "sorted": {}}
_COLLECT_LOCK = threading.Lock()
_GROUP_CACHE: dict[str, Any] = {"key": None, "groups": []}
_GROUP_LOCK = threading.Lock()
# Record counts per file: path -> (mtime_ns, size, record_count)
_FILE_INFO_CACHE: dict[str, tuple[int, int, Optional[int]]] = {}
# 文件清单按数据签名缓存：summary / files / stats 在同一签名周期内只遍历一次。
_SCAN_FILES_CACHE: dict[str, Any] = {"key": None, "files": []}
_SCAN_FILES_LOCK = threading.Lock()
# Media index keyed by a file-level signature of every content directory.
# ``dirs`` keeps each directory's contribution so a rebuild only re-reads the
# directories whose media files changed: writing a .srt/.txt/.m4a leaves the
# signature untouched, and replacing a video/cover only rebuilds that directory.
_MEDIA_INDEX_CACHE: dict[str, Any] = {"key": None, "index": {}, "dirs": {}}
_MEDIA_INDEX_LOCK = threading.Lock()


def _invalidate_caches() -> None:
    _RECORD_CACHE.clear()
    with _ITEM_LOCK:
        _ITEM_CACHE.clear()
    with _COLLECT_LOCK:
        _COLLECT_CACHE["key"] = None
    with _GROUP_LOCK:
        _GROUP_CACHE["key"] = None
    _FILE_INFO_CACHE.clear()
    with _SCAN_FILES_LOCK:
        _SCAN_FILES_CACHE["key"] = None
    with _MEDIA_INDEX_LOCK:
        _MEDIA_INDEX_CACHE["key"] = None
        # 显式失效时连目录缓存一起清掉，避免删掉文件后仍拿到旧条目
        _MEDIA_INDEX_CACHE["dirs"].clear()


def _first(record: dict, keys: tuple[str, ...], default: Any = "") -> Any:
    for key in keys:
        value = record.get(key)
        if value is not None and value != "":
            return value
    return default


def _to_int(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    if not isinstance(value, str):
        return 0
    text = value.strip().replace(",", "").replace("+", "")
    if not text:
        return 0
    multiplier = 1
    if text.endswith("万") or text.lower().endswith("w"):
        multiplier = 10000
        text = text[:-1]
    elif text.endswith("亿"):
        multiplier = 100000000
        text = text[:-1]
    try:
        return int(float(text) * multiplier)
    except (TypeError, ValueError):
        return 0


def _to_timestamp(value: Any) -> Any:
    """Return epoch milliseconds when parseable, otherwise the original value."""
    if isinstance(value, bool) or value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return int(number if number > 1_000_000_000_000 else number * 1000)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return _to_timestamp(int(text))
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
            try:
                return int(datetime.strptime(text, fmt).timestamp() * 1000)
            except ValueError:
                continue
        try:
            return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            return text
    return None


def _to_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return [str(item) for item in parsed if item]
            except json.JSONDecodeError:
                pass
        return [part.strip() for part in text.split(",") if part.strip()]
    return []


def _platform_from_path(relative_path: str) -> str:
    parts = Path(relative_path).parts
    for part in parts:
        platform = PLATFORM_ALIASES.get(part.lower())
        if platform:
            return platform
    return "unknown"


def _media_url(relative_path: str, download: bool = False) -> str:
    encoded = quote(relative_path.replace("\\", "/"), safe="/")
    return f"/api/data/media/{encoded}" + ("?download=1" if download else "")


BINARY_DIR_NAMES = {"media", "downloads"}


def _walk_data():
    """Walk DATA_DIR skipping folders that only hold downloaded binaries."""
    for root, dirs, filenames in os.walk(DATA_DIR):
        dirs[:] = [name for name in dirs if name.lower() not in BINARY_DIR_NAMES]
        yield root, filenames


def _data_signature() -> tuple:
    """Cheap fingerprint of everything that feeds the normalized collection."""
    entries: list[tuple[str, int, int]] = []
    if DATA_DIR.exists():
        for root, filenames in _walk_data():
            for filename in filenames:
                file_path = Path(root) / filename
                if not _is_record_file(file_path):
                    continue
                try:
                    stat = file_path.stat()
                except OSError:
                    continue
                entries.append((str(file_path), stat.st_mtime_ns, stat.st_size))
    entries.sort()
    try:
        runs_stat = run_history.RUNS_PATH.stat()
        runs_signature: Any = (runs_stat.st_mtime_ns, runs_stat.st_size)
    except OSError:
        runs_signature = None
    return (str(DATA_DIR), tuple(entries), runs_signature)


_DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _iter_media_content_dirs(media_root: Path) -> list[Path]:
    """Yield content directories under media_root, supporting both
    `media/<content_id>` and date-archived `media/<YYYY-MM-DD>/<content_id>`."""
    result: list[Path] = []
    try:
        children = [item for item in media_root.iterdir() if item.is_dir()]
    except OSError:
        return result
    for child in children:
        if _DATE_DIR_RE.match(child.name):
            try:
                sub_dirs = [sub for sub in child.iterdir() if sub.is_dir()]
            except OSError:
                sub_dirs = []
            if sub_dirs:
                result.extend(sub_dirs)
                continue
        result.append(child)
    return result


def _media_scan() -> tuple[tuple, dict[str, tuple[tuple, str, list, list]]]:
    """媒体文件指纹 + 每个内容目录的签名与待建条目文件。

    签名落在文件级（视频 / 封面 / 图片的 ``name + mtime + size``），不是目录
    mtime：Windows/NTFS 上刚写入文件的目录 mtime 可能延迟甚至不变，只看目录
    mtime 会把新增的封面 / 视频判成「没动」。写字幕 / 文字 / 音频不改变签名，
    素材库缓存因此可以原样命中；新增或替换媒体文件只重建那一个目录。

    全程用 ``os.scandir`` 的 ``DirEntry.stat()``：Windows 下目录项的元数据在
    scandir 时就一并取回了。1610 个内容目录 / 3869 个媒体文件实测 ~43ms，
    早先对上千个目录逐个 ``Path.stat()`` 要白付 ~280ms。
    """
    parts: list[tuple] = []
    scanned: dict[str, tuple[tuple, str, list, list]] = {}

    def scan_content_dir(entry: os.DirEntry, platform: str) -> None:
        # 只记文件名与大小，Path 对象留给真正重建的目录去构造
        videos: list[tuple[str, int]] = []
        images: list[tuple[str, int]] = []
        file_sigs: list[tuple[str, int, int]] = []
        try:
            with os.scandir(entry.path) as it:
                items = list(it)
        except OSError:
            items = []
        for item in items:
            suffix = os.path.splitext(item.name)[1].lower()
            if suffix not in VIDEO_EXTENSIONS and suffix not in IMAGE_EXTENSIONS:
                continue
            try:
                if not item.is_file():
                    continue
                stat_result = item.stat()
            except OSError:
                continue
            file_sigs.append((item.name, stat_result.st_mtime_ns, stat_result.st_size))
            pair = (item.name, stat_result.st_size)
            (videos if suffix in VIDEO_EXTENSIONS else images).append(pair)
        file_sigs.sort()
        signature = tuple(file_sigs)
        parts.append((entry.path, signature))
        scanned[entry.path] = (signature, platform, videos, images)

    try:
        with os.scandir(DATA_DIR) as it:
            platform_dirs = [item for item in it if item.is_dir()]
    except OSError:
        return (), {}
    for platform_dir in platform_dirs:
        platform = PLATFORM_ALIASES.get(platform_dir.name.lower(), platform_dir.name.lower())
        media_root = Path(platform_dir.path) / "media"
        try:
            with os.scandir(media_root) as it:
                children = list(it)
        except OSError:
            continue
        # media_root 自身作为布局标记：新建空目录也让签名变化
        parts.append((str(media_root), ()))
        for child in children:
            if not child.is_dir():
                continue
            if _DATE_DIR_RE.match(child.name):
                try:
                    with os.scandir(child.path) as it:
                        sub_dirs = [item for item in it if item.is_dir()]
                except OSError:
                    sub_dirs = []
                if sub_dirs:
                    for sub_dir in sub_dirs:
                        scan_content_dir(sub_dir, platform)
                    continue
            scan_content_dir(child, platform)
    return (str(DATA_DIR), tuple(sorted(parts))), scanned


def _media_signature() -> tuple:
    """Fingerprint of media files (name/mtime/size of videos and covers)."""
    return _media_scan()[0]


def _media_entry(
    content_dir: Path,
    videos: list[tuple[str, int]],
    images: list[tuple[str, int]],
) -> Optional[dict]:
    """一个内容目录在索引里的那一份条目；没有媒体文件时返回 None。"""
    priorities = {"video": 0, "video-durl": 1}
    videos = sorted(
        videos,
        key=lambda item: (priorities.get(Path(item[0]).stem.lower(), 2), item[0].lower()),
    )
    images = sorted(images, key=lambda item: item[0].lower())

    # 图集作品只有图片没有视频，这些图就是它的全部媒体
    cover = next((item for item in images if Path(item[0]).stem.lower() == "cover"), None)
    pictures = [item for item in images if Path(item[0]).stem.lower() != "cover"]
    if cover is None and pictures and videos:
        cover = pictures.pop(0)

    def rel(name: str) -> str:
        return (content_dir / name).relative_to(DATA_DIR).as_posix()

    entry: dict = {}
    if videos:
        video, size = videos[0]
        video_path = rel(video)
        entry["video"] = {
            "path": video_path,
            "url": _media_url(video_path),
            "download_url": _media_url(video_path, download=True),
            "size": size,
            "mime": MEDIA_MIME_TYPES.get(Path(video).suffix.lower(), "application/octet-stream"),
        }
    if cover is not None:
        cover_path = rel(cover[0])
        # 重采封面会原地覆盖同名文件，列表靠这个版本号换掉浏览器缓存
        try:
            cover_version = (content_dir / cover[0]).stat().st_mtime_ns
        except OSError:
            cover_version = 0
        entry["cover"] = {
            "path": cover_path,
            "url": _media_url(cover_path),
            "version": cover_version,
        }
    if pictures:
        entry["images"] = [
            {
                "path": rel(name),
                "url": _media_url(rel(name)),
                "size": size,
                "mime": MEDIA_MIME_TYPES.get(Path(name).suffix.lower(), "application/octet-stream"),
            }
            for name, size in pictures
        ]
    return entry or None


def _local_media_index() -> dict[tuple[str, str], dict]:
    """Map platform + content id to locally downloaded video and cover files.

    索引按内容目录的文件签名增量维护：写字幕 / 文字 / 音频不触发任何重建，
    新增或替换视频、封面只重建那一个目录。重建期间持锁单飞，避免刷新时
    几个接口同时各扫一遍。
    """
    signature, scanned = _media_scan()
    if _MEDIA_INDEX_CACHE["key"] == signature:
        return _MEDIA_INDEX_CACHE["index"]
    with _MEDIA_INDEX_LOCK:
        if _MEDIA_INDEX_CACHE["key"] == signature:
            return _MEDIA_INDEX_CACHE["index"]
        previous: dict[str, tuple[tuple, str, Optional[dict]]] = _MEDIA_INDEX_CACHE["dirs"]
        dirs: dict[str, tuple[tuple, str, Optional[dict]]] = {}
        index: dict[tuple[str, str], dict] = {}
        for path, (dir_signature, platform, videos, images) in scanned.items():
            cached = previous.get(path)
            if cached is not None and cached[0] == dir_signature:
                dirs[path] = cached
            else:
                dirs[path] = (dir_signature, platform, _media_entry(Path(path), videos, images))
            entry = dirs[path][2]
            if entry:
                content_id = Path(path).name
                index[(platform, content_id)] = entry
                if platform == "bili":
                    aid = bvid_to_aid(content_id)
                    if aid:
                        index[(platform, aid)] = entry
        _MEDIA_INDEX_CACHE.update(key=signature, index=index, dirs=dirs)
        return index


def _local_media_entries(platform: str, note_ids: list[str]) -> dict[tuple[str, str], dict]:
    """只扫指定作品的媒体目录，避免为一个创作者遍历全部 1800 个目录。

    目录布局与 ``_local_media_index`` 一致：``data/<platform>/media/<note_id>``，
    也兼容日期归档 ``data/<platform>/media/<YYYY-MM-DD>/<note_id>``。找不到的
    作品再去日期目录里补查，正常直铺场景不会触发。
    """
    ids = {str(note_id) for note_id in note_ids if str(note_id)}
    if not ids:
        return {}
    root = DATA_DIR / platform / "media"
    result: dict[tuple[str, str], dict] = {}

    def scan_one(content_dir: Path, note_id: str) -> None:
        videos: list[tuple[str, int]] = []
        images: list[tuple[str, int]] = []
        try:
            with os.scandir(content_dir) as it:
                items = list(it)
        except OSError:
            return
        for item in items:
            suffix = os.path.splitext(item.name)[1].lower()
            if suffix not in VIDEO_EXTENSIONS and suffix not in IMAGE_EXTENSIONS:
                continue
            try:
                if not item.is_file():
                    continue
                size = item.stat().st_size
            except OSError:
                continue
            (videos if suffix in VIDEO_EXTENSIONS else images).append((item.name, size))
        entry = _media_entry(content_dir, videos, images)
        if entry:
            result[(platform, note_id)] = entry

    for note_id in ids:
        content_dir = root / note_id
        if content_dir.is_dir():
            scan_one(content_dir, note_id)

    missed = [note_id for note_id in ids if (platform, note_id) not in result]
    if not missed:
        return result
    try:
        with os.scandir(root) as it:
            date_dirs = [
                Path(item.path)
                for item in it
                if item.is_dir() and _DATE_DIR_RE.match(item.name)
            ]
    except OSError:
        date_dirs = []
    for date_dir in date_dirs:
        for note_id in missed:
            content_dir = date_dir / note_id
            if content_dir.is_dir():
                scan_one(content_dir, note_id)
    return result


def _not_modified(request: Request, etag: str, mtime: float) -> bool:
    """If-None-Match / If-Modified-Since 命中时走 304，不再传整份文件。"""
    if_none_match = request.headers.get("if-none-match", "").strip()
    if if_none_match:
        tokens = [token.strip().removeprefix("W/") for token in if_none_match.split(",")]
        return etag in tokens or "*" in tokens
    if_modified_since = request.headers.get("if-modified-since", "").strip()
    if not if_modified_since:
        return False
    try:
        return int(mtime) <= int(parsedate_to_datetime(if_modified_since).timestamp())
    except (TypeError, ValueError, OverflowError):
        return False


def _iter_media(path: Path, start: int, end: int):
    with open(path, "rb") as handle:
        handle.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = handle.read(min(64 * 1024, remaining))
            if not chunk:
                break
            yield chunk
            remaining -= len(chunk)


def _parse_range(header: str, size: int) -> tuple[int, int]:
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if match is None:
        raise ValueError("unsupported range")
    start_text, end_text = match.groups()
    if start_text == "" and end_text == "":
        raise ValueError("empty range")

    if start_text == "":
        length = int(end_text)
        if length <= 0:
            raise ValueError("invalid suffix range")
        start = max(size - length, 0)
        end = size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1

    if size <= 0 or start >= size or start > end:
        raise ValueError("range outside file")
    return start, min(end, size - 1)


def _kind_from_name(filename: str) -> str:
    lowered = filename.lower()
    return "comment" if "comment" in lowered else "note"


def _is_record_file(file_path: Path) -> bool:
    if file_path.suffix.lower() not in {".json", ".jsonl", ".csv"}:
        return False
    return any(hint in file_path.name.lower() for hint in RECORD_FILE_HINTS)


def _read_records(file_path: Path) -> list[dict]:
    suffix = file_path.suffix.lower()
    records: list[dict] = []
    if suffix == ".jsonl":
        with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    records.append(item)
    elif suffix == ".json":
        with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
            data = json.load(handle)
        if isinstance(data, list):
            records = [item for item in data if isinstance(item, dict)]
        elif isinstance(data, dict):
            records = [data]
    elif suffix == ".csv":
        with open(file_path, "r", encoding="utf-8", errors="ignore", newline="") as handle:
            records = [dict(row) for row in csv.DictReader(handle)]
    return records


def _cached_records(file_path: Path) -> tuple[str, str, list[dict]]:
    key = str(file_path)
    stat = file_path.stat()
    cached = _RECORD_CACHE.get(key)
    if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return cached[2], cached[3], cached[4]

    relative_path = str(file_path.relative_to(DATA_DIR))
    platform = _platform_from_path(relative_path)
    kind = _kind_from_name(file_path.name)
    records = _read_records(file_path)
    if len(_RECORD_CACHE) > 128:
        _RECORD_CACHE.clear()
    _RECORD_CACHE[key] = (stat.st_mtime_ns, stat.st_size, kind, platform, records)
    return kind, platform, records


def _cached_items(file_path: Path) -> tuple[str, list[dict]]:
    """单个记录文件归一化后的条目；文件没变时直接复用，追更只重算写过的文件。"""
    key = str(file_path)
    stat = file_path.stat()
    cached = _ITEM_CACHE.get(key)
    if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return cached[2], cached[3]

    with _ITEM_LOCK:
        cached = _ITEM_CACHE.get(key)
        if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
            return cached[2], cached[3]
        kind, platform, records = _cached_records(file_path)
        relative_path = str(file_path.relative_to(DATA_DIR))
        normalize = _normalize_comment if kind == "comment" else _normalize_note
        items = [normalize(record, platform, relative_path) for record in records]
        if len(_ITEM_CACHE) > 128:
            _ITEM_CACHE.clear()
        _ITEM_CACHE[key] = (stat.st_mtime_ns, stat.st_size, kind, items)
        return kind, items


def _normalize_note(record: dict, platform: str, source_file: str) -> dict:
    raw_title = _first(record, NOTE_TITLE_KEYS)
    raw_desc = _first(record, NOTE_DESC_KEYS)
    title = str(raw_title or raw_desc or "").strip()
    desc = str(raw_desc or "").strip()
    media = [url for url in _to_list(_first(record, NOTE_MEDIA_KEYS)) if url.startswith("http")][:NOTE_MEDIA_LIMIT]
    note_id = str(_first(record, NOTE_ID_KEYS)).strip()

    raw_author = _first(record, NOTE_AUTHOR_KEYS)
    if isinstance(raw_author, dict):
        raw_author = _first(raw_author, ("nickname", "name", "user_name", "username", "title"))
    if not raw_author:
        for nested_u_key in ("user", "user_info", "author_info", "owner"):
            nested_u = record.get(nested_u_key)
            if isinstance(nested_u, dict):
                cand = _first(nested_u, ("nickname", "name", "user_name", "username"))
                if cand:
                    raw_author = cand
                    break

    def _stat_int(keys: tuple[str, ...]) -> int:
        val = _to_int(_first(record, keys))
        if val > 0:
            return val
        for nested_s_key in ("statistics", "interact_info", "stat", "cnt_info"):
            nested_s = record.get(nested_s_key)
            if isinstance(nested_s, dict):
                sub_val = _to_int(_first(nested_s, keys))
                if sub_val > 0:
                    return sub_val
        return 0

    return {
        "id": note_id or f"{platform}-{abs(hash(json.dumps(record, sort_keys=True, default=str))) % 10**12}",
        "platform": platform,
        "title": title,
        "desc": desc,
        "author": str(raw_author or ""),
        "likes": _stat_int(NOTE_LIKE_KEYS),
        "collected": _stat_int(NOTE_COLLECT_KEYS),
        "comments": _stat_int(NOTE_COMMENT_KEYS),
        "shares": _stat_int(NOTE_SHARE_KEYS),
        "keyword": str(_first(record, NOTE_KEYWORD_KEYS)),
        "url": str(_first(record, NOTE_URL_KEYS)),
        "published_at": _to_timestamp(_first(record, NOTE_TIME_KEYS)),
        "media": media,
        "tags": _to_list(_first(record, NOTE_TAG_KEYS))[:12],
        "source_file": source_file,
        "raw": record,
    }


def _normalize_comment(record: dict, platform: str, source_file: str) -> dict:
    comment_id = str(_first(record, COMMENT_ID_KEYS)).strip()
    final_id = comment_id or f"{platform}-{abs(hash(json.dumps(record, sort_keys=True, default=str))) % 10**12}"
    raw_parent = str(_first(record, COMMENT_PARENT_KEYS)).strip()
    parent_id = "" if (not raw_parent or raw_parent in ("0", "None", "null", final_id)) else raw_parent
    reply_to = str(
        record.get("reply_to_nickname")
        or record.get("reply_to_user_name")
        or record.get("target_user_name")
        or record.get("reply_to_user")
        or ""
    ).strip()
    if not reply_to and isinstance(record.get("target_comment"), dict):
        tc = record["target_comment"]
        reply_to = str(
            tc.get("nickname")
            or tc.get("user_name")
            or (tc.get("user") or {}).get("nickname")
            or ""
        ).strip()
    ip_location = str(
        record.get("ip_location")
        or record.get("ip_label")
        or record.get("location")
        or ""
    ).strip()
    avatar = str(
        record.get("avatar")
        or record.get("user_avatar")
        or record.get("avatar_url")
        or ""
    ).strip()
    return {
        "id": final_id,
        "platform": platform,
        "content": str(_first(record, COMMENT_CONTENT_KEYS)).strip(),
        "author": str(_first(record, COMMENT_AUTHOR_KEYS)),
        "likes": _to_int(_first(record, COMMENT_LIKE_KEYS)),
        "note_id": str(_first(record, COMMENT_NOTE_KEYS)),
        "parent_id": parent_id,
        "reply_to": reply_to,
        "ip_location": ip_location,
        "avatar": avatar,
        "sub_count": _to_int(_first(record, COMMENT_SUB_COUNT_KEYS)),
        "published_at": _to_timestamp(_first(record, COMMENT_TIME_KEYS)),
        "source_file": source_file,
        "raw": record,
    }


def _collect_records(signature: Optional[tuple] = None) -> dict[str, dict[str, dict]]:
    """Collect de-duplicated notes/comments keyed by platform + id."""
    key = signature if signature is not None else _data_signature()
    with _COLLECT_LOCK:
        if _COLLECT_CACHE["key"] == key and _COLLECT_CACHE["collected"] is not None:
            return _COLLECT_CACHE["collected"]

        collected = _collect_records_uncached()
        counts: dict[str, dict[str, int]] = {"note": {}, "comment": {}}
        for kind, items in collected.items():
            for item in items.values():
                platform = item["platform"]
                bucket = counts.setdefault(kind, {})
                bucket[platform] = bucket.get(platform, 0) + 1
        _COLLECT_CACHE["key"] = key
        _COLLECT_CACHE["collected"] = collected
        _COLLECT_CACHE["counts"] = counts
        _COLLECT_CACHE["sorted"] = {}
        return collected


_ORIGINAL_COLLECT_RECORDS = _collect_records


def _collect_records_uncached() -> dict[str, dict[str, dict]]:
    collected: dict[str, dict[str, dict]] = {"note": {}, "comment": {}}
    if not DATA_DIR.exists():
        return collected

    for root, filenames in _walk_data():
        for filename in filenames:
            file_path = Path(root) / filename
            if not _is_record_file(file_path):
                continue
            try:
                kind, items = _cached_items(file_path)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            bucket = collected.setdefault(kind, {})
            for item in items:
                key = f"{item['platform']}:{item['id']}"
                existing = bucket.get(key)
                # 浅拷贝：下游 _collect_groups 会往条目上写 run_id，不能写回缓存模板
                if existing is None:
                    bucket[key] = dict(item)
                    continue
                # Keep the freshest copy when the same record was crawled twice.
                incoming_ts = _to_int((item.get("raw") or {}).get("last_modify_ts", 0))
                existing_ts = _to_int((existing.get("raw") or {}).get("last_modify_ts", 0))
                if incoming_ts >= existing_ts:
                    bucket[key] = dict(item)
    return collected


_DELETE_LOCK = threading.Lock()


def _normalize_delete_target(platform: str, record_id: str) -> tuple[str, str]:
    normalized = PLATFORM_ALIASES.get(platform.strip().lower(), platform.strip().lower())
    record_id = record_id.strip()
    if (
        not record_id
        or len(record_id) > 256
        or record_id in {".", ".."}
        or any(char in record_id for char in ("/", "\\", "\x00"))
    ):
        raise HTTPException(status_code=400, detail="非法的记录 ID")
    if normalized not in PLATFORMS:
        # 兼容历史脏数据（如 data/feed/ 等目录下 platform='unknown' 的记录）：仅当真实命中记录时放行清理
        is_dirty_unknown = normalized == "unknown" and (
            (DATA_DIR / normalized).is_dir() or bool(_scan_delete_targets(normalized, record_id))
        )
        if not is_dirty_unknown:
            raise HTTPException(status_code=400, detail="不支持的平台")
    return normalized, record_id


def _ensure_delete_allowed() -> None:
    status = crawler_manager.get_status().get("status")
    if status in {"running", "stopping"}:
        raise HTTPException(status_code=409, detail="整理进行中，暂不能删除数据，请先停止整理")


def _record_matches(record: dict, kind: str, platform: str, record_id: str) -> bool:
    if kind == "comment":
        return str(_first(record, COMMENT_NOTE_KEYS)).strip() == record_id
    return _normalize_note(record, platform, "")["id"] == record_id


def _comment_identity(record: dict, platform: str) -> str:
    comment_id = str(_first(record, COMMENT_ID_KEYS)).strip()
    if comment_id:
        return comment_id
    return f"{platform}-{abs(hash(json.dumps(record, sort_keys=True, default=str))) % 10**12}"


def _scan_delete_targets(platform: str, record_id: str) -> list[dict]:
    """Record files that hold the target note or any of its comments."""
    targets: list[dict] = []
    if not DATA_DIR.exists():
        return targets

    for root, _dirs, filenames in os.walk(DATA_DIR):
        for filename in filenames:
            file_path = Path(root) / filename
            if not _is_record_file(file_path):
                continue
            try:
                kind, file_platform, records = _cached_records(file_path)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            if file_platform != platform:
                continue

            note_hits = 0
            comment_hits = 0
            comment_ids: set[str] = set()
            for record in records:
                if not _record_matches(record, kind, platform, record_id):
                    continue
                if kind == "comment":
                    comment_hits += 1
                    comment_ids.add(_comment_identity(record, platform))
                else:
                    note_hits += 1
            if note_hits or comment_hits:
                targets.append(
                    {
                        "path": file_path,
                        "kind": kind,
                        "note_hits": note_hits,
                        "comment_hits": comment_hits,
                        "comment_ids": comment_ids,
                    }
                )
    return targets


def _media_target_dirs(platform: str, record_id: str) -> list[Path]:
    directories: list[Path] = []
    if not DATA_DIR.exists():
        return directories

    for platform_dir in DATA_DIR.iterdir():
        if not platform_dir.is_dir():
            continue
        alias = PLATFORM_ALIASES.get(platform_dir.name.lower(), platform_dir.name.lower())
        if alias != platform:
            continue
        media_root = platform_dir / "media"
        if not media_root.is_dir():
            continue
        candidate = media_root / record_id
        if not candidate.is_dir():
            continue
        try:
            candidate.resolve().relative_to(DATA_DIR.resolve())
        except (OSError, ValueError):
            continue
        directories.append(candidate)
    return directories


def _delete_plan(platform: str, record_id: str) -> dict:
    targets = _scan_delete_targets(platform, record_id)
    note_copies = sum(target["note_hits"] for target in targets)
    comment_copies = sum(target["comment_hits"] for target in targets)
    comment_ids: set[str] = set()
    for target in targets:
        comment_ids.update(target["comment_ids"])

    media_dirs = _media_target_dirs(platform, record_id)
    media_files = 0
    media_bytes = 0
    for directory in media_dirs:
        for item in directory.rglob("*"):
            if not item.is_file():
                continue
            media_files += 1
            try:
                media_bytes += item.stat().st_size
            except OSError:
                pass

    preview = {
        "platform": platform,
        "id": record_id,
        "notes": 1 if note_copies else 0,
        "note_copies": note_copies,
        "comments": len(comment_ids),
        "comment_copies": comment_copies,
        "media_files": media_files,
        "media_bytes": media_bytes,
        "media_dirs": len(media_dirs),
        "record_files": len(targets),
    }
    return {"preview": preview, "targets": targets, "media_dirs": media_dirs}


def _atomic_write_text(path: Path, text: str) -> None:
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(temp_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    os.replace(temp_path, path)


def _rewrite_jsonl(path: Path, matcher) -> tuple[int, bool]:
    kept_lines: list[str] = []
    kept_records = 0
    removed = 0
    with open(path, "r", encoding="utf-8", errors="ignore", newline="") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                kept_lines.append(line)
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError:
                kept_lines.append(line)
                continue
            if not isinstance(record, dict):
                kept_lines.append(line)
                continue
            if matcher(record):
                removed += 1
                continue
            kept_lines.append(line)
            kept_records += 1

    if removed and kept_records == 0:
        path.unlink()
        return removed, True
    if removed:
        _atomic_write_text(path, "".join(kept_lines))
    return removed, False


def _rewrite_json(path: Path, matcher) -> tuple[int, bool]:
    with open(path, "r", encoding="utf-8", errors="ignore", newline="") as handle:
        data = json.load(handle)

    if isinstance(data, dict):
        if matcher(data):
            path.unlink()
            return 1, True
        return 0, False

    if not isinstance(data, list):
        return 0, False

    kept = [
        record
        for record in data
        if not (isinstance(record, dict) and matcher(record))
    ]
    removed = len(data) - len(kept)
    if not removed:
        return 0, False
    if not kept:
        path.unlink()
        return removed, True
    _atomic_write_text(path, json.dumps(kept, ensure_ascii=False, indent=2) + "\n")
    return removed, False


def _rewrite_csv(path: Path, matcher) -> tuple[int, bool]:
    with open(path, "r", encoding="utf-8", errors="ignore", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        rows = list(reader)

    kept = [row for row in rows if not matcher(row)]
    removed = len(rows) - len(kept)
    if not removed:
        return 0, False
    if not kept:
        path.unlink()
        return removed, True

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(kept)
    _atomic_write_text(path, buffer.getvalue())
    return removed, False


def _rewrite_record_file(path: Path, matcher) -> tuple[int, bool]:
    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        return _rewrite_jsonl(path, matcher)
    if suffix == ".json":
        return _rewrite_json(path, matcher)
    if suffix == ".csv":
        return _rewrite_csv(path, matcher)
    return 0, False


def _remove_media_dirs(directories: list[Path]) -> tuple[int, int]:
    files = 0
    size = 0
    for directory in directories:
        for item in directory.rglob("*"):
            if not item.is_file():
                continue
            files += 1
            try:
                size += item.stat().st_size
            except OSError:
                pass
        shutil.rmtree(directory, ignore_errors=True)
    return files, size


class DeleteRecordRequest(BaseModel):
    platform: str = Field(min_length=1, max_length=32)
    id: str = Field(min_length=1, max_length=256)


@router.get("/records/delete-preview")
def preview_delete_record(
    platform: str = Query(..., min_length=1, max_length=32),
    id: str = Query(..., min_length=1, max_length=256),
):
    """What a delete would remove: note copies, comments and local media."""
    normalized, record_id = _normalize_delete_target(platform, id)
    plan = _delete_plan(normalized, record_id)
    if not plan["preview"]["notes"] and not plan["preview"]["comments"]:
        raise HTTPException(status_code=404, detail="记录不存在或已被删除")
    return plan["preview"]


@router.post("/records/delete")
def delete_record(payload: DeleteRecordRequest):
    """Delete a note together with its comment records and local media."""
    _ensure_delete_allowed()
    normalized, record_id = _normalize_delete_target(payload.platform, payload.id)
    if not _DELETE_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="另一个删除操作正在进行，请稍后重试")
    try:
        _ensure_delete_allowed()
        plan = _delete_plan(normalized, record_id)
        if not plan["preview"]["notes"] and not plan["preview"]["comments"]:
            raise HTTPException(status_code=404, detail="记录不存在或已被删除")

        removed_notes = 0
        removed_comments = 0
        files_removed = 0
        for target in plan["targets"]:
            kind = target["kind"]
            matcher = lambda record, kind=kind: _record_matches(  # noqa: E731
                record, kind, normalized, record_id
            )
            removed, file_removed = _rewrite_record_file(target["path"], matcher)
            if kind == "comment":
                removed_comments += removed
            else:
                removed_notes += removed
            files_removed += 1 if file_removed else 0

        media_files, media_bytes = _remove_media_dirs(plan["media_dirs"])
        content_favorites.remove_contents(normalized, {record_id})
        _invalidate_caches()
        try:
            from .companion import notify_vault_changed

            notify_vault_changed([f"{normalized}_{record_id}", record_id])
        except Exception:
            pass
        return {
            **plan["preview"],
            "deleted": {
                "notes": removed_notes,
                "comments": removed_comments,
                "files": files_removed,
                "media_files": media_files,
                "media_bytes": media_bytes,
            },
        }
    finally:
        _DELETE_LOCK.release()


def _record_target_id(record: dict, kind: str, platform: str) -> str:
    if kind == "comment":
        return str(_first(record, COMMENT_NOTE_KEYS)).strip()
    return _normalize_note(record, platform, "")["id"]


def delete_records_batch(items: list[tuple[str, str, str]]) -> tuple[int, list[dict]]:
    """Single-pass batch delete for social records and their local media.

    ``items`` is a list of ``(material_id, platform, record_id)`` tuples.
    Walks ``DATA_DIR`` once, rewrites each matching record file once, and
    invalidates caches once instead of O(N * files).
    """
    if not items:
        return 0, []

    _ensure_delete_allowed()
    failed: list[dict] = []
    # platform -> { record_id: [material_id, ...] }
    grouped: dict[str, dict[str, list[str]]] = {}
    for material_id, platform, record_id in items:
        try:
            normalized, clean_id = _normalize_delete_target(platform, record_id)
        except HTTPException as exc:
            failed.append({"id": material_id, "reason": str(exc.detail)})
            continue
        grouped.setdefault(normalized, {}).setdefault(clean_id, []).append(material_id)

    if not grouped:
        return 0, failed

    if not _DELETE_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="另一个删除操作正在进行，请稍后重试")

    deleted = 0
    try:
        _ensure_delete_allowed()
        matched_by_platform: dict[str, set[str]] = {p: set() for p in grouped}

        if DATA_DIR.exists():
            # 只遍历一次磁盘，按平台分组收集命中文件
            files_to_rewrite: list[tuple[Path, str, str]] = []
            for root, _dirs, filenames in os.walk(DATA_DIR):
                for filename in filenames:
                    file_path = Path(root) / filename
                    if not _is_record_file(file_path):
                        continue
                    try:
                        kind, file_platform, records = _cached_records(file_path)
                    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    wanted_ids = grouped.get(file_platform)
                    if not wanted_ids:
                        continue
                    file_hit = False
                    for record in records:
                        rid = _record_target_id(record, kind, file_platform)
                        if rid in wanted_ids:
                            matched_by_platform[file_platform].add(rid)
                            file_hit = True
                    if file_hit:
                        files_to_rewrite.append((file_path, kind, file_platform))

            for file_path, kind, file_platform in files_to_rewrite:
                wanted_set = set(grouped[file_platform].keys())

                def _batch_matcher(
                    record: dict,
                    _kind: str = kind,
                    _plat: str = file_platform,
                    _wanted: set[str] = wanted_set,
                ) -> bool:
                    return _record_target_id(record, _kind, _plat) in _wanted

                _rewrite_record_file(file_path, _batch_matcher)

        notify_ids: list[str] = []
        for platform, id_map in grouped.items():
            matched_ids = matched_by_platform.get(platform, set())
            for record_id, material_ids in id_map.items():
                if record_id not in matched_ids:
                    for mid in material_ids:
                        failed.append({"id": mid, "reason": "记录不存在或已被删除"})
                    continue
                _remove_media_dirs(_media_target_dirs(platform, record_id))
                deleted += len(material_ids)
                notify_ids.extend([f"{platform}_{record_id}", record_id])
            if matched_ids:
                content_favorites.remove_contents(platform, matched_ids)

        if deleted > 0:
            _invalidate_caches()
            try:
                from .companion import notify_vault_changed

                notify_vault_changed(notify_ids)
            except Exception:
                pass
        return deleted, failed
    finally:
        _DELETE_LOCK.release()


RUN_START_BUFFER_MS = 5_000
RUN_END_BUFFER_MS = 10_000
UNFINISHED_RUN_MAX_MS = 6 * 60 * 60 * 1000


def _iso_to_ms(value: Any) -> Optional[int]:
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(str(value)).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def _ms_to_iso(value: int) -> Optional[str]:
    try:
        return datetime.fromtimestamp(value / 1000).isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return None


def _crawler_type_from_source(source_file: str) -> str:
    prefix = Path(source_file).name.split("_", 1)[0]
    return prefix if prefix in {"search", "detail", "creator"} else "unknown"


def _run_windows() -> list[dict]:
    now_ms = int(datetime.now().timestamp() * 1000)
    windows = []
    for run in run_history.load_runs():
        run_id = str(run.get("run_id") or "").strip()
        platform = str(run.get("platform") or "").strip()
        start = _iso_to_ms(run.get("started_at"))
        if not run_id or not platform or start is None:
            continue
        end = _iso_to_ms(run.get("finished_at"))
        if end is None:
            end = min(now_ms, start + UNFINISHED_RUN_MAX_MS)
        if end < start:
            end = start
        windows.append(
            {
                "id": f"run:{run_id}",
                "platform": platform,
                "start": start,
                "end": end,
                "run": run,
            }
        )
    return windows


def _match_run(item: dict, timestamp: Optional[int], windows: list[dict]) -> Optional[dict]:
    if timestamp is None:
        return None
    matched = [
        window
        for window in windows
        if window["platform"] == item["platform"]
        and window["start"] - RUN_START_BUFFER_MS <= timestamp <= window["end"] + RUN_END_BUFFER_MS
    ]
    if not matched:
        return None
    return max(matched, key=lambda window: window["start"])


def _legacy_group_id(item: dict, timestamp: Optional[int]) -> str:
    source_file = str(item.get("source_file") or "")
    match = re.search(r"(\d{4}-\d{2}-\d{2})", source_file)
    day = match.group(1) if match else (_ms_to_iso(timestamp)[:10] if timestamp else "unknown")
    return f"legacy:{item['platform']}:{day}:{_crawler_type_from_source(source_file)}"


def _collect_groups() -> tuple[dict, list[dict]]:
    """Attach each unique record to its crawl run and summarize the runs."""
    signature = _data_signature()
    collected = _collect_records(signature)
    with _GROUP_LOCK:
        if _GROUP_CACHE["key"] == signature:
            return collected, _GROUP_CACHE["groups"]

        windows = _run_windows()
        groups: dict[str, dict] = {}

        for kind, count_key in (("note", "notes"), ("comment", "comments")):
            for item in collected[kind].values():
                raw = item.get("raw") or {}
                timestamp = _to_int(raw.get("last_modify_ts", 0)) or None
                window = _match_run(item, timestamp, windows)

                if window is not None:
                    group_id = window["id"]
                    group = groups.get(group_id)
                    if group is None:
                        run = window["run"]
                        group = {
                            "id": group_id,
                            "kind": "run",
                            "platform": window["platform"],
                            "crawler_type": str(run.get("crawler_type") or "unknown"),
                            "queries": [str(query) for query in (run.get("queries") or []) if str(query).strip()],
                            "save_option": run.get("save_option"),
                            "started_at": run.get("started_at"),
                            "finished_at": run.get("finished_at"),
                            "targets": run.get("targets"),
                            "notes": 0,
                            "comments": 0,
                        }
                        groups[group_id] = group
                else:
                    group_id = _legacy_group_id(item, timestamp)
                    group = groups.get(group_id)
                    if group is None:
                        source_file = str(item.get("source_file") or "")
                        group = {
                            "id": group_id,
                            "kind": "legacy",
                            "platform": item["platform"],
                            "crawler_type": _crawler_type_from_source(source_file),
                            "queries": [],
                            "save_option": Path(source_file).suffix.lstrip(".") or None,
                            "started_at": None,
                            "finished_at": None,
                            "notes": 0,
                            "comments": 0,
                            "_min_ts": None,
                            "_max_ts": None,
                        }
                        groups[group_id] = group
                    if timestamp is not None:
                        min_ts = group["_min_ts"]
                        max_ts = group["_max_ts"]
                        group["_min_ts"] = timestamp if min_ts is None else min(min_ts, timestamp)
                        group["_max_ts"] = timestamp if max_ts is None else max(max_ts, timestamp)

                item["run_id"] = group_id
                group[count_key] += 1

                keyword = str(item.get("keyword") or "").strip()
                if kind == "note" and keyword and keyword not in group["queries"] and len(group["queries"]) < 4:
                    group["queries"].append(keyword)

        for group in groups.values():
            if group["kind"] == "legacy":
                min_ts = group.pop("_min_ts", None)
                max_ts = group.pop("_max_ts", None)
                group["started_at"] = _ms_to_iso(min_ts) if min_ts else None
                group["finished_at"] = _ms_to_iso(max_ts) if max_ts else None

        ordered = sorted(
            groups.values(),
            key=lambda group: _iso_to_ms(group.get("started_at")) or 0,
            reverse=True,
        )
        _GROUP_CACHE["key"] = signature
        _GROUP_CACHE["groups"] = ordered
        return collected, ordered


def _batch_members(batch_id: str) -> tuple[dict, str, set[str], set[str], set[str]]:
    collected, groups = _collect_groups()
    group = next((item for item in groups if item["id"] == batch_id), None)
    if group is None:
        raise HTTPException(status_code=404, detail="批次不存在或已无数据")

    platform = group["platform"]
    note_ids = {
        item["id"]
        for item in collected["note"].values()
        if item.get("run_id") == batch_id and item["platform"] == platform
    }
    assigned_comments = {
        item["id"]
        for item in collected["comment"].values()
        if item.get("run_id") == batch_id and item["platform"] == platform
    }
    comment_ids = set(assigned_comments)
    for item in collected["comment"].values():
        if item["platform"] == platform and item.get("note_id") in note_ids:
            comment_ids.add(item["id"])
    return group, platform, note_ids, comment_ids, assigned_comments


def _batch_record_matches(
    record: dict, kind: str, platform: str, note_ids: set[str], comment_ids: set[str]
) -> bool:
    if kind == "comment":
        if _comment_identity(record, platform) in comment_ids:
            return True
        return str(_first(record, COMMENT_NOTE_KEYS)).strip() in note_ids
    return _normalize_note(record, platform, "")["id"] in note_ids


def _scan_batch_targets(
    platform: str, note_ids: set[str], comment_ids: set[str]
) -> list[dict]:
    targets: list[dict] = []
    if not DATA_DIR.exists():
        return targets

    for root, _dirs, filenames in os.walk(DATA_DIR):
        for filename in filenames:
            file_path = Path(root) / filename
            if not _is_record_file(file_path):
                continue
            try:
                kind, file_platform, records = _cached_records(file_path)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            if file_platform != platform:
                continue

            note_hits = 0
            comment_hits = 0
            hit_comment_ids: set[str] = set()
            for record in records:
                if not _batch_record_matches(record, kind, platform, note_ids, comment_ids):
                    continue
                if kind == "comment":
                    comment_hits += 1
                    hit_comment_ids.add(_comment_identity(record, platform))
                else:
                    note_hits += 1
            if note_hits or comment_hits:
                targets.append(
                    {
                        "path": file_path,
                        "kind": kind,
                        "note_hits": note_hits,
                        "comment_hits": comment_hits,
                        "comment_ids": hit_comment_ids,
                    }
                )
    return targets


def _batch_media_dirs(platform: str, note_ids: set[str]) -> list[Path]:
    directories: list[Path] = []
    seen: set[str] = set()
    for note_id in note_ids:
        for directory in _media_target_dirs(platform, note_id):
            key = str(directory)
            if key not in seen:
                seen.add(key)
                directories.append(directory)
    return directories


def _batch_delete_plan(batch_id: str) -> dict:
    group, platform, note_ids, comment_ids, assigned_comments = _batch_members(batch_id)
    targets = _scan_batch_targets(platform, note_ids, comment_ids)
    note_copies = sum(target["note_hits"] for target in targets)
    comment_copies = sum(target["comment_hits"] for target in targets)

    media_dirs = _batch_media_dirs(platform, note_ids)
    media_files = 0
    media_bytes = 0
    for directory in media_dirs:
        for item in directory.rglob("*"):
            if not item.is_file():
                continue
            media_files += 1
            try:
                media_bytes += item.stat().st_size
            except OSError:
                pass

    preview = {
        "run": batch_id,
        "platform": platform,
        "kind": group["kind"],
        "notes": len(note_ids),
        "note_copies": note_copies,
        "comments": len(comment_ids),
        "assigned_comments": len(assigned_comments),
        "comment_copies": comment_copies,
        "media_files": media_files,
        "media_bytes": media_bytes,
        "media_dirs": len(media_dirs),
        "record_files": len(targets),
    }
    return {"preview": preview, "targets": targets, "media_dirs": media_dirs,
            "note_ids": note_ids, "comment_ids": comment_ids}


class DeleteBatchRequest(BaseModel):
    run: str = Field(min_length=1, max_length=256)


@router.get("/batches/delete-preview")
def preview_delete_batch(run: str = Query(..., min_length=1, max_length=256)):
    """What deleting a crawl batch would remove."""
    plan = _batch_delete_plan(run.strip())
    if not plan["preview"]["notes"] and not plan["preview"]["comments"]:
        raise HTTPException(status_code=404, detail="批次不存在或已无数据")
    return plan["preview"]


@router.post("/batches/delete")
def delete_batch(payload: DeleteBatchRequest):
    """Delete every note in a crawl batch, cascading comments and local media."""
    _ensure_delete_allowed()
    batch_id = payload.run.strip()
    if not batch_id:
        raise HTTPException(status_code=400, detail="无效的批次 ID")
    if not _DELETE_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="另一个删除操作正在进行，请稍后重试")
    try:
        _ensure_delete_allowed()
        plan = _batch_delete_plan(batch_id)
        if not plan["preview"]["notes"] and not plan["preview"]["comments"]:
            raise HTTPException(status_code=404, detail="批次不存在或已无数据")

        removed_notes = 0
        removed_comments = 0
        files_removed = 0
        platform = plan["preview"]["platform"]
        note_ids = plan["note_ids"]
        comment_ids = plan["comment_ids"]
        for target in plan["targets"]:
            kind = target["kind"]
            matcher = lambda record, kind=kind: _batch_record_matches(  # noqa: E731
                record, kind, platform, note_ids, comment_ids
            )
            removed, file_removed = _rewrite_record_file(target["path"], matcher)
            if kind == "comment":
                removed_comments += removed
            else:
                removed_notes += removed
            files_removed += 1 if file_removed else 0

        media_files, media_bytes = _remove_media_dirs(plan["media_dirs"])
        content_favorites.remove_contents(platform, note_ids)
        _invalidate_caches()
        return {
            **plan["preview"],
            "deleted": {
                "notes": removed_notes,
                "comments": removed_comments,
                "files": files_removed,
                "media_files": media_files,
                "media_bytes": media_bytes,
            },
        }
    finally:
        _DELETE_LOCK.release()


def _sorted_records(kind: str, records: list[dict], sort: str) -> list[dict]:
    if sort == "likes":
        return sorted(records, key=lambda item: item.get("likes", 0), reverse=True)
    if kind == "comment" and sort == "sub":
        return sorted(records, key=lambda item: item.get("sub_count", 0), reverse=True)

    def timestamp(item: dict) -> float:
        value = item.get("published_at")
        if isinstance(value, (int, float)):
            return float(value)
        return 0.0

    return sorted(records, key=timestamp, reverse=True)


def _ordered_records(kind: str, sort: str) -> list[dict]:
    """Fully ordered record list for a kind/sort pair, cached per data signature."""
    key = f"{kind}:{sort}"
    with _COLLECT_LOCK:
        cached = _COLLECT_CACHE["sorted"].get(key)
        if cached is None:
            collected = _COLLECT_CACHE["collected"] or {"note": {}, "comment": {}}
            cached = _sorted_records(kind, list(collected[kind].values()), sort)
            _COLLECT_CACHE["sorted"][key] = cached
        return cached


def _count_records(file_path: Path) -> Optional[int]:
    suffix = file_path.suffix.lower()
    record_count = None
    try:
        if suffix == ".json":
            with open(file_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
                if isinstance(data, list):
                    record_count = len(data)
                elif isinstance(data, dict):
                    record_count = 1
        elif suffix == ".jsonl":
            with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
                record_count = sum(1 for line in handle if line.strip())
        elif suffix == ".csv":
            with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
                record_count = max(sum(1 for _ in handle) - 1, 0)
    except Exception:
        pass
    return record_count


def get_file_info(file_path: Path) -> dict:
    """Get file information."""
    stat = file_path.stat()
    suffix = file_path.suffix.lower()
    key = str(file_path)
    cached = _FILE_INFO_CACHE.get(key)
    if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        record_count = cached[2]
    else:
        record_count = _count_records(file_path)
        if len(_FILE_INFO_CACHE) >= 1024:
            _FILE_INFO_CACHE.clear()
        _FILE_INFO_CACHE[key] = (stat.st_mtime_ns, stat.st_size, record_count)

    relative_path = str(file_path.relative_to(DATA_DIR))
    return {
        "name": file_path.name,
        "path": relative_path,
        "platform": _platform_from_path(relative_path),
        "size": stat.st_size,
        "modified_at": stat.st_mtime,
        "record_count": record_count,
        "type": suffix[1:] if suffix else "unknown",
    }


def _scan_files(signature: Optional[tuple] = None) -> list[dict]:
    key = signature if signature is not None else _data_signature()
    cached = _SCAN_FILES_CACHE
    if cached["key"] == key:
        return cached["files"]

    with _SCAN_FILES_LOCK:
        if cached["key"] == key:
            return cached["files"]
        if not DATA_DIR.exists():
            return []
        files = []
        for root, filenames in _walk_data():
            for filename in filenames:
                file_path = Path(root) / filename
                if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                try:
                    files.append(get_file_info(file_path))
                except OSError:
                    continue
        files.sort(key=lambda item: item["modified_at"], reverse=True)
        cached["key"] = key
        cached["files"] = files
        return files


@router.get("/files")
def list_data_files(platform: Optional[str] = None, file_type: Optional[str] = None):
    """Get data file list.

    同步函数：``_scan_files`` 要遍历整个数据目录，跑在事件循环上会卡住全站请求，
    由 FastAPI 放进线程池执行。
    """
    files = _scan_files()

    if platform:
        files = [item for item in files if platform.lower() in item["path"].lower()]
    if file_type:
        files = [item for item in files if item["type"].lower() == file_type.lower()]

    return {"files": files}


@router.get("/summary")
def get_data_summary():
    """Counts for the data overview.

    同步函数：全库收集 + 文件扫描都是同步重活，交给线程池，别占事件循环。
    """
    signature = _data_signature()
    _collect_records(signature)
    files = _scan_files(signature)
    platform_stats: dict[str, dict] = {}

    for platform in PLATFORMS:
        platform_stats[platform] = {"value": platform, "notes": 0, "comments": 0, "files": 0}
    counts = _COLLECT_CACHE["counts"] or {}
    for kind, key in (("note", "notes"), ("comment", "comments")):
        for platform, value in (counts.get(kind) or {}).items():
            platform_stats.setdefault(platform, {"value": platform, "notes": 0, "comments": 0, "files": 0})
            platform_stats[platform][key] += value
    for file_info in files:
        platform = file_info["platform"]
        platform_stats.setdefault(platform, {"value": platform, "notes": 0, "comments": 0, "files": 0})
        platform_stats[platform]["files"] += 1

    return {
        "notes": sum((counts.get("note") or {}).values()),
        "comments": sum((counts.get("comment") or {}).values()),
        "files": len(files),
        "total_size": sum(item["size"] for item in files),
        "latest_modified_at": max((item["modified_at"] for item in files), default=None),
        "platforms": [stats for stats in platform_stats.values() if stats["notes"] or stats["comments"] or stats["files"]],
    }


@router.get("/runs")
def list_runs():
    """Crawl batches that still have visible records.

    同步函数：``_collect_groups`` 全量分组，交给线程池执行。
    """
    _collected, groups = _collect_groups()
    return {"runs": groups}


@router.get("/records")
def list_records(
    kind: str = Query("note", pattern="^(note|comment)$"),
    platform: Optional[str] = None,
    q: Optional[str] = None,
    run: Optional[str] = None,
    note_id: Optional[str] = None,
    sort: str = Query("time", pattern="^(time|likes|sub)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    """Normalized notes/comments across every platform and save format.

    同步函数：全量收集与排序走线程池，避免长查询卡住事件循环。
    """
    _collected, _groups = _collect_groups()
    items = _ordered_records(kind, sort)

    if platform and platform != "all":
        norm_platform = PLATFORM_ALIASES.get(platform.strip().lower(), platform.strip().lower())
        items = [item for item in items if item["platform"] == norm_platform]
    if run and run != "all":
        items = [item for item in items if item.get("run_id") == run]
    if note_id:
        if kind == "comment":
            items = [item for item in items if item.get("note_id") == note_id]
        else:
            items = [item for item in items if item.get("id") == note_id]

    if q:
        needle = q.strip().lower()
        if needle:
            def haystack(item: dict) -> str:
                if kind == "comment":
                    parts = (item["content"], item["author"], item["id"], item["note_id"])
                else:
                    parts = (item["title"], item["desc"], item["author"], item["id"], item["keyword"])
                return " ".join(str(part) for part in parts).lower()

            items = [item for item in items if needle in haystack(item)]

    platform_counts = dict(_COLLECT_CACHE["counts"].get(kind) or {})

    total_captured = len(items)
    if kind == "comment" and note_id:
        top_items: list[dict] = []
        top_by_id: dict[str, dict] = {}
        reply_buckets: dict[str, list[dict]] = {}
        orphan_replies: list[dict] = []

        for orig in items:
            c_copy = dict(orig)
            raw_obj = c_copy.get("raw") if isinstance(c_copy.get("raw"), dict) else {}
            inline_subs: list[dict] = []
            for sub_raw in (raw_obj.get("sub_comments") or raw_obj.get("reply_list") or []):
                if isinstance(sub_raw, dict):
                    sub_norm = _normalize_comment(sub_raw, c_copy["platform"], c_copy.get("source_file", ""))
                    if not sub_norm["parent_id"]:
                        sub_norm["parent_id"] = c_copy["id"]
                    inline_subs.append(sub_norm)

            pid = str(c_copy.get("parent_id") or "").strip()
            if not pid or pid == "0":
                c_copy["replies"] = inline_subs
                top_items.append(c_copy)
                top_by_id[c_copy["id"]] = c_copy
            else:
                reply_buckets.setdefault(pid, []).append(c_copy)

        for pid, r_list in reply_buckets.items():
            if pid in top_by_id:
                existing_ids = {r["id"] for r in top_by_id[pid]["replies"]}
                for r in r_list:
                    if r["id"] not in existing_ids:
                        top_by_id[pid]["replies"].append(r)
                        existing_ids.add(r["id"])
            else:
                orphan_replies.extend(r_list)

        if orphan_replies:
            if top_items:
                existing_ids = {r["id"] for r in top_items[0]["replies"]}
                for r in orphan_replies:
                    if r["id"] not in existing_ids:
                        top_items[0]["replies"].append(r)
                        existing_ids.add(r["id"])
            else:
                for r in orphan_replies:
                    r["replies"] = []
                    top_items.append(r)

        for t_item in top_items:
            replies = t_item.get("replies") or []
            t_item["sub_count"] = max(int(t_item.get("sub_count") or 0), len(replies))

        total_captured = sum(1 + len(t.get("replies") or []) for t in top_items)
        items = top_items

    total = len(items)
    start = (page - 1) * page_size
    page_items = [dict(item) for item in items[start:start + page_size]]
    if kind == "note":
        media_index = _local_media_index()
        for item in page_items:
            local_media = media_index.get((item["platform"], item["id"]))
            if local_media:
                item["local_media"] = local_media
    return {
        "items": page_items,
        "total": total,
        "total_captured": total_captured,
        "page": page,
        "page_size": page_size,
        "platforms": platform_counts,
    }


def _resolve_data_media(file_path: str) -> Path:
    """把 /media 或 /thumb 后面的相对路径解析成真实的本地文件。"""
    parts = Path(file_path).parts
    if "media" not in parts and "downloads" not in parts:
        raise HTTPException(status_code=404, detail="Media file not found")

    import paths as _paths

    candidate_roots = [DATA_DIR]
    repo_data_dir = _paths.REPO_ROOT / "data"
    if repo_data_dir.resolve() != DATA_DIR.resolve():
        candidate_roots.append(repo_data_dir)

    for root_dir in candidate_roots:
        full_path = root_dir / file_path
        try:
            cand = full_path.resolve()
            cand.relative_to(root_dir.resolve())
        except (OSError, ValueError):
            raise HTTPException(status_code=403, detail="Access denied")
        if cand.is_file():
            return cand

    raise HTTPException(status_code=404, detail="Media file not found")


@router.get("/media/{file_path:path}")
async def get_media(file_path: str, request: Request, download: bool = False):
    """Serve a downloaded video/cover with byte-range support for playback."""
    resolved = _resolve_data_media(file_path)

    if resolved.suffix.lower() == ".mp4":
        try:
            from media_platform.youtube.client import YoutubeClient

            await asyncio.to_thread(YoutubeClient._ensure_h264_mp4, resolved)
        except Exception:
            pass

    media_type = MEDIA_MIME_TYPES.get(resolved.suffix.lower())
    if media_type is None:
        raise HTTPException(status_code=404, detail="Unsupported media type")

    stat_result = resolved.stat()
    size = stat_result.st_size
    disposition = "attachment" if download else "inline"
    filename = resolved.name.replace('"', "")
    # HTTP 头只能 latin-1：中文/emoji 文件名走 RFC 5987 的 filename*=UTF-8''，
    # 直接塞 filename 会在 Starlette 编码头时 UnicodeEncodeError → 500 → 播放器黑屏
    ascii_name = filename.encode("ascii", "ignore").decode().strip()
    etag = f'"{stat_result.st_mtime_ns:x}-{size:x}"'
    headers = {
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "Last-Modified": formatdate(stat_result.st_mtime, usegmt=True),
        "Content-Disposition": (
            f'{disposition}; filename="{ascii_name or f"media{resolved.suffix}"}"; '
            f"filename*=UTF-8''{quote(filename)}"
        ),
    }
    # 素材库一屏几十张封面，刷新时不该重新下载一遍；5 分钟新鲜期够短，
    # 封面被重新采集覆盖后最多 5 分钟就能看到新图。
    if media_type.startswith("image/"):
        headers["Cache-Control"] = "private, max-age=300"

    range_header = request.headers.get("range")
    if not range_header and _not_modified(request, etag, stat_result.st_mtime):
        headers.pop("Content-Disposition", None)
        return Response(status_code=304, headers=headers)
    if range_header:
        try:
            start, end = _parse_range(range_header, size)
        except (TypeError, ValueError):
            return Response(
                status_code=416,
                headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes */{size}"},
            )
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)
        return StreamingResponse(
            _iter_media(resolved, start, end),
            status_code=206,
            media_type=media_type,
            headers=headers,
        )

    headers["Content-Length"] = str(size)
    if size == 0:
        return Response(content=b"", media_type=media_type, headers=headers)
    return StreamingResponse(
        _iter_media(resolved, 0, size - 1),
        media_type=media_type,
        headers=headers,
    )


@router.get("/thumb/{file_path:path}")
async def get_thumb(file_path: str, request: Request):
    """列表封面用的缩略图；源图缩不了（格式不支持等）时回退原图。"""
    resolved = _resolve_data_media(file_path)
    if resolved.suffix.lower() not in IMAGE_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Unsupported media type")
    thumb = await asyncio.to_thread(thumbnails.get_thumbnail, resolved)
    if thumb is None:
        return RedirectResponse(url=_media_url(file_path), status_code=307)

    stat_result = thumb.stat()
    etag = f'"{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}"'
    headers = {
        "Cache-Control": "private, max-age=3600",
        "ETag": etag,
    }
    if _not_modified(request, etag, stat_result.st_mtime):
        return Response(status_code=304, headers=headers)
    return FileResponse(thumb, media_type="image/webp", headers=headers)


@router.get("/video-cover/{platform}/{content_id}")
async def get_video_cover(platform: str, content_id: str, request: Request):
    """从本地已下载的视频里抽一帧当封面。

    平台下发的封面可能是纯黑图，图集作品又没有本地封面可缩；这两种情况
    卡片之前是黑块，这里从视频里取一帧更接近作品内容。
    """
    entry = _local_media_index().get((platform, content_id)) or {}
    video = entry.get("video") or {}
    rel_path = str(video.get("path") or "")
    if not rel_path:
        raise HTTPException(status_code=404, detail="Video not found")
    data_root = DATA_DIR.resolve()
    try:
        resolved = (DATA_DIR / rel_path).resolve()
        resolved.relative_to(data_root)
    except (OSError, ValueError):
        raise HTTPException(status_code=403, detail="Access denied")
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Video not found")

    frame = await asyncio.to_thread(video_cover.video_frame_cover, resolved)
    if frame is None:
        raise HTTPException(status_code=404, detail="Cover not available")

    stat_result = frame.stat()
    etag = f'"{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}"'
    headers = {"Cache-Control": "private, max-age=300", "ETag": etag}
    if _not_modified(request, etag, stat_result.st_mtime):
        return Response(status_code=304, headers=headers)
    return FileResponse(frame, media_type="image/jpeg", headers=headers)


@router.get("/cover-cache/{platform}/{content_id}")
async def get_cover_cache(
    platform: str,
    content_id: str,
    u: str = Query("", max_length=2048),
    thumb: bool = False,
):
    """采集记录封面的本地缓存：命中缓存直接返回，未命中用 ``u`` 远端地址服务端抓取落盘。"""
    cover = cover_cache.existing(platform, content_id)
    if cover is None and u:
        cover = await cover_cache.fetch(platform, content_id, u)
    if cover is None:
        raise HTTPException(status_code=404, detail="Cover not available")

    media_type = MEDIA_MIME_TYPES.get(cover.suffix.lower(), "image/jpeg")
    cache_control = "private, max-age=86400"
    if thumb:
        thumb_path = await asyncio.to_thread(thumbnails.get_thumbnail, cover)
        if thumb_path is not None:
            cover, media_type = thumb_path, "image/webp"
            cache_control = "private, max-age=3600"
    return FileResponse(cover, media_type=media_type, headers={"Cache-Control": cache_control})


@router.get("/files/{file_path:path}")
def get_file_content(file_path: str, preview: bool = True, limit: int = 100):
    """Get file content or preview.

    同步函数：JSON/CSV/Excel 预览是同步读盘与解析，交给线程池。
    """
    full_path = DATA_DIR / file_path

    if not full_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    if not full_path.is_file():
        raise HTTPException(status_code=400, detail="Not a file")

    # Security check: ensure within DATA_DIR
    try:
        full_path.resolve().relative_to(DATA_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=403, detail="Access denied")

    if not preview:
        return FileResponse(
            path=full_path,
            filename=full_path.name,
            media_type="application/octet-stream",
        )

    suffix = full_path.suffix.lower()
    try:
        if suffix == ".json":
            with open(full_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, list):
                columns = list(data[0].keys()) if data and isinstance(data[0], dict) else None
                return {"data": data[:limit], "total": len(data), "columns": columns}
            return {"data": [data], "total": 1}
        if suffix == ".jsonl":
            rows = []
            total = 0
            columns: list[str] = []
            with open(full_path, "r", encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    total += 1
                    if len(rows) >= limit:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict):
                        rows.append(item)
                        for key in item.keys():
                            if key not in columns:
                                columns.append(key)
            return {"data": rows, "total": total, "columns": columns}
        if suffix == ".csv":
            with open(full_path, "r", encoding="utf-8", errors="ignore", newline="") as handle:
                reader = csv.DictReader(handle)
                rows = []
                for index, row in enumerate(reader):
                    if index >= limit:
                        break
                    rows.append(row)
                handle.seek(0)
                total = max(sum(1 for _ in handle) - 1, 0)
            return {"data": rows, "total": total}
        if suffix in (".xlsx", ".xls"):
            import pandas as pd

            df = pd.read_excel(full_path, nrows=limit)
            df_count = pd.read_excel(full_path, usecols=[0])
            rows = df.where(pd.notnull(df), None).to_dict(orient="records")
            return {"data": rows, "total": len(df_count), "columns": list(df.columns)}
        raise HTTPException(status_code=400, detail="Unsupported file type for preview")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON file")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/download/{file_path:path}")
async def download_file(file_path: str):
    """Download file."""
    full_path = DATA_DIR / file_path

    if not full_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    if not full_path.is_file():
        raise HTTPException(status_code=400, detail="Not a file")

    try:
        full_path.resolve().relative_to(DATA_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=403, detail="Access denied")

    return FileResponse(
        path=full_path,
        filename=full_path.name,
        media_type="application/octet-stream",
    )


@router.get("/stats")
def get_data_stats():
    """Get data statistics."""
    files = _scan_files()
    stats: dict[str, Any] = {
        "total_files": len(files),
        "total_size": sum(item["size"] for item in files),
        "by_platform": {},
        "by_type": {},
    }
    for file_info in files:
        file_type = file_info["type"]
        stats["by_type"][file_type] = stats["by_type"].get(file_type, 0) + 1
        platform = file_info["platform"]
        stats["by_platform"][platform] = stats["by_platform"].get(platform, 0) + 1
    return stats


class BackupExportRequest(BaseModel):
    password: Optional[str] = None
    include_credentials: bool = False


class BackupImportRequest(BaseModel):
    archive_b64: str = Field(..., min_length=1)
    password: Optional[str] = None
    restore_credentials: bool = False


@router.post("/backup/export")
def export_backup(body: BackupExportRequest):
    """Export favorites, tag filter rules, and reading progress as .mwbak."""
    try:
        archive_bytes, encrypted = backup_archive.export_backup_bytes(
            password=body.password,
            include_credentials=body.include_credentials,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ext = "mwbak" if encrypted else "mwbak.json"
    filename = f"media-workbench-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.{ext}"
    return Response(
        content=archive_bytes,
        media_type="application/octet-stream" if encrypted else "application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Backup-Encrypted": "true" if encrypted else "false",
        },
    )


@router.post("/backup/import")
def import_backup(body: BackupImportRequest):
    """Restore and incrementally merge a .mwbak or .mwbak.json backup archive."""
    try:
        raw = base64.b64decode(body.archive_b64.encode("ascii"), validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="备份文件内容不是有效的 Base64 编码") from exc

    try:
        report = backup_archive.restore_backup_bytes(
            raw,
            password=body.password,
            restore_credentials=body.restore_credentials,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"ok": True, "report": report}
