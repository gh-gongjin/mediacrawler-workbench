# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""知识卡生成：作品文案 → 钩子 / 观点 / 金句 / 结构 / 受众。

抽取优先走「模型设置」里的 OpenAI 兼容通道，未配置或调用失败时降级为规则
抽取（``origin=rule``），卡片照常生成。视频口播段只在本地已有视频文件时
补转写，失败仅标注「仅平台文案」，不把作品卡成中间态。

指纹 = ``content_id + 文案 hash``；指纹相同不重跑，转写重跑只覆盖同一条卡。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from . import knowledge_store, model_settings

CARD_VERSION = 1
_TAG_RE = re.compile(r"[#＃][^\s#＃，。！？、；：]{1,30}")
_SENT_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_QUOTE_RE = re.compile(r"[「『“\"'][^」』”\"']{2,40}[」』”\"']")
_NUMBER_HINT = re.compile(r"\d+\s*(个|种|条|步|招|天|年|岁|万|亿|%|％)")
_QUESTION_HINT = re.compile(r"为什么|怎么|如何|凭什么|是不是|要不要|吗[？?]?$")
_CONTRAST_HINT = re.compile(r"但是|可是|然而|却|反而|其实|真相|误区|别再")
_STORY_HINT = re.compile(r"我|去年|昨天|前年|曾经|那天|当时")
_AUDIENCE_HINTS = {
    "职场": ("职场", "老板", "同事", "面试", "裁员", "打工", "上班", "晋升", "35 岁", "35岁"),
    "创业": ("创业", "开店", "生意", "副业", "搞钱", "变现", "客户"),
    "宝妈": ("宝妈", "孩子", "育儿", "带娃", "妈妈"),
    "学生": ("学生", "高考", "考研", "大学", "应届"),
    "情感": ("恋爱", "婚姻", "伴侣", "分手", "亲密关系", "内耗"),
    "理财": ("存钱", "理财", "基金", "投资", "消费", "钱"),
}


def _now() -> str:
    return knowledge_store.now_iso()


def _strip_tags(text: str) -> str:
    return _TAG_RE.sub(" ", str(text or "")).strip()


def _sentences(text: str) -> List[str]:
    return [
        item.strip()
        for item in _SENT_RE.findall(str(text or ""))
        if item and item.strip()
    ]


def _hashtags(text: str) -> List[str]:
    tags: List[str] = []
    for match in _TAG_RE.findall(str(text or "")):
        tag = match.lstrip("#＃").strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tags[:12]


def hook_type_of(text: str) -> str:
    value = str(text or "")
    if _QUESTION_HINT.search(value):
        return "question"
    if _NUMBER_HINT.search(value):
        return "number"
    if _CONTRAST_HINT.search(value):
        return "contrast"
    if _STORY_HINT.search(value):
        return "story"
    return "statement"


def audience_of(text: str) -> Optional[str]:
    value = str(text or "")
    for label, hints in _AUDIENCE_HINTS.items():
        if any(hint in value for hint in hints):
            return label
    return None


def fingerprint_of(work: Dict[str, Any]) -> str:
    body = f"{work.get('content_id') or ''}\n{work.get('desc') or work.get('title') or ''}"
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:20]


def rate_of(work: Dict[str, Any]) -> float:
    """深度互动占比 =（收藏 + 评论×1.5 + 分享×1.5）/ 全部互动 ×100。

    平台数据里没有播放量，无法算「互动/曝光」；改用有界的深度互动占比：
    取值 0-100，收藏/评论/分享越重越高，既不编造曝光，也能横向比较。
    """
    likes = float(work.get("likes") or 0)
    collects = float(work.get("collects") or 0)
    comments = float(work.get("comments") or 0)
    shares = float(work.get("shares") or 0)
    total = likes + collects + comments + shares
    if total <= 0:
        return 0.0
    deep = collects + comments * 1.5 + shares * 1.5
    # 评论/分享的权重让分子可能超过分母（点赞极少的作品），仍按 100% 封顶
    return round(min(100.0, deep / total * 100), 2)


def has_interactions(work: Dict[str, Any]) -> bool:
    return (
        float(work.get("likes") or 0)
        + float(work.get("collects") or 0)
        + float(work.get("comments") or 0)
        + float(work.get("shares") or 0)
    ) > 0


def median_rate(works: List[Dict[str, Any]]) -> float:
    values = sorted(rate_of(work) for work in works if has_interactions(work))
    if not values:
        return 0.0
    middle = len(values) // 2
    if len(values) % 2:
        return round(values[middle], 2)
    return round((values[middle - 1] + values[middle]) / 2, 2)


def _structure_of(text: str) -> List[Dict[str, Any]]:
    paragraphs = [
        " ".join(line.split())
        for line in str(text or "").split("\n")
        if line.strip()
    ]
    steps: List[Dict[str, Any]] = []
    for index, paragraph in enumerate(paragraphs[:8], start=1):
        steps.append({"step": index, "text": paragraph[:80]})
    return steps


def build_rule_card(
    work: Dict[str, Any],
    median: float = 0.0,
) -> Dict[str, Any]:
    desc = str(work.get("desc") or "").strip()
    title = str(work.get("title") or "").strip()
    plain = _strip_tags(desc or title)
    sentences = _sentences(plain)
    hook = (sentences[0] if sentences else title)[:60]
    points: List[str] = []
    for sentence in sentences[1:]:
        candidate = sentence.strip("。！？!?；; ")
        if 8 <= len(candidate) <= 90 and candidate not in points:
            points.append(candidate)
        if len(points) >= 5:
            break
    quotes: List[str] = []
    for match in _QUOTE_RE.findall(plain):
        value = match.strip("「」『』“”\"'")
        if value and value not in quotes:
            quotes.append(value)
    if len(quotes) < 3:
        for sentence in sentences:
            candidate = sentence.strip("。！？!?；; ")
            if 6 <= len(candidate) <= 30 and candidate not in quotes:
                quotes.append(candidate)
            if len(quotes) >= 3:
                break
    current = rate_of(work)
    compare = {
        "median": median,
        "current": current,
        "multiple": round(current / median, 1) if median > 0 else 0.0,
    }
    return {
        "content_id": str(work.get("content_id") or ""),
        "hook_type": hook_type_of(hook),
        "hook": hook,
        "primary": points[0] if points else "",
        "tags": list(work.get("tags") or [])[:12] or _hashtags(desc),
        "points": points,
        "quotes": quotes[:5],
        "struct": _structure_of(desc or plain),
        "audience": audience_of(f"{title} {plain}"),
        "series": work.get("series") or "",
        "compare": compare,
        "text": {
            "platform": desc,
            "transcript": "",
            "segments": [],
            "status": "skipped",
        },
        "origin": "rule",
        "version": CARD_VERSION,
        "fingerprint": fingerprint_of(work),
        "generated_at": _now(),
    }


def _extract_json(text: str) -> Dict[str, Any]:
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型返回的不是 JSON")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型返回的不是对象")
    return data


def _llm_messages(work: Dict[str, Any]) -> List[Dict[str, str]]:
    title = str(work.get("title") or "").strip()
    body = str(work.get("desc") or "").strip()[:3000]
    return [
        {
            "role": "system",
            "content": (
                "你是内容选题分析助手。只输出一个 JSON 对象，不要解释。"
                "所有引用的观点与金句必须来自给定文案，不许编造。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"标题：{title}\n平台文案：\n{body or title}\n\n"
                "输出字段：\n"
                '{"hook": "开场钩子（≤40字）", "hook_type": "question|number|contrast|story|statement",'
                ' "points": ["核心观点，最多5条"], "quotes": ["可复用金句，最多5条"],'
                ' "tags": ["标签，最多8个"], "audience": "目标受众或空字符串",'
                ' "series": "所属系列或空字符串",'
                ' "structure": [{"step": 1, "text": "这一段做了什么"}]}'
            ),
        },
    ]


