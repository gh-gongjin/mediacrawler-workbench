# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""可发布作品：素材库里已经落盘的视频。

只收本地文件确实存在的条目 —— 云端素材、图文和未下载的作品不进发布列表，
避免用户在发布时才发现文件不在磁盘上。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from stat import S_ISREG
from typing import Any, Dict, List, Optional, Tuple

import paths
from media_downloader.ffmpeg import ffprobe_path

from .base import PublishError

SUBTITLE_LANGS = ("zh", "en", "ko", "ja")
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".avi", ".ts", ".wmv"}
PROBE_WORKERS = 8
# 作品列表一页多少条：只探测这一页，翻页再探下一页（素材上千条时这是关键）
PAGE_SIZE = 60
# ffprobe 单条约 80ms，全量探测上千条要二十多秒；缓存按「路径 + mtime + size」
# 失效，落盘后可跨重启复用
PROBE_CACHE_VERSION = 1
PROBE_CACHE_MAX = 5000
PROBE_CACHE_SAVE_INTERVAL = 3.0

# 列表目录缓存：素材库 + 烧录成片 + 高光成品的「全量目录」只建一次，
# 之后输入关键词 / 切筛选只在内存里过滤。素材上千条时重建一次约 0.7s，
# 每次按键都重建正是列表卡顿的根因。
CATALOG_TTL_SECONDS = 3.0
_CATALOG_LOCK = threading.Lock()
_CATALOG_CACHE: Dict[str, Any] = {
    "key": None,
    "built_at": 0.0,
    "items": [],
    "paths": {},
    "counts": {},
}

# 作品 ID → 本地路径。列表刚返回就会被前端并发拉封面，thumb 接口靠这份索引
# 直接取路径，不用为了找一条素材再把整个素材库重扫一遍。
_PATH_INDEX_LOCK = threading.Lock()
_PATH_INDEX: Dict[str, Path] = {}

_probe_cache: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_probe_lock = threading.Lock()
_probes_loaded = False
_probes_dirty = False
_probes_saved_at = 0.0


def _flags() -> int:
    import os

    return 0x08000000 if os.name == "nt" else 0


def _probes_path() -> Path:
    return paths.RUNTIME_DIR / "publish_probes.json"


_HOME_CACHE: Dict[str, Path] = {}


def _data_home_path() -> Path:
    """``paths.DATA_HOME`` 的 resolve 结果缓存一份。

    Windows 上 ``Path.resolve()`` 会逐段查盘，上千条素材每条解析两次就接近一秒；
    数据根目录能被 ``set_data_home`` 换掉，所以按当前字符串记住。
    """
    raw = str(paths.DATA_HOME)
    cached = _HOME_CACHE.get(raw)
    if cached is None:
        cached = Path(raw).resolve()
        _HOME_CACHE.clear()
        _HOME_CACHE[raw] = cached
    return cached


def _inside_data_home(raw: str) -> Optional[Path]:
    cleaned = str(raw or "").strip().replace("\\", "/")
    if not cleaned:
        return None
    relative = cleaned[2:] if cleaned.startswith("./") else cleaned
    home = _data_home_path()
    candidate = (home / relative).resolve()
    try:
        candidate.relative_to(home)
    except ValueError:
        return None
    return candidate


def resolve_work_path(raw: str) -> Path:
    """素材路径解析成绝对路径；任意外部路径只认绝对路径且必须是文件。"""
    text = str(raw or "").strip()
    path = _inside_data_home(text)
    if path is None:
        candidate = Path(text).expanduser()
        if not candidate.is_absolute() or not candidate.is_file():
            raise PublishError("作品文件已被移动或删除", status_code=404)
        return candidate.resolve()
    if not path.is_file():
        raise PublishError("作品文件已被移动或删除", status_code=404)
    return path


