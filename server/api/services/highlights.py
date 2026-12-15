# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光剪辑：长视频 → 转写 → 话题分段 → 模型打分 → 高光片段。

- 转写复用字幕模块的 SenseVoice/Whisper 链路（``subtitle_manager.transcribe_path``），
  结果按「文件 mtime + size」缓存，同一素材重复分析不重跑转写；
- 分段不是纯 TextTiling：词汇低谷、显式话语标记、停顿时长三信号融合，再用动态
  规划把段长约束在 18–72 秒（目标 34 秒）。**这一步仍覆盖全片**，因为高光要有
  参照系——只有把整条片子按话题切开，才谈得上「哪几段比其余的好」；
- 打分把段落列表编号后交给模型，**模型只能引用段号、不许输出秒数**，时间边界
  完全由分段结果决定，消除时间戳幻觉；
- 定型做首句修剪（模型给起点句序号 + 本地碎片句兜底），只按长度判断碎片句，
  不按「以这个/那个开头」——那会把「这个世界是可以作弊的」这类开场钩子误杀；
- **筛选只留高光**（``select_highlights``）：打分后按分数线收敛到几段，落盘的
  ``segments`` 就是这几段，不再是全片每一段。全片切分结果压成 ``timeline``
  保留（只有时间与分数），供概览条画出「高光落在片子的哪个位置」。
- **无对白的动作段单独补候选**（``build_action_segments``）：短剧常有整场打斗
  一句台词都没有，只按对白分段时这段根本不存在，成品还会在打斗中间截断；
  用「电平连续偏高 + 无对白 + 有声音事件」补成 ``kind=action`` 的段，没有文本
  四维分，只按声音强度折算总分。P1.0 再加上 2fps 帧差运动与镜头切换密度，
  避免纯爆炸声把静态烟雾选成动作高光。

结果落盘：``.runtime/highlights/index.json``（左栏打标用）+ ``{hash}.json``（完整结果）。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import math
import os
import re
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import paths
from media_downloader.ffmpeg import ffmpeg_path

from . import audio_scene, model_settings, visual_action
from ._background import BackgroundTaskMixin
from .subtitle import SubtitleError, subtitle_manager

PROMPT_VERSION = 1
RESTART_INTERRUPTED = "服务重启，分析已中断"
MAX_CONCURRENT = 1
# 一次交给模型的段落数上限：再多就分批，避免长视频把上下文撑爆
MAX_SEGMENTS_PER_CALL = 40
# 转写只占 0–60%，其余留给分段/打分/定型，进度条不会长时间卡在 100%
_TRANSCRIBE_WEIGHT = 60
THUMB_WORKERS = 3

# 分段参数（docs/16 §4.2）
SEG_MIN_SECONDS = 18.0
SEG_MAX_SECONDS = 72.0
SEG_TARGET_SECONDS = 34.0
W_LEXICAL = 2.2
W_MARKER = 1.0
W_PAUSE = 1.0
W_FRAGMENT = 1.2
# 段长偏离惩罚的系数。切点收益单次可达 2–4，系数太小时 DP 会一路贴着下限切
# （实测 0.06 时 590 秒素材切出 28 段、中位 20 秒）；系数太大则段长整齐但边界
# 变差——0.7 时切点被迫落在「八沟附近啊…」这种承接句上。0.35 是两者的平衡点。
DEV_PENALTY = 0.35
# 下一句以语气词开头时不该当话题起点：「啊呃这一点…」是上一句的尾巴，
# 停顿时长信号会把它误判成强边界，这里反向扣回来。
W_FILLER = 0.8
LEADING_FILLERS = ("呃", "啊", "嗯", "额", "哦", "诶", "唉")
# 短视频平台（竖屏）自动出片的硬门槛。候选池仍保留低分/高信息量段给合集，
# 但自动发 Shorts 时不能把“脱离上下文听不懂”的段硬推出去。
SHORTS_MIN_SCORE = 5.5
SHORTS_MIN_HOOK = 4.0
SHORTS_MIN_STANDALONE = 4.0
# 段首如果是这些承接词，说明上一刀切在句子中间：能往后推就往后推，
# 推不动也至少把 risky 标出来，不能当完整开头直接发布。
MID_SENTENCE_STARTS = ("然后", "所以", "但是", "不过", "而且", "接着", "于是")
# 只在边界分数的局部峰值处切：宁可段长一点，也不切在语义半截
PEAK_WINDOW = 2
PEAK_MIN_SCORE = 0.6
PAUSE_FULL_SECONDS = 0.8
FRAGMENT_MAX_CHARS = 8
# 首句修剪：段首若是短碎片就往后推，最多推这么多句、且不超过段长的这个比例
TRIM_MAX_STEPS = 3
TRIM_MAX_RATIO = 0.3

# 切片/合集两套权重，同一份打分结果的不同加权（docs/16 §5.1）
SHORTS_WEIGHTS = {"hook": 0.40, "standalone": 0.35, "insight": 0.15, "emotion": 0.10}
COMP_WEIGHTS = {"hook": 0.20, "standalone": 0.20, "insight": 0.35, "emotion": 0.25}
# 声音强度（喊叫/笑声/掌声/动作音效）只补 10%：四维按原比例占其余 90%，
# 先观察会不会把选段带偏，再决定要不要加码。
SOUND_WEIGHT = 0.10
# 片内各段声音强度差小于这个值视为没有区分度，整维不参与打分
SOUND_SPREAD_MIN = 0.05
# 相对映射下限：最静的段不给 0，安静论述本身不是缺点
SOUND_FLOOR = 2.0
# 独立性太低的段只标风险，不在这里排除——它可能照样够格当高光
STANDALONE_RISK = 3.0

# 动作段：短剧常有整场打斗一句台词都没有，只按对白分段时这段根本进不了候选，
# 成品还会在打斗中间截断。用「电平连续高 + 无对白 + 有声音事件」单独补一段。
# 电平阈值相对全片中位电平取，绝对下限只防整条极安静的片子把底噪当动作
ACTION_LOUD_RATIO = 0.5
ACTION_LOUD_FLOOR = 0.015
# 动作段最短时长：几秒钟的碰撞声只是转场
ACTION_MIN_SECONDS = 6.0
# 上限按 Shorts 的完播窗口收紧：超过 45 秒只留视觉/声音联合得分最高的窗口。
ACTION_MAX_SECONDS = 45.0
# 长动作段裁剪后的目标长度：取原段 70%，落在 20–45 秒之间。
ACTION_TRIM_RATIO = 0.70
# 视觉动作分下限；低于它且声音事件也不强时，不硬算动作段。
ACTION_VISUAL_FLOOR = 0.10
# 声音事件 90 分位达到这个值，视为爆炸/撞击足够强，允许无画面运动的段保留。
ACTION_EVENT_STRONG = 0.45
# 两段高能之间安静不到这个秒数就并成同一次动作
ACTION_GAP_SECONDS = 3.0
# 与对白段留的缝：切在话音中间会很突兀
ACTION_SPEECH_PAD = 0.5
# 区间内 YAMNet 帧强度的 90 分位下限：纯 BGM 铺满的间奏电平也高，但不该算动作
ACTION_EVENT_MIN = 0.10
# 一条片子最多补两段动作，再多就把对白段挤掉了
ACTION_MAX_COUNT = 2

# 高光筛选（docs/16 §5.2）：分段覆盖全片，但落盘只留够格的几段
HIGHLIGHT_FLOOR = 5.0
# 主分数线留不够 3 段时逐级下调；三档都留不到就按分数取前几名
HIGHLIGHT_FALLBACK = (4.5, 4.0)
HIGHLIGHT_MIN_KEEP = 3
# 长素材（一小时能切上百段）不设上限会筛出三四十条，等于没收窄
HIGHLIGHT_MAX_KEEP = 12

DISCOURSE_MARKERS = (
    "那么",
    "第二个",
    "第三个",
    "首先",
    "其次",
    "然后",
    "结果",
    "所以",
    "总之",
    "其实",
    "但是",
    "不过",
    "因此",
    "接下来",
    "最后",
    "总结",
    "举个例子",
    "比如说",
    "换句话说",
    "回到",
    "另外",
    "第一",
)
SENTENCE_END = ("。", "？", "！", "?", "!", ".", "…", "；", ";")
EMOTION_WORDS = ("！", "太", "真的", "竟然", "居然", "特别", "疯", "爽", "难受", "气", "笑")

KIND_LABELS = {
    "claim": "观点",
    "method": "方法",
    "conclusion": "结论",
    "story": "叙事",
    "transition": "过渡",
}

STAGE_LABELS = {
    "queued": "排队中",
    "transcribing": "转写语音",
    "segmenting": "切分话题段",
    "scoring": "模型打分",
    "settling": "修边与去重",
    "thumbing": "生成缩略图",
}

