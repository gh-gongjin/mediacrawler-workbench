# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""知识库分析：头部统计 + 选题雷达 / 爆款归因 / 发布时段 / 系列 / 提案。

口径（docs/15_知识库方案.md §7）：

- 分母永远是该博主知识库的全部作品；页面筛选只影响浏览。
- 爆款 = 互动率 ≥ 账号中位数 ×2；互动率见 :func:`knowledge_card.rate_of`。
- 平台侧趋势数据没有接入，雷达里的「缺口」如实返回 ``available=false``，
  不用平台增速给用户编数字。
- 样本 <10 条时 ``insufficient=true``，前端据此置灰依赖统计的视图。
- 结果按 ``works_fingerprint`` 缓存，同步新增作品后自动重算。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from . import knowledge_card, knowledge_store

SAMPLE_THRESHOLD = 10
HOT_MULTIPLE = 2.0
MIN_SERIES_WORKS = 3
MAX_IDEAS = 5
MAX_KEYWORD_SERIES = 5
ANALYSIS_VERSION = 2

_HOOK_LABELS = {
    "question": ("hookQuestion", "提问式"),
    "number": ("hookNumber", "数字式"),
    "contrast": ("hookContrast", "反差式"),
    "story": ("hookStory", "故事式"),
    "statement": ("hookStatement", "断言式"),
}
_KIND_LABELS = {
    "video": ("kindVideo", "视频"),
    "image": ("kindImage", "图文"),
    "answer": ("kindAnswer", "回答"),
    "article": ("kindArticle", "文章"),
}


def published_seconds(value: Any) -> int:
    """作品时间戳统一成秒。抖音接口给的是毫秒，旧归档里可能是秒。"""
    if isinstance(value, bool):
        return 0
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    if number <= 0:
        return 0
    return number // 1000 if number > 1_000_000_000_000 else number


def _hook_label(hook_type: str) -> Dict[str, str]:
    key, label = _HOOK_LABELS.get(hook_type, ("hookOther", "未分类"))
    return {"key": key, "label": label}


def _kind_label(kind: str) -> Dict[str, str]:
    key, label = _KIND_LABELS.get(kind, ("kindOther", "其它"))
    return {"key": key, "label": label}


def _published_hour(work: Dict[str, Any]) -> Optional[int]:
    stamp = published_seconds(work.get("published_at"))
    if stamp <= 0:
        return None
    return datetime.fromtimestamp(stamp).hour


def _fmt_duration(seconds: float) -> str:
    total = int(max(seconds, 0))
    if total <= 0:
        return ""
    minutes, secs = divmod(total, 60)
    return f"{minutes}:{secs:02d}" if minutes < 60 else f"{minutes // 60}:{minutes % 60:02d}:{secs:02d}"


def _duration_bucket(work: Dict[str, Any]) -> Optional[str]:
    if str(work.get("kind") or "") != "video":
        return "非视频"
    try:
        seconds = int(work.get("duration") or 0)
    except (TypeError, ValueError):
        seconds = 0
    if seconds <= 0:
        return None
    if seconds < 60:
        return "1 分钟内"
    if seconds < 180:
        return "1-3 分钟"
    if seconds < 300:
        return "3-5 分钟"
    if seconds < 600:
        return "5-10 分钟"
    if seconds < 1200:
        return "10-20 分钟"
    return "20 分钟以上"


def _mean(values: List[float]) -> float:
    return round(sum(values) / len(values), 2) if values else 0.0


def _works_with_metrics(works: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], float]:
    """Attach rate / vs from the current metrics; returns (rows, median)."""
    rows = [dict(work) for work in works]
    median = knowledge_card.median_rate(rows)
    for row in rows:
        current = knowledge_card.rate_of(row)
        row["rate"] = current
        row["vs"] = round(current / median, 2) if median > 0 else 0.0
    return rows, median


