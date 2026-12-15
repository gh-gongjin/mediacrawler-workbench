# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""去水印接口的数据结构。

水印框用 0~1 的比例存储，换分辨率后仍能对上同一块区域。
``source_kind`` 区分来源：``download`` 是链接下载任务，``material`` 是素材库里的本地媒体文件。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

WatermarkQuality = Literal["fast", "balanced", "small"]
WatermarkStatus = Literal["queued", "processing", "completed", "failed", "canceled"]
WatermarkSourceKind = Literal["download", "material"]
WatermarkMediaKind = Literal["video", "image"]


class WatermarkRegion(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)


class WatermarkQualityOption(BaseModel):
    id: WatermarkQuality
    label: str
    codec: str
    detail: str
    eta_seconds: int
    estimate_bytes: int
    recommended: bool = False


class WatermarkTask(BaseModel):
    id: str
    source_kind: WatermarkSourceKind
    source_ref: str
    media_kind: WatermarkMediaKind = "video"
    title: str
    filename: str
    quality: WatermarkQuality
    region: WatermarkRegion
    regions: List[WatermarkRegion] = Field(default_factory=list)
    method: str = ""
    status: WatermarkStatus
    progress: int = 0
    eta_seconds: Optional[int] = None
    duration: float = 0.0
    source_size: int = 0
    output_name: str = ""
    output_size: Optional[int] = None
    error: Optional[str] = None
    created_at: str
    finished_at: Optional[str] = None


class WatermarkInspectResponse(BaseModel):
    source_kind: WatermarkSourceKind
    source_ref: str
    media_kind: WatermarkMediaKind = "video"
    title: str
    filename: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    size: int = 0
    preview_url: str = ""
    region: WatermarkRegion
    regions: List[WatermarkRegion] = Field(default_factory=list)
    region_source: Literal["preset", "default"] = "default"
    lama_ready: bool = False
    options: List[WatermarkQualityOption] = Field(default_factory=list)
    task: Optional[WatermarkTask] = None


class WatermarkStartRequest(BaseModel):
    source_kind: WatermarkSourceKind = "download"
    source_ref: str = Field(min_length=1, max_length=1024)
    quality: WatermarkQuality = "balanced"
    region: Optional[WatermarkRegion] = None
    regions: Optional[List[WatermarkRegion]] = None


class WatermarkTasksResponse(BaseModel):
    tasks: List[WatermarkTask] = Field(default_factory=list)
