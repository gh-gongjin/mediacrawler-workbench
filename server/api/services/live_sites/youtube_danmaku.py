# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube Live 实时弹幕（live_chat Innertube 轮询）。"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from .transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport

_CONT_RE = re.compile(r'"continuation"\s*:\s*"([^"]+)"')
_VID_RE = re.compile(r'"videoId"\s*:\s*"([^"]{6,20})"')
_API_LIVE_CHAT = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat"


def _runs_text(runs_obj: Any) -> str:
    if not isinstance(runs_obj, dict):
        return ""
    if "simpleText" in runs_obj:
        return str(runs_obj["simpleText"] or "")
    parts: List[str] = []
    for run in runs_obj.get("runs") or []:
        if not isinstance(run, dict):
            continue
        if "text" in run:
            parts.append(str(run["text"]))
        elif isinstance(run.get("emoji"), dict):
            shortcuts = run["emoji"].get("shortcuts") or []
            parts.append(str(shortcuts[0] if shortcuts else ""))
    return "".join(parts).strip()


def decode_youtube_chat_response(
    payload: Dict[str, Any], now: Optional[float] = None
) -> Tuple[List[Dict[str, Any]], str, float]:
    """解析 YouTube get_live_chat 响应，返回 (事件列表, next_continuation, 轮询间隔秒)。"""
    ts = now if now is not None else time.time()
    cont_block = (
        (payload.get("continuationContents") or {}).get("liveChatContinuation") or {}
    )
    actions = cont_block.get("actions") or []
    events: List[Dict[str, Any]] = []
    for action in actions:
        if not isinstance(action, dict):
            continue
        item = (action.get("addChatItemAction") or {}).get("item") or {}
        if not isinstance(item, dict):
            continue
        renderer = item.get("liveChatTextMessageRenderer")
        kind = "chat"
        if not isinstance(renderer, dict):
            renderer = item.get("liveChatPaidMessageRenderer")
            kind = "gift"
        if not isinstance(renderer, dict):
            continue
        content = _runs_text(renderer.get("message"))
        if not content:
            continue
        user = _runs_text(renderer.get("authorName")) or "viewer"
        events.append(
            {
                "id": str(renderer.get("id") or uuid.uuid4().hex[:12]),
                "type": kind,
                "user": user,
                "content": content,
                "ts": ts,
            }
        )

    next_cont = ""
    wait_sec = 3.0
    for cont in cont_block.get("continuations") or []:
        if not isinstance(cont, dict):
            continue
        data = (
            cont.get("invalidationContinuationData")
            or cont.get("timedContinuationData")
            or cont.get("reloadContinuationData")
        )
        if isinstance(data, dict) and data.get("continuation"):
            next_cont = str(data["continuation"])
            ms = int(data.get("timeoutMs") or 3000)
            wait_sec = max(1.0, min(10.0, ms / 1000.0))
            break
    return events, next_cont, wait_sec


async def stream_youtube_danmaku(
    room_id: str,
    stop_event: Optional[asyncio.Event] = None,
    transport: Optional[AsyncTransport] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """轮询 YouTube Live Chat Innertube 接口，逐条产出实时弹幕。"""
    from .sites.youtube import _youtube_target_url

    http = transport or HttpxAsyncTransport()
    watch_url = _youtube_target_url(room_id)
    resp = await http.get(watch_url, headers={"User-Agent": DEFAULT_UA})
    if resp.status_code >= 400:
        return
    vid_match = _VID_RE.search(resp.text or "")
    video_id = vid_match.group(1) if vid_match else (room_id or "").strip()
    chat_resp = await http.get(
        f"https://www.youtube.com/live_chat?is_popout=1&v={video_id}",
        headers={"User-Agent": DEFAULT_UA},
    )
    if chat_resp.status_code >= 400:
        return
    cont_match = _CONT_RE.search(chat_resp.text or "")
    if not cont_match:
        return
    continuation = cont_match.group(1)

    while continuation:
        if stop_event is not None and stop_event.is_set():
            return
        body = json.dumps(
            {
                "context": {
                    "client": {"clientName": "WEB", "clientVersion": "2.20240101.00.00"}
                },
                "continuation": continuation,
            }
        ).encode("utf-8")
        try:
            res = await http.post(
                _API_LIVE_CHAT,
                headers={"User-Agent": DEFAULT_UA, "Content-Type": "application/json"},
                content=body,
            )
            if res.status_code >= 400:
                return
            payload = json.loads(res.text)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            return
        events, next_cont, wait_sec = decode_youtube_chat_response(payload)
        for ev in events:
            yield ev
        if not next_cont:
            return
        continuation = next_cont
        await asyncio.sleep(wait_sec)
