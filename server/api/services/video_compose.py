# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""把多段视频拼接成一条长片。

三种处理路线，按用户设置与实际素材自动选择：

1. **直接拼接**：各段分辨率/帧率/编码一致、没有裁切、也没开音量归一时，
   concat demuxer + ``-c copy``，秒级完成且不损失画质；
2. **统一转码**：有裁切、规格不一致或开启音量归一时，逐段裁切/缩放补边/补帧，
   再把每段响度用 loudnorm 拉到一致，最后无损拼起来；
3. **回退**：直接拼接失败（容器时间戳不兼容等）时自动改走统一转码，不让任务失败。

成品的输出目录由用户指定（默认 ``data/video_compose``），任务记录与片段导入
登记都存在运行时目录里；程序重启后按成品是否落盘收编旧任务。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import paths
from media_downloader.ffmpeg import encoder_args, ffmpeg_path, ffprobe_path, video_encoder
from tools import utils

from ..schemas.video_compose import (
    VideoComposeBgm,
    VideoComposeBgmUpload,
    VideoComposeClip,
    VideoComposeClipItem,
    VideoComposeClipListResponse,
    VideoComposeGroup,
    VideoComposeImportResponse,
    VideoComposePlan,
    VideoComposeSeriesItem,
    VideoComposeSeriesResponse,
    VideoComposeSeriesSeason,
    VideoComposeSettings,
    VideoComposeTask,
    VideoComposeTasksResponse,
    VideoComposeWatermark,
    VideoComposeWatermarkFont,
    VideoComposeWatermarkFontList,
    VideoComposeWatermarkFontUpload,
    VideoComposeWatermarkImage,
)
from . import media_specs, notifications

