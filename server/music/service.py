# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐采集任务队列：落盘、进度、取消与登录态。"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import traceback
import uuid
import zipfile
from collections import OrderedDict
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from urllib.parse import urlsplit

import httpx

import paths
from tools import utils
from . import browse
from . import embed as embed_lib
from . import lyrics as lyrics_lib
from .collections import MusicCollections, _path_key
from .cookies import prepare_cookie_file_live
from .index import MusicIndex
from .settings import music_settings
from .subscriptions import MusicSubscriptions
from .providers.kugou import KugouProvider
from .providers.kuwo import KuwoProvider
from .providers.netease import NeteaseProvider
from .providers.qishui import (
    QishuiProvider,
    _comparable,  # noqa: PLC2701 - 聚合排序复用同一套归一化/打分，不另写第二套
    _search_score,  # noqa: PLC2701
)
from .providers.qq import QQMusicProvider
from .providers._stream import PREVIEW_BYTES_PER_SECOND, probe_stream_size
from .types import (
    MusicDownloadCancelled,
    MusicError,
    PLATFORM_LABELS,
    PLATFORM_LOGIN_URLS,
)

PERSIST_INTERVAL = 2.0
COVER_CACHE_LIMIT = 8 * 1024 * 1024
# 聚合搜索：单源超时不能拖垮整批；改小这个值只影响测试与本地调参
MULTI_SEARCH_TIMEOUT = 12.0
MULTI_DEFAULT_PLATFORMS = ("qq", "soda", "netease", "kugou", "kuwo")
MULTI_DURATION_TOLERANCE = 8
# 试听直链一律带时效签名，缓存只用来「点播放的两次请求别各解析一遍」，不当时长缓存用
PREVIEW_TTL = 240.0
PREVIEW_CACHE_LIMIT = 32
# 128 kbps = 16000 字节/秒。平台实际码率只会更高，所以按它算出的字节下界
# 一旦高于真实长度，就能确定是试听片段，不会把整曲误判成片段。
PREVIEW_BYTES_PER_SECOND_FLOOR = PREVIEW_BYTES_PER_SECOND
PREVIEW_CLIP_RATIO = 0.8
# 一次删除请求的上限：界面是选一批删一批，200 首足够，避免误传超大列表卡住宿主
MAX_DELETE_TRACKS = 200
_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_TOOL_NAME_RE = re.compile(
    r"yt[-_]?dlp|gallery[-_]?dl|ffmpeg|ffprobe|wxuin", re.IGNORECASE
)
_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
_AUDIO_SUFFIXES = (".mp3", ".flac", ".ape", ".m4a", ".aac", ".wav", ".ogg")
_COVER_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
_SONG_URLS = {
    "qq": "https://y.qq.com/n/ryqq/songDetail/{}",
    "netease": "https://music.163.com/song?id={}",
    # 酷狗只认 hash，酷我认 rid，两家都是单占位模板（enqueue 只用 songmid 补链接）
    "kugou": "https://www.kugou.com/song/#hash={}",
    "kuwo": "https://www.kuwo.cn/play_detail/{}",
}


def _safe_name(raw: str, fallback: str) -> str:
    cleaned = _INVALID_NAME.sub(" ", raw or "").strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return fallback
    if cleaned.split(".")[0].upper() in _RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:80]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _jobs_path() -> Path:
    return paths.RUNTIME_DIR / "music_jobs.json"


def _music_root() -> Path:
    return paths.DOWNLOADS_DIR / paths.MUSIC_DIR_NAME


def _relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(paths.DATA_HOME.resolve()))
    except ValueError:
        return str(path)


def _data_relative(path: Path | None) -> str:
    """给 /data/media 用的相对路径；不在数据目录下就留空。"""
    if path is None:
        return ""
    try:
        return path.resolve().relative_to(paths.DATA_DIR.resolve()).as_posix()
    except (OSError, ValueError):
        return ""


def _audio_beside(meta_path: Path) -> Path | None:
    stem = meta_path.stem
    for suffix in _AUDIO_SUFFIXES:
        candidate = meta_path.with_name(f"{stem}{suffix}")
        if candidate.is_file():
            return candidate
    return None


def _cover_beside(meta_path: Path) -> Path | None:
    prefix = f"{meta_path.stem}-cover."
    try:
        for entry in meta_path.parent.iterdir():
            if (
                entry.is_file()
                and entry.name.startswith(prefix)
                and entry.suffix.lower() in _COVER_SUFFIXES
            ):
                return entry
    except OSError:
        return None
    return None


def _delete_error_reason(exc: OSError) -> str:
    """把占用类错误翻译成用户能照着做的下一步，而不是暴露 WinError 文本。"""
    if getattr(exc, "winerror", None) == 32 or getattr(exc, "errno", None) == 13:
        return "文件正在被使用，请先停止播放或关闭占用它的程序后重试"
    return f"无法删除：{exc.strerror or exc}"


def _prune_empty_dirs(folder: Path, root: Path) -> None:
    """删完成品后向上收掉空目录，但绝不越过音乐根目录。"""
    current = folder
    while current != root:
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent
        if root not in current.parents and current != root:
            return


