# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘分享解析与下载接口的数据结构。"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field

from .link_download import LinkDownloadJob


class PanParseRequest(BaseModel):
    # 整段分享文案也允许：提取码常和链接粘在一起
    url: str = Field(min_length=1, max_length=4096)
    code: str = Field(default="", max_length=16)
    lazy: bool = Field(default=False)


class PanFileNode(BaseModel):
    fid: str
    name: str
    is_dir: bool = False
    size: int = 0
    token: str = ""
    updated_at: int = 0
    children: List["PanFileNode"] = Field(default_factory=list)
    children_loaded: bool = True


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


class PanChildrenResponse(BaseModel):
    parse_id: str
    fid: str
    children: List[PanFileNode] = Field(default_factory=list)


class PanHistoryEntry(BaseModel):
    id: str
    provider: str
    provider_name: str
    url: str
    code: str = ""
    title: str = ""
    file_count: int = 0
    total_size: int = 0
    parsed_at: float = 0.0


class PanHistoryResponse(BaseModel):
    items: List[PanHistoryEntry] = Field(default_factory=list)


class PanJobsBatchRequest(BaseModel):
    action: str = Field(pattern="^(pause_all|resume_all|retry_failed|clear_finished)$")


class PanJobsBatchResponse(BaseModel):
    action: str
    affected: int = 0


class PanSettingsResponse(BaseModel):
    include_date_dir: bool = True
    custom_dir: str = ""
    auto_extract_archive: bool = False
    auto_clean_archive: bool = False


class PanSettingsUpdateRequest(BaseModel):
    include_date_dir: Optional[bool] = None
    custom_dir: Optional[str] = None
    auto_extract_archive: Optional[bool] = None
    auto_clean_archive: Optional[bool] = None


class PanDriveFilesResponse(BaseModel):
    provider: str
    pdir_fid: str
    files: List[PanFileNode] = Field(default_factory=list)


class PanSaveRequest(BaseModel):
    parse_id: str = Field(min_length=1, max_length=64)
    fids: List[str] = Field(min_length=1, max_length=500)
    target_dir_fid: str = Field(default="0")


class PanSaveResponse(BaseModel):
    saved: int = 0
    target_dir_fid: str = "0"


class PanSubscriptionCreateRequest(BaseModel):
    url: str = Field(min_length=1, max_length=4096)
    code: str = Field(default="", max_length=16)
    title: str = Field(default="", max_length=160)


class PanSubscriptionEntry(BaseModel):
    id: str
    provider: str
    provider_name: str
    url: str
    code: str = ""
    title: str = ""
    known_count: int = 0
    last_synced_at: float = 0.0
    last_added: int = 0
    created_at: float = 0.0


class PanSubscriptionsResponse(BaseModel):
    items: List[PanSubscriptionEntry] = Field(default_factory=list)


class PanSubscriptionSyncResponse(BaseModel):
    subscription: PanSubscriptionEntry
    added: int = 0
    jobs: List[LinkDownloadJob] = Field(default_factory=list)


class PanExtractRequest(BaseModel):
    job_id: str = Field(min_length=1, max_length=64)
    clean_source: bool = False


class PanExtractResponse(BaseModel):
    extracted_dir: str
    files: int = 0
