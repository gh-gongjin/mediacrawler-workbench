# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""「提取内容」入口的产出汇总。

列表里每行都要判断「有没有产出」，这里刻意只数任务记录与同目录文件，
不调用 ffprobe，避免打开列表时对每个媒体都探测一遍。
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from ..schemas.media_outputs import MediaOutputsSummary
from ..services.audio_extract import audio_extract_manager
from ..services.subtitle import subtitle_manager
from ..services.text_extract import text_extract_manager
from ..services.tts import tts_manager

router = APIRouter(prefix="/media-outputs", tags=["media-outputs"])

_SOURCE_KINDS = {"download", "material"}
_BATCH_LIMIT = 200


class _SummaryTarget(BaseModel):
    source_kind: Optional[str] = Field(None, max_length=32)
    source_ref: Optional[str] = Field(None, max_length=1024)
    path: Optional[str] = Field(None, max_length=1024)


class _SummaryBatchRequest(BaseModel):
    items: List[_SummaryTarget] = Field(default_factory=list, max_length=_BATCH_LIMIT)


class _SummaryBatchResponse(BaseModel):
    items: List[MediaOutputsSummary]


def _summarize(source_kind: Optional[str], source_ref: Optional[str], path: Optional[str]) -> MediaOutputsSummary:
    audio = 0
    text = 0
    tts = 0
    if source_kind in _SOURCE_KINDS and source_ref:
        audio = audio_extract_manager.output_count(source_kind, source_ref)
        text = text_extract_manager.output_count(source_kind, source_ref)
        tts = tts_manager.output_count(source_kind, source_ref)
    subtitles = len(subtitle_manager.existing_langs(path)) if path else 0
    return MediaOutputsSummary(audio=audio, text=text, subtitles=subtitles, tts=tts)


@router.get("/summary", response_model=MediaOutputsSummary)
def get_summary(
    source_kind: Optional[str] = Query(None, max_length=32),
    source_ref: Optional[str] = Query(None, max_length=1024),
    path: Optional[str] = Query(None, max_length=1024),
):
    """音频 / 文字 / 字幕各自的已有份数；来源缺省时按 0 返回。"""
    return _summarize(source_kind, source_ref, path)


@router.post("/summary-batch", response_model=_SummaryBatchResponse)
def get_summary_batch(payload: _SummaryBatchRequest):
    """素材库一屏几十张卡：一次请求全部算完，避免每个入口单发一条。"""
    return _SummaryBatchResponse(
        items=[_summarize(item.source_kind, item.source_ref, item.path) for item in payload.items]
    )