def _read_meta(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _real_quality(platform: str, quality: str) -> str:
    """汽水没有档位信息，旧记录里按扩展名猜的 320K / AAC 一律按未知处理。"""
    value = (quality or "").strip()
    if platform == "soda" and value not in ("", "flac", "ape", "unknown"):
        return "unknown"
    return value


def _file_time(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return ""


def _cover_referer(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith("126.net") or host.endswith("163.com"):
        return "https://music.163.com/"
    if host.endswith("kugou.com"):
        return "https://www.kugou.com/"
    if host.endswith("kuwo.cn") or host.endswith("kwcdn.kuwo.cn"):
        return "https://www.kuwo.cn/"
    return "https://y.qq.com/"


def _main_artist(artist: Any) -> str:
    return str(artist or "").split(" / ")[0].strip()


def _track_group_key(track: dict[str, Any]) -> str:
    """同曲判定：归一化歌名 + 主歌手；时长差另在折叠时比较。"""
    return f"{_comparable(track.get('title'))}|{_comparable(_main_artist(track.get('artist')))}"


def _multi_score(track: dict[str, Any], keyword: str) -> float:
    """复用汽水目录的匹配度打分（内含衍生版本降权与试听时长降权）。

    只额外给「无损」弱加权 5 分；汽水没有档位信息，音质不能当统一排序指标。
    """
    score = _search_score(
        str(track.get("title") or ""),
        str(track.get("artist") or ""),
        str(track.get("album") or ""),
        keyword,
        int(track.get("duration") or 0),
    )
    if str(track.get("max_quality") or "").lower() in ("flac", "ape"):
        score += 5
    return score


def _normalize_source_track(platform: str, track: dict[str, Any]) -> dict[str, Any]:
    item = dict(track)
    item["platform"] = platform
    # 汽水旧记录里按扩展名猜出来的 320K / AAC 一律纠成 unknown
    if platform == "soda":
        item["max_quality"] = _real_quality(
            "soda", str(item.get("max_quality") or "")
        )
    item["candidates"] = []
    item["group_key"] = ""
    item["match_score"] = 0.0
    return item


def _fold_source_tracks(
    rows: list[dict[str, Any]], keyword: str
) -> list[dict[str, Any]]:
    """跨平台同曲折叠成 candidates[]，默认展示打分最高的一条。"""
    for item in rows:
        item["group_key"] = _track_group_key(item)
        item["match_score"] = round(_multi_score(item, keyword), 2)
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in rows:
        key = item["group_key"]
        bucket = groups.setdefault(key, [])
        duration = int(item.get("duration") or 0)
        too_far = any(
            abs(duration - int(other.get("duration") or 0))
            > MULTI_DURATION_TOLERANCE
            for other in bucket
        )
        if bucket and too_far:
            key = f"{key}#{duration}"
            item["group_key"] = key
            groups.setdefault(key, []).append(item)
        else:
            bucket.append(item)
    merged: list[dict[str, Any]] = []
    for items in groups.values():
        items.sort(key=lambda entry: (-entry["match_score"], entry["platform"]))
        main = items[0]
        main["candidates"] = [dict(candidate) for candidate in items[1:]]
        for candidate in main["candidates"]:
            candidate["candidates"] = []
        merged.append(main)
    merged.sort(key=lambda entry: (-entry["match_score"], entry["group_key"]))
    return merged


class MusicManager:
    def __init__(self) -> None:
        self._jobs: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self._providers = {
            "qq": QQMusicProvider(),
            "soda": QishuiProvider(),
            "netease": NeteaseProvider(),
            "kugou": KugouProvider(),
            "kuwo": KuwoProvider(),
        }
        self._worker: asyncio.Task | None = None
        self._flusher: asyncio.Task | None = None
        self._in_flight: dict[str, asyncio.Task] = {}
        self._wake = asyncio.Event()
        self._dirty = False
        # (platform, id, vip) -> (解析时刻, 解析结果)。只缓存分钟级，直链过期就重解析
        self._preview_cache: "OrderedDict[tuple[str, str, bool], tuple[float, dict[str, Any]]]" = (
            OrderedDict()
        )
        self._index = MusicIndex(
            builder=lambda folder: self._iter_meta_records(folder, "*.json")
        )
        self._collections = MusicCollections()
        self._subscriptions = MusicSubscriptions()
        self._load()

    # ------------------------------------------------------------------ 对外查询

    # M2-a：榜单 / 分类歌单入口。只读静态链接表，不碰队列、索引与平台请求；
    # 点开入口仍然走 resolve()，这样 provider 不需要再实现一套浏览逻辑。
    def toplists(self, platform: str = "all") -> dict[str, Any]:
        return browse.toplists(platform)

    def playlist_categories(self, platform: str = "all") -> dict[str, Any]:
        return browse.playlist_categories(platform)

    def category_playlists(
        self, platform: str = "all", category: str = "", limit: int = browse.DEFAULT_LIMIT
    ) -> dict[str, Any]:
        return browse.category_playlists(platform, category, limit)

    def platforms(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "qq",
                "name": PLATFORM_LABELS["qq"],
                "search": True,
                "login_url": PLATFORM_LOGIN_URLS["qq"],
                "note": "搜索匿名可用，下载需要登录",
            },
            {
                "id": "soda",
                "name": PLATFORM_LABELS["soda"],
                "search": True,
                "login_url": PLATFORM_LOGIN_URLS["soda"],
                "note": "支持关键词搜索与分享链接，部分曲目下载需要登录",
            },
            {
                "id": "netease",
                "name": PLATFORM_LABELS["netease"],
                "search": True,
                "login_url": PLATFORM_LOGIN_URLS["netease"],
                "note": "搜索匿名可用，会员曲目下载需要登录",
            },
            {
                "id": "kugou",
                "name": PLATFORM_LABELS["kugou"],
                "search": True,
                "login_url": PLATFORM_LOGIN_URLS["kugou"],
                "note": "搜索匿名可用，匿名只能下 128K 免费曲，会员曲目需要登录",
            },
            {
                "id": "kuwo",
                "name": PLATFORM_LABELS["kuwo"],
                "search": True,
                "login_url": PLATFORM_LOGIN_URLS["kuwo"],
                "note": "搜索匿名可用，匿名只有 128K，无损与会员曲目需要登录",
            },
        ]

    async def login_status(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, provider in self._providers.items():
            try:
                state = await provider.login_state()
            except Exception as exc:  # noqa: BLE001 - 登录态读不到时按未登录展示
                state = {"logged_in": False, "account": "", "error": str(exc)}
            result[name] = state
        return {"platforms": result}

    async def search(
        self, platform: str, keyword: str, page: int = 1, limit: int = 20
    ) -> dict[str, Any]:
        provider = self._provider(platform)
        return await provider.search(keyword, page, limit)

    async def _search_sources(
        self, platform_ids: list[str], keyword: str, page: int, limit: int
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """并发搜多源；单源超时/异常只记进 sources[]，整批不失败。"""

        async def one(platform_id: str):
            try:
                provider = self._provider(platform_id)
                result = await asyncio.wait_for(
                    provider.search(keyword, page, limit),
                    timeout=MULTI_SEARCH_TIMEOUT,
                )
                tracks = result.get("tracks") if isinstance(result, dict) else None
                return platform_id, (tracks if isinstance(tracks, list) else []), ""
            except asyncio.TimeoutError:
                return platform_id, [], f"搜索超时（{MULTI_SEARCH_TIMEOUT:g} 秒）"
            except Exception as exc:  # noqa: BLE001 - 单源失败不拖垮整批
                return platform_id, [], f"{type(exc).__name__}: {exc}"

        outcomes = await asyncio.gather(*(one(pid) for pid in platform_ids))
        rows: list[dict[str, Any]] = []
        sources: list[dict[str, Any]] = []
        for platform_id, tracks, error in outcomes:
            sources.append(
                {
                    "platform": platform_id,
                    "status": "error" if error else "ok",
                    "count": len(tracks),
                    "error": error,
                }
            )
            for track in tracks:
                if isinstance(track, dict):
                    rows.append(_normalize_source_track(platform_id, track))
        return rows, sources

    async def search_multi(
        self,
        platforms: Iterable[str] | None,
        keyword: str,
        page: int = 1,
        limit: int = 30,
    ) -> dict[str, Any]:
        """一次搜多个平台，结果按匹配度合并、跨平台同曲折叠成 candidates[]。"""
        keyword = str(keyword or "").strip()
        if not keyword:
            return {
                "platform": "all",
                "keyword": "",
                "page": page,
                "total": 0,
                "tracks": [],
                "notice": "",
                "sources": [],
            }
        ids = list(
            dict.fromkeys(
                str(item) for item in (platforms or MULTI_DEFAULT_PLATFORMS)
            )
        )
        rows, sources = await self._search_sources(ids, keyword, page, limit)
        tracks = _fold_source_tracks(rows, keyword)
        failed = [item for item in sources if item["status"] == "error"]
        notice = ""
        if failed:
            names = "、".join(
                PLATFORM_LABELS.get(item["platform"], item["platform"])
                for item in failed
            )
            notice = f"{len(sources) - len(failed)}/{len(sources)} 源返回结果，{names} 暂不可用"
        return {
            "platform": "all",
            "keyword": keyword,
            "page": page,
            "total": len(tracks),
            "tracks": tracks,
            "notice": notice,
            "sources": sources,
        }

    async def switch_source(
        self,
        platform: str,
        name: str,
        artist: str = "",
        duration: int = 0,
        target: str = "",
    ) -> dict[str, Any]:
        """在其它平台（或指定 target）找同曲候选，供行内「换源」展开。"""
        name = str(name or "").strip()
        ids = (
            [target]
            if target
            else [item for item in MULTI_DEFAULT_PLATFORMS if item != platform]
        )
        if not name:
            return {
                "platform": platform,
                "name": "",
                "artist": artist,
                "target": target,
                "total": 0,
                "candidates": [],
                "sources": [],
            }
        rows, sources = await self._search_sources(ids, name, 1, 20)
        wanted = _comparable(name)
        candidates: list[dict[str, Any]] = []
        for item in rows:
            if _comparable(item.get("title")) != wanted:
                continue
            item_duration = int(item.get("duration") or 0)
            if (
                duration
                and item_duration
                and abs(item_duration - int(duration)) > MULTI_DURATION_TOLERANCE
            ):
                continue
            item["group_key"] = _track_group_key(item)
            item["match_score"] = round(_multi_score(item, name), 2)
            candidates.append(item)
        candidates.sort(key=lambda entry: (-entry["match_score"], entry["platform"]))
        return {
            "platform": platform,
            "name": name,
            "artist": artist,
            "target": target,
            "total": len(candidates),
            "candidates": candidates,
            "sources": sources,
        }

    async def resolve(self, platform: str, url: str) -> dict[str, Any]:
        provider = self._provider(platform)
        return await provider.resolve(url)

    async def login(self, platform: str) -> dict[str, Any]:
        self._provider(platform)
        from api.services.link_download import link_download_manager

        try:
            return await link_download_manager.open_browser(PLATFORM_LOGIN_URLS[platform])
        except Exception as exc:  # noqa: BLE001
            raise MusicError(
                "无法打开登录窗口",
                detail="请稍后重试，或确认系统允许打开浏览器窗口。",
                status_code=502,
            ) from exc

    def list_jobs(self) -> dict[str, Any]:
        self.start()
        jobs = sorted(
            (self._public(job) for job in self._jobs.values()),
            key=lambda item: item.get("created_at") or "",
            reverse=True,
        )
        return {"jobs": jobs}

    def library(self) -> dict[str, Any]:
        """已落盘的音乐，同时给出按歌手与按平台两种分组。

        以磁盘上的成品文件为准：任务记录被清理、或换了一批记录，已经下好的歌
        仍然留在这里；同一歌手放在同一目录，正好就是界面上要展开的分组。
        平台分组按成品所在的一级目录归并，前端默认按平台查看。

        M0：优先读本地增量索引；索引缺失 / 损坏 / 版本漂移时回落原有 glob
        扫描。两条路径共用下面的分组逻辑，响应结构逐字段不变。
        """
        records = self._index.records() if self._index is not None else None
        if records is None:
            records = self._iter_meta_records()
        return self._library_from_records(records)

    def _library_uncached(self) -> dict[str, Any]:
        """强制走磁盘扫描：既是降级路径，也是离线断言的对照实现。"""
        return self._library_from_records(self._iter_meta_records())

    # ------------------------------------------------------------------ 本地歌单（M2-b）

    def _library_by_path(self) -> dict[str, dict[str, Any]]:
        """以歌单口径（相对 posix 路径）建一份曲库索引。

        ``library()`` 在 Windows 下给出反斜杠，这里统一成正斜杠；``id`` 保持
        曲库原值不变，否则播放器按 id 比对曲库会误判「曲目已不在」。
        """
        by_path: dict[str, dict[str, Any]] = {}
        for group in self.library().get("groups", []):
            for track in group.get("tracks", []):
                key = _path_key(track.get("path"))
                if not key:
                    continue
                item = dict(track)
                item["path"] = key
                by_path[key] = item
        return by_path

    def _recovery_candidates(
        self, missing_path: str, library_tracks: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """只从本地已有成品里找同曲替代，不发任何平台请求（B2）。

        曲目被删后只剩路径：歌名取文件名、歌手取上一级目录名，与
        ``_iter_meta_records()`` 无元数据时的兜底口径一致。
        """
        node = PurePosixPath(missing_path)
        wanted_title = _comparable(node.stem)
        wanted_artist = _comparable(_main_artist(node.parent.name))
        candidates: list[dict[str, Any]] = []
        for track in library_tracks:
            if str(track.get("path") or "") == missing_path:
                continue
            if _comparable(str(track.get("title") or "")) != wanted_title:
                continue
            if wanted_artist and _comparable(
                _main_artist(track.get("artist"))
            ) != wanted_artist:
                continue
            candidates.append(dict(track))
        candidates.sort(
            key=lambda item: (
                0 if str(item.get("quality") or "").lower() in ("flac", "ape") else 1,
                -int(item.get("size") or 0),
                str(item.get("path") or ""),
            )
        )
        return candidates[:5]

    def _enrich_collection(
        self,
        item: dict[str, Any],
        by_path: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """把「路径列表」补成可直接渲染的曲目行，缺文件的标 missing。"""
        paths_value = list(item.get("tracks") or [])
        if by_path is None:
            by_path = self._library_by_path() if paths_value else {}
        all_tracks = list(by_path.values())
        tracks: list[dict[str, Any]] = []
        missing_count = 0
        for key in paths_value:
            found = by_path.get(key)
            if found is not None:
                entry = dict(found)
                entry["missing"] = False
                entry["recovery"] = []
            else:
                missing_count += 1
                node = PurePosixPath(key)
                entry = {
                    "id": key,
                    "path": key,
                    "missing": True,
                    "title": node.stem,
                    "artist": node.parent.name,
                    "album": "",
                    "platform": "",
                    "platform_label": "",
                    "duration": 0,
                    "quality": "",
                    "ext": node.suffix.lstrip(".").lower(),
                    "bitrate": 0,
                    "size": 0,
                    "media_path": "",
                    "cover": "",
                    "cover_path": "",
                    "has_cover": False,
                    "has_lyrics": False,
                    "collected_at": "",
                    "url": "",
                    "recovery": self._recovery_candidates(key, all_tracks),
                }
            tracks.append(entry)
        return {
            "collection_id": str(item.get("collection_id") or ""),
            "name": str(item.get("name") or ""),
            "created_at": str(item.get("created_at") or ""),
            "count": len(tracks),
            "missing_count": missing_count,
            "tracks": tracks,
        }

    def _enriched_by_id(self, collection_id: str) -> dict[str, Any]:
        for item in self._collections.all():
            if item["collection_id"] == str(collection_id or ""):
                return self._enrich_collection(item)
        raise MusicError("歌单不存在或已被删除", status_code=404)

    def collections(self) -> dict[str, Any]:
        """本地歌单列表；曲目行带 missing 标记与本地换源候选。"""
        by_path = self._library_by_path()
        enriched = [
            self._enrich_collection(item, by_path)
            for item in self._collections.all()
        ]
        return {"collections": enriched, "total": len(enriched)}

    def collection_create(self, name: str) -> dict[str, Any]:
        """新建空歌单；返回补完字段后的单个歌单。"""
        item = self._collections.create(name)
        return {"collection": self._enrich_collection(item, {})}

    def collection_update(
        self,
        collection_id: str,
        *,
        name: str | None = None,
        add_paths: Iterable[str] = (),
        remove_paths: Iterable[str] = (),
        replace: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """改名 / 加歌 / 移出 / 换源恢复，一次请求只落一次盘序列。

        先把所有入参校验完再动存储，避免「改名成功但加歌失败」的半截状态；
        加入与换源的目标必须是当前音乐库里的真实成品，不能写进凭空路径。
        """
        cleaned_add = [_path_key(raw) for raw in add_paths]
        cleaned_remove = [_path_key(raw) for raw in remove_paths]
        old_key = _path_key(replace.get("from")) if isinstance(replace, dict) else ""
        new_key = _path_key(replace.get("to")) if isinstance(replace, dict) else ""

        by_path = (
            self._library_by_path() if cleaned_add or replace is not None else None
        )
        if any(not key for key in cleaned_add):
            raise MusicError("曲目路径无效")
        if by_path is not None:
            for key in cleaned_add:
                if key not in by_path:
                    raise MusicError("只能加入音乐库里已有的成品")
        if replace is not None:
            if not old_key or not new_key or new_key not in (by_path or {}):
                raise MusicError("只能从音乐库里已有的成品中换源恢复")

        if name is not None:
            self._collections.rename(collection_id, name)
        if cleaned_add:
            self._collections.add(collection_id, cleaned_add)
        if cleaned_remove:
            self._collections.remove(collection_id, cleaned_remove)
        if replace is not None:
            self._collections.replace(collection_id, old_key, new_key)
        return {"collection": self._enriched_by_id(collection_id)}

    def collection_delete(self, collection_id: str) -> dict[str, Any]:
        """删除歌单本身，不动任何音频成品与 sidecar 文件（B6）。"""
        return self._collections.delete(collection_id)

    def export_collection(self, collection_id: str, fmt: str = "m3u8") -> tuple[str, bytes, str]:
        """导出本地歌单为 ``.m3u8`` 或 ``.zip``（音频 + 歌词 + m3u8）。"""
        collection = self._enriched_by_id(collection_id)
        if collection is None:
            raise MusicError("歌单不存在或已被删除", status_code=404)
        name = _safe_name(str(collection.get("name") or "playlist"), "playlist")
        items = [
            item
            for item in (collection.get("tracks") or collection.get("items") or [])
            if not item.get("missing")
        ]
        mode = str(fmt or "m3u8").strip().lower()
        if mode == "zip":
            buf = io.BytesIO()
            m3u_lines = ["#EXTM3U"]
            used_names: set[str] = set()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
                for item in items:
                    rel = str(item.get("path") or "").strip()
                    if not rel:
                        continue
                    audio_file = paths.DATA_HOME / rel
                    if not audio_file.is_file():
                        continue
                    base_name = audio_file.name
                    if base_name in used_names:
                        base_name = f"{audio_file.stem}_{len(used_names)}{audio_file.suffix}"
                    used_names.add(base_name)
                    zf.write(audio_file, arcname=base_name)
                    lrc_file = audio_file.with_suffix(".lrc")
                    if lrc_file.is_file():
                        zf.write(lrc_file, arcname=f"{Path(base_name).stem}.lrc")
                    dur = int(item.get("duration") or -1)
                    artist = str(item.get("artist") or "").strip()
                    title = str(item.get("title") or audio_file.stem).strip()
                    label = f"{artist} - {title}" if artist else title
                    m3u_lines.append(f"#EXTINF:{dur},{label}")
                    m3u_lines.append(base_name)
                zf.writestr("playlist.m3u8", "\n".join(m3u_lines) + "\n")
            return f"{name}.zip", buf.getvalue(), "application/zip"

        lines = ["#EXTM3U"]
        for item in items:
            rel = str(item.get("path") or "").strip()
            if not rel:
                continue
            dur = int(item.get("duration") or -1)
            artist = str(item.get("artist") or "").strip()
            title = str(item.get("title") or Path(rel).stem).strip()
            label = f"{artist} - {title}" if artist else title
            lines.append(f"#EXTINF:{dur},{label}")
            lines.append(str((paths.DATA_HOME / rel)))
        return (
            f"{name}.m3u8",
            ("\n".join(lines) + "\n").encode("utf-8"),
            "application/vnd.apple.mpegurl; charset=utf-8",
        )

    def batch_embed_metadata(self, rel_paths: Iterable[str]) -> dict[str, Any]:
        """对已有曲库文件手动补写元数据（歌词/封面/标签），忽略自动开关。"""
        updated = 0
        skipped = 0
        failed: list[dict[str, str]] = []
        root = _music_root().resolve()
        for rel in rel_paths:
            clean = str(rel or "").strip()
            if not clean:
                continue
            audio = (paths.DATA_HOME / clean).resolve()
            if not audio.is_file() or (root not in audio.parents and audio != root):
                failed.append({"path": clean, "reason": "文件不存在或不在音乐目录内"})
                continue
            meta_file = audio.with_suffix(".json")
            meta = _read_meta(meta_file) or {}
            lyrics_doc = lyrics_lib.read_document(audio)
            lyrics_text = str(lyrics_doc.get("plain") or "").strip() if lyrics_doc else ""
            cover = _cover_beside(audio)
            tags = {
                "title": meta.get("title") or audio.stem,
                "artist": meta.get("artist") or "",
                "album": meta.get("album") or "",
                "lyrics": lyrics_text,
            }
            outcome = embed_lib.apply(audio, tags, cover, force=True)
            if outcome.get("applied"):
                meta["embedded"] = True
                meta["size"] = int(outcome.get("size") or audio.stat().st_size)
                try:
                    meta_file.write_text(
                        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                except OSError:
                    pass
                self._index.invalidate_dir(audio.parent)
                updated += 1
            elif outcome.get("reason") == "unsupported":
                skipped += 1
            else:
                failed.append({"path": clean, "reason": str(outcome.get("reason") or "embed-failed")})
        return {"updated": updated, "skipped": skipped, "failed": failed}

    def transcode_tracks(
        self,
        rel_paths: Iterable[str],
        *,
        target_format: str = "mp3",
        bitrate: str = "320k",
    ) -> dict[str, Any]:
        """将曲库音轨转码为 mp3/m4a，生成同目录新文件并同步索引与旁路歌词/封面。"""
        fmt = str(target_format or "mp3").strip().lower()
        if fmt not in ("mp3", "m4a"):
            raise MusicError(f"不支持的目标格式：{fmt}")
        ffmpeg = embed_lib._detect("ffmpeg")  # noqa: PLC2701
        if not ffmpeg:
            raise MusicError("未检测到 ffmpeg，无法执行转码")
        converted = 0
        skipped = 0
        failed: list[dict[str, str]] = []
        root = _music_root().resolve()
        codec_args = (
            ["-c:a", "libmp3lame", "-b:a", bitrate or "320k", "-id3v2_version", "3"]
            if fmt == "mp3"
            else ["-c:a", "aac", "-b:a", bitrate or "256k", "-movflags", "+faststart"]
        )
        for rel in rel_paths:
            clean = str(rel or "").strip()
            if not clean:
                continue
            src = (paths.DATA_HOME / clean).resolve()
            if not src.is_file() or (root not in src.parents and src != root):
                failed.append({"path": clean, "reason": "文件不存在或不在音乐目录内"})
                continue
            dst = src.with_suffix(f".{fmt}")
            if dst.resolve() == src:
                skipped += 1
                continue
            cmd = [
                str(ffmpeg),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(src),
                "-vn",
                *codec_args,
                str(dst),
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=120)
                if proc.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
                    failed.append({"path": clean, "reason": "转码失败"})
                    continue
                meta = _read_meta(src.with_suffix(".json")) or {}
                new_meta = dict(meta)
                new_meta["path"] = _relative(dst)
                new_meta["ext"] = fmt
                new_meta["quality"] = fmt.upper()
                new_meta["size"] = dst.stat().st_size
                dst.with_suffix(".json").write_text(
                    json.dumps(new_meta, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                self._index.invalidate_dir(dst.parent)
                converted += 1
            except Exception as exc:  # noqa: BLE001
                failed.append({"path": clean, "reason": f"{type(exc).__name__}"})
        return {"converted": converted, "skipped": skipped, "failed": failed}

    # ------------------------------------------------------------------ 歌单订阅追更

    def list_subscriptions(self) -> dict[str, Any]:
        return {"items": self._subscriptions.all()}

    async def create_subscription(
        self,
        *,
        platform: str,
        url: str,
        title: str = "",
        quality: str = "auto",
        known_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        self._provider(platform)
        return self._subscriptions.create(
            platform=platform,
            url=url,
            title=title,
            quality=quality,
            known_ids=known_ids,
        )

    def delete_subscription(self, sub_id: str) -> dict[str, Any]:
        return self._subscriptions.delete(sub_id)

    async def sync_subscription(self, sub_id: str) -> dict[str, Any]:
        sub = self._subscriptions.get(sub_id)
        platform = sub["platform"]
        resolved = await self.resolve(platform, sub["url"])
        tracks = list(resolved.get("tracks") or [])
        known = set(str(x) for x in (sub.get("known_ids") or []))
        new_tracks: list[dict[str, Any]] = []
        all_ids: list[str] = []
        for track in tracks:
            tid = str(track.get("songmid") or track.get("id") or "")
            if not tid:
                continue
            all_ids.append(tid)
            if tid not in known:
                new_tracks.append(track)
        enqueued_jobs: list[dict[str, Any]] = []
        if new_tracks:
            res = await self.enqueue(platform, sub.get("quality") or "auto", new_tracks)
            enqueued_jobs = list(res.get("jobs") or [])
        updated = self._subscriptions.mark_synced(
            sub_id,
            known_ids=all_ids,
            added=len(new_tracks),
            title=str(resolved.get("title") or ""),
        )
        return {"subscription": updated, "added": len(new_tracks), "jobs": enqueued_jobs}

    def _iter_meta_records(
        self, base: Path | None = None, pattern: str = "*/*/*.json"
    ) -> list[dict[str, Any]]:
        """扫描带 .json 的成品，产出与索引同构的 (track, 分组键) 记录。"""
        root = base if base is not None else _music_root()
        records: list[dict[str, Any]] = []
        if not root.is_dir():
            return records
        label_to_id = {label: key for key, label in PLATFORM_LABELS.items()}
        for meta_path in sorted(root.glob(pattern)):
            # M2-c1：新增的 <stem>.lyrics.json 也是 *.json，不能被当成曲目元数据
            if meta_path.name.endswith(lyrics_lib.LYRICS_SUFFIX):
                continue
            audio = _audio_beside(meta_path)
            if audio is None:
                continue
            meta = _read_meta(meta_path)
            folder = meta_path.parent
            platform_label = folder.parent.name
            artist = folder.name
            cover = _cover_beside(meta_path)
            audio_rel = _relative(audio)
            platform_id = str(
                meta.get("platform") or label_to_id.get(platform_label, "")
            )
            quality = _real_quality(platform_id, str(meta.get("quality") or ""))
            records.append(
                {
                    "track": {
                        "id": audio_rel,
                        "platform": platform_id,
                        "platform_label": platform_label,
                        "title": str(meta.get("title") or meta_path.stem),
                        "artist": str(meta.get("artist") or artist),
                        "album": str(meta.get("album") or ""),
                        "duration": int(meta.get("duration") or 0),
                        "quality": quality,
                        "ext": audio.suffix.lstrip(".").lower(),
                        "bitrate": int(meta.get("bitrate") or 0),
                        "size": audio.stat().st_size,
                        "path": audio_rel,
                        "media_path": _data_relative(audio),
                        "url": str(meta.get("source_url") or ""),
                        "cover": str(meta.get("cover") or ""),
                        "cover_path": _data_relative(cover),
                        "has_cover": cover is not None,
                        "has_lyrics": meta_path.with_name(
                            f"{meta_path.stem}.lrc"
                        ).is_file(),
                        "collected_at": str(
                            meta.get("collected_at") or _file_time(audio)
                        ),
                    },
                    "artist": artist,
                    "folder_rel": _relative(folder),
                    "parent_rel": _relative(folder.parent),
                }
            )
        records.sort(key=lambda item: (item["folder_rel"], item["track"]["path"]))
        return records

    def _library_from_records(
        self, records: list[dict[str, Any]]
    ) -> dict[str, Any]:
        artist_groups: dict[str, dict[str, Any]] = {}
        platform_groups: dict[str, dict[str, Any]] = {}
        seen: set[str] = set()

        def add(
            track: dict[str, Any], artist: str, folder_rel: str, parent_rel: str
        ) -> None:
            if track["path"] in seen:
                return
            seen.add(track["path"])
            group = artist_groups.get(artist)
            if group is None:
                group = {
                    "artist": artist,
                    "path": folder_rel,
                    "count": 0,
                    "size": 0,
                    "tracks": [],
                }
                artist_groups[artist] = group
            group["count"] += 1
            group["size"] += track["size"]
            group["tracks"].append(track)

            platform_label = track["platform_label"] or track["platform"] or "其他"
            platform_group = platform_groups.get(platform_label)
            if platform_group is None:
                platform_group = {
                    "platform": track["platform"],
                    "platform_label": platform_label,
                    "path": parent_rel,
                    "count": 0,
                    "size": 0,
                    "tracks": [],
                }
                platform_groups[platform_label] = platform_group
            platform_group["count"] += 1
            platform_group["size"] += track["size"]
            platform_group["tracks"].append(track)

        for record in records:
            add(
                record["track"],
                record["artist"],
                record["folder_rel"],
                record["parent_rel"],
            )

        # 没有元数据文件的历史成品（或元数据写失败）也能出现在列表里
        for job in self._jobs.values():
            if job.get("status") != "completed":
                continue
            rel = str(job.get("path") or "")
            if not rel or rel in seen:
                continue
            audio = paths.DATA_HOME / rel
            if not audio.is_file() or audio.suffix.lower() not in _AUDIO_SUFFIXES:
                continue
            primary = str(job.get("artist") or "").split(" / ")[0].strip()
            artist = _safe_name(primary, "未知歌手")
            folder = audio.parent
            add(
                {
                    "id": rel,
                    "platform": str(job.get("platform") or ""),
                    "platform_label": PLATFORM_LABELS.get(
                        str(job.get("platform") or ""), folder.parent.name
                    ),
                    "title": str(job.get("title") or audio.stem),
                    "artist": str(job.get("artist") or artist),
                    "album": str(job.get("album") or ""),
                    "duration": int(job.get("duration") or 0),
                    "quality": _real_quality(
                        str(job.get("platform") or ""), str(job.get("quality") or "")
                    ),
                    "ext": audio.suffix.lstrip(".").lower(),
                    "bitrate": int(job.get("bitrate") or 0),
                    "size": audio.stat().st_size,
                    "path": rel,
                    "media_path": _data_relative(audio),
                    "url": "",
                    "cover": "",
                    "cover_path": "",
                    "has_cover": False,
                    "has_lyrics": bool(job.get("has_lyrics")),
                    "collected_at": str(job.get("finished_at") or _file_time(audio)),
                },
                artist,
                _relative(folder),
                _relative(folder.parent),
            )

        artist_items = list(artist_groups.values())
        platform_items = list(platform_groups.values())
        for group in artist_items + platform_items:
            group["tracks"].sort(
                key=lambda track: track.get("collected_at") or "", reverse=True
            )
        artist_items.sort(key=lambda group: (-group["count"], group["artist"]))
        platform_items.sort(key=lambda group: (-group["count"], group["platform_label"]))
        return {
            "total": sum(group["count"] for group in artist_items),
            "size": sum(group["size"] for group in artist_items),
            "groups": artist_items,
            "platform_groups": platform_items,
        }

    # ------------------------------------------------------------------ 删除成品

    def delete_tracks(self, paths_value: list[str]) -> dict[str, Any]:
        """删除曲库里的成品，连同它的附属文件。

        删除粒度是「一首歌的一整套落盘文件」：音频、``.lrc``、``.lyrics.json``、
        元数据 ``.json`` 与 ``<stem>-cover.*`` 一起删；同时让所属目录的索引失效，
        并从所有本地歌单里摘掉这条路径。返回逐条失败原因，个别文件被占用不能
        让其余选中项一起失败。
        """
        root = _music_root().resolve()
        deleted = 0
        failed: list[dict[str, str]] = []
        removed_keys: list[str] = []
        seen: set[str] = set()

        for raw in list(paths_value)[:MAX_DELETE_TRACKS]:
            rel = str(raw or "").strip().replace("\\", "/").lstrip("/")
            if not rel or rel in seen:
                continue
            seen.add(rel)
            candidate = (paths.DATA_HOME / rel).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                failed.append({"path": rel, "reason": "路径不在音乐目录内"})
                continue
            if not candidate.is_file():
                failed.append({"path": rel, "reason": "文件不存在，可能已被移动或删除"})
                continue
            if candidate.suffix.lower() not in _AUDIO_SUFFIXES:
                failed.append({"path": rel, "reason": "不是音频文件"})
                continue
            # 播放器/杀毒软件可能短暂持有句柄；退避重试后仍失败才记为该条失败
            last_error: OSError | None = None
            for attempt in range(3):
                try:
                    candidate.unlink()
                    last_error = None
                    break
                except OSError as exc:
                    last_error = exc
                    if isinstance(exc, PermissionError) and attempt < 2:
                        time.sleep(0.15 * (attempt + 1))
                    else:
                        break
            if last_error is not None:
                failed.append({"path": rel, "reason": _delete_error_reason(last_error)})
                continue

            # 歌词、统一歌词文档、元数据与封面都是这首曲子的附属文件
            for suffix in (".lrc", ".lyrics.json", ".json"):
                candidate.with_suffix(suffix).unlink(missing_ok=True)
            for suffix in _COVER_SUFFIXES:
                candidate.with_name(f"{candidate.stem}-cover{suffix}").unlink(
                    missing_ok=True
                )

            if self._index is not None:
                self._index.invalidate_dir(candidate.parent)
            _prune_empty_dirs(candidate.parent, root)
            removed_keys.append(_relative(candidate))
            deleted += 1

        changed = self._collections.remove_paths(removed_keys) if removed_keys else 0
        return {
            "deleted": deleted,
            "failed": failed,
            "collections_changed": changed,
        }

    # ------------------------------------------------------------------ 任务入队

    async def enqueue(
        self, platform: str, quality: str, tracks: Iterable[dict[str, Any]]
    ) -> dict[str, Any]:
        provider = self._provider(platform)
        items = [dict(raw or {}) for raw in tracks]
        quality_option = quality if quality in ("auto", "flac", "mp3_320", "mp3_128") else "auto"
        if any(track.get("vip") for track in items):
            try:
                state = await provider.login_state()
            except Exception:  # noqa: BLE001 - 登录态读不到时按未登录处理
                state = {}
            if not state.get("logged_in"):
                items = [track for track in items if not track.get("vip")]
                if not items:
                    raise MusicError(
                        "会员曲目需要先登录",
                        detail=(
                            f"请先在「{PLATFORM_LABELS.get(platform, platform)}」账号卡里登录，"
                            "再重新获取并下载会员曲目。"
                        ),
                        status_code=401,
                    )
        created: list[dict[str, Any]] = []
        for track in items:
            if platform == "soda":
                track = provider.hydrate(track)
            else:
                song_mid = str(track.get("songmid") or track.get("id") or "")
                if not song_mid:
                    continue
                track["songmid"] = song_mid
                if not track.get("url"):
                    track["url"] = _SONG_URLS.get(platform, _SONG_URLS["qq"]).format(song_mid)
            key = self._dedupe_key(platform, track)
            existing = self._find(key)
            if existing and (
                existing["status"] in ("waiting", "downloading")
                or (
                    existing["status"] == "completed"
                    and existing.get("path")
                    and (paths.DATA_HOME / existing["path"]).exists()
                )
            ):
                created.append(self._public(existing))
                continue
            job = self._new_job(platform, quality_option, track, key)
            self._jobs[job["id"]] = job
            created.append(self._public(job))
        self._dirty = True
        self._flush()
        if created:
            self.start()
            self._wake.set()
        return {"jobs": created}

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise MusicError("任务不存在或已被删除", status_code=404)
        if job["status"] == "waiting":
            job["status"] = "cancelled"
            job["finished_at"] = _now()
            self._dirty = True
            self._flush()
        elif job["status"] == "downloading":
            job["_cancel"] = True
        return self._public(job)

    def dismiss(self, job_id: str) -> dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise MusicError("任务不存在或已被删除", status_code=404)
        if job["status"] == "downloading":
            raise MusicError("正在下载，请先取消再移除")
        self._jobs.pop(job_id, None)
        self._dirty = True
        self._flush()
        return {"status": "ok", "job_id": job_id}

    def retry_job(self, job_id: str) -> dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise MusicError("任务不存在或已被删除", status_code=404)
        if job["status"] in ("waiting", "downloading"):
            return self._public(job)
        job["status"] = "waiting"
        job["progress"] = 0.0
        job["downloaded"] = 0
        job["speed"] = 0
        job["error"] = ""
        job["detail"] = ""
        job["finished_at"] = None
        job["_cancel"] = False
        self._dirty = True
        self._flush()
        self.start()
        self._wake.set()
        return self._public(job)

    def retry_failed(self) -> dict[str, Any]:
        retried: list[dict[str, Any]] = []
        for job in self._jobs.values():
            if job["status"] == "failed":
                job["status"] = "waiting"
                job["progress"] = 0.0
                job["downloaded"] = 0
                job["speed"] = 0
                job["error"] = ""
                job["detail"] = ""
                job["finished_at"] = None
                job["_cancel"] = False
                retried.append(self._public(job))
        if retried:
            self._dirty = True
            self._flush()
            self.start()
            self._wake.set()
        return {"jobs": retried}

    def clear_finished(self) -> int:
        removed = [
            job_id
            for job_id, job in self._jobs.items()
            if job["status"] in ("completed", "failed", "cancelled")
        ]
        for job_id in removed:
            self._jobs.pop(job_id, None)
        if removed:
            self._dirty = True
            self._flush()
        return len(removed)

    def open_folder(self, path: str = "") -> dict[str, Any]:
        target = _music_root()
        if path:
            candidate = paths.DATA_HOME / path
            if candidate.exists():
                target = candidate
        try:
            # 定位到某首成品时 target 是文件：对已存在的文件 mkdir 会抛 FileExistsError
            if not target.exists():
                target.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                if target.is_file():
                    subprocess.Popen(["explorer", "/select,", str(target)])
                else:
                    os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                if target.is_file():
                    subprocess.Popen(["open", "-R", str(target)])
                else:
                    subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
        except OSError as exc:
            raise MusicError("无法打开目录", detail=str(exc), status_code=500) from exc
        return {"status": "ok", "path": str(target)}

    def read_lyrics(self, path: str, format: str = "lrc") -> dict[str, Any]:
        """读取成品旁边的歌词；默认返回原有 ``{filename, content}``。

        ``format="json"`` 时返回统一文档（逐字 / 译文 / 罗马音）。没有
        ``<stem>.lyrics.json`` 的历史成品会从 ``.lrc`` 现场转换，不落盘也不 404；
        文档损坏同样回落。``content`` 始终保留，供下载分支复用。
        """
        raw = str(path or "").strip()
        if not raw:
            raise MusicError("缺少曲目路径")
        root = _music_root().resolve()
        candidate = (paths.DATA_HOME / raw).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise MusicError("曲目不在音乐目录内", status_code=400) from exc
        if not candidate.is_file():
            raise MusicError("曲目文件不存在", status_code=404)
        lrc = candidate.with_suffix(".lrc")
        if not lrc.is_file():
            raise MusicError("这首歌没有歌词", status_code=404)
        try:
            content = lrc.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise MusicError("歌词读取失败", detail=str(exc), status_code=500) from exc
        if format != "json":
            return {"filename": lrc.name, "content": content}

        doc_path = candidate.with_name(f"{candidate.stem}{lyrics_lib.LYRICS_SUFFIX}")
        document = lyrics_lib.read_document(doc_path)
        if document is None:
            document = lyrics_lib.build_document(content)
            source = "lrc-fallback"
            filename = lrc.name
        else:
            source = str(document.get("source") or "lrc")
            filename = doc_path.name
        return {
            "filename": filename,
            "content": content,
            "format": "json",
            "schema_version": document["schema_version"],
            "source": source,
            "has_word_timing": bool(document["has_word_timing"]),
            "lines": document["lines"],
        }

    async def cover(self, url: str) -> tuple[bytes, str]:
        target = (url or "").strip()
        if not target.startswith(("http://", "https://")):
            raise MusicError("封面地址无效")
        cache_dir = paths.RUNTIME_DIR / "music_covers"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / f"{hashlib.sha1(target.encode()).hexdigest()}.img"
        if cache_file.is_file():
            return cache_file.read_bytes(), _image_type(cache_file)
        try:
            async with httpx.AsyncClient(
                timeout=15.0, follow_redirects=True, trust_env=False
            ) as client:
                response = await client.get(
                    target,
                    headers={
                        "User-Agent": "Mozilla/5.0",
                        "Referer": _cover_referer(target),
                    },
                )
                response.raise_for_status()
                content = response.content
        except httpx.HTTPError as exc:
            raise MusicError("封面拉取失败", detail=str(exc), status_code=502) from exc
        if not content or len(content) > COVER_CACHE_LIMIT:
            raise MusicError("封面内容异常", status_code=502)
        cache_file.write_bytes(content)
        return content, _image_type(cache_file, response.headers.get("content-type", ""))

    # ------------------------------------------------------------------ 试听

    async def preview(
        self,
        platform: str,
        track_id: str,
        *,
        vip: bool = False,
        duration: int = 0,
    ) -> dict[str, Any]:
        """解析试听直链，**不落盘、不进队列、不写索引**。

        返回 ``{url, headers, clip, seconds, quality, size}``。``clip`` 是「这首只能
        听到片段」的诚实标注：平台自己说只给片段（网易云 freeTrialInfo、汽水分享页
        的试听区间、会员曲）就照它；平台不说时，用 ``Range: bytes=0-0`` 问出上游总
        字节数，再和「按时长算出来的最小可能字节数」比一次，只有确定更短才标片段。
        """
        provider = self._provider(platform)
        ident = str(track_id or "").strip()
        if not ident:
            raise MusicError("缺少曲目标识", detail="请重新搜索后再点播放。")
        key = (platform, ident, bool(vip))
        now = time.monotonic()
        cached = self._preview_cache.get(key)
        if cached is not None and now - cached[0] < PREVIEW_TTL:
            self._preview_cache.move_to_end(key)
            return dict(cached[1])

        track = {
            "id": ident,
            "songmid": ident,
            "platform": platform,
            "title": "",
            "artist": "",
            "album": "",
            "vip": bool(vip),
            "duration": int(duration or 0),
            "url": "",
            "media_url": "",
            "headers": {},
            "size": 0,
        }
        resolved = await provider.preview_url(track)
        clip = bool(resolved.get("clip"))
        seconds = max(0, int(resolved.get("seconds") or 0))
        size = 0
        if not clip:
            size = await probe_stream_size(
                str(resolved.get("url") or ""), resolved.get("headers")
            )
            if size > 0 and duration > 0:
                floor = int(duration) * PREVIEW_BYTES_PER_SECOND_FLOOR * PREVIEW_CLIP_RATIO
                if size < floor:
                    clip = True
        result = {
            "url": str(resolved.get("url") or ""),
            "headers": dict(resolved.get("headers") or {}),
            "clip": clip,
            "seconds": seconds,
            "quality": str(resolved.get("quality") or ""),
            "size": size,
        }
        self._preview_cache[key] = (now, result)
        self._preview_cache.move_to_end(key)
        while len(self._preview_cache) > PREVIEW_CACHE_LIMIT:
            self._preview_cache.popitem(last=False)
        return dict(result)

    def forget_preview(self, platform: str, track_id: str, vip: bool = False) -> None:
        """直链过期（上游 4xx）时丢掉缓存，下一次点播放会重新解析。"""
        self._preview_cache.pop((platform, str(track_id or "").strip(), bool(vip)), None)

    # ------------------------------------------------------------------ 生命周期

    def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run_worker())
        if self._flusher is None or self._flusher.done():
            self._flusher = asyncio.create_task(self._flush_loop())

    async def shutdown(self) -> None:
        for job in self._jobs.values():
            if job["status"] == "downloading":
                job["_cancel"] = True
        pending = [
            task
            for task in (self._worker, self._flusher, *self._in_flight.values())
            if task is not None and not task.done()
        ]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending, timeout=5)
        self._in_flight.clear()
        self._flush()

    def _provider(self, platform: str):
        provider = self._providers.get(platform)
        if provider is None:
            raise MusicError(f"暂不支持的音乐平台：{platform}")
        return provider

    async def _run_job(self, job: dict[str, Any]) -> None:
        try:
            await self._process(job)
        finally:
            self._in_flight.pop(job["id"], None)
            self._wake.set()

    async def _run_worker(self) -> None:
        while True:
            limit = max(1, music_settings.max_concurrency)
            started_any = False
            while len(self._in_flight) < limit:
                job = self._next_waiting()
                if job is None:
                    break
                job["status"] = "downloading"
                task = asyncio.create_task(self._run_job(job))
                self._in_flight[job["id"]] = task
                started_any = True
            if not started_any or len(self._in_flight) >= limit:
                self._wake.clear()
                if len(self._in_flight) < limit and self._next_waiting() is not None:
                    continue
                try:
                    await self._wake.wait()
                except asyncio.CancelledError:
                    raise

    def _next_waiting(self) -> dict[str, Any] | None:
        for job in self._jobs.values():
            if job["status"] == "waiting" and job["id"] not in self._in_flight:
                return job
        return None

    async def _process(self, job: dict[str, Any]) -> None:
        platform = job["platform"]
        provider = self._provider(platform)
        job["status"] = "downloading"
        job["started_at"] = _now()
        job["progress"] = 0.0
        job["error"] = ""
        self._dirty = True
        self._flush()

        track = job["source"]
        artist = str(track.get("artist") or "").split(" / ")[0].strip() or "未知歌手"
        title = str(track.get("title") or "").strip() or "未命名"
        if music_settings.filename_template == "flat_dash":
            target_dir = _music_root() / PLATFORM_LABELS[platform]
            stem = _safe_name(f"{artist} - {title}", "未命名")
        else:
            target_dir = _music_root() / PLATFORM_LABELS[platform] / _safe_name(artist, "未知歌手")
            stem = _safe_name(title, "未命名")
        target_dir.mkdir(parents=True, exist_ok=True)

        def cancelled() -> bool:
            return bool(job.get("_cancel"))

        def on_progress(status: dict[str, Any]) -> None:
            if not isinstance(status, dict):
                return
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            downloaded = status.get("downloaded_bytes") or 0
            job["size"] = int(total or 0)
            job["downloaded"] = int(downloaded or 0)
            if total:
                job["progress"] = round(min(100.0, downloaded / total * 100), 1)
            job["speed"] = int(status.get("speed") or 0)
            self._dirty = True

        try:
            if platform in ("qq", "netease"):
                fallback_chains = {
                    "flac": ["flac", "mp3_320", "mp3_128"],
                    "mp3_320": ["mp3_320", "mp3_128"],
                    "auto": ["auto", "mp3_320", "mp3_128"],
                    "mp3_128": ["mp3_128"],
                }
                if music_settings.auto_fallback_quality:
                    candidates = fallback_chains.get(
                        job["requested_quality"], [job["requested_quality"]]
                    )
                else:
                    candidates = [job["requested_quality"]]
                cookie_path = await prepare_cookie_file_live()
                try:
                    last_exc: MusicError | None = None
                    result = None
                    for q_try in candidates:
                        try:
                            result = await provider.download_track_async(
                                track,
                                q_try,
                                target_dir,
                                stem,
                                cookie_path,
                                on_progress,
                                cancelled,
                            )
                            break
                        except MusicDownloadCancelled:
                            raise
                        except MusicError as exc:
                            last_exc = exc
                            if cancelled() or q_try == candidates[-1]:
                                raise
                    if result is None and last_exc is not None:
                        raise last_exc
                finally:
                    if cookie_path is not None:
                        cookie_path.unlink(missing_ok=True)
            else:
                result = await provider.download_track(
                    track, target_dir, stem, on_progress, cancelled
                )
        except (MusicDownloadCancelled, MusicError) as exc:
            if isinstance(exc, MusicError) and job.get("_cancel"):
                self._finish_cancelled(job)
            elif isinstance(exc, MusicDownloadCancelled):
                self._finish_cancelled(job)
            else:
                self._finish_failed(job, exc.message, exc.detail)
            return
        except Exception as exc:  # noqa: BLE001 - 单曲失败不拖垮队列
            # 未预期异常（如浏览器/解析器偶发的 TypeError）只把堆栈记进日志便于排查，
            # 界面上不暴露 Python 内部报错，统一给可重试的友好说明。
            utils.logger.error(
                "[Music] 下载未预期异常 platform=%s title=%s\n%s",
                platform,
                title,
                "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
            )
            self._finish_failed(
                job, "下载失败", "请稍后重试；如果一直失败，可以重新搜索后再下载。"
            )
            return

        file_path = Path(result.get("path") or "")
        if not file_path.is_file():
            self._finish_failed(job, "下载完成但没有找到文件", str(file_path))
            return

        job["quality"] = result.get("quality") or job["quality"]
        job["ext"] = str(result.get("ext") or file_path.suffix.lstrip(".")).lower()
        job["bitrate"] = int(result.get("bitrate") or 0)
        job["path"] = _relative(file_path)
        job["size"] = file_path.stat().st_size
        job["duration"] = int(result.get("duration") or 0)
        job["progress"] = 100.0
        job["status"] = "completed"
        job["finished_at"] = _now()
        job["speed"] = 0
        job["title"] = result.get("title") or title
        job["artist"] = result.get("artist") or artist
        job["album"] = result.get("album") or str(track.get("album") or "")

        lyrics = str(result.get("lyrics") or "")
        if lyrics:
            # M2-c1：.lrc 照旧保留（B6），额外写一份统一文档；
            # 译文 / 罗马音由 provider 可选提供，写文档失败不影响下载任务。
            lyrics_lib.write_sidecars(
                target_dir,
                stem,
                lyrics,
                str(result.get("lyrics_trans") or ""),
                str(result.get("lyrics_roma") or ""),
            )
            job["has_lyrics"] = True
        cover_url = str(result.get("cover") or track.get("cover") or "")
        if cover_url:
            try:
                cover_bytes, _ = await self.cover(cover_url)
                (target_dir / f"{stem}-cover.jpg").write_bytes(cover_bytes)
                job["has_cover"] = True
            except MusicError:
                job["has_cover"] = False
        # M2-c2：可选内嵌元数据（默认关）。放到线程里跑，避免同步 ffmpeg
        # 子进程阻塞采集事件循环；失败只降级，不拖垮下载任务。
        if embed_lib.is_enabled():
            await asyncio.to_thread(
                self._maybe_embed_metadata,
                file_path,
                target_dir,
                stem,
                job,
                {
                    "title": job["title"],
                    "artist": job["artist"],
                    "album": job["album"],
                    "lyrics": lyrics,
                },
            )
        meta = {
            "platform": platform,
            "songmid": track.get("songmid") or track.get("id") or "",
            "title": job["title"],
            "artist": job["artist"],
            "album": job["album"],
            "duration": job["duration"],
            "quality": job["quality"],
            "ext": job["ext"],
            "bitrate": job["bitrate"],
            "requested_quality": job["requested_quality"],
            "cover": cover_url,
            "source_url": track.get("url") or "",
            "lyrics": "origin" if lyrics else "",
            "embedded_metadata": bool(job.get("embedded_metadata")),
            "collected_at": job["finished_at"],
        }
        (target_dir / f"{stem}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._dirty = True
        self._flush()

    def _maybe_embed_metadata(
        self,
        audio: Path,
        target_dir: Path,
        stem: str,
        job: dict[str, Any],
        tags: dict[str, Any],
        cover: Path | None = None,
    ) -> None:
        """把 tag / 封面写进音频，并同步队列与 M0 索引（M2-c2）。

        内嵌会改写成品字节，所以成功后必须：① 重读 ``size``；② 用 ffprobe
        的真实码率刷新 ``bitrate``；③ 主动让该目录的索引签名失效，否则
        ``library()`` 可能因为 Windows 同毫秒时间戳而继续吐旧体积。
        """
        if not embed_lib.is_enabled():
            return
        cover_path = cover if cover is not None else target_dir / f"{stem}-cover.jpg"
        result = embed_lib.apply(audio, tags, cover_path)
        if not result.get("applied"):
            return
        job["size"] = audio.stat().st_size
        job["bitrate"] = int(
            embed_lib.probe_bitrate(audio) or job.get("bitrate") or 0
        )
        job["embedded_metadata"] = True
        index = getattr(self, "_index", None)
        if index is not None:
            index.invalidate_dir(target_dir)

    def _finish_cancelled(self, job: dict[str, Any]) -> None:
        job["status"] = "cancelled"
        job["finished_at"] = _now()
        job["speed"] = 0
        job["_cancel"] = False
        self._cleanup_partial(job)
        self._dirty = True
        self._flush()

    def _finish_failed(self, job: dict[str, Any], message: str, detail: str = "") -> None:
        job["status"] = "failed"
        job["error"] = message + (f"：{detail}" if detail else "")
        job["finished_at"] = _now()
        job["speed"] = 0
        self._dirty = True
        self._flush()

    @staticmethod
    def _cleanup_partial(job: dict[str, Any]) -> None:
        track = job.get("source") or {}
        artist = str(track.get("artist") or "").split(" / ")[0].strip() or "未知歌手"
        title = str(track.get("title") or "").strip() or "未命名"
        folder = (
            _music_root()
            / PLATFORM_LABELS.get(job["platform"], job["platform"])
            / _safe_name(artist, "未知歌手")
        )
        stem = _safe_name(title, "未命名")
        if folder.is_dir():
            for suffix in (".part", ".ytdl", ".temp"):
                (folder / f"{stem}{suffix}").unlink(missing_ok=True)

    # ------------------------------------------------------------------ 任务存储

    def _new_job(
        self, platform: str, quality_option: str, track: dict[str, Any], key: str
    ) -> dict[str, Any]:
        return {
            "id": uuid.uuid4().hex[:12],
            "dedupe": key,
            "platform": platform,
            "title": str(track.get("title") or ""),
            "artist": str(track.get("artist") or ""),
            "album": str(track.get("album") or ""),
            "quality": "",
            "ext": "",
            "bitrate": 0,
            "requested_quality": quality_option,
            "status": "waiting",
            "progress": 0.0,
            "size": 0,
            "downloaded": 0,
            "speed": 0,
            "duration": int(track.get("duration") or 0),
            "path": "",
            "has_lyrics": False,
            "has_cover": False,
            "error": "",
            "created_at": _now(),
            "started_at": "",
            "finished_at": "",
            "source": track,
        }

    @staticmethod
    def _dedupe_key(platform: str, track: dict[str, Any]) -> str:
        ident = track.get("songmid") or track.get("id") or track.get("url") or ""
        return f"{platform}:{ident}"

    def _find(self, key: str) -> dict[str, Any] | None:
        for job in self._jobs.values():
            if job.get("dedupe") == key:
                return job
        return None

    @staticmethod
    def _public(job: dict[str, Any]) -> dict[str, Any]:
        data = {key: value for key, value in job.items() if not key.startswith("_")}
        data["quality"] = _real_quality(
            str(data.get("platform") or ""), str(data.get("quality") or "")
        )
        error = str(data.get("error") or "")
        if error and _TOOL_NAME_RE.search(error):
            title = error.split("：", 1)[0] or "下载失败"
            if "会员" in title:
                data["error"] = (
                    "会员曲目下载失败：当前登录方式只能下载普通曲目，"
                    "会员曲目请改用 QQ 扫码登录后再试。"
                )
            else:
                data["error"] = f"{title}：请稍后重试；如果一直失败，可以重新解析该曲目后再下载。"
        return data

    def _load(self) -> None:
        path = _jobs_path()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(payload, list):
            return
        for item in payload:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            job = dict(item)
            job.setdefault("source", {})
            job.setdefault("dedupe", self._dedupe_key(job.get("platform", ""), job["source"]))
            if job.get("status") in ("downloading", "waiting"):
                job["status"] = "waiting"
                job["progress"] = 0.0
                job["downloaded"] = 0
                job["size"] = 0
                job["speed"] = 0
                job["error"] = ""
            self._jobs[job["id"]] = job

    def _flush(self) -> None:
        path = _jobs_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = []
        for job in self._jobs.values():
            item = self._public(job)
            source = dict(job.get("source") or {})
            source.pop("headers", None)
            item["source"] = source
            payload.append(item)
        temp = path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, path)
        except OSError:
            return
        self._dirty = False

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(PERSIST_INTERVAL)
            if self._dirty:
                self._flush()


def _image_type(path: Path, content_type: str = "") -> str:
    lowered = (content_type or "").lower()
    if lowered.startswith("image/"):
        return lowered.split(";")[0]
    head = path.read_bytes()[:12]
    if head.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


music_manager = MusicManager()
