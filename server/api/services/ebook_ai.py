# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""电子书 AI 导读总结与基于原著切片的 RAG 问答服务。"""

from __future__ import annotations

import asyncio
import math
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup

from . import ebook_bilingual_export, ebook_store, model_settings
from .ebook_translate import EbookTranslateError


def _tokenize_for_search(text: str) -> List[str]:
    lower = (text or "").lower()
    words = re.findall(r"[a-z0-9]{2,}", lower)
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", lower)
    cjk_tokens: List[str] = []
    for run in cjk_runs:
        if len(run) == 1:
            cjk_tokens.append(run)
        else:
            for i in range(len(run) - 1):
                cjk_tokens.append(run[i : i + 2])
            for ch in run:
                cjk_tokens.append(ch)
    return words + cjk_tokens


def _split_into_chunks(chapter_title: str, text: str, max_chars: int = 1100) -> List[Tuple[str, str]]:
    clean = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
    if not clean:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean) if p.strip()]
    if len(paragraphs) <= 1 and len(clean) > max_chars:
        paragraphs = [line.strip() for line in clean.splitlines() if line.strip()]

    chunks: List[Tuple[str, str]] = []
    buf: List[str] = []
    buf_len = 0
    for p in paragraphs:
        if len(p) > max_chars:
            if buf:
                chunks.append((chapter_title, "\n\n".join(buf)))
                buf = []
                buf_len = 0
            for start in range(0, len(p), max_chars):
                part = p[start : start + max_chars].strip()
                if part:
                    chunks.append((chapter_title, part))
            continue
        if buf_len + len(p) + 2 > max_chars and buf:
            chunks.append((chapter_title, "\n\n".join(buf)))
            buf = [p]
            buf_len = len(p)
        else:
            buf.append(p)
            buf_len += len(p) + 2
    if buf:
        chunks.append((chapter_title, "\n\n".join(buf)))
    return chunks


def _extract_chunks_from_file(src_path: Path, fmt: str) -> List[Tuple[str, str]]:
    chunks: List[Tuple[str, str]] = []
    if fmt == "epub":
        with zipfile.ZipFile(src_path, "r") as zf:
            spine = ebook_bilingual_export._extract_epub_spine_paths(zf)
            for idx, sp in enumerate(spine):
                try:
                    raw = zf.read(sp)
                except KeyError:
                    continue
                soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
                # 忽略我们自己注入的译文节点，避免重复索引
                for tr in soup.select("[data-mw-tr='1']"):
                    tr.decompose()
                heading = soup.find(["h1", "h2", "h3"])
                ch_title = (
                    " ".join(heading.get_text(" ", strip=True).split())[:80]
                    if heading
                    else f"第 {idx + 1} 节"
                )
                body = soup.body or soup
                text = body.get_text("\n\n", strip=True)
                chunks.extend(_split_into_chunks(ch_title, text))
    elif fmt in ("txt", "md"):
        raw = src_path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        if "\ufffd" in text:
            try:
                text = raw.decode("gb18030")
            except Exception:
                pass
        chunks.extend(_split_into_chunks("正文", text))
    else:
        raise EbookTranslateError(
            f"暂不支持对 {fmt.upper()} 格式进行全书 AI 索引（当前支持 EPUB / TXT / MD）",
            status_code=400,
        )
    return chunks