def _stats(rows: List[Dict[str, Any]], median: float) -> Dict[str, Any]:
    counts = {"video": 0, "image": 0, "answer": 0, "article": 0}
    for row in rows:
        kind = str(row.get("kind") or "")
        if kind in counts:
            counts[kind] += 1
    rated = [row["rate"] for row in rows if knowledge_card.has_interactions(row)]
    hits = sum(1 for row in rows if float(row.get("vs") or 0) >= HOT_MULTIPLE)
    return {
        "total": len(rows),
        "kinds": {key: value for key, value in counts.items()},
        "avg_rate": _mean(rated),
        "median_rate": median,
        "hit_count": hits,
        "hit_rate": round(hits / len(rows) * 100, 1) if rows else 0.0,
        "recent30": _recent30(rows),
        "avg_likes": int(_mean([float(row.get("likes") or 0) for row in rows])),
    }


def _recent30(rows: List[Dict[str, Any]]) -> int:
    since = datetime.now() - timedelta(days=30)
    return sum(
        1
        for row in rows
        if published_seconds(row.get("published_at")) > 0
        and datetime.fromtimestamp(published_seconds(row.get("published_at"))) >= since
    )


def _series_groups(
    rows: List[Dict[str, Any]],
    cards: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """合集系列 + 标签共现补出的自动系列，雷达与系列页签共用同一口径。"""
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        series = str(row.get("series") or "").strip()
        if series:
            grouped.setdefault(series, []).append(row)

    # 没有合集信息的作品，用卡里的标签共现补「自动识别的系列」
    keyword_groups: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        if str(row.get("series") or "").strip():
            continue
        card = cards.get(str(row.get("content_id") or "")) or {}
        for tag in (card.get("tags") or [])[:3]:
            name = str(tag or "").strip()
            if 2 <= len(name) <= 20:
                keyword_groups.setdefault(name, []).append(row)
    keyword_rows = [
        (name, items)
        for name, items in keyword_groups.items()
        if len(items) >= MIN_SERIES_WORKS and name not in grouped
    ]
    keyword_rows.sort(key=lambda item: len(item[1]), reverse=True)

    result = [
        {
            "name": name,
            "count": len(items),
            "avg_rate": _mean([item["rate"] for item in items]),
            "auto": False,
        }
        for name, items in grouped.items()
    ]
    for name, items in keyword_rows[:MAX_KEYWORD_SERIES]:
        result.append(
            {
                "name": name,
                "count": len(items),
                "avg_rate": _mean([item["rate"] for item in items]),
                "auto": True,
            }
        )
    return result


def _radar(
    rows: List[Dict[str, Any]],
    cards: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    series_rows = _series_groups(rows, cards)
    series_rows.sort(key=lambda item: (item["avg_rate"], item["count"]), reverse=True)
    solid = [item for item in series_rows if item["count"] >= MIN_SERIES_WORKS]
    overall = _mean(
        [row["rate"] for row in rows if knowledge_card.has_interactions(row)]
    )
    thin = [
        item
        for item in series_rows
        if item["count"] < MIN_SERIES_WORKS and item["avg_rate"] > overall > 0
    ]

    hook_counts: Dict[str, int] = {}
    for row in rows:
        card = cards.get(str(row.get("content_id") or "")) or {}
        hook_type = str(card.get("hook_type") or "")
        if hook_type:
            hook_counts[hook_type] = hook_counts.get(hook_type, 0) + 1
    total_hooked = sum(hook_counts.values()) or 1
    types = [
        {**_hook_label(hook_type), "count": count, "pct": round(count / total_hooked * 100)}
        for hook_type, count in sorted(hook_counts.items(), key=lambda item: item[1], reverse=True)
    ]

    videos = [row for row in rows if str(row.get("kind") or "") == "video"]
    durations = [int(row.get("duration") or 0) for row in videos if int(row.get("duration") or 0) > 0]
    avg_duration = _mean([float(value) for value in durations])
    profile = {
        "types": types,
        "freq": f"近 30 天 {_recent30(rows)} 条",
        "dur": f"平均时长 {_fmt_duration(avg_duration)}" if avg_duration else "以图文为主",
        "note": (
            f"互动最高的是《{solid[0]['name']}》（均值 {solid[0]['avg_rate']}%），可优先加更。"
            if solid
            else "系列作品不足 3 条，暂不单列。"
        ),
    }
    return {
        "sat": [
            {
                "name": item["name"],
                "count": item["count"],
                "avg_rate": item["avg_rate"],
                "auto": item["auto"],
            }
            for item in solid
        ],
        "go": [
            {
                "name": item["name"],
                "count": item["count"],
                "avg_rate": item["avg_rate"],
                "auto": item["auto"],
            }
            for item in thin
        ],
        "profile": profile,
        "gap": {
            "available": False,
            "reason": "本平台暂未接入趋势数据，缺口分析留待平台开放",
            "items": [],
        },
    }


def _attrib(
    rows: List[Dict[str, Any]],
    cards: Dict[str, Dict[str, Any]],
    median: float,
) -> Dict[str, Any]:
    hours = [0] * 24
    hour_rates: List[List[float]] = [[] for _ in range(24)]
    for row in rows:
        hour = _published_hour(row)
        if hour is None:
            continue
        hours[hour] += 1
        hour_rates[hour].append(row["rate"])

    overall = _mean(
        [row["rate"] for row in rows if knowledge_card.has_interactions(row)]
    )
    peak_start, peak_count = 0, -1
    for start in range(24):
        window = sum(hours[(start + offset) % 24] for offset in range(3))
        if window > peak_count:
            peak_start, peak_count = start, window
    peak_rates = [
        value
        for offset in range(3)
        for value in hour_rates[(peak_start + offset) % 24]
    ]
    peak_rate = _mean(peak_rates)
    peak = {
        "start": peak_start,
        "end": (peak_start + 3) % 24,
        "count": peak_count,
        "avg_rate": peak_rate,
        "lift": round((peak_rate / overall - 1) * 100) if overall > 0 else 0,
    }

    duration_groups: Dict[str, List[float]] = {}
    for row in rows:
        bucket = _duration_bucket(row)
        if not bucket:
            continue
        duration_groups.setdefault(bucket, []).append(float(row.get("vs") or 0))
    dur = [
        {"label": label, "multiple": _mean(values), "count": len(values)}
        for label, values in duration_groups.items()
    ]
    dur.sort(key=lambda item: item["multiple"], reverse=True)
    _mark_hot(dur, key="multiple")

    hook_groups: Dict[str, List[float]] = {}
    for row in rows:
        card = cards.get(str(row.get("content_id") or "")) or {}
        hook_type = str(card.get("hook_type") or "")
        if not hook_type:
            continue
        hook_groups.setdefault(hook_type, []).append(float(row.get("vs") or 0))
    hooks = [
        {**_hook_label(hook_type), "multiple": _mean(values), "count": len(values)}
        for hook_type, values in hook_groups.items()
    ]
    hooks.sort(key=lambda item: item["multiple"], reverse=True)
    _mark_hot(hooks, key="multiple")

    return {
        "hours": hours,
        "peak": peak,
        "overall_rate": overall,
        "median_rate": median,
        "dur": dur,
        "hooks": hooks,
    }


def _mark_hot(items: List[Dict[str, Any]], *, key: str) -> None:
    for index, item in enumerate(items):
        item["hot"] = index == 0 and len(items) > 1 and float(item[key]) > 0


def _series(
    rows: List[Dict[str, Any]],
    cards: Dict[str, Dict[str, Any]],
    extra: Dict[str, Any],
) -> List[Dict[str, Any]]:
    result = _series_groups(rows, cards)
    result.sort(key=lambda item: item["count"], reverse=True)
    for item in result:
        item["hint"] = _series_hint(item, rows)
    extra["singles"] = [
        {
            "content_id": row.get("content_id"),
            "title": _display_title(row),
            "vs": row.get("vs"),
            "rate": row.get("rate"),
        }
        for row in sorted(rows, key=lambda row: float(row.get("vs") or 0), reverse=True)
        if float(row.get("vs") or 0) >= 2.5 and not str(row.get("series") or "").strip()
    ][:3]
    return result


def _series_hint(item: Dict[str, Any], rows: List[Dict[str, Any]]) -> str:
    if item["auto"]:
        return "自动识别：同标签多次出现，可整理成合集"
    overall = _mean(
        [row["rate"] for row in rows if knowledge_card.has_interactions(row)]
    )
    if item["avg_rate"] > overall:
        return "互动高于账号均值，建议加更"
    if item["avg_rate"] < overall:
        return "互动低于账号均值，可换角度"
    return "互动与账号均值持平"


def _display_title(work: Dict[str, Any]) -> str:
    title = str(work.get("title") or "").strip()
    if title:
        return title[:80]
    desc = str(work.get("desc") or "").strip().replace("\n", " ")
    return desc[:80]


def _ideas(
    rows: List[Dict[str, Any]],
    cards: Dict[str, Dict[str, Any]],
    series_rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Rule-based proposals; every proposal cites at least one real work."""
    ideas: List[Dict[str, Any]] = []
    seen_series: set[str] = set()
    series_names = {item["name"]: item for item in series_rows}

    for row in sorted(rows, key=lambda item: float(item.get("vs") or 0), reverse=True):
        if len(ideas) >= MAX_IDEAS:
            break
        vs = float(row.get("vs") or 0)
        if vs < 1.5:
            break
        card = cards.get(str(row.get("content_id") or "")) or {}
        title = _display_title(row)
        series = str(row.get("series") or "").strip()
        ref = {"content_id": row.get("content_id"), "title": title, "vs": vs, "rate": row.get("rate")}
        if series and series not in seen_series:
            seen_series.add(series)
            info = series_names.get(series) or {"count": 0, "avg_rate": row["rate"]}
            ideas.append(
                {
                    "title": f"《{series}》第 {int(info['count']) + 1} 期：沿用「{card.get('hook') or title}」的开场",
                    "why": (
                        f"该系列已有 {info['count']} 期，平均互动 {info['avg_rate']}%；"
                        f"这条单条 {row['rate']}%，是账号中位数的 {vs:g} 倍"
                    ),
                    "kind": "series",
                    "score": int(min(99, round(55 + vs * 12))),
                    "refs": [ref],
                }
            )
            continue
        ideas.append(
            {
                "title": f"把《{title}》做成系列开篇",
                "why": (
                    f"这条互动率 {row['rate']}%，是账号中位数的 {vs:g} 倍，"
                    "但同主题只做过 1 次，最值得续做"
                ),
                "kind": "single",
                "score": int(min(99, round(50 + vs * 12))),
                "refs": [ref],
            }
        )
    return ideas


def summarize(platform: str, creator_id: str) -> Dict[str, Any]:
    """头部统计（分母=知识库全部作品），不做缓存、不写文件。"""
    works = list(knowledge_store.load_works(platform, creator_id).values())
    rows, median = _works_with_metrics(works)
    return _stats(rows, median)


def build_analysis(platform: str, creator_id: str) -> Dict[str, Any]:
    works = list(knowledge_store.load_works(platform, creator_id).values())
    cards = knowledge_store.load_cards(platform, creator_id)
    rows, median = _works_with_metrics(works)
    rows.sort(key=lambda item: published_seconds(item.get("published_at")), reverse=True)

    extra: Dict[str, Any] = {}
    series_rows = _series(rows, cards, extra)
    payload = {
        "platform": platform,
        "creator_id": creator_id,
        "version": ANALYSIS_VERSION,
        "fingerprint": knowledge_store.works_fingerprint(platform, creator_id),
        "generated_at": knowledge_store.now_iso(),
        "sample": {
            "total": len(rows),
            "threshold": SAMPLE_THRESHOLD,
            "insufficient": len(rows) < SAMPLE_THRESHOLD,
        },
        "stats": _stats(rows, median),
        "radar": _radar(rows, cards),
        "attrib": _attrib(rows, cards, median),
        "series": series_rows,
        "singles": extra.get("singles") or [],
        "ideas": _ideas(rows, cards, series_rows),
        "notes": ["分析基于本博主知识库的全部作品，页面筛选不参与计算"],
    }
    knowledge_store.save_analysis(platform, creator_id, payload)
    return payload


def get_analysis(
    platform: str, creator_id: str, *, force: bool = False
) -> Dict[str, Any]:
    fingerprint = knowledge_store.works_fingerprint(platform, creator_id)
    if not force:
        cached = knowledge_store.load_analysis(platform, creator_id)
        if (
            isinstance(cached, dict)
            and cached.get("fingerprint") == fingerprint
            and cached.get("version") == ANALYSIS_VERSION
        ):
            return cached
    return build_analysis(platform, creator_id)