RESTART_INTERRUPTED = "服务重启，处理已中断"
MAX_CONCURRENT = 1
MAX_IMPORT_FILES = 300
MAX_CLIPS = 100
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".avi", ".ts", ".wmv"}
PROBE_WORKERS = 8
# 探测（ffprobe 子进程）是选素材这条线上最贵的一步：单条约 80ms，素材上千条时
# 冷启动要跑二十多秒。缓存按「路径 + mtime + size」失效，落盘后可跨重启复用。
PROBE_CACHE_VERSION = 1
PROBE_CACHE_MAX = 5000
PROBE_CACHE_SAVE_INTERVAL = 3.0
# 候选片段一页多少条：只探测这一页，翻页再探下一页
CLIP_PAGE_SIZE = 60
# 抽封面要起 ffmpeg，封面缺失时不能一次全放出去抢 CPU
THUMB_WORKERS = 3
_THUMB_SEMAPHORE = threading.Semaphore(THUMB_WORKERS)
AUDIO_SAMPLE_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_BITRATE = "192k"
# 无音轨素材补的 anullsrc 静音是数字 0，loudnorm 会算出 -inf 增益把样本乘成 NaN，
# AAC 编码器直接 -22（Invalid argument）。asoftclip 兜底把非有限值钳回范围内，
# 正常音频在 ±1.0 以内不受影响。
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11,asoftclip=type=hard"
_ENCODER = "libx264"
# 版式 → 每组的列数、行数；一组 = 一屏，组与组之间顺序播放
LAYOUT_SPECS: Dict[str, tuple[int, int]] = {
    "single": (1, 1),
    "lr": (2, 1),
    "tb": (1, 2),
    "grid2x2": (2, 2),
    "grid3x3": (3, 3),
}
# 逐格转码 + 组合成占 60%，拼接各组占剩余
_LAYOUT_PREPARE_WEIGHT = 0.60
_LAYOUT_GROUP_WEIGHT = 0.32
_INVALID_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# 剧集解析：素材库的 episode_index 由下载记录里的「第N集」抽出来，这里补上季号
# 与剧名，把标题「持械入宋：第一季-第3集」拆成 剧名 / 季 / 集 三部分。
# 集号只认 episode_index：社交作品标题里常夹着「第一集」但每条是独立作品，
# 按标题猜会把它们误并成一部剧。
_SEASON_RE = re.compile(r"第\s*([0-9０-９一二两三四五六七八九十百]+)\s*[季部]")
_EPISODE_RE = re.compile(r"第\s*([0-9０-９一二两三四五六七八九十百千零〇两]+)\s*[集期话回章节]")
_SERIES_EDGES = " \t\r\n-–—_·：:，,、/|（）()[]【】"
# 集号区间超过这个长度就不算缺口：几百集的连续剧不值得回传一串数字
_SERIES_MISSING_LIMIT = 200
_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
# 水印图片走 raw-body 上传，限 5 MB / 4096 px 边，避免把超大图塞进 ffmpeg
MAX_WATERMARK_BYTES = 5 * 1024 * 1024
MAX_WATERMARK_SIDE = 4096
MAX_BGM_BYTES = 50 * 1024 * 1024
MAX_CLIP_IMAGE_BYTES = 24 * 1024 * 1024
_BGM_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
# 水印字体：黑/宋/楷随包分发开源字体（OFL 子集），行楷/隶书读本机系统字体
_WATERMARK_FONT_ROOT = Path(__file__).resolve().parents[1] / "assets" / "watermark_fonts"
_WATERMARK_BUNDLED_FONTS = {
    "hei": {"regular": "NotoSansSC-Regular.otf", "bold": "NotoSansSC-Bold.otf"},
    # 宋/楷存 woff2：Pillow 的 FreeType 能直接读，体积比 otf/ttf 小且与前端逐字节一致
    "song": {"regular": "NotoSerifSC-Regular.woff2", "bold": "NotoSerifSC-Bold.woff2"},
    # 霞鹜文楷没有 Bold 字重，Medium 作为加粗档：预览与成片用同一份，不靠浏览器合成
    "kai": {"regular": "LXGWWenKai-Regular.woff2", "bold": "LXGWWenKai-Medium.woff2"},
}
# 行楷/隶书没有可自由分发的开源同款，用系统字体；找不到时 UI 置灰、渲染回退黑体
_WATERMARK_SYSTEM_FAMILIES = {
    "xingkai": (
        "C:/Windows/Fonts/STXINGKA.TTF",
        "C:/Windows/Fonts/STXINGKA.TTC",
        "C:/Program Files/Microsoft Office/root/Office16/Fonts/STXINGKA.TTF",
        "C:/Program Files (x86)/Microsoft Office/root/Office16/Fonts/STXINGKA.TTF",
        "/System/Library/Fonts/Supplemental/Xingkai.ttc",
        "/Library/Fonts/Xingkai.ttc",
    ),
    "lishu": (
        "C:/Windows/Fonts/SIMLI.TTF",
        "C:/Windows/Fonts/STLITI.TTF",
        "C:/Program Files/Microsoft Office/root/Office16/Fonts/SIMLI.TTF",
        "C:/Program Files (x86)/Microsoft Office/root/Office16/Fonts/SIMLI.TTF",
        "/System/Library/Fonts/Supplemental/Libian.ttc",
        "/System/Library/Fonts/Supplemental/STLiti.ttc",
        "/Library/Fonts/Libian.ttc",
    ),
}
# 前端下拉里的固定顺序（导入字体排在后面）
_WATERMARK_FONT_ORDER = ("hei", "song", "kai", "xingkai", "lishu")
# 导入字体走 raw-body 上传：只收单体 ttf/otf（ttc 打包多字重，浏览器只能取到第一份）
MAX_FONT_BYTES = 30 * 1024 * 1024
_WATERMARK_FONT_EXTENSIONS = (".ttf", ".otf")
# 字体文件缺失时的兜底：系统里能找到哪份中文字体就用哪份
_WATERMARK_SYSTEM_FONTS = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _fps_value(raw: Any) -> float:
    """把 ffprobe 的 ``30000/1001`` 变成秒帧率。"""
    text = str(raw or "").strip()
    if not text or text in ("0/0", "0"):
        return 0.0
    try:
        if "/" in text:
            num, _, den = text.partition("/")
            return round(float(num) / float(den), 3) if float(den) else 0.0
        return round(float(text), 3)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _even(value: int) -> int:
    return max(2, int(value) // 2 * 2)


def _mmss(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


def _number_from(text: str) -> int:
    """「12」「十二」「９」都能读成整数；读不出返回 0。"""
    raw = str(text or "").strip()
    if not raw:
        return 0
    if raw.isdigit():
        return int(raw)
    total = 0
    current = 0
    for char in raw:
        if char in _CN_DIGITS:
            current = _CN_DIGITS[char]
        elif char in _CN_UNITS:
            total += (current or 1) * _CN_UNITS[char]
            current = 0
        else:
            return 0
    return total + current


def _series_fields(title: str, episode_index: Any) -> tuple[str, str, int, int]:
    """把片段标题拆成 (剧键, 剧名, 季号, 集号)。

    集号取自素材库的 ``episode_index``（下载记录里解析过的「第N集」）；没有集号
    就不是剧集，返回全空。季号取自标题里的「第N季 / 第N部」，没有记 0。
    """
    if not isinstance(episode_index, int) or episode_index <= 0:
        return "", "", 0, 0
    text = " ".join(str(title or "").split())
    name = _EPISODE_RE.sub(" ", _SEASON_RE.sub(" ", text)).strip(_SERIES_EDGES)
    name = " ".join(name.split())
    if not name:
        return "", "", 0, 0
    season_match = _SEASON_RE.search(text)
    season = _number_from(season_match.group(1)) if season_match else 0
    return f"series::{name.casefold()}", name, season, episode_index


def _epoch(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def series_catalog(materials: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], int]:
    """把素材归成「剧 → 季 → 集数」目录，不带逐条片段。

    视频生成与高光燃剪共用这一套口径：集号取素材库的 ``episode_index``，剧名从
    标题里去掉「第N集 / 第N季」后得到；单集又没标季的不算一部剧，计入 ``loose``。
    返回 ``(剧列表, 未归剧条数)``，剧列表按最近整理时间倒序；每季带 ``ids`` 供
    调用方统计已分析条数。
    """
    buckets: Dict[str, Dict[str, Any]] = {}
    loose = 0
    for material in materials:
        key, name, season_no, episode_no = _series_fields(
            str(material.get("title") or ""), material.get("episode_index")
        )
        if not key:
            loose += 1
            continue
        bucket = buckets.get(key)
        if bucket is None:
            source_key = str(material.get("source") or "other")
            bucket = buckets[key] = {
                "name": name,
                "source": source_key if source_key in (
                    "social", "video", "web", "local", "compose"
                ) else "other",
                "platform_label": str(material.get("platform_label") or ""),
                "collected_at": 0,
                "seasons": {},
            }
        bucket["collected_at"] = max(
            bucket["collected_at"], _epoch(material.get("collected_at"))
        )
        season = bucket["seasons"].setdefault(
            season_no, {"episodes": set(), "ids": []}
        )
        season["episodes"].add(episode_no)
        season["ids"].append(str(material.get("id") or ""))

    series: List[Dict[str, Any]] = []
    for key, bucket in buckets.items():
        seasons: List[Dict[str, Any]] = []
        for season_no in sorted(bucket["seasons"], key=lambda no: (no == 0, no)):
            episodes = bucket["seasons"][season_no]["episodes"]
            episode_min, episode_max = min(episodes), max(episodes)
            missing: List[int] = []
            if episode_max - episode_min <= _SERIES_MISSING_LIMIT:
                missing = [
                    no for no in range(episode_min, episode_max + 1) if no not in episodes
                ]
            seasons.append(
                {
                    "season": season_no,
                    "count": len(episodes),
                    "episode_min": episode_min,
                    "episode_max": episode_max,
                    "missing": missing,
                    "ids": bucket["seasons"][season_no]["ids"],
                }
            )
        series.append(
            {
                "key": key,
                "name": bucket["name"],
                "source": bucket["source"],
                "platform_label": bucket["platform_label"],
                "count": sum(item["count"] for item in seasons),
                "loose": len(seasons) == 1 and seasons[0]["season"] == 0,
                "seasons": seasons,
            }
        )
    # 只有一条、又没标季的分组不是「剧」：单条下载的标题里常夹着「第1集」，
    # 按剧名拆出来会得到一长串标题，归到 loose 里在「全部素材」查看。
    kept: List[Dict[str, Any]] = []
    for item in series:
        if item["loose"] and item["seasons"][0]["count"] < 2:
            loose += item["count"]
            continue
        kept.append(item)
    kept.sort(key=lambda item: (-_epoch(buckets[item["key"]]["collected_at"]), item["name"]))
    return kept, loose


def quick_material_path(raw: Any) -> Optional[Path]:
    """列表专用的廉价路径校验：只做词法检查 + 一次 ``is_file``，不 resolve。

    ``_resolve_relative`` 每次要跑两遍 ``Path.resolve()``（Windows 上逐段查盘），
    上千条素材走一遍接近一秒；列表只要保证不跳出数据目录、文件还在就行，
    真要拿真实路径的地方（合成、预览、抽封面）仍然走 ``_resolve_relative``。
    """
    cleaned = str(raw or "").strip().replace("\\", "/").lstrip("/")
    if not cleaned:
        return None
    parsed = Path(cleaned)
    if parsed.is_absolute() or parsed.drive or ".." in parsed.parts:
        return None
    candidate = _data_home_path() / cleaned
    return candidate if candidate.is_file() else None


def _watermark_fonts_dir() -> Path:
    return _runtime_dir() / "video_compose_fonts"


def _watermark_font_index_path() -> Path:
    return _watermark_fonts_dir() / "index.json"


_FONT_INDEX_LOCK = threading.Lock()


def _load_font_index() -> Dict[str, Dict[str, str]]:
    """导入字体索引：id → {name, file, created_at}；文件损坏就当空表。"""
    try:
        with open(_watermark_font_index_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(key): value
        for key, value in data.items()
        if isinstance(value, dict) and str(value.get("file") or "")
    }


def _save_font_index(index: Dict[str, Dict[str, str]]) -> None:
    path = _watermark_font_index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _font_extension(data: bytes) -> Optional[str]:
    """按 sfnt/woff 魔数判断字体格式；别的文件一律拒绝。"""
    head = data[:4]
    if head == b"OTTO":
        return ".otf"
    if head in (b"\x00\x01\x00\x00", b"true", b"typ1"):
        return ".ttf"
    if head == b"wOF2":
        return ".woff2"
    if head == b"wOFF":
        return ".woff"
    return None


def _custom_font_path(font_id: str) -> Optional[Path]:
    cleaned = str(font_id or "").strip()
    if not cleaned:
        return None
    meta = _load_font_index().get(cleaned)
    if meta:
        path = _watermark_fonts_dir() / str(meta.get("file") or "")
        return path if path.is_file() else None
    return None


def _system_font_path(family: str) -> Optional[Path]:
    for raw in _WATERMARK_SYSTEM_FAMILIES.get(family, ()):
        path = Path(raw).expanduser()
        if path.is_file():
            return path
    return None


def _watermark_font_face(
    family: str, weight: str
) -> tuple[Optional[Path], bool]:
    """解析字体文件，返回 (路径, 是否由常规字重顶替加粗)。

    选中的字体不可用时回退随包思源黑体：渲染层面永远有字可出，
    导入字体被删这类情况由任务启动前的校验拦下。
    """
    fam = str(family or "hei").strip() or "hei"
    want_bold = weight == "bold"
    if fam in _WATERMARK_BUNDLED_FONTS:
        names = _WATERMARK_BUNDLED_FONTS[fam]
        if want_bold and names.get("bold"):
            path = _WATERMARK_FONT_ROOT / names["bold"]
            if path.is_file():
                return path, False
        path = _WATERMARK_FONT_ROOT / names.get("regular", "")
        if names.get("regular") and path.is_file():
            return path, want_bold
    elif fam in _WATERMARK_SYSTEM_FAMILIES:
        path = _system_font_path(fam)
        if path is not None:
            return path, want_bold
    else:
        path = _custom_font_path(fam)
        if path is not None:
            return path, want_bold
    hei = _WATERMARK_BUNDLED_FONTS["hei"]
    if want_bold:
        path = _WATERMARK_FONT_ROOT / hei["bold"]
        if path.is_file():
            return path, False
    path = _WATERMARK_FONT_ROOT / hei["regular"]
    if path.is_file():
        return path, want_bold
    return None, want_bold


def _watermark_font(size: int, weight: str = "regular", family: str = "hei"):
    """按字体族与字重取字体对象；取不到再退回系统字体，都没有时返回 None。"""
    from PIL import ImageFont

    path, _ = _watermark_font_face(family, weight)
    candidates = ([path] if path else []) + [
        Path(raw) for raw in _WATERMARK_SYSTEM_FONTS
    ]
    for candidate in candidates:
        if candidate is None or not candidate.is_file():
            continue
        try:
            return ImageFont.truetype(str(candidate), max(8, int(size)))
        except OSError:
            continue
    return None


def _watermark_color(value: str) -> tuple[int, int, int]:
    """#rrggbb → RGB；schema 已经校验过格式，这里只做容错。"""
    raw = str(value or "").lstrip("#")
    if len(raw) != 6:
        return (255, 255, 255)
    try:
        return tuple(int(raw[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (255, 255, 255)


def _join_watermark_blocks(icon, text, layout: str, gap: int):
    """角标与文字拼成一张图：left 横向并排、top 竖向堆叠，缺少一侧时直接用另一侧。"""
    from PIL import Image

    if icon is None:
        return text
    if text is None:
        return icon
    if layout == "top":
        width = max(icon.width, text.width)
        picture = Image.new("RGBA", (width, icon.height + gap + text.height), (0, 0, 0, 0))
        picture.alpha_composite(icon, ((width - icon.width) // 2, 0))
        picture.alpha_composite(text, ((width - text.width) // 2, icon.height + gap))
        return picture
    height = max(icon.height, text.height)
    picture = Image.new("RGBA", (icon.width + gap + text.width, height), (0, 0, 0, 0))
    picture.alpha_composite(icon, (0, (height - icon.height) // 2))
    picture.alpha_composite(text, (icon.width + gap, (height - text.height) // 2))
    return picture


def _watermark_xy(
    position: str, frame: tuple[int, int], stamp: tuple[int, int]
) -> tuple[int, int]:
    """九宫格定位：边距取短边的 2%，太大或太小的水印都贴边不越界。"""
    frame_w, frame_h = frame
    stamp_w, stamp_h = stamp
    margin = max(8, round(min(frame_w, frame_h) * 0.02))
    vertical, horizontal = position[0], position[1]
    x = {
        "l": margin,
        "c": (frame_w - stamp_w) // 2,
        "r": frame_w - stamp_w - margin,
    }[horizontal]
    y = {
        "t": margin,
        "m": (frame_h - stamp_h) // 2,
        "b": frame_h - stamp_h - margin,
    }[vertical]
    return max(0, x), max(0, y)


def _quality_encoder_args(quality: str = "standard") -> List[str]:
    args = list(encoder_args(video_encoder()))
    q = quality if quality in ("fast", "high") else "standard"
    if q == "standard":
        return args
    if "libx264" in args:
        out: List[str] = []
        skip = False
        for item in args:
            if skip:
                skip = False
                continue
            if item in ("-preset", "-crf"):
                skip = True
                continue
            out.append(item)
        out += ["-preset", "veryfast" if q == "fast" else "slow", "-crf", "25" if q == "fast" else "17"]
        return out
    return args


def _clip_span(clip: Dict[str, Any]) -> float:
    raw = max(0.05, float(clip["end"]) - float(clip["start"]))
    speed = max(0.5, min(2.0, float(clip.get("speed") or 1.0)))
    return max(0.05, raw / speed)


def _group_duration(group: List[Dict[str, Any]], cell_order: str = "together") -> float:
    """一屏的时长：依次播放按各格相加，同时播放取最长一段。"""
    spans = [_clip_span(clip) for clip in group]
    if not spans:
        return 0.0
    return sum(spans) if cell_order == "sequence" else max(spans)


def _group_offsets(group: List[Dict[str, Any]], cell_order: str) -> List[float]:
    """每格在自己这一屏里的出场时间：依次播放按格子顺序累加，同时播放全是 0。"""
    spans = [_clip_span(clip) for clip in group]
    if cell_order != "sequence":
        return [0.0] * len(spans)
    offsets: List[float] = []
    cursor = 0.0
    for span in spans:
        offsets.append(cursor)
        cursor += span
    return offsets


class VideoComposeError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def _runtime_dir() -> Path:
    # 数据目录可以在运行时切换，不能把 RUNTIME_DIR 做成模块级常量
    return paths.RUNTIME_DIR


def _tasks_path() -> Path:
    return _runtime_dir() / "video_compose_tasks.json"


def _settings_path() -> Path:
    return _runtime_dir() / "video_compose_settings.json"


def _imports_path() -> Path:
    return _runtime_dir() / "video_compose_imports.json"


def _probes_path() -> Path:
    return _runtime_dir() / "video_compose_probes.json"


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


def _thumbs_dir() -> Path:
    return _runtime_dir() / "video_compose_thumbs"


class VideoComposeManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._procs: Dict[str, asyncio.subprocess.Process] = {}
        self._runners: Dict[str, asyncio.Task] = {}
        self._probes: Dict[str, tuple[int, int, Dict[str, Any]]] = {}
        self._probe_lock = threading.Lock()
        # 探测缓存从盘上读一次；写回按时间节流，值钱的只有 ffprobe 结果本身
        self._probes_loaded = False
        self._probes_dirty = False
        self._probes_saved_at = 0.0
        self._persist_at: Dict[str, float] = {}
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT)
        self._load()

    # ------------------------------------------------------------------ 存储

    def _load(self) -> None:
        try:
            with open(_tasks_path(), "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, list):
            return
        for item in data:
            if not isinstance(item, dict) or not str(item.get("id") or "").strip():
                continue
            task_id = str(item["id"])
            item.pop("_cancel", None)
            item.pop("part_path", None)
            stale_tmp = str(item.pop("tmp_dir", "") or "")
            if item.get("status") in ("queued", "processing"):
                if stale_tmp:
                    with contextlib.suppress(OSError):
                        shutil.rmtree(stale_tmp, ignore_errors=True)
            if item.get("status") in ("queued", "processing"):
                output = Path(str(item.get("output_path") or ""))
                if output.is_file() and output.stat().st_size > 0:
                    item["status"] = "completed"
                    item["progress"] = 100
                    item["stage"] = ""
                    item["error"] = None
                    item["output_size"] = output.stat().st_size
                    item["finished_at"] = item.get("finished_at") or _now()
                    utils.logger.info(f"[VideoCompose] 收编已完成的成品: {output.name}")
                else:
                    item["status"] = "failed"
                    item["error"] = RESTART_INTERRUPTED
                    item["stage"] = ""
                    item["finished_at"] = item.get("finished_at") or _now()
            self._tasks[task_id] = item

    def _persist(self) -> None:
        payload = [
            {key: value for key, value in task.items() if not key.startswith("_")}
            for task in self._tasks.values()
        ]
        path = _tasks_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    def _display_path(self, path: Path) -> str:
        """对外用 ``data/…`` 形式；输出目录在数据目录外时保留绝对路径。"""
        try:
            relative = path.resolve().relative_to(paths.DATA_DIR.resolve())
        except (OSError, ValueError):
            return path.as_posix()
        return (Path("data") / relative).as_posix()

    def _public(self, task: Dict[str, Any]) -> VideoComposeTask:
        plan = task.get("plan") or {}
        output = Path(str(task.get("output_path") or ""))
        return VideoComposeTask(
            id=str(task["id"]),
            status=task.get("status") or "queued",
            stage=task.get("stage") or "",
            stage_index=int(task.get("stage_index") or 0),
            stage_total=int(task.get("stage_total") or 0),
            progress=int(task.get("progress") or 0),
            title=task.get("title") or "",
            filename=task.get("filename") or "",
            clip_count=int(task.get("clip_count") or 0),
            duration=float(task.get("duration") or 0),
            width=int(task.get("width") or 0),
            height=int(task.get("height") or 0),
            fps=float(task.get("fps") or 0),
            mode=task.get("mode") or "auto",
            actual_mode=task.get("actual_mode") or "",
            normalize_audio=bool(task.get("normalize_audio", True)),
            layout=task.get("layout") or "single",
            group_align=task.get("group_align") or "pad",
            audio_mix=task.get("audio_mix") or "first",
            fit=str(task.get("fit") or "contain")
            if str(task.get("fit") or "contain") in ("cover", "blur")
            else "contain",
            cell_order="sequence" if task.get("cell_order") == "sequence" else "together",
            group_size=int(task.get("group_size") or 1),
            group_count=int(task.get("group_count") or 0),
            groups=[
                VideoComposeGroup(**item) for item in (task.get("groups") or [])
            ],
            output_dir=task.get("output_dir") or "",
            output_path=self._display_path(output) if str(output) else "",
            output_name=output.name if str(output) else "",
            output_size=task.get("output_size"),
            error=task.get("error"),
            watermark=VideoComposeWatermark(**(task.get("watermark") or {}))
            if task.get("watermark")
            else None,
            bgm=VideoComposeBgm(**(task.get("bgm") or {}))
            if task.get("bgm")
            else None,
            transition=task.get("transition") if task.get("transition") in ("fade", "dissolve") else "none",
            transition_duration=float(task.get("transition_duration") or 0.5),
            quality=task.get("quality") if task.get("quality") in ("fast", "high") else "standard",
            plan=VideoComposePlan(**plan) if isinstance(plan, dict) else VideoComposePlan(),
            created_at=task.get("created_at") or _now(),
            finished_at=task.get("finished_at"),
        )

    def list_tasks(self) -> VideoComposeTasksResponse:
        tasks = sorted(
            self._tasks.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        return VideoComposeTasksResponse(tasks=[self._public(item) for item in tasks])

    def get_task(self, task_id: str) -> VideoComposeTask:
        return self._public(self._task_of(task_id))

    def _task_of(self, task_id: str) -> Dict[str, Any]:
        task = self._tasks.get(str(task_id))
        if task is None:
            raise VideoComposeError("合成任务不存在", status_code=404)
        return task

    def completed_materials(self) -> List[Dict[str, Any]]:
        """给素材库用的成品清单（只含成品确实还在磁盘上的完成态任务）。"""
        items: List[Dict[str, Any]] = []
        for task in self._tasks.values():
            if task.get("status") != "completed":
                continue
            output = Path(str(task.get("output_path") or ""))
            if not output.is_file():
                continue
            task_id = str(task.get("id") or "")
            items.append(
                {
                    **task,
                    "output_path": str(output),
                    "display_path": self._display_path(output),
                    "file_url": f"/api/video-compose/tasks/{task_id}/file",
                    "thumb_url": f"/api/video-compose/tasks/{task_id}/thumb",
                }
            )
        items.sort(
            key=lambda item: str(item.get("finished_at") or item.get("created_at") or ""),
            reverse=True,
        )
        return items

    def output_file(self, task_id: str) -> Path:
        task = self._task_of(task_id)
        output = Path(str(task.get("output_path") or ""))
        if task.get("status") != "completed" or not output.is_file():
            raise VideoComposeError("成品不存在或已被删除", status_code=404)
        return output

    def delete(self, task_id: str) -> Dict[str, Any]:
        task = self._task_of(task_id)
        if task.get("status") in ("queued", "processing"):
            raise VideoComposeError("任务还在进行中，请先取消再删除", status_code=409)
        output = Path(str(task.get("output_path") or ""))
        with contextlib.suppress(OSError):
            if output.is_file():
                output.unlink()
        self._drop_thumbs(f"task_{task_id}")
        self._tasks.pop(str(task_id), None)
        self._persist()
        return {"deleted": 1, "id": str(task_id)}

    # ------------------------------------------------------------------ 设置

    def _default_output_dir(self) -> Path:
        return paths.DATA_DIR / "video_compose"

    def get_settings(self) -> VideoComposeSettings:
        output_dir = ""
        try:
            with open(_settings_path(), "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                output_dir = str(data.get("output_dir") or "").strip()
        except (OSError, json.JSONDecodeError):
            output_dir = ""
        if not output_dir:
            output_dir = str(self._default_output_dir())
        return VideoComposeSettings(
            output_dir=output_dir,
            default_output_dir=str(self._default_output_dir()),
        )

    def save_settings(self, output_dir: str) -> VideoComposeSettings:
        target = self._writable_dir(output_dir)
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"output_dir": str(target)}, handle, ensure_ascii=False)
        os.replace(tmp, path)
        return self.get_settings()

    def _writable_dir(self, raw: str) -> Path:
        text = str(raw or "").strip()
        if not text:
            raise VideoComposeError("输出目录不能为空")
        try:
            target = Path(text).expanduser().resolve()
        except (OSError, ValueError) as exc:
            raise VideoComposeError("输出目录不合法", str(exc)) from exc
        if target.exists() and not target.is_dir():
            raise VideoComposeError("输出目录指向的是文件，请选择文件夹")
        try:
            target.mkdir(parents=True, exist_ok=True)
            probe = target / f".write_test_{uuid.uuid4().hex[:6]}"
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as exc:
            raise VideoComposeError(
                "输出目录不可写，请换一个目录", str(exc)
            ) from exc
        return target

    # ------------------------------------------------------------------ 探测

    def _load_probe_cache_locked(self) -> None:
        """把上次落盘的探测结果灌进内存缓存（只读一次，调用方必须持 ``_probe_lock``）。

        失效条件是「路径 + mtime + size」：文件被重下/替换后自然重新探测。
        读盘失败只当没有缓存，绝不影响列表请求。
        """
        if getattr(self, "_probes_loaded", False):
            return
        self._probes_loaded = True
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
            self._probes[str(key)] = (mtime, size, info)

    def _save_probe_cache(self, force: bool = False) -> None:
        """探测缓存落盘；默认按 ``PROBE_CACHE_SAVE_INTERVAL`` 节流，翻页时不会每次都写。"""
        now = time.monotonic()
        with self._probe_lock:
            if not getattr(self, "_probes_dirty", False):
                return
            last = float(getattr(self, "_probes_saved_at", 0.0) or 0.0)
            if not force and now - last < PROBE_CACHE_SAVE_INTERVAL:
                return
            payload = {
                key: {"mtime": value[0], "size": value[1], "info": value[2]}
                for key, value in self._probes.items()
            }
            self._probes_dirty = False
            self._probes_saved_at = now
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
            with self._probe_lock:
                self._probes_dirty = True

    def _probe(self, path: Path) -> Dict[str, Any]:
        try:
            stat = path.stat()
        except OSError as exc:
            raise VideoComposeError("文件不存在或无法读取", str(exc), status_code=404) from exc
        key = str(path.resolve())
        with self._probe_lock:
            self._load_probe_cache_locked()
            cached = self._probes.get(key)
            if cached and cached[0] == int(stat.st_mtime) and cached[1] == stat.st_size:
                return cached[2]
        # 下载落盘时已写进统一规格索引的，直接复用，不再起 ffprobe。
        # 必须带 vcodec/fps_expr 才是完整条目（老高光缓存迁过来的只有宽高时长，
        # 那种还要自己探一次，否则渲染参数拿不到）
        shared = media_specs.spec_for(path)
        if shared.get("width") and shared.get("vcodec"):
            info = dict(shared)
            info.setdefault("size", stat.st_size)
            with self._probe_lock:
                self._probes[key] = (int(stat.st_mtime), stat.st_size, info)
                self._probes_dirty = True
            return info
        probe = ffprobe_path()
        if not probe:
            raise VideoComposeError("缺少音视频处理组件，无法读取视频规格", status_code=500)
        cmd = [
            probe,
            "-v",
            "error",
            "-show_entries",
            "stream=index,codec_type,codec_name,width,height,avg_frame_rate,"
            "r_frame_rate,pix_fmt,sample_rate,channels,time_base:format=duration,size",
            "-of",
            "json",
            str(path),
        ]
        try:
            result = subprocess.run(
                cmd, capture_output=True, timeout=60, creationflags=_flags()
            )
            data = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            raise VideoComposeError("读取视频规格失败", str(exc), status_code=500) from exc
        info: Dict[str, Any] = {
            "duration": 0.0,
            "size": int(stat.st_size),
            "width": 0,
            "height": 0,
            "fps": 0.0,
            "fps_expr": "",
            "vcodec": "",
            "pix_fmt": "",
            "time_base": "",
            "has_audio": False,
            "acodec": "",
            "sample_rate": 0,
            "channels": 0,
        }
        for stream in data.get("streams") or []:
            kind = str(stream.get("codec_type") or "")
            if kind == "video" and not info["width"]:
                info["width"] = int(stream.get("width") or 0)
                info["height"] = int(stream.get("height") or 0)
                info["vcodec"] = str(stream.get("codec_name") or "")
                info["pix_fmt"] = str(stream.get("pix_fmt") or "")
                info["time_base"] = str(stream.get("time_base") or "")
                expr = str(stream.get("avg_frame_rate") or "")
                if _fps_value(expr) <= 0:
                    expr = str(stream.get("r_frame_rate") or "")
                info["fps_expr"] = expr
                info["fps"] = _fps_value(expr)
            elif kind == "audio" and not info["has_audio"]:
                info["has_audio"] = True
                info["acodec"] = str(stream.get("codec_name") or "")
                info["sample_rate"] = int(stream.get("sample_rate") or 0)
                info["channels"] = int(stream.get("channels") or 0)
        fmt = data.get("format") or {}
        try:
            info["duration"] = round(float(fmt.get("duration") or 0), 3)
        except (TypeError, ValueError):
            info["duration"] = 0.0
        if not info["width"]:
            raise VideoComposeError("这个文件里没有视频画面")
        media_specs.put(path, info)
        with self._probe_lock:
            self._probes[key] = (int(stat.st_mtime), stat.st_size, info)
            self._probes_dirty = True
            while len(self._probes) > PROBE_CACHE_MAX:
                self._probes.pop(next(iter(self._probes)), None)
        return info

    # ------------------------------------------------------------------ 片段来源

    def _resolve_relative(self, raw: str) -> Path:
        """素材库的 ``local_path``（相对数据根目录）解析成绝对路径。"""
        cleaned = str(raw or "").strip().replace("\\", "/").lstrip("/")
        parts = Path(cleaned).parts
        if (
            not cleaned
            or Path(cleaned).is_absolute()
            or Path(cleaned).drive
            or ".." in parts
        ):
            raise VideoComposeError("素材路径不合法", status_code=403)
        home = _data_home_path()
        candidate = (home / cleaned).resolve()
        try:
            candidate.relative_to(home)
        except ValueError as exc:
            raise VideoComposeError("素材路径不合法", status_code=403) from exc
        if not candidate.is_file():
            raise VideoComposeError("素材文件已被移动或删除", status_code=404)
        return candidate

    def _quick_material_path(self, raw: str) -> Optional[Path]:
        return quick_material_path(raw)

    def _load_imports(self) -> Dict[str, Dict[str, Any]]:
        try:
            with open(_imports_path(), "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return {}
        items = data.get("items") if isinstance(data, dict) else data
        result: Dict[str, Dict[str, Any]] = {}
        for item in items or []:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "").strip()
            path = str(item.get("path") or "").strip()
            if item_id and path:
                result[item_id] = {"id": item_id, "path": path}
        return result

    def _save_imports(self, mapping: Dict[str, Dict[str, Any]]) -> None:
        path = _imports_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"items": list(mapping.values())}, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    @staticmethod
    def _import_id(path: Path) -> str:
        digest = hashlib.sha1(str(path.resolve()).casefold().encode("utf-8")).hexdigest()
        return f"vi_{digest[:10]}"

    def scan_folder(self, directory: str) -> VideoComposeImportResponse:
        """扫描本机文件夹（只看这一层），把视频文件登记成可引用的导入片段。"""
        text = str(directory or "").strip()
        if not text:
            raise VideoComposeError("请选择要导入的文件夹")
        try:
            root = Path(text).expanduser().resolve()
        except (OSError, ValueError) as exc:
            raise VideoComposeError("文件夹路径不合法", str(exc)) from exc
        if not root.is_dir():
            raise VideoComposeError("文件夹不存在或不可访问", status_code=404)
        try:
            entries = [
                item
                for item in root.iterdir()
                if item.is_file() and item.suffix.lower() in VIDEO_EXTENSIONS
            ]
        except OSError as exc:
            raise VideoComposeError("读取文件夹失败", str(exc)) from exc
        entries.sort(key=lambda item: item.name.casefold())
        total_found = len(entries)
        entries = entries[:MAX_IMPORT_FILES]

        imports = self._load_imports()
        # 顺手清掉已经不在磁盘上的旧登记，避免导入列表越积越多
        imports = {
            key: value
            for key, value in imports.items()
            if Path(str(value.get("path") or "")).is_file()
        }
        added = 0
        for item in entries:
            import_id = self._import_id(item)
            if import_id not in imports:
                imports[import_id] = {"id": import_id, "path": str(item)}
                added += 1
        if added:
            self._save_imports(imports)

        def probe_one(entry: Path) -> Optional[VideoComposeClipItem]:
            try:
                info = self._probe(entry)
            except VideoComposeError:
                return None
            import_id = self._import_id(entry)
            return VideoComposeClipItem(
                id=import_id,
                kind="import",
                title=entry.stem,
                source="local",
                platform_label="本机",
                local_path=str(entry),
                local_dir=str(entry.parent),
                duration=float(info.get("duration") or 0),
                width=int(info.get("width") or 0),
                height=int(info.get("height") or 0),
                fps=float(info.get("fps") or 0),
                size=int(info.get("size") or 0),
                has_audio=bool(info.get("has_audio")),
                thumb_url=f"/api/video-compose/clip-thumb?kind=import&ref={import_id}",
                preview_url=f"/api/video-compose/clip-file?kind=import&ref={import_id}",
            )

        files: List[VideoComposeClipItem] = []
        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool:
            for item in pool.map(probe_one, entries):
                if item is not None:
                    files.append(item)
        return VideoComposeImportResponse(
            dir=str(root),
            files=files,
            total=total_found,
            skipped=max(0, total_found - len(files)),
        )

    def _resolve_clip(self, kind: str, ref: str) -> tuple[Path, str, str]:
        """返回 (磁盘路径, 标题, 来源)。"""
        if kind == "import":
            record = self._load_imports().get(str(ref))
            if record is None:
                raise VideoComposeError("导入的片段已失效，请重新从文件夹导入", status_code=404)
            path = Path(str(record.get("path") or ""))
            if not path.is_file():
                raise VideoComposeError("导入的片段已被移动或删除", status_code=404)
            return path, path.stem, "local"
        if kind != "material":
            raise VideoComposeError("未知的片段来源")
        return self._resolve_material(ref, None)

    def _resolve_material(
        self, ref: str, index: Optional[Dict[str, Dict[str, Any]]]
    ) -> tuple[Path, str, str]:
        if index is None:
            from ..routers import library as library_router

            index = {str(item.get("id")): item for item in library_router.collect_materials()}
        material = index.get(str(ref))
        if material is None:
            raise VideoComposeError("素材不存在或已被删除", status_code=404)
        if material.get("type") != "video" or not material.get("local_path"):
            raise VideoComposeError("这条素材还没有落盘的视频文件")
        path = self._resolve_relative(str(material["local_path"]))
        source = str(material.get("source") or "other")
        return path, str(material.get("title") or path.stem), source

    def list_clips(
        self,
        source: str = "all",
        keyword: str = "",
        limit: int = 0,
        offset: int = 0,
        series: str = "",
        season: Optional[int] = None,
    ) -> VideoComposeClipListResponse:
        """合成台左侧候选片段：素材库已落盘的视频 + 本机导入。

        顺序刻意分成「建条目 → 统计 → 过滤 → 分页 → 读规格索引」：``ffprobe`` 是这
        条线上最贵的一步（单条约 80ms，素材上千条时冷启动要二十多秒）。规格在下载
        落盘时已由 ``media_specs`` 后台写入，这里只查索引、不起子进程；缺条目排进后台
        队列，本次先按 0 返回，下次刷新即有值。

        ``limit=0`` 表示不分页（全量返回，兼容脚本与旧调用）。
        """
        from ..routers import library as library_router

        items: List[VideoComposeClipItem] = []
        paths_of: Dict[tuple[str, str], Path] = {}
        # 顺序跟素材库「最新整理」完全一致（同一剧集按集数正序），不再按标题字典序：
        # 标题排序对中文等于按 Unicode 码位排，用户看到的就是「乱序」。
        # 素材库里被隐藏的条目不进合成台候选，与素材库列表保持一致。
        hidden = library_router.hidden_material_ids()
        materials = [
            material
            for material in library_router.collect_materials()
            if material.get("type") == "video"
            and material.get("local")
            and material.get("local_path")
            and str(material.get("id") or "") not in hidden
        ]
        for material in library_router.sorted_materials(materials, "time"):
            path = self._quick_material_path(str(material["local_path"]))
            if path is None:
                continue
            source_key = str(material.get("source") or "other")
            if source_key not in ("social", "video", "web", "compose"):
                source_key = "other"
            material_id = str(material.get("id") or "")
            title = str(material.get("title") or path.stem)
            series_key, series_name, season_no, episode_no = _series_fields(
                title, material.get("episode_index")
            )
            item = VideoComposeClipItem(
                id=material_id,
                kind="material",
                title=title,
                source=source_key,
                platform_label=str(material.get("platform_label") or ""),
                series_key=series_key,
                series_name=series_name,
                season_no=season_no,
                episode_no=episode_no,
                author=str(material.get("author") or ""),
                local_path=str(material.get("local_path") or ""),
                local_dir=str(material.get("local_dir") or ""),
                size=int(material.get("size") or 0),
                cover=str(material.get("cover") or ""),
                preview_url=(
                    f"/api/video-compose/clip-file?kind=material&ref={material_id}"
                ),
                thumb_url=(
                    str(material.get("cover") or "")
                    or f"/api/video-compose/clip-thumb?kind=material&ref={material_id}"
                ),
            )
            items.append(item)
            paths_of[("material", material_id)] = path
        # 本机导入排在有整理时间的素材之后，最近一次导入的在前（JSON 里按导入顺序追加）
        for import_id, record in reversed(list(self._load_imports().items())):
            path = Path(str(record.get("path") or ""))
            if not path.is_file():
                continue
            item = VideoComposeClipItem(
                id=import_id,
                kind="import",
                title=path.stem,
                source="local",
                platform_label="本机",
                local_path=str(path),
                local_dir=str(path.parent),
                size=path.stat().st_size,
                preview_url=f"/api/video-compose/clip-file?kind=import&ref={import_id}",
                thumb_url=f"/api/video-compose/clip-thumb?kind=import&ref={import_id}",
            )
            items.append(item)
            paths_of[("import", import_id)] = path

        # 上面已按素材库顺序排好，这里不再二次排序（图片、本机导入的顺序同理保留）
        # 分类计数只用素材自带的 source，不需要探测，所以放在过滤之前算全量
        counts = {
            "all": len(items),
            "video": 0,
            "social": 0,
            "web": 0,
            "local": 0,
            "compose": 0,
            "other": 0,
        }
        for item in items:
            counts[item.source] = counts.get(item.source, 0) + 1
        word = str(keyword or "").strip().casefold()
        if source and source != "all":
            items = [item for item in items if item.source == source]
        if word:
            items = [
                item
                for item in items
                if word in item.title.casefold()
                or word in item.platform_label.casefold()
                or word in item.author.casefold()
            ]
        series_key = str(series or "").strip()
        if series_key:
            items = [item for item in items if item.series_key == series_key]
            if season is not None:
                items = [item for item in items if item.season_no == int(season)]
            # 整季拉取按「季、集」正序，不受素材库的整理时间影响
            items.sort(
                key=lambda item: (
                    item.season_no == 0,
                    item.season_no,
                    item.episode_no or 10**6,
                    item.title,
                )
            )
        elif season is not None:
            items = [item for item in items if item.season_no == int(season)]

        total = len(items)
        start = max(0, int(offset or 0))
        page = items[start : start + limit] if limit > 0 else items[start:]

        def probe_item(item: VideoComposeClipItem) -> VideoComposeClipItem:
            """只读统一规格索引，命中即填；缺条目排后台队列，本次不等探测。"""
            path = paths_of.get((item.kind, item.id))
            if path is None:
                return item
            info = media_specs.spec_for(path)
            if not info:
                media_specs.schedule(path)
                return item
            item.duration = float(info.get("duration") or 0)
            item.width = int(info.get("width") or 0)
            item.height = int(info.get("height") or 0)
            item.fps = float(info.get("fps") or 0)
            item.has_audio = bool(info.get("has_audio"))
            if not item.size:
                item.size = int(info.get("size") or 0)
            # 老缓存缺 vcodec 的条目，排后台补一次完整探测
            if not info.get("vcodec"):
                media_specs.schedule(path, refresh=True)
            return item

        if page:
            page = [probe_item(item) for item in page]
        self._save_probe_cache()

        return VideoComposeClipListResponse(
            items=page,
            total=total,
            counts=counts,
            offset=start,
            has_more=bool(limit > 0 and start + len(page) < total),
        )

    def list_series(self) -> VideoComposeSeriesResponse:
        """「按剧分组」的轻量目录：只给剧 → 季 → 集数，不带逐条片段、不做探测。

        逐集明细仍走 ``list_clips(series=..., season=...)``；展开某一季时再拉，
        这里只负责把上千条素材压成几百行分组信息。
        """
        from ..routers import library as library_router

        hidden = library_router.hidden_material_ids()
        materials = [
            material
            for material in library_router.collect_materials()
            if material.get("type") == "video"
            and material.get("local")
            and material.get("local_path")
            and str(material.get("id") or "") not in hidden
        ]
        usable = [
            material
            for material in materials
            if self._quick_material_path(str(material["local_path"])) is not None
        ]
        catalog, loose = series_catalog(usable)
        series = [
            VideoComposeSeriesItem(
                key=item["key"],
                name=item["name"],
                source=item["source"],
                platform_label=item["platform_label"],
                count=item["count"],
                loose=item["loose"],
                seasons=[
                    VideoComposeSeriesSeason(
                        season=season["season"],
                        count=season["count"],
                        episode_min=season["episode_min"],
                        episode_max=season["episode_max"],
                        missing=season["missing"],
                    )
                    for season in item["seasons"]
                ],
            )
            for item in catalog
        ]
        return VideoComposeSeriesResponse(series=series, loose=loose)

    # ------------------------------------------------------------------ 水印

    def _bgm_dir(self) -> Path:
        return paths.RUNTIME_DIR / "video_compose_bgm"

    def bgm_audio_file(self, audio_id: str) -> Path:
        clean = re.sub(r"[^0-9a-f]", "", str(audio_id or "").lower())
        if len(clean) != 16:
            raise VideoComposeError("背景音乐不存在", status_code=404)
        folder = self._bgm_dir()
        if folder.is_dir():
            for ext in _BGM_EXTENSIONS:
                candidate = folder / f"{clean}{ext}"
                if candidate.is_file():
                    return candidate
        raise VideoComposeError("背景音乐文件已失效，请重新上传", status_code=404)

    def save_bgm_audio(self, data: bytes, filename: str = "bgm") -> VideoComposeBgmUpload:
        if not data:
            raise VideoComposeError("请先选择背景音乐文件")
        if len(data) > MAX_BGM_BYTES:
            raise VideoComposeError("背景音乐不能超过 50 MB")
        ext = Path(str(filename or "")).suffix.lower()
        if ext not in _BGM_EXTENSIONS:
            ext = ".mp3"
        audio_id = hashlib.sha256(data).hexdigest()[:16]
        folder = self._bgm_dir()
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{audio_id}{ext}"
        if not target.is_file():
            target.write_bytes(data)
        duration = 0.0
        if ffprobe_path():
            try:
                info = self._probe(target)
                duration = float(info.get("duration") or 0.0)
                if not info.get("has_audio") or duration <= 0:
                    target.unlink(missing_ok=True)
                    raise VideoComposeError("未检测到有效音轨，请更换音频文件")
            except VideoComposeError:
                raise
            except Exception:
                pass
        display_name = Path(str(filename or "bgm")).stem or "bgm"
        return VideoComposeBgmUpload(id=audio_id, name=display_name[:120], duration=round(duration, 2))

    async def _mix_bgm(
        self, task: Dict[str, Any], source: Path, output: Path, bgm: VideoComposeBgm
    ) -> None:
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise VideoComposeError("缺少音视频处理组件，无法混入背景音乐", status_code=500)
        bgm_path = self.bgm_audio_file(bgm.audio_id)
        info = self._probe(source)
        duration = max(0.1, float(info.get("duration") or task.get("duration") or 1.0))
        has_orig = bool(info.get("has_audio"))
        cmd: List[str] = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-i",
            str(source),
        ]
        if bgm.loop:
            cmd += ["-stream_loop", "-1"]
        cmd += ["-i", str(bgm_path)]

        bgm_chain = f"[1:a]atrim=0:{duration:.3f},asetpts=PTS-STARTPTS,volume={bgm.volume:.2f}"
        if bgm.fade_out > 0.05 and duration > bgm.fade_out + 0.1:
            start_fade = max(0.0, duration - bgm.fade_out)
            bgm_chain += f",afade=t=out:st={start_fade:.3f}:d={bgm.fade_out:.3f}"
        if has_orig:
            fc = (
                f"[0:a]volume={bgm.orig_volume:.2f}[a0];"
                f"{bgm_chain}[a1];"
                f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
            )
        else:
            fc = f"{bgm_chain}[aout]"
        cmd += [
            "-filter_complex",
            fc,
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            str(AUDIO_SAMPLE_RATE),
            "-ac",
            str(AUDIO_CHANNELS),
            "-shortest",
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            "-nostats",
            str(output),
        ]
        await self._run_ffmpeg(task, cmd, duration, lambda _s, _e: None)

    def _clip_images_dir(self) -> Path:
        return paths.RUNTIME_DIR / "video_compose_clip_images"

    def clip_image_file(self, image_id: str) -> Path:
        clean = re.sub(r"[^0-9a-f]", "", str(image_id or "").lower())
        if len(clean) != 16:
            raise VideoComposeError("图片片段不存在", status_code=404)
        path = self._clip_images_dir() / f"{clean}.png"
        if not path.is_file():
            raise VideoComposeError("图片片段已失效，请重新上传", status_code=404)
        return path

    def save_clip_image(self, data: bytes, filename: str = "image") -> VideoComposeClipItem:
        from PIL import Image, ImageOps

        if not data:
            raise VideoComposeError("请先选择图片文件")
        if len(data) > MAX_CLIP_IMAGE_BYTES:
            raise VideoComposeError("图片文件不能超过 24 MB")
        try:
            with Image.open(io.BytesIO(data)) as raw:
                img = ImageOps.exif_transpose(raw)
                if img.mode != "RGBA":
                    img = img.convert("RGBA")
                w, h = img.size
                if max(w, h) > MAX_WATERMARK_SIDE:
                    img.thumbnail((MAX_WATERMARK_SIDE, MAX_WATERMARK_SIDE), Image.Resampling.LANCZOS)
                    w, h = img.size
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                png_bytes = buf.getvalue()
        except Exception as exc:
            raise VideoComposeError("无法识别的图片格式", str(exc)) from exc

        image_id = hashlib.sha256(png_bytes).hexdigest()[:16]
        folder = self._clip_images_dir()
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{image_id}.png"
        if not target.is_file():
            target.write_bytes(png_bytes)
        title = Path(str(filename or "图片")).stem[:120] or "图片"
        url = f"/api/video-compose/clip-images/{image_id}"
        return VideoComposeClipItem(
            id=image_id,
            kind="image",
            title=title,
            source="local",
            platform_label="图片",
            local_path="",
            local_dir="",
            duration=3.0,
            width=w,
            height=h,
            fps=30.0,
            size=len(png_bytes),
            has_audio=False,
            cover=url,
            preview_url=url,
            thumb_url=url,
        )

    def _watermarks_dir(self) -> Path:
        return _runtime_dir() / "video_compose_watermarks"

    def _watermark_file(self, image_id: str) -> Path:
        cleaned = re.sub(r"[^0-9a-f]", "", str(image_id or "").lower())[:16]
        if len(cleaned) < 8:
            raise VideoComposeError("水印图片标识不合法")
        return self._watermarks_dir() / f"{cleaned}.png"

    def watermark_image_file(self, image_id: str) -> Path:
        path = self._watermark_file(image_id)
        if not path.is_file():
            raise VideoComposeError("水印图片不存在，请重新选择", status_code=404)
        return path

    def save_watermark_image(self, data: bytes) -> VideoComposeWatermarkImage:
        """把上传的图片统一转成 PNG 存进运行时目录，返回可被合成引用的 id。"""
        from PIL import Image, UnidentifiedImageError

        if not data:
            raise VideoComposeError("没有收到图片内容")
        if len(data) > MAX_WATERMARK_BYTES:
            raise VideoComposeError("水印图片不能超过 5 MB")
        try:
            with Image.open(io.BytesIO(data)) as raw:
                raw.load()
                picture = raw.convert("RGBA")
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise VideoComposeError("这个文件不是可识别的图片", str(exc)) from exc
        if max(picture.size) > MAX_WATERMARK_SIDE:
            ratio = MAX_WATERMARK_SIDE / max(picture.size)
            picture = picture.resize(
                (max(1, round(picture.width * ratio)), max(1, round(picture.height * ratio))),
                Image.LANCZOS,
            )
        buffer = io.BytesIO()
        picture.save(buffer, "PNG")
        payload = buffer.getvalue()
        image_id = hashlib.sha1(payload).hexdigest()[:16]
        path = self._watermarks_dir() / f"{image_id}.png"
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, path)
        return VideoComposeWatermarkImage(
            id=image_id, width=picture.width, height=picture.height
        )

    def list_watermark_fonts(self) -> VideoComposeWatermarkFontList:
        """下拉里的全部字体：内置三款、系统行楷/隶书（缺字体时 available=False）、导入字体。"""
        fonts: List[VideoComposeWatermarkFont] = []
        for family in _WATERMARK_FONT_ORDER:
            if family in _WATERMARK_BUNDLED_FONTS:
                names = _WATERMARK_BUNDLED_FONTS[family]
                regular = _WATERMARK_FONT_ROOT / names["regular"]
                bold = _WATERMARK_FONT_ROOT / names.get("bold", "")
                fonts.append(
                    VideoComposeWatermarkFont(
                        id=family,
                        kind="builtin",
                        available=regular.is_file(),
                        bold=bool(names.get("bold")) and bold.is_file(),
                    )
                )
            else:
                fonts.append(
                    VideoComposeWatermarkFont(
                        id=family,
                        kind="system",
                        available=_system_font_path(family) is not None,
                        bold=False,
                    )
                )
        for font_id, meta in _load_font_index().items():
            path = _watermark_fonts_dir() / str(meta.get("file") or "")
            fonts.append(
                VideoComposeWatermarkFont(
                    id=font_id,
                    kind="custom",
                    name=str(meta.get("name") or font_id),
                    available=path.is_file(),
                    bold=False,
                )
            )
        return VideoComposeWatermarkFontList(fonts=fonts)

    def save_watermark_font(
        self, data: bytes, name: str = ""
    ) -> VideoComposeWatermarkFontUpload:
        """保存导入的字体文件；按内容哈希去重，同名重传不会产生第二份。"""
        from PIL import ImageFont

        if not data:
            raise VideoComposeError("没有收到字体文件")
        if len(data) > MAX_FONT_BYTES:
            raise VideoComposeError("字体文件不能超过 30 MB")
        extension = _font_extension(data)
        if extension is None:
            raise VideoComposeError("只支持 ttf / otf / woff / woff2 字体文件")
        font_id = hashlib.sha1(data).hexdigest()[:16]
        display = " ".join(str(name or "").split())[:40].strip()
        if display.lower().endswith(_WATERMARK_FONT_EXTENSIONS + (".woff", ".woff2")):
            display = display.rsplit(".", 1)[0].strip()
        display = display or "自定义字体"
        path = _watermark_fonts_dir() / f"{font_id}{extension}"
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        try:
            ImageFont.truetype(str(path), 40)
        except OSError as exc:
            with contextlib.suppress(OSError):
                path.unlink()
            raise VideoComposeError("这个字体文件无法解析", str(exc)) from exc
        with _FONT_INDEX_LOCK:
            index = _load_font_index()
            index[font_id] = {
                "name": str((index.get(font_id) or {}).get("name") or display),
                "file": path.name,
                "created_at": _now(),
            }
            _save_font_index(index)
        return VideoComposeWatermarkFontUpload(
            id=font_id, name=index[font_id]["name"]
        )

    def watermark_font_file(self, font_id: str) -> Path:
        path = _custom_font_path(font_id)
        if path is None:
            raise VideoComposeError("字体不存在，请重新导入", status_code=404)
        return path

    def _watermark_picture(self, image_id: str, base: int):
        """按字号等比缩放水印图片/角标：最大边对齐字号。"""
        from PIL import Image

        with Image.open(self.watermark_image_file(image_id)) as raw:
            picture = raw.convert("RGBA")
        scale = base / max(picture.size)
        if abs(scale - 1) > 1e-6:
            picture = picture.resize(
                (max(1, round(picture.width * scale)), max(1, round(picture.height * scale))),
                Image.LANCZOS,
            )
        return picture

    def _watermark_text_picture(self, spec: VideoComposeWatermark, base: int):
        """按字体/字重/颜色/描边渲染文字；描边色按文字亮度自动取黑或白。"""
        from PIL import Image, ImageDraw

        text = spec.text.strip()
        font = _watermark_font(base, spec.weight, spec.font)
        _, faux_bold = _watermark_font_face(spec.font, spec.weight)
        if font is None:
            if not text.isascii():
                raise VideoComposeError("缺少水印字体，无法渲染文字水印", status_code=500)
            from PIL import ImageFont

            font = ImageFont.load_default(size=base)
            faux_bold = False
        red, green, blue = _watermark_color(spec.color)
        stroke = max(1, base // 14) if spec.stroke else 0
        if stroke:
            # 深色字配白描边、浅色字配黑描边，任何底色上都看得清
            luminance = (red * 299 + green * 587 + blue * 114) // 1000
            stroke_fill = (
                (255, 255, 255, 140) if luminance < 150 else (0, 0, 0, 140)
            )
        else:
            stroke_fill = None
        box = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textbbox(
            (0, 0), text, font=font, stroke_width=stroke
        )
        picture = Image.new(
            "RGBA", (box[2] - box[0] + 4, box[3] - box[1] + 4), (0, 0, 0, 0)
        )
        painter = ImageDraw.Draw(picture)
        origin = (2 - box[0], 2 - box[1])
        painter.text(
            origin,
            text,
            font=font,
            fill=(red, green, blue, 255),
            stroke_width=stroke,
            stroke_fill=stroke_fill,
        )
        if faux_bold:
            # 系统行楷/隶书与导入字体没有粗体字重：错开 1px 再画一遍模拟加粗，
            # 与浏览器对单字重字体合成的加粗观感接近
            offset = max(1, base // 36)
            painter.text(
                (origin[0] + offset, origin[1]),
                text,
                font=font,
                fill=(red, green, blue, 255),
                stroke_width=stroke,
                stroke_fill=stroke_fill,
            )
        return picture

    def render_watermark(
        self, spec: VideoComposeWatermark, frame: tuple[int, int], target: Path
    ) -> None:
        """把水印渲染成带透明度的 PNG；叠加交给 ffmpeg，一次编码完成。"""
        from PIL import Image

        base = max(12, round(min(frame) * spec.size / 100))
        alpha = max(1, round(255 * spec.opacity / 100))
        if spec.type == "image":
            picture = self._watermark_picture(spec.image_id, base)
        else:
            text = spec.text.strip()
            icon = self._watermark_picture(spec.icon_id, base) if spec.icon_id else None
            text_picture = self._watermark_text_picture(spec, base) if text else None
            if icon is None and text_picture is None:
                raise VideoComposeError("水印没有可渲染的内容")
            picture = _join_watermark_blocks(
                icon, text_picture, spec.icon_layout, max(2, round(base * 0.25))
            )
        if alpha < 255:
            picture.putalpha(
                picture.getchannel("A").point(lambda value: value * alpha // 255)
            )
        # 文字按上限字号排下来可能比画面还宽：等比缩进画面 94% 以内
        limit_w, limit_h = round(frame[0] * 0.94), round(frame[1] * 0.94)
        if picture.width > limit_w or picture.height > limit_h:
            ratio = min(limit_w / picture.width, limit_h / picture.height)
            picture = picture.resize(
                (max(1, round(picture.width * ratio)), max(1, round(picture.height * ratio))),
                Image.LANCZOS,
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        picture.save(target, "PNG")

    async def _overlay_watermark(
        self, task: Dict[str, Any], source: Path, stamp: Path, target: Path
    ) -> None:
        from PIL import Image

        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise VideoComposeError("缺少音视频处理组件", status_code=500)
        frame = (int(task.get("width") or 0), int(task.get("height") or 0))
        with Image.open(stamp) as probe:
            stamp_size = probe.size
        position = str((task.get("watermark") or {}).get("position") or "br")
        x, y = _watermark_xy(position, frame, stamp_size)
        start = max(95, int(task.get("progress") or 0))
        expected = float(task.get("duration") or 0)
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-i",
            str(source),
            "-i",
            str(stamp),
            "-filter_complex",
            f"[0:v][1:v]overlay={x}:{y}:format=auto[v]",
            "-map",
            "[v]",
            "-map",
            "0:a?",
            *encoder_args(video_encoder()),
            "-pix_fmt",
            "yuv420p",
            "-video_track_timescale",
            "90000",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            "-nostats",
            str(target),
        ]

        def overlay_progress(seconds: float, span: float) -> None:
            ratio = min(1.0, seconds / span) if span else 0.0
            self._touch_progress(task, start + int(ratio * (99 - start)))

        await self._run_ffmpeg(task, cmd, expected, overlay_progress)

    # ------------------------------------------------------------------ 缩略图

    def _thumb_path(self, key: str) -> Path:
        base = re.sub(r"[^0-9A-Za-z_.-]", "_", key)[:60].strip("_") or "thumb"
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
        return _thumbs_dir() / f"{base}_{digest}.jpg"

    def _drop_thumbs(self, key: str) -> None:
        target = self._thumb_path(key)
        with contextlib.suppress(OSError):
            target.unlink()

    def ensure_thumb(self, key: str, source: Path) -> Path:
        target = self._thumb_path(key)
        try:
            source_mtime = source.stat().st_mtime
        except OSError as exc:
            raise VideoComposeError("文件不存在或无法读取", str(exc), status_code=404) from exc
        if target.is_file() and target.stat().st_mtime >= source_mtime:
            return target
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise VideoComposeError("缺少音视频处理组件，无法生成封面", status_code=500)
        # 封面是一次一帧的 ffmpeg 调用：列表一屏几十张同时缺封面时会一起抢 CPU，
        # 这里限流，并且进闸后先复查一次，避免同一个文件被重复抽帧
        with _THUMB_SEMAPHORE:
            if target.is_file() and target.stat().st_mtime >= source_mtime:
                return target
            try:
                info = self._probe(source)
                duration = float(info.get("duration") or 0)
            except VideoComposeError:
                duration = 0.0
            offset = min(5.0, max(0.0, duration * 0.1))
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f"{target.stem}.part.jpg")
            for seek in (offset, 0.0):
                cmd = [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-ss",
                    f"{seek:.3f}",
                    "-i",
                    str(source),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=480:-2",
                    "-q:v",
                    "4",
                    str(temp),
                ]
                try:
                    result = subprocess.run(
                        cmd, capture_output=True, timeout=60, creationflags=_flags()
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    raise VideoComposeError("生成封面失败", str(exc), status_code=500) from exc
                if result.returncode == 0 and temp.is_file() and temp.stat().st_size > 0:
                    os.replace(temp, target)
                    return target
            raise VideoComposeError("这个文件里抽不出画面", status_code=500)

    def clip_source(self, kind: str, ref: str) -> Path:
        path, _, _ = self._resolve_clip(kind, ref)
        return path

    # ------------------------------------------------------------------ 启动

    def start(
        self,
        clips: List[VideoComposeClip],
        filename: str = "",
        mode: str = "auto",
        resolution: str = "source",
        fps: str = "source",
        normalize_audio: bool = True,
        layout: str = "single",
        group_align: str = "pad",
        audio_mix: str = "first",
        fit: str = "contain",
        cell_order: str = "together",
        output_dir: Optional[str] = None,
        groups: Optional[List[Dict[str, Any]]] = None,
        watermark: Optional[Dict[str, Any]] = None,
        bgm: Optional[Dict[str, Any]] = None,
        transition: str = "none",
        transition_duration: float = 0.5,
        quality: str = "standard",
    ) -> VideoComposeTask:
        if not ffmpeg_path():
            raise VideoComposeError("缺少音视频处理组件，无法合成视频", status_code=500)
        watermark_spec: Optional[VideoComposeWatermark] = None
        if watermark:
            try:
                candidate = VideoComposeWatermark(**watermark)
            except (TypeError, ValueError) as exc:
                raise VideoComposeError("水印设置不合法") from exc
            if candidate.active():
                if candidate.type == "image":
                    self.watermark_image_file(candidate.image_id)
                if candidate.icon_id:
                    self.watermark_image_file(candidate.icon_id)
                if candidate.type == "text" and candidate.text.strip():
                    family = candidate.font or "hei"
                    if (
                        family not in _WATERMARK_BUNDLED_FONTS
                        and family not in _WATERMARK_SYSTEM_FAMILIES
                        and _custom_font_path(family) is None
                    ):
                        raise VideoComposeError("所选字体不存在，请重新选择")
                watermark_spec = candidate
        bgm_spec: Optional[VideoComposeBgm] = None
        if bgm:
            try:
                candidate_bgm = VideoComposeBgm(**bgm)
            except (TypeError, ValueError) as exc:
                raise VideoComposeError("背景音乐设置不合法") from exc
            if candidate_bgm.active():
                self.bgm_audio_file(candidate_bgm.audio_id)
                bgm_spec = candidate_bgm
        if len(clips) > MAX_CLIPS:
            raise VideoComposeError(f"一次最多合成 {MAX_CLIPS} 段视频")
        if layout not in LAYOUT_SPECS:
            raise VideoComposeError("不支持的版式")
        group_align = "loop" if group_align == "loop" else "pad"
        audio_mix = audio_mix if audio_mix in ("first", "mix", "mute") else "first"
        # cover 铺满裁切，contain 等比缩放完整显示（留边），blur 完整显示 + 两侧同帧模糊垫底
        fit = fit if fit in ("cover", "blur") else "contain"
        # sequence：同屏格子依次播（先第 1 格，其余停首帧等出场）；together：组内同时播
        cell_order = "sequence" if cell_order == "sequence" else "together"
        # 逐屏编排（每屏一段到九段不等，组内同时播放、组间顺序拼接）
        normalized_groups: List[Dict[str, Any]] = []
        if groups:
            cursor = 0
            for item in groups:
                size = int((item or {}).get("size") or 1)
                group_layout = str((item or {}).get("layout") or "single")
                # 只有一段的屏不必留空位，统一按整屏处理
                if size == 1:
                    group_layout = "single"
                if group_layout not in LAYOUT_SPECS:
                    raise VideoComposeError("不支持的版式")
                cols, rows = LAYOUT_SPECS[group_layout]
                if size < 1 or size > cols * rows:
                    raise VideoComposeError(f"每屏最多 {cols * rows} 段视频")
                normalized_groups.append({"size": size, "layout": group_layout})
                cursor += size
            if cursor != len(clips):
                raise VideoComposeError("分屏设置与片段数量不一致")
            # 全是一段一屏时回退到原有顺序拼接路线，保留免转码快路径
            if all(item["size"] == 1 and item["layout"] == "single" for item in normalized_groups):
                normalized_groups = []

        material_index: Optional[Dict[str, Dict[str, Any]]] = None
        if any(clip.kind == "material" for clip in clips):
            from ..routers import library as library_router

            material_index = {
                str(item.get("id")): item for item in library_router.collect_materials()
            }

        prepared: List[Dict[str, Any]] = []
        total = 0.0
        for clip in clips:
            if clip.kind == "image":
                path = self.clip_image_file(clip.ref)
                from PIL import Image

                with Image.open(path) as im:
                    iw, ih = im.size
                span = max(0.5, min(30.0, float(clip.duration or 3.0)))
                title = path.stem
                prepared.append(
                    {
                        "kind": "image",
                        "ref": clip.ref,
                        "title": title,
                        "source": "local",
                        "path": str(path),
                        "start": 0.0,
                        "end": round(span, 3),
                        "duration": round(span, 3),
                        "ken_burns": bool(getattr(clip, "ken_burns", False)),
                        "speed": 1.0,
                        "volume": 0.0,
                        "rotate": int(getattr(clip, "rotate", 0) or 0),
                        "info": {
                            "width": iw,
                            "height": ih,
                            "duration": span,
                            "fps": 30.0,
                            "has_audio": False,
                        },
                    }
                )
                total += span
                continue
            path, title, source = (
                self._resolve_material(clip.ref, material_index)
                if clip.kind == "material"
                else self._resolve_clip(clip.kind, clip.ref)
            )
            info = self._probe(path)
            duration = float(info.get("duration") or 0)
            if duration <= 0:
                raise VideoComposeError(f"「{title}」读不出时长，无法参与合成")
            start = max(0.0, min(float(clip.start or 0), max(0.0, duration - 0.05)))
            end = float(clip.end) if clip.end is not None else duration
            end = min(duration, end)
            if end - start < 0.05:
                raise VideoComposeError(f"「{title}」的裁切区间不合法")
            speed = max(0.5, min(2.0, float(getattr(clip, "speed", 1.0) or 1.0)))
            volume = max(0.0, min(2.0, float(getattr(clip, "volume", 1.0) if getattr(clip, "volume", None) is not None else 1.0)))
            rotate = int(getattr(clip, "rotate", 0) or 0)
            if rotate not in (0, 90, 180, 270):
                rotate = 0
            prepared.append(
                {
                    "kind": clip.kind,
                    "ref": clip.ref,
                    "title": title,
                    "source": source,
                    "path": str(path),
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "speed": round(speed, 2),
                    "volume": round(volume, 2),
                    "rotate": rotate,
                    "duration": duration,
                    "info": info,
                }
            )
            total += (end - start) / speed

        target_dir = (
            self._writable_dir(output_dir)
            if output_dir
            else self._writable_dir(self.get_settings().output_dir)
        )
        name = self._safe_filename(filename)
        output = self._unique_output(target_dir, name)
        mode = "transcode" if mode == "transcode" else "auto"

        if resolution == "source":
            width = _even(int(prepared[0]["info"].get("width") or 0))
            height = _even(int(prepared[0]["info"].get("height") or 0))
        elif resolution == "auto":
            # 按素材自动：画幅 = 格子数 × 首段素材原始尺寸，每格比例与素材一致，contain 也不留黑边
            base_width = _even(int(prepared[0]["info"].get("width") or 0))
            base_height = _even(int(prepared[0]["info"].get("height") or 0))
            if base_width <= 0 or base_height <= 0:
                raise VideoComposeError("读不出首段分辨率，无法按素材自动设置画幅")
            if normalized_groups:
                # 逐屏编排各屏版式可能不同，以第一个多段屏的网格作为画幅基准
                multi = next((item for item in normalized_groups if item["size"] > 1), None)
                cols, rows = LAYOUT_SPECS[multi["layout"]] if multi else (1, 1)
            else:
                cols, rows = LAYOUT_SPECS[layout]
            width, height = base_width * cols, base_height * rows
            if max(width, height) > 7680:
                # 多格拼起来超上限时整体等比缩小到上限内
                ratio = 7680 / max(width, height)
                width = _even(int(width * ratio))
                height = _even(int(height * ratio))
        else:
            width_text, _, height_text = resolution.partition("x")
            width = _even(int(width_text))
            height = _even(int(height_text))
        if fps == "source":
            first_fps = float(prepared[0]["info"].get("fps") or 0)
            fps_expr = str(prepared[0]["info"].get("fps_expr") or "") or "30"
            if _fps_value(fps_expr) <= 0:
                fps_expr = "30"
            fps_value = first_fps if first_fps > 0 else 30.0
        else:
            fps_value = float(fps)
            fps_expr = f"{fps_value:.3f}".rstrip("0").rstrip(".")
        if normalized_groups:
            # auto 的画幅由「格子数 × 素材宽高」得出，本身就能整除各格；再取 12 的倍数会切掉几像素重新产生黑边
            if resolution != "auto":
                # 逐屏编排里每屏格子数可能不同：宽高取 12 的倍数，1/2/3 分格都能整除且格子宽高为偶数
                if width >= 24:
                    width = (width // 12) * 12
                if height >= 24:
                    height = (height // 12) * 12
        else:
            cols, rows = LAYOUT_SPECS[layout]
            if cols * rows > 1:
                # 每格尺寸取整数倍，保证宫格拼回去正好是用户选的分辨率
                width = _even(_even(width) // cols) * cols
                height = _even(_even(height) // rows) * rows
        if not (16 <= width <= 7680 and 16 <= height <= 7680):
            raise VideoComposeError("分辨率超出支持范围（16–7680）")
        if not (1 <= fps_value <= 120):
            raise VideoComposeError("帧率超出支持范围（1–120）")

        if normalized_groups:
            group_slices: List[List[Dict[str, Any]]] = []
            cursor = 0
            for item in normalized_groups:
                group_slices.append(prepared[cursor : cursor + item["size"]])
                cursor += item["size"]
            output_duration = sum(
                _group_duration(group, cell_order) for group in group_slices
            )
        else:
            cols, rows = LAYOUT_SPECS[layout]
            group_size = cols * rows
            group_slices = [
                prepared[index : index + group_size]
                for index in range(0, len(prepared), group_size)
            ]
            # 成品时长：同时播每组取最长的一段，依次播取各段之和
            output_duration = (
                total
                if group_size <= 1
                else sum(
                    _group_duration(group, cell_order) for group in group_slices
                )
            )

        if normalized_groups:
            # 只有多段同屏的屏才参与「版式」判定：最后单独一段的屏不算改动版式
            multi_layouts = [
                item["layout"] for item in normalized_groups if item["size"] > 1
            ]
            if not multi_layouts:
                display_layout = "single"
            elif all(value == multi_layouts[0] for value in multi_layouts):
                display_layout = multi_layouts[0]
            else:
                display_layout = "mixed"
            sizes = [item["size"] for item in normalized_groups if item["size"] > 1]
            group_size = (
                sizes[0]
                if sizes and all(value == sizes[0] for value in sizes)
                else 1
            )
        else:
            display_layout = layout

        transition = transition if transition in ("fade", "dissolve") else "none"
        transition_duration = max(0.2, min(2.0, float(transition_duration or 0.5)))
        quality = quality if quality in ("fast", "high") else "standard"
        task_id = f"vc_{uuid.uuid4().hex[:10]}"
        tmp_dir = target_dir / ".video_compose_tmp" / task_id
        plan = {
            "clips": [
                {
                    "kind": item["kind"],
                    "ref": item["ref"],
                    "start": item["start"],
                    "end": item["end"],
                    "duration": item["duration"] if item["kind"] == "image" else None,
                    "ken_burns": bool(item.get("ken_burns", False)),
                    "speed": item["speed"],
                    "volume": item["volume"],
                    "rotate": item["rotate"],
                }
                for item in prepared
            ],
            "mode": mode,
            "resolution": resolution,
            "fps": fps,
            "normalize_audio": bool(normalize_audio),
            "layout": display_layout,
            "group_align": group_align,
            "audio_mix": audio_mix,
            "fit": fit,
            "cell_order": cell_order,
            "groups": normalized_groups,
            "transition": transition,
            "transition_duration": round(transition_duration, 2),
            "quality": quality,
            "filename": name,
            "output_dir": str(target_dir),
            "watermark": watermark_spec.model_dump() if watermark_spec else None,
            "bgm": bgm_spec.model_dump() if bgm_spec else None,
        }
        task: Dict[str, Any] = {
            "id": task_id,
            "status": "queued",
            "stage": "",
            "stage_index": 0,
            "stage_total": len(group_slices),
            "progress": 0,
            "title": prepared[0]["title"] if len(prepared) == 1 else name,
            "filename": name,
            "clip_count": len(prepared),
            "duration": round(output_duration, 3),
            "width": width,
            "height": height,
            "fps": round(fps_value, 3),
            "fps_expr": fps_expr,
            "mode": mode,
            "actual_mode": "",
            "normalize_audio": bool(normalize_audio),
            "layout": display_layout,
            "group_align": group_align,
            "audio_mix": audio_mix,
            "fit": fit,
            "cell_order": cell_order,
            "groups": normalized_groups,
            "group_size": group_size,
            "group_count": len(group_slices),
            "transition": transition,
            "transition_duration": round(transition_duration, 2),
            "quality": quality,
            "output_dir": self._display_path(target_dir),
            "output_path": str(output),
            "part_path": str(output.with_name(f"{output.stem}.part{output.suffix}")),
            "tmp_dir": str(tmp_dir),
            "output_size": None,
            "error": None,
            "watermark": watermark_spec.model_dump() if watermark_spec else None,
            "bgm": bgm_spec.model_dump() if bgm_spec else None,
            "plan": plan,
            "clips": [
                {
                    key: item.get(key)
                    for key in ("kind", "path", "start", "end", "ken_burns", "speed", "volume", "rotate", "duration", "info")
                }
                for item in prepared
            ],
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id))
        return self._public(task)

    def _safe_filename(self, raw: str) -> str:
        name = _INVALID_NAME.sub("_", str(raw or "")).strip(" .")
        if not name:
            name = f"合成视频_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        if not name.lower().endswith(".mp4"):
            name = f"{name}.mp4"
        stem = Path(name).stem
        if stem.upper() in _WINDOWS_RESERVED:
            name = f"_{name}"
        return name

    def _unique_output(self, directory: Path, name: str) -> Path:
        target = directory / name
        if not target.exists():
            return target
        stem = Path(name).stem
        index = 1
        while True:
            candidate = directory / f"{stem} ({index}).mp4"
            if not candidate.exists():
                return candidate
            index += 1

    async def cancel(self, task_id: str) -> VideoComposeTask:
        task = self._task_of(task_id)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        part = Path(str(task.get("part_path") or "")) if task.get("part_path") else None
        runner = self._runners.get(task_id)
        if runner is not None and not runner.done():
            runner.cancel()
        proc = self._procs.get(task_id)
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
        task["status"] = "canceled"
        task["stage"] = ""
        task["error"] = "已取消合成"
        task["finished_at"] = _now()
        if part is not None:
            with contextlib.suppress(OSError):
                part.unlink()
        self._cleanup_tmp(task)
        task.pop("part_path", None)
        self._persist()
        return self._public(task)

    # ------------------------------------------------------------------ 执行

    def _can_copy(self, task: Dict[str, Any]) -> bool:
        clips = task.get("clips") or []
        if not clips:
            return False
        # 水印要叠一层画面，只能走「拼接后再编码一次」的转码路线
        if task.get("watermark"):
            return False
        # 多格画面必然要重排像素，没有不转码的路
        if int(task.get("group_size") or 1) > 1:
            return False
        if str(task.get("transition") or "none") != "none" and len(clips) > 1:
            return False
        first = clips[0]["info"]
        # 模糊背景要合成前景与背景两路画面，任何情况都得重编码
        if str(task.get("fit") or "contain") == "blur":
            return False
        # 完整显示要等比缩放并补黑边，规格和素材不一致时必须转码
        if str(task.get("fit") or "contain") == "contain":
            target = (int(task.get("width") or 0), int(task.get("height") or 0))
            source = (int(first.get("width") or 0), int(first.get("height") or 0))
            if target[0] and target[1] and target != source:
                return False
        # 没有音轨时音量归一没有意义，不因为它把整条任务拖去转码
        if task.get("normalize_audio") and any(
            bool((clip.get("info") or {}).get("has_audio")) for clip in clips
        ):
            return False
        for clip in clips:
            if clip.get("kind") == "image":
                return False
            info = clip["info"]
            duration = float(clip.get("duration") or 0)
            if abs(float(clip.get("speed") or 1.0) - 1.0) > 1e-3:
                return False
            if abs(float(clip.get("volume") if clip.get("volume") is not None else 1.0) - 1.0) > 1e-3:
                return False
            if int(clip.get("rotate") or 0) != 0:
                return False
            if float(clip.get("start") or 0) > 0.05:
                return False
            if duration and float(clip.get("end") or 0) < duration - 0.05:
                return False
            if (
                int(info.get("width") or 0),
                int(info.get("height") or 0),
                round(float(info.get("fps") or 0), 3),
                str(info.get("vcodec") or ""),
                str(info.get("pix_fmt") or ""),
                str(info.get("time_base") or ""),
            ) != (
                int(first.get("width") or 0),
                int(first.get("height") or 0),
                round(float(first.get("fps") or 0), 3),
                str(first.get("vcodec") or ""),
                str(first.get("pix_fmt") or ""),
                str(first.get("time_base") or ""),
            ):
                return False
            if bool(info.get("has_audio")) != bool(first.get("has_audio")):
                return False
            if info.get("has_audio") and (
                str(info.get("acodec") or ""),
                int(info.get("sample_rate") or 0),
                int(info.get("channels") or 0),
            ) != (
                str(first.get("acodec") or ""),
                int(first.get("sample_rate") or 0),
                int(first.get("channels") or 0),
            ):
                return False
        return True

    def _concat_list(self, task: Dict[str, Any], paths: List[Path]) -> Path:
        tmp_dir = Path(str(task["tmp_dir"]))
        tmp_dir.mkdir(parents=True, exist_ok=True)
        listing = tmp_dir / "concat.txt"
        lines = []
        for path in paths:
            escaped = str(path).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return listing

    def _segment_command(
        self,
        task: Dict[str, Any],
        clip: Dict[str, Any],
        output: Path,
        width: Optional[int] = None,
        height: Optional[int] = None,
        normalize: Optional[bool] = None,
    ) -> List[str]:
        """单段裁切 + 缩放裁切铺满成格子规格；多格版式里用来生成每个格子的素材。"""
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise VideoComposeError("缺少音视频处理组件", status_code=500)
        Path(str(task["tmp_dir"])).mkdir(parents=True, exist_ok=True)
        start = float(clip.get("start") or 0)
        raw_duration = max(0.05, float(clip.get("end") or 0) - start)
        speed = max(0.5, min(2.0, float(clip.get("speed") or 1.0)))
        volume = max(0.0, min(2.0, float(clip.get("volume") if clip.get("volume") is not None else 1.0)))
        rotate = int(clip.get("rotate") or 0)
        out_duration = max(0.05, raw_duration / speed)
        info = clip.get("info") or {}
        has_audio = bool(info.get("has_audio")) and volume > 0.01
        width = int(width or task.get("width") or 0) or 1280
        height = int(height or task.get("height") or 0) or 720
        fps_expr = str(task.get("fps_expr") or "30")
        fit_mode = str(task.get("fit") or "contain")

        pre_v: List[str] = []
        if rotate == 90:
            pre_v.append("transpose=1")
        elif rotate == 180:
            pre_v.append("transpose=1,transpose=1")
        elif rotate == 270:
            pre_v.append("transpose=2")
        if abs(speed - 1.0) > 1e-3:
            pre_v.append(f"setpts=PTS/{speed:.4f}")
        pre_prefix = (",".join(pre_v) + ",") if pre_v else ""

        if fit_mode == "cover":
            # 铺满格子：先按短边放大到覆盖整格，再居中裁掉多余部分，不留黑边
            vf = (
                f"{pre_prefix}"
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},"
                f"setsar=1,fps={fps_expr},format=yuv420p"
            )
        elif fit_mode == "blur":
            # 模糊背景：同一帧铺满格子后缩小模糊再放大垫底，完整画面等比叠在中间，
            # 两侧不再是纯黑；先缩到 1/8 再模糊，避免大画幅上 boxblur 半径过大拖慢编码
            small_width = max(16, (width // 8) // 2 * 2)
            small_height = max(16, (height // 8) // 2 * 2)
            vf = (
                f"[0:v]{pre_prefix}split=2[bgsrc][fgsrc];"
                f"[bgsrc]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},scale={small_width}:{small_height},"
                f"boxblur=luma_radius=6:luma_power=2,"
                f"scale={width}:{height}:flags=bicubic[bgb];"
                f"[fgsrc]scale={width}:{height}:force_original_aspect_ratio=decrease[fgb];"
                f"[bgb][fgb]overlay=(W-w)/2:(H-h)/2,"
                f"setsar=1,fps={fps_expr},format=yuv420p[vout]"
            )
        else:
            # 完整显示：等比缩放到能放进格子，四周补黑边，画面不裁切
            vf = (
                f"{pre_prefix}"
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
                f"setsar=1,fps={fps_expr},format=yuv420p"
            )
        if str(clip.get("kind") or "") == "image":
            fps_num = _fps_value(fps_expr) or 30.0
            frames = max(1, int(round(out_duration * fps_num)))
            if clip.get("ken_burns"):
                kb_vf = (
                    f"{pre_prefix}"
                    f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
                    f"crop={width * 2}:{height * 2},"
                    f"zoompan=z='min(zoom+0.0012,1.15)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps_expr},"
                    f"setsar=1,format=yuv420p"
                )
            else:
                kb_vf = vf
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-loop",
                "1",
                "-t",
                f"{out_duration:.3f}",
                "-i",
                str(clip["path"]),
                "-f",
                "lavfi",
                "-t",
                f"{out_duration:.3f}",
                "-i",
                f"anullsrc=channel_layout=stereo:sample_rate={AUDIO_SAMPLE_RATE}",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
            ]
            if fit_mode == "blur" and not clip.get("ken_burns"):
                cmd += ["-filter_complex", kb_vf, "-map", "[vout]"]
            else:
                cmd += ["-vf", kb_vf]
            cmd += [
                *_quality_encoder_args(str(task.get("quality") or "standard")),
                "-pix_fmt",
                "yuv420p",
                "-video_track_timescale",
                "90000",
                "-c:a",
                "aac",
                "-b:a",
                AUDIO_BITRATE,
                "-ar",
                str(AUDIO_SAMPLE_RATE),
                "-ac",
                str(AUDIO_CHANNELS),
                "-shortest",
                "-progress",
                "pipe:1",
                "-nostats",
                str(output),
            ]
            return cmd
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{raw_duration:.3f}",
            "-i",
            str(clip["path"]),
        ]
        if not has_audio:
            cmd += [
                "-f",
                "lavfi",
                "-t",
                f"{out_duration:.3f}",
                "-i",
                f"anullsrc=channel_layout=stereo:sample_rate={AUDIO_SAMPLE_RATE}",
            ]
        cmd += [
            "-map",
            "0:a:0" if has_audio else "1:a:0",
        ]
        if fit_mode == "blur":
            cmd += ["-filter_complex", vf, "-map", "[vout]"]
        else:
            cmd += ["-map", "0:v:0", "-vf", vf]
        cmd += [
            *_quality_encoder_args(str(task.get("quality") or "standard")),
            "-pix_fmt",
            "yuv420p",
            "-video_track_timescale",
            "90000",
            "-avoid_negative_ts",
            "make_zero",
            "-c:a",
            "aac",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            str(AUDIO_SAMPLE_RATE),
            "-ac",
            str(AUDIO_CHANNELS),
        ]
        if normalize is None:
            normalize = bool(task.get("normalize_audio")) and task.get("audio_mix") != "mute"
        af_parts: List[str] = []
        if has_audio:
            if abs(speed - 1.0) > 1e-3:
                af_parts.append(f"atempo={speed:.4f}")
            if abs(volume - 1.0) > 1e-3:
                af_parts.append(f"volume={volume:.2f}")
            if normalize:
                af_parts.append(LOUDNORM)
        if af_parts:
            cmd += ["-af", ",".join(af_parts)]
        if not has_audio:
            cmd += ["-shortest"]
        cmd += ["-progress", "pipe:1", "-nostats", str(output)]
        return cmd

    async def _run_ffmpeg(
        self,
        task: Dict[str, Any],
        cmd: List[str],
        expected: float,
        on_seconds,
    ) -> None:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_flags(),
        )
        self._procs[str(task["id"])] = proc
        stderr_chunks: List[str] = []

        async def read_stderr() -> None:
            assert proc.stderr is not None
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                stderr_chunks.append(line.decode("utf-8", "ignore"))
                if len(stderr_chunks) > 40:
                    stderr_chunks.pop(0)

        stderr_task = asyncio.create_task(read_stderr())
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "ignore").strip()
                if not text or "=" not in text:
                    continue
                key, _, value = text.partition("=")
                if key not in ("out_time_us", "out_time_ms"):
                    continue
                try:
                    seconds = int(value) / 1_000_000
                except ValueError:
                    continue
                if expected > 0:
                    on_seconds(max(0.0, min(seconds, expected)), expected)
            code = await proc.wait()
        finally:
            await stderr_task
        if code != 0:
            lines = [
                ln.strip()
                for ln in "".join(stderr_chunks).strip().splitlines()
                if ln.strip()
            ]
            raise VideoComposeError(lines[-1] if lines else "音视频处理失败", status_code=500)

    def _touch_progress(
        self,
        task: Dict[str, Any],
        progress: int,
        stage: Optional[str] = None,
        stage_index: Optional[int] = None,
        force: bool = False,
    ) -> None:
        changed = False
        if stage is not None and task.get("stage") != stage:
            task["stage"] = stage
            changed = True
        if stage_index is not None and int(task.get("stage_index") or 0) != stage_index:
            task["stage_index"] = stage_index
            changed = True
        value = max(0, min(99, int(progress)))
        if value != task.get("progress"):
            task["progress"] = value
            changed = True
        if not changed:
            return
        now = time.monotonic()
        last = self._persist_at.get(str(task["id"]), 0.0)
        if force or now - last >= 1.0:
            self._persist_at[str(task["id"])] = now
            self._persist()

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        async with self._semaphore:
            if task.pop("_cancel", False):
                return
            task["status"] = "processing"
            task["stage"] = "probing"
            task["progress"] = 0
            self._persist()
            try:
                await self._compose(task)
            except asyncio.CancelledError:
                task["status"] = "canceled"
                task["stage"] = ""
                task["error"] = "已取消合成"
                task["finished_at"] = _now()
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                self._cleanup_tmp(task)
                self._persist()
                raise
            except Exception as exc:  # noqa: BLE001
                with contextlib.suppress(OSError):
                    Path(str(task.get("part_path") or "")).unlink()
                self._cleanup_tmp(task)
                if task.get("status") == "canceled":
                    return
                utils.logger.warning(f"[VideoCompose] 合成失败 {task_id}: {exc}")
                task["status"] = "failed"
                task["stage"] = ""
                task["error"] = getattr(exc, "message", "") or str(exc) or "合成失败"
                task["finished_at"] = _now()
                self._persist()
                notifications.emit(
                    type="video_compose.failed",
                    category="download",
                    level="bad",
                    title_key="notification.videoComposeFailed.title",
                    title_params={
                        "title": str(task.get("filename") or ""),
                        "platform": "local",
                    },
                    body_key="notification.videoComposeFailed.body",
                    body_params={},
                    detail=str(exc) or "",
                    dedupe_key=f"video_compose:{task_id}:failed",
                    action={"kind": "video_compose", "ref": task_id},
                    origin="manual",
                    toast=True,
                )
            finally:
                task.pop("part_path", None)
                task.pop("tmp_dir", None)
                self._procs.pop(task_id, None)
                self._runners.pop(task_id, None)
                self._persist_at.pop(task_id, None)

    def _cleanup_tmp(self, task: Dict[str, Any]) -> None:
        tmp_dir = str(task.get("tmp_dir") or "")
        if not tmp_dir:
            return
        with contextlib.suppress(OSError):
            shutil.rmtree(tmp_dir, ignore_errors=True)
        # 并发任务共用这个父目录，只有空了才删得掉
        with contextlib.suppress(OSError):
            Path(tmp_dir).parent.rmdir()

    async def _compose(self, task: Dict[str, Any]) -> None:
        clips = task.get("clips") or []
        total = float(task.get("duration") or 0)
        part = Path(str(task["part_path"]))
        part.parent.mkdir(parents=True, exist_ok=True)

        if task.get("groups") or int(task.get("group_size") or 1) > 1:
            await self._compose_layout(task)
            return

        if self._can_copy(task):
            try:
                task["actual_mode"] = "copy"
                self._touch_progress(task, 0, stage="concat", force=True)
                listing = self._concat_list(task, [Path(str(item["path"])) for item in clips])
                cmd = [
                    ffmpeg_path() or "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(listing),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    "-progress",
                    "pipe:1",
                    "-nostats",
                    str(part),
                ]

                def copy_progress(seconds: float, expected: float) -> None:
                    self._touch_progress(task, int(seconds / expected * 99) if expected else 0)

                await self._run_ffmpeg(task, cmd, total, copy_progress)
                await self._finalize(task, part)
                return
            except Exception as exc:  # noqa: BLE001
                utils.logger.info(
                    f"[VideoCompose] 直接拼接失败，改用统一转码: {exc}"
                )
                with contextlib.suppress(OSError):
                    part.unlink()
                self._cleanup_tmp(task)

        task["actual_mode"] = "transcode"
        clip_total = len(clips)
        prepare_weight = 0.85
        prepared_paths: List[Path] = []
        done_duration = 0.0
        for index, clip in enumerate(clips, start=1):
            if task.get("_cancel"):
                raise asyncio.CancelledError()
            clip_duration = _clip_span(clip)
            base = done_duration
            self._touch_progress(
                task,
                int(base / total * prepare_weight * 100) if total else 0,
                stage="preparing",
                stage_index=index,
                force=True,
            )
            segment = Path(str(task["tmp_dir"])) / f"seg_{index - 1:03d}.mp4"
            cmd = self._segment_command(task, clip, segment)

            def segment_progress(seconds: float, expected: float) -> None:
                if total <= 0:
                    return
                ratio = (base + min(seconds, clip_duration)) / total
                self._touch_progress(task, int(ratio * prepare_weight * 100))

            await self._run_ffmpeg(task, cmd, clip_duration, segment_progress)
            if not segment.is_file() or segment.stat().st_size <= 0:
                raise VideoComposeError(
                    f"「{clip.get('title') or '片段'}」转码后没有生成文件", status_code=500
                )
            prepared_paths.append(segment)
            done_duration += clip_duration

        if task.get("_cancel"):
            raise asyncio.CancelledError()
        self._touch_progress(
            task, int(prepare_weight * 100), stage="concat", stage_index=clip_total, force=True
        )
        concat_base = prepare_weight * 100
        transition = str(task.get("transition") or "none")
        if transition in ("fade", "dissolve") and len(prepared_paths) > 1:
            cmd = self._transition_concat_command(
                prepared_paths,
                [_clip_span(clip) for clip in clips],
                part,
                transition=transition,
                duration=float(task.get("transition_duration") or 0.5),
            )
        else:
            listing = self._concat_list(task, prepared_paths)
            cmd = [
                ffmpeg_path() or "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(listing),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                "-progress",
                "pipe:1",
                "-nostats",
                str(part),
            ]

        def concat_progress(seconds: float, expected: float) -> None:
            ratio = min(1.0, seconds / expected) if expected else 0.0
            self._touch_progress(task, int(concat_base + ratio * (99 - concat_base)))

        await self._run_ffmpeg(task, cmd, total, concat_progress)
        await self._finalize(task, part)

    def _transition_concat_command(
        self,
        paths: List[Path],
        durations: List[float],
        output: Path,
        *,
        transition: str,
        duration: float,
    ) -> List[str]:
        """用 xfade + acrossfade 拼接已标准化规格的片段。"""
        ffmpeg = ffmpeg_path() or "ffmpeg"
        xf_name = "fadeblack" if transition == "fade" else "fade"
        cmd: List[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
        for p in paths:
            cmd += ["-i", str(p)]
        filters: List[str] = []
        v_prev = "[0:v]"
        a_prev = "[0:a]"
        acc = max(0.05, durations[0])
        for idx in range(1, len(paths)):
            cur_dur = max(0.05, durations[idx])
            td = max(0.1, min(duration, acc * 0.4, cur_dur * 0.4))
            offset = max(0.0, acc - td)
            v_next = f"[v{idx}]" if idx < len(paths) - 1 else "[vout]"
            a_next = f"[a{idx}]" if idx < len(paths) - 1 else "[aout]"
            filters.append(
                f"{v_prev}[{idx}:v]xfade=transition={xf_name}:duration={td:.3f}:offset={offset:.3f}{v_next}"
            )
            filters.append(f"{a_prev}[{idx}:a]acrossfade=d={td:.3f}{a_next}")
            v_prev = v_next
            a_prev = a_next
            acc = offset + cur_dur
        cmd += [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            *encoder_args(video_encoder()),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            AUDIO_BITRATE,
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            "-nostats",
            str(output),
        ]
        return cmd

    # ------------------------------------------------------------------ 版式合成

    def _layout_geometry(
        self, task: Dict[str, Any], layout: Optional[str] = None
    ) -> tuple[int, int, int, int]:
        cols, rows = LAYOUT_SPECS.get(
            str(layout or task.get("layout") or "single"), (1, 1)
        )
        width = int(task.get("width") or 0)
        height = int(task.get("height") or 0)
        return cols, rows, _even(width // cols), _even(height // rows)

    def _grid_layout_expr(self, cols: int, rows: int) -> str:
        """xstack 的 layout：每格位置写成前面格子宽/高的累加。"""
        cells: List[str] = []
        for row in range(rows):
            for col in range(cols):
                x = "+".join(["0"] + [f"w{row * cols + k}" for k in range(col)])
                y = "+".join(["0"] + [f"h{k * cols}" for k in range(row)])
                cells.append(f"{x}_{y}")
        return "|".join(cells)

    def _group_command(
        self,
        task: Dict[str, Any],
        group: List[Dict[str, Any]],
        index: int,
        cols: int,
        rows: int,
        cell_width: int,
        cell_height: int,
    ) -> tuple[List[str], Path, float]:
        """把一组片段拼成一屏：逐格缩放裁切铺满 → 叠加 → 按声音策略出音轨。"""
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise VideoComposeError("缺少音视频处理组件", status_code=500)
        tmp_dir = Path(str(task["tmp_dir"]))
        output = tmp_dir / f"group_{index:03d}.mp4"
        fps_expr = str(task.get("fps_expr") or "30")
        sequential = str(task.get("cell_order") or "together") == "sequence"
        # 依次播放时格子各占自己的时段，循环/补齐都无从谈起
        loop = not sequential and str(task.get("group_align") or "pad") == "loop"
        mix_mode = str(task.get("audio_mix") or "first")
        normalize = bool(task.get("normalize_audio")) and mix_mode != "mute"
        duration = _group_duration(group, "sequence" if sequential else "together")
        offsets = _group_offsets(group, "sequence" if sequential else "together")
        empty = max(0, cols * rows - len(group))

        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
        for cell in range(len(group)):
            segment = tmp_dir / f"seg_{index:03d}_{cell:02d}.mp4"
            if loop:
                # 循环模式：短片段整段循环到组时长（画面与声音一起循环）
                cmd += ["-stream_loop", "-1", "-i", str(segment)]
            else:
                cmd += ["-i", str(segment)]
        for _ in range(empty):
            cmd += [
                "-f",
                "lavfi",
                "-t",
                f"{duration:.3f}",
                "-i",
                f"color=c=black:s={cell_width}x{cell_height}:r={fps_expr}",
            ]

        slots = cols * rows
        filters: List[str] = []
        for slot in range(slots):
            if slot >= len(group):
                # 最后一组不满，空位补黑
                filters.append(f"[{slot}:v]format=yuv420p,setsar=1[v{slot}]")
                continue
            if loop:
                filters.append(
                    f"[{slot}:v]trim=duration={duration:.3f},setpts=PTS-STARTPTS,"
                    f"fps={fps_expr},format=yuv420p,setsar=1[v{slot}]"
                )
            elif sequential:
                # 依次播放：没轮到的格子停在首帧（tpad start 复制首帧），
                # 播完定格末帧等到自己这一屏结束；多补的部分由输出 -t 截掉
                stop_span = max(0.0, duration - offsets[slot]) + 1.0
                filters.append(
                    f"[{slot}:v]setpts=PTS-STARTPTS,fps={fps_expr},format=yuv420p,"
                    f"setsar=1,tpad=start_mode=clone:start_duration={offsets[slot]:.3f}:"
                    f"stop_mode=clone:stop_duration={stop_span:.3f}[v{slot}]"
                )
            else:
                # 短片段播完定格在最后一帧补足组时长，多补的部分由输出 -t 截掉
                filters.append(
                    f"[{slot}:v]setpts=PTS-STARTPTS,fps={fps_expr},format=yuv420p,"
                    f"setsar=1,tpad=stop_mode=clone:stop_duration={duration:.3f}[v{slot}]"
                )

        stacked = "".join(f"[v{slot}]" for slot in range(slots))
        if slots == 1:
            # 单格屏没有要叠的画面，xstack 要求 inputs>=2，直接原样透传
            filters.append("[v0]null[vstack]")
        elif cols == 2 and rows == 1:
            filters.append(f"{stacked}hstack=inputs=2[vstack]")
        elif cols == 1 and rows == 2:
            filters.append(f"{stacked}vstack=inputs=2[vstack]")
        else:
            filters.append(
                f"{stacked}xstack=inputs={slots}:"
                f"layout={self._grid_layout_expr(cols, rows)}[vstack]"
            )
        # 逐屏编排里各组格子数不同，格子取整后可能差几像素；兜底缩放到统一画幅再拼接
        target_width = int(task.get("width") or 0)
        target_height = int(task.get("height") or 0)
        vout_label = "vstack"
        if cell_width * cols != target_width or cell_height * rows != target_height:
            filters.append(
                f"[vstack]scale={target_width}:{target_height}:flags=bicubic[vfit]"
            )
            vout_label = "vfit"

        audio_chain = (
            f"apad=whole_dur={duration:.3f},atrim=0:{duration:.3f},asetpts=N/SR/TB"
        )
        if sequential and mix_mode != "mute":
            # 依次播放：轮到哪格出哪格的声音，按出场时间延迟后叠进同一条音轨
            labels = ""
            for cell in range(len(group)):
                span = _clip_span(group[cell])
                delay_ms = int(round(offsets[cell] * 1000))
                filters.append(
                    f"[{cell}:a]apad=whole_dur={span:.3f},atrim=0:{span:.3f},"
                    f"asetpts=N/SR/TB,adelay=delays={delay_ms}:all=1[a{cell}]"
                )
                labels += f"[a{cell}]"
            tail = f",{LOUDNORM},aresample={AUDIO_SAMPLE_RATE}" if normalize else ""
            if len(group) == 1:
                filters.append(f"{labels}anull{tail}[aout]")
            else:
                filters.append(
                    f"{labels}amix=inputs={len(group)}:duration=longest:"
                    f"normalize=0{tail}[aout]"
                )
        elif mix_mode == "first":
            tail = f",{LOUDNORM},aresample={AUDIO_SAMPLE_RATE}" if normalize else ""
            filters.append(f"[0:a]{audio_chain}{tail}[aout]")
        elif mix_mode == "mix":
            labels = "".join(f"[a{cell}]" for cell in range(len(group)))
            for cell in range(len(group)):
                filters.append(f"[{cell}:a]{audio_chain}[a{cell}]")
            tail = f",{LOUDNORM},aresample={AUDIO_SAMPLE_RATE}" if normalize else ""
            if len(group) == 1:
                filters.append(f"{labels}anull{tail}[aout]")
            else:
                filters.append(
                    f"{labels}amix=inputs={len(group)}:duration=longest:"
                    f"normalize=0{tail}[aout]"
                )

        cmd += ["-filter_complex", ";".join(filters), "-map", f"[{vout_label}]"]
        if mix_mode != "mute":
            cmd += ["-map", "[aout]"]
        cmd += [
            "-t",
            f"{duration:.3f}",
            *_quality_encoder_args(str(task.get("quality") or "standard")),
            "-pix_fmt",
            "yuv420p",
            "-video_track_timescale",
            "90000",
            "-avoid_negative_ts",
            "make_zero",
        ]
        if mix_mode != "mute":
            cmd += [
                "-c:a",
                "aac",
                "-b:a",
                AUDIO_BITRATE,
                "-ar",
                str(AUDIO_SAMPLE_RATE),
                "-ac",
                str(AUDIO_CHANNELS),
            ]
        cmd += ["-progress", "pipe:1", "-nostats", str(output)]
        return cmd, output, duration

    async def _compose_layout(self, task: Dict[str, Any]) -> None:
        clips = task.get("clips") or []
        part = Path(str(task["part_path"]))
        part.parent.mkdir(parents=True, exist_ok=True)
        task["actual_mode"] = "transcode"
        group_meta = task.get("groups") or []
        if group_meta:
            groups: List[List[Dict[str, Any]]] = []
            group_layouts: List[str] = []
            cursor = 0
            for item in group_meta:
                size = int(item.get("size") or 1)
                groups.append(clips[cursor : cursor + size])
                group_layouts.append(str(item.get("layout") or "single"))
                cursor += size
            if cursor != len(clips):
                raise VideoComposeError("分屏设置与片段数量不一致", status_code=500)
        else:
            cols, rows = LAYOUT_SPECS.get(str(task.get("layout") or "single"), (1, 1))
            group_size = cols * rows
            groups = [
                clips[index : index + group_size]
                for index in range(0, len(clips), group_size)
            ]
            group_layouts = [str(task.get("layout") or "single")] * len(groups)
        clip_total = sum(
            max(0.05, float(clip["end"]) - float(clip["start"])) for clip in clips
        ) or 1.0
        output_duration = float(task.get("duration") or 0) or 1.0
        tmp_dir = Path(str(task["tmp_dir"]))
        tmp_dir.mkdir(parents=True, exist_ok=True)

        # 1) 每段先转成所在屏的单元格尺寸：后面组内叠加只做拼图，不再逐段缩放
        done = 0.0
        for group_index, group in enumerate(groups):
            _, _, cell_width, cell_height = self._layout_geometry(
                task, group_layouts[group_index]
            )
            for cell, clip in enumerate(group):
                if task.get("_cancel"):
                    raise asyncio.CancelledError()
                clip_duration = max(
                    0.05, float(clip["end"]) - float(clip["start"])
                )
                base = done
                self._touch_progress(
                    task,
                    int(base / clip_total * _LAYOUT_PREPARE_WEIGHT * 100),
                    stage="preparing",
                    stage_index=group_index + 1,
                    force=True,
                )
                segment = tmp_dir / f"seg_{group_index:03d}_{cell:02d}.mp4"
                # 响度归一留到每组成品上做一次，避免逐段归一后再混音叠两次
                cmd = self._segment_command(
                    task,
                    clip,
                    segment,
                    width=cell_width,
                    height=cell_height,
                    normalize=False,
                )

                def segment_progress(
                    seconds: float, expected: float, base: float = base, span: float = clip_duration
                ) -> None:
                    ratio = (base + min(seconds, span)) / clip_total
                    self._touch_progress(
                        task, int(ratio * _LAYOUT_PREPARE_WEIGHT * 100)
                    )

                await self._run_ffmpeg(task, cmd, clip_duration, segment_progress)
                if not segment.is_file() or segment.stat().st_size <= 0:
                    raise VideoComposeError(
                        f"「{clip.get('title') or '片段'}」转码后没有生成文件",
                        status_code=500,
                    )
                done += clip_duration

        # 2) 每组拼成一屏
        group_paths: List[Path] = []
        group_done = 0.0
        base_progress = _LAYOUT_PREPARE_WEIGHT * 100
        for index, group in enumerate(groups):
            if task.get("_cancel"):
                raise asyncio.CancelledError()
            cols, rows, cell_width, cell_height = self._layout_geometry(
                task, group_layouts[index]
            )
            cmd, group_path, group_duration = self._group_command(
                task, group, index, cols, rows, cell_width, cell_height
            )
            self._touch_progress(
                task,
                int(base_progress + group_done / output_duration * _LAYOUT_GROUP_WEIGHT * 100),
                stage="preparing",
                stage_index=index + 1,
                force=True,
            )
            base = group_done

            def group_progress(
                seconds: float, expected: float, base: float = base
            ) -> None:
                ratio = (base + min(seconds, expected)) / output_duration
                self._touch_progress(
                    task,
                    int(base_progress + ratio * _LAYOUT_GROUP_WEIGHT * 100),
                )

            await self._run_ffmpeg(task, cmd, group_duration, group_progress)
            if not group_path.is_file() or group_path.stat().st_size <= 0:
                raise VideoComposeError(
                    f"第 {index + 1} 组没有生成画面", status_code=500
                )
            group_paths.append(group_path)
            group_done += group_duration

        # 3) 组与组顺序拼接
        concat_base = (_LAYOUT_PREPARE_WEIGHT + _LAYOUT_GROUP_WEIGHT) * 100
        self._touch_progress(
            task, int(concat_base), stage="concat", stage_index=len(groups), force=True
        )
        listing = self._concat_list(task, group_paths)
        cmd = [
            ffmpeg_path() or "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            "-nostats",
            str(part),
        ]

        def concat_progress(seconds: float, expected: float) -> None:
            ratio = min(1.0, seconds / expected) if expected else 0.0
            self._touch_progress(task, int(concat_base + ratio * (99 - concat_base)))

        await self._run_ffmpeg(task, cmd, output_duration, concat_progress)
        await self._finalize(task, part)

    async def _finalize(self, task: Dict[str, Any], part: Path) -> None:
        if not part.is_file() or part.stat().st_size <= 0:
            raise VideoComposeError("合成完成但没有生成文件", status_code=500)
        target = Path(str(task["output_path"]))
        target.parent.mkdir(parents=True, exist_ok=True)
        bgm = task.get("bgm")
        if bgm and bgm.get("audio_id"):
            bgm_dir = Path(str(task.get("tmp_dir") or "")) if task.get("tmp_dir") else target.parent
            bgm_dir.mkdir(parents=True, exist_ok=True)
            mixed = bgm_dir / f"bgm_mixed{target.suffix}"
            self._touch_progress(task, max(92, int(task.get("progress") or 0)), stage="finalizing", force=True)
            await self._mix_bgm(task, part, mixed, VideoComposeBgm(**bgm))
            if not mixed.is_file() or mixed.stat().st_size <= 0:
                raise VideoComposeError("背景音乐混音没有生成文件", status_code=500)
            part = mixed
        watermark = task.get("watermark")
        if watermark:
            # 拼接产物先叠水印、再整体编码一次；音频直通，画质只损失这一道
            stamp_dir = Path(str(task.get("tmp_dir") or "")) if task.get("tmp_dir") else target.parent
            stamp_dir.mkdir(parents=True, exist_ok=True)
            stamp = stamp_dir / "watermark.png"
            self.render_watermark(
                VideoComposeWatermark(**watermark),
                (int(task.get("width") or 0), int(task.get("height") or 0)),
                stamp,
            )
            merged = stamp_dir / f"watermarked{target.suffix}"
            self._touch_progress(task, max(95, int(task.get("progress") or 0)), stage="finalizing", force=True)
            await self._overlay_watermark(task, part, stamp, merged)
            if not merged.is_file() or merged.stat().st_size <= 0:
                raise VideoComposeError("水印合成没有生成文件", status_code=500)
            with contextlib.suppress(OSError):
                if target.exists():
                    target.unlink()
            merged.replace(target)
            task["actual_mode"] = "transcode"
        else:
            with contextlib.suppress(OSError):
                if target.exists():
                    target.unlink()
            part.replace(target)
        self._cleanup_tmp(task)
        task["progress"] = 100
        task["status"] = "completed"
        task["stage"] = ""
        task["output_size"] = target.stat().st_size
        task["finished_at"] = _now()
        self._persist()
        notifications.emit(
            type="video_compose.completed",
            category="download",
            level="good",
            title_key="notification.videoComposeCompleted.title",
            title_params={"title": target.stem, "platform": "local"},
            body_key="notification.videoComposeCompleted.body",
            body_params={
                "clips": int(task.get("clip_count") or 0),
                "duration": _mmss(float(task.get("duration") or 0)),
                "size": int(task.get("output_size") or 0),
            },
            dedupe_key=f"video_compose:{task.get('id')}:completed",
            action={"kind": "video_compose", "ref": str(task.get("id") or "")},
            origin="manual",
            toast=True,
        )

    async def shutdown(self) -> None:
        for task_id, runner in list(self._runners.items()):
            if not runner.done():
                task = self._tasks.get(task_id)
                if task is not None:
                    task["_cancel"] = True
                runner.cancel()
                proc = self._procs.get(task_id)
                if proc is not None and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
        self._persist()


video_compose_manager = VideoComposeManager()
