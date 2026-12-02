# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""文字稿 AI 校对：只改明显错别字与标点，不改写内容。

识别模型留下的同音字（「紧古灯」这类）靠规则修不了，交给用户配置的模型服务；
提示词把「校对」和「改写」划清，分段送检、逐段校验，某段模型输出与原文差异
过大时保留该段原文并在结果里报 ``skipped``，绝不悄悄换掉整篇。
"""

from __future__ import annotations

import difflib
import json
import re
from typing import Any, Dict, List

from . import model_settings

# 单次送检字符数：够一段歌词/一小节口播，又不会让模型漏改后半段
CHUNK_CHARS = 1600
MAX_INPUT_CHARS = 120_000
MIN_RATIO = 0.8
MAX_RATIO = 1.25
MIN_SIMILARITY = 0.6
POLISH_TEMPERATURE = 0.1
# 差异清单：每条改动带前后各 12 字上下文，长稿最多回 60 条，避免把整篇塞给前端
DIFF_CONTEXT = 12
MAX_DIFFS = 60
MAX_DIFF_TEXT = 60
# 疑似歌词的行尾句末标点（歌词识别经常整行无标点，口播基本句句有）
_SENTENCE_END_AT_LINE_END = re.compile(r"[。！？!?…]$")
LYRICS_MIN_LINES = 4
LYRICS_MAX_AVG_CHARS = 40
LYRICS_UNPUNCTUATED_RATIO = 0.6
LYRICS_REPEATED_RATIO = 0.25

SYSTEM_PROMPT = (
    "你是中文视频文字稿的校对员。任务只有「校对」，不是改写：\n"
    "1. 改正明显的同音字、错别字，只改上下文能确定的；\n"
    "2. 统一标点，删除多余空格、重复标点与无意义的语气填充；\n"
    "3. 保持原有段落和换行，不合并不拆分段落；\n"
    "4. 不改写措辞、不润色、不扩写、不删减，歌词保留原有顺序与用词；\n"
    "5. 数字、英文、人名地名不确定时保留原样。\n"
    '只输出 JSON，形如 {"text": "校对后的全文"}。'
)


class PolishError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def _hard_split(text: str, limit: int) -> List[str]:
    pieces: List[str] = []
    for line in text.splitlines():
        while len(line) > limit:
            pieces.append(line[:limit])
            line = line[limit:]
        if line.strip():
            pieces.append(line)
    return pieces


def split_chunks(text: str, limit: int = CHUNK_CHARS) -> List[str]:
    """按空行段落拼块，块不跨段；超长段再按行/字数切开。"""
    paragraphs = [
        part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()
    ]
    chunks: List[str] = []
    current: List[str] = []
    size = 0
    for paragraph in paragraphs:
        if len(paragraph) > limit:
            if current:
                chunks.append("\n\n".join(current))
                current = []
                size = 0
            chunks.extend(_hard_split(paragraph, limit))
            continue
        if current and size + len(paragraph) + 2 > limit:
            chunks.append("\n\n".join(current))
            current = []
            size = 0
        current.append(paragraph)
        size += len(paragraph) + 2
    if current:
        chunks.append("\n\n".join(current))
    return chunks or [text.strip()]


def _parse_reply(reply: str) -> str:
    try:
        payload = json.loads(reply)
    except ValueError:
        match = re.search(r"\{.*\}", reply, re.S)
        if not match:
            return ""
        try:
            payload = json.loads(match.group(0))
        except ValueError:
            return ""
    if isinstance(payload, dict):
        for key in ("text", "content", "result"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def acceptable(original: str, polished: str) -> bool:
    """挡住把原文改写成别的内容（长度与相似度双闸）。"""
    original_chars = len(re.sub(r"\s+", "", original))
    polished_chars = len(re.sub(r"\s+", "", polished))
    if not polished_chars or not original_chars:
        return False
    ratio = polished_chars / original_chars
    if ratio < MIN_RATIO or ratio > MAX_RATIO:
        return False
    return difflib.SequenceMatcher(None, original, polished).ratio() >= MIN_SIMILARITY


def count_changes(original: str, polished: str) -> int:
    matcher = difflib.SequenceMatcher(None, original, polished)
    return sum(
        1 for tag, _i1, _i2, _j1, _j2 in matcher.get_opcodes() if tag != "equal"
    )


def _clip(text: str) -> str:
    if len(text) <= MAX_DIFF_TEXT:
        return text
    return text[: MAX_DIFF_TEXT - 1] + "…"


def build_diffs(original: str, polished: str) -> List[Dict[str, str]]:
    """逐处列出「原文 → 校对后」，带少量上下文供用户在窄面板里核对。"""
    matcher = difflib.SequenceMatcher(None, original, polished)
    diffs: List[Dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if len(diffs) >= MAX_DIFFS:
            break
        diffs.append(
            {
                "before": _clip(original[i1:i2]),
                "after": _clip(polished[j1:j2]),
                "prefix": original[max(0, i1 - DIFF_CONTEXT) : i1],
                "suffix": original[i2 : i2 + DIFF_CONTEXT],
            }
        )
    return diffs


def looks_like_lyrics(text: str) -> bool:
    """粗判「这段像歌词」，只用来决定要不要多给一条风险提示，不拦截校对。

    歌词稿的特征是短行、少句末标点、副歌重复；口播稿句子长且句句带标点。
    判错最多多显示一行提示，所以宁可保守，也不把口播误判成歌词。
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < LYRICS_MIN_LINES:
        return False
    if sum(len(line) for line in lines) / len(lines) > LYRICS_MAX_AVG_CHARS:
        return False
    unpunctuated = sum(
        1
        for line in lines
        if not _SENTENCE_END_AT_LINE_END.search(line)
    )
    repeated = 1 - len(set(lines)) / len(lines)
    return (
        unpunctuated / len(lines) >= LYRICS_UNPUNCTUATED_RATIO
        or repeated >= LYRICS_REPEATED_RATIO
    )


async def polish_text(content: str, title: str = "") -> Dict[str, Any]:
    base = (content or "").strip()
    if not base:
        raise PolishError("没有可校对的文字", status_code=400)
    if len(base) > MAX_INPUT_CHARS:
        raise PolishError("文字过长，请先分段校对", status_code=400)
    try:
        config = model_settings.resolve_settings()
    except model_settings.ModelSettingsError as exc:
        raise PolishError(exc.message, exc.detail, exc.status_code) from exc

    heading = f"标题：{title}\n\n" if title.strip() else ""
    chunks = split_chunks(base)
    polished_parts: List[str] = []
    skipped = 0
    for chunk in chunks:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"{heading}请校对下面这段文字，原样保留换行：\n\n{chunk}",
            },
        ]
        try:
            reply = await model_settings.chat(
                config,
                messages,
                temperature=POLISH_TEMPERATURE,
                json_mode=True,
            )
        except model_settings.ModelSettingsError as exc:
            raise PolishError(exc.message, exc.detail, exc.status_code) from exc
        candidate = _parse_reply(reply)
        if candidate and acceptable(chunk, candidate):
            polished_parts.append(candidate)
        else:
            skipped += 1
            polished_parts.append(chunk)

    polished = "\n\n".join(polished_parts).strip()
    return {
        "content": polished + "\n",
        "original": base + "\n",
        "changed": count_changes(base, polished),
        "diffs": build_diffs(base, polished),
        "lyrics": looks_like_lyrics(base),
        "skipped": skipped,
        "provider": config["provider"],
        "model": config["model"],
    }