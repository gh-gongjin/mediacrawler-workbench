# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""OBS Studio 联动请求与响应模型。"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ObsSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    host: Optional[str] = Field(default=None, min_length=1, max_length=128)
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    password: Optional[str] = Field(default=None, max_length=256)
    auto_import_recordings: Optional[bool] = None
    danmaku_replay_enabled: Optional[bool] = None
    danmaku_replay_threshold: Optional[int] = Field(default=None, ge=3, le=500)
    danmaku_replay_keywords: Optional[list[str]] = None
    danmaku_replay_cooldown_sec: Optional[int] = Field(default=None, ge=10, le=3600)


class ObsActionRequest(BaseModel):
    action: Literal["start", "stop"]


class ObsReplayActionRequest(BaseModel):
    action: Literal["start", "stop", "save"]


class ObsSceneRequest(BaseModel):
    scene_name: str = Field(..., min_length=1, max_length=200)


class ObsLyricsOverlayUpdate(BaseModel):
    playing: bool = False
    title: str = ""
    artist: str = ""
    current_time: float = 0.0
    line_text: str = ""
    line_trans: str = ""
    line_roma: str = ""
    next_text: str = ""
    lines: list[dict[str, Any]] = Field(default_factory=list)
