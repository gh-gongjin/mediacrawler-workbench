# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""卡在验证码/风控的整理结束后要关掉留着的跟踪浏览器。

复用模式下子进程不关浏览器（等追更调度器收尾），但知识库这种单次整理没有调度器；
浏览器留着会占住账号 profile 与 CDP 端口，别的页面连上来看到的还是验证码页。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import tools.cdp_browser as cdp_browser
from api.services.crawler_manager import CrawlerManager


class _FakeProcess:
    def __init__(self, returncode: int = 0):
        self.returncode = returncode
        self.stdout = SimpleNamespace(read=lambda: "", readline=lambda: "")

    def poll(self):
        return self.returncode


def _manager(monkeypatch, progress: dict) -> CrawlerManager:
    manager = CrawlerManager()
    manager._log_path = None
    manager._logs = []
    manager._progress = dict(progress)
    manager.status = "running"
    manager.process = _FakeProcess(0)
    monkeypatch.setattr(manager, "_read_progress", lambda: dict(progress))
    monkeypatch.setattr(manager, "_write_progress", lambda data: None)
    monkeypatch.setattr(manager, "_finalize_progress", lambda: None)
    return manager


def _patch_marker(monkeypatch, closed: list, exists: bool = True) -> None:
    monkeypatch.setattr(
        cdp_browser, "TRACKING_BROWSER_MARKER", SimpleNamespace(exists=lambda: exists)
    )
    monkeypatch.setattr(
        cdp_browser, "close_tracking_browser", lambda: closed.append(True) or True
    )


def _run(manager: CrawlerManager) -> None:
    asyncio.run(manager._read_output())


def _progress(reason: str) -> dict:
    return {"run_id": "r1", "counts": {"contents": 0, "comments": 0}, "stop_reason": reason}


def test_closes_tracking_browser_when_human_verification_times_out(monkeypatch):
    closed: list = []
    _patch_marker(monkeypatch, closed)

    _run(_manager(monkeypatch, _progress("human_verification")))

    assert closed == [True]


def test_closes_tracking_browser_when_risk_control(monkeypatch):
    closed: list = []
    _patch_marker(monkeypatch, closed)

    _run(_manager(monkeypatch, _progress("risk_control")))

    assert closed == [True]


def test_keeps_browser_for_other_failures(monkeypatch):
    closed: list = []
    _patch_marker(monkeypatch, closed)

    _run(_manager(monkeypatch, _progress("login_required")))

    assert closed == []


def test_keeps_browser_when_clean_run(monkeypatch):
    closed: list = []
    _patch_marker(monkeypatch, closed)

    _run(_manager(monkeypatch, {"run_id": "r2", "counts": {"contents": 2, "comments": 0}}))

    assert closed == []


def test_no_close_without_marker(monkeypatch):
    closed: list = []
    _patch_marker(monkeypatch, closed, exists=False)

    _run(_manager(monkeypatch, _progress("human_verification")))

    assert closed == []
