# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""结束时的日志行必须和任务状态一致：失败的任务不能写「成功」。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from api.services import run_history
from api.services.crawler_manager import CrawlerManager


class _FakeProcess:
    def __init__(self, returncode: int = 0):
        self.returncode = returncode
        self.stdout = SimpleNamespace(read=lambda: "", readline=lambda: "")

    def poll(self):
        return self.returncode


def _manager(monkeypatch, progress: dict, returncode: int = 0) -> CrawlerManager:
    manager = CrawlerManager()
    # restore_logs 会把日志写回真实运行日志文件，测试里不碰它
    manager._log_path = None
    manager._logs = []
    manager._progress = dict(progress)
    manager.status = "running"
    manager.process = _FakeProcess(returncode)
    monkeypatch.setattr(manager, "_read_progress", lambda: dict(progress))
    monkeypatch.setattr(manager, "_write_progress", lambda data: None)
    # 不落真实的运行记录，只看日志行
    monkeypatch.setattr(manager, "_finalize_progress", lambda: None)
    return manager


def _run(manager: CrawlerManager) -> None:
    asyncio.run(manager._read_output())


def test_failed_run_does_not_log_success(monkeypatch):
    manager = _manager(
        monkeypatch,
        {"run_id": "r1", "counts": {"contents": 0, "comments": 0}, "stop_reason": "login_required"},
    )

    _run(manager)

    last = manager.logs[-1]
    assert last.level == "error"
    assert "login_required" in last.message
    assert "completed successfully" not in last.message


def test_no_results_still_logs_success(monkeypatch):
    manager = _manager(
        monkeypatch,
        {"run_id": "r2", "counts": {"contents": 0, "comments": 0}, "stop_reason": "no_results"},
    )

    _run(manager)

    last = manager.logs[-1]
    assert last.level == "success"
    assert "completed successfully" in last.message


def test_clean_run_logs_success(monkeypatch):
    manager = _manager(
        monkeypatch, {"run_id": "r3", "counts": {"contents": 2, "comments": 0}}
    )

    _run(manager)

    last = manager.logs[-1]
    assert last.level == "success"
    assert "completed successfully" in last.message


def test_non_zero_exit_reports_exit_code(monkeypatch):
    manager = _manager(
        monkeypatch, {"run_id": "r4", "counts": {"contents": 0, "comments": 0}}, returncode=1
    )

    _run(manager)

    last = manager.logs[-1]
    assert last.level == "warning"
    assert "exited with code: 1" in last.message


def _finalize(monkeypatch, progress: dict) -> dict:
    manager = CrawlerManager()
    manager._progress = dict(progress)
    written: dict = {}
    monkeypatch.setattr(manager, "_read_progress", lambda: dict(progress))
    monkeypatch.setattr(manager, "_write_progress", lambda data: written.update(data))
    monkeypatch.setattr(run_history, "record_run", lambda _data: None)

    manager._finalize_progress()

    return written


def test_fully_skipped_run_is_not_marked_no_results(monkeypatch):
    written = _finalize(
        monkeypatch,
        {
            "run_id": "r5",
            "counting": True,
            "counts": {"contents": 0, "comments": 0},
            "skipped": 19,
        },
    )

    assert "stop_reason" not in written


def test_empty_run_without_skips_is_marked_no_results(monkeypatch):
    written = _finalize(
        monkeypatch,
        {"run_id": "r6", "counting": True, "counts": {"contents": 0, "comments": 0}},
    )

    assert written["stop_reason"] == "no_results"


def test_preview_run_with_candidates_is_not_failed(monkeypatch):
    """预览模式不入库，counts 恒为 0；拿到候选就算成功。"""

    written = _finalize(
        monkeypatch,
        {
            "run_id": "r7",
            "settings": {"preview": True},
            "targets": {"discovered_contents": 15},
            "counts": {"contents": 0, "comments": 0},
            "stop_detail": "Failed to update progress file: [WinError 5] 拒绝访问。",
        },
    )

    assert "stop_reason" not in written
    assert "stop_detail" not in written


def test_preview_run_without_candidates_is_no_results(monkeypatch):
    written = _finalize(
        monkeypatch,
        {
            "run_id": "r8",
            "counting": True,
            "settings": {"preview": True},
            "targets": {"discovered_contents": 0},
            "counts": {"contents": 0, "comments": 0},
        },
    )

    assert written["stop_reason"] == "no_results"


def test_progress_write_warning_is_not_an_error_level():
    """进度缓存写盘失败只是本地延迟，不能把整轮任务判失败。"""

    manager = CrawlerManager()
    line = (
        "2026-11-12 11:39:42 media-workbench WARNING (crawl_progress.py:132) - "
        "[crawl_progress] Failed to update progress file: [WinError 5] 拒绝访问。"
    )

    assert manager._parse_log_level(line) == "warning"
