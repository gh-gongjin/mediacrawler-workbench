# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""提取音频接口的数据结构。

``source_kind`` 区分来源：``download`` 是链接下载任务，``material`` 是素材库里的本地媒体文件。
默认 ``m4a``：源音轨是 AAC / ALAC 时直接拷贝，不重新编码。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

AudioExtractFormat = Literal["m4a", "mp3", "wav"]
AudioExtractStatus = Literal["queued", "processing", "completed", "failed", "canceled"]
AudioExtractSourceKind = Literal["download", "material"]
AudioExtractMode = Literal["copy", "transcode"]


class AudioTrack(BaseModel):
    index: int
    codec: str
    channels: int = 0
    sample_rate: int = 0
    bit_rate: int = 0
    language: str = ""
    title: str = ""
    default: bool = False


class AudioOutput(BaseModel):
    task_id: str
    path: str
    name: str
    format: AudioExtractFormat
    size: int = 0
    mode: AudioExtractMode = "transcode"


class AudioExtractTask(BaseModel):
    id: str
    source_kind: AudioExtractSourceKind
    source_ref: str
    title: str
    filename: str
    format: AudioExtractFormat
    track_index: int = 0
    codec: str = ""
    mode: AudioExtractMode = "transcode"
    status: AudioExtractStatus
    stage: str = ""
    progress: int = 0
    duration: float = 0.0
    source_size: int = 0
    output_path: str = ""
    output_name: str = ""
    output_size: Optional[int] = None
    error: Optional[str] = None
    created_at: str
    finished_at: Optional[str] = None


class AudioExtractInspectResponse(BaseModel):
    source_kind: AudioExtractSourceKind
    source_ref: str
    title: str
    filename: str
    duration: float = 0.0
    size: int = 0
    tracks: List[AudioTrack] = Field(default_factory=list)
    outputs: List[AudioOutput] = Field(default_factory=list)
    task: Optional[AudioExtractTask] = None


class AudioExtractStartRequest(BaseModel):
    source_kind: AudioExtractSourceKind = "download"
    source_ref: str = Field(min_length=1, max_length=1024)
    format: AudioExtractFormat = "m4a"
    track_index: Optional[int] = Field(default=None, ge=0)
    # 「重新提取」：先删掉同音轨同格式的旧成品再重跑，而不是命中幂等直接返回
    force: bool = False


class AudioExtractTasksResponse(BaseModel):
    tasks: List[AudioExtractTask] = Field(default_factory=list)
