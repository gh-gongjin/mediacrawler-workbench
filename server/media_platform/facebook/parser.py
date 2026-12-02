# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Facebook 作品的展示规则：正文、统计、作者与媒体选择。

页面结构由 ``client.py`` 里的脚本从 DOM 里取出来，这里只做归一化：
文本截断、统计数字、发布时间、媒体分类。取数与归一化分开，页面改版时
只需要改脚本，归一化逻辑可以单独测。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

# 单条作品最多落盘多少个媒体
MAX_MEDIA_PER_POST = 10
# 正文里保留的最大长度
MAX_BODY_LENGTH = 5000

# 统计数字：1,234 / 1.2K / 3M
COUNT_PATTERN = re.compile(r"(\d[\d,.\s]*)\s*([KMB])?", re.IGNORECASE)
# 「126 reactions」「36 comments」这类说明文字
LABEL_COUNT_PATTERNS = {
    "liked": re.compile(r"([\d,.]+\s*[KMB]?)\s*(?:reactions?|likes?|次赞|个赞)", re.IGNORECASE),
    "comment": re.compile(r"([\d,.]+\s*[KMB]?)\s*(?:comments?|条评论|评论)", re.IGNORECASE),
    "share": re.compile(r"([\d,.]+\s*[KMB]?)\s*(?:shares?|次分享|分享)", re.IGNORECASE),
}
# 反过来的写法：「Comments 36」
REVERSED_COUNT_PATTERNS = {
    "liked": re.compile(r"(?:reactions?|likes?)\s*([\d,.]+\s*[KMB]?)", re.IGNORECASE),
    "comment": re.compile(r"(?:comments?)\s*([\d,.]+\s*[KMB]?)", re.IGNORECASE),
    "share": re.compile(r"(?:shares?)\s*([\d,.]+\s*[KMB]?)", re.IGNORECASE),
}

# 绝对时间：2026年10月30日 / 10月30日 / October 30, 2026 / 2026-10-30 10:20
ABSOLUTE_TIME_PATTERNS = (
    re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日(?:[^\d]*(\d{1,2}):(\d{2}))?"),
    re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?"),
    re.compile(r"([A-Za-z]+)\s+(\d{1,2}),?\s*(\d{4})"),
    re.compile(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})"),
)
# 只有月日：10月30日 / October 30
MONTH_DAY_PATTERNS = (
    re.compile(r"(\d{1,2})月(\d{1,2})日"),
    re.compile(r"([A-Za-z]+)\s+(\d{1,2})"),
)
# 相对时间：2小时前 / 3 hours ago / 昨天 / Just now
RELATIVE_TIME_PATTERNS = (
    (re.compile(r"(\d+)\s*(?:秒|秒钟|seconds?|secs?)\s*(?:前|ago)"), 1),
    (re.compile(r"(\d+)\s*(?:分钟|minutes?|mins?)\s*(?:前|ago)"), 60),
    (re.compile(r"(\d+)\s*(?:小时|hours?|hrs?)\s*(?:前|ago)"), 3600),
    (re.compile(r"(\d+)\s*(?:天|days?)\s*(?:前|ago)"), 86400),
    (re.compile(r"(\d+)\s*(?:周|weeks?)\s*(?:前|ago)"), 604800),
    (re.compile(r"(\d+)\s*(?:个月|months?)\s*(?:前|ago)"), 2592000),
    (re.compile(r"(\d+)\s*(?:年|years?)\s*(?:前|ago)"), 31536000),
)

MONTH_NAMES = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def first_line(text: str) -> str:
    """取第一行非空文本，用来给没有标题的作品起标题。"""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def post_title(text: str, author: str) -> str:
    """作品标题：正文第一行，正文为空时用「谁发的」。"""
    title = first_line(text) or (f"{author} 的动态" if author else "Facebook 动态")
    return title[:500]


