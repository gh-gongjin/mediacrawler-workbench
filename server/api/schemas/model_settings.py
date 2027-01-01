# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""全局模型服务设置的数据结构。

所有走大模型的本地功能共用同一份连接配置；``providers`` 是内置的服务商预设，
只用于前端切换默认地址与模型，不限制用户改成任意兼容接口。``group`` 决定
前端分行展示，``protocol`` 标明该家走 OpenAI 兼容还是 Claude Messages 协议。
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class ModelProvider(BaseModel):
    id: str
    label: str
    group: str = "local"
    base_url: str = ""
    model: str = ""
    protocol: str = "openai"


class SavedModelItem(BaseModel):
    id: str
    label: str = ""
    provider: str = "deepseek"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    has_api_key: bool = False
    is_active: bool = False


class SavedModelUpsertRequest(BaseModel):
    id: Optional[str] = None
    label: str = Field(default="", max_length=120)
    provider: str = "deepseek"
    base_url: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=200)
    api_key: str = Field(default="", max_length=500)
    activate: bool = False


class ModelSettings(BaseModel):
    provider: str = "deepseek"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    configured: bool = False
    providers: List[ModelProvider] = Field(default_factory=list)
    saved_models: List[SavedModelItem] = Field(default_factory=list)


class ModelSettingsUpdate(BaseModel):
    provider: str = "deepseek"
    base_url: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=200)
    api_key: str = Field(default="", max_length=500)


class ModelSettingsTestRequest(BaseModel):
    provider: Optional[str] = None
    base_url: Optional[str] = Field(default=None, max_length=500)
    model: Optional[str] = Field(default=None, max_length=200)
    api_key: Optional[str] = Field(default=None, max_length=500)


class ModelSettingsTestResponse(BaseModel):
    ok: bool = False
    message: str = ""
    detail: str = ""
    latency_ms: int = 0
    model: str = ""
