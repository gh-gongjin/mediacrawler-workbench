# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐采集接口的数据结构。"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

MusicPlatformId = Literal["qq", "soda", "netease", "kugou", "kuwo"]
MusicQualityOption = Literal["auto", "flac", "mp3_320", "mp3_128"]


class MusicPlatformInfo(BaseModel):
    id: str
    name: str
    search: bool
    login_url: str = ""
    note: str = ""


class MusicPlatformsResponse(BaseModel):
    platforms: List[MusicPlatformInfo] = Field(default_factory=list)


class MusicLoginState(BaseModel):
    logged_in: bool = False
    account: str = ""
    error: str = ""


class MusicStatusResponse(BaseModel):
    platforms: Dict[str, MusicLoginState] = Field(default_factory=dict)


class MusicLoginRequest(BaseModel):
    platform: MusicPlatformId


class MusicTrack(BaseModel):
    id: str
    songmid: str = ""
    platform: str = "qq"
    title: str
    artist: str = ""
    album: str = ""
    duration: int = 0
    vip: bool = False
    cover: str = ""
    qualities: List[str] = Field(default_factory=list)
    max_quality: str = ""
    url: str = ""
    size: int = 0
    # M1 聚合搜索：跨平台同曲折叠后的其它来源，前端行内「换源」直接消费
    candidates: List[dict] = Field(default_factory=list)
    group_key: str = ""
    match_score: float = 0


class MusicSourceState(BaseModel):
    platform: str
    status: str = "ok"
    count: int = 0
    error: str = ""


class MusicSearchResponse(BaseModel):
    platform: str
    keyword: str
    page: int = 1
    total: int = 0
    tracks: List[MusicTrack] = Field(default_factory=list)
    notice: str = ""
    # 单源搜索为空数组，聚合搜索才逐源报告成功 / 超时 / 异常
    sources: List[MusicSourceState] = Field(default_factory=list)


class MusicResolveRequest(BaseModel):
    platform: MusicPlatformId
    url: str = Field(min_length=1, max_length=2048)


class MusicResolveResponse(BaseModel):
    platform: str
    kind: str
    title: str
    artist: str = ""
    cover: str = ""
    url: str = ""
    total: int = 0
    tracks: List[MusicTrack] = Field(default_factory=list)


class MusicEnqueueRequest(BaseModel):
    platform: MusicPlatformId
    quality: MusicQualityOption = "auto"
    tracks: List[MusicTrack] = Field(default_factory=list)


class MusicJob(BaseModel):
    id: str
    platform: str
    title: str
    artist: str = ""
    album: str = ""
    quality: str = ""
    ext: str = ""
    bitrate: int = 0
    requested_quality: str = "auto"
    status: str = "waiting"
    progress: float = 0
    size: int = 0
    downloaded: int = 0
    speed: int = 0
    duration: int = 0
    path: str = ""
    has_lyrics: bool = False
    has_cover: bool = False
    error: str = ""
    created_at: str = ""
    started_at: str = ""
    finished_at: str = ""


class MusicEnqueueResponse(BaseModel):
    jobs: List[MusicJob] = Field(default_factory=list)


class MusicJobsResponse(BaseModel):
    jobs: List[MusicJob] = Field(default_factory=list)


class MusicOpenFolderRequest(BaseModel):
    path: str = ""


class MusicLibraryTrack(BaseModel):
    id: str
    platform: str = ""
    platform_label: str = ""
    title: str
    artist: str = ""
    album: str = ""
    duration: int = 0
    quality: str = ""
    ext: str = ""
    bitrate: int = 0
    size: int = 0
    path: str = ""
    media_path: str = ""
    cover: str = ""
    cover_path: str = ""
    has_cover: bool = False
    has_lyrics: bool = False
    collected_at: str = ""


class MusicLibraryGroup(BaseModel):
    artist: str
    path: str = ""
    count: int = 0
    size: int = 0
    tracks: List[MusicLibraryTrack] = Field(default_factory=list)


class MusicLibraryPlatformGroup(BaseModel):
    platform: str = ""
    platform_label: str = ""
    path: str = ""
    count: int = 0
    size: int = 0
    tracks: List[MusicLibraryTrack] = Field(default_factory=list)


class MusicLibraryResponse(BaseModel):
    total: int = 0
    size: int = 0
    groups: List[MusicLibraryGroup] = Field(default_factory=list)
    platform_groups: List[MusicLibraryPlatformGroup] = Field(default_factory=list)


class MusicLibraryDeleteRequest(BaseModel):
    # 传的是曲库里的 track.path（相对数据目录），不是绝对路径
    paths: List[str] = Field(default_factory=list, max_length=200)


class MusicLibraryDeleteFailure(BaseModel):
    path: str
    reason: str


class MusicLibraryDeleteResponse(BaseModel):
    deleted: int = 0
    failed: List[MusicLibraryDeleteFailure] = Field(default_factory=list)
    collections_changed: int = 0


class MusicClearResponse(BaseModel):
    removed: int = 0


# ---------------------------------------------------------------- 本地歌单（M2-b）


class MusicCollectionCreateRequest(BaseModel):
    name: str