SYSTEM_PROMPT = """你是资深的短视频编辑，负责从长视频里挑出值得单独发布的段落。
用户会给你一份按话题切好的段落列表，每段带段号、起点 [分:秒] 和全文。
你的任务是给每一段打分，输出严格 JSON，不要输出 Markdown，不要输出任何解释。

JSON 结构：
{
  "segments": [
    {
      "i": 1,
      "hook": 0,
      "insight": 0,
      "emotion": 0,
      "standalone": 0,
      "kind": "claim",
      "why": "不超过 30 字的点评",
      "trim": 1
    }
  ]
}

字段规则：
- hook：前 3 秒抓人程度。开场就是反直觉判断、尖锐提问、具体数字给高分；寒暄、指代前文给低分。
- insight：信息密度。有具体方法、案例、结论给高分；纯铺垫、场景描述给低分。
- emotion：情绪强度。有起伏、有态度给高分；平铺直叙给低分。
- standalone：脱离上下文能不能看懂。开头出现「这个」「那个」「对吧」「然后呢」「先说一下」这类
  承接前文的表达，或结尾话没说完，一律给低分；自成一个完整意思才给高分。这一项最严格。
- kind 只能取：claim（观点）、method（方法）、conclusion（结论）、story（叙事）、transition（过渡）。
  纯承接、举例铺垫、自我否定式过场一律算 transition。
- why 必须写清「好在哪」或「差在哪」，要能对应到原文内容，不要写「内容不错」这类空话。
- trim：这一段应该从本段第几句开始截（1 表示原样从头）。开头若是「对吧」「然后呢」「就那天」这类
  依附句，给出应该跳过的句数。trim 不能大于本段的句数。
- 所有分数是 0–10 的整数。
- **绝对不允许输出时间秒数**，时间边界由段落自己固定，你只能引用段号 i。
- 每一段都必须有结果，i 从 1 连续到 N，不要漏段、不要合并段。"""


class HighlightsError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


# ---------------------------------------------------------------- 路径与存储


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _runtime_dir() -> Path:
    # 数据目录可以在运行时切换，不能把 RUNTIME_DIR 做成模块级常量
    return paths.RUNTIME_DIR


def _highlights_dir() -> Path:
    return _runtime_dir() / "highlights"


def _index_path() -> Path:
    return _highlights_dir() / "index.json"


def _thumbs_root() -> Path:
    return _highlights_dir() / "thumbs"


def file_key(material_id: str) -> str:
    """素材 id 里有冒号（``social:dy:123``），不能直接当文件名。"""
    return hashlib.sha1(str(material_id).encode("utf-8")).hexdigest()[:16]


def _record_path(material_id: str) -> Path:
    return _highlights_dir() / f"{file_key(material_id)}.json"


def _transcript_path(material_id: str) -> Path:
    return _highlights_dir() / "transcripts" / f"{file_key(material_id)}.json"


def _thumb_dir(material_id: str) -> Path:
    return _thumbs_root() / file_key(material_id)


def thumb_path(material_id: str, index: int) -> Path:
    return _thumb_dir(material_id) / f"seg{int(index):02d}.jpg"


def _read_json(path: Path) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path: Path, payload: Any, indent: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=indent)
    os.replace(temp, path)


