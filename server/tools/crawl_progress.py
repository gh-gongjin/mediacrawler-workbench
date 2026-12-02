# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from tools.utils import utils

PROGRESS_ENV = "MEDIA_WORKBENCH_PROGRESS_FILE"

CONTENT_ITEM_TYPES = {"contents", "videos", "notes", "articles", "posts"}
COMMENT_ITEM_TYPES = {"comments"}

# 详情模式的输入是分享链接，任务是给"人"看的，列表里要显示作品标题而不是一串短链。
# 每个目标最多留 50 条，避免异常循环把进度文件写爆。
MAX_TARGET_TITLES = 50
MAX_TITLE_LENGTH = 120


class _ProgressTracker:
    def __init__(self, path: Path):
        self.path = path
        self.lock = asyncio.Lock()
        self.state: Dict[str, Any] = {}
        self.loaded = False

    def _load(self) -> None:
        self.state = {}
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                self.state = data
        except (OSError, json.JSONDecodeError):
            pass

        counts = self.state.get("counts")
        if not isinstance(counts, dict):
            counts = {}
        counts["contents"] = int(counts.get("contents") or 0)
        counts["comments"] = int(counts.get("comments") or 0)
        self.state["counts"] = counts
        self.loaded = True

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.state["updated_at"] = time.time()
        # 临时文件按进程区分：重启后新旧两个采集进程并存时不会互相写坏同一个 .tmp
        temp_path = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(self.state, handle, ensure_ascii=False)
        # Windows 上状态读取方正打开目标文件时 replace 会短暂报拒绝访问，重试即可
        for attempt in range(5):
            try:
                os.replace(temp_path, self.path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)

    async def record(self, item_type: str) -> None:
        kind = None
        if item_type in CONTENT_ITEM_TYPES:
            kind = "contents"
        elif item_type in COMMENT_ITEM_TYPES:
            kind = "comments"
        if kind is None:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            self.state["counts"][kind] += 1
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def add_skipped(self, amount: int) -> None:
        """Count works left out because they were already collected locally."""
        try:
            amount = int(amount or 0)
        except (TypeError, ValueError):
            return
        if amount <= 0:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            self.state["skipped"] = int(self.state.get("skipped") or 0) + amount
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def add_discovered_contents(self, total: int, creator_id: str = "") -> None:
        """Report one creator's platform-side work count to the run's expected volume."""
        try:
            amount = int(total or 0)
        except (TypeError, ValueError):
            return
        if amount <= 0:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            targets = self.state.get("targets")
            if not isinstance(targets, dict):
                # The API always writes targets before starting a run; without it
                # there is no declared shape to hang the discovered total on.
                return
            creator_key = (creator_id or "").strip()
            if creator_key:
                per_creator = targets.get("discovered_by_creator")
                if not isinstance(per_creator, dict):
                    per_creator = {}
                # A caller-seeded total (from the favorites pane) is the same
                # creator's number, so replace it rather than adding both.
                per_creator[creator_key] = amount
                targets["discovered_by_creator"] = per_creator
                targets["discovered_contents"] = sum(
                    int(value or 0) for value in per_creator.values()
                )
            else:
                targets["discovered_contents"] = (
                    int(targets.get("discovered_contents") or 0) + amount
                )
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def add_failure(self, target: str, reason: str, detail: str = "") -> None:
        """Record one target this run could not collect, without failing the run."""
        target = str(target or "").strip()
        if not target or not reason:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            failures = self.state.get("failures")
            if not isinstance(failures, list):
                failures = []
            entry = {
                "target": target,
                "reason": reason,
                "detail": (detail or "").strip(),
            }
            if entry in failures:
                return
            failures.append(entry)
            # Detail runs have a handful of targets; the cap only keeps a
            # misbehaving loop from growing the progress file without bound.
            self.state["failures"] = failures[-50:]
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def add_target_title(self, target: str, title: str) -> None:
        """记录「用户输入的链接 -> 作品标题」，让任务列表能显示标题而不是短链。"""
        # 调用方可能把平台侧的整数 ID 直接传进来，统一字符串化
        target = str(target or "").strip()
        # 标题里常有换行，压成一行再截断，列表行才不会被撑开
        title = " ".join(str(title or "").split())[:MAX_TITLE_LENGTH]
        if not target or not title:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            titles = self.state.get("titles")
            if not isinstance(titles, dict):
                titles = {}
            if titles.get(target) == title:
                return
            titles[target] = title
            if len(titles) > MAX_TARGET_TITLES:
                titles = dict(list(titles.items())[-MAX_TARGET_TITLES:])
            self.state["titles"] = titles
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def set_search_checkpoint(self, keyword_index: int, page: int, keyword: str = "") -> None:
        """Remember the last fully processed search page so an interrupted run can resume."""
        try:
            keyword_index = max(0, int(keyword_index))
            page = max(0, int(page))
        except (TypeError, ValueError):
            return
        if page < 1:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            old = self.state.get("checkpoint")
            if isinstance(old, dict):
                if old.get("mode") not in (None, "search"):
                    # 一次运行只有一种采集模式，模式串了就说明调用方挂错了
                    return
                try:
                    old_key = (int(old.get("keyword_index") or 0), int(old.get("page") or 0))
                except (TypeError, ValueError):
                    old_key = (0, 0)
                # 只前进不回退：重放页/乱序上报不能把断点挪回去
                if (keyword_index, page) < old_key:
                    return
            self.state["checkpoint"] = {
                "mode": "search",
                "keyword_index": keyword_index,
                "page": page,
                "keyword": keyword,
            }
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def set_creator_checkpoint(
        self,
        creator_id: str,
        boundary_ts: int,
        boundary_id: str = "",
        cursor: str = "",
        processed: int = 0,
    ) -> None:
        """Remember the last processed work of one creator so an interrupted run can resume.

        `processed` 是本轮已经走完的作品数，只增不减；`boundary_ts` / `boundary_id`
        指向最后一条，重试时按它换算出继续往下翻的位置。
        """
        creator_id = (creator_id or "").strip()
        try:
            boundary_ts = int(boundary_ts)
            processed = max(0, int(processed or 0))
        except (TypeError, ValueError):
            return
        if not creator_id or boundary_ts <= 0:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            old = self.state.get("checkpoint")
            if isinstance(old, dict):
                if old.get("mode") not in (None, "creator"):
                    return
                try:
                    old_processed = int(old.get("processed") or 0)
                except (TypeError, ValueError):
                    old_processed = 0
                # 只前进不回退：同一批作品重复上报、并发乱序都不能让断点倒退
                if processed < old_processed:
                    return
            self.state["checkpoint"] = {
                "mode": "creator",
                "creator_id": creator_id,
                "boundary_ts": boundary_ts,
                "boundary_id": boundary_id,
                "cursor": cursor,
                "processed": processed,
            }
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def set_detail_checkpoint(self, item_id: str, total: Optional[int] = None) -> None:
        """Append one finished work to the detail run's processed list.

        详情模式没有翻页进度，能续跑的依据就是「哪些作品已经处理完」。
        作品整体完成时顺手清掉它的评论游标：已处理的作品重试时会被整条跳过，
        游标留着只会撑大进度文件。
        """
        item_id = str(item_id or "").strip()
        if not item_id:
            return
        try:
            if total is not None:
                total = max(0, int(total))
        except (TypeError, ValueError):
            total = None

        async with self.lock:
            if not self.loaded:
                self._load()
            old = self.state.get("checkpoint")
            processed_ids: list = []
            old_total: Any = None
            cursors = self._detail_cursors(old)
            if isinstance(old, dict):
                if old.get("mode") not in (None, "detail"):
                    return
                raw_ids = old.get("processed_ids")
                if isinstance(raw_ids, list):
                    processed_ids = [str(value) for value in raw_ids if str(value)]
                old_total = old.get("total")
            if item_id not in processed_ids:
                processed_ids.append(item_id)
            if total is None and old_total is not None:
                total = old_total
            cursors.pop(item_id, None)
            self.state["checkpoint"] = self._detail_record(
                processed_ids[-5000:], total, cursors
            )
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def set_comment_cursor(self, item_id: str, cursor: str) -> None:
        """Remember where one unfinished work's comment paging should resume.

        游标语义是「下一页位置」：每页评论落库成功后才上报，中断后从下一页
        继续翻，已落库的页不会被重拉（最多因最后一次写盘前中断而重取一页，
        由存储层 upsert 去重兜底）。
        """
        item_id = str(item_id or "").strip()
        cursor = (cursor or "").strip()
        if not item_id or not cursor:
            return

        async with self.lock:
            if not self.loaded:
                self._load()
            old = self.state.get("checkpoint")
            processed_ids: list = []
            old_total: Any = None
            if isinstance(old, dict):
                if old.get("mode") not in (None, "detail"):
                    return
                raw_ids = old.get("processed_ids")
                if isinstance(raw_ids, list):
                    processed_ids = [str(value) for value in raw_ids if str(value)]
                old_total = old.get("total")
            cursors = self._detail_cursors(old)
            cursors[item_id] = cursor
            self.state["checkpoint"] = self._detail_record(
                processed_ids, old_total, cursors
            )
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")

    async def get_comment_cursor(self, item_id: str) -> str:
        """Read one work's saved next-page comment cursor; "" means start over."""
        item_id = str(item_id or "").strip()
        if not item_id:
            return ""
        async with self.lock:
            if not self.loaded:
                self._load()
            checkpoint = self.state.get("checkpoint")
            if not isinstance(checkpoint, dict):
                return ""
            if checkpoint.get("mode") not in (None, "detail"):
                return ""
            cursors = checkpoint.get("comment_cursors")
            if not isinstance(cursors, dict):
                return ""
            return str(cursors.get(item_id) or "")

    @staticmethod
    def _detail_cursors(old: Any) -> Dict[str, str]:
        if not isinstance(old, dict):
            return {}
        raw = old.get("comment_cursors")
        if not isinstance(raw, dict):
            return {}
        return {str(key): str(value) for key, value in raw.items() if str(value)}

    @staticmethod
    def _detail_record(
        processed_ids: list, total: Any, cursors: Dict[str, str]
    ) -> Dict[str, Any]:
        # comment_cursors 为空时不落键，保持既有断点记录的形状不变
        record: Dict[str, Any] = {
            "mode": "detail",
            "processed_ids": processed_ids,
            "total": total,
        }
        if cursors:
            record["comment_cursors"] = cursors
        return record

    async def set_stop_reason(self, reason: str, detail: str = "") -> None:
        async with self.lock:
            if not self.loaded:
                self._load()
            if self.state.get("stop_reason"):
                return
            self.state["stop_reason"] = reason
            if detail:
                self.state["stop_detail"] = detail
            try:
                self._write()
            except OSError as exc:
                utils.logger.warning(f"[crawl_progress] Failed to update progress file: {exc}")


