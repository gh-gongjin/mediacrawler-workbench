# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布接口的数据结构：平台/通道清单与可发布作品。"""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class PublishVisibility(BaseModel):
    code: str
    label: str
    hint: str = ""


class PublishFieldOption(BaseModel):
    value: str
    label: str


class PublishFieldSpec(BaseModel):
    key: str
    label: str
    kind: str = "text"
    required: bool = False
    options: List[PublishFieldOption] = Field(default_factory=list)
    hint: str = ""


class PublishChannelCapabilities(BaseModel):
    scheduled: bool = False
    cover: bool = False
    playlist: bool = False
    subtitles: bool = False
    resumable: bool = False
    progress: bool = False
    # 零配置：Studio 通道直接复用采集登录态，不需要用户建 Cloud 项目
    zero_config: bool = False


class PublishQuota(BaseModel):
    """上传配额。api_v3 用独立 Video Uploads 桶（100 次/天），其它通道 limit=0。"""

    used: int = 0
    limit: int = 0
    reset_at: str = ""


class PublishAuthorization(BaseModel):
    """通道授权状态。凭据只回掩码，client_secret / token / Cookie 原值一律不下发。

    ``client_id`` 例外：它本身就是公开值（写在 OAuth 授权链接里），回原值是为了
    让发布设置能回填输入框，避免用户看到空框以为上次保存的凭据丢了。
    """

    platform: str = ""
    source: str = ""
    configured: bool = False
    state: str = "missing"
    label: str = ""
    note: str = ""
    authorized: bool = False
    account_name: str = ""
    checked_at: str = ""
    masked_client_id: str = ""
    client_id: str = ""
    scope: str = ""
    token_state: str = ""
    quota: PublishQuota = Field(default_factory=PublishQuota)


class PublishAuthStatus(BaseModel):
    platform: str = ""
    configured: bool = False
    state: str = "missing"
    label: str = "未登录"
    account_name: str = ""
    checked_at: str = ""
    note: str = ""


class PublishChannel(BaseModel):
    code: str
    name: str
    label: str = ""
    implemented: bool = False
    ready: bool = False
    reason: str = ""
    # 采集登录快照，兼容「去平台配置」的落点；与 authorization 是两回事
    auth: PublishAuthStatus = Field(default_factory=PublishAuthStatus)
    capabilities: PublishChannelCapabilities = Field(
        default_factory=PublishChannelCapabilities
    )
    # 该通道真正支持的可见性码（Studio 没有「公开」）；前端据此禁用选项
    visibilities: List[str] = Field(default_factory=list)
    credential_source: str = ""
    authorized: bool = False
    authorization: PublishAuthorization = Field(default_factory=PublishAuthorization)
    quota: PublishQuota = Field(default_factory=PublishQuota)
    default: bool = False


class PublishPlatform(BaseModel):
    code: str
    name: str
    group: str = "domestic"
    planned: bool = False
    available: bool = False
    default_visibility: str = ""
    visibilities: List[PublishVisibility] = Field(default_factory=list)
    fields: List[PublishFieldSpec] = Field(default_factory=list)
    channels: List[PublishChannel] = Field(default_factory=list)
    auth: Optional[PublishAuthStatus] = None
    publish_ready: bool = False
    unavailable_reason: str = ""


class PublishPlatformListResponse(BaseModel):
    platforms: List[PublishPlatform] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)
    implemented_channels: int = 0
    notice: str = ""


class PublishWork(BaseModel):
    id: str
    title: str
    author: str = ""
    source: str = "other"
    platform_label: str = ""
    path: str = ""
    size: int = 0
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    vcodec: str = ""
    has_audio: bool = False
    has_subtitle: bool = False
    subtitle_langs: List[str] = Field(default_factory=list)
    cover: str = ""
    thumb_url: str = ""
    ready: bool = True
    # 画幅与时长档位：未探测时为空串，探测后由 ffprobe 结果填上
    ratio: str = ""          # tall | wide | square | ""
    duration_bucket: str = ""  # s | m | l | ""
    probed: bool = False
    # 已成功发布过几次；>0 的条目默认不进「待发布」列表
    published: bool = False
    published_count: int = 0


class PublishWorkListResponse(BaseModel):
    items: List[PublishWork] = Field(default_factory=list)
    # 过滤后的总数，不受分页影响，前端据此显示「共 N 条」
    total: int = 0
    counts: dict = Field(default_factory=dict)
    # 本页从第几条开始；has_more 为真时前端可以继续翻页
    offset: int = 0
    has_more: bool = False


# --- 发布授权（M1；docs/14 §5）-------------------------------------------


