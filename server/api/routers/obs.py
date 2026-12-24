# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""OBS Studio WebSocket 联动与浏览器源叠加层接口。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from ..schemas.obs import (
    ObsActionRequest,
    ObsLyricsOverlayUpdate,
    ObsReplayActionRequest,
    ObsSceneRequest,
    ObsSettingsUpdate,
)
from ..services import obs as obs_module
from ..services.obs import obs_service

router = APIRouter(prefix="/obs", tags=["obs"])


@router.get("/status")
async def get_obs_status():
    return obs_service.get_status()


@router.get("/settings")
async def get_obs_settings():
    return obs_module.load_settings()


@router.put("/settings")
async def save_obs_settings(payload: ObsSettingsUpdate):
    updated = obs_module.save_settings(payload.model_dump(exclude_none=True))
    await obs_service.reconnect()
    return {"settings": updated, "status": obs_service.get_status()}


@router.post("/connect")
async def connect_obs():
    return await obs_service.connect_once()


@router.post("/disconnect")
async def disconnect_obs():
    return await obs_service.disconnect()


@router.post("/stream")
async def control_stream(payload: ObsActionRequest):
    try:
        return await obs_service.set_stream(payload.action)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc)}) from exc


@router.post("/record")
async def control_record(payload: ObsActionRequest):
    try:
        return await obs_service.set_record(payload.action)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc)}) from exc


@router.post("/replay-buffer")
async def control_replay_buffer(payload: ObsReplayActionRequest):
    try:
        return await obs_service.replay_buffer(payload.action)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc)}) from exc


@router.post("/scene")
async def switch_scene(payload: ObsSceneRequest):
    try:
        return await obs_service.set_scene(payload.scene_name)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc)}) from exc


@router.get("/records")
async def list_obs_records():
    return {"items": obs_module.load_records()}


@router.delete("/records/{record_id}")
async def remove_obs_record(record_id: str):
    if not obs_module.delete_record(record_id):
        raise HTTPException(status_code=404, detail={"message": "记录不存在"})
    return {"ok": True}


@router.get("/overlay/lyrics")
async def get_lyrics_overlay():
    return obs_service.get_lyrics_state()


@router.post("/overlay/lyrics")
async def update_lyrics_overlay(payload: ObsLyricsOverlayUpdate):
    return obs_service.update_lyrics_state(payload.model_dump())


@router.websocket("/ws/overlay/lyrics")
async def lyrics_overlay_ws(websocket: WebSocket):
    await websocket.accept()
    last_sent = None
    try:
        while True:
            state = obs_service.get_lyrics_state()
            if state != last_sent:
                await websocket.send_json(state)
                last_sent = state
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=0.35)
            except asyncio.TimeoutError:
                pass
    except (WebSocketDisconnect, RuntimeError):
        return
