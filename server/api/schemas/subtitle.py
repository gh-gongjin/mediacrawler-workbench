# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""字幕生成的数据结构。

来源是素材库里的本地音视频（数据目录相对路径）；目标语言可为简体中文、英语、
韩语、日语，成品是源文件旁的 ``<stem>.<lang>.srt``；``keep_source`` 为真时额外
保留一份识别出的原文。

翻译默认走本地 M2M100（离线、免费、质量一般）；``high_quality`` 为真时改走
设置页配置的大模型服务，质量更好但会消耗调用额度。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

SubtitleStatus = Literal["queued", "processing", "completed", "failed", "canceled"]
SubtitleTarget = Literal["en", "ko", "ja", "zh"]
SubtitleLang = Literal["zh", "en", "ko", "ja"]
SubtitleModelSize = Literal["small", "medium", "large-v3"]


class SubtitleTask(BaseModel):
    id: str
    source_ref: str
    title: str
    filename: str
    target: SubtitleTarget = "en"
    keep_source: bool = False
    # 只出英文的快速模式：单遍翻译、跳过原文识别与空档补扫
    fast: bool = False
    # 翻译走大模型而不是本地 M2M100；目标与源语言一致时无意义
    high_quality: bool = False
    model: SubtitleModelSize = "small"
    status: SubtitleStatus
    stage: str = ""
    progress: int = 0
    duration: float = 0.0
    outputs: List[str] = Field(default_factory=list)
    error: Optional[str] = None
    created_at: str
    finished_at: Optional[str] = None


class SubtitleGenerateRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    target: SubtitleTarget = "en"
    keep_source: bool = False
    # 只出英文的快速模式：单遍翻译，跳过原文识别与空档补扫；仅 target=en 可用
    fast: bool = False
    # 走设置页配置的大模型翻译，质量更好但会消耗调用额度；缺省用本地离线模型
    high_quality: bool = False
    model: Optional[SubtitleModelSize] = None


class SubtitleBurnTask(BaseModel):
    """把现有字幕烧进画面的成片任务；输出放在源视频旁的 ``burn/`` 子目录。"""

    id: str
    source_ref: str
    title: str
    filename: str
    langs: List[SubtitleLang] = Field(default_factory=list)
    status: SubtitleStatus
    progress: int = 0
    duration: float = 0.0
    # 数据目录相对路径与文件信息；执行中为空
    output_path: str = ""
    output_name: str = ""
    output_bytes: int = 0
    error: Optional[str] = None
    created_at: str
    finished_at: Optional[str] = None


class SubtitleBurnRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    # 第一条压在画面上方；两条即双语（中文在上、英文在下）
    langs: List[SubtitleLang] = Field(default_factory=lambda: ["zh"], min_length=1, max_length=2)


class SubtitleBurnOutput(BaseModel):
    path: str
    filename: str
    langs: List[SubtitleLang] = Field(default_factory=list)
    bytes: int = 0
    created_at: str = ""


class SubtitleStatusResponse(BaseModel):
    path: str
    duration: float = 0.0
    has_en: bool = False
    has_zh: bool = False
    has_ko: bool = False
    has_ja: bool = False
    models_dir: str = ""
    model_ready: bool = False
    translate_model_ready: bool = False
    task: Optional[SubtitleTask] = None
    # 已经烧好的成片（按修改时间倒序）与最近一次烧录任务
    burns: List[SubtitleBurnOutput] = Field(default_factory=list)
    burn_task: Optional[SubtitleBurnTask] = None


class SubtitleModelFile(BaseModel):
    ready: bool = False
    bytes: int = 0
    expected_bytes: int = 0
    size: Optional[SubtitleModelSize] = None


class SubtitleModelTier(BaseModel):
    size: SubtitleModelSize
    ready: bool = False
    bytes: int = 0
    expected_bytes: int = 0


class SubtitleModelDownload(BaseModel):
    status: Literal["idle", "downloading", "completed", "failed"] = "idle"
    target: str = "all"
    model: Optional[SubtitleModelSize] = None
    progress: int = 0
    bytes: int = 0
    expected_bytes: int = 0
    error: Optional[str] = None
    finished_at: Optional[str] = None


class SubtitleModelsResponse(BaseModel):
    models_dir: str
    device: Literal["cuda", "cpu"] = "cpu"
    whisper: SubtitleModelFile
    whisper_tiers: List[SubtitleModelTier] = Field(default_factory=list)
    translate: SubtitleModelFile
    sense_voice: SubtitleModelFile = Field(default_factory=SubtitleModelFile)
    download: SubtitleModelDownload


class SubtitleModelsDownloadRequest(BaseModel):
    """单个目标、``all``，或逗号分隔的精确子集（如 ``sense_voice,whisper``）。"""

    target: str = "all"
    model: Optional[SubtitleModelSize] = None


class SubtitleTasksResponse(BaseModel):
    tasks: List[SubtitleTask] = Field(default_factory=list)


class SubtitleFileResponse(BaseModel):
    path: str
    lang: SubtitleLang
    content: str


class PlatformSubtitleRequest(BaseModel):
    """给已落盘的 YouTube 视频补平台原字幕；``url`` 缺省时从文件名里的 ``[id]`` 取。"""

    path: str = Field(min_length=1, max_length=1024)
    url: str = Field(default="", max_length=1024)
    langs: List[SubtitleLang] = Field(min_length=1, max_length=4)


class PlatformSubtitleItem(BaseModel):
    lang: SubtitleLang
    status: Literal["saved", "exists", "missing"]
    filename: str = ""
    # 平台自动生成（非手动上传）的字幕要显式标注
    auto: bool = False
    bytes: int = 0


class PlatformSubtitleResponse(BaseModel):
    items: List[PlatformSubtitleItem] = Field(default_factory=list)
    # 429 只提示、不自动重试；文案由前端出
    rate_limited: bool = False
    error: str = ""
