# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Twitch 直播间实时弹幕（匿名 IRC over WebSocket）。"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional

TWITCH_IRC_WS = "wss://irc-ws.chat.twitch.tv:443"


def parse_twitch_irc_line(raw: str, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """解析单条 Twitch IRC 文本，产出弹幕事件列表（纯函数，单测不联网）。"""
    events: List[Dict[str, Any]] = []
    ts = now if now is not None else time.time()
    for line in (raw or "").splitlines():
        text = line.strip()
        if not text:
            continue
        tags: Dict[str, str] = {}
        rest = text
        if rest.startswith("@"):
            parts = rest.split(" ", 1)
            if len(parts) != 2:
                continue
            for item in parts[0][1:].split(";"):
                if "=" in item:
                    k, v = item.split("=", 1)
                    tags[k] = v
            rest = parts[1]
        if " PRIVMSG " not in rest:
            continue
        prefix_and_cmd, _, msg = rest.partition(" :")
        if not msg:
            continue
        user = tags.get("display-name") or ""
        if not user and prefix_and_cmd.startswith(":"):
            user = prefix_and_cmd[1:].split("!", 1)[0]
        events.append(
            {
                "id": tags.get("id") or uuid.uuid4().hex[:12],
                "type": "chat",
                "user": user or "viewer",
                "content": msg,
                "ts": ts,
            }
        )
    return events


async def stream_twitch_danmaku(
    room_id: str,
    stop_event: Optional[asyncio.Event] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """匿名连接 Twitch IRC WebSocket，逐条产出实时弹幕。"""
    import websockets

    channel = (room_id or "").strip().lower().lstrip("#")
    if not channel:
        return
    nick = f"justinfan{random.randint(10000, 99999)}"
    async with websockets.connect(TWITCH_IRC_WS, open_timeout=15, max_size=None) as ws:
        await ws.send("CAP REQ :twitch.tv/tags")
        await ws.send("PASS SCHMOOPIIE")
        await ws.send(f"NICK {nick}")
        await ws.send(f"JOIN #{channel}")
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
            except asyncio.TimeoutError:
                await ws.send("PING :tmi.twitch.tv")
                continue
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                return
            if not isinstance(raw, str):
                continue
            if raw.startswith("PING"):
                await ws.send(raw.replace("PING", "PONG", 1))
                continue
            for event in parse_twitch_irc_line(raw):
                yield event
