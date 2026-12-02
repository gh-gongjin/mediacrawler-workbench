# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import asyncio
from typing import Optional

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from ..schemas.notifications import (
    NotificationListResponse,
    NotificationReadRequest,
    NotificationReadResponse,
)
from ..services.notifications import notification_store

router = APIRouter(tags=["notifications"])


@router.get("/notifications", response_model=NotificationListResponse)
async def list_notifications(
    limit: int = Query(50, ge=1, le=200),
    before_id: Optional[str] = Query(None),
    since_id: Optional[str] = Query(None),
    unread_only: bool = Query(False),
):
    return notification_store.list(
        limit=limit,
        before_id=before_id,
        since_id=since_id,
        unread_only=unread_only,
    )


@router.post("/notifications/read", response_model=NotificationReadResponse)
async def mark_read(payload: NotificationReadRequest):
    return {
        "unread_count": notification_store.mark_read(payload.ids),
        "unread_counts": notification_store.unread_counts(),
    }


@router.post("/notifications/read-all", response_model=NotificationReadResponse)
async def mark_all_read():
    return {
        "unread_count": notification_store.mark_all_read(),
        "unread_counts": notification_store.unread_counts(),
    }


@router.websocket("/ws/notifications")
async def websocket_notifications(websocket: WebSocket):
    """通知推送通道：连上先发 hello，之后只推事件帧。

    与 /ws/status 分开，避免每秒整包状态与事件帧混在一个解析分支里。
    """
    await websocket.accept()
    queue = notification_store.subscribe()
    try:
        await websocket.send_json({"type": "hello", **notification_store.summary()})
        while True:
            try:
                frame = await asyncio.wait_for(queue.get(), timeout=25.0)
                await websocket.send_json(frame)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        notification_store.unsubscribe(queue)
