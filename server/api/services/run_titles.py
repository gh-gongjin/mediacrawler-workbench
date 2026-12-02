# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""老详情任务的标题回填。

详情模式的目标是分享链接，早期版本没有把作品标题写进运行记录，任务列表只能显示一串
短链。这里做一次纯离线的补齐，不联网、不改写历史文件，只在读取任务列表时挂上去：

- 运行日志里有「短链 -> 作品 ID」（抖音解析短链时打印的）；
- 本地采集结果里有「作品 ID -> 标题」；
- 两边一对，标题就回来了。

新任务不再需要这一层：采集器在拿到详情时已经把「链接 -> 标题」写进进度文件。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterable, Optional

import paths
from media_platform.bilibili.help import bvid_to_aid

# 抖音详情模式的固定日志行：Parsed aweme ID: 7704... from https://v.douyin.com/xxx/
# 日志被包在 JSON 里，链接后面紧跟引号，所以遇到引号就收尾
_LOG_TARGET_ID = re.compile(r"Parsed aweme ID:\s*(\d+)\s+from\s+([^\s\"',]+)")
# 目标本身就是作品页地址时，直接从地址里取 ID
_URL_CONTENT_ID = re.compile(r"douyin\.com/(?:video|note)/(\d+)")

# 标题索引：作品 ID -> 标题。按文件签名缓存，采集新数据后自动重建。
_title_index: Dict[str, str] = {}
_title_signature: Optional[tuple] = None
# 日志解析结果：run_id -> (日志签名, {链接: 标题})
_run_cache: Dict[str, tuple] = {}


def _content_files() -> list[Path]:
    root = paths.DATA_DIR / "douyin" / "jsonl"
    if not root.is_dir():
        return []
    return sorted(path for path in root.glob("*content*.jsonl") if path.is_file())


def _signature(files: Iterable[Path]) -> tuple:
    items = []
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append((path.name, stat.st_mtime_ns, stat.st_size))
    return tuple(items)


def _build_title_index() -> None:
    global _title_index, _title_signature

    files = _content_files()
    signature = _signature(files)
    if signature == _title_signature:
        return

    index: Dict[str, str] = {}
    for path in files:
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
                    content_id = str(record.get("aweme_id") or "").strip()
                    title = " ".join(str(record.get("title") or record.get("desc") or "").split())
                    if content_id and title:
                        index[content_id] = title
        except OSError:
            continue

    _title_index = index
    _title_signature = signature
    # 数据换了，之前按日志算出来的结果也跟着作废
    _run_cache.clear()


def _log_target_ids(run_id: str) -> Dict[str, str]:
    """从运行日志里还原「用户输入的链接 -> 作品 ID」。"""
    safe_id = "".join(ch for ch in run_id if ch.isalnum() or ch in ("-", "_"))
    if not safe_id:
        return {}
    log_file = paths.CRAWLER_LOG_DIR / f"{safe_id}.log"
    try:
        text = log_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}

    mapping: Dict[str, str] = {}
    for content_id, target in _LOG_TARGET_ID.findall(text):
        mapping.setdefault(target, content_id)
        # 日志里链接可能带引号或句读，顺手也记一份去掉尾巴的写法
        mapping.setdefault(target.rstrip("\"'"), content_id)
    return mapping


def _titles_for_run(run_id: str) -> Dict[str, str]:
    safe_id = "".join(ch for ch in run_id if ch.isalnum() or ch in ("-", "_"))
    if not safe_id:
        return {}
    log_file = paths.CRAWLER_LOG_DIR / f"{safe_id}.log"
    try:
        log_sig = log_file.stat().st_mtime_ns
    except OSError:
        return {}

    cached = _run_cache.get(run_id)
    if cached and cached[0] == (log_sig, _title_signature):
        return cached[1]

    mapping = _log_target_ids(run_id)
    titles = {
        target: _title_index[content_id]
        for target, content_id in mapping.items()
        if content_id in _title_index
    }
    _run_cache[run_id] = ((log_sig, _title_signature), titles)
    return titles


# ---------------------------------------------------------------------------
# B站：本地结果里存的作品 ID 是 aid，而用户贴进来的是 BV 号，
# 用官方的 BV<->aid 混淆算法（纯位运算，不联网）把两边对上。
# ---------------------------------------------------------------------------
_BILI_URL_ID = re.compile(r"bilibili\.com/video/(BV[0-9A-Za-z]+)", re.IGNORECASE)
_BILI_BARE_ID = re.compile(r"^BV[0-9A-Za-z]{10}$", re.IGNORECASE)
# B站标题索引：aid -> 标题，同样按文件签名缓存
_bili_title_index: Dict[str, str] = {}
_bili_title_signature: Optional[tuple] = None


def _bili_content_files() -> list[Path]:
    root = paths.DATA_DIR / "bili" / "jsonl"
    if not root.is_dir():
        return []
    return sorted(path for path in root.glob("*content*.jsonl") if path.is_file())


def _build_bili_title_index() -> None:
    global _bili_title_index, _bili_title_signature

    files = _bili_content_files()
    signature = _signature(files)
    if signature == _bili_title_signature:
        return

    index: Dict[str, str] = {}
    for path in files:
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
                    content_id = str(record.get("video_id") or "").strip()
                    title = " ".join(str(record.get("title") or "").split())
                    if content_id and title:
                        index[content_id] = title
        except OSError:
            continue

    _bili_title_index = index
    _bili_title_signature = signature


def _bili_query_aids(query: str) -> list[str]:
    """从一个用户输入（作品链接或纯 BV 号）里取出可能的 aid。"""
    text = str(query or "").strip()
    matched = _BILI_URL_ID.search(text)
    bvid = matched.group(1) if matched else ""
    if not bvid and _BILI_BARE_ID.match(text):
        bvid = text
    aid = bvid_to_aid(bvid) if bvid else ""
    return [aid] if aid else []


def fill_titles(items: list[dict]) -> None:
    """给缺少标题的详情任务补上「链接 -> 标题」，就地修改传入的记录。"""
    _build_title_index()

    for entry in items:
        if str(entry.get("crawler_type") or "") != "detail":
            continue

        platform = str(entry.get("platform") or "")
        titles = entry.get("titles")
        if not isinstance(titles, dict):
            titles = {}
        queries = [q for q in (entry.get("queries") or []) if isinstance(q, str) and q.strip()]
        missing = [query for query in queries if not str(titles.get(query) or "").strip()]

        if platform == "dy":
            if not missing:
                entry["titles"] = titles
                continue

            run_titles = _titles_for_run(str(entry.get("run_id") or ""))
            for query in missing:
                title = run_titles.get(query)
                if not title:
                    matched = _URL_CONTENT_ID.search(query)
                    if matched:
                        title = _title_index.get(matched.group(1))
                if title:
                    titles[query] = title
        elif platform in ("bili", "bilibili"):
            # B站详情链接里直接带 BV 号，换算成 aid 后去本地结果里查标题
            if missing:
                _build_bili_title_index()
                for query in missing:
                    for aid in _bili_query_aids(query):
                        title = _bili_title_index.get(aid)
                        if title:
                            titles[query] = title
                            break
        else:
            continue

        entry["titles"] = titles
