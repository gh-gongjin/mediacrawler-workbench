# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Kick 直播间实时弹幕（Pusher WebSocket）。"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, AsyncIterator, Dict, Optional

from .transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport

KICK_PUSHER_WS = (
    "wss://ws-us2.pusher.com/app/32cbd69e4b950bf97679"
    "?protocol=7&client=js&version=8.4.0-rc2&flash=false"
)
KICK_CHANNEL_API = "https://kick.com/api/v2/channels/{channel}"


def decode_kick_pusher_message(raw: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """解析单条 Kick Pusher JSON 消息为弹幕事件（纯函数）。"""
    try:
        envelope = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(envelope, dict):
        return None
    if envelope.get("event") != "App\\Events\\ChatMessageEvent":
        return None
    data_raw = envelope.get("data")
    if isinstance(data_raw, str):
        try:
            data = json.loads(data_raw)
        except (ValueError, TypeError):
            return None
    elif isinstance(data_raw, dict):
        data = data_raw
    else:
        return None
    content = str(data.get("content") or "").strip()
    if not content:
        return None
    sender = data.get("sender") if isinstance(data.get("sender"), dict) else {}
    return {
        "id": str(data.get("id") or uuid.uuid4().hex[:12]),
        "type": "chat",
        "user": str(sender.get("username") or "viewer"),
        "content": content,
        "ts": now if now is not None else time.time(),
    }


async def stream_kick_danmaku(
    room_id: str,
    stop_event: Optional[asyncio.Event] = None,
    transport: Optional[AsyncTransport] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """连接 Kick Pusher 聊天频道，逐条产出实时弹幕。"""
    import websockets

    http = transport or HttpxAsyncTransport()
    slug = (room_id or "").strip().lower()
    resp = await http.get(
        KICK_CHANNEL_API.format(channel=slug),
        headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"},
    )
    if resp.status_code >= 400:
        return
    try:
        info = json.loads(resp.text)
    except (ValueError, TypeError):
        return
    chatroom = info.get("chatroom") if isinstance(info.get("chatroom"), dict) else {}
    chatroom_id = chatroom.get("id")
    if not chatroom_id:
        return

    async with websockets.connect(KICK_PUSHER_WS, open_timeout=15, max_size=None) as ws:
        await ws.send(
            json.dumps(
                {
                    "event": "pusher:subscribe",
                    "data": {"auth": "", "channel": f"chatrooms.{chatroom_id}.v2"},
                }
            )
        )
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=25.0)
            except asyncio.TimeoutError:
                await ws.send(json.dumps({"event": "pusher:ping", "data": {}}))
                continue
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                return
            if not isinstance(raw, str):
                continue
            event = decode_kick_pusher_message(raw)
            if event is not None:
                yield event
