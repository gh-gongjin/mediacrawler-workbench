# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""统一实时事件总线（WebSocket ``/api/ws/events``）。

支持从异步协程或同步工作线程安全广播分主题事件：
- ``library.changed``
- ``video_dub.updated``
- ``semantic.updated``
- ``engine.updated``
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Dict, Optional, Set

from fastapi import WebSocket


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._connections: Set[WebSocket] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._loop = loop

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._connections)

    async def subscribe(self, websocket: WebSocket) -> None:
        await websocket.accept()
        with self._lock:
            self._connections.add(websocket)

    def unsubscribe(self, websocket: WebSocket) -> None:
        with self._lock:
            self._connections.discard(websocket)

    async def broadcast(self, topic: str, data: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            targets = list(self._connections)
        if not targets:
            return
        message = {
            "topic": str(topic),
            "ts": time.time(),
            "data": dict(data or {}),
        }
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        if dead:
            with self._lock:
                for ws in dead:
                    self._connections.discard(ws)

    def publish(self, topic: str, data: Optional[Dict[str, Any]] = None) -> None:
        """线程安全地发布事件（可在同步线程或协程内直接调用）。"""
        with self._lock:
            if not self._connections:
                return
            loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.create_task(self.broadcast(topic, data))
        else:
            loop.call_soon_threadsafe(lambda: loop.create_task(self.broadcast(topic, data)))


event_bus = EventBus()
