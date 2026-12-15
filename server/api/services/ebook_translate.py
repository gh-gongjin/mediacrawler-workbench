# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""电子书翻译服务：复用本地 M2M100 离线模型与设置页大模型，支持划词与逐段双语对照。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import ebook_store, model_settings
from .subtitle import LANG_NAMES, SubtitleError, parse_llm_translation, subtitle_manager

_M2M_LOCK = threading.Lock()

_EBOOK_LLM_SYSTEM = (
    "你是专业的文学与出版级电子书翻译。用户会给你一个 JSON 对象，其中 lines 是按顺序"
    "排列的原文段落数组，请逐段从{source}翻译成{target}，要求信达雅、上下文连贯、保留人名与专有名词译法。"
    '只输出 JSON 对象：{{"lines": ["第一段译文", "第二段译文"]}}，数组长度与顺序必须与输入完全一致，'
    "不要合并或拆分段落，不要输出任何额外解释。"
)


class EbookTranslateError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def detect_text_language(text: str) -> str:
    sample = (text or "").strip()
    if not sample:
        return "en"
    if re.search(r"[\u3040-\u30ff]", sample):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", sample):
        return "ko"
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", sample))
    if cjk_count >= max(2, int(len(sample) * 0.15)):
        return "zh"
    return "en"


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_capabilities() -> Dict[str, Any]:
    m2m_ready = bool(subtitle_manager._translate_files_ready())
    llm_ready = False
    try:
        model_settings.resolve_settings()
        llm_ready = True
    except model_settings.ModelSettingsError:
        llm_ready = False

    default_engine = "llm" if llm_ready else ("m2m100" if m2m_ready else "none")
    return {
        "m2m100_ready": m2m_ready,
        "llm_ready": llm_ready,
        "default_engine": default_engine,
        "languages": [
            {"code": "zh", "label": "简体中文"},
            {"code": "en", "label": "English"},
            {"code": "ja", "label": "日本語"},
            {"code": "ko", "label": "한국어"},
        ],
    }


def _resolve_engine(requested: str) -> str:
    req = (requested or "auto").strip().lower()
    caps = get_capabilities()
    if req == "llm":
        if not caps["llm_ready"]:
            raise EbookTranslateError(
                "大模型翻译未配置，请先在「设置 → 模型设置」填写模型与密钥，或切换为离线 M2M100",
                status_code=409,
            )
        return "llm"
    if req == "m2m100":
        if not caps["m2m100_ready"]:
            raise EbookTranslateError(
                "离线 M2M100 翻译模型未下载，请先在设置/字幕页下载翻译模型，或切换为大模型翻译",
                status_code=409,
            )
        return "m2m100"
    if caps["default_engine"] == "none":
        raise EbookTranslateError(
            "当前既未配置大模型，也未下载离线 M2M100 翻译模型；请先任选其一配置后再翻译",
            status_code=409,
        )
    return str(caps["default_engine"])


def _translate_batch_m2m100(texts: List[str], source_lang: str, target_lang: str) -> List[str]:
    if not texts:
        return []
    with _M2M_LOCK:
        try:
            subtitle_manager._load_translator()
        except SubtitleError as exc:
            raise EbookTranslateError(exc.message, status_code=exc.status_code) from exc

        translator = subtitle_manager._translator
        sp = subtitle_manager._sp
        outputs: List[str] = []
        batch_size = 8
        for offset in range(0, len(texts), batch_size):
            chunk = texts[offset : offset + batch_size]
            tokens = [
                [f"__{source_lang}__"] + sp.encode(item, out_type=str)
                for item in chunk
            ]
            results = translator.translate_batch(
                tokens,
                target_prefix=[[f"__{target_lang}__"]] * len(tokens),
                beam_size=4,
                no_repeat_ngram_size=3,
            )
            for res in results:
                decoded = sp.decode(subtitle_manager._strip_lang_tokens(res.hypotheses[0])).strip()
                outputs.append(decoded)
        return outputs