class YoutubeClientRequest(BaseModel):
    """用户自建 Google Cloud 项目的 OAuth 客户端（桌面应用类型）。"""

    client_id: str = Field(..., min_length=1, max_length=512)
    client_secret: str = Field(..., min_length=1, max_length=512)


class OkResponse(BaseModel):
    ok: bool = True
    masked_client_id: str = ""


class OAuthStartResponse(BaseModel):
    """系统浏览器授权入口；回调在独立 loopback server，不在 /api 下。"""

    auth_url: str
    state: str
    expires_at: str = ""
    port: int = 0
    redirect_uri: str = ""


class OAuthStatusResponse(BaseModel):
    """前端轮询授权会话；只回状态，不回 code / verifier / token。"""

    status: str = "idle"
    message: str = ""
    state: str = ""
    account_name: str = ""
    expires_at: str = ""
    port: int = 0
    auth_url: str = ""


class PublishAuthStatusResponse(BaseModel):
    """发布设置页与发布页共用的逐通道授权状态。"""

    youtube: Dict[str, PublishAuthorization] = Field(default_factory=dict)
    bilibili: PublishAuthorization = Field(default_factory=PublishAuthorization)
    douyin: PublishAuthorization = Field(default_factory=PublishAuthorization)
    oauth: OAuthStatusResponse = Field(default_factory=OAuthStatusResponse)


class BilibiliCookiesRequest(BaseModel):
    """投稿 Cookie 串；必须同时含 SESSDATA 与 bili_jct 才算可用。"""

    cookies: str = Field(..., min_length=1, max_length=20000)


class BilibiliSaveResponse(BaseModel):
    ok: bool = False
    authorization: PublishAuthorization = Field(default_factory=PublishAuthorization)


class RevokeResponse(BaseModel):
    ok: bool = True
    authorization: PublishAuthorization = Field(default_factory=PublishAuthorization)


# --- 发布任务（M3；docs/14 §5/§6）---------------------------------------


class PublishTaskCreate(BaseModel):
    """一次发布请求：多平台拆 N 条任务，youtube 只走一条通道。"""

    work_id: str = Field(..., min_length=1, max_length=512)
    platforms: List[str] = Field(default_factory=list)
    # 平台码 → 通道码，如 {"youtube": "api_v3", "bilibili": "bili_studio"}
    channels: Dict[str, str] = Field(default_factory=dict)
    # 平台码 → 可见性码，如 {"youtube": "public"}；缺省按平台默认（YouTube 私密）
    visibilities: Dict[str, str] = Field(default_factory=dict)
    title: str = ""
    description: str = ""
    tags: List[str] = Field(default_factory=list)
    platform_fields: dict = Field(default_factory=dict)
    subtitle_paths: Dict[str, str] = Field(default_factory=dict)
    account_id: str = ""
    duration: float = 0.0
    options: dict = Field(default_factory=dict)
    scheduled_at: str = ""


class PublishTask(BaseModel):
    id: str
    work_id: str = ""
    title: str = ""
    platform: str = ""
    platform_name: str = ""
    channel: str = ""
    channel_label: str = ""
    capability_snapshot: dict = Field(default_factory=dict)
    requested_visibility: str = ""
    actual_visibility: str = "unknown"
    platform_item_id: str = ""
    platform_url: str = ""
    warnings: List[str] = Field(default_factory=list)
    verified: bool = False
    status: str = "queued"
    stage: str = ""
    progress: float = 0.0
    error: str = ""
    retry_count: int = 0
    created_at: str = ""
    finished_at: str = ""
    scheduled_at: str = ""


class PublishTaskCreateResponse(BaseModel):
    task_ids: List[str] = Field(default_factory=list)
    tasks: List[PublishTask] = Field(default_factory=list)
    duplicates: List[PublishTask] = Field(default_factory=list)


class PublishTaskListResponse(BaseModel):
    items: List[PublishTask] = Field(default_factory=list)
    total: int = 0
    counts: dict = Field(default_factory=dict)


class PublishTaskDeleteResponse(BaseModel):
    ok: bool = True
    id: str = ""


class PublishTitleSuggestRequest(BaseModel):
    """标题美化请求：标题必填，描述只作为理解内容的上下文。

    输入允许是采集来的原始长标题（常带一长串话题标签），上限放宽到 300；
    候选输出仍由 service 层截到 100 字符，与各平台标题上限对齐。
    """

    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=1200)
    platform: str = Field(default="", max_length=32)


class PublishTitleSuggestion(BaseModel):
    title: str
    style: str = "候选"
    reason: str = ""


class PublishTitleSuggestResponse(BaseModel):
    items: List[PublishTitleSuggestion] = Field(default_factory=list)
    used_ai: bool = False
    note: str = ""