def parse_count(value) -> int:
    """把 ``1.2K`` / ``3M`` / ``1,234`` 这样的统计数字解析成整数。"""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return 0
    matched = COUNT_PATTERN.search(text.replace(" ", ""))
    if not matched:
        return 0
    number = matched.group(1).replace(",", "").replace(" ", "")
    suffix = (matched.group(2) or "").upper()
    try:
        result = float(number)
    except ValueError:
        return 0
    if suffix == "K":
        result *= 1000
    elif suffix == "M":
        result *= 1000000
    elif suffix == "B":
        result *= 1000000000
    return int(result)


def parse_counts(labels: List[str], lines: List[str]) -> Dict[str, int]:
    """从说明文字与短文本行里找点赞、评论、分享数。

    Facebook 不给稳定的计数接口，页面上的说法也随版本变，所以这里按
    多种写法依次尝试，取不到就是 0，不硬猜。
    """
    counts = {"liked": 0, "comment": 0, "share": 0}
    haystack = " | ".join([str(item) for item in labels] + [str(item) for item in lines])
    if not haystack:
        return counts
    for key, pattern in LABEL_COUNT_PATTERNS.items():
        matched = pattern.search(haystack)
        if matched:
            counts[key] = parse_count(matched.group(1))
    for key, pattern in REVERSED_COUNT_PATTERNS.items():
        if counts[key]:
            continue
        matched = pattern.search(haystack)
        if matched:
            counts[key] = parse_count(matched.group(1))
    return counts


