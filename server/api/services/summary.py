# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 视频摘要：本地视频 → 转写 → 要点大纲。

- 转写优先复用视频旁已有的 SRT（任意语种，按中/英/韩/日顺序挑），没有字幕
  才复用字幕模块的 Whisper 链路识别；模型未下载时明确报错，不隐式拉权重。
- 摘要结果写在视频旁 ``<stem>.ai-summary.json``，与字幕同样跟随数据目录移动；
  任务记录落盘到 ``.runtime/summary_tasks.json``，服务重启后按结果文件收编。
- 大模型连接统一走「模型设置」（OpenAI 兼容接口），任务可在后台继续跑。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import math
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from tools import utils

from ..schemas.summary import (
    SummaryLookupItem,
    SummaryLookupResponse,
    SummaryPoint,
    SummaryQuote,
    SummaryResult,
    SummaryTask,
    SummaryTasksResponse,
    SummaryTranscriptCue,
)
from . import model_settings
from .subtitle import SubtitleError, subtitle_manager, subtitle_path

TASKS_PATH = None  # 延迟到首次使用，跟随 paths.RUNTIME_DIR 的运行时切换
MAX_CONCURRENT = 2
MAX_TRANSCRIPT_CHARS = 14000
MAX_ATTEMPTS = 3
# 长视频分流：整片转写超过这个长度、或时长达到这个秒数，就不再单轮硬塞，
# 改为分块 map-reduce，保证每段都看到全文而不是被均匀抽样砍掉一半。
MAP_REDUCE_MIN_SECONDS = 1200
MAP_CHUNK_SECONDS = 480
MAP_CONCURRENCY = 2
MAP_CHUNK_RETRY = 1
RESTART_INTERRUPTED = "服务重启，生成已中断"
CACHE_DIR = None  # 延迟到首次使用，跟随 paths.RUNTIME_DIR 的运行时切换；测试可注入
_SRT_LANGS = ("zh", "en", "ko", "ja")
_SRT_TIME = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)

STAGE_LABELS = {
    "queued": "排队中",
    "extracting": "提取音轨",
    "transcribing": "语音转写",
    "summarizing": "整理要点",
    "writing": "写入结果",
}

SYSTEM_PROMPT = """你是专业的视频内容编辑。只依据用户提供的视频转写整理内容，不要补充转写里没有的信息。
输出必须是一个 JSON 对象，不要输出 Markdown，不要输出解释。JSON 结构：
{
  "overview": "完整内容概括",
  "points": [
    {"start": 62, "title": "不超过 14 个字的小标题", "detail": "2-4 句话说明这一段讲了什么、为什么重要"}
  ],
  "keywords": ["4-8 个关键词"],
  "quote": {"text": "转写里最有代表性的一句原话", "start": 185}
}
要求：
- overview 必须覆盖全片：核心论点是什么、用哪些关键论据或案例支撑、最终结论或行动建议是什么。不要只复述开头，不要与标题重复，200-400 字。
- points 必须铺满全片，**每分钟至少 1 条**：把全片按 60 秒切成若干分钟段（第 k 段是 k×60 秒到 (k+1)×60 秒），每段至少有一条、start 落在该段内；条数以用户消息里的要求为准（例如 9:49 的片子至少 10 条）。某分钟内容较少时，也要用该分钟讲到的具体内容写一条，不要跳过整分钟。第一条 start 不超过全片时长的 5%，最后一条 start 不低于全片时长的 85%。
- 转写每行前的 [分:秒] 是该句起点；没有时间标记的行紧跟在上一条时间之后。每条 start 必须取自或紧邻这些方括号锚点（秒，整数），不要把所有观点都堆在开头。
- 小标题要具体，不要写“开头”“结尾”这类空话；detail 要写清这一段的论点、例子与结论。
- quote 必须逐字取自转写，找不到合适原话时给 null。
- 全部用转写的主要语言作答。"""

MAP_SYSTEM_PROMPT = """你是专业的视频内容编辑。只依据用户给出的这一段转写整理要点，不要补充转写里没有的信息。
输出必须是一个 JSON 对象，不要输出 Markdown，不要输出解释。JSON 结构：
{
  "summary": "这一段的 1-2 句概括",
  "points": [
    {"start": 秒, "title": "不超过 14 个字的小标题", "detail": "2-4 句话说明这一段讲了什么、为什么重要"}
  ],
  "keywords": ["3-5 个关键词"],
  "quote": {"text": "这一段里最有代表性的一句原话", "start": 秒}
}
要求：
- 这一段每 1 分钟至少 1 条 points，start 必须落在本段的时间范围内，不要堆在本段开头。
- 转写每行前的 [分:秒] 是该句起点；没有时间标记的行紧跟在上一条时间之后。start 必须取自或紧邻这些方括号锚点。
- 小标题要具体，不要写“开头”“结尾”这类空话；detail 要写清这一段的论点、例子与结论。
- quote 必须逐字取自转写，找不到合适原话时给 null。
- 全部用转写的主要语言作答。"""

REDUCE_SYSTEM_PROMPT = """你是专业的视频内容编辑。下面给出全片各分段的概括、已整理的要点和候选原话，只依据这些内容写出全片总概括，不要补充没有的信息。
输出必须是一个 JSON 对象，不要输出 Markdown，不要输出解释。JSON 结构：
{
  "overview": "完整内容概括",
  "keywords": ["4-8 个关键词"],
  "quote": {"text": "候选原话里最有代表性的一句", "start": 秒}
}
要求：
- overview 必须覆盖全片：核心论点是什么、用哪些关键论据或案例支撑、最终结论或行动建议是什么，200-400 字，不要只复述开头，也不要逐条重复要点。
- quote 必须从候选原话里逐字选一句并带上它的时间；没有合适候选时给 null。
- 全部用转写的主要语言作答。"""


class SummaryError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def summary_path(video: Path) -> Path:
    return video.with_suffix(".ai-summary.json")


