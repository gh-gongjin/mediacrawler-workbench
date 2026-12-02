# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Schemas for the favorite-creator auto tracking service."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from .crawler import CreatorFavoriteOrderItem


class PlatformTrackingSettings(BaseModel):
    """Per-platform interval, batch size and side switches"""

    interval_hours: Literal[3, 6, 12, 24] = 6
    per_creator: int = Field(default=15, ge=1, le=200)
    comments_enabled: bool = False
    comments_count: int = Field(default=10, ge=1, le=1000)
    media_enabled: bool = True


class AutoTrackingSettings(BaseModel):
    """User-chosen tracking defaults

    Flat fields mirror the douyin shard so old desktop clients keep working;
    new clients read and write ``per_platform``.
    """

    enabled: bool = False
    interval_hours: Literal[3, 6, 12, 24] = 6
    per_creator: int = Field(default=15, ge=1, le=200)
    comments_enabled: bool = False
    comments_count: int = Field(default=10, ge=1, le=1000)
    media_enabled: bool = True
    per_platform: dict[str, PlatformTrackingSettings] = Field(default_factory=dict)


class TrackedCreator(BaseModel):
    """One selected creator, enriched with favorites metadata"""

    platform: str = "dy"
    creator_id: str
    nickname: str = ""
    unique_id: str = ""
    avatar: str = ""


class AutoTrackingCurrent(TrackedCreator):
    """The creator whose crawl is running right now"""

    run_id: str = ""
    started_at: float = 0


class AutoTrackingFailure(BaseModel):
    """Last automation failure for one creator"""

    reason: Literal[
        "risk_control", "unavailable", "error", "login_required", "interrupted"
    ]
    detail: str = ""
    at: float = 0


class AutoTrackingPlatformPause(BaseModel):
    """One platform paused by login loss or repeated risk control"""

    reason: Literal["login_required", "risk_control"] = "login_required"
    detail: str = ""
    until: float = 0


class AutoTrackingRiskBackoff(BaseModel):
    """Consecutive risk-control strikes of one platform"""

    strikes: int = 0
    until: float = 0


class AutoTrackingRuntime(BaseModel):
    """Live scheduler state"""

    last_run_at: float = 0
    next_run_at: float = 0
    next_run_at_by_platform: dict[str, float] = Field(default_factory=dict)
    cycle_active: bool = False
    cycle_total: int = 0
    cycle_done: int = 0
    current: Optional[AutoTrackingCurrent] = None
    queue: list[TrackedCreator] = Field(default_factory=list)
    failures: dict[str, AutoTrackingFailure] = Field(default_factory=dict)
    login_paused: bool = False
    platform_paused: dict[str, AutoTrackingPlatformPause] = Field(default_factory=dict)
    risk_backoff: dict[str, AutoTrackingRiskBackoff] = Field(default_factory=dict)


class AutoTrackingState(BaseModel):
    """Settings, selection and runtime in one payload"""

    settings: AutoTrackingSettings
    creators: list[TrackedCreator] = Field(default_factory=list)
    runtime: AutoTrackingRuntime


class AutoTrackingUpdate(BaseModel):
    """Save one platform shard (or every shard when scope is "all")"""

    settings: AutoTrackingSettings
    creators: list[CreatorFavoriteOrderItem] = Field(default_factory=list)
    # "all" replaces every platform; a platform id replaces that shard only.
    # Legacy clients send no scope and no per_platform, which means douyin.
    platform_scope: Optional[str] = None
