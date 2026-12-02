# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from enum import Enum
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class HotSourceStatus(str, Enum):
    """热榜数据源的可用状态"""

    OK = "ok"
    LOGIN_REQUIRED = "login_required"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


class HotItem(BaseModel):
    """热榜中的一条趋势条目。keyword 走关键词搜索，content 走指定作品采集。"""

    id: str
    platform: str
    rank: int
    title: str
    url: str = ""
    heat: Optional[int] = None
    heat_label: str = ""
    trend: Literal["up", "down", "new", "flat"] = "flat"
    trend_delta: Optional[int] = None
    kind: Literal["keyword", "content"] = "keyword"
    content_id: Optional[str] = None
    cover: Optional[str] = None
    author: Optional[str] = None
    fetched_at: int


class HotSource(BaseModel):
    """单个平台数据源的抓取结果，失败只影响本平台。"""

    platform: str
    status: HotSourceStatus = HotSourceStatus.OK
    fetched_at: Optional[int] = None
    error: Optional[str] = None


class HotListResponse(BaseModel):
    items: List[HotItem] = Field(default_factory=list)
    sources: List[HotSource] = Field(default_factory=list)
    cached: bool = False
