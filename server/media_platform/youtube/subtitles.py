# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 平台自带字幕轨道（含自动字幕）的选择、下载参数与 VTT 转 SRT。

用户勾选的是一组「语言族」（zh / en / ko / ja），YouTube 实际返回的
语言码更细（zh-Hans、zh-Hant、en-US…），这里统一按族收口，并优先挑
简体中文，落成 ``video.zh.srt`` 这种素材库认识的命名。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SUPPORTED_FAMILIES: Tuple[str, ...] = ("zh", "en", "ko", "ja")

# 同一语言族内的优先级：越靠前越优先（简体中文优先于繁体）
PREFERRED_CODES: Dict[str, Tuple[str, ...]] = {
    "zh": ("zh-Hans", "zh-CN", "zh-SG", "zh", "zh-Hant", "zh-TW", "zh-HK"),
    "en": ("en", "en-US", "en-GB", "en-orig"),
    "ko": ("ko", "ko-KR"),
    "ja": ("ja", "ja-JP"),
}

_TIMESTAMP_RE = re.compile(r"^(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})$")
_TAG_RE = re.compile(r"<[^>]*>")
_CUE_SETTINGS_RE = re.compile(
    r"\s+(?:align|position|line|size|region|vertical|snapToLines|viewport|scroll):\S+"
)


def parse_families(raw: str) -> List[str]:
    """把 UI 传来的 ``zh,en`` 解析成受支持的语言族列表（去重保序）。"""
    families: List[str] = []
    for item in str(raw or "").replace("，", ",").split(","):
        family = item.strip().lower()
        if family in SUPPORTED_FAMILIES and family not in families:
            families.append(family)
    return families


def language_patterns(families: List[str]) -> List[str]:
    """yt-dlp 的 subtitleslangs 支持正则，``zh.*`` 能连带匹配 zh-Hans / zh-Hant。"""
    return [f"{family}.*" for family in families if family in SUPPORTED_FAMILIES]


def subtitle_opts(raw: str) -> Dict[str, object]:
    """生成 yt-dlp 字幕参数；未选语言时返回空字典。"""
    families = parse_families(raw)
    if not families:
        return {}
    return {
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": language_patterns(families),
        "subtitlesformat": "vtt",
    }


def family_for_code(code: str) -> str:
    """``zh-Hans`` → ``zh``；不是受支持语言返回空串。"""
    base = str(code or "").strip().split("-")[0].lower()
    return base if base in SUPPORTED_FAMILIES else ""


def pick_subtitle_codes(info: Dict[str, object], families: List[str]) -> Dict[str, str]:
    """按优先级为每个语言族挑一条字幕轨（手动字幕优先于自动字幕）。

    YouTube 的自动字幕里还挂着大量翻译轨（``zh-Hans-ar`` 这类），
    用 ``zh.*`` 正则会把它们全请求一遍并触发限流；这里只认
    ``PREFERRED_CODES`` 里的正规语言码，挑不到就明确放弃该语言。
    """
    manual = info.get("subtitles") if isinstance(info.get("subtitles"), dict) else {}
    auto = (
        info.get("automatic_captions")
        if isinstance(info.get("automatic_captions"), dict)
        else {}
    )
    picked: Dict[str, str] = {}
    for family in families:
        if family not in PREFERRED_CODES:
            continue
        for source in (manual, auto):
            for code in PREFERRED_CODES[family]:
                if source.get(code):
                    picked[family] = code
                    break
            if family in picked:
                break
    return picked


def _srt_timestamp(value: str) -> str:
    match = _TIMESTAMP_RE.match(str(value or "").strip())
    if not match:
        return ""
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    millis = match.group(4)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis}"


def _cue_times(line: str) -> Optional[Tuple[str, str]]:
    if "-->" not in line:
        return None
    left, _, right = line.partition("-->")
    end = _CUE_SETTINGS_RE.split(right.strip())[0].strip()
    start_srt = _srt_timestamp(left.strip())
    end_srt = _srt_timestamp(end)
    if not start_srt or not end_srt:
        return None
    return start_srt, end_srt


def vtt_to_srt(text: str) -> str:
    """把 WebVTT 文本转成 SRT；无法识别的块直接丢弃。"""
    normalized = str(text or "").replace("\ufeff", "")
    blocks = re.split(r"\r?\n\s*\r?\n", normalized)
    cues: List[Tuple[str, str, str]] = []
    for block in blocks:
        lines = [line.strip("\r").strip() for line in block.splitlines()]
        lines = [line for line in lines if line]
        if not lines:
            continue
        for index, line in enumerate(lines):
            times = _cue_times(line)
            if not times:
                continue
            body = [_TAG_RE.sub("", item).strip() for item in lines[index + 1 :]]
            body = [item for item in body if item]
            if not body:
                break
            payload = "\n".join(body)
            # 自动字幕滚动时会连续吐出相同文本，去重免得 SRT 里满屏重复
            if cues and cues[-1][2] == payload:
                break
            cues.append((times[0], times[1], payload))
            break
    return "\n".join(
        f"{index}\n{start} --> {end}\n{payload}\n"
        for index, (start, end, payload) in enumerate(cues, 1)
    )


def convert_subtitle_files(directory: Path, stem: str, families: List[str]) -> Dict[str, Path]:
    """把 ``{stem}.<code>.vtt`` 按语言族择优转成 ``{stem}.<family>.srt``。

    已存在的 SRT（本地生成或上次下载）不覆盖；转换成功后删掉本次用到的 VTT。
    """
    wanted = [family for family in families if family in SUPPORTED_FAMILIES]
    if not wanted:
        return {}

    candidates: Dict[str, List[Tuple[int, Path]]] = {family: [] for family in wanted}
    for path in sorted(directory.glob(f"{stem}.*.vtt")):
        parts = path.name.split(".")
        if len(parts) < 3:
            continue
        code = ".".join(parts[1:-1])
        family = family_for_code(code)
        if family not in candidates:
            continue
        preferred = PREFERRED_CODES.get(family, ())
        rank = preferred.index(code) if code in preferred else len(preferred)
        candidates[family].append((rank, path))

    written: Dict[str, Path] = {}
    consumed: List[Path] = []
    for family in wanted:
        items = candidates.get(family) or []
        if not items:
            continue
        items.sort(key=lambda item: item[0])
        consumed.extend(path for _, path in items)
        target = directory / f"{stem}.{family}.srt"
        if target.is_file() and target.stat().st_size > 0:
            continue
        source = items[0][1]
        try:
            srt = vtt_to_srt(source.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
        if not srt.strip():
            continue
        try:
            target.write_text(srt, encoding="utf-8")
        except OSError:
            continue
        written[family] = target

    for path in consumed:
        try:
            path.unlink()
        except OSError:
            pass
    return written
