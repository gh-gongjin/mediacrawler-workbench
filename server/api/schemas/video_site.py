# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频站整理接口的数据结构。"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

VideoSitePlatformId = Literal[
    "qq", "youku", "iqiyi", "mgtv", "migu", "sohu", "bili", "hongguo"
]
VideoSiteQualityId = Literal["best", "1080p", "720p", "480p"]


class VideoSiteSearchRequest(BaseModel):
    platform: VideoSitePlatformId
    keyword: str = Field(min_length=1, max_length=100)
    page: int = Field(default=1, ge=1, le=20)


class VideoSiteSearchAllRequest(BaseModel):
    keyword: str = Field(min_length=1, max_length=100)
    page: int = Field(default=1, ge=1, le=20)
    platforms: Optional[List[VideoSitePlatformId]] = None


class VideoSiteItem(BaseModel):
    """搜索结果里的一部作品。"""

    id: str
    platform: str
    title: str
    subtitle: str = ""
    cover: str = ""
    description: str = ""
    episode_total: int = 0
    source: str = ""
    url: str = ""


class VideoSiteSearchResponse(BaseModel):
    platform: str
    keyword: str
    page: int
    items: List[VideoSiteItem] = Field(default_factory=list)
    total: int = 0
    notice: str = ""


class VideoSitePlatformSearchResult(BaseModel):
    platform: str
    platform_name: str
    items: List[VideoSiteItem] = Field(default_factory=list)
    total: int = 0
    notice: str = ""
    error: str = ""


class VideoSiteSearchAllResponse(BaseModel):
    keyword: str
    page: int
    results: List[VideoSitePlatformSearchResult] = Field(default_factory=list)


class VideoSiteResolveLinkRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    platform: Optional[str] = None


class VideoSiteResolveLinkResponse(BaseModel):
    item: VideoSiteItem


class VideoSiteEpisodesRequest(BaseModel):
    platform: VideoSitePlatformId
    item_id: str = Field(min_length=1, max_length=512)


class VideoSiteEpisode(BaseModel):
    """一集。url 是可直接交给下载引擎的播放页地址。

    label 是集号标签（如「第2话」），平台标题里没带集数时用它拼出成品文件名。
    tvid 与 vid 是爱奇艺的剧集标识，播放页读不出分片时靠它们换播放清单。
    member 标出这一集是会员内容，未登录时只能拿到试看片段。
    """

    index: int
    title: str
    name: str = ""
    label: str = ""
    url: str = ""
    duration: int = 0
    cover: str = ""
    tvid: str = ""
    vid: str = ""
    member: bool = False


class VideoSiteEpisodesResponse(BaseModel):
    platform: str
    item_id: str
    title: str = ""
    episodes: List[VideoSiteEpisode] = Field(default_factory=list)
    total: int = 0
    notice: str = ""
    downloaded_indexes: List[int] = Field(default_factory=list)


class VideoSiteDownloadRequest(BaseModel):
    platform: VideoSitePlatformId
    item_id: str = Field(min_length=1, max_length=512)
    indexes: List[int] = Field(default_factory=list)
    quality: VideoSiteQualityId = "720p"
    concurrency: int = Field(default=1, ge=1, le=3)


class VideoSiteWatchlistAddRequest(BaseModel):
    platform: VideoSitePlatformId
    item_id: str = Field(min_length=1, max_length=512)
    title: str = Field(default="", max_length=200)
    cover: str = Field(default="", max_length=1024)
    quality: VideoSiteQualityId = "720p"
    auto_download: bool = True


class VideoSiteWatchlistItem(BaseModel):
    id: str
    platform: str
    platform_name: str = ""
    item_id: str
    title: str
    cover: str = ""
    quality: VideoSiteQualityId = "720p"
    auto_download: bool = True
    last_episode_index: int = 0
    last_episode_total: int = 0
    updated_at: str = ""


class VideoSiteWatchlistResponse(BaseModel):
    items: List[VideoSiteWatchlistItem] = Field(default_factory=list)


class VideoSiteWatchlistCheckResponse(BaseModel):
    checked: int = 0
    updated: int = 0
    enqueued_tasks: List[str] = Field(default_factory=list)
    items: List[VideoSiteWatchlistItem] = Field(default_factory=list)


class VideoSiteDownloadItem(BaseModel):
    index: int
    title: str
    status: Literal[
        "pending", "running", "merging", "paused", "completed", "failed", "canceled"
    ] = "pending"
    job_id: str = ""
    error: str = ""
    path: str = ""
    quality: str = ""
    size: int = 0
    downloaded: int = 0
    progress: Optional[int] = None
    # 由下载轮询按两次读数之差算出的每秒字节数，结束清零
    speed: int = 0
    # 本集开始/结束时间（本地时间字符串），未开始或旧记录为空
    started_at: str = ""
    finished_at: str = ""
    # 开始到结束的秒数，运行中按当前时间算
    elapsed: int = 0


class VideoSiteDownloadTask(BaseModel):
    id: str
    platform: str
    item_id: str = ""
    title: str
    status: Literal["running", "paused", "completed", "failed", "canceled"] = "running"
    total: int = 0
    finished: int = 0
    failed: int = 0
    items: List[VideoSiteDownloadItem] = Field(default_factory=list)
    created_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    # 任务开始到结束的秒数；运行中按当前时间算，尚未开始的为 0
    elapsed: int = 0
    notice: str = ""
    quality: str = "720p"
    concurrency: int = 1


class VideoSiteDownloadTasksResponse(BaseModel):
    tasks: List[VideoSiteDownloadTask] = Field(default_factory=list)