async def ensure_book_chunks(book_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    resolved = ebook_store.resolve_book_file(book_id)
    if not resolved:
        book = ebook_store.get_book(book_id)
        if not book:
            raise EbookTranslateError("电子书不存在", status_code=404)
        raise EbookTranslateError("电子书源文件不存在", status_code=404)
    src_path, book = resolved

    cached = await asyncio.to_thread(ebook_store.get_ai_chunks, book_id)
    if cached:
        return book, cached

    fmt = (book.get("format") or "").lower()
    raw_chunks = await asyncio.to_thread(_extract_chunks_from_file, src_path, fmt)
    if raw_chunks:
        await asyncio.to_thread(ebook_store.save_ai_chunks, book_id, raw_chunks)
    return book, await asyncio.to_thread(ebook_store.get_ai_chunks, book_id)


def _rank_chunks(query: str, chunks: List[Dict[str, Any]], top_k: int = 5) -> List[Dict[str, Any]]:
    q_tokens = _tokenize_for_search(query)
    if not q_tokens or not chunks:
        return chunks[:top_k]

    q_set = set(q_tokens)
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for ch in chunks:
        content = str(ch.get("content") or "")
        c_tokens = _tokenize_for_search(content)
        if not c_tokens:
            continue
        tf_map: Dict[str, int] = {}
        for tok in c_tokens:
            if tok in q_set:
                tf_map[tok] = tf_map.get(tok, 0) + 1
        if not tf_map:
            continue
        score = sum(1.0 + math.log(cnt) for cnt in tf_map.values())
        # 命中不同词项越多额外加权
        score += len(tf_map) * 1.5
        scored.append((score, ch))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    if not scored:
        return chunks[:top_k]
    return [pair[1] for pair in scored[:top_k]]


async def summarize_ebook(
    book_id: str,
    *,
    mode: str = "page",
    content: str = "",
) -> Dict[str, Any]:
    try:
        config = model_settings.resolve_settings()
    except model_settings.ModelSettingsError as exc:
        raise EbookTranslateError(
            "大模型未配置，请先在「设置 → 模型设置」填写模型与密钥后再使用 AI 导读",
            status_code=409,
        ) from exc

    book = ebook_store.get_book(book_id)
    if not book:
        raise EbookTranslateError("电子书不存在", status_code=404)

    if mode == "page":
        sample = (content or "").strip()
        if len(sample) < 20:
            raise EbookTranslateError("当前页可提取的正文过少，请翻到正文页后再试", status_code=400)
        excerpt = sample[:9000]
        prompt = (
            f"书名：《{book['title']}》（作者：{book.get('author') or '未知'}）\n"
            "请对以下当前阅读页面/章节片段做精炼导读总结，使用 Markdown 格式输出：\n"
            "1. **核心剧情 / 主要观点**\n"
            "2. **关键人物 / 概念梳理**\n"
            "3. **值得关注的细节或金句**\n\n"
            f"原文内容：\n{excerpt}"
        )
    else:
        _, chunks = await ensure_book_chunks(book_id)
        if not chunks:
            raise EbookTranslateError("未能从本书提取出有效文本内容", status_code=400)
        # 均匀抽样全书代表性切片（首、中、尾）控制上下文长度
        total = len(chunks)
        step = max(1, total // 10)
        sampled = [chunks[i] for i in range(0, total, step)][:10]
        if chunks[-1] not in sampled:
            sampled.append(chunks[-1])
        joined = "\n\n".join(
            f"[{c['chapter_title']}]\n{c['content'][:900]}" for c in sampled
        )
        prompt = (
            f"书名：《{book['title']}》（作者：{book.get('author') or '未知'}）\n"
            "以下是从全书前、中、后均匀抽取的代表性章节片段。请结合这些内容生成一份结构化的**全书导读**（Markdown 格式）：\n"
            "1. **全书主旨与题材定位**\n"
            "2. **核心脉络 / 结构概览**\n"
            "3. **主要人物或核心思想**\n"
            "4. **阅读建议**\n\n"
            f"{joined}"
        )

    messages = [
        {"role": "system", "content": "你是专业的图书编辑与阅读助手，输出准确、克制、结构清晰的中文 Markdown 导读。"},
        {"role": "user", "content": prompt},
    ]
    try:
        answer = await model_settings.chat(config, messages, temperature=0.3)
    except model_settings.ModelSettingsError as exc:
        raise EbookTranslateError(exc.message, status_code=502) from exc
    except Exception as exc:  # noqa: BLE001
        raise EbookTranslateError(f"AI 总结失败：{exc}", status_code=502) from exc

    return {"summary": answer.strip(), "mode": mode, "book_id": book_id}


async def ask_ebook(
    book_id: str,
    question: str,
    *,
    history: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    q = (question or "").strip()
    if not q:
        raise EbookTranslateError("请输入问题", status_code=400)

    try:
        config = model_settings.resolve_settings()
    except model_settings.ModelSettingsError as exc:
        raise EbookTranslateError(
            "大模型未配置，请先在「设置 → 模型设置」填写模型与密钥后再使用原著问答",
            status_code=409,
        ) from exc

    book, chunks = await ensure_book_chunks(book_id)
    if not chunks:
        raise EbookTranslateError("未能从本书提取出可检索的文本内容", status_code=400)

    top_chunks = _rank_chunks(q, chunks, top_k=5)
    context_blocks = "\n\n".join(
        f"[片段 {idx}]（{c.get('chapter_title') or '正文'}）\n{c['content']}"
        for idx, c in enumerate(top_chunks, start=1)
    )

    messages: List[Dict[str, str]] = [
        {
            "role": "system",
            "content": (
                f"你是《{book['title']}》的原著阅读问答助手。"
                "请优先依据下面提供的原著检索片段回答用户问题，并在关键结论后标注引用来源（如 `[片段 1]`）；"
                "如果检索片段中确实未提及，请如实说明原著检索片段中未找到相关描述，不要编造情节。"
            ),
        }
    ]
    for msg in (history or [])[-6:]:
        role = msg.get("role")
        txt = (msg.get("content") or "").strip()
        if role in ("user", "assistant") and txt:
            messages.append({"role": role, "content": txt})

    messages.append(
        {
            "role": "user",
            "content": f"原著检索片段：\n{context_blocks}\n\n用户问题：{q}",
        }
    )

    try:
        answer = await model_settings.chat(config, messages, temperature=0.2)
    except model_settings.ModelSettingsError as exc:
        raise EbookTranslateError(exc.message, status_code=502) from exc
    except Exception as exc:  # noqa: BLE001
        raise EbookTranslateError(f"AI 问答失败：{exc}", status_code=502) from exc

    citations = [
        {
            "index": idx,
            "chapter": str(c.get("chapter_title") or "正文"),
            "excerpt": str(c.get("content") or "")[:220],
        }
        for idx, c in enumerate(top_chunks, start=1)
    ]
    return {
        "answer": answer.strip(),
        "citations": citations,
        "total_chunks": len(chunks),
    }
