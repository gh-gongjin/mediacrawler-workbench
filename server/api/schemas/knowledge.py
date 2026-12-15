# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Schemas for the knowledge-base endpoints (``/api/kb``)."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

KBPlatform = Literal["dy", "xhs", "bili", "zhihu"]
KBScope = Literal["all", "since90", "latest100", "custom"]
PoolStatus = Literal["todo", "doing", "done"]

CUSTOM_DAYS_MAX = 3650
CUSTOM_COUNT_MAX = 10000


class CreatorAddRequest(BaseModel):
    platform: KBPlatform
    url: str = ""
    creator_id: str = ""
    nickname: str = ""
    scope: KBScope = "all"
    custom_days: Optional[int] = Field(default=None, ge=1, le=CUSTOM_DAYS_MAX)
    custom_count: Optional[int] = Field(default=None, ge=1, le=CUSTOM_COUNT_MAX)


class CreatorSearchRequest(BaseModel):
    platform: KBPlatform
    q: str = Field(min_length=1, max_length=60)


class CreatorSyncRequest(BaseModel):
    scope: Optional[KBScope] = None
    custom_days: Optional[int] = Field(default=None, ge=1, le=CUSTOM_DAYS_MAX)
    custom_count: Optional[int] = Field(default=None, ge=1, le=CUSTOM_COUNT_MAX)


class PoolCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    creator: str = ""
    platform: str = ""
    score: Optional[int] = None
    refs: List[Dict[str, Any]] = Field(default_factory=list)
    hook: str = ""
    status: PoolStatus = "todo"


class PoolPatchRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    hook: Optional[str] = None
    score: Optional[int] = None
    status: Optional[PoolStatus] = None


class ScriptGenerateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    hook: str = ""
    steps: List[str] = Field(default_factory=list)
    duration_sec: int = Field(default=60, ge=15, le=300)


class ScriptGenerateResponse(BaseModel):
    script: str
