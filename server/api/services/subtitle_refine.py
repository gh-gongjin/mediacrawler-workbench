# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Netflix 级三步字幕翻译精修、自动术语表与词级语义重切分（借鉴 VideoLingo 思路）。

- ``extract_glossary``：翻译前扫描全文，提取人名/专业词/品牌对照表（最多 30 条），注入每批译审。
- ``resegment_words_semantic`` / ``resegment_cues_semantic``：按句末标点、停顿间隔、软标点与
  中/英文舒适阅读宽度重切时间轴，消除「一句话跨两条字幕」与「超长字幕」。
- ``refine_batch_three_step``：直译初稿 → 术语对齐 + 语境反思 + 意译润色 → 平衡折行。
- ``smart_wrap_subtitle``：单条字幕按阅读宽度平衡折成 1~2 行，避免行首孤立标点。
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_TOKEN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]|[^\s\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")
_BREAK_CHARS = set("，、；：。！？,.;:!? ")
_SENTENCE_END = set("。！？…!?")
_SOFT_PUNCT = set("，、；：,;:")
_NO_LINE_START = set("，、；：。！？…,.!?;:)]}」』）】》\"'")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

GLOSSARY_EXTRACT_SYSTEM = (
    "你是资深影视字幕术语编辑。请从下面的{source}视频逐字稿中提取需要前后统一译法的专有名词"
    "（人名、品牌名、产品名、技术术语、地名），给出对应的{target}标准译名。\n"
    "严格要求：只输出一个 JSON 对象，键为原文词、值为{target}译名，最多 {max_terms} 项，不要任何解释。"
)

REFINE_ADAPT_SYSTEM = (
    "你是资深影视字幕译审（Netflix 字幕标准）。用户会给你逐条编号的「原文」与「直译初稿」。\n"
    "请执行「反思 → 润色」两步：\n"
    "1. 检查直译初稿中的生硬机翻、语序欧化、术语前后不一致；\n"
    "2. 改为自然、简洁、口语化的{target}字幕，适合屏幕快速阅读。\n"
    "{glossary_block}"
    "严格要求：只输出润色后的译文，保持与输入完全相同的编号行数（每行一条），不要解释。"
)


def _is_cjk_lang(lang: str) -> bool:
    code = (lang or "").strip().lower()
    return code.startswith(("zh", "ja", "ko"))


def _is_cjk_char(ch: str) -> bool:
    return bool(ch) and bool(_CJK_RE.match(ch))


def _visual_width(text: str) -> float:
    return sum(2.0 if _CJK_RE.match(ch) else 1.0 for ch in text)


def _join_tokens(tokens: List[str]) -> str:
    """拼接词级 token：中文之间无空格，拉丁词之间补单个空格，标点紧贴前词。"""
    out = ""
    for raw in tokens:
        tok = (raw or "").strip()
        if not tok:
            continue
        if not out:
            out = tok
        elif tok[0] in _NO_LINE_START:
            out += tok
        elif _is_cjk_char(out[-1]) or _is_cjk_char(tok[0]):
            out += tok
        else:
            out += " " + tok
    return out


def _ends_with_sentence_punct(tok: str) -> bool:
    s = (tok or "").strip().rstrip("”’」』）】》\"'")
    if not s:
        return False
    if s[-1] in _SENTENCE_END:
        return True
    # 英文句号：排除常见缩写与小数
    if s.endswith(".") and len(s) > 2 and s[:-1].lower() not in {"mr", "mrs", "ms", "dr", "st", "vs", "e.g", "i.e"}:
        if not s[:-1].isdigit():
            return True
    return False


def _ends_with_soft_punct(tok: str) -> bool:
    s = (tok or "").strip()
    return bool(s) and s[-1] in _SOFT_PUNCT


def parse_glossary_json(raw: str, *, max_terms: int = 30) -> Dict[str, str]:
    """容错解析 LLM 返回的术语表 JSON 对象。"""
    text = (raw or "").strip()
    if not text:
        return {}
    cleaned = _FENCE_RE.sub("", text).strip()
    if "{" in cleaned and "}" in cleaned:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        cleaned = cleaned[start : end + 1]
    try:
        data = json.loads(cleaned)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    glossary: Dict[str, str] = {}
    for k, v in data.items():
        key = str(k or "").strip()
        val = str(v or "").strip()
        if not key or not val or key == val:
            continue
        glossary[key] = val
        if len(glossary) >= max_terms:
            break
    return glossary


def format_glossary_block(glossary: Optional[Dict[str, str]]) -> str:
    if not glossary:
        return ""
    pairs = [f"- {k} → {v}" for k, v in list(glossary.items())[:30] if k and v]
    if not pairs:
        return ""
    return "术语表（务必前后统一使用以下译名）：\n" + "\n".join(pairs) + "\n"


def extract_glossary(
    ask_llm_raw: Callable[[Any, str, str], Optional[str]],
    config: Any,
    source_text: str,
    *,
    source_lang: str = "en",
    target_lang: str = "zh",
    max_terms: int = 30,
    max_chars: int = 6000,
) -> Dict[str, str]:
    """从全文逐字稿中提取术语对照表；失败时安全返回空字典。"""
    sample = (source_text or "").strip()[:max_chars]
    if not sample:
        return {}
    system = GLOSSARY_EXTRACT_SYSTEM.format(
        source=source_lang or "外语",
        target=target_lang or "中文",
        max_terms=max(1, int(max_terms or 30)),
    )
    try:
        raw = ask_llm_raw(config, system, sample)
        return parse_glossary_json(raw or "", max_terms=max_terms)
    except Exception:  # noqa: BLE001 - 术语提取失败绝不阻断翻译
        return {}


def resegment_words_semantic(
    words: List[Tuple[float, float, str]],
    *,
    lang: str = "en",
    max_cjk: int = 22,
    max_latin: int = 46,
    max_duration: float = 6.0,
    pause_gap: float = 0.8,
) -> List[Tuple[float, float, str]]:
    """按句末标点、停顿、软标点与阅读宽度将词级时间戳重切分为语义完整的字幕段。"""
    cleaned = [
        (float(s), float(e), str(t).strip())
        for s, e, t in (words or [])
        if str(t or "").strip()
    ]
    if not cleaned:
        return []

    is_cjk = _is_cjk_lang(lang) or any(_CJK_RE.search(t) for _s, _e, t in cleaned[:20])
    max_width = float(max_cjk * 2 if is_cjk else max_latin)
    soft_threshold = max_width * 0.65

    segments: List[Tuple[float, float, str]] = []
    buf_tokens: List[str] = []
    seg_start = cleaned[0][0]
    seg_end = cleaned[0][1]

    def _flush() -> None:
        nonlocal buf_tokens
        text = _join_tokens(buf_tokens).strip()
        if text:
            segments.append((seg_start, seg_end, text))
        buf_tokens = []

    for idx, (w_start, w_end, tok) in enumerate(cleaned):
        if not buf_tokens:
            seg_start = w_start
        buf_tokens.append(tok)
        seg_end = max(w_end, seg_start)

        cur_text = _join_tokens(buf_tokens)
        cur_width = _visual_width(cur_text)
        cur_dur = seg_end - seg_start
        next_gap = (cleaned[idx + 1][0] - w_end) if idx + 1 < len(cleaned) else 999.0

        should_cut = (
            _ends_with_sentence_punct(tok)
            or next_gap >= pause_gap
            or (_ends_with_soft_punct(tok) and cur_width >= soft_threshold)
            or cur_width >= max_width
            or cur_dur >= max_duration
        )
        if should_cut:
            _flush()

    if buf_tokens:
        _flush()
    return segments


def resegment_cues_semantic(
    cues: List[Tuple[float, float, str]],
    *,
    lang: str = "en",
    max_cjk: int = 22,
    max_latin: int = 46,
    max_duration: float = 6.0,
    pause_gap: float = 0.8,
) -> List[Tuple[float, float, str]]:
    """从 cue 级字幕插值词级时间戳后重新语义切分（合并跨条断句并按宽度重切）。"""
    words: List[Tuple[float, float, str]] = []
    for start, end, text in cues or []:
        tokens = _TOKEN_RE.findall(str(text or "").strip())
        if not tokens:
            continue
        s = float(start)
        e = max(float(end), s + 0.05)
        step = (e - s) / len(tokens)
        for i, tok in enumerate(tokens):
            words.append((s + i * step, s + (i + 1) * step, tok))
    if not words:
        return list(cues or [])
    return resegment_words_semantic(
        words,
        lang=lang,
        max_cjk=max_cjk,
        max_latin=max_latin,
        max_duration=max_duration,
        pause_gap=pause_gap,
    )


def smart_wrap_subtitle(
    text: str,
    lang: str = "zh",
    *,
    max_cjk: int = 20,
    max_latin: int = 42,
) -> str:
    """将单条字幕平衡折成 1~2 行，尽量在标点或空格处断开且避免行首标点。"""
    cleaned = " ".join((text or "").replace("\r", " ").replace("\n", " ").split()).strip()
    if not cleaned:
        return ""
    is_cjk = _is_cjk_lang(lang) or bool(_CJK_RE.search(cleaned))
    limit = float(max_cjk * 2 if is_cjk else max_latin)
    if _visual_width(cleaned) <= limit:
        return cleaned

    total = _visual_width(cleaned)
    ideal = total / 2.0
    best_idx = -1
    best_score = float("inf")
    cur = 0.0
    for idx, ch in enumerate(cleaned[:-1]):
        cur += 2.0 if _CJK_RE.match(ch) else 1.0
        next_ch = cleaned[idx + 1]
        if next_ch in _NO_LINE_START and ch != " ":
            continue
        is_break = ch in _BREAK_CHARS
        if not is_cjk and not is_break:
            continue
        penalty = 0.0 if is_break else 6.0
        score = abs(cur - ideal) + penalty
        if score < best_score:
            best_score = score
            best_idx = idx + 1

    if best_idx <= 0 or best_idx >= len(cleaned):
        return cleaned
    left = cleaned[:best_idx].rstrip()
    right = cleaned[best_idx:].lstrip()
    if not left or not right:
        return cleaned
    return f"{left}\n{right}"


def _format_ts(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_bilingual_srt(
    source_cues: List[Tuple[float, float, str]],
    target_cues: List[Tuple[float, float, str]],
    *,
    source_lang: str = "en",
    target_lang: str = "zh",
    smart_wrap: bool = True,
) -> str:
    """生成双语 SRT 字幕（上行译文、下行原文）。"""
    blocks: List[str] = []
    for idx, (src_cue, tgt_cue) in enumerate(zip(source_cues, target_cues), start=1):
        start, end, src_text = src_cue
        tgt_text = tgt_cue[2]
        if smart_wrap:
            tgt_text = smart_wrap_subtitle(tgt_text, target_lang)
            src_text = smart_wrap_subtitle(src_text, source_lang)
        blocks.append(f"{idx}\n{_format_ts(start)} --> {_format_ts(end)}\n{tgt_text}\n{src_text}")
    return "\n\n".join(blocks).strip() + ("\n" if blocks else "")


def refine_batch_three_step(
    ask_llm: Callable[[Any, str, List[str]], Optional[List[str]]],
    config: Any,
    source_lines: List[str],
    draft_lines: List[str],
    *,
    source_lang: str = "en",
    target_lang: str = "zh",
    glossary: Optional[Dict[str, str]] = None,
    smart_wrap: bool = True,
) -> List[str]:
    """对直译初稿执行「术语统一 + 反思 + 润色 + 智能断句」；失败时安全回退到折行后的初稿。"""
    if not draft_lines:
        return []
    target_name = target_lang or "中文"
    glossary_block = format_glossary_block(glossary)
    system_prompt = REFINE_ADAPT_SYSTEM.format(
        source=source_lang,
        target=target_name,
        glossary_block=glossary_block,
    )
    paired_inputs = [
        f"原文：{src} || 初稿：{draft}"
        for src, draft in zip(source_lines, draft_lines)
    ]
    refined: Optional[List[str]] = None
    try:
        candidate = ask_llm(config, system_prompt, paired_inputs)
        if candidate and len(candidate) == len(draft_lines):
            refined = candidate
    except Exception:  # noqa: BLE001 - 精修失败平滑回退到初稿
        refined = None

    chosen = refined if refined is not None else draft_lines
    if not smart_wrap:
        return chosen
    return [smart_wrap_subtitle(line, target_lang) for line in chosen]
