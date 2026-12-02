# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布标题美化：复用全局模型配置生成候选，模型不可用时退回本地模板。

标题只做改写，不补剧情：模型提示里明确禁止编造人物、冲突和数据。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List

from .. import model_settings

TITLE_LIMIT = 100
MAX_ITEMS = 5
DESC_CONTEXT_LIMIT = 800

_BOOK_RE = re.compile(r"《([^》]{1,30})》")
_EPISODE_RE = re.compile(r"第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[集期话回章节]")
# 没有「第」字的数字集数，如「01集」「12 话」；前向后不能紧贴其他数字/字母，避免误匹配年份编号
_EPISODE_NUM_RE = re.compile(r"(?<![0-9A-Za-z])([0-9]{1,3})\s*[集期话回章节]")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?｜|]")

_PLATFORM_HINTS = {
    "youtube": "YouTube 中文观众：优先好奇心与点击，前 10 个汉字放最强钩子。",
    "bilibili": "B站：兼顾搜索词与系列感，保留片名、集数，语气可以更有社区感。",
    "douyin": "抖音：口语化、短句、强情绪，但不要虚假悬念。",
}

SYSTEM_PROMPT = """你是中文视频平台的资深标题编辑。只依据用户给出的原标题和描述改写，不编造剧情、人物关系、数据或平台没有的事实。
输出必须是 JSON 对象，不要 Markdown，不要解释。结构：
{"items":[{"style":"风格名","title":"候选标题","reason":"一句话说明这句标题为什么更容易被点"}]}
每个标题：
- 保留原标题里的《片名》、第 N 集、角色名等专有信息；
- 20~35 个汉字最合适，绝对不能超过 100 字符；
- 前 10 个汉字内出现片名/集数或最强钩子；
- 风格至少覆盖：悬念型、信息型、系列型、口语型、搜索型；
- 不用「震惊」「必看」「全网首发」这类空词，不堆 emoji，不做标题党。"""


def _parse_json(text: str) -> Dict[str, Any]:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型返回的 JSON 不是对象")
    return data


def _clean_candidate(raw: Any, source: str) -> str:
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not text or text == source:
        return ""
    return text[:TITLE_LIMIT]


def _dedupe(items: List[Dict[str, str]], source: str) -> List[Dict[str, str]]:
    result: List[Dict[str, str]] = []
    seen = {source.casefold()}
    for item in items:
        title = _clean_candidate(item.get("title"), source)
        if not title or title.casefold() in seen:
            continue
        seen.add(title.casefold())
        result.append(
            {
                "title": title,
                "style": str(item.get("style") or "候选")[:12],
                "reason": str(item.get("reason") or "")[:90],
            }
        )
        if len(result) >= MAX_ITEMS:
            break
    return result


def _local_variants(title: str, description: str = "") -> List[Dict[str, str]]:
    """没有模型时的保守模板：只重排原标题已有信息，不新增剧情。"""
    source = re.sub(r"\s+", " ", title).strip()
    book = _BOOK_RE.search(source)
    episode = _EPISODE_RE.search(source) or _EPISODE_NUM_RE.search(source)
    book_name = book.group(1) if book else ""
    episode_text = episode.group(0).replace(" ", "") if episode else ""
    first_clause = next(
        (part.strip(" ，,") for part in _SENTENCE_SPLIT_RE.split(source) if part.strip(" ，,")),
        source,
    )
    genre = "仙侠电影" if "仙侠" in source else ""

    variants: List[Dict[str, str]] = []
    if book_name and episode_text:
        variants.append(
            {
                "style": "系列型",
                "title": f"《{book_name}》{episode_text}｜{genre or '完整一集'}",
                "reason": "片名和集数放在最前，适合连续剧观众追更。",
            }
        )
        variants.append(
            {
                "style": "搜索型",
                "title": " ".join(part for part in (book_name, episode_text, "完整版") if part),
                "reason": "关键词集中，方便站内搜索和系列合集匹配。",
            }
        )
        variants.append(
            {
                "style": "悬念型",
                "title": f"《{book_name}》{episode_text}｜这一集的关键，藏在哪里？",
                "reason": "用开放式问题留钩子，不提前泄露剧情。",
            }
        )
    elif book_name:
        variants.append(
            {
                "style": "系列型",
                "title": f"《{book_name}》｜{genre or '完整版'}",
                "reason": "片名前置，系列识别最快。",
            }
        )

    compact = first_clause[:45].strip(" ，,")
    if compact:
        variants.append(
            {
                "style": "信息型",
                "title": compact,
                "reason": "保留原标题最具体的一句，去掉后面的冗长解释。",
            }
        )
    if description:
        summary = re.sub(r"\s+", " ", description).strip()
        if summary:
            variants.append(
                {
                    "style": "口语型",
                    "title": summary[:38].strip(" ，,"),
                    "reason": "从描述里取最直接的一句，读起来更像人话。",
                }
            )
    return variants


async def suggest_titles(
    title: str,
    description: str = "",
    platform: str = "",
    *,
    limit: int = MAX_ITEMS,
) -> Dict[str, Any]:
    """返回候选标题；AI 不可用时使用本地模板，不让按钮直接报错。"""
    source = re.sub(r"\s+", " ", str(title or "")).strip()
    if not source:
        return {"items": [], "used_ai": False, "note": "标题为空"}
    platform_hint = _PLATFORM_HINTS.get(
        str(platform or "").strip().lower(), "通用中文视频平台：先钩子，再片名和集数。"
    )
    desc = re.sub(r"\s+", " ", str(description or "")).strip()[:DESC_CONTEXT_LIMIT]
    user_prompt = (
        f"原标题：{source}\n"
        f"平台：{platform or '通用'}\n"
        f"平台偏好：{platform_hint}\n"
        f"内容描述：{desc or '（未提供，只能依据标题改写）'}\n"
        f"请生成 {min(max(limit, 3), MAX_ITEMS)} 个候选标题。"
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    try:
        config = model_settings.resolve_settings()
        reply = await model_settings.chat(
            config, messages, temperature=0.7, json_mode=True, timeout=40
        )
        data = _parse_json(reply)
        raw_items = data.get("items") if isinstance(data.get("items"), list) else []
        items = _dedupe(
            [
                {
                    "title": item.get("title"),
                    "style": item.get("style"),
                    "reason": item.get("reason"),
                }
                for item in raw_items
                if isinstance(item, dict)
            ],
            source,
        )
        if len(items) >= 3:
            return {"items": items[:limit], "used_ai": True, "note": ""}
    except Exception as exc:  # noqa: BLE001 - 模型不可用不能让按钮变砖
        logging.getLogger(__name__).warning("标题美化走本地模板：%s", exc)

    local = _dedupe(_local_variants(source, desc), source)
    note = "模型未配置或暂时不可用，已用本地模板生成"
    return {"items": local[:limit], "used_ai": False, "note": note}
