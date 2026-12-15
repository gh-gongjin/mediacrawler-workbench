# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""链接下载接口的数据结构。"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

OptionSource = Literal["ytdlp", "direct", "stream"]


class LinkParseRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class LinkBrowserRequest(BaseModel):
    url: str = Field(default="", max_length=2048)


class LinkOption(BaseModel):
    id: str
    label: str
    format: str = ""
    codec: str = ""
    size: Optional[int] = None
    height: Optional[int] = None
    source: OptionSource


class SniffedMedia(BaseModel):
    id: str
    url: str
    name: str
    kind: Literal["direct", "stream"]
    label: str
    format: str = ""
    merge: bool = False
    size: Optional[int] = None
    # 抖音这类站点的播放器把画面和声音拆成两条轨下发：视频项带上配套音轨地址，
    # 下载完成后由 ffmpeg 合流，成品才不会是一段静音的片子。
    audio_url: str = ""


class LinkParseResponse(BaseModel):
    parse_id: str
    url: str
    source: Literal["ytdlp", "sniff", "gallery"]
    title: str
    site: str
    duration: Optional[int] = None
    thumbnail: str = ""
    options: List[LinkOption] = Field(default_factory=list)
    sniffed: List[SniffedMedia] = Field(default_factory=list)
    notice: str = ""
    elapsed: float = 0.0
    save_dir: str = "data/downloads/"


class LinkDownloadStartRequest(BaseModel):
    parse_id: str = Field(min_length=1, max_length=64)
    option_id: str = Field(min_length=1, max_length=512)


class LinkDownloadJob(BaseModel):
    id: str
    title: str
    filename: str
    path: str
    quality: str
    source: str
    entry: Literal["web", "video", "pan"] = "web"
    # 采集结果按来源分页签：手机分享的作品虽然走下载通道（entry=web），
    # 也要算自媒体，不能同时在「网页」里重复出现
    catalog: Literal["social", "video", "web", "pan"] = "web"
    status: Literal[
        "queued",
        "downloading",
        "merging",
        "paused",
        "completed",
        "failed",
        "canceled",
        "rejected",
    ]
    size: Optional[int] = None
    downloaded: int = 0
    progress: Optional[int] = None
    error: Optional[str] = None
    # 下载过程可观测字段：旧客户端忽略即可，均为可选/有默认值
    phase: Optional[
        Literal["parsing", "downloading", "merging", "verifying", "done", "failed"]
    ] = None
    speed_bps: int = 0
    eta_seconds: Optional[int] = None
    track_index: Optional[int] = None
    track_total: Optional[int] = None
    track_label: str = ""
    error_code: Optional[str] = None
    # 详情抽屉用：实际下载通道与当前站点分片并发
    download_mode: str = ""
    fragment_concurrency: Optional[int] = None
    url: str = ""
    # 展示用平台名（优酷 / 抖音…）；普通网页为空，客户端回退域名
    platform: str = ""
    media_url: str = ""
    thumbnail: str = ""
    group_id: Optional[str] = None
    created_at: str
    finished_at: Optional[str] = None
    queued_at: Optional[str] = None
    queue_position: Optional[int] = None
    attempts: int = 0
    manual: bool = False
    task_dismissed: bool = False


class LinkDownloadJobsResponse(BaseModel):
    jobs: List[LinkDownloadJob]
    save_dir: str = "data/downloads/"


class ExtensionMediaItem(BaseModel):
    """浏览器扩展从页面里抓到的媒体资源。"""

    url: str = Field(min_length=8, max_length=4096)
    name: str = Field(default="", max_length=255)
    size: Optional[int] = None
    mime: str = Field(default="", max_length=128)
    kind: Literal["direct", "stream"] = "direct"
    audio_url: str = Field(default="", max_length=4096)