async def enrich_with_llm(
    work: Dict[str, Any],
    card: Dict[str, Any],
    config: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Use the configured model to refine one card; callers handle failures."""
    if config is None:
        config = model_settings.resolve_settings()
    reply = await model_settings.chat(config, _llm_messages(work), temperature=0.2)
    data = _extract_json(reply)
    hook = str(data.get("hook") or "").strip()[:80]
    if hook:
        card["hook"] = hook
        card["hook_type"] = hook_type_of(hook)
    points = [str(item).strip() for item in data.get("points") or [] if str(item).strip()]
    if points:
        card["points"] = points[:5]
        card["primary"] = points[0]
    quotes = [str(item).strip() for item in data.get("quotes") or [] if str(item).strip()]
    if quotes:
        card["quotes"] = quotes[:5]
    tags = [str(item).strip().lstrip("#＃") for item in data.get("tags") or [] if str(item).strip()]
    if tags:
        card["tags"] = tags[:12]
    audience = str(data.get("audience") or "").strip()
    if audience:
        card["audience"] = audience
    series = str(data.get("series") or "").strip()
    if series:
        card["series"] = series
    structure = []
    for index, step in enumerate(data.get("structure") or [], start=1):
        if isinstance(step, dict) and str(step.get("text") or "").strip():
            structure.append(
                {"step": int(step.get("step") or index), "text": str(step["text"])[:80]}
            )
    if structure:
        card["struct"] = structure[:8]
    card["origin"] = "llm"
    card["generated_at"] = _now()
    return card


def local_video_ref(platform: str, content_id: str) -> str:
    """Data-dir relative video path when the work has already been downloaded."""
    try:
        from ..routers.data import _local_media_index

        entry = _local_media_index().get((platform, content_id)) or {}
    except Exception:  # noqa: BLE001 - missing media index must not break carding
        return ""
    return str(((entry.get("video") or {}).get("path")) or "")


async def attach_transcript(
    platform: str,
    work: Dict[str, Any],
    card: Dict[str, Any],
) -> Dict[str, Any]:
    """Extract speech for works with a local video; never blocks the card itself."""
    ref = local_video_ref(platform, str(work.get("content_id") or ""))
    text = card.setdefault("text", {})
    if not ref:
        text["status"] = "skipped"
        return card
    text["status"] = "pending"
    try:
        from .subtitle import subtitle_manager

        language, cues, duration = await subtitle_manager.transcribe_cues(ref)
        segments = [
            {"start": round(float(start), 2), "end": round(float(end), 2), "text": str(body)}
            for start, end, body in cues
            if str(body or "").strip()
        ]
        text["transcript"] = "\n".join(segment["text"] for segment in segments)
        text["segments"] = segments
        text["status"] = "done"
        text["language"] = language
        text["duration"] = round(float(duration or 0), 2)
        text.pop("error", None)
    except Exception as exc:  # noqa: BLE001 - 转写失败只影响口播段
        text["status"] = "failed"
        text["error"] = str(exc)[:160]
    card["generated_at"] = _now()
    return card


def card_needs_build(
    card: Optional[Dict[str, Any]], work: Dict[str, Any]
) -> bool:
    if not isinstance(card, dict):
        return True
    return str(card.get("fingerprint") or "") != fingerprint_of(work)


async def build_card(
    platform: str,
    creator_id: str,
    work: Dict[str, Any],
    median: float,
    *,
    use_llm: bool,
    transcribe: bool,
) -> Tuple[Dict[str, Any], str]:
    """Build (rule → optional LLM → optional transcript) and persist one card."""
    card = build_rule_card(work, median)
    status = "rule"
    if use_llm:
        try:
            card = await enrich_with_llm(work, card)
            status = "llm"
        except Exception:  # noqa: BLE001 - 未配置/调用失败一律降级规则
            status = "rule"
    if transcribe:
        card = await attach_transcript(platform, work, card)
    stored = knowledge_store.upsert_card(platform, creator_id, card)
    return stored, status