_tracker: Optional[_ProgressTracker] = None


def _get_tracker() -> Optional[_ProgressTracker]:
    global _tracker
    if _tracker is None:
        path = os.environ.get(PROGRESS_ENV, "").strip()
        if not path:
            return None
        _tracker = _ProgressTracker(Path(path))
    return _tracker


async def record_progress(item_type: str) -> None:
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.record(item_type)


async def record_skipped(amount: int) -> None:
    """Report works that were already collected locally and thus skipped."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.add_skipped(amount)


async def record_discovered_contents(total: int, creator_id: str = "") -> None:
    """Report the platform's own work count for one creator of this run."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.add_discovered_contents(total, creator_id)


async def record_failure(target: str, reason: str, detail: str = "") -> None:
    """Report one target this run could not collect, with the reason."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.add_failure(target, reason, detail)


async def record_target_title(target: str, title: str) -> None:
    """Report the work title a detail target resolved to."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.add_target_title(target, title)


async def record_search_checkpoint(keyword_index: int, page: int, keyword: str = "") -> None:
    """Report the last completed page of one search keyword for resume support."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.set_search_checkpoint(keyword_index, page, keyword)


async def record_creator_checkpoint(
    creator_id: str,
    boundary_ts: int,
    boundary_id: str = "",
    cursor: str = "",
    processed: int = 0,
) -> None:
    """Report the last processed work of one creator for resume support."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.set_creator_checkpoint(creator_id, boundary_ts, boundary_id, cursor, processed)


async def record_detail_checkpoint(item_id: str, total: Optional[int] = None) -> None:
    """Report one finished work of a detail run for resume support."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.set_detail_checkpoint(item_id, total)


async def record_comment_cursor(item_id: str, cursor: str) -> None:
    """Report the next-page comment cursor of one unfinished detail work."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.set_comment_cursor(item_id, cursor)


async def get_comment_cursor(item_id: str) -> str:
    """Read the saved next-page comment cursor of one detail work ("" = fresh)."""
    tracker = _get_tracker()
    if tracker is None:
        return ""
    return await tracker.get_comment_cursor(item_id)


async def set_stop_reason(reason: str, detail: str = "") -> None:
    """Record why a run returned nothing; the first recorded reason wins."""
    tracker = _get_tracker()
    if tracker is None:
        return
    await tracker.set_stop_reason(reason, detail)


def current_started_at() -> str:
    """本次运行的启动时间，用于判断「结论是不是基于比登录态更旧的凭据得出的」。

    读不到就返回空串，调用方按「无从判断」处理。
    """
    path = os.environ.get(PROGRESS_ENV, "").strip()
    if not path:
        return ""
    try:
        with open(Path(path), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("started_at") or "")
