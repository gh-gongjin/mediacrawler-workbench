# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""OpenAI 兼容的本地 TTS REST API（/v1/models、/v1/audio/speech）。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..services.tts import TtsError, tts_manager

router = APIRouter(prefix="/v1", tags=["openai-tts"])


class OpenAISpeechRequest(BaseModel):
    model: str = Field(default="cosyvoice3")
    input: str = Field(..., min_length=1, max_length=5000)
    voice: str = Field(default="alloy")
    response_format: Literal["mp3", "wav"] = Field(default="mp3")
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    instructions: str = Field(default="", max_length=200)


@router.get("/models")
async def list_openai_models():
    """兼容 OpenAI /v1/models，列出本机可用的 TTS 引擎模型。"""
    return {
        "object": "list",
        "data": [
            {
                "id": "cosyvoice3",
                "object": "model",
                "created": 1735689600,
                "owned_by": "local-media-workbench",
            },
            {
                "id": "tts-1",
                "object": "model",
                "created": 1735689600,
                "owned_by": "local-media-workbench",
            },
            {
                "id": "gpt-4o-mini-tts",
                "object": "model",
                "created": 1735689600,
                "owned_by": "local-media-workbench",
            },
        ],
    }


@router.post("/audio/speech")
async def create_openai_speech(payload: OpenAISpeechRequest, background_tasks: BackgroundTasks):
    """兼容 OpenAI /v1/audio/speech：直接返回音频流，供第三方工具和 Agent 调用。"""
    try:
        out_path, media_type = await tts_manager.synthesize_openai_speech(
            text=payload.input,
            voice=payload.voice,
            speed=payload.speed,
            response_format=payload.response_format,
            instructions=payload.instructions,
        )
    except TtsError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error": {"message": exc.message, "type": "tts_error", "code": exc.detail}},
        ) from exc

    background_tasks.add_task(lambda p: p.unlink(missing_ok=True), out_path)
    return FileResponse(
        path=out_path,
        media_type=media_type,
        filename=f"speech.{payload.response_format}",
    )