def _tasks_path() -> Path:
    import paths

    return TASKS_PATH or (paths.RUNTIME_DIR / "summary_tasks.json")


def _fmt_time(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _point_range(duration: float) -> Tuple[int, int]:
    """要点条数：短视频按下限，长视频按「每分钟至少 1 条」铺满。"""
    if duration <= 0:
        return 3, 8
    if duration < 180:
        low, high = 3, 5
    elif duration < 600:
        low, high = 6, 10
    else:
        low, high = 10, 14
    low = max(low, math.ceil(duration / 60))
    return low, max(high, low + 2)


def _parse_srt(content: str) -> List[Tuple[float, float, str]]:
    cues: List[Tuple[float, float, str]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        match = None
        text_start = 0
        for index, line in enumerate(lines[:2]):
            match = _SRT_TIME.search(line)
            if match:
                text_start = index + 1
                break
        if not match:
            continue
        try:
            start = (
                int(match.group(1)) * 3600
                + int(match.group(2)) * 60
                + int(match.group(3))
                + int(match.group(4)) / 1000
            )
            end = (
                int(match.group(5)) * 3600
                + int(match.group(6)) * 60
                + int(match.group(7))
                + int(match.group(8)) / 1000
            )
        except (TypeError, ValueError):
            continue
        text = " ".join(lines[text_start:]).strip()
        if text:
            cues.append((start, end, text))
    return cues


def _title_of(path: Path) -> str:
    stem = path.stem
    parent = path.parent.name
    if parent and stem.lower() in ("video", "video-durl"):
        return parent
    return stem


def _text_script(text: str) -> str:
    """粗判文本的主书写系统，用来区分原文与译文。"""
    kana = hangul = han = latin = 0
    for ch in text:
        code = ord(ch)
        if 0x3040 <= code <= 0x30FF:
            kana += 1
        elif 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF:
            hangul += 1
        elif 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
            han += 1
        elif "a" <= ch.lower() <= "z":
            latin += 1
    if hangul and hangul >= max(han, kana, latin):
        return "ko"
    if kana:
        return "ja"
    if han:
        return "zh"
    if latin:
        return "en"
    return ""


def _source_script(video: Path) -> str:
    """旁侧 ``<stem>.txt`` 是语音转写的原文，代表了音频本身的语种。"""
    sidecar = video.with_suffix(".txt")
    if not sidecar.is_file():
        return ""
    try:
        return _text_script(sidecar.read_text(encoding="utf-8-sig", errors="ignore")[:4000])
    except OSError:
        return ""


def _existing_cues(video: Path) -> Tuple[List[Tuple[float, float, str]], str]:
    """复用源语种字幕。

    字幕功能生成的 ``.en/.ko/.ja.srt`` 是整句译文（target 语种），不是原文；
    中文视频复用它们会让金句变成英文。只有字幕语种与旁侧原文一致时才复用，
    否则交给语音识别重新拿到原文（有转写缓存，只贵一次）。
    """
    candidates: List[Path] = []
    for lang in _SRT_LANGS:
        candidates.append(subtitle_path(video, lang))
    candidates.extend(sorted(video.parent.glob(f"{video.stem}.*.srt")))
    source = _source_script(video)
    seen = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if not candidate.is_file():
            continue
        try:
            cues = _parse_srt(candidate.read_text(encoding="utf-8-sig", errors="ignore"))
        except OSError:
            continue
        if not cues:
            continue
        script = _text_script(" ".join(text for _start, _end, text in cues))
        if script != "zh" and (not source or script != source):
            continue
        return cues, candidate.name
    return [], ""


def _format_transcript(lines: Iterable[Tuple[float, str]], compress: bool = True) -> str:
    """把 (起点秒, 文本) 拼成转写文本。

    压缩时只在「换分钟」或「累计满 7 行」处写 [分:秒] 锚点，其余行继承上一条；
    每组都落在同一分钟内，模型仍能把 start 对齐到正确的分钟。
    """
    out: List[str] = []
    last_minute: Optional[int] = None
    since_header = 0
    for start, text in lines:
        minute = int(start // 60)
        if not compress or minute != last_minute or since_header >= 7:
            out.append(f"[{_fmt_time(start)}] {text}")
            last_minute = minute
            since_header = 1
        else:
            out.append(text)
            since_header += 1
    return "\n".join(out)


def _sample_lines(
    lines: List[Tuple[float, str]], budget: int = MAX_TRANSCRIPT_CHARS
) -> List[Tuple[float, str]]:
    """按分钟分桶抽样：每桶先保底留一条，再在预算内轮流往里补。

    均匀步进抽样会把整分钟的句子一起抽掉，导致那一分钟根本没有原文可补；
    这里保证每个有内容的分钟至少留一条。
    """
    if not lines:
        return []
    total = sum(len(text) + 9 for _start, text in lines)
    if total <= budget:
        return list(lines)
    buckets: Dict[int, List[Tuple[float, str]]] = {}
    order: List[int] = []
    for start, text in lines:
        minute = int(start // 60)
        if minute not in buckets:
            buckets[minute] = []
            order.append(minute)
        buckets[minute].append((start, text))
    keep = {minute: 1 for minute in order}
    cost = sum(len(buckets[minute][0][1]) + 9 for minute in order)
    progressed = True
    while progressed:
        progressed = False
        for minute in order:
            if keep[minute] >= len(buckets[minute]):
                continue
            extra = len(buckets[minute][keep[minute]][1]) + 9
            if cost + extra > budget:
                continue
            keep[minute] += 1
            cost += extra
            progressed = True
    chosen: List[Tuple[float, str]] = []
    for minute in order:
        chosen.extend(buckets[minute][: keep[minute]])
    return chosen


def _sample_transcript(cues: Iterable[Tuple[float, float, str]]) -> Tuple[str, bool]:
    lines = [(float(start), text.strip()) for start, _end, text in cues if text.strip()]
    if not lines:
        return "", False
    sampled = _sample_lines(lines)
    transcript = _format_transcript(sampled, compress=True)
    return transcript, len(sampled) < len(lines)


def _extract_json(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise SummaryError("模型返回的内容不是 JSON，请重试或更换模型", status_code=502)
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise SummaryError("模型返回的内容无法解析，请重试或更换模型", status_code=502) from exc
    if not isinstance(data, dict):
        raise SummaryError("模型返回的内容格式不对，请重试或更换模型", status_code=502)
    return data


def _normalize_summary(data: Dict[str, Any], duration: float) -> Dict[str, Any]:
    overview = str(data.get("overview") or "").strip()
    if not overview:
        raise SummaryError("模型没有给出内容概括，请重试", status_code=502)

    def clamp_start(value: Any) -> int:
        try:
            start = int(float(value))
        except (TypeError, ValueError):
            start = 0
        if duration > 0:
            start = max(0, min(int(duration), start))
        return max(0, start)

    points: List[Dict[str, Any]] = []
    for raw in data.get("points") or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()
        detail = str(raw.get("detail") or raw.get("text") or "").strip()
        if not title and not detail:
            continue
        points.append(
            {
                "start": clamp_start(raw.get("start")),
                "title": title[:40] or "要点",
                "detail": detail[:500],
            }
        )
    if not points:
        raise SummaryError("模型没有整理出要点，请重试", status_code=502)
    points.sort(key=lambda item: item["start"])
    high = _point_range(duration)[1]
    minutes = math.ceil(duration / 60) if duration > 0 else 0
    if minutes > 1 and len(points) > high:
        # 补齐后可能超上限；直接截断会砍掉末尾分钟，先按分钟段去重再截
        kept: List[Dict[str, Any]] = []
        seen: set = set()
        for item in points:
            bucket = min(int(item["start"] // 60), minutes - 1)
            if bucket in seen:
                continue
            seen.add(bucket)
            kept.append(item)
        points = kept
    points = points[:high]

    keywords: List[str] = []
    for raw in data.get("keywords") or []:
        word = str(raw or "").strip()
        if word and word not in keywords:
            keywords.append(word[:24])
    keywords = keywords[:8]

    quote = data.get("quote")
    quote_payload: Optional[Dict[str, Any]] = None
    if isinstance(quote, dict):
        text = str(quote.get("text") or "").strip()
        if text:
            quote_payload = {"text": text[:300], "start": clamp_start(quote.get("start"))}
    elif isinstance(quote, str) and quote.strip():
        quote_payload = {"text": quote.strip()[:300], "start": points[0]["start"]}

    return {
        "overview": overview[:1200],
        "points": points,
        "keywords": keywords,
        "quote": quote_payload,
    }


def _point_starts(raw_points: List[Dict[str, Any]]) -> List[float]:
    starts: List[float] = []
    for item in raw_points:
        try:
            starts.append(float(item.get("start")))
        except (TypeError, ValueError):
            continue
    starts.sort()
    return starts


def _missing_minutes(starts: List[float], duration: float) -> List[int]:
    """哪些分钟段一条要点都没有。"""
    if duration <= 0:
        return []
    return [
        minute
        for minute in range(math.ceil(duration / 60))
        if not any(minute * 60 <= start < (minute + 1) * 60 for start in starts)
    ]


def _start_in_minutes(value: Any, minutes: List[int]) -> bool:
    try:
        second = float(value)
    except (TypeError, ValueError):
        return False
    return any(minute * 60 <= second < (minute + 1) * 60 for minute in minutes)


def _transcript_excerpt(transcript: str, minutes: List[int], limit: int = 12) -> str:
    """把缺失分钟段的转写原句摘给模型，免得它把整分钟并进相邻要点。

    兼容两种转写格式：逐行带 ``[分:秒]``，以及压缩后只有组首带时间戳、
    其余行继承上一条锚点。
    """
    if not minutes:
        return ""
    picked: List[str] = []
    current_second: Optional[int] = None
    for line in transcript.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = re.match(r"\[(\d{2,}):(\d{2})\]\s*(.*)", stripped)
        if match:
            current_second = int(match.group(1)) * 60 + int(match.group(2))
            text = match.group(3).strip()
        else:
            text = stripped
        if current_second is None or not text:
            continue
        if any(minute * 60 <= current_second < (minute + 1) * 60 for minute in minutes):
            picked.append(stripped)
        if len(picked) >= limit:
            break
    return "\n".join(picked)


def _quality_problems(data: Dict[str, Any], duration: float) -> List[str]:
    """检查模型给的原始摘要是否覆盖全片，返回需要返工的具体原因。"""
    issues: List[str] = []
    overview = str(data.get("overview") or "").strip()
    min_overview = 150 if duration >= 180 else 80
    if len(overview) < min_overview:
        issues.append(
            f"overview 只有 {len(overview)} 字，需要至少 {min_overview} 字并写清论点、论据与结论"
        )

    raw_points = [item for item in data.get("points") or [] if isinstance(item, dict)]
    low, high = _point_range(duration)
    if len(raw_points) < low:
        issues.append(f"points 只有 {len(raw_points)} 条，本片时长需要 {low}-{high} 条")

    starts = _point_starts(raw_points)
    if not starts:
        issues.append("points 里没有可用的 start 时间")
        return issues
    if duration > 0:
        if starts[-1] > duration * 1.02:
            issues.append(
                f"最后一条要点在 {_fmt_time(starts[-1])}，超出视频总长 {_fmt_time(duration)}"
            )
        elif starts[-1] < duration * 0.85:
            issues.append(
                f"最后一条要点在 {_fmt_time(starts[-1])}，只覆盖到全片 "
                f"{int(starts[-1] / duration * 100)}%，需要覆盖到 {_fmt_time(duration * 0.85)} 以后"
            )
        missing = _missing_minutes(starts, duration)
        if missing:
            shown = "、".join(
                f"{_fmt_time(minute * 60)}-{_fmt_time(min((minute + 1) * 60, duration))}"
                for minute in missing[:4]
            )
            issues.append(
                f"{len(missing)} 个分钟段没有要点（{shown}{' 等' if len(missing) > 4 else ''}），"
                "每分钟至少 1 条"
            )

    details = [str(item.get("detail") or "").strip() for item in raw_points]
    if duration >= 180 and details and sum(len(text) for text in details) / len(details) < 15:
        issues.append("points 的 detail 太单薄，每条需要写清论点、例子与结论")
    return issues


# ---------------------------------------------------------------------- 缓存


def _cache_dir() -> Path:
    import paths

    return CACHE_DIR or (paths.RUNTIME_DIR / "summary_cache")


def _video_fingerprint(video: Path) -> str:
    try:
        stat = video.stat()
        raw = f"{video.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    except OSError:
        raw = str(video)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path: Path, payload: Any) -> None:
    """缓存写失败只降级，不影响总结本身。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(part, path)
    except OSError:
        pass


def _transcript_cache_path(video: Path) -> Path:
    return _cache_dir() / f"{_video_fingerprint(video)}.transcript.json"


def _load_transcript_cache(
    video: Path,
) -> Optional[Tuple[List[Tuple[float, float, str]], float, str]]:
    """按视频指纹读取 Whisper 转写缓存；指纹对不上（文件变过）就不用。"""
    data = _read_json(_transcript_cache_path(video))
    if not isinstance(data, dict):
        return None
    if data.get("fingerprint") != _video_fingerprint(video):
        return None
    cues: List[Tuple[float, float, str]] = []
    for item in data.get("cues") or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        try:
            cues.append((float(item[0]), float(item[1]), str(item[2])))
        except (TypeError, ValueError):
            continue
    if not cues:
        return None
    try:
        duration = float(data.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return cues, duration, str(data.get("language") or "")


def _save_transcript_cache(
    video: Path, cues: List[Tuple[float, float, str]], duration: float, language: str
) -> None:
    payload = {
        "version": 1,
        "fingerprint": _video_fingerprint(video),
        "language": language,
        "duration": float(duration or 0),
        "cues": [
            [round(float(start), 3), round(float(end), 3), text.strip()]
            for start, end, text in cues
            if text.strip()
        ],
    }
    if not payload["cues"]:
        return
    _write_json(_transcript_cache_path(video), payload)


# ---------------------------------------------------------------------- 分块


def _should_map_reduce(duration: float, transcript_chars: int) -> bool:
    return duration >= MAP_REDUCE_MIN_SECONDS or transcript_chars > MAX_TRANSCRIPT_CHARS


def _chunk_lines(
    cues: Iterable[Tuple[float, float, str]], chunk_seconds: float = MAP_CHUNK_SECONDS
) -> List[Tuple[float, float, List[Tuple[float, str]]]]:
    """按时间窗把转写切成若干块，块边界落在句子之间。返回 (起, 止, [(起, 文本)])。"""
    lines = [(float(start), text.strip()) for start, _end, text in cues if text.strip()]
    if not lines:
        return []
    chunks: List[Tuple[float, float, List[Tuple[float, str]]]] = []
    current: List[Tuple[float, str]] = []
    chunk_start = lines[0][0]
    for start, text in lines:
        if current and start - chunk_start >= chunk_seconds:
            chunks.append((chunk_start, current[-1][0], current))
            current = []
            chunk_start = start
        current.append((start, text))
    if current:
        chunks.append((chunk_start, current[-1][0], current))
    return chunks


def _transcript_hash(lines: Iterable[Tuple[float, str]]) -> str:
    payload = "\n".join(f"{int(round(start * 1000))}|{text}" for start, text in lines)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _chunk_cache_path(video: Path, model: str, transcript_hash: str) -> Path:
    key = hashlib.sha1(
        f"{model}|{transcript_hash}|{MAP_CHUNK_SECONDS}".encode("utf-8")
    ).hexdigest()[:16]
    return _cache_dir() / f"{_video_fingerprint(video)}.{key}.chunks.json"


def _chunk_messages(
    title: str, chunk: Tuple[float, float, List[Tuple[float, str]]], prev_tail: str
) -> List[Dict[str, str]]:
    start, end, lines = chunk
    context = f"上一段结尾：{prev_tail}\n" if prev_tail else ""
    user = (
        f"视频标题：{title}\n"
        f"这是全片 [{_fmt_time(start)}-{_fmt_time(end)}] 这一段。\n"
        f"{context}转写内容：\n{_format_transcript(lines)}\n\n"
        "请只整理这一段，按约定 JSON 输出。points 的 start 使用上面方括号锚点（换算成秒）。"
    )
    return [
        {"role": "system", "content": MAP_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def _normalize_map(
    data: Dict[str, Any], chunk: Tuple[float, float, List[Tuple[float, str]]]
) -> Dict[str, Any]:
    start, end, _lines = chunk
    lo, hi = int(start), int(max(start, end))
    points: List[Dict[str, Any]] = []
    for raw in data.get("points") or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()
        detail = str(raw.get("detail") or raw.get("text") or "").strip()
        if not title and not detail:
            continue
        try:
            second = int(float(raw.get("start")))
        except (TypeError, ValueError):
            second = lo
        second = max(lo, min(hi, second))
        points.append({"start": second, "title": title[:40] or "要点", "detail": detail[:500]})
    keywords: List[str] = []
    for word in data.get("keywords") or []:
        text = str(word or "").strip()
        if text and text not in keywords:
            keywords.append(text[:24])
    quote_payload: Optional[Dict[str, Any]] = None
    quote = data.get("quote")
    if isinstance(quote, dict):
        text = str(quote.get("text") or "").strip()
        if text:
            try:
                second = int(float(quote.get("start")))
            except (TypeError, ValueError):
                second = lo
            quote_payload = {"text": text[:300], "start": max(lo, min(hi, second))}
    return {
        "start": float(start),
        "end": float(end),
        "summary": str(data.get("summary") or "").strip()[:300],
        "points": points,
        "keywords": keywords[:8],
        "quote": quote_payload,
    }


def _reduce_messages(
    title: str, duration: float, maps: List[Dict[str, Any]]
) -> List[Dict[str, str]]:
    summaries = "\n".join(
        f"[{_fmt_time(item['start'])}-{_fmt_time(item['end'])}] {item['summary'] or '（本段无概括）'}"
        for item in maps
    )
    points: List[Dict[str, Any]] = []
    for item in maps:
        points.extend(item.get("points") or [])
    points.sort(key=lambda point: point["start"])
    compact = "\n".join(
        f"- [{_fmt_time(point['start'])}] {point['title']}：{point['detail']}"
        for point in points
    )
    quotes = [
        f"- [{_fmt_time(item['quote']['start'])}] “{item['quote']['text']}”"
        for item in maps
        if isinstance(item.get("quote"), dict) and item["quote"].get("text")
    ]
    candidates = "\n".join(quotes) if quotes else "（无候选原话）"
    user = (
        f"视频标题：{title}\n全片时长：{_fmt_time(duration)}\n\n"
        f"分段概括：\n{summaries}\n\n"
        f"已整理的要点：\n{compact}\n\n"
        f"候选原话：\n{candidates}\n\n"
        "请输出全片总概括、关键词与一句代表性原话，按约定 JSON 输出。"
    )
    return [
        {"role": "system", "content": REDUCE_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


class SummaryManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, asyncio.Task] = {}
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
            item.pop("_cancel", None)
            if item.get("status") in ("queued", "processing"):
                source = Path(str(item.get("source_path") or ""))
                if source.is_file() and summary_path(source).is_file():
                    item["status"] = "completed"
                    item["progress"] = 100
                    item["error"] = None
                else:
                    item["status"] = "failed"
                    item["error"] = RESTART_INTERRUPTED
                    item["detail"] = ""
                item["stage"] = ""
                item["finished_at"] = item.get("finished_at") or _now()
            self._tasks[str(item["id"])] = item

    def _persist(self) -> None:
        payload = [
            {key: value for key, value in task.items() if key != "_cancel"}
            for task in self._tasks.values()
        ]
        path = _tasks_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)
        os.replace(temp, path)

    def _public(self, task: Dict[str, Any]) -> SummaryTask:
        return SummaryTask(
            id=task["id"],
            ref=task.get("ref") or "",
            title=task.get("title") or "",
            filename=task.get("filename") or "",
            status=task.get("status") or "queued",
            stage=task.get("stage") or "",
            progress=int(task.get("progress") or 0),
            duration=float(task.get("duration") or 0),
            model=task.get("model") or "",
            provider=task.get("provider") or "",
            error=task.get("error"),
            detail=task.get("detail") or "",
            created_at=task.get("created_at") or _now(),
            finished_at=task.get("finished_at"),
        )

    def list_tasks(self) -> SummaryTasksResponse:
        tasks = sorted(
            self._tasks.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        return SummaryTasksResponse(tasks=[self._public(item) for item in tasks])

    def get_task(self, task_id: str) -> SummaryTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise SummaryError("摘要任务不存在", status_code=404)
        return self._public(task)

    def _active_for(self, ref: str) -> Optional[Dict[str, Any]]:
        candidates = [
            task
            for task in self._tasks.values()
            if task.get("ref") == ref
            and task.get("status") in ("queued", "processing")
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: str(item.get("created_at") or ""))

    def _latest_for(self, ref: str) -> Optional[Dict[str, Any]]:
        candidates = [task for task in self._tasks.values() if task.get("ref") == ref]
        if not candidates:
            return None
        return max(candidates, key=lambda item: str(item.get("created_at") or ""))

    # ------------------------------------------------------------------ 查询

    def _soft_video(self, ref: str) -> Optional[Path]:
        try:
            return subtitle_manager.resolve_video(ref)
        except SubtitleError:
            return None

    def result(self, ref: str) -> SummaryResult:
        video = self._soft_video(ref)
        if video is None:
            raise SummaryError("文件路径不合法或文件已不存在", status_code=404)
        path = summary_path(video)
        if not path.is_file():
            raise SummaryError("这条视频还没有生成摘要", status_code=404)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SummaryError("摘要文件读取失败，请重新生成", status_code=500) from exc
        if not isinstance(data, dict):
            raise SummaryError("摘要文件格式不对，请重新生成", status_code=500)
        return SummaryResult(
            ref=ref,
            title=str(data.get("title") or _title_of(video)),
            model=str(data.get("model") or ""),
            provider=str(data.get("provider") or ""),
            created_at=str(data.get("created_at") or ""),
            duration=float(data.get("duration") or 0),
            transcript_source=str(data.get("transcript_source") or ""),
            transcript_file=str(data.get("transcript_file") or ""),
            overview=str(data.get("overview") or ""),
            points=[SummaryPoint(**item) for item in data.get("points") or []],
            keywords=[str(word) for word in data.get("keywords") or []],
            quote=SummaryQuote(**data["quote"]) if isinstance(data.get("quote"), dict) else None,
            transcript=[
                SummaryTranscriptCue(**item) for item in data.get("transcript") or []
            ],
            partial_chunks=int(data.get("partial_chunks") or 0),
        )

    def lookup(self, refs: List[str]) -> SummaryLookupResponse:
        items: Dict[str, SummaryLookupItem] = {}
        for ref in refs[:300]:
            key = str(ref or "").strip()
            if not key:
                continue
            video = self._soft_video(key)
            if video is None:
                items[key] = SummaryLookupItem(state="none")
                continue
            path = summary_path(video)
            if path.is_file():
                created_at = ""
                title = _title_of(video)
                overview = ""
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        created_at = str(data.get("created_at") or "")
                        title = str(data.get("title") or title)
                        overview = str(data.get("overview") or "")
                except (OSError, json.JSONDecodeError):
                    pass
                items[key] = SummaryLookupItem(
                    state="done",
                    title=title,
                    created_at=created_at,
                    overview=overview[:160],
                )
                continue
            active = self._active_for(key)
            if active is not None:
                items[key] = SummaryLookupItem(
                    state="running",
                    task_id=active["id"],
                    progress=int(active.get("progress") or 0),
                    detail=active.get("detail") or "",
                    title=active.get("title") or _title_of(video),
                )
                continue
            latest = self._latest_for(key)
            if latest is not None and latest.get("status") in ("failed", "canceled"):
                items[key] = SummaryLookupItem(
                    state="failed",
                    task_id=latest["id"],
                    error=latest.get("error") or "",
                    detail=latest.get("detail") or "",
                    title=latest.get("title") or _title_of(video),
                )
                continue
            items[key] = SummaryLookupItem(state="none", title=_title_of(video))
        return SummaryLookupResponse(items=items)

    # ------------------------------------------------------------------ 生成

    async def generate(
        self, ref: str, force: bool = False, title: Optional[str] = None
    ) -> SummaryTask:
        raw = str(ref or "").strip()
        # 素材库传上来的作品标题：任务列表与提示词都用它，比掉落回文件名 / 作品 id 可读
        task_title = str(title or "").strip()[:80]
        try:
            video = subtitle_manager.resolve_video(raw)
        except SubtitleError as exc:
            raise SummaryError(exc.message, exc.detail, exc.status_code) from exc
        try:
            config = model_settings.resolve_settings()
        except model_settings.ModelSettingsError as exc:
            raise SummaryError(exc.message, "models", 409) from exc
        active = self._active_for(raw)
        if active is not None:
            return self._public(active)
        result_file = summary_path(video)
        if result_file.is_file() and not force:
            latest = self._latest_for(raw)
            if latest is not None and latest.get("status") == "completed":
                return self._public(latest)
        info = await asyncio.to_thread(subtitle_manager._probe, video)  # noqa: SLF001
        task_id = f"sm_{uuid.uuid4().hex[:10]}"
        task: Dict[str, Any] = {
            "id": task_id,
            "ref": raw,
            "source_path": str(video),
            "title": task_title or _title_of(video),
            "filename": video.name,
            "status": "queued",
            "stage": "",
            "progress": 0,
            "duration": float(info.get("duration") or 0),
            "model": config["model"],
            "provider": config["provider"],
            "error": None,
            "detail": "",
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task_id] = task
        self._persist()
        self._runners[task_id] = asyncio.create_task(self._run(task_id, force))
        return self._public(task)

    async def cancel(self, task_id: str) -> SummaryTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise SummaryError("摘要任务不存在", status_code=404)
        if task.get("status") not in ("queued", "processing"):
            return self._public(task)
        task["_cancel"] = True
        if task.get("status") == "queued":
            runner = self._runners.get(task_id)
            if runner is not None and not runner.done():
                runner.cancel()
        return self._public(task)

    # ------------------------------------------------------------------ 执行

    def _update(self, task: Dict[str, Any], stage: str, progress: int) -> None:
        task["stage"] = stage
        task["progress"] = max(0, min(100, progress))
        self._persist()

    async def _run(self, task_id: str, force: bool) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        async with self._semaphore:
            if task.pop("_cancel", False):
                task["status"] = "canceled"
                task["error"] = "已取消生成"
                task["detail"] = ""
                task["finished_at"] = _now()
                self._persist()
                return
            task["status"] = "processing"
            self._update(task, "locating", 2)
            try:
                video = Path(str(task["source_path"]))
                cues, subtitle_name = await asyncio.to_thread(_existing_cues, video)
                transcript_source = "subtitle" if cues else "whisper"
                transcript_file = subtitle_name
                if not cues:
                    cached = await asyncio.to_thread(_load_transcript_cache, video)
                    if cached is not None:
                        cues, cached_duration, _language = cached
                        if cached_duration > 0:
                            task["duration"] = cached_duration
                    if not cues:
                        def on_progress(stage: str, percent: int) -> None:
                            if task.get("_cancel"):
                                return
                            self._update(task, stage, max(2, min(70, int(percent * 0.7))))

                        try:
                            language, cues, duration = await subtitle_manager.transcribe_cues(
                                task["ref"],
                                on_progress=on_progress,
                                should_cancel=lambda: bool(task.get("_cancel")),
                            )
                        except SubtitleError as exc:
                            raise SummaryError(
                                exc.message,
                                "whisper" if exc.detail == "whisper" else exc.detail,
                                exc.status_code,
                            ) from exc
                        if duration > 0:
                            task["duration"] = duration
                        if cues:
                            await asyncio.to_thread(
                                _save_transcript_cache,
                                video,
                                cues,
                                float(task.get("duration") or 0),
                                language,
                            )
                if task.pop("_cancel", False):
                    raise asyncio.CancelledError()
                task.pop("_cancel", None)

                self._update(task, "summarizing", 72)
                config = model_settings.resolve_settings()
                title = str(task.get("title") or _title_of(video))
                duration = float(task.get("duration") or 0)
                lines = [
                    (float(start), text.strip())
                    for start, _end, text in cues
                    if text.strip()
                ]
                full_chars = sum(len(text) + 9 for _start, text in lines)
                chunks = (
                    _chunk_lines(cues)
                    if lines and _should_map_reduce(duration, full_chars)
                    else []
                )
                if len(chunks) >= 2:
                    data = await self._map_reduce(config, task, title, duration, cues, chunks)
                else:
                    transcript, sampled = _sample_transcript(cues)
                    if not transcript:
                        raise SummaryError("这个视频没有可用的语音内容", status_code=400)
                    data = await self._summarize(config, title, duration, transcript, sampled)
                if task.pop("_cancel", False):
                    raise asyncio.CancelledError()

                self._update(task, "writing", 95)
                payload = {
                    "version": 1,
                    "ref": task["ref"],
                    "title": task.get("title"),
                    "created_at": _now(),
                    "duration": float(task.get("duration") or 0),
                    "provider": config["provider"],
                    "model": config["model"],
                    "transcript_source": transcript_source,
                    "transcript_file": transcript_file,
                    "note": task.get("note") or "",
                    "partial_chunks": int(task.get("partial_chunks") or 0),
                    "overview": data["overview"],
                    "points": data["points"],
                    "keywords": data["keywords"],
                    "quote": data["quote"],
                    "transcript": [
                        {"start": round(float(start), 2), "text": text.strip()}
                        for start, _end, text in cues
                        if text.strip()
                    ],
                }
                await asyncio.to_thread(self._write_result, video, payload)
                task["status"] = "completed"
                task["stage"] = ""
                task["progress"] = 100
                task["error"] = None
                task["detail"] = ""
                task["finished_at"] = _now()
                self._persist()
            except asyncio.CancelledError:
                task["status"] = "canceled"
                task["error"] = "已取消生成"
                task["detail"] = ""
                task["stage"] = ""
                task["finished_at"] = _now()
                self._persist()
            except Exception as exc:  # noqa: BLE001
                utils.logger.warning(f"[Summary] 生成失败 {task_id}: {exc}")
                task["status"] = "failed"
                task["error"] = getattr(exc, "message", "") or str(exc) or "生成失败"
                task["detail"] = getattr(exc, "detail", "") or ""
                task["stage"] = ""
                task["finished_at"] = _now()
                self._persist()
            finally:
                task.pop("_cancel", None)
                self._runners.pop(task_id, None)

    @staticmethod
    def _write_result(video: Path, payload: Dict[str, Any]) -> None:
        if not video.is_file():
            raise SummaryError("原视频已被移动或删除", status_code=404)
        target = summary_path(video)
        part = target.with_suffix(".json.part")
        part.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        part.replace(target)

    async def _map_chunk(
        self,
        config: Dict[str, str],
        title: str,
        chunk: Tuple[float, float, List[Tuple[float, str]]],
        prev_tail: str,
    ) -> Dict[str, Any]:
        messages = _chunk_messages(title, chunk, prev_tail)
        last_exc: Optional[Exception] = None
        for _attempt in range(MAP_CHUNK_RETRY + 1):
            try:
                reply = await model_settings.chat(config, messages)
                return _normalize_map(_extract_json(reply), chunk)
            except (model_settings.ModelSettingsError, SummaryError) as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc

    async def _map_chunks(
        self,
        config: Dict[str, str],
        title: str,
        chunks: List[Tuple[float, float, List[Tuple[float, str]]]],
        on_done: Optional[Any] = None,
        should_cancel: Optional[Any] = None,
    ) -> List[Optional[Dict[str, Any]]]:
        semaphore = asyncio.Semaphore(max(1, MAP_CONCURRENCY))
        results: List[Optional[Dict[str, Any]]] = [None] * len(chunks)

        async def run(index: int) -> None:
            if should_cancel is not None and should_cancel():
                return
            async with semaphore:
                tail = ""
                if index > 0:
                    tail = chunks[index - 1][2][-1][1][-120:]
                try:
                    results[index] = await self._map_chunk(config, title, chunks[index], tail)
                except Exception as exc:  # noqa: BLE001
                    utils.logger.warning(f"[Summary] 分段 {index + 1} 总结失败: {exc}")
                    results[index] = None
                if on_done is not None:
                    on_done()

        await asyncio.gather(*(run(index) for index in range(len(chunks))))
        return results

    async def _reduce(
        self,
        config: Dict[str, str],
        title: str,
        duration: float,
        maps: List[Dict[str, Any]],
        full_transcript: str,
    ) -> Dict[str, Any]:
        messages = _reduce_messages(title, duration, maps)
        data: Optional[Dict[str, Any]] = None
        for attempt in range(2):
            try:
                reply = await model_settings.chat(config, messages)
                data = _extract_json(reply)
            except (model_settings.ModelSettingsError, SummaryError) as exc:
                if attempt == 1:
                    raise SummaryError(
                        exc.message,
                        getattr(exc, "detail", ""),
                        status_code=502,
                    ) from exc
                continue
            if str(data.get("overview") or "").strip():
                break

        points: List[Dict[str, Any]] = []
        for item in maps:
            points.extend(item.get("points") or [])
        keywords: List[str] = []
        for word in (data or {}).get("keywords") or []:
            text = str(word or "").strip()
            if text and text not in keywords:
                keywords.append(text[:24])
        merged: Dict[str, Any] = {
            "overview": str((data or {}).get("overview") or "").strip(),
            "points": points,
            "keywords": keywords[:8],
            "quote": (data or {}).get("quote"),
        }
        if not merged["overview"]:
            merged["overview"] = "；".join(
                item["summary"] for item in maps if item.get("summary")
            )[:1200]
        if not isinstance(merged["quote"], dict):
            for item in maps:
                if isinstance(item.get("quote"), dict):
                    merged["quote"] = item["quote"]
                    break
        if _quality_problems(merged, duration):
            merged = await self._fill_missing_points(config, merged, duration, full_transcript)
        return _normalize_summary(merged, duration)

    async def _map_reduce(
        self,
        config: Dict[str, str],
        task: Dict[str, Any],
        title: str,
        duration: float,
        cues: List[Tuple[float, float, str]],
        chunks: List[Tuple[float, float, List[Tuple[float, str]]]],
    ) -> Dict[str, Any]:
        lines = [(float(start), text.strip()) for start, _end, text in cues if text.strip()]
        transcript_hash = _transcript_hash(lines)
        cache_path = _chunk_cache_path(
            Path(str(task["source_path"])), config["model"], transcript_hash
        )
        cached = _read_json(cache_path)
        if isinstance(cached, list) and len(cached) == len(chunks):
            maps: List[Optional[Dict[str, Any]]] = list(cached)
        else:
            completed = {"count": 0}

            def on_done() -> None:
                completed["count"] += 1
                self._update(
                    task,
                    "summarizing",
                    72 + int(completed["count"] / max(1, len(chunks)) * 20),
                )

            maps = await self._map_chunks(
                config,
                title,
                chunks,
                on_done=on_done,
                should_cancel=lambda: bool(task.get("_cancel")),
            )
            if maps and all(item is not None for item in maps):
                _write_json(cache_path, maps)

        if task.get("_cancel"):
            raise asyncio.CancelledError()
        good = [item for item in maps if item]
        missing = len(chunks) - len(good)
        if not good:
            raise SummaryError("分段总结全部失败，请重试或更换模型", status_code=502)
        self._update(task, "summarizing", 92)
        full_transcript = _format_transcript(lines, compress=True)
        data = await self._reduce(config, title, duration, good, full_transcript)
        if missing:
            task["note"] = f"{missing} 个分段未能总结，已用其余分段生成"
            task["partial_chunks"] = missing
            utils.logger.warning(f"[Summary] {task['note']}")
        return data

    async def _fill_missing_points(
        self,
        config: Dict[str, str],
        raw: Dict[str, Any],
        duration: float,
        transcript: str,
    ) -> Dict[str, Any]:
        """整篇重写总把空的分钟并进相邻要点，最后改成只针对缺失段补几条。"""
        if not isinstance(raw, dict) or duration <= 0:
            return raw
        points = [item for item in raw.get("points") or [] if isinstance(item, dict)]
        missing = _missing_minutes(_point_starts(points), duration)
        excerpt = _transcript_excerpt(transcript, missing)
        if not missing or not excerpt:
            return raw
        windows = "、".join(
            f"{_fmt_time(minute * 60)}-{_fmt_time(min((minute + 1) * 60, duration))}"
            for minute in missing
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"下面是一个 {_fmt_time(duration)} 视频里几个分钟段的转写原文：\n{excerpt}\n\n"
                    f"只为 {windows} 这几个分钟段各写一条要点，输出 JSON："
                    '{"points": [{"start": 秒, "title": "不超过 14 个字", "detail": "2-4 句话"}]}。'
                    "每条 start 必须落在对应分钟段内，detail 写清这一分钟的具体论点、例子与结论。"
                ),
            },
        ]
        try:
            reply = await model_settings.chat(config, messages)
            data = _extract_json(reply)
        except (model_settings.ModelSettingsError, SummaryError):
            return raw
        extra = [
            item
            for item in data.get("points") or []
            if isinstance(item, dict) and _start_in_minutes(item.get("start"), missing)
        ]
        if not extra:
            return raw
        merged = dict(raw)
        merged["points"] = points + extra
        return merged

    async def _summarize(
        self,
        config: Dict[str, str],
        title: str,
        duration: float,
        transcript: str,
        sampled: bool,
    ) -> Dict[str, Any]:
        note = "（转写较长，已按比例抽取部分片段）" if sampled else ""
        low, high = _point_range(duration)
        requirements = f"本片要求：points 输出 {low}-{high} 条，每分钟至少 1 条"
        if duration > 0:
            requirements += f"（全片 {math.ceil(duration / 60)} 个分钟段，每段都要有要点）"
            requirements += (
                f"，第一条不晚于 {_fmt_time(duration * 0.05)}，"
                f"最后一条不早于 {_fmt_time(duration * 0.85)}"
            )
        requirements += "；overview 用 200-400 字覆盖全片。"
        user = (
            f"视频标题：{title}\n"
            f"视频时长：{_fmt_time(duration)}\n"
            f"转写内容{note}：\n{transcript}\n\n"
            f"请按约定 JSON 结构输出。{requirements}"
            "points 里的 start 请使用上面方括号里的时间（换算成秒）。"
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ]
        for attempt in range(MAX_ATTEMPTS):
            try:
                reply = await model_settings.chat(config, messages)
            except model_settings.ModelSettingsError as exc:
                raise SummaryError(exc.message, exc.detail, status_code=502) from exc
            try:
                raw = _extract_json(reply)
            except SummaryError as exc:
                if attempt < MAX_ATTEMPTS - 1:
                    problems = [exc.message]
                    raw = None
                else:
                    raise
            else:
                problems = _quality_problems(raw, duration)
                if not problems:
                    return _normalize_summary(raw, duration)
                if attempt == MAX_ATTEMPTS - 1:
                    raw = await self._fill_missing_points(config, raw, duration, transcript)
                    problems = _quality_problems(raw, duration)
                    if problems:
                        utils.logger.warning(f"[Summary] 补齐后仍不达标：{problems}")
                    return _normalize_summary(raw, duration)
            feedback = (
                "上一版摘要不合格：" + "；".join(problems) + "。\n"
                f"请重新整理：{requirements}"
                "注意 points 必须按时间顺序从开头铺到结尾，每分钟都要有一条，不要把观点堆在开头。"
            )
            if isinstance(raw, dict):
                missing = _missing_minutes(
                    _point_starts([item for item in raw.get("points") or [] if isinstance(item, dict)]),
                    duration,
                )
                excerpt = _transcript_excerpt(transcript, missing)
                if excerpt:
                    feedback += f"\n这些分钟段的转写原文，请在对应分钟各写一条要点：\n{excerpt}"
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
                {"role": "assistant", "content": reply},
                {"role": "user", "content": feedback},
            ]
        raise SummaryError("模型没有给出合格的摘要，请重试或更换模型", status_code=502)


summary_manager = SummaryManager()
