# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘分享解析与下载接口的数据结构。"""

from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field

from .link_download import LinkDownloadJob


class PanParseRequest(BaseModel):
    # 整段分享文案也允许：提取码常和链接粘在一起
    url: str = Field(min_length=1, max_length=4096)
    code: str = Field(default="", max_length=16)


class PanFileNode(BaseModel):
    fid: str
    name: str
    is_dir: bool = False
    size: int = 0
    token: str = ""
    updated_at: int = 0
    children: List["PanFileNode"] = Field(default_factory=list)


class PanShareResponse(BaseModel):
    parse_id: str
    provider: str
    provider_name: str
    platform: str
    title: str
    file_count: int
    total_size: int
    truncated: bool = False
    files: List[PanFileNode] = Field(default_factory=list)
    notice: str = ""


class PanDownloadRequest(BaseModel):
    parse_id: str = Field(min_length=1, max_length=64)
    fids: List[str] = Field(min_length=1, max_length=500)


class PanDownloadResponse(BaseModel):
    jobs: List[LinkDownloadJob] = Field(default_factory=list)
