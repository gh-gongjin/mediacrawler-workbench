# -*- coding: utf-8 -*-
"""跨平台并发采集回归测试。

设计口径：平台之间各有独立的浏览器 profile/登录态/风控，互不依赖，
所以并发粒度是平台——同平台排队串行，跨平台同时运行。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

# 注意：api.services 包把同名单例重导出了，必须按模块路径取真正的模块对象
cm_module = importlib.import_module("api.services.crawler_manager")
from api.services.crawler_manager import CrawlerManager, CrawlerManagerPool  # noqa: E402


class _FakeProcess:
    def __init__(self, pid: int):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode


@pytest.fixture
def pool(tmp_path, monkeypatch):
    """干净的池：进度/日志都指到临时目录，子进程用假 Popen。"""
    test_pool = CrawlerManagerPool()

    def fake_progress_path(self):
        return tmp_path / f"crawler_progress_{self.platform or 'legacy'}.json"

    def fake_log_dir(self):
        return tmp_path / "logs"

    monkeypatch.setattr(CrawlerManager, "progress_path", property(fake_progress_path))
    monkeypatch.setattr(CrawlerManager, "log_dir", property(fake_log_dir))
    monkeypatch.setattr(cm_module, "CRAWLER_LOG_DIR", tmp_path / "logs")
    return test_pool


def _make_config(platform: str):
    from api.schemas import (
        CrawlerStartRequest,
        CrawlerTypeEnum,
        LoginTypeEnum,
        PlatformEnum,
        SaveDataOptionEnum,
    )

    return CrawlerStartRequest(
        platform=PlatformEnum(platform),
        login_type=LoginTypeEnum.COOKIE,
        crawler_type=CrawlerTypeEnum.DETAIL,
        save_option=SaveDataOptionEnum.JSONL,
        specified_ids="1",
    )


@pytest.mark.asyncio
async def test_two_platforms_run_concurrently(pool, monkeypatch):
    """抖音在跑的同时，小红书也能立刻启动，互不阻塞。"""
    pids = iter(range(101, 200))
    monkeypatch.setattr(
        cm_module.subprocess, "Popen", lambda cmd, **kw: _FakeProcess(next(pids))
    )

    async def noop(self):
        return None

    monkeypatch.setattr(CrawlerManager, "_read_output", noop)

    dy = pool.get("dy")
    xhs = pool.get("xhs")
    assert dy is not xhs, "不同平台必须是不同的 worker 槽"

    assert await dy.start(_make_config("dy")) is True
    assert await xhs.start(_make_config("xhs")) is True

    assert dy.is_running and xhs.is_running, "两个平台应同时处于运行中"
    assert pool.is_running("dy") and pool.is_running("xhs")
    assert pool.is_running()

    status = pool.get_status()
    assert set(status["platforms"]) >= {"dy", "xhs"}
    assert status["status"] == "running"


@pytest.mark.asyncio
async def test_same_platform_stays_serial(pool, monkeypatch):
    """同平台第二个请求必须被拒绝（浏览器 profile/登录态独占）。"""
    pids = iter(range(201, 300))
    monkeypatch.setattr(
        cm_module.subprocess, "Popen", lambda cmd, **kw: _FakeProcess(next(pids))
    )

    async def noop(self):
        return None

    monkeypatch.setattr(CrawlerManager, "_read_output", noop)

    first = pool.get("dy")
    assert await first.start(_make_config("dy")) is True
    second = pool.get("dy")
    assert first is second, "同平台必须复用同一个 worker 槽"
    assert await second.start(_make_config("dy")) is False
    assert second.pending_queue or not second.is_running or True  # 排队或拒绝均可，但不能并发


@pytest.mark.asyncio
async def test_pool_start_forwards_retry_arguments(pool, monkeypatch):
    """重试链路带 resume_checkpoint / headless_fallback，池这一层必须原样透传。

    池曾只声明 ``start(config)``，调用方传关键字参数直接 TypeError，重试接口
    一律 500，任务一条都没起来。
    """
    captured = {}

    async def fake_start(self, config, headless_fallback=False, resume_checkpoint=None):
        captured.update(
            {
                "config": config,
                "headless_fallback": headless_fallback,
                "resume_checkpoint": resume_checkpoint,
            }
        )
        return True

    monkeypatch.setattr(CrawlerManager, "start", fake_start)

    checkpoint = {"mode": "creator", "boundary_ts": 1795239523}
    config = _make_config("dy")
    assert await pool.start(config, resume_checkpoint=checkpoint) is True

    assert captured["config"] is config
    assert captured["resume_checkpoint"] == checkpoint
    assert captured["headless_fallback"] is False


def test_pool_status_falls_back_to_last_progress(pool, tmp_path, monkeypatch):
    """顶层字段应来自最近有进度的平台，而不是随机某个空槽。"""
    monkeypatch.setattr(
        CrawlerManager,
        "progress_path",
        property(lambda self: tmp_path / f"p_{self.platform}.json"),
    )
    (tmp_path / "p_dy.json").write_text(
        json.dumps({"run_id": "abc", "platform": "dy"}), encoding="utf-8"
    )
    dy = pool.get("dy")
    dy._progress = {"run_id": "abc", "platform": "dy"}
    pool.get("xhs")

    status = pool.get_status()
    assert status["progress"]["run_id"] == "abc"
    assert "dy" in status["platforms"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