def _load_probe_cache_locked() -> None:
    """把上次落盘的探测结果灌进内存缓存（只读一次，调用方必须持 ``_probe_lock``）。

    失效条件是「路径 + mtime + size」：文件被重下/替换后自然重新探测。
    读盘失败只当没有缓存，绝不影响列表请求。
    """
    global _probes_loaded
    if _probes_loaded:
        return
    _probes_loaded = True
    try:
        with open(_probes_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return
    entries = data.get("items") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        info = entry.get("info")
        if not isinstance(info, dict):
            continue
        try:
            mtime = int(entry.get("mtime"))
            size = int(entry.get("size"))
        except (TypeError, ValueError):
            continue
        _probe_cache[str(key)] = (mtime, size, info)


def _save_probe_cache(force: bool = False) -> None:
    """探测缓存落盘；默认按 ``PROBE_CACHE_SAVE_INTERVAL`` 节流，翻页时不会每次都写。"""
    global _probes_dirty, _probes_saved_at
    now = time.monotonic()
    with _probe_lock:
        if not _probes_dirty:
            return
        if not force and now - _probes_saved_at < PROBE_CACHE_SAVE_INTERVAL:
            return
        payload = {
            key: {"mtime": value[0], "size": value[1], "info": value[2]}
            for key, value in _probe_cache.items()
        }
        _probes_dirty = False
        _probes_saved_at = now
    path = _probes_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(
                {"version": PROBE_CACHE_VERSION, "items": payload},
                handle,
                ensure_ascii=False,
            )
        os.replace(tmp, path)
    except OSError:
        # 写不进去只代表下次启动要重探，不能把当前请求带崩
        with _probe_lock:
            _probes_dirty = True


def _cached_probe(path: Path, stat: os.stat_result) -> Optional[Dict[str, Any]]:
    with _probe_lock:
        _load_probe_cache_locked()
        cached = _probe_cache.get(str(path))
    if cached and cached[0] == int(stat.st_mtime) and cached[1] == stat.st_size:
        return cached[2]
    return None


def _probe(path: Path) -> Optional[Dict[str, Any]]:
    global _probes_dirty
    try:
        stat = path.stat()
    except OSError:
        return None
    key = str(path)
    with _probe_lock:
        _load_probe_cache_locked()
        cached = _probe_cache.get(key)
        if cached and cached[0] == int(stat.st_mtime) and cached[1] == stat.st_size:
            return cached[2]
    probe = ffprobe_path()
    if not probe:
        return None
    cmd = [
        probe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate:format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=_flags())
        data = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None

    info: Dict[str, Any] = {
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "fps": 0.0,
        "vcodec": "",
        "has_audio": False,
    }
    for stream in data.get("streams") or []:
        kind = str(stream.get("codec_type") or "")
        if kind == "video" and not info["width"]:
            info["width"] = int(stream.get("width") or 0)
            info["height"] = int(stream.get("height") or 0)
            info["vcodec"] = str(stream.get("codec_name") or "")
            rate = str(stream.get("avg_frame_rate") or "0/1")
            try:
                numerator, denominator = rate.split("/")
                info["fps"] = round(float(numerator) / float(denominator), 3)
            except (ValueError, ZeroDivisionError):
                info["fps"] = 0.0
        elif kind == "audio":
            info["has_audio"] = True
    try:
        info["duration"] = round(float((data.get("format") or {}).get("duration") or 0), 3)
    except (TypeError, ValueError):
        info["duration"] = 0.0
    with _probe_lock:
        _probe_cache[key] = (int(stat.st_mtime), stat.st_size, info)
        _probes_dirty = True
        while len(_probe_cache) > PROBE_CACHE_MAX:
            _probe_cache.pop(next(iter(_probe_cache)), None)
    return info


def _subtitle_langs(path: Path) -> List[str]:
    """一次 ``scandir`` 找出同目录字幕，避免每条素材做 4 次 ``stat``。

    发布列表一页 60 条、素材上千条时，``video.zh.srt`` / ``.en.srt`` / ...
    逐个 ``Path.is_file()`` 会在一千多个目录里白跑六千多次系统调用；这里按目录
    扫一遍文件名即可，命中率与原来完全一致。
    """
    names: set = set()
    try:
        with os.scandir(path.parent) as entries:
            for entry in entries:
                name = entry.name.lower()
                if name.endswith(".srt"):
                    names.add(name)
    except OSError:
        return []
    base = path.stem.lower()
    return [lang for lang in SUBTITLE_LANGS if f"{base}.{lang}.srt" in names]


def _thumb_url(material: Dict[str, Any], work_id: str) -> str:
    cover = str(material.get("cover") or "").strip()
    if cover.startswith(("http://", "https://", "/api/")):
        return cover
    return f"/api/publish/works/thumb?ref={work_id}"


def _quick_material_path(raw: str) -> Optional[Tuple[Path, os.stat_result]]:
    """列表专用的廉价路径校验：只做词法检查 + 一次 ``stat``，不 resolve。

    ``resolve_work_path`` 每次要跑 ``Path.resolve()``（Windows 上逐段查盘），
    上千条素材走一遍接近一秒；列表只要保证不跳出数据目录、文件还在就行，
    真要拿真实路径的地方（抽封面）仍然走 ``resolve_work_path``。
    """
    cleaned = str(raw or "").strip().replace("\\", "/")
    if not cleaned:
        return None
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    parsed = Path(cleaned)
    if parsed.is_absolute() or parsed.drive:
        candidate = parsed.expanduser()
        if not candidate.is_absolute():
            return None
    else:
        if ".." in parsed.parts:
            return None
        candidate = _data_home_path() / cleaned
    try:
        stat = candidate.stat()
    except OSError:
        return None
    return (candidate, stat) if S_ISREG(stat.st_mode) else None


def _apply_probe(item: Dict[str, Any], info: Dict[str, Any]) -> None:
    item["duration"] = float(info.get("duration") or 0)
    item["width"] = int(info.get("width") or 0)
    item["height"] = int(info.get("height") or 0)
    item["fps"] = float(info.get("fps") or 0)
    item["vcodec"] = str(info.get("vcodec") or "")
    item["has_audio"] = bool(info.get("has_audio"))
    item["ratio"] = _ratio_of(item["width"], item["height"])
    item["duration_bucket"] = _duration_bucket(item["duration"])
    item["probed"] = True


def _work_stub(
    material: Dict[str, Any],
    path: Path,
    file_stat: os.stat_result,
) -> Optional[Tuple[Dict[str, Any], Path]]:
    """建一条作品条目：不跑 ffprobe，只在探测缓存命中时顺手带上已知信息。"""
    local_path = str(material.get("local_path") or "").strip()
    work_id = str(material.get("id") or "")
    if not work_id:
        return None
    langs = _subtitle_langs(path)
    item = {
        "id": work_id,
        "title": str(material.get("title") or path.stem),
        "author": str(material.get("author") or ""),
        "source": str(material.get("source") or "other"),
        "platform_label": str(material.get("platform_label") or ""),
        "path": local_path,
        "size": int(material.get("size") or 0) or int(file_stat.st_size),
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "fps": 0.0,
        "vcodec": "",
        "has_audio": False,
        "has_subtitle": bool(langs),
        "subtitle_langs": langs,
        "cover": _thumb_url(material, work_id),
        "thumb_url": f"/api/publish/works/thumb?ref={work_id}",
        "ready": True,
        # 画幅 / 时长档位要 ffprobe 才知道：未探测时留空，探测后由 _apply_probe 补齐
        "ratio": "",
        "duration_bucket": "",
        "probed": False,
        # 已成功发布过几次：>0 的条目默认不再出现在待发布列表
        "published": False,
        "published_count": 0,
    }
    info = _cached_probe(path, file_stat)
    if info:
        _apply_probe(item, info)
    return item, path


def _published_work_ids() -> set:
    """懒加载任务管理器，避免 works ↔ manager 的模块级循环依赖。"""
    try:
        from . import manager

        return manager.publish_manager.published_work_ids()
    except Exception:
        return set()


def _published_work_counts() -> Dict[str, int]:
    """每条成品成功发过几次；管理器不可用时退回「发过 1 次」的粗口径。"""
    try:
        from . import manager

        return manager.publish_manager.published_work_counts()
    except Exception:
        return {work_id: 1 for work_id in _published_work_ids()}


# 一键出片的成品 ID：``ho_{输出记录}_{记录内序号}``。
# 高光成品不在素材库里（文件落在 data/highlights/），所以要在这里单独并进发布列表；
# 用这个前缀也能让 work_file 认出「这不是素材库的作品」。
HIGHLIGHT_WORK_PREFIX = "ho_"


def _highlight_work_pairs() -> List[Tuple[Dict[str, Any], Path, os.stat_result]]:
    """一键出片的成品，按出片记录从新到旧。

    同一段素材会按平台各出一组文件，标题用文件名（带「高光01-0230-抖音」这类后缀），
    直接拿原片标题会出现三条一模一样的行。
    """
    try:
        from .. import highlights_auto as auto_service
        from .. import highlights_platforms as platforms
        from .. import highlights_render as render

        jobs = auto_service.highlights_auto_manager.jobs()
    except Exception:
        return []
    root = render.outputs_root()
    rows: List[Tuple[Dict[str, Any], Path, os.stat_result]] = []
    seen: set = set()
    for job in jobs:
        for item in job.get("files") or []:
            work_id = str((item or {}).get("work_id") or "")
            name = str((item or {}).get("name") or "")
            if not work_id or work_id in seen or not name:
                continue
            path = root / name
            try:
                file_stat = path.stat()
            except OSError:
                continue
            if not S_ISREG(file_stat.st_mode):
                continue
            seen.add(work_id)
            code = str(item.get("platform") or "")
            try:
                label = platforms.get_platform(code)["label"] if code else ""
            except platforms.PlatformError:
                label = code
            rows.append(
                (
                    {
                        "id": work_id,
                        "title": Path(name).stem,
                        "author": "",
                        "source": "highlight",
                        "platform_label": label,
                        "path": str(path),
                        "size": int(item.get("size") or 0) or int(file_stat.st_size),
                        "duration": float(item.get("duration") or 0),
                        "width": 0,
                        "height": 0,
                        "fps": 0.0,
                        "vcodec": "",
                        "has_audio": True,
                        "has_subtitle": bool(job.get("subs")),
                        "subtitle_langs": [],
                        "cover": f"/api/publish/works/thumb?ref={work_id}",
                        "thumb_url": f"/api/publish/works/thumb?ref={work_id}",
                        "ready": True,
                        "ratio": "",
                        "duration_bucket": "",
                        "probed": False,
                        "published": False,
                        "published_count": 0,
                    },
                    path,
                    file_stat,
                )
            )
    return rows


def _highlight_work(ref: str) -> Optional[Path]:
    for item, path, _stat in _highlight_work_pairs():
        if item["id"] == str(ref):
            return path
    return None


BRIEFING_WORK_PREFIX = "bv_"


def _briefing_work_pairs() -> List[Tuple[Dict[str, Any], Path, os.stat_result]]:
    """AI 简报生成的竖屏短视频（data/briefing_videos/），并入发布中心待发布列表。"""
    vdir = Path(paths.DATA_DIR) / "briefing_videos"
    if not vdir.is_dir():
        return []
    rows: List[Tuple[Dict[str, Any], Path, os.stat_result]] = []
    for meta_file in sorted(vdir.glob("*.json"), reverse=True):
        bid = meta_file.stem
        mp4 = vdir / f"{bid}.mp4"
        try:
            file_stat = mp4.stat()
        except OSError:
            continue
        if not S_ISREG(file_stat.st_mode):
            continue
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        work_id = f"{BRIEFING_WORK_PREFIX}{bid}"
        cover_url = f"/api/briefing/briefings/{bid}/video/cover"
        rows.append(
            (
                {
                    "id": work_id,
                    "title": str(meta.get("douyin_title") or bid),
                    "author": "AI 简报",
                    "source": "briefing",
                    "platform_label": "AI 简报",
                    "path": str(mp4),
                    "size": int(meta.get("bytes") or 0) or int(file_stat.st_size),
                    "duration": float(meta.get("duration") or 0),
                    "width": int(meta.get("width") or 1080),
                    "height": int(meta.get("height") or 1920),
                    "fps": 30.0,
                    "vcodec": "h264",
                    "has_audio": True,
                    "has_subtitle": True,
                    "subtitle_langs": ["zh"],
                    "cover": cover_url,
                    "thumb_url": cover_url,
                    "ready": True,
                    "ratio": "tall",
                    "duration_bucket": "s" if float(meta.get("duration") or 0) < 60 else "m",
                    "probed": True,
                    "published": False,
                    "published_count": 0,
                },
                mp4,
                file_stat,
            )
        )
    return rows


def _briefing_work(ref: str) -> Optional[Path]:
    for item, path, _stat in _briefing_work_pairs():
        if item["id"] == str(ref):
            return path
    return None


# 字幕烧录成片：ID 是 ``bo_`` + data 相对路径的 base64url。
# 成片在 burn/ 子目录、不进素材库索引，发布列表单独并进来，用户才能直接选去发布。
BURN_WORK_PREFIX = "bo_"
BURN_LANG_LABELS = {"zh": "中文", "en": "英语", "ko": "韩语", "ja": "日语"}


def _burn_work_id(rel: str) -> str:
    raw = base64.urlsafe_b64encode(str(rel).encode("utf-8")).decode("ascii").rstrip("=")
    return BURN_WORK_PREFIX + raw


def _burn_rel_from_id(ref: str) -> Optional[str]:
    raw = str(ref or "")[len(BURN_WORK_PREFIX):]
    if not raw:
        return None
    try:
        rel = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    parsed = Path(rel)
    if not rel or parsed.is_absolute() or parsed.drive or ".." in parsed.parts:
        return None
    if parsed.parent.name != "burn" or parsed.suffix.lower() not in VIDEO_EXTENSIONS:
        return None
    return rel


def _burn_title(base: str, langs: List[str]) -> str:
    if langs[:2] == ["zh", "en"]:
        label = "中英双语"
    else:
        label = " + ".join(BURN_LANG_LABELS.get(lang, lang) for lang in langs)
    return f"{base} · {label}" if base and label else (base or "烧录成片")


def _burn_work_pairs(
    material_titles: Optional[Dict[str, str]] = None,
    material_covers: Optional[Dict[str, str]] = None,
) -> List[Tuple[Dict[str, Any], Path]]:
    """字幕烧录成片，按烧录完成时间从新到旧。

    标题优先用源素材在素材库里的标题（烧录记录里的标题只是文件兜底），
    否则发布列表里同一部片子一条叫「lpObbArAol0」、一条叫正名，用户对不上。
    封面同理沿用源素材封面，避免成片抽帧出来的首帧和原片封面不一致。
    """
    try:
        from ..subtitle_burn import subtitle_burn_manager
    except Exception:
        return []
    titles = material_titles or {}
    covers = material_covers or {}
    home = _data_home_path()
    rows: List[Tuple[Dict[str, Any], Path]] = []
    for output in subtitle_burn_manager.completed_outputs():
        # 素材 local_path 统一是 data 相对 DATA_HOME 的形式（data/dy/media/…）
        rel = f"data/{str(output.get('path') or '').lstrip('/')}"
        path = home / rel
        try:
            file_stat = path.stat()
        except OSError:
            continue
        if not S_ISREG(file_stat.st_mode):
            continue
        source_ref = str(output.get("source_ref") or "").lstrip("/")
        # 旧任务记的是 DATA_DIR 相对路径，新任务已经是 data/ 开头，统一成素材 local_path 形态
        if not source_ref:
            source_rel = ""
        elif source_ref.startswith("data/"):
            source_rel = source_ref
        else:
            source_rel = f"data/{source_ref}"
        base_title = titles.get(source_rel) or str(output.get("title") or "")
        cover = covers.get(source_rel) or f"/api/publish/works/thumb?ref={_burn_work_id(rel)}"
        work_id = _burn_work_id(rel)
        rows.append(
            (
                {
                    "id": work_id,
                    "title": _burn_title(base_title, list(output.get("langs") or [])),
                    "author": "",
                    "source": "burn",
                    "platform_label": "烧录成片",
                    "path": rel,
                    "size": int(file_stat.st_size),
                    "duration": 0.0,
                    "width": 0,
                    "height": 0,
                    "fps": 0.0,
                    "vcodec": "",
                    "has_audio": True,
                    "has_subtitle": False,
                    "subtitle_langs": [],
                    "cover": cover,
                    "thumb_url": f"/api/publish/works/thumb?ref={work_id}",
                    "ready": True,
                    "ratio": "",
                    "duration_bucket": "",
                    "probed": False,
                    "published": False,
                    "published_count": 0,
                },
                path,
            )
        )
    return rows


RATIO_TALL = "tall"
RATIO_WIDE = "wide"
RATIO_SQUARE = "square"
RATIO_LABELS = {RATIO_TALL: "竖屏", RATIO_WIDE: "横屏", RATIO_SQUARE: "方形"}
# 画幅判定的容差：1080×1080 记方形，1080×1920 记竖屏，1920×1080 记横屏。
# 竖屏视频常见 1080×1922、576×1024 这类，用 5% 容差把它们归到竖屏而不是方形。
RATIO_TOLERANCE = 1.05

DUR_SHORT = "s"
DUR_MID = "m"
DUR_LONG = "l"
DURATION_KEYS = (DUR_SHORT, DUR_MID, DUR_LONG)
# 短 / 中 / 长的分界：60 秒、180 秒。180 秒正好是 YouTube Shorts 的上限，
# 但这里只当客观时长档位用，不是任何平台的分类。
DURATION_SHORT_MAX = 60
DURATION_MID_MAX = 180


def _ratio_of(width: int, height: int) -> str:
    if not width or not height:
        return ""
    if height > width * RATIO_TOLERANCE:
        return RATIO_TALL
    if width > height * RATIO_TOLERANCE:
        return RATIO_WIDE
    return RATIO_SQUARE


def _duration_bucket(seconds: float) -> str:
    if seconds <= 0:
        return ""
    if seconds <= DURATION_SHORT_MAX:
        return DUR_SHORT
    if seconds <= DURATION_MID_MAX:
        return DUR_MID
    return DUR_LONG


def _build_catalog(
    library_router: Any,
    hidden: set,
    published_counts: Dict[str, int],
) -> Tuple[List[Dict[str, Any]], Dict[str, Path], Dict[str, int]]:
    """一次性建全量作品目录；列表缓存命中时整段跳过。"""
    candidates = [item for item in library_router.collect_materials() if item.get("type") == "video"]
    # 素材库里隐藏的作品不出现在发布列表（也不进计数），否则隐藏了还能被挑去上传
    candidates = [item for item in candidates if str(item.get("id") or "") not in hidden]
    # 顺序必须和素材库一致：「最新整理」倒序（同剧集按集数正序）。
    # 以前这里按标题 casefold 排，中文标题的 Unicode 序看起来就是乱的，
    # 与素材库对不上，用户会以为发布页漏了或者串了。
    candidates = library_router.sorted_materials(candidates, "time")
    prepared: List[Tuple[Dict[str, Any], Path, os.stat_result]] = []
    for material in candidates:
        local_path = str(material.get("local_path") or "").strip()
        if not local_path:
            continue
        quick = _quick_material_path(local_path)
        if quick is None:
            continue
        path, file_stat = quick
        if path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        prepared.append((material, path, file_stat))
    highlight_pairs = _highlight_work_pairs()
    briefing_pairs = _briefing_work_pairs()
    material_titles = {
        str(material.get("local_path") or ""): str(material.get("title") or "")
        for material, _path, _stat in prepared
    }
    material_covers = {
        str(material.get("local_path") or ""): _thumb_url(material, str(material.get("id") or ""))
        for material, _path, _stat in prepared
    }

    # 素材库内部的时间锚点：同一剧集按组内最新整理时间整体排序，组内仍按集数正序。
    # 这里沿用 library 的同一套规则，保证合并高光 / 烧录成片后素材之间的相对顺序不变。
    group_max_time: Dict[str, float] = {}
    group_has_episodes: set = set()
    for material in candidates:
        gkey = library_router._series_group_key(material)
        if not gkey:
            continue
        if library_router._material_time(material) > group_max_time.get(gkey, 0.0):
            group_max_time[gkey] = library_router._material_time(material)
        if material.get("episode_index") is not None:
            group_has_episodes.add(gkey)

    def material_anchor(material: Dict[str, Any]) -> float:
        gkey = library_router._series_group_key(material)
        if gkey and gkey in group_has_episodes:
            return group_max_time.get(gkey, library_router._material_time(material))
        return library_router._material_time(material)

    # 三条来源（烧录成片 / 高光成品 / 素材库作品）合并后统一按时间倒序，
    # 不再把整块高光成品无条件置顶；排序稳定，同时间戳的条目保留各自来源内的原顺序。
    ranked: List[Tuple[float, Dict[str, Any], Path]] = []
    for item, path in _burn_work_pairs(material_titles, material_covers):
        try:
            stamp = float(path.stat().st_mtime)
        except OSError:
            stamp = 0.0
        ranked.append((stamp, item, path))
    for item, path, file_stat in highlight_pairs:
        ranked.append((float(file_stat.st_mtime), item, path))
    for item, path, file_stat in briefing_pairs:
        ranked.append((float(file_stat.st_mtime), item, path))
    for material, path, file_stat in prepared:
        pair = _work_stub(material, path, file_stat)
        if pair:
            ranked.append((material_anchor(material), pair[0], pair[1]))
    ranked.sort(key=lambda row: row[0], reverse=True)
    pairs = [(item, path) for _stamp, item, path in ranked]
    items = [item for item, _ in pairs]
    paths_of = {item["id"]: path for item, path in pairs}

    # 上面已按统一时间轴排好，这里不再二次排序
    # M3：已发布作品以任务队列里「成功且拿到平台作品 ID」的记录为准。
    for item in items:
        times = int(published_counts.get(item["id"], 0))
        item["published_count"] = times
        item["published"] = times > 0
    counts = {
        "all": len(items),
        "todo": sum(1 for item in items if not item["published"]),
        "published": sum(1 for item in items if item["published"]),
        "sub": sum(1 for item in items if item["has_subtitle"]),
    }
    return items, paths_of, counts


def reset_catalog_cache() -> None:
    """清空列表目录与路径索引；测试和显式刷新用。"""
    with _CATALOG_LOCK:
        _CATALOG_CACHE.update(
            {"key": None, "built_at": 0.0, "items": [], "paths": {}, "counts": {}}
        )
    with _PATH_INDEX_LOCK:
        _PATH_INDEX.clear()


def _catalog() -> Tuple[List[Dict[str, Any]], Dict[str, Path], Dict[str, int]]:
    """取一份 3 秒内的作品目录；发布/隐藏变化走 key 立即失效。

    3 秒是刻意的：前端搜索防抖 250ms，连续输入时只重建一次；新下载的素材
    最多晚 3 秒出现，避免为了「绝对实时」每次按键都重扫 1600 条素材。
    """
    from ...routers import library as library_router

    hidden = tuple(sorted(str(item) for item in library_router.hidden_material_ids()))
    published_counts = _published_work_counts()
    published = tuple(sorted((str(key), int(value)) for key, value in published_counts.items()))
    # 测试会 monkeypatch 这些函数；直接放函数对象，既避免 id 复用撞缓存，
    # 又让测试之间、以及运行中替换实现时自动失效
    key = (
        hidden,
        published,
        library_router.collect_materials,
        _highlight_work_pairs,
        _briefing_work_pairs,
        _burn_work_pairs,
        _probe,
    )
    now = time.monotonic()
    with _CATALOG_LOCK:
        if (
            _CATALOG_CACHE["key"] == key
            and now - float(_CATALOG_CACHE["built_at"] or 0.0) < CATALOG_TTL_SECONDS
        ):
            return (
                _CATALOG_CACHE["items"],
                _CATALOG_CACHE["paths"],
                dict(_CATALOG_CACHE["counts"]),
            )
        items, paths_of, counts = _build_catalog(library_router, set(hidden), published_counts)
        with _PATH_INDEX_LOCK:
            _PATH_INDEX.clear()
            _PATH_INDEX.update(paths_of)
        _CATALOG_CACHE.update(
            {
                "key": key,
                "built_at": time.monotonic(),
                "items": items,
                "paths": paths_of,
                "counts": counts,
            }
        )
        return items, paths_of, dict(counts)


def list_works(
    keyword: str = "",
    ratio: str = "all",
    duration: str = "all",
    subtitled: bool = False,
    include_published: bool = False,
    limit: int = PAGE_SIZE,
    offset: int = 0,
) -> Dict[str, Any]:
    """可发布作品列表。

    列表口径（2026-11 重设计后）：
    - **高光成品、烧录成片和素材库作品合并成一条时间轴**：各按实际生成 / 整理时间
      倒序排列，和素材库、视频生成页的「最新整理」口径一致。素材库内部仍保留
      「同一剧集按集数正序」，不会因为并发下载时间不同把第 8 集排到第 1 集前面。
    - **待发布** = 本地文件存在 且 没有成功发布过。已发布的默认整条移出，要看它们
      去「发布记录」；``include_published=True`` 才把已发布的并回来（行内带「已发 N 次」）。
    - 筛选只留**平台无关**的客观属性：``ratio``（tall/wide/square）与 ``duration``
      （s/m/l）。平台来源不进筛选——那个字段里混着平台代号、站点域名和剧集名，
      分起来既不整齐也没有筛选价值。
    - 不再按「已就绪 / 有字幕 / 已发布」分类：``ready`` 恒为真（列表只收已落盘的），
      它从来不是状态；字幕降级成行内标记加一个 ``subtitled`` 开关。

    顺序刻意分成「建条目 → 统计 → 过滤 → 分页 → 探测」：``ffprobe`` 是最贵的
    一步（单条约 80ms，上千条时冷启动要二十多秒），以前是把全部素材探测一遍
    再过滤，所以切一次筛选、输一个字都要重跑全量。现在只有本次真正要返回的
    那一页会进 ffprobe，命中落盘缓存时连子进程都不起；只有按画幅 / 时长筛选时
    才不得不把当次候选集补探一遍（命中缓存的照样不起子进程）。

    目录本身也按 3 秒 TTL 缓存：输入关键词只做内存过滤，不再重扫素材库。

    ``limit=0`` 表示不分页（全量返回，给脚本与旧调用留的口子）。
    """
    items, paths_of, counts = _catalog()

    if not include_published:
        items = [item for item in items if not item["published"]]

    word = str(keyword or "").strip().casefold()
    if word:
        # 只按标题和作者匹配：平台来源已经从界面上去掉了，再拿它命中会让人
        # 搜到一条界面上看不见「为什么匹配」的结果。
        items = [
            item
            for item in items
            if word in item["title"].casefold() or word in item["author"].casefold()
        ]

    want_ratio = str(ratio or "all")
    want_duration = str(duration or "all")
    if want_ratio != "all" or want_duration != "all":
        # 画幅和时长只有 ffprobe 知道：把当次候选集补齐，命中缓存的不会再起子进程
        _fill_probe(items, paths_of)
        items = [
            item
            for item in items
            if (want_ratio == "all" or item["ratio"] == want_ratio)
            and (want_duration == "all" or item["duration_bucket"] == want_duration)
        ]
    if subtitled:
        items = [item for item in items if item["has_subtitle"]]

    total = len(items)
    start = max(0, int(offset or 0))
    page = items[start : start + limit] if limit > 0 else items[start:]

    def probe_item(item: Dict[str, Any]) -> Dict[str, Any]:
        if item.get("probed"):
            return item
        path = paths_of.get(item["id"])
        if path is None:
            return item
        info = _probe(path)
        if info:
            _apply_probe(item, info)
        return item

    if page:
        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool:
            page = list(pool.map(probe_item, page))
    _save_probe_cache()

    return {
        "items": page,
        "total": total,
        "counts": counts,
        "offset": start,
        "has_more": bool(limit > 0 and start + len(page) < total),
    }


def _fill_probe(items: List[Dict[str, Any]], paths_of: Dict[str, Path]) -> None:
    """按画幅 / 时长筛选前的补探：只探还没有信息的条目，命中缓存的直接返回。"""
    pending = [item for item in items if not item.get("probed") and paths_of.get(item["id"])]
    if not pending:
        return

    def one(item: Dict[str, Any]) -> None:
        info = _probe(paths_of[item["id"]])
        if info:
            _apply_probe(item, info)

    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool:
        list(pool.map(one, pending))


def _indexed_work_path(ref: str) -> Optional[Path]:
    """列表刚下发过的作品 ID：直接从路径索引取，不用重扫素材库。"""
    with _PATH_INDEX_LOCK:
        path = _PATH_INDEX.get(str(ref))
    if path is None:
        return None
    try:
        if S_ISREG(path.stat().st_mode):
            return path
    except OSError:
        pass
    with _PATH_INDEX_LOCK:
        _PATH_INDEX.pop(str(ref), None)
    return None


def work_file(ref: str) -> Path:
    text = str(ref or "")
    indexed = _indexed_work_path(text)
    if indexed is not None:
        return indexed
    if text.startswith(HIGHLIGHT_WORK_PREFIX):
        path = _highlight_work(text)
        if path is None:
            raise PublishError("作品文件已被移动或删除", status_code=404)
        return path
    if text.startswith(BRIEFING_WORK_PREFIX):
        path = _briefing_work(text)
        if path is None:
            raise PublishError("作品文件已被移动或删除", status_code=404)
        return path
    if text.startswith(BURN_WORK_PREFIX):
        rel = _burn_rel_from_id(text)
        if rel is None:
            raise PublishError("作品不存在或已被删除", status_code=404)
        return resolve_work_path(rel)

    from ...routers import library as library_router

    index = {str(item.get("id")): item for item in library_router.collect_materials()}
    material = index.get(str(ref))
    if material is None:
        raise PublishError("作品不存在或已被删除", status_code=404)
    if material.get("type") != "video" or not material.get("local_path"):
        raise PublishError("这条素材还没有落盘的视频文件", status_code=404)
    return resolve_work_path(str(material["local_path"]))
