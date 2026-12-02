# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""后台协程提交的回归断言。

根因：三个高光管理器的同步 ``start()`` 过去直接 ``asyncio.create_task``，被
``asyncio.to_thread`` 丢进工作线程后，线程里没有 running loop，抛
``RuntimeError: no running event loop``（一键出片未分析素材时即此故障）。

这里验证 ``BackgroundTaskMixin._spawn`` 在三种上下文都能安全提交：
无 loop 的工作线程（兜底 loop）、绑定主 loop 后的工作线程（跨线程回主 loop）、
当前 loop 线程内直调（返回 ``asyncio.Task``）。
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future
from typing import Any, Tuple

import pytest

from api.services._background import BackgroundTaskMixin
from api.services import highlights_auto as auto


# ---------------------------------------------------------------- 兜底 loop


def test_spawn_from_worker_thread_uses_fallback_loop():
    """工作线程里既无绑定 loop、也无 running loop：走兜底后台 loop，不抛异常。"""
    manager = BackgroundTaskMixin()
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            handle = manager._spawn(_sample_coro("fallback"))
            box["handle"] = handle
        except Exception as exc:  # noqa: BLE001 - 断言要拿到原始异常
            box["error"] = exc

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=5)

    assert "error" not in box, f"工作线程提交失败: {box.get('error')}"
    future: Future = box["handle"]
    assert future.result(timeout=5) == "fallback-done"

    asyncio.run(manager._stop_background())


# ---------------------------------------------------------------- 绑定主 loop


def test_bound_loop_receives_coro_from_worker_thread():
    """startup 绑定主 loop 后，工作线程提交的协程跑在主 loop 上。"""

    async def main() -> None:
        loop = asyncio.get_running_loop()
        manager = BackgroundTaskMixin()
        manager.bind_loop(loop)

        box: dict[str, Any] = {}

        def worker() -> None:
            handle = manager._spawn(_sample_coro("bound"))
            box["handle"] = handle

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=5)

        future: Future = box["handle"]
        result = await asyncio.wrap_future(future)
        assert result == "bound-done"

    asyncio.run(main())


def test_spawn_on_running_loop_returns_task():
    """在 loop 线程内直调 ``_spawn`` 应返回 ``asyncio.Task``，行为与旧写法一致。"""

    async def main() -> None:
        manager = BackgroundTaskMixin()
        handle = manager._spawn(_sample_coro("inline"))
        assert isinstance(handle, asyncio.Task)
        assert await handle == "inline-done"

    asyncio.run(main())


# ---------------------------------------------------------------- 管理器集成


def test_auto_manager_inherits_spawn_and_works_from_thread(tmp_path, monkeypatch):
    """一键出片管理器继承了 mixin，工作线程提交同样可用。"""
    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    manager = auto.HighlightsAutoManager()

    box: dict[str, Any] = {}

    def worker() -> None:
        box["handle"] = manager._spawn(_sample_coro("manager"))

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=5)

    assert box["handle"].result(timeout=5) == "manager-done"
    asyncio.run(manager.shutdown())


# ---------------------------------------------------------------- 辅助


async def _sample_coro(tag: str) -> str:
    await asyncio.sleep(0)
    return f"{tag}-done"
