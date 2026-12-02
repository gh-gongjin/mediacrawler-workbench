# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""后台协程提交的统一兜底。

三个高光管理器（分析 / 渲染 / 一键出片）的 ``start()`` 都是同步方法，既可能在
API 事件循环线程里被调用，也可能被 ``asyncio.to_thread`` 丢进工作线程调用。
历史写法在 ``start()`` 里直接 ``asyncio.create_task(...)``，后者要求**当前线程
正运行着一个事件循环**；工作线程里没有 loop，就会抛
``RuntimeError: no running event loop``（一键出片未分析素材时踩的就是这个坑）。

这里按三级顺序解析目标 loop，并在跨线程时改用 ``run_coroutine_threadsafe``
提交，保证从任意线程调用 ``start()`` 都不会再依赖“当前线程恰好有 loop”：

1. ``bind_loop()`` 绑定的 API 主 loop（startup 钩子注入，生产路径）；
2. 当前线程正在运行的 loop（在 loop 线程内直调，兼容旧行为）；
3. 懒启动的专属后台线程 loop（脱离服务器 / 测试等兜底场景）。
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from typing import Any, Coroutine, Optional


class BackgroundTaskMixin:
    """为同步 ``start()`` 提供线程安全的后台协程提交能力。"""

    def __init__(self) -> None:
        # startup 绑定的 API 主 loop；未绑定前为 None。
        self._bg_loop: Optional[asyncio.AbstractEventLoop] = None
        # 兜底后台线程与其自建 loop（仅在既无绑定 loop、又无 running loop 时用）。
        self._bg_thread: Optional[threading.Thread] = None
        self._bg_fallback_loop: Optional[asyncio.AbstractEventLoop] = None

    # -- lifecycle -------------------------------------------------

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """记住 API 事件循环，让工作线程也能把协程提交到主 loop 上。"""
        self._bg_loop = loop

    async def _stop_background(self) -> None:
        """关闭兜底后台 loop；主 loop 由服务进程统一管理，这里不动。"""
        loop = self._bg_fallback_loop
        if loop is not None and not loop.is_closed():
            with contextlib.suppress(Exception):
                loop.call_soon_threadsafe(loop.stop)
        thread = self._bg_thread
        if thread is not None:
            thread.join(timeout=2)
        self._bg_fallback_loop = None
        self._bg_thread = None

    # -- submission ------------------------------------------------

    def _resolve_loop(self) -> asyncio.AbstractEventLoop:
        loop = self._bg_loop
        if loop is not None and not loop.is_closed():
            return loop
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            pass
        return self._ensure_fallback_loop()

    def _ensure_fallback_loop(self) -> asyncio.AbstractEventLoop:
        loop = self._bg_fallback_loop
        if loop is not None and not loop.is_closed():
            return loop

        ready = threading.Event()
        holder: dict[str, Any] = {}

        def _runner() -> None:
            inner = asyncio.new_event_loop()
            asyncio.set_event_loop(inner)
            holder["loop"] = inner
            ready.set()
            inner.run_forever()

        thread = threading.Thread(
            target=_runner, name=f"bg-{type(self).__name__}", daemon=True
        )
        thread.start()
        if not ready.wait(timeout=5):
            thread.join(timeout=1)
            raise RuntimeError("后台事件循环启动超时")
        self._bg_thread = thread
        self._bg_fallback_loop = holder["loop"]
        return holder["loop"]

    def _spawn(self, coro: Coroutine[Any, Any, Any]):
        """把后台协程提交到目标 loop，返回一个可 ``cancel()`` 的句柄。

        - 若目标 loop 正是当前线程正在运行的 loop，直接 ``create_task``；
        - 否则跨线程走 ``run_coroutine_threadsafe``（返回
          ``concurrent.futures.Future``，同样支持 ``.cancel()``）。
        """
        loop = self._resolve_loop()
        try:
            if asyncio.get_running_loop() is loop:
                return loop.create_task(coro)
        except RuntimeError:
            pass
        return asyncio.run_coroutine_threadsafe(coro, loop)
