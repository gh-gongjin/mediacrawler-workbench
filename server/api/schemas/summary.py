# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 视频摘要的数据结构。

``ref`` 是数据目录内的视频相对路径，与字幕、去水印同一口径。摘要成品写在
视频旁（``<stem>.ai-summary.json``），接口只回结构化内容，前端按时间点跳转。
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SummaryStatus = Literal["queued", "processing", "completed", "failed", "canceled"]
SummaryState = Literal["done", "running", "failed", "none"]


class SummaryTask(BaseModel):
    id: str
    ref: str = ""
    title: str = ""
    filename: str = ""
    status: SummaryStatus = "queued"
    stage: str = ""
    progress: int = 0
    duration: float = 0.0
    model: str = ""
    provider: str = ""
    error: Optional[str] = None
    # 失败归类：models 表示模型服务未配置，whisper 表示语音模型未下载
    detail: str = ""
    created_at: str
    finished_at: Optional[str] = None


class SummaryTasksResponse(BaseModel):
    tasks: List[SummaryTask] = Field(default_factory=list)


class SummaryGenerateRequest(BaseModel):
    ref: str = Field(min_length=1, max_length=1024)
    force: bool = False
    # 素材库里的作品标题，存到任务上给任务列表做任务名；不传则退回文件名
    title: Optional[str] = Field(default=None, max_length=120)


class SummaryLookupRequest(BaseModel):
    refs: List[str] = Field(default_factory=list)


class SummaryLookupItem(BaseModel):
    state: SummaryState = "none"
    task_id: Optional[str] = None
    progress: int = 0
    error: Optional[str] = None
    detail: str = ""
    title: str = ""
    created_at: str = ""
    overview: str = ""


class SummaryLookupResponse(BaseModel):
    items: Dict[str, SummaryLookupItem] = Field(default_factory=dict)


class SummaryPoint(BaseModel):
    start: int = 0
    title: str = ""
    detail: str = ""


class SummaryQuote(BaseModel):
    text: str = ""
    start: int = 0


class SummaryTranscriptCue(BaseModel):
    start: float = 0.0
    text: str = ""


class SummaryResult(BaseModel):
    ref: str
    title: str = ""
    model: str = ""
    provider: str = ""
    created_at: str = ""
    duration: float = 0.0
    transcript_source: Literal["subtitle", "whisper", ""] = ""
    transcript_file: str = ""
    overview: str = ""
    points: List[SummaryPoint] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    quote: Optional[SummaryQuote] = None
    transcript: List[SummaryTranscriptCue] = Field(default_factory=list)
    # 长视频分段失败数：>0 表示结果由其余分段生成，前端据此给出提示
    partial_chunks: int = 0
