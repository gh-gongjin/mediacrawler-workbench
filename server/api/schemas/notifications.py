# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class NotificationAction(BaseModel):
    kind: str
    ref: str = ""


class NotificationItem(BaseModel):
    id: str
    type: str
    category: str
    level: str
    created_at: str
    title_key: str
    title_params: Dict[str, Any] = Field(default_factory=dict)
    body_key: str = ""
    body_params: Dict[str, Any] = Field(default_factory=dict)
    detail: str = ""
    dedupe_key: str = ""
    action: Optional[NotificationAction] = None
    origin: str = "auto"
    toast: bool = True
    read: bool = False


class NotificationListResponse(BaseModel):
    items: List[NotificationItem]
    unread_count: int = 0
    unread_counts: Dict[str, int] = Field(default_factory=dict)
    last_id: Optional[str] = None
    has_more: bool = False


class NotificationReadRequest(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=500)


class NotificationReadResponse(BaseModel):
    unread_count: int = 0
    unread_counts: Dict[str, int] = Field(default_factory=dict)