class ExtensionSubmitRequest(BaseModel):
    items: List[ExtensionMediaItem] = Field(default_factory=list)
    page_url: str = Field(default="", max_length=4096)
    title: str = Field(default="", max_length=255)
    user_agent: str = Field(default="", max_length=512)
    # chrome.cookies 导出的 {name, value, domain, path} 列表，服务端只做筛选转发
    cookies: List[Dict[str, Any]] = Field(default_factory=list)


class ExtensionSubmitResponse(BaseModel):
    jobs: List[LinkDownloadJob] = Field(default_factory=list)


class ExtensionParseRequest(BaseModel):
    page_url: str = Field(min_length=1, max_length=4096)
    title: str = Field(default="", max_length=255)


class ExtensionStartRequest(BaseModel):
    parse_id: str = Field(min_length=1, max_length=64)
    option_id: str = Field(min_length=1, max_length=512)


class ExtensionInfoResponse(BaseModel):
    ok: bool = True
    app: str = ""
    version: str = ""
    download_dir: str = "data/downloads/"


class DownloadSettings(BaseModel):
    concurrency: int = 3
    queue_capacity: int = 20
    same_site: int = 0
    priority_manual: bool = True
    queue_timeout_minutes: int = 0
    retry: int = 1
    history_limit: int = 500
    # 按站点限速反馈自动调整分片并发（默认关，行为与旧版一致）
    adaptive_concurrency: bool = False
    # 单个直链文件的同时连接数；1 = 旧的单连接流式下载
    direct_connections: int = 4
    # 媒体下载代理地址；空 = 跟随环境变量 / Windows 系统代理
    proxy: str = ""


class DownloadSettingsResponse(DownloadSettings):
    paused: bool = False


class DownloadQueuePauseRequest(BaseModel):
    paused: bool


class DownloadQueueStats(BaseModel):
    running: int = 0
    queued: int = 0
    concurrency: int = 3
    capacity: int = 20
    same_site: int = 0
    rejected_today: int = 0


class DownloadQueueResponse(BaseModel):
    settings: DownloadSettings
    paused: bool = False
    running: List[LinkDownloadJob] = Field(default_factory=list)
    queued: List[LinkDownloadJob] = Field(default_factory=list)
    rejected: List[LinkDownloadJob] = Field(default_factory=list)
    stats: DownloadQueueStats


class LinkGroup(BaseModel):
    id: str
    name: str
    parent_id: Optional[str] = None
    # 分组归创建它的入口，视频站 / 网页 / 自媒体各看各的
    entry: Literal["web", "video", "pan", "social"] = "web"
    created_at: str = ""


class LinkGroupsResponse(BaseModel):
    groups: List[LinkGroup] = Field(default_factory=list)


class LinkGroupNameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    # 只在创建时生效（新建下级分组）；改名不会把分组挪走
    parent_id: Optional[str] = Field(default=None, max_length=64)
    # 只在创建时生效；挂在已有分组下时随上级入口
    entry: Literal["web", "video", "pan", "social"] = "web"


class LinkGroupMoveRequest(BaseModel):
    # 为空表示移到顶层（移出所有分组）
    parent_id: Optional[str] = Field(default=None, max_length=64)


class LinkJobGroupRequest(BaseModel):
    group_id: Optional[str] = Field(default=None, max_length=64)


class SocialGroupAssignRequest(BaseModel):
    """把一条自媒体素材（平台 + 作品 ID）挂进某个分组；group_id 为空表示移出分组。"""

    platform: str = Field(min_length=1, max_length=64)
    note_id: str = Field(min_length=1, max_length=128)
    group_id: Optional[str] = Field(default=None, max_length=64)


class SocialGroupMapResponse(BaseModel):
    """自媒体素材的分组归属：键是 `平台:作品ID`，值是分组 ID。"""

    assignments: Dict[str, str] = Field(default_factory=dict)


class LinkJobBatchDeleteRequest(BaseModel):
    job_ids: List[str] = Field(default_factory=list)
    delete_file: bool = False


class LinkParseErrorResponse(BaseModel):
    message: str
    detail: str = ""