class MusicCollectionUpdateRequest(BaseModel):
    name: str | None = None
    add_paths: List[str] = Field(default_factory=list)
    remove_paths: List[str] = Field(default_factory=list)
    # {"from": 失效路径, "to": 音乐库里已有成品的路径}
    replace: dict | None = None


class MusicCollectionTrack(BaseModel):
    """歌单曲目行：完整复用曲库字段，额外带 missing 与本地换源候选。"""

    path: str
    missing: bool = False
    id: str = ""
    platform: str = ""
    platform_label: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: int = 0
    quality: str = ""
    ext: str = ""
    bitrate: int = 0
    size: int = 0
    media_path: str = ""
    cover: str = ""
    cover_path: str = ""
    has_cover: bool = False
    has_lyrics: bool = False
    collected_at: str = ""
    url: str = ""
    recovery: List[dict] = Field(default_factory=list)


class MusicCollection(BaseModel):
    collection_id: str
    name: str = ""
    created_at: str = ""
    count: int = 0
    missing_count: int = 0
    tracks: List[MusicCollectionTrack] = Field(default_factory=list)


class MusicCollectionsResponse(BaseModel):
    collections: List[MusicCollection] = Field(default_factory=list)
    total: int = 0


class MusicCollectionMutationResponse(BaseModel):
    collection: MusicCollection


class MusicCollectionDeleteResponse(BaseModel):
    status: str = "ok"
    collection_id: str = ""


# ---------------------------------------------------------------- 榜单 / 分类歌单入口（M2-a）


class MusicBrowseEntry(BaseModel):
    entry_id: str
    platform: str = ""
    name: str = ""
    category: str = ""
    kind: str = ""
    url: str = ""


class MusicBrowseCategory(BaseModel):
    id: str
    name: str = ""
    count: int = 0


class MusicToplistsResponse(BaseModel):
    platform: str = "all"
    total: int = 0
    items: List[MusicBrowseEntry] = Field(default_factory=list)
    note: str = ""


class MusicPlaylistCategoriesResponse(BaseModel):
    platform: str = "all"
    total: int = 0
    categories: List[MusicBrowseCategory] = Field(default_factory=list)
    note: str = ""


class MusicCategoryPlaylistsResponse(BaseModel):
    platform: str = "all"
    category: str = ""
    total: int = 0
    items: List[MusicBrowseEntry] = Field(default_factory=list)
    note: str = ""


class MusicSettingsResponse(BaseModel):
    """音乐成品设置；字段值就是页面上开关的实际状态。"""

    embed_metadata: bool = Field(
        False,
        description="下载完成后把歌名 / 歌手 / 专辑 / 歌词 / 封面写进音频文件自身",
    )
    max_concurrency: int = Field(3, ge=1, le=6, description="最大并发下载数")
    default_quality: str = Field("auto", description="默认下载音质")
    auto_fallback_quality: bool = Field(True, description="高音质失败时自动降级音质")
    filename_template: str = Field("artist_dir", description="文件命名模板")


class MusicSettingsUpdateRequest(BaseModel):
    """页面开关的写入请求；只传要改的字段，未传的保持原值。"""

    embed_metadata: Optional[bool] = Field(
        None, description="内嵌元数据开关；不传则不修改"
    )
    max_concurrency: Optional[int] = Field(None, ge=1, le=6, description="最大并发下载数")
    default_quality: Optional[str] = Field(None, description="默认下载音质")
    auto_fallback_quality: Optional[bool] = Field(None, description="高音质失败时自动降级")
    filename_template: Optional[str] = Field(None, description="文件命名模板")


class MusicLibraryBatchRequest(BaseModel):
    paths: List[str] = Field(default_factory=list, max_length=200)


class MusicLibraryBatchResponse(BaseModel):
    updated: int = 0
    skipped: int = 0
    failed: List[MusicLibraryDeleteFailure] = Field(default_factory=list)


class MusicTranscodeRequest(BaseModel):
    paths: List[str] = Field(default_factory=list, max_length=100)
    target_format: str = Field("mp3", pattern="^(mp3|m4a)$")
    bitrate: str = Field("320k")


class MusicTranscodeResponse(BaseModel):
    converted: int = 0
    skipped: int = 0
    failed: List[MusicLibraryDeleteFailure] = Field(default_factory=list)


class MusicSubscriptionCreateRequest(BaseModel):
    platform: str
    url: str
    title: str = ""
    quality: str = "auto"
    known_ids: List[str] = Field(default_factory=list)


class MusicSubscription(BaseModel):
    id: str
    platform: str
    url: str
    title: str
    quality: str = "auto"
    known_count: int = 0
    last_synced_at: float = 0.0
    last_added: int = 0
    created_at: float = 0.0


class MusicSubscriptionsResponse(BaseModel):
    items: List[MusicSubscription] = Field(default_factory=list)


class MusicSubscriptionSyncResponse(BaseModel):
    subscription: MusicSubscription
    added: int = 0
    jobs: List[MusicJob] = Field(default_factory=list)
    max_concurrency: Optional[int] = Field(None, ge=1, le=6, description="最大并发下载数")
    default_quality: Optional[str] = Field(None, description="默认下载音质")
    auto_fallback_quality: Optional[bool] = Field(None, description="高音质失败时自动降级")
    filename_template: Optional[str] = Field(None, description="文件命名模板")
