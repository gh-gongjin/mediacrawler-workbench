# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""电子书书架、阅读器与下载模块的 Pydantic 模型定义。"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


EbookFormat = Literal["epub", "pdf", "txt", "md"]
EbookSourceType = Literal["local", "url", "opds", "pan"]


class EbookProgressUpdate(BaseModel):
    cfi: Optional[str] = Field(default=None, max_length=512)
    page: Optional[int] = Field(default=None, ge=1)
    scroll_offset: Optional[float] = Field(default=None, ge=0)
    percent: float = Field(default=0.0, ge=0.0, le=100.0)


class EbookUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=300)
    author: Optional[str] = Field(default=None, max_length=200)
    publisher: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    tags: Optional[List[str]] = None


class EbookBookmarkCreate(BaseModel):
    location: str = Field(..., min_length=1, max_length=512)
    label: Optional[str] = Field(default="", max_length=200)
    excerpt: Optional[str] = Field(default="", max_length=2000)
    note: Optional[str] = Field(default="", max_length=2000)
    color: Optional[str] = Field(default="amber", max_length=32)


class EbookScanRequest(BaseModel):
    directory: str = Field(..., min_length=1, max_length=1024)
    recursive: bool = True


class EbookUrlDownloadRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    title: Optional[str] = Field(default=None, max_length=300)
    author: Optional[str] = Field(default=None, max_length=200)
    cover_url: Optional[str] = Field(default=None, max_length=2048)
    source_type: Literal["url", "opds"] = "url"


class OpdsSourceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=1, max_length=2048)
    username: Optional[str] = Field(default=None, max_length=200)
    password: Optional[str] = Field(default=None, max_length=200)


class OpdsBrowseResponse(BaseModel):
    title: str
    url: str
    entries: List[Dict[str, Any]]
    links: Dict[str, str]


class EbookTranslateRequest(BaseModel):
    texts: List[str] = Field(..., min_length=1, max_length=60)
    source_lang: str = Field(default="auto", max_length=16)
    target_lang: str = Field(default="zh", max_length=16)
    engine: Literal["auto", "m2m100", "llm"] = "auto"
    glossary: Optional[Dict[str, str]] = None


class EbookBilingualExportRequest(BaseModel):
    source_lang: str = Field(default="auto", max_length=16)
    target_lang: str = Field(default="zh", max_length=16)
    engine: Literal["auto", "m2m100", "llm"] = "auto"
    auto_ingest: bool = True
    glossary: Optional[Dict[str, str]] = None


class EbookAiSummaryRequest(BaseModel):
    mode: Literal["page", "book"] = "page"
    content: str = Field(default="", max_length=20000)


class EbookAiAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    history: Optional[List[Dict[str, str]]] = None