def _delete_quietly(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


# ---------------------------------------------------------------- 素材解析


def material_index() -> Dict[str, Dict[str, Any]]:
    """素材 id → 条目。走 library 的汇总（有缓存），调用方负责丢到线程里。"""
    from ..routers import library as library_router

    return {str(item.get("id")): item for item in library_router.collect_materials()}


def resolve_material(
    material_id: str, index: Optional[Dict[str, Dict[str, Any]]] = None
) -> Tuple[Path, Dict[str, Any]]:
    from ..routers import library as library_router

    if index is None:
        index = material_index()
    material = index.get(str(material_id))
    if material is None:
        raise HighlightsError("素材不存在或已被删除", status_code=404)
    if material.get("type") != "video" or not material.get("local_path"):
        raise HighlightsError("这条素材还没有落盘的视频文件")
    raw = str(material.get("local_path") or "")
    try:
        path = library_router.resolve_material_path(raw)
    except Exception as exc:  # HTTPException 或文件缺失
        raise HighlightsError("素材文件已被移动或删除", str(exc), status_code=404) from exc
    return path, material


def fingerprint_of(path: Path) -> Dict[str, Any]:
    stat = path.stat()
    return {"mtime": round(float(stat.st_mtime), 3), "size": int(stat.st_size)}


# ---------------------------------------------------------------- 规格探测


def _probe_cache_path() -> Path:
    """上一版按页探测留下的缓存，仅用于一次性迁移进 ``media_specs`` 索引。"""
    return _highlights_dir() / "probe.json"


def build_sources(
    index: Dict[str, Dict[str, Any]],
    analyzed: Dict[str, Dict[str, Any]],
    keyword: str = "",
    only: str = "all",
    limit: int = 0,
    offset: int = 0,
    series: str = "",
    season: Optional[int] = None,
) -> Dict[str, Any]:
    """左栏列表：可分析的视频素材 + 已分析标记 + 时长/分辨率。

    口径与视频生成（``video_compose.list_clips``）一致：先按素材库顺序建条目、
    筛完再分页。规格一律从 ``media_specs`` 索引读取：下载落盘时已由后台线程
    ffprobe 写入，这里**不启动任何 ffprobe**，缺条目只排进后台队列，本次先返回
    0，下次刷新即有值。以前是每次请求都把 1500+ 条全量探一遍，冷启动十几秒。

    ``series`` + ``season`` 是「按剧分组」展开某一季时的过滤：整季按季、集正序
    返回，不受素材库的整理时间影响。

    ``limit=0`` 表示不分页（全量返回，兼容脚本与旧调用）。
    返回 ``items / total / analyzed_count / offset / has_more``。
    """
    from ..routers import library as library_router
    from . import media_specs
    from .video_compose import _series_fields

    # 兼容上一版的高光探测缓存：同 key（路径|mtime|size）直接迁进统一索引
    legacy = _read_json(_probe_cache_path())
    legacy = legacy if isinstance(legacy, dict) else {}


    hidden = library_router.hidden_material_ids()
    ordered = library_router.sorted_materials(
        [
            material
            for material in index.values()
            if material.get("type") == "video"
            and material.get("local")
            and material.get("local_path")
            and str(material.get("id") or "") not in hidden
        ],
        "time",
    )

    items: List[Dict[str, Any]] = []
    for material in ordered:
        material_id = str(material.get("id") or "")
        record = analyzed.get(material_id) or {}
        title = str(material.get("title") or "")
        series_key, series_name, season_no, episode_no = _series_fields(
            title, material.get("episode_index")
        )
        items.append(
            {
                "material_id": material_id,
                "title": title,
                "author": str(material.get("author") or ""),
                "platform": str(material.get("platform_label") or ""),
                "cover": str(material.get("cover") or ""),
                # 先只带分析结果里的时长；文件规格等分页后只给当前页补
                "duration": float(record.get("duration") or 0),
                "width": 0,
                "height": 0,
                "analyzed": bool(record),
                "segment_count": int(record.get("segment_count") or 0),
                "analyzed_at": str(record.get("analyzed_at") or ""),
                "series_key": series_key,
                "series_name": series_name,
                "season_no": season_no,
                "episode_no": episode_no,
            }
        )

    word = str(keyword or "").strip().lower()
    if word:
        items = [
            item
            for item in items
            if word in str(item.get("title") or "").lower()
            or word in str(item.get("author") or "").lower()
        ]
    if only == "analyzed":
        items = [item for item in items if item.get("analyzed")]
    elif only == "pending":
        items = [item for item in items if not item.get("analyzed")]

    series_key = str(series or "").strip()
    if series_key:
        items = [item for item in items if item.get("series_key") == series_key]
        if season is not None:
            items = [item for item in items if item.get("season_no") == int(season)]
        # 整季拉取按「季、集」正序，不受素材库的整理时间影响
        items.sort(
            key=lambda item: (
                item.get("season_no") == 0,
                item.get("season_no") or 0,
                item.get("episode_no") or 10**6,
                item.get("title") or "",
            )
        )
    elif season is not None:
        items = [item for item in items if item.get("season_no") == int(season)]

    total = len(items)
    analyzed_count = sum(1 for item in items if item.get("analyzed"))
    start = max(0, int(offset or 0))
    page = items[start : start + limit] if limit > 0 else items[start:]

    # 路径解析 + 规格查询只对本次返回的这一页做：``resolve_material_path`` 每次都
    # 要 resolve 数据根目录，1500 条全跑一遍光这一步就要几秒。
    missing: List[Path] = []
    for item in page:
        material_id = item["material_id"]
        try:
            path = resolve_material(material_id, index)[0]
            stat = path.stat()
        except (HighlightsError, OSError):
            continue
        info = media_specs.spec_for(path)
        if not info:
            legacy_info = legacy.get(f"{path}|{stat.st_mtime:.3f}|{stat.st_size}")
            if isinstance(legacy_info, dict) and legacy_info:
                media_specs.put(path, legacy_info)
                info = legacy_info
        if info:
            if info.get("duration"):
                item["duration"] = float(info["duration"])
            item["width"] = int(info.get("width") or 0)
            item["height"] = int(info.get("height") or 0)
            # 老缓存只有宽高时长，缺 vcodec/fps 的条目补一次完整探测
            if not info.get("vcodec"):
                missing.append(path)
        else:
            missing.append(path)

    # 缺规格的条目交给后台线程探测，本次请求直接返回（不阻塞首屏）
    if missing:
        media_specs.schedule_many(missing, refresh=True)
    # 存量素材（钩子上线前下载的）补进索引：后台串行探测，不等它
    media_specs.warm_library()

    return {
        "items": page,
        "total": total,
        "analyzed_count": analyzed_count,
        "offset": start,
        "has_more": bool(limit > 0 and start + len(page) < total),
    }


def build_source_series(
    index: Dict[str, Dict[str, Any]],
    analyzed: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """「按剧分组」的轻量目录：剧 → 季 → 集数 + 已分析条数。

    与视频生成共用 ``video_compose.series_catalog``，保证两边拆剧口径一致；
    逐集明细仍走 ``build_sources(series=..., season=...)``，展开某一季时再拉。
    """
    from ..routers import library as library_router
    from .video_compose import quick_material_path, series_catalog

    hidden = library_router.hidden_material_ids()
    materials = [
        material
        for material in index.values()
        if material.get("type") == "video"
        and material.get("local")
        and material.get("local_path")
        and str(material.get("id") or "") not in hidden
        and quick_material_path(str(material.get("local_path"))) is not None
    ]
    catalog, loose = series_catalog(materials)

    series: List[Dict[str, Any]] = []
    for item in catalog:
        seasons: List[Dict[str, Any]] = []
        for season in item["seasons"]:
            ids = season["ids"]
            seasons.append(
                {
                    "season": season["season"],
                    "count": season["count"],
                    "analyzed": sum(1 for mid in ids if mid in analyzed),
                    "episode_min": season["episode_min"],
                    "episode_max": season["episode_max"],
                    "missing": season["missing"],
                }
            )
        series.append(
            {
                "key": item["key"],
                "name": item["name"],
                "source": item["source"],
                "platform_label": item["platform_label"],
                "count": item["count"],
                "analyzed": sum(season["analyzed"] for season in seasons),
                "loose": item["loose"],
                "seasons": seasons,
            }
        )
    return {"series": series, "loose": loose}


# ---------------------------------------------------------------- 文本与分段


_CJK_OR_WORD = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]")


def _tokens(text: str) -> set:
    """中文按相邻二字组、英文数字按词。

    单字不进集合：中文口播里「的/是/我」几乎句句都有，混进单字会让任意两句的
    相似度都被抬到 0.2 以上，低谷深度失去区分度——这正是纯 TextTiling 在这类
    素材上分段失败的原因（docs/16 §4.2）。
    """
    units = _CJK_OR_WORD.findall(str(text or "").lower())
    if len(units) < 2:
        return set(units)
    return {units[i] + units[i + 1] for i in range(len(units) - 1)}


def _cosine(left: set, right: set) -> float:
    if not left or not right:
        return 0.0
    inter = len(left & right)
    return inter / math.sqrt(len(left) * len(right))


def _starts_mid_sentence(text: str) -> bool:
    """段首是不是上一句的尾巴。

    只认强信号：以“了/的”开头且后面紧跟标点（“了，还好……”），或者以
    “然后/所以/但是/不过/而且”这类承接词开头。不要把所有“这/那”都判死，
    “这个世界是可以作弊的”本身是完整钩子。
    """
    body = str(text or "").strip()
    if not body:
        return True
    if body.startswith(("了", "的")) and (
        len(body) == 1 or body[1] in "，,、。；;：:"
    ):
        return True
    return body.startswith(MID_SENTENCE_STARTS)


def _is_fragment(text: str) -> bool:
    """依附句判定。

    两条规则，都只看长度，不看「以这个/那个开头」——那条规则会把
    「这个世界是可以作弊的」误杀（docs/16 §4.4 踩过的坑）：
    1. 去掉标点后只剩一两个字的是纯语气词（「啊。」「呃，」），必然依附前文；
    2. 短于 8 字且没有句末标点的，是话没说完。
    """
    body = str(text or "").strip()
    if not body:
        return True
    plain = re.sub(r"[^\w\u4e00-\u9fff]", "", body)
    if len(plain) <= 2:
        return True
    return len(body) <= FRAGMENT_MAX_CHARS and not body.endswith(SENTENCE_END)


def shorts_quality(segment: Dict[str, Any]) -> bool:
    """Shorts 自动出片的硬门槛，不用于合集候选。

    - 动作段没有文本，只看 ``shorts`` 分数；
    - 对白段必须同时满足钩子、独立性和总分，避免把“了，还好……”发出去。
    """
    try:
        score = float(segment.get("shorts") or 0)
    except (TypeError, ValueError):
        return False
    if score < SHORTS_MIN_SCORE:
        return False
    if str(segment.get("kind") or "") == "action":
        return True
    try:
        hook = float(segment.get("hook") or 0)
        standalone = float(segment.get("standalone") or 0)
    except (TypeError, ValueError):
        return False
    return hook >= SHORTS_MIN_HOOK and standalone >= SHORTS_MIN_STANDALONE


def boundary_scores(cues: Sequence[Tuple[float, float, str]]) -> List[float]:
    """在 cues[i] 与 cues[i+1] 之间切开的收益，长度 = len(cues)。

    ``scores[i]`` 对应「第 i 句之后切开」，最后一个元素恒为 0（片尾无需切）。
    """
    n = len(cues)
    scores = [0.0] * n
    if n < 2:
        return scores
    for i in range(n - 1):
        left: set = set()
        for cue in cues[max(0, i - 2) : i + 1]:
            left |= _tokens(cue[2])
        right: set = set()
        for cue in cues[i + 1 : i + 4]:
            right |= _tokens(cue[2])
        lexical = 1.0 - _cosine(left, right)

        head = str(cues[i + 1][2] or "").strip()[:8]
        marker = 1.0 if head.startswith(DISCOURSE_MARKERS) else 0.0

        gap = max(0.0, float(cues[i + 1][0]) - float(cues[i][1]))
        pause = min(1.0, gap / PAUSE_FULL_SECONDS)

        fragment = 1.0 if _is_fragment(cues[i + 1][2]) else 0.0
        filler = 1.0 if str(cues[i + 1][2] or "").strip().startswith(LEADING_FILLERS) else 0.0

        scores[i] = (
            W_LEXICAL * lexical
            + W_MARKER * marker
            + W_PAUSE * pause
            - W_FRAGMENT * fragment
            - W_FILLER * filler
        )
    return scores


def local_peaks(scores: Sequence[float]) -> set:
    """边界分数的局部峰值：比左右各 PEAK_WINDOW 个位置都不低，且过最低门槛。"""
    peaks: set = set()
    total = len(scores)
    for index in range(total - 1):
        low = max(0, index - PEAK_WINDOW)
        high = min(total - 1, index + PEAK_WINDOW)
        window = list(scores[low : high + 1])
        if scores[index] >= max(window) and scores[index] >= PEAK_MIN_SCORE:
            peaks.add(index)
    return peaks


def _dp_spans(
    cues: Sequence[Tuple[float, float, str]],
    scores: Sequence[float],
    peaks: Optional[set],
) -> Optional[List[Tuple[int, int]]]:
    """约束下的最优切分；无解返回 None（由调用方放宽约束重试）。"""
    n = len(cues)
    neg = -1e9
    best = [neg] * (n + 1)
    prev = [-1] * (n + 1)
    best[0] = 0.0
    for j in range(1, n + 1):
        end_t = float(cues[j - 1][1])
        for i in range(j - 1, -1, -1):
            dur = end_t - float(cues[i][0])
            if dur > SEG_MAX_SECONDS and i < j - 1:
                break
            if best[i] == neg:
                continue
            is_tail = j == n
            # 首段同样受下限约束，否则开头会被切出三五秒的碎段；
            # 只有片尾允许短于下限（宁可留一个短尾，也不硬并进前一段讲两件事）
            if dur < SEG_MIN_SECONDS and not is_tail:
                continue
            if peaks is not None and i > 0 and (i - 1) not in peaks:
                continue
            gain = scores[i - 1] if i > 0 else 0.0
            deviation = abs(dur - SEG_TARGET_SECONDS) / SEG_TARGET_SECONDS
            candidate = best[i] + gain - DEV_PENALTY * deviation * 10.0
            if candidate > best[j]:
                best[j] = candidate
                prev[j] = i
    if best[n] == neg:
        return None
    spans: List[Tuple[int, int]] = []
    cursor = n
    while cursor > 0 and prev[cursor] >= 0:
        start = prev[cursor]
        spans.append((start, cursor))
        cursor = start
    spans.reverse()
    return spans or [(0, n)]


def segment_cues(
    cues: Sequence[Tuple[float, float, str]],
    scores: Optional[List[float]] = None,
    peaks_only: bool = True,
) -> List[Tuple[int, int]]:
    """动态规划求切点，返回 ``[(start_idx, end_idx_exclusive), ...]``。

    目标：切点收益之和尽可能大，同时每段时长贴近 34 秒；段长硬约束 18–72 秒
    （片尾允许短于下限）。默认只在边界分数的局部峰值处切，切不出段时自动
    放宽为全位置可选——宁可段长不整齐，也不能整条片子出不来候选。
    """
    n = len(cues)
    if n == 0:
        return []
    if n == 1:
        return [(0, 1)]
    if scores is None:
        scores = boundary_scores(cues)

    spans = _dp_spans(cues, scores, local_peaks(scores) if peaks_only else None)
    if spans is None:
        if peaks_only:
            return segment_cues(cues, scores, peaks_only=False)
        return [(0, n)]

    # 片尾碎段（<12 秒）并进前一段：单独成条太短，留着只是噪声
    if len(spans) >= 2:
        tail_start, tail_end = spans[-1]
        tail_dur = float(cues[tail_end - 1][1]) - float(cues[tail_start][0])
        prev_start = spans[-2][0]
        merged_dur = float(cues[tail_end - 1][1]) - float(cues[prev_start][0])
        if tail_dur < 12.0 and merged_dur <= SEG_MAX_SECONDS * 1.4:
            spans[-2] = (prev_start, tail_end)
            spans.pop()
    return spans


def _rule_scores(
    cues: Sequence[Tuple[float, float, str]], spans: Sequence[Tuple[int, int]]
) -> List[Dict[str, Any]]:
    """模型不可用时的纯规则打分（docs/16 §10），卡片会标 origin=rule。"""
    result: List[Dict[str, Any]] = []
    for order, (start, end) in enumerate(spans, start=1):
        chunk = cues[start:end]
        text = "".join(str(cue[2]) for cue in chunk)
        first = str(chunk[0][2]).strip() if chunk else ""
        dur = max(0.1, float(chunk[-1][1]) - float(chunk[0][0])) if chunk else 0.0
        chars = len(re.sub(r"\s+", "", text))

        hook = 3.0
        if first.endswith(("？", "?")):
            hook += 3.0
        if first.endswith(("！", "!")):
            hook += 2.0
        if re.search(r"\d", first):
            hook += 1.5
        if _is_fragment(first):
            hook -= 2.0

        insight = min(10.0, 1.5 + chars / max(8.0, dur) * 1.2)
        emotion = min(10.0, 2.0 + sum(text.count(word) for word in EMOTION_WORDS) * 0.8)
        standalone = 7.0 - (3.0 if _is_fragment(first) else 0.0)
        if not text.endswith(SENTENCE_END):
            standalone -= 1.0
        if any(first.startswith(word) for word in ("这个", "那个", "那么", "然后", "就")):
            standalone -= 1.5

        kind = "transition"
        if first.endswith(("？", "?")) or "我认为" in text or "我觉得" in text:
            kind = "claim"
        elif any(word in text for word in ("怎么做", "方法是", "第一步", "你要")):
            kind = "method"
        elif any(word in text for word in ("所以", "总之", "最后", "结论")):
            kind = "conclusion"
        elif chars > 60:
            kind = "story"

        result.append(
            {
                "i": order,
                "start": round(float(chunk[0][0]), 2),
                "end": round(float(chunk[-1][1]), 2),
                "text": text,
                "first": first,
                "hook": round(max(0.0, min(10.0, hook)), 1),
                "insight": round(max(0.0, min(10.0, insight)), 1),
                "emotion": round(max(0.0, min(10.0, emotion)), 1),
                "standalone": round(max(0.0, min(10.0, standalone)), 1),
                "kind": kind,
                "why": "规则打分：未配置模型，按句式与字数估算",
                "trim": 1,
                "cue_start": start,
                "cue_end": end,
            }
        )
    return result


def _segment_prompt_payload(
    cues: Sequence[Tuple[float, float, str]], spans: Sequence[Tuple[int, int]]
) -> str:
    lines: List[str] = []
    for order, (start, end) in enumerate(spans, start=1):
        chunk = cues[start:end]
        begin = float(chunk[0][0])
        lines.append(
            f"### 第 {order} 段（{int(begin) // 60:02d}:{int(begin) % 60:02d} 起，"
            f"{len(chunk)} 句，{float(chunk[-1][1]) - begin:.0f} 秒）"
        )
        for pos, cue in enumerate(chunk, start=1):
            lines.append(f"[{int(float(cue[0])) // 60:02d}:{int(float(cue[0])) % 60:02d}] {pos}. {str(cue[2]).strip()}")
        lines.append("")
    return "\n".join(lines)


def _extract_json(text: str) -> Dict[str, Any]:
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise HighlightsError("模型没有返回可解析的 JSON", cleaned[:200], status_code=502)
    try:
        payload = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise HighlightsError("模型返回的 JSON 不合法", str(exc), status_code=502) from exc
    if not isinstance(payload, dict):
        raise HighlightsError("模型返回的结构不对", status_code=502)
    return payload


def _clamp_score(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(max(0.0, min(10.0, number)), 1)


def score_sound(
    frames: Sequence[Tuple[float, float]],
    cues: Sequence[Tuple[float, float, str]],
    spans: Sequence[Tuple[int, int]],
) -> List[Optional[float]]:
    """逐帧声音事件强度 → 每段 0–10 的「声音强度」。

    段内取最响的 10% 帧的均值：一声喊、一阵掌声只落在少数帧上，直接平均会被
    整段摊平。再按本片各段做相对映射——不同片子的 BGM 与人声电平差很多，绝对
    阈值不可比；最响的段 10 分、最静的段 2 分。片内根本分不出高低（或没有
    音频数据）时整维缺席，返回 ``None``，不掺进总分。
    """
    ranges = [
        (float(cues[start][0]), float(cues[end - 1][1])) for start, end in spans
    ]
    return _relative_sound(frames, ranges)


def _relative_sound(
    frames: Sequence[Tuple[float, float]],
    ranges: Sequence[Tuple[float, float]],
) -> List[Optional[float]]:
    """按片内相对口径把区间折算成 2–10 分，口径说明见 ``score_sound``。"""
    if not frames or not ranges:
        return [None] * len(ranges)
    raw: List[Optional[float]] = []
    for begin, finish in ranges:
        inside = sorted(
            (value for second, value in frames if begin <= second <= finish), reverse=True
        )
        if not inside:
            raw.append(None)
            continue
        top = inside[: max(1, len(inside) // 10)]
        raw.append(sum(top) / len(top))
    known = [value for value in raw if value is not None]
    if not known:
        return raw
    lo, hi = min(known), max(known)
    if hi - lo < SOUND_SPREAD_MIN:
        return [None] * len(ranges)
    return [
        None
        if value is None
        else round(SOUND_FLOOR + (10.0 - SOUND_FLOOR) * (value - lo) / (hi - lo), 1)
        for value in raw
    ]


async def _score_batch(
    cues: Sequence[Tuple[float, float, str]],
    spans: Sequence[Tuple[int, int]],
    config: Dict[str, str],
) -> List[Dict[str, Any]]:
    """一次模型调用打一批段落；越界/缺段直接判失败，由调用方决定重试或降级。"""
    body = _segment_prompt_payload(cues, spans)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"共 {len(spans)} 段，请逐段打分并给出 trim。\n\n{body}",
        },
    ]
    reply = await model_settings.chat(config, messages, temperature=0.0)
    payload = _extract_json(reply)
    items = payload.get("segments")
    if not isinstance(items, list):
        raise HighlightsError("模型返回里缺少 segments 数组", status_code=502)

    by_index: Dict[int, Dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            order = int(item.get("i"))
        except (TypeError, ValueError):
            continue
        by_index[order] = item

    scored: List[Dict[str, Any]] = []
    for order, (start, end) in enumerate(spans, start=1):
        chunk = cues[start:end]
        raw = by_index.get(order, {})
        kind = str(raw.get("kind") or "").strip()
        if kind not in KIND_LABELS:
            kind = "story"
        try:
            trim = int(raw.get("trim") or 1)
        except (TypeError, ValueError):
            trim = 1
        scored.append(
            {
                "i": order,
                "start": round(float(chunk[0][0]), 2),
                "end": round(float(chunk[-1][1]), 2),
                "text": "".join(str(cue[2]) for cue in chunk),
                "first": str(chunk[0][2]).strip(),
                "hook": _clamp_score(raw.get("hook")),
                "insight": _clamp_score(raw.get("insight")),
                "emotion": _clamp_score(raw.get("emotion")),
                "standalone": _clamp_score(raw.get("standalone")),
                "kind": kind,
                "why": str(raw.get("why") or "").strip()[:80],
                "trim": max(1, min(trim, len(chunk))),
                "cue_start": start,
                "cue_end": end,
            }
        )
    return scored


def settle_segments(
    cues: Sequence[Tuple[float, float, str]],
    scored: Sequence[Dict[str, Any]],
    sounds: Optional[Sequence[Optional[float]]] = None,
) -> List[Dict[str, Any]]:
    """首句修剪 + 打分合成，产出最终候选段落。

    段首是短碎片时往后推，最多推 ``TRIM_MAX_STEPS`` 句、且不吃掉整段 30%——
    「这个世界是可以作弊的」这种 11 字的钩子不满足「≤8 字」判定，不会被误杀。

    ``sounds`` 与 ``scored`` 对齐，是每段的声音强度；缺席（老记录、没有音轨、
    模型不可用）就按原来的四维权重算，分数口径与旧记录一致。
    """
    settled: List[Dict[str, Any]] = []
    for position, item in enumerate(scored):
        start = int(item.get("cue_start", 0))
        end = int(item.get("cue_end", start + 1 if start < len(cues) else start))
        if end <= start:
            continue
        span_duration = float(cues[end - 1][1]) - float(cues[start][0])
        skip = max(0, int(item.get("trim") or 1) - 1)
        skip = min(skip, max(0, end - start - 1))
        steps = 0
        while skip < end - start - 1 and steps < TRIM_MAX_STEPS:
            head = cues[start + skip][2]
            if not (_is_fragment(head) or _starts_mid_sentence(head)):
                break
            # 推掉之后剩下的时长不能低于段长的 70%，否则宁可保留碎片句
            remain = float(cues[end - 1][1]) - float(cues[start + skip + 1][0])
            if remain < span_duration * (1 - TRIM_MAX_RATIO):
                break
            skip += 1
            steps += 1
        begin = start + skip
        body = "".join(str(cue[2]) for cue in cues[begin:end])
        hook = float(item.get("hook") or 0)
        insight = float(item.get("insight") or 0)
        emotion = float(item.get("emotion") or 0)
        standalone = float(item.get("standalone") or 0)
        sound = None
        if sounds is not None and position < len(sounds):
            sound = sounds[position]
        shorts = sum(SHORTS_WEIGHTS[key] * value for key, value in (
            ("hook", hook), ("standalone", standalone), ("insight", insight), ("emotion", emotion)
        ))
        comp = sum(COMP_WEIGHTS[key] * value for key, value in (
            ("hook", hook), ("standalone", standalone), ("insight", insight), ("emotion", emotion)
        ))
        if sound is not None:
            shorts = shorts * (1 - SOUND_WEIGHT) + float(sound) * SOUND_WEIGHT
            comp = comp * (1 - SOUND_WEIGHT) + float(sound) * SOUND_WEIGHT
        settled.append(
            {
                "i": len(settled) + 1,
                "start": round(float(cues[begin][0]), 2),
                "end": round(float(cues[end - 1][1]), 2),
                "dur": round(float(cues[end - 1][1]) - float(cues[begin][0]), 2),
                "first": str(cues[begin][2]).strip(),
                "text": body,
                "hook": round(hook, 1),
                "insight": round(insight, 1),
                "emotion": round(emotion, 1),
                "standalone": round(standalone, 1),
                "shorts": round(shorts, 2),
                "comp": round(comp, 2),
                "sound": None if sound is None else round(float(sound), 1),
                "kind": str(item.get("kind") or "story"),
                "why": str(item.get("why") or ""),
                "trim": skip + 1,
                "risky": standalone <= STANDALONE_RISK,
                "shorts_ready": shorts_quality(
                    {
                        "shorts": shorts,
                        "hook": hook,
                        "standalone": standalone,
                        "kind": str(item.get("kind") or "story"),
                    }
                ),
                "thumb": f"seg{len(settled) + 1:02d}.jpg",
            }
        )
    return settled


# ---------------------------------------------------------------- 高光筛选


def _best_score(segment: Dict[str, Any]) -> float:
    """两套权重的较高者。

    一个段可能钩子弱（切片不适合单独发）但信息量足（进合集正好），任一口径
    认可就值得留在候选里。只看 shorts 会把「适合进合集」的段全砍掉。
    """
    return max(float(segment.get("shorts") or 0), float(segment.get("comp") or 0))


def load_danmaku_offsets(video_path: Path) -> List[float]:
    """读取与直播录播同目录的 ``.danmaku.jsonl``，返回相对开播秒数列表。"""
    danmaku_path = video_path.with_suffix(".danmaku.jsonl")
    if not danmaku_path.is_file():
        return []
    offsets: List[float] = []
    first_ts: Optional[float] = None
    try:
        with danmaku_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "offset_sec" in row and row["offset_sec"] is not None:
                    try:
                        offsets.append(max(0.0, float(row["offset_sec"])))
                        continue
                    except (TypeError, ValueError):
                        pass
                ts_val = row.get("ts") or row.get("timestamp")
                if ts_val is not None:
                    try:
                        ts = float(ts_val)
                        if first_ts is None:
                            first_ts = ts
                        offsets.append(max(0.0, ts - first_ts))
                    except (TypeError, ValueError):
                        continue
    except OSError:
        return []
    return sorted(offsets)


def apply_danmaku_boost(
    segments: Sequence[Dict[str, Any]], offsets: Sequence[float]
) -> List[Dict[str, Any]]:
    """按分段内的弹幕密度（相对整场均值）为高光候选段加权。"""
    items = [dict(seg) for seg in segments]
    if not items or not offsets:
        return items
    rates: List[float] = []
    counts: List[int] = []
    for seg in items:
        s = float(seg.get("start") or 0.0)
        e = float(seg.get("end") or s)
        dur = max(1.0, e - s)
        cnt = sum(1 for off in offsets if s <= off <= e)
        counts.append(cnt)
        rates.append(cnt / dur)
    non_zero = [r for r in rates if r > 0]
    if not non_zero:
        return items
    avg_rate = sum(non_zero) / len(non_zero)
    for seg, cnt, rate in zip(items, counts, rates):
        seg["danmaku_count"] = cnt
        if cnt < 3 or avg_rate <= 0:
            continue
        ratio = rate / avg_rate
        if ratio < 1.3:
            continue
        bonus = round(min(1.5, max(0.3, (ratio - 1.0) * 0.6)), 2)
        seg["danmaku_boost"] = bonus
        seg["shorts"] = round(min(10.0, float(seg.get("shorts") or 0) + bonus), 2)
        seg["comp"] = round(min(10.0, float(seg.get("comp") or 0) + bonus), 2)
        seg["shorts_ready"] = seg["shorts"] >= SHORTS_MIN_SCORE
    return items


def select_highlights(
    segments: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """从全片切分结果里只留够格当高光的段。

    返回 ``(kept, timeline, selection)``：

    - ``kept``：入选段，**段号重新从 1 连续编号**，落盘就是它，不再是全片每一段
      （段号必须连续：缩略图 ``segNN.jpg``、候选卡、出片入参都按段号对齐）；
    - ``timeline``：全片每一段的时间与分数，``keep`` 标记是否入选。概览条靠它
      画出「高光落在片子的哪个位置」——全片分布本来就是判断高光有没有意义的
      前提，只有入选段的话概览条就成了等宽色块，看不出疏密；
    - ``selection``：筛选口径，写进记录供界面说明与排查。

    分数线从 5.0 往下降，取第一个还能留下 3 段的档位；三档都不足 3 段说明整条
    素材平淡，按分数取前 3 而不是甩一张空列表——用户要的是「少而精」，不是
    「一个都没有」。
    """
    total = len(segments)
    if not total:
        return [], [], {"floor": 0.0, "kept": 0, "total": 0}

    need = min(HIGHLIGHT_MIN_KEEP, total)
    floor = HIGHLIGHT_FLOOR
    kept: List[Dict[str, Any]] = []
    for step in (HIGHLIGHT_FLOOR,) + HIGHLIGHT_FALLBACK:
        picked = [item for item in segments if _best_score(item) >= step]
        if len(picked) >= need:
            floor = step
            kept = picked
            break
    if not kept:
        ranked = sorted(segments, key=_best_score, reverse=True)
        kept = ranked[:need]
        floor = round(_best_score(kept[-1]), 1)

    # 上限按分数砍，砍完把分数线抬到实际入选的最低分，界面上的档位才不会自相矛盾
    if len(kept) > HIGHLIGHT_MAX_KEEP:
        kept = sorted(kept, key=_best_score, reverse=True)[:HIGHLIGHT_MAX_KEEP]
        floor = round(_best_score(kept[-1]), 1)

    keep_keys = {
        (round(float(item["start"]), 2), round(float(item["end"]), 2)) for item in kept
    }
    timeline = [
        {
            "i": order,
            "start": round(float(item["start"]), 2),
            "end": round(float(item["end"]), 2),
            "dur": round(float(item.get("dur") or 0), 2),
            "shorts": round(float(item.get("shorts") or 0), 2),
            "comp": round(float(item.get("comp") or 0), 2),
            "keep": (round(float(item["start"]), 2), round(float(item["end"]), 2)) in keep_keys,
        }
        for order, item in enumerate(segments, start=1)
    ]

    # 按时间重排后重编号：候选列表、概览、出片都假定段号与时间同序
    kept = sorted(kept, key=lambda item: float(item["start"]))
    for order, item in enumerate(kept, start=1):
        item["i"] = order
        item["thumb"] = f"seg{order:02d}.jpg"

    return kept, timeline, {"floor": floor, "kept": len(kept), "total": total}


# ---------------------------------------------------------------- 动作段


def _median(values: Sequence[float]) -> Optional[float]:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (float(ordered[middle - 1]) + float(ordered[middle])) / 2


def _merge_ranges(
    ranges: Sequence[Tuple[float, float]],
) -> List[Tuple[float, float]]:
    merged: List[Tuple[float, float]] = []
    for start, end in sorted((float(a), float(b)) for a, b in ranges):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _cut_speech(
    start: float,
    end: float,
    speech: Sequence[Tuple[float, float]],
    pad: float,
) -> List[Tuple[float, float]]:
    pieces = [(start, end)]
    for speech_start, speech_end in speech:
        left, right = speech_start - pad, speech_end + pad
        remaining: List[Tuple[float, float]] = []
        for begin, finish in pieces:
            if right <= begin or left >= finish:
                remaining.append((begin, finish))
                continue
            if begin < left:
                remaining.append((begin, left))
            if finish > right:
                remaining.append((right, finish))
        pieces = remaining
    return pieces


def _percentile(values: Sequence[float], ratio: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return float(ordered[index])


def _loudest_window(
    levels: Sequence[Tuple[float, float]],
    start: float,
    end: float,
    length: float,
) -> float:
    """在 ``[start, end]`` 里找平均电平最高的 ``length`` 秒窗口，返回窗口起点。"""
    inside = [(second, value) for second, value in levels if start <= second <= end]
    if not inside or end - start <= length:
        return start
    times = [second for second, _value in inside]
    prefix = [0.0]
    for _second, value in inside:
        prefix.append(prefix[-1] + value)
    best_total, best_start = -1.0, start
    tail = 0
    for head, second in enumerate(times):
        while tail < len(times) and times[tail] < second + length:
            tail += 1
        total = prefix[tail] - prefix[head]
        if total > best_total:
            best_total, best_start = total, second
    return best_start


def _best_action_window(
    levels: Sequence[Tuple[float, float]],
    motion: Sequence[Tuple[float, float]],
    cuts: Sequence[float],
    start: float,
    end: float,
    length: float,
) -> float:
    """在长动作段里找「声音 + 画面」综合分最高的定长窗口。

    视觉信号不可用时回退到原来的最响窗口，保证旧素材行为不突变。
    """
    if end - start <= length:
        return start
    if not motion:
        return _loudest_window(levels, start, end, length)
    latest = end - length
    candidates: List[float] = []
    cursor = start
    while cursor <= latest + 1e-6:
        candidates.append(cursor)
        cursor += 1.0
    for cut in cuts:
        value = float(cut)
        if start <= value <= latest:
            candidates.append(value)
    if not candidates:
        return start
    audio_values: List[float] = []
    for candidate in candidates:
        inside = [
            value
            for second, value in levels
            if candidate <= second <= candidate + length
        ]
        audio_values.append(sum(inside) / len(inside) if inside else 0.0)
    max_audio = max(audio_values) if audio_values else 0.0
    best_start, best_score = start, -1.0
    for candidate, audio in zip(candidates, audio_values):
        audio_score = audio / max_audio if max_audio > 0 else 0.0
        visual = visual_action.window_features(
            motion, cuts, candidate, candidate + length
        )["score"]
        score = 0.45 * audio_score + 0.55 * visual
        if score > best_score:
            best_start, best_score = candidate, score
    return best_start


def plan_action_spans(
    levels: Sequence[Tuple[float, float]],
    events: Sequence[Tuple[float, float]],
    speech: Sequence[Tuple[float, float]],
    duration: float,
    motion: Sequence[Tuple[float, float]] = (),
    cuts: Sequence[float] = (),
) -> List[Tuple[float, float]]:
    """找「无对白 + 电平持续偏高 + 确实有声音事件」的区间。

    电平闸门按全片中位电平取（片子之间响度差太多，绝对阈值不可比）；事件闸门
    再确认一次，BGM 间奏电平也高但并不存在喊叫/撞击。P1.0 再加视觉动作分：
    长段按声音+画面综合分裁到 20–45 秒，优先保留真的在打斗的窗口。
    """
    if not levels or not events:
        return []
    median = _median([value for _second, value in levels])
    if median is None:
        return []
    threshold = max(ACTION_LOUD_FLOOR, median * ACTION_LOUD_RATIO)
    limit = float(duration or 0)
    runs: List[List[float]] = []
    for second, value in levels:
        if limit and second > limit:
            break
        if value < threshold:
            continue
        if runs and second - runs[-1][1] <= ACTION_GAP_SECONDS:
            runs[-1][1] = second + audio_scene.FRAME_SECONDS
        else:
            runs.append([second, second + audio_scene.FRAME_SECONDS])

    covered = _merge_ranges(speech)
    found: List[Dict[str, Any]] = []
    for run_start, run_end in runs:
        if limit:
            run_end = min(run_end, limit)
        for begin, finish in _cut_speech(run_start, run_end, covered, ACTION_SPEECH_PAD):
            if finish - begin < ACTION_MIN_SECONDS:
                continue
            if finish - begin > ACTION_MAX_SECONDS:
                length = min(
                    ACTION_MAX_SECONDS,
                    max(20.0, (finish - begin) * ACTION_TRIM_RATIO),
                )
                begin = _best_action_window(
                    levels, motion, cuts, begin, finish, length
                )
                finish = begin + length
            inside = [value for second, value in events if begin <= second <= finish]
            if not inside:
                continue
            event_score = _percentile(inside, 0.9)
            if event_score < ACTION_EVENT_MIN:
                continue
            visual = visual_action.window_features(motion, cuts, begin, finish)
            if (
                motion
                and visual["score"] < ACTION_VISUAL_FLOOR
                and event_score < ACTION_EVENT_STRONG
            ):
                continue
            energy = sum(
                value for second, value in levels if begin <= second <= finish
            )
            found.append(
                {
                    "begin": begin,
                    "finish": finish,
                    "energy": energy,
                    "visual": visual["score"],
                }
            )

    if not found:
        return []
    max_energy = max(item["energy"] for item in found) or 1.0
    found.sort(
        key=lambda item: -(
            0.55 * (item["energy"] / max_energy) + 0.45 * item["visual"]
        )
    )
    return sorted(
        (item["begin"], item["finish"])
        for item in found[:ACTION_MAX_COUNT]
    )


def build_action_segments(
    levels: Sequence[Tuple[float, float]],
    events: Sequence[Tuple[float, float]],
    cues: Sequence[Tuple[float, float, str]],
    settled: Sequence[Dict[str, Any]],
    duration: float,
    motion: Sequence[Tuple[float, float]] = (),
    cuts: Sequence[float] = (),
) -> List[Dict[str, Any]]:
    """无对白动作段 → 候选段。

    没有台词就没有四维文本分，总分按声音强度和视觉动作分折算：有视觉信号时
    声音/画面对半，没有时退回原来的纯声音口径，避免旧素材分数整体漂移。
    ``first``/``text`` 留空，界面按 ``kind=action`` 显示「动作」。
    """
    if not settled or not levels or not events:
        return []
    speech = [(float(cue[0]), float(cue[1])) for cue in cues]
    spans = plan_action_spans(levels, events, speech, duration, motion, cuts)
    if not spans:
        return []
    ranges = [(float(item["start"]), float(item["end"])) for item in settled] + spans
    sounds = _relative_sound(events, ranges)
    rows: List[Dict[str, Any]] = []
    for (begin, finish), sound in zip(spans, sounds[len(settled) :]):
        if sound is None:
            continue
        visual = visual_action.window_features(motion, cuts, begin, finish)
        if motion:
            score = round(
                min(10.0, 0.50 * float(sound) + 0.50 * (2.0 + 8.0 * visual["score"])),
                1,
            )
        else:
            score = round(min(10.0, 2.0 + 0.5 * float(sound)), 1)
        why = "无对白动作段：喊叫与撞击声密集"
        if visual["score"] > 0:
            why += "，画面运动/切镜密集"
        rows.append(
            {
                "i": 0,
                "start": round(begin, 2),
                "end": round(finish, 2),
                "dur": round(finish - begin, 2),
                "first": "",
                "text": "",
                "hook": 0.0,
                "insight": 0.0,
                "emotion": 0.0,
                "standalone": 0.0,
                "shorts": score,
                "comp": score,
                "sound": round(float(sound), 1),
                "visual": round(float(visual["score"]), 2),
                "kind": "action",
                "why": why,
                "trim": 1,
                "risky": False,
                "shorts_ready": score >= SHORTS_MIN_SCORE,
                "thumb": "",
            }
        )
    return rows


# ---------------------------------------------------------------- 缩略图


def _clear_thumbs(material_id: str) -> None:
    """清空缩略图目录。

    重新分析时段号会重编号（20 段筛成 6 段后，新 seg01 对着的是全片的第 5 段），
    不清旧文件的话 ``seg01.jpg`` 会命中上一轮的缩略图，卡片配错画面。
    逐个 unlink 而不是 rmtree：宿主的批量删除守卫遇到 rmtree 会直接退出进程，
    把 uvicorn 一起带走（docs/16 §14.5）。
    """
    folder = _thumb_dir(material_id)
    if not folder.is_dir():
        return
    for child in folder.iterdir():
        _delete_quietly(child)
    with contextlib.suppress(OSError):
        folder.rmdir()


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def extract_audio_16k(source: Path, target: Path) -> bool:
    """抽 16k 单声道 PCM 给 YAMNet；抽不出（没有音轨、ffmpeg 缺失）返回 False。"""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=600, creationflags=_flags())
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and target.is_file() and target.stat().st_size > 44


def extract_thumb(source: Path, offset: float, target: Path) -> bool:
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.stem}.part.jpg")
    for seek in (max(0.0, offset), 0.0):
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
            "scale=256:-2",
            "-q:v",
            "5",
            str(temp),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=_flags())
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0 and temp.is_file() and temp.stat().st_size > 0:
            os.replace(temp, target)
            return True
    _delete_quietly(temp)
    return False


# ---------------------------------------------------------------- 任务管理


class HighlightsManager(BackgroundTaskMixin):
    def __init__(self) -> None:
        super().__init__()
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, Any] = {}
        self._transcript_sem = asyncio.Semaphore(MAX_CONCURRENT)
        self._persist_at: Dict[str, float] = {}
        self._load()

    # -- 索引

    def _index(self) -> Dict[str, Any]:
        payload = _read_json(_index_path())
        if not isinstance(payload, dict):
            return {"version": 1, "items": {}}
        items = payload.get("items")
        payload["items"] = items if isinstance(items, dict) else {}
        return payload

    def _save_index(self, payload: Dict[str, Any]) -> None:
        payload["version"] = 1
        _write_json(_index_path(), payload)

    def analyzed(self) -> List[Dict[str, Any]]:
        items = self._index().get("items") or {}
        result = []
        for material_id, meta in items.items():
            if not isinstance(meta, dict):
                continue
            record = _read_json(_record_path(material_id))
            if not isinstance(record, dict):
                continue
            result.append({**meta, "material_id": material_id})
        result.sort(key=lambda item: str(item.get("analyzed_at") or ""), reverse=True)
        return result

    def get_record(self, material_id: str) -> Dict[str, Any]:
        record = _read_json(_record_path(material_id))
        if not isinstance(record, dict):
            raise HighlightsError("这条素材还没有分析结果", status_code=404)
        return record

    def delete_record(self, material_id: str) -> None:
        _delete_quietly(_record_path(material_id))
        index = self._index()
        (index.get("items") or {}).pop(str(material_id), None)
        self._save_index(index)
        _clear_thumbs(material_id)

    # -- 任务

    def _load(self) -> None:
        payload = _read_json(_runtime_dir() / "highlights_tasks.json")
        if not isinstance(payload, list):
            return
        for item in payload:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            if item.get("status") in ("queued", "processing"):
                item["status"] = "failed"
                item["error"] = RESTART_INTERRUPTED
                item["stage"] = ""
            self._tasks[str(item["id"])] = item

    def _persist(self) -> None:
        payload = [{key: value for key, value in task.items() if key != "_cancel"} for task in self._tasks.values()]
        _write_json(_runtime_dir() / "highlights_tasks.json", payload, indent=1)

    def _touch(self, task: Dict[str, Any], force: bool = False) -> None:
        now = time.monotonic()
        last = self._persist_at.get(str(task.get("id")), 0.0)
        if force or now - last >= 1.0:
            self._persist_at[str(task.get("id"))] = now
            self._persist()

    def tasks(self) -> List[Dict[str, Any]]:
        items = sorted(self._tasks.values(), key=lambda item: str(item.get("created_at") or ""), reverse=True)
        return items

    def task(self, task_id: str) -> Dict[str, Any]:
        task = self._tasks.get(str(task_id))
        if task is None:
            raise HighlightsError("分析任务不存在", status_code=404)
        return task

    def cancel(self, task_id: str) -> Dict[str, Any]:
        task = self.task(task_id)
        if task.get("status") in ("queued", "processing"):
            task["_cancel"] = True
            runner = self._runners.get(str(task_id))
            if runner is not None and task.get("status") == "queued":
                runner.cancel()
                task["status"] = "canceled"
                task["finished_at"] = _now()
            self._persist()
        return task

    async def shutdown(self) -> None:
        for runner in list(self._runners.values()):
            runner.cancel()
        self._runners.clear()
        await self._stop_background()

    # -- 分析

    def start(self, material_id: str, force: bool = False) -> Dict[str, Any]:
        material_id = str(material_id or "").strip()
        if not material_id:
            raise HighlightsError("缺少素材 id")
        for task in self._tasks.values():
            if task.get("material_id") == material_id and task.get("status") in ("queued", "processing"):
                return task

        existing = _read_json(_record_path(material_id))
        if isinstance(existing, dict) and not force:
            task = {
                "id": f"hl_{uuid.uuid4().hex[:10]}",
                "material_id": material_id,
                "title": str((existing.get("material") or {}).get("title") or ""),
                "status": "completed",
                "stage": "done",
                "stage_index": 5,
                "stage_total": 5,
                "progress": 100,
                "segment_count": len(existing.get("segments") or []),
                "duration": float(existing.get("duration") or 0),
                "origin": str(existing.get("origin") or "model"),
                "error": None,
                "cached": True,
                "created_at": _now(),
                "finished_at": _now(),
            }
            self._tasks[task["id"]] = task
            self._persist()
            return task

        task = {
            "id": f"hl_{uuid.uuid4().hex[:10]}",
            "material_id": material_id,
            "title": "",
            "status": "queued",
            "stage": "queued",
            "stage_index": 0,
            "stage_total": 5,
            "progress": 0,
            "segment_count": 0,
            "duration": 0.0,
            "origin": "model",
            "error": None,
            "cached": False,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task["id"]] = task
        self._persist()
        self._runners[task["id"]] = self._spawn(self._run(task["id"]))
        return task

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        material_id = str(task["material_id"])
        try:
            task["status"] = "processing"

            # 1 素材定位
            index = await asyncio.to_thread(material_index)
            path, material = resolve_material(material_id, index)
            task["title"] = str(material.get("title") or path.stem)
            self._touch(task, force=True)

            # 2 转写（带缓存）
            cues, duration, language = await self._transcribe(task, material_id, path)
            if task.get("_cancel"):
                raise _Canceled()
            if not cues:
                raise HighlightsError("没有识别到语音内容，这条素材可能无人声", status_code=422)

            # 3 分段
            task.update(stage="segmenting", stage_index=2, progress=_TRANSCRIBE_WEIGHT + 2)
            self._touch(task, force=True)
            scores = await asyncio.to_thread(boundary_scores, cues)
            spans = await asyncio.to_thread(segment_cues, cues, scores)

            # 4 打分：先补声音维度（YAMNet 逐帧事件强度按段折算），再交给模型
            task.update(stage="scoring", stage_index=3, progress=_TRANSCRIBE_WEIGHT + 6)
            self._touch(task, force=True)
            sound_frames: List[Tuple[float, float]] = []
            loudness: List[Tuple[float, float]] = []
            wav = (
                _highlights_dir()
                / "sound"
                / f"{file_key(material_id)}-{uuid.uuid4().hex[:8]}.wav"
            )
            try:
                if await asyncio.to_thread(extract_audio_16k, path, wav):
                    sound_frames = await asyncio.to_thread(audio_scene.event_strength, wav) or []
                    loudness = await asyncio.to_thread(audio_scene.frame_loudness, wav) or []
            finally:
                await asyncio.to_thread(_delete_quietly, wav)
            # 视觉动作扫描失败不阻断分析：退回原来的纯声音动作口径
            visual: Dict[str, Any] = {}
            try:
                visual = await asyncio.to_thread(visual_action.scan, path, duration)
            except Exception:
                visual = {}
            sounds = score_sound(sound_frames, cues, spans)
            if task.get("_cancel"):
                raise _Canceled()
            task["progress"] = _TRANSCRIBE_WEIGHT + 8
            self._touch(task)
            origin = "model"
            scored: List[Dict[str, Any]] = []
            try:
                config = model_settings.resolve_settings()
            except model_settings.ModelSettingsError:
                origin = "rule"
                scored = _rule_scores(cues, spans)
            else:
                for offset in range(0, len(spans), MAX_SEGMENTS_PER_CALL):
                    batch = list(spans[offset : offset + MAX_SEGMENTS_PER_CALL])
                    part: Optional[List[Dict[str, Any]]] = None
                    # 不变量：模型漏段或越界就重试一次，仍失败才降级规则打分
                    for _attempt in range(2):
                        try:
                            part = await _score_batch(cues, batch, config)
                            break
                        except Exception:
                            part = None
                    if part is None:
                        origin = "rule"
                        scored = _rule_scores(cues, spans)
                        break
                    for item in part:
                        item["i"] = len(scored) + 1
                        scored.append(item)
                    done = offset + len(batch)
                    task["progress"] = min(
                        86,
                        _TRANSCRIBE_WEIGHT + 8 + int(18 * done / max(1, len(spans))),
                    )
                    self._touch(task)
            if task.get("_cancel"):
                raise _Canceled()

            # 5 定型
            task.update(stage="settling", stage_index=4, progress=88)
            self._touch(task, force=True)
            settled = await asyncio.to_thread(settle_segments, cues, scored, sounds)
            if not settled:
                raise HighlightsError("没有切出可用片段，转写文本可能过短", status_code=422)
            # 无对白的打斗段没有文本可分，按电平与声音事件单独补成候选；只按对白
            # 分段时这段永远不出现，成品还会在打斗最激烈处截断
            action = await asyncio.to_thread(
                build_action_segments,
                loudness,
                sound_frames,
                cues,
                settled,
                duration,
                visual.get("motion") or (),
                visual.get("cuts") or (),
            )
            if action:
                settled = list(settled) + action
            danmaku_offsets = await asyncio.to_thread(load_danmaku_offsets, path)
            if danmaku_offsets:
                settled = await asyncio.to_thread(
                    apply_danmaku_boost, settled, danmaku_offsets
                )
            # 分段覆盖全片只为给高光提供参照系；落盘只留够格的几段
            segments, timeline, selection = await asyncio.to_thread(select_highlights, settled)

            # 6 缩略图（失败不影响分析结果）
            task.update(stage="thumbing", progress=94)
            self._touch(task, force=True)
            await asyncio.to_thread(_clear_thumbs, material_id)
            await self._thumbs(material_id, path, segments)

            record = {
                "material_id": material_id,
                "fingerprint": fingerprint_of(path),
                "duration": round(float(duration or segments[-1]["end"]), 2),
                "language": language,
                "engine": "sensevoice",
                "origin": origin,
                "model": "" if origin == "rule" else str(config.get("model") or ""),
                "prompt_version": PROMPT_VERSION,
                "cue_count": len(cues),
                "transcribed_at": task.get("transcribed_at") or _now(),
                "analyzed_at": _now(),
                "material": {
                    "title": str(material.get("title") or path.stem),
                    "author": str(material.get("author") or ""),
                    "platform": str(material.get("platform_label") or ""),
                    "cover": str(material.get("cover") or ""),
                },
                "segments": segments,
                # 全片切分结果：只有时间与分数，概览条用它画高光分布
                "timeline": timeline,
                "selection": selection,
                "visual_action": {
                    "sample_fps": float(visual.get("sample_fps") or 0),
                    "cut_count": len(visual.get("cuts") or []),
                },
            }
            await asyncio.to_thread(_write_json, _record_path(material_id), record, 1)

            index_payload = self._index()
            index_payload["items"][material_id] = {
                "title": record["material"]["title"],
                "author": record["material"]["author"],
                "duration": record["duration"],
                "segment_count": len(segments),
                "origin": origin,
                "analyzed_at": record["analyzed_at"],
            }
            await asyncio.to_thread(self._save_index, index_payload)

            task.update(
                status="completed",
                stage="done",
                stage_index=5,
                progress=100,
                segment_count=len(segments),
                duration=record["duration"],
                origin=origin,
                finished_at=_now(),
            )
            self._persist()
        except _Canceled:
            task.update(status="canceled", stage="", error=None, finished_at=_now())
            self._persist()
        except HighlightsError as exc:
            task.update(status="failed", stage="", error=exc.message, finished_at=_now())
            self._persist()
        except Exception as exc:  # 兜底：任何意外都要把状态落到 failed
            task.update(status="failed", stage="", error=f"分析失败：{exc}", finished_at=_now())
            self._persist()
        finally:
            self._runners.pop(str(task_id), None)

    async def _transcribe(
        self, task: Dict[str, Any], material_id: str, path: Path
    ) -> Tuple[List[Tuple[float, float, str]], float, str]:
        fingerprint = await asyncio.to_thread(fingerprint_of, path)
        cached = _read_json(_transcript_path(material_id))
        if (
            isinstance(cached, dict)
            and cached.get("fingerprint") == fingerprint
            and isinstance(cached.get("cues"), list)
            and cached["cues"]
        ):
            task.update(stage="transcribing", stage_index=1, progress=_TRANSCRIBE_WEIGHT - 2)
            task["transcribed_at"] = str(cached.get("transcribed_at") or "")
            self._touch(task, force=True)
            cues = [
                (float(item[0]), float(item[1]), str(item[2]))
                for item in cached["cues"]
                if isinstance(item, (list, tuple)) and len(item) == 3
            ]
            return cues, float(cached.get("duration") or 0), str(cached.get("language") or "")

        task.update(stage="transcribing", stage_index=1, progress=0)
        self._touch(task, force=True)

        def on_progress(_stage: str, percent: int) -> None:
            span = max(1, _TRANSCRIBE_WEIGHT - 4)
            task["progress"] = max(1, min(span, int(span * max(0, min(100, percent)) / 100)))
            self._touch(task)

        async with self._transcript_sem:
            language, cues, duration = await subtitle_manager.transcribe_path(
                path, on_progress=on_progress, should_cancel=lambda: bool(task.get("_cancel"))
            )

        payload = {
            "fingerprint": fingerprint,
            "language": language,
            "duration": round(float(duration or 0), 2),
            "transcribed_at": _now(),
            "cues": [[round(float(start), 2), round(float(end), 2), str(text)] for start, end, text in cues],
        }
        await asyncio.to_thread(_write_json, _transcript_path(material_id), payload, 0)
        task["transcribed_at"] = payload["transcribed_at"]
        return list(cues), float(duration or 0), language

    async def _thumbs(
        self, material_id: str, path: Path, segments: List[Dict[str, Any]]
    ) -> None:
        if not ffmpeg_path():
            return
        folder = _thumb_dir(material_id)
        semaphore = asyncio.Semaphore(THUMB_WORKERS)

        async def one(segment: Dict[str, Any]) -> None:
            target = thumb_path(material_id, int(segment["i"]))
            if target.is_file():
                return
            mid = (float(segment["start"]) + float(segment["end"])) / 2
            async with semaphore:
                done = await asyncio.to_thread(extract_thumb, path, mid, target)
            if not done:
                segment["thumb"] = ""

        await asyncio.gather(*(one(segment) for segment in segments))


class _Canceled(Exception):
    pass


highlights_manager = HighlightsManager()
