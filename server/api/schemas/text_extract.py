# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""提取文字接口的数据结构。

``source_kind`` 与提取音频一致：``download`` 是链接下载任务，``material`` 是
素材库里的本地媒体文件。成品是同目录下的纯文本 ``<stem>.txt``。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

TextExtractStatus = Literal["queued", "processing", "completed", "failed", "canceled"]
TextExtractSourceKind = Literal["download", "material"]
# subtitle：直接复用源文件旁已有字幕；whisper：现场跑语音识别
TextExtractOrigin = Literal["subtitle", "whisper"]


class TextOutput(BaseModel):
    task_id: str
    path: str
    name: str
    size: int = 0
    char_count: int = 0
    paragraphs: int = 0
    origin: TextExtractOrigin = "whisper"
    subtitle_file: str = ""
    # 旁挂的 ``<stem>.校对.txt`` 存在时为 True
    polished: bool = False


class TextExtractTask(BaseModel):
    id: str
    source_kind: TextExtractSourceKind
    source_ref: str
    title: str
    filename: str
    status: TextExtractStatus
    stage: str = ""
    progress: int = 0
    duration: float = 0.0
    source_size: int = 0
    output_path: str = ""
    output_name: str = ""
    output_size: Optional[int] = None
    char_count: int = 0
    paragraphs: int = 0
    origin: TextExtractOrigin = "whisper"
    subtitle_file: str = ""
    error: Optional[str] = None
    created_at: str
    finished_at: Optional[str] = None


class TextExtractInspectResponse(BaseModel):
    source_kind: TextExtractSourceKind
    source_ref: str
    title: str
    filename: str
    duration: float = 0.0
    size: int = 0
    has_audio: bool = True
    outputs: List[TextOutput] = Field(default_factory=list)
    task: Optional[TextExtractTask] = None


class TextExtractStartRequest(BaseModel):
    source_kind: TextExtractSourceKind = "download"
    source_ref: str = Field(min_length=1, max_length=1024)
    # 「重新提取」：先删掉这条素材的旧文本再重跑，而不是命中幂等直接返回
    force: bool = False


class TextExtractTasksResponse(BaseModel):
    tasks: List[TextExtractTask] = Field(default_factory=list)


class TextExtractFileResponse(BaseModel):
    path: str
    content: str
    char_count: int = 0
    paragraphs: int = 0
    # 当前读到的是 AI 校对本（``<stem>.校对.txt``）
    polished: bool = False


class TextPolishRequest(BaseModel):
    source_kind: TextExtractSourceKind = "download"
    source_ref: str = Field(min_length=1, max_length=1024)


class TextPolishDiff(BaseModel):
    """一处改动：``before`` → ``after``，前后各带一点原文上下文。"""

    before: str = ""
    after: str = ""
    prefix: str = ""
    suffix: str = ""


class TextPolishResponse(BaseModel):
    original: str
    content: str
    changed: int = 0
    # 逐处差异，供前端在面板内列出；长稿最多 MAX_DIFFS 条
    diffs: List[TextPolishDiff] = Field(default_factory=list)
    # 原文疑似歌词：前端额外提示「押韵/生僻字可能被改成常见词」
    lyrics: bool = False
    # 校验未通过、保留原文的段数
    skipped: int = 0
    provider: str = ""
    model: str = ""


class TextPolishApplyRequest(BaseModel):
    source_kind: TextExtractSourceKind = "download"
    source_ref: str = Field(min_length=1, max_length=1024)
    content: str = Field(min_length=1)