def _to_timestamp(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    try:
        moment = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
    except ValueError:
        return 0
    return int(moment.timestamp())


def parse_created_at(candidates: List[str], utime: str = "", now: Optional[int] = None) -> int:
    """从页面上的时间文本里解析发布时间；解析不了就回落到当前时间。"""
    if utime:
        try:
            return int(utime)
        except (TypeError, ValueError):
            pass

    reference = int(now if now is not None else datetime.now(timezone.utc).timestamp())
    for raw in candidates:
        text = str(raw or "").strip()
        if not text:
            continue
        matched = ABSOLUTE_TIME_PATTERNS[0].search(text)
        if matched:
            stamp = _to_timestamp(
                int(matched.group(1)),
                int(matched.group(2)),
                int(matched.group(3)),
                int(matched.group(4) or 0),
                int(matched.group(5) or 0),
            )
            if stamp:
                return stamp
        matched = ABSOLUTE_TIME_PATTERNS[1].search(text)
        if matched:
            stamp = _to_timestamp(
                int(matched.group(1)),
                int(matched.group(2)),
                int(matched.group(3)),
                int(matched.group(4) or 0),
                int(matched.group(5) or 0),
            )
            if stamp:
                return stamp
        matched = ABSOLUTE_TIME_PATTERNS[2].search(text)
        if matched:
            month = MONTH_NAMES.get(matched.group(1).lower())
            if month:
                stamp = _to_timestamp(
                    int(matched.group(3)), month, int(matched.group(2))
                )
                if stamp:
                    return stamp
        matched = ABSOLUTE_TIME_PATTERNS[3].search(text)
        if matched:
            month = MONTH_NAMES.get(matched.group(2).lower())
            if month:
                stamp = _to_timestamp(
                    int(matched.group(3)), month, int(matched.group(1))
                )
                if stamp:
                    return stamp
        matched = MONTH_DAY_PATTERNS[0].search(text)
        if matched:
            stamp = _to_timestamp(
                reference_year(reference), int(matched.group(1)), int(matched.group(2))
            )
            if stamp and stamp > reference + 86400:
                stamp = _to_timestamp(
                    reference_year(reference) - 1,
                    int(matched.group(1)),
                    int(matched.group(2)),
                )
            if stamp:
                return stamp
        matched = MONTH_DAY_PATTERNS[1].search(text)
        if matched:
            month = MONTH_NAMES.get(matched.group(1).lower())
            if month:
                stamp = _to_timestamp(
                    reference_year(reference), month, int(matched.group(2))
                )
                if stamp and stamp > reference + 86400:
                    stamp = _to_timestamp(
                        reference_year(reference) - 1, month, int(matched.group(2))
                    )
                if stamp:
                    return stamp
        for pattern, seconds in RELATIVE_TIME_PATTERNS:
            matched = pattern.search(text)
            if matched:
                return reference - int(matched.group(1)) * seconds
        if "刚刚" in text or "just now" in text.lower() or "moments ago" in text.lower():
            return reference
        if "昨天" in text or "yesterday" in text.lower():
            return reference - 86400
    return reference


def reference_year(reference: int) -> int:
    """参考时间点的年份。"""
    return datetime.fromtimestamp(reference, tz=timezone.utc).year


def collect_medias(raw: Dict) -> Tuple[List[tuple], str]:
    """整理一条作品的媒体，返回 ``([(地址, 类型)], 封面地址)``。"""
    result: List[tuple] = []
    cover = ""
    for image in raw.get("images") or []:
        src = str((image or {}).get("src") or "")
        if not src.startswith("http") or src in {url for url, _ in result}:
            continue
        result.append((src, "image"))
        if not cover:
            cover = src
    for video in raw.get("videos") or []:
        src = str((video or {}).get("src") or "")
        if not src.startswith("http"):
            continue
        if src in {url for url, _ in result}:
            continue
        result.append((src, "video"))
        if not cover:
            cover = str((video or {}).get("poster") or "")
    return result[:MAX_MEDIA_PER_POST], cover


def post_type_of(medias: List[tuple]) -> str:
    kinds = {kind for _url, kind in medias}
    if "video" in kinds:
        return "video"
    if "image" in kinds:
        return "image"
    return "text"


def _fill_liked_from_action_bar(
    counts: Dict[str, int], stat_texts: List[str]
) -> Dict[str, int]:
    """补齐点赞总数。

    页面上的点赞总数没有 aria-label，只能从动作栏数字读取；评论与分享的
    aria-label 稳定，先拿它们确认动作栏顺序，避免把别的数字当成点赞。
    """
    if len(stat_texts) < 3:
        return counts
    values = [parse_count(item) for item in stat_texts[:3]]
    if counts["comment"] != values[1] and counts["share"] != values[2]:
        return counts
    if not counts["liked"]:
        counts = {**counts, "liked": values[0]}
    return counts


def normalize_post(raw: Dict) -> Dict:
    """把页面取到的原始结构归一成采集器内部使用的普通字典。"""
    text = str(raw.get("text") or "").strip()
    author = str(raw.get("author") or "").strip()
    medias, cover = collect_medias(raw)
    counts = parse_counts(raw.get("labels") or [], raw.get("lines") or [])
    counts = _fill_liked_from_action_bar(counts, raw.get("statTexts") or [])
    created_at = parse_created_at(
        [
            str(raw.get("time_label") or ""),
            str(raw.get("time_title") or ""),
            str(raw.get("time_text") or ""),
        ],
        utime=str(raw.get("utime") or ""),
    )
    return {
        "id": str(raw.get("id") or raw.get("domId") or ""),
        "url": str(raw.get("url") or ""),
        "text": text[:MAX_BODY_LENGTH],
        "author": author,
        "author_url": str(raw.get("author_url") or raw.get("authorUrl") or ""),
        "created_at": created_at,
        "liked": counts["liked"],
        "comment_count": counts["comment"],
        "share_count": counts["share"],
        "post_type": post_type_of(medias),
        "cover_url": cover,
        "medias": medias,
        "labels": list(raw.get("labels") or []),
    }


def normalize_comment(raw: Dict) -> Dict:
    """把页面取到的评论归一成普通字典。"""
    return {
        "id": str(raw.get("id") or ""),
        "parent_id": str(raw.get("parent_id") or "0"),
        "text": str(raw.get("text") or "").strip()[:MAX_BODY_LENGTH],
        "author": str(raw.get("author") or "").strip(),
        "author_id": str(raw.get("author_id") or ""),
        "likes": parse_count(raw.get("likes")),
        "created_at": parse_created_at(
            [str(raw.get("time_text") or ""), str(raw.get("time_label") or "")],
            utime=str(raw.get("created_at") or ""),
        ),
    }
