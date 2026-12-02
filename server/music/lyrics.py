# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""统一歌词 sidecar：把 LRC 解析成带逐字能力的 ``<stem>.lyrics.json``。

结构::

    {"schema_version": "1", "source": "lrc", "has_word_timing": false,
     "lines": [{"t": 15.69, "text": "今天我", "trans": "", "roma": "",
                "words": [{"t": 15.69, "text": "今"}]}]}

**不编造逐字时间**：三个平台在匿名权限下都拿不到 word-level 时间戳
（网易云 ``yrc``、QQ ``qrc`` 实测返回空，汽水只有普通 LRC），所以普通 LRC
的 ``words`` 恒为空；只有源数据自带增强逐字标记（``[00:10.00]今[00:10.30]天``）
时才填 ``words[]``。宁可回落整行高亮，也不按字数均分猜时间。

``.lrc`` 是 B6 契约里的既有 sidecar，继续保留；本模块只是**新增**一个文件。
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any

LYRICS_SCHEMA = "1"
LYRICS_SUFFIX = ".lyrics.json"

_LRC_TAG = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:\.(\d{1,3}))?\]")
_OFFSET_TAG = re.compile(r"\[offset:\s*([+-]?\d+)\]", re.IGNORECASE)
_ALIGN_TOLERANCE = 0.5


def _seconds(match: re.Match[str]) -> float:
    minutes = int(match.group(1))
    seconds = int(match.group(2))
    fraction = match.group(3) or ""
    value = minutes * 60 + seconds
    if fraction:
        value += int(fraction) / (10 ** len(fraction))
    return float(value)


def _line(t: float, text: str, words: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"t": round(t, 3), "text": text, "words": words or []}


def parse_lines(content: str) -> list[dict[str, Any]]:
    """解析 LRC 为行级结构；支持元数据标签、offset、多时间戳与增强逐字标记。"""
    text = str(content or "")
    offset = 0.0
    offset_match = _OFFSET_TAG.search(text)
    if offset_match:
        offset = int(offset_match.group(1)) / 1000.0

    result: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        matches = list(_LRC_TAG.finditer(raw_line))
        if not matches:
            continue  # 元数据标签 / 空行 / 脏行
        segments: list[tuple[float, str]] = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(raw_line)
            segments.append((_seconds(match) + offset, raw_line[match.end() : end]))

        if len(segments) == 1:
            t, body = segments[0]
            if body.strip():
                result.append(_line(t, body.strip()))
            continue

        if not segments[0][1].strip():
            # [00:10.00][00:12.00]同一句：多个行级时间戳，不是逐字
            tail = " ".join(part.strip() for _, part in segments if part.strip()).strip()
            if tail:
                for t, _ in segments:
                    result.append(_line(t, tail))
            continue

        # [00:10.00]今[00:10.30]天：增强 LRC 的 word-level 时间戳
        words = [
            {"t": round(t, 3), "text": part}
            for t, part in segments
            if part != ""
        ]
        body = "".join(word["text"] for word in words)
        if body.strip():
            result.append(_line(segments[0][0], body, words))

    result.sort(key=lambda item: item["t"])
    return result


def _nearest_text(t: float, lines: list[dict[str, Any]]) -> str:
    best = ""
    best_delta = _ALIGN_TOLERANCE + 1
    for line in lines:
        delta = abs(float(line["t"]) - t)
        if delta <= _ALIGN_TOLERANCE and delta < best_delta:
            best = str(line["text"])
            best_delta = delta
    return best


def build_document(
    origin_lrc: str, trans_lrc: str = "", roma_lrc: str = ""
) -> dict[str, Any]:
    """把原文 / 译文 / 罗马音三份 LRC 合并成统一文档。"""
    lines = parse_lines(origin_lrc)
    trans_lines = parse_lines(trans_lrc) if trans_lrc else []
    roma_lines = parse_lines(roma_lrc) if roma_lrc else []
    for line in lines:
        line["trans"] = _nearest_text(line["t"], trans_lines)
        line["roma"] = _nearest_text(line["t"], roma_lines)
    return {
        "schema_version": LYRICS_SCHEMA,
        "source": "lrc",
        "has_word_timing": any(line["words"] for line in lines),
        "lines": lines,
    }


def write_document(path: Path, document: dict[str, Any]) -> None:
    """原子写：临时文件 + os.replace，写坏也不会留下半截 JSON。"""
    target = Path(path)
    temp = target.with_suffix(".tmp")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temp, target)


def _clean_lines(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    clean: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            t = round(float(item.get("t")), 3)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(t):
            continue
        text = str(item.get("text") or "")
        if not text.strip():
            continue
        words: list[dict[str, Any]] = []
        for word in item.get("words") or []:
            if not isinstance(word, dict):
                continue
            try:
                word_t = round(float(word.get("t")), 3)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(word_t):
                continue
            chunk = str(word.get("text") or "")
            if chunk:
                words.append({"t": word_t, "text": chunk})
        clean.append(
            {
                "t": t,
                "text": text,
                "trans": str(item.get("trans") or ""),
                "roma": str(item.get("roma") or ""),
                "words": words,
            }
        )
    return clean


def read_document(path: Path) -> dict[str, Any] | None:
    """读取统一文档；坏 JSON / schema 漂移 / 脏行一律返回 None 让上层回落。"""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(payload, dict) or payload.get("schema_version") != LYRICS_SCHEMA:
        return None
    lines = _clean_lines(payload.get("lines"))
    if not lines:
        return None
    payload["lines"] = lines
    payload["source"] = str(payload.get("source") or "lrc")
    payload["has_word_timing"] = any(line["words"] for line in lines)
    return payload


def write_sidecars(
    target_dir: Path,
    stem: str,
    origin_lrc: str,
    trans_lrc: str = "",
    roma_lrc: str = "",
) -> dict[str, Any]:
    """写 ``<stem>.lrc``（B6 保留）与 ``<stem>.lyrics.json``（新增）。"""
    folder = Path(target_dir)
    (folder / f"{stem}.lrc").write_text(str(origin_lrc or ""), encoding="utf-8")
    document = build_document(origin_lrc, trans_lrc, roma_lrc)
    try:
        write_document(folder / f"{stem}{LYRICS_SUFFIX}", document)
    except OSError:
        # 新增文档是可选增强：.lrc 已落盘，读取时会现场转换，不拖垮下载任务
        pass
    return document
