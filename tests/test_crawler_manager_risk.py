# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""无头被拦先按风控处理（保留登录态、自动有头重跑），有头仍被拦才判登录失效。"""

import asyncio

import config
from api.services import platform_auth
from api.services.crawler_manager import CrawlerManager
from tools import crawl_progress, crawler_util


def _manager(monkeypatch, platform: str = ""):
    manager = CrawlerManager(platform)
    captured = {}
    manager._progress = {
        "run_id": "run-test",
        "counts": {"contents": 0, "comments": 0},
    }
    monkeypatch.setattr(manager, "_read_progress", lambda: None)
    monkeypatch.setattr(
        manager, "_write_progress", lambda data: captured.update(data)
    )
    return manager, captured


def test_account_blocked_records_risk_control_without_expiring_credentials(monkeypatch, tmp_path):
    # 风控拦截（account blocked / 空响应）只代表这一次会话被拦，
    # 登录态本身没失效：标 risk_control，不再把平台配置污染成「已失效」。
    runtime = tmp_path / ".runtime"
    runtime.mkdir()
    monkeypatch.setattr("paths.RUNTIME_DIR", runtime)
    platform_auth.save_cookies("dy", "sessionid=abc123; sid_guard=xyz")

    manager, captured = _manager(monkeypatch, "dy")
    manager._note_risk_control(
        "media_platform.douyin.exception.DataFetchError: account blocked,"
    )

    manager._record_exit(1)

    assert captured["stop_reason"] == "risk_control"
    assert "自动化" in captured["stop_detail"]
    record = platform_auth.get_record("dy")
    assert record is not None and record["expired"] is False


def test_headless_block_triggers_one_headed_rerun(monkeypatch):
    manager, _ = _manager(monkeypatch)
    manager._note_risk_control("account blocked, empty response after retries")
    manager._last_headless = True
    manager.current_config = object()

    assert manager._should_fallback_headed("risk_control") is True
    assert manager._should_fallback_headed("login_expired") is True

    manager._headless_fallback_used = True
    assert manager._should_fallback_headed("risk_control") is False

    manager._headless_fallback_used = False
    manager._last_headless = False
    assert manager._should_fallback_headed("risk_control") is False


def test_manual_fallback_attempt_leaves_no_history_record(monkeypatch):
    """手动整理被有头重跑接管的那一次直接删掉，任务列表只留重跑后的那条。"""
    manager, _ = _manager(monkeypatch)
    removed = []
    monkeypatch.setattr(
        "api.services.run_history.delete_run",
        lambda run_id: removed.append(run_id) or True,
    )

    manager._finalize_fallback_progress("human_verification", "无头被拦，改用有头重跑")

    assert removed == ["run-test"]


def test_auto_fallback_attempt_is_closed_and_marked_retried(monkeypatch):
    """自动追更要靠 run_id 收尾：保留记录并标 retried，调度器才不算失败。"""
    manager, captured = _manager(monkeypatch)
    manager._progress["origin"] = "auto"
    recorded = {}
    monkeypatch.setattr(
        "api.services.run_history.record_run", lambda data: recorded.update(data)
    )

    manager._finalize_fallback_progress("human_verification", "无头被拦，改用有头重跑")

    assert captured["retried_headed"] is True
    assert captured["stop_reason"] == "human_verification"
    assert captured["finished_at"]
    assert recorded["retried_headed"] is True


def test_headed_block_finally_marks_login_expired(monkeypatch, tmp_path):
    # 有头重跑仍被拦（或本轮本来就有头），才落 login_expired 并标记平台失效。
    runtime = tmp_path / ".runtime"
    runtime.mkdir()
    monkeypatch.setattr("paths.RUNTIME_DIR", runtime)
    monkeypatch.setattr("api.services.run_history.record_run", lambda data: None)
    platform_auth.save_cookies("dy", "sessionid=abc123; sid_guard=xyz")

    manager, captured = _manager(monkeypatch, "dy")
    manager._note_risk_control("account blocked, empty response after retries")
    manager._last_headless = False

    manager._finalize_progress()

    assert captured["stop_reason"] == "login_expired"
    assert "登录凭证已失效或触发验证拦截" in captured["stop_detail"]


def _capture_stop_reason(monkeypatch):
    calls = {}

    async def fake_set_stop_reason(reason, detail=""):
        calls["reason"] = reason
        calls["detail"] = detail

    monkeypatch.setattr(crawl_progress, "set_stop_reason", fake_set_stop_reason)
    return calls


def test_headless_auth_expired_keeps_platform_credentials(monkeypatch):
    marked = []
    monkeypatch.setattr(
        platform_auth, "mark_login_expired", lambda *args, **kwargs: marked.append(args)
    )
    monkeypatch.setattr(config, "ENABLE_CDP_MODE", False)
    monkeypatch.setattr(config, "HEADLESS", True)
    calls = _capture_stop_reason(monkeypatch)

    asyncio.run(crawler_util.handle_expired_login("dy", "抖音返回空响应"))

    assert calls["reason"] == "risk_control"
    assert marked == []


def test_headed_auth_expired_marks_platform_expired(monkeypatch):
    marked = []
    monkeypatch.setattr(
        platform_auth, "mark_login_expired", lambda *args, **kwargs: marked.append(args)
    )
    monkeypatch.setattr(config, "ENABLE_CDP_MODE", False)
    monkeypatch.setattr(config, "HEADLESS", False)
    calls = _capture_stop_reason(monkeypatch)

    asyncio.run(crawler_util.handle_expired_login("dy", "抖音返回空响应"))

    assert calls["reason"] == "login_expired"
    assert marked and marked[0][0] == "dy"


def test_other_exit_keeps_generic_error(monkeypatch):
    manager, captured = _manager(monkeypatch)

    manager._record_exit(1)

    assert captured["stop_reason"] == "error"
    assert captured["stop_detail"] == "exit_code=1"