async def _translate_batch_llm(
    texts: List[str],
    source_lang: str,
    target_lang: str,
    glossary: Optional[Dict[str, str]] = None,
) -> List[str]:
    if not texts:
        return []
    try:
        config = model_settings.resolve_settings()
    except model_settings.ModelSettingsError as exc:
        raise EbookTranslateError(
            "大模型翻译未配置，请先在「设置 → 模型设置」填写配置",
            status_code=409,
        ) from exc

    system = _EBOOK_LLM_SYSTEM.format(
        source=LANG_NAMES.get(source_lang, source_lang),
        target=LANG_NAMES.get(target_lang, target_lang),
    )
    if glossary:
        terms = "\n".join(f"- {k} => {v}" for k, v in list(glossary.items())[:80])
        system = f"{system}\n必须严格遵循以下专有名词/术语对照表（保持译法一致）：\n{terms}"
    outputs: List[str] = []
    batch_size = 12
    for offset in range(0, len(texts), batch_size):
        chunk = texts[offset : offset + batch_size]
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps({"lines": chunk}, ensure_ascii=False)},
        ]
        parsed: Optional[List[str]] = None
        last_err: Optional[str] = None
        for _attempt in range(2):
            try:
                reply = await model_settings.chat(config, messages, temperature=0.2)
                parsed = parse_llm_translation(reply, len(chunk))
                if parsed is not None:
                    break
                last_err = "大模型返回格式与段落数不匹配"
            except model_settings.ModelSettingsError as exc:
                last_err = exc.message
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
        if parsed is None:
            raise EbookTranslateError(
                f"大模型翻译失败：{last_err or '请检查模型配置或额度'}",
                status_code=502,
            )
        outputs.extend(parsed)
    return outputs


async def translate_texts(
    texts: List[str],
    *,
    source_lang: str = "auto",
    target_lang: str = "zh",
    engine: str = "auto",
    glossary: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    cleaned = [str(t or "").strip() for t in texts]
    if not cleaned:
        return {
            "translations": [],
            "engine_used": "none",
            "source_lang": source_lang,
            "target_lang": target_lang,
            "cached_hits": 0,
        }

    joined = " ".join(cleaned[:10])
    resolved_source = (
        detect_text_language(joined)
        if not source_lang or source_lang == "auto"
        else source_lang.strip().lower()
    )
    resolved_target = (target_lang or "zh").strip().lower()

    if resolved_source == resolved_target:
        return {
            "translations": cleaned,
            "engine_used": "passthrough",
            "source_lang": resolved_source,
            "target_lang": resolved_target,
            "cached_hits": len(cleaned),
        }

    engine_used = _resolve_engine(engine)
    clean_glossary = {
        str(k).strip(): str(v).strip()
        for k, v in (glossary or {}).items()
        if str(k).strip() and str(v).strip()
    }
    cache_engine = engine_used
    if clean_glossary:
        g_hash = hashlib.sha256(
            json.dumps(clean_glossary, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:12]
        cache_engine = f"{engine_used}:{g_hash}"

    non_empty_indices = [i for i, t in enumerate(cleaned) if t]
    hashes = [_hash_text(cleaned[i]) for i in non_empty_indices]
    cached_map = await asyncio.to_thread(
        ebook_store.get_cached_translations,
        hashes,
        resolved_source,
        resolved_target,
        cache_engine,
    )

    missing_positions: List[Tuple[int, str, str]] = []
    for idx, h in zip(non_empty_indices, hashes):
        if h not in cached_map:
            missing_positions.append((idx, h, cleaned[idx]))

    cached_hits = len(non_empty_indices) - len(missing_positions)
    if missing_positions:
        missing_texts = [t for _, _, t in missing_positions]
        if engine_used == "llm":
            if clean_glossary:
                translated_missing = await _translate_batch_llm(
                    missing_texts, resolved_source, resolved_target, glossary=clean_glossary
                )
            else:
                translated_missing = await _translate_batch_llm(
                    missing_texts, resolved_source, resolved_target
                )
        else:
            translated_missing = await asyncio.to_thread(
                _translate_batch_m2m100, missing_texts, resolved_source, resolved_target
            )
        new_pairs: List[Tuple[str, str]] = []
        for (_idx, h, _src), tr in zip(missing_positions, translated_missing):
            cached_map[h] = tr
            new_pairs.append((h, tr))
        await asyncio.to_thread(
            ebook_store.save_cached_translations,
            new_pairs,
            resolved_source,
            resolved_target,
            cache_engine,
        )

    final_translations: List[str] = []
    for t in cleaned:
        if not t:
            final_translations.append("")
        else:
            final_translations.append(cached_map.get(_hash_text(t), ""))

    return {
        "translations": final_translations,
        "engine_used": engine_used,
        "source_lang": resolved_source,
        "target_lang": resolved_target,
        "cached_hits": cached_hits,
    }
