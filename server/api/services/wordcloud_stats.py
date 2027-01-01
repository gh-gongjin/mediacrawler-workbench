# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""评论词云统计：扫描本地已保存的评论 JSONL，现算词频与相关评论。

词云只分析已经落盘的评论，不会重新请求平台。评论文件由采集链路写入
``{data}/<platform>/jsonl/*comments*.jsonl``，字段以 xhs/douyin 为准：
content、parent_comment_id、last_modify_ts、note_id/aweme_id。目录名与
run 记录一致使用平台短码（dy/xhs/bili…），完整目录名在此归一。
"""

import json
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Optional

from config import CUSTOM_WORDS, STOP_WORDS_FILE
from paths import DATA_DIR, REPO_ROOT

from .run_history import find_run

PLATFORM_ALIASES = {
    "douyin": "dy",
    "bilibili": "bili",
    "weibo": "wb",
    "kuaishou": "ks",
    "baidu_tieba": "tieba",
    "xiaohongshu": "xhs",
    "youtube": "yt",
    "reddit": "rdt",
}

_EMOJI_TAG = re.compile(r"\[[^\[\]]{1,10}\]")
_URL = re.compile(r"https?://\S+")
_NON_WORD = re.compile(r"^[\W_]+$", re.UNICODE)

_jieba_ready = False
_stop_words: Optional[frozenset] = None


def _ensure_jieba():
    global _jieba_ready
    import jieba

    if not _jieba_ready:
        for _word in CUSTOM_WORDS:
            jieba.add_word(_word)
        _jieba_ready = True
    return jieba


def _load_stop_words() -> frozenset:
    global _stop_words
    if _stop_words is None:
        try:
            text = Path(STOP_WORDS_FILE).read_text(encoding="utf-8")
        except OSError:
            text = ""
        _stop_words = frozenset(line.strip() for line in text.splitlines() if line.strip())
    return _stop_words


def tokenize(text: str):
    jieba = _ensure_jieba()
    cleaned = _URL.sub(" ", text)
    cleaned = _EMOJI_TAG.sub(" ", cleaned)
    stop = _load_stop_words()
    for word in jieba.lcut(cleaned):
        word = word.strip()
        if len(word) < 2 or word in stop or word.isdigit() or _NON_WORD.match(word):
            continue
        yield word


def _parse_ts(value) -> Optional[float]:
    """ISO 字符串或秒/毫秒时间戳 → 秒级 float；无法解析返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        return ts / 1000 if ts > 1e11 else ts
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        ts = float(text)
        return ts / 1000 if ts > 1e11 else ts
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _to_int(value) -> int:
    try:
        return int(str(value).strip() or 0)
    except (TypeError, ValueError):
        return 0


def _note_id(record: dict) -> str:
    for key in ("note_id", "aweme_id", "video_id", "content_id"):
        value = record.get(key)
        if value:
            return str(value)
    return ""


def _is_reply(record: dict) -> bool:
    parent = str(record.get("parent_comment_id") or "").strip()
    return parent not in ("", "0")


def _candidate_roots(data_dir: Optional[str]) -> list:
    if data_dir:
        return [Path(data_dir)]
    roots = [DATA_DIR]
    repo_data = REPO_ROOT / "data"
    if repo_data != DATA_DIR:
        roots.append(repo_data)
    return roots


def _iter_comment_files(data_dir: Optional[str], platform: str):
    """产出 (平台短码, 评论文件)。platform 为空时扫全部平台目录。"""
    for root in _candidate_roots(data_dir):
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir():
                continue
            code = PLATFORM_ALIASES.get(entry.name, entry.name)
            if platform and code != platform:
                continue
            jsonl_dir = entry / "jsonl"
            if not jsonl_dir.is_dir():
                continue
            for path in sorted(jsonl_dir.glob("*comments*.jsonl")):
                yield code, path


def collect_comments(data_dir=None, platform: str = "", since=None, until=None, include_sub: bool = False):
    """扫描评论文件，按时间窗（采集时刻 last_modify_ts）/平台/层级过滤。

    返回 (评论记录列表, 各平台计数)。评论不落 SQLite，文件即真相。
    """
    start = _parse_ts(since) if since else None
    end = _parse_ts(until) if until else None
    records: list[dict] = []
    counts: Counter = Counter()
    for code, path in _iter_comment_files(data_dir, platform):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(record, dict):
                        continue
                    if not include_sub and _is_reply(record):
                        continue
                    modified = _parse_ts(record.get("last_modify_ts"))
                    if start and modified and modified < start:
                        continue
                    if end and modified and modified > end:
                        continue
                    content = str(record.get("content") or "").strip()
                    if not content:
                        continue
                    records.append({
                        "id": str(record.get("comment_id") or ""),
                        "platform": code,
                        "content": content,
                        "author": str(record.get("nickname") or ""),
                        "likes": _to_int(record.get("like_count")),
                        "create_time": _parse_ts(record.get("create_time")),
                        "note_id": _note_id(record),
                    })
                    counts[code] += 1
        except OSError:
            continue
    return records, dict(counts)


def window_from_run(run_id: str):
    """批次 → (since, until, platform)；批次不存在返回 None。"""
    run = find_run(run_id)
    if not run:
        return None
    since = str(run.get("started_at") or "")
    until = str(run.get("finished_at") or "")
    if not since:
        return None
    if not until:
        until = datetime.now().isoformat(timespec="seconds")
    return since, until, str(run.get("platform") or "")


def wordcloud_stats(data_dir=None, platform: str = "", since=None, until=None,
                    include_sub: bool = False, top: int = 200) -> dict:
    comments, platform_counts = collect_comments(data_dir, platform, since, until, include_sub)
    word_freq: Counter = Counter()
    word_notes: dict[str, set] = {}
    note_keys = set()
    for comment in comments:
        note_key = (comment["platform"], comment["note_id"])
        note_keys.add(note_key)
        for word in tokenize(comment["content"]):
            word_freq[word] += 1
            word_notes.setdefault(word, set()).add(note_key)
    words = [
        {"word": word, "count": count, "works": len(word_notes.get(word, ()))}
        for word, count in word_freq.most_common(max(1, min(top, 500)))
    ]
    return {
        "words": words,
        "total_comments": len(comments),
        "works": len(note_keys),
        "platform_counts": platform_counts,
        "scope": {
            "platform": platform or "all",
            "since": str(since or ""),
            "until": str(until or ""),
            "include_sub": include_sub,
        },
        "generated_at": time.time(),
    }


def related_comments(word: str, data_dir=None, platform: str = "", since=None, until=None,
                     include_sub: bool = False, limit: int = 10) -> dict:
    needle = str(word or "").strip()
    comments, _ = collect_comments(data_dir, platform, since, until, include_sub)
    hits = [item for item in comments if needle in item["content"]]
    hits.sort(key=lambda item: item["likes"], reverse=True)
    return {"total": len(hits), "items": hits[: max(1, min(limit, 50))]}
