# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from datetime import date
from enum import Enum
from typing import Any, Dict, Optional, Literal
from pydantic import BaseModel, Field, model_validator


MAX_API_LIMIT_COUNT = 10000


class PlatformEnum(str, Enum):
    """Supported media platforms"""
    XHS = "xhs"
    DOUYIN = "dy"
    TOUTIAO = "tt"
    KUAISHOU = "ks"
    BILIBILI = "bili"
    WEIBO = "wb"
    TIEBA = "tieba"
    ZHIHU = "zhihu"
    YOUTUBE = "yt"
    REDDIT = "rdt"
    BLUESKY = "bsy"
    DEVTO = "dvt"
    MASTODON = "mst"
    FEED = "feed"
    INSTAGRAM = "ig"
    X = "x"
    TIKTOK = "tk"
    FACEBOOK = "fb"


class LoginTypeEnum(str, Enum):
    """Login method"""
    QRCODE = "qrcode"
    PHONE = "phone"
    COOKIE = "cookie"


class CrawlerTypeEnum(str, Enum):
    """Crawler type"""
    SEARCH = "search"
    DETAIL = "detail"
    CREATOR = "creator"
    HOME_FEED = "homefeed"


class SaveDataOptionEnum(str, Enum):
    """Data save option"""
    CSV = "csv"
    DB = "db"
    JSON = "json"
    JSONL = "jsonl"
    SQLITE = "sqlite"
    MONGODB = "mongodb"
    EXCEL = "excel"


class CrawlerStartRequest(BaseModel):
    """Crawler start request"""
    platform: PlatformEnum
    login_type: LoginTypeEnum = LoginTypeEnum.QRCODE
    crawler_type: CrawlerTypeEnum = CrawlerTypeEnum.SEARCH
    keywords: str = ""  # Keywords for search mode
    specified_ids: str = ""  # Post/video ID list for detail mode, comma-separated
    creator_ids: str = ""  # Creator ID list for creator mode, comma-separated
    start_page: int = 1
    # 断点续爬：搜索模式从上一中断处继续。resume_page 是上一轮最后一个
    # 已完整处理的页号（0 = 从头开始），resume_keyword_index 之前的关键词整组跳过。
    resume_page: int = Field(default=0, ge=0)
    resume_keyword_index: int = Field(default=0, ge=0)
    # 断点续爬：详情模式跳过上一轮已经处理完的作品，只补剩下的
    resume_detail_ids: list[str] = Field(default_factory=list, max_length=5000)
    enable_comments: bool = True
    enable_sub_comments: bool = False
    enable_media: bool = True
    # YouTube 下载媒体时附带平台字幕："" / "zh" / "zh,en" / "en"
    subtitle_langs: Literal["", "zh", "zh,en", "en"] = ""
    save_option: SaveDataOptionEnum = SaveDataOptionEnum.JSONL
    origin: Literal["manual", "auto", "mobile"] = "manual"
    cookies: str = ""
    account_id: str = Field(default="", pattern=r"^([0-9a-f]{8})?$")
    headless: Literal["auto", "headless", "headed"] = "auto"
    max_notes_count: Optional[int] = Field(default=None, ge=1, le=MAX_API_LIMIT_COUNT)
    max_comments_count: Optional[int] = Field(default=None, ge=1, le=MAX_API_LIMIT_COUNT)
    creator_scope: Literal["latest", "all", "since"] = "latest"
    creator_since_date: str = ""
    creator_resume: Literal["none", "newer", "older"] = "none"
    creator_boundary: int = Field(default=0, ge=0)
    creator_boundary_id: str = Field(default="", max_length=200)
    # Platform work counts the caller already knows, keyed by creator id. Only
    # used as the starting denominator of an "all" run; the crawler replaces
    # each entry with the count it fetches itself.
    creator_totals: dict[str, int] = Field(default_factory=dict)
    # "All" runs from the favorites pane only need works that are not local yet.
    creator_skip_collected: bool = False
    # 首页推荐流预览：只抓候选列表给用户勾选，不入库、不下载媒体、不取评论
    preview_only: bool = False

    @model_validator(mode="after")
    def _validate_creator_scope(self):
        if self.preview_only and self.crawler_type not in (
            CrawlerTypeEnum.HOME_FEED,
            CrawlerTypeEnum.SEARCH,
        ):
            raise ValueError("preview_only is only supported for homefeed / search mode")
        if self.creator_scope == "since":
            try:
                date.fromisoformat(self.creator_since_date)
            except (TypeError, ValueError) as exc:
                raise ValueError("creator_since_date must be a valid YYYY-MM-DD date when creator_scope is 'since'") from exc
        if self.creator_resume != "none":
            if self.crawler_type != CrawlerTypeEnum.CREATOR:
                raise ValueError("creator_resume is only supported for creator mode")
            if self.creator_boundary <= 0:
                raise ValueError("creator_boundary must be a positive epoch second when creator_resume is set")
        return self


class CrawlerProgressTargets(BaseModel):
    """Expected crawl volume for this run"""
    unit: Literal["keyword", "content", "creator"]
    units: int = 0
    max_contents: int = 0
    # Learned from the platform while the run is going; only set when the run
    # really intends to fetch everything, so it can serve as the denominator.
    discovered_contents: Optional[int] = None
    # Per-creator breakdown of the above, so a later report for the same
    # creator replaces the seeded value instead of being added to it.
    discovered_by_creator: Optional[dict[str, int]] = None
    max_comments: int = 0
    max_contents_per_unit: int = 0
    max_comments_per_content: int = 0
    comments_enabled: bool = True
    creator_scope: Optional[Literal["latest", "all", "since"]] = None
    creator_since_date: Optional[str] = None
    creator_resume: Optional[Literal["newer", "older"]] = None
    creator_boundary: Optional[int] = None


class CrawlerProgressCounts(BaseModel):
    """Actual number of records written so far"""
    contents: int = 0
    comments: int = 0


class CrawlerFailure(BaseModel):
    """One target this run could not collect, with the reason the platform gave"""
    target: str
    reason: Literal["unparsed", "unresolved", "unavailable", "error"]
    detail: str = ""


class CrawlerProgress(BaseModel):
    """Live crawl progress shared by the crawler subprocess"""
    run_id: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    platform: Optional[str] = None
    crawler_type: Optional[str] = None
    save_option: Optional[str] = None
    origin: Literal["manual", "auto", "mobile"] = "manual"
    account_id: Optional[str] = None
    account_name: Optional[str] = None
    queries: list[str] = Field(default_factory=list)
    tracking: bool = False
    counting: bool = False
    stopped: bool = False
    stop_reason: Optional[str] = None
    stop_detail: Optional[str] = None
    counts: CrawlerProgressCounts = Field(default_factory=CrawlerProgressCounts)
    # Works that were already local and deliberately left out of this run.
    skipped: int = 0
    targets: Optional[CrawlerProgressTargets] = None
    failures: list[CrawlerFailure] = Field(default_factory=list)
    updated_at: Optional[float] = None


class CrawlerStatusResponse(BaseModel):
    """Crawler status response（platforms: 各平台明细，跨平台并发时不止一个在跑）"""
    status: Literal["idle", "running", "stopping", "error"]
    platform: Optional[str] = None
    crawler_type: Optional[str] = None
    started_at: Optional[str] = None
    error_message: Optional[str] = None
    progress: Optional[CrawlerProgress] = None
    platforms: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


class CreatorResolveRequest(BaseModel):
    """Resolve creator names / handles into platform creator ids"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    queries: list[str] = Field(min_length=1, max_length=20)


class CreatorCandidate(BaseModel):
    """A creator matched by one platform's user search"""
    creator_id: str = ""
    # Douyin-only; kept so older clients keep working.
    sec_uid: str = ""
    nickname: str = ""
    unique_id: str = ""
    short_id: str = ""
    follower_count: int = 0
    aweme_count: int = 0
    avatar: str = ""


class CreatorResolveResult(BaseModel):
    """Resolution outcome for one query"""
    query: str
    candidates: list[CreatorCandidate] = Field(default_factory=list)
    error: Optional[str] = None


class CreatorResolveResponse(BaseModel):
    """Resolution outcome for all queries"""
    results: list[CreatorResolveResult] = Field(default_factory=list)


class CreatorAliasCreate(BaseModel):
    """Pin one nickname / handle to a creator id for later crawls"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    query: str = Field(min_length=1, max_length=300)
    creator_id: str = ""
    # Douyin-only; older clients still send this instead of creator_id.
    sec_uid: str = ""
    nickname: str = ""
    unique_id: str = ""
    short_id: str = ""


class CreatorFavoriteCreate(BaseModel):
    """Save a creator to the local favorites list"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    creator_id: str = Field(default="", max_length=2048)
    nickname: str = ""
    unique_id: str = ""
    avatar: str = ""
    source: str = ""
    creator_hash: str = ""
    tags: list[str] = Field(default_factory=list)


class CreatorFavorite(BaseModel):
    """A creator stored in the local favorites list"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    creator_id: str
    nickname: str = ""
    unique_id: str = ""
    avatar: str = ""
    source: str = ""
    creator_hash: str = ""
    tags: list[str] = Field(default_factory=list)
    legacy_creator_ids: list[str] = Field(default_factory=list)
    legacy_creator_hashes: list[str] = Field(default_factory=list)
    account_status: str = ""
    created_at: str = ""
    updated_at: str = ""
    position: int = 0
    # 未读角标：比上次查看更新的作品数与其中最新一条的时间（秒）
    unread_count: int = 0
    latest_unread_at: int = 0


class CreatorFavoriteRebindRequest(BaseModel):
    """Link a creator favorite to its new account while preserving legacy collected works."""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    old_creator_id: str = Field(..., min_length=1, max_length=300)
    new_creator_id: str = Field(..., min_length=1, max_length=2048)
    nickname: str = ""
    unique_id: str = ""
    avatar: str = ""
    source: str = ""
    creator_hash: str = ""


class CreatorFavoriteTagsRequest(BaseModel):
    platform: PlatformEnum = PlatformEnum.DOUYIN
    creator_id: str = Field(min_length=1, max_length=300)
    tags: list[str] = Field(default_factory=list)


class CreatorFavoriteImportRequest(BaseModel):
    platform: PlatformEnum = PlatformEnum.DOUYIN
    entries: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class CreatorReadRequest(BaseModel):
    """Mark one creator as read from the favorites list"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    creator_id: str = Field(min_length=1, max_length=300)


class CreatorFavoriteListResponse(BaseModel):
    """Favorites for one platform (or all platforms)"""
    favorites: list[CreatorFavorite] = Field(default_factory=list)
    items: list[CreatorFavorite] = Field(default_factory=list)


class CreatorFavoriteOrderItem(BaseModel):
    """One creator inside a new favorites order"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    creator_id: str = Field(min_length=1, max_length=300)


class CreatorFavoriteReorderRequest(BaseModel):
    """The full favorites order, top to bottom"""
    order: list[CreatorFavoriteOrderItem] = Field(default_factory=list)


class ContentFavoriteCreate(BaseModel):
    """Favorite one locally collected note/video/download"""
    platform: str = Field(default="dy", min_length=1, max_length=120)
    note_id: str = Field(min_length=1, max_length=256)
    title: Optional[str] = None
    desc: Optional[str] = None
    author: Optional[str] = None
    nickname: Optional[str] = None
    cover_url: Optional[str] = None
    type: Optional[str] = None


class ContentOnlineCollect(BaseModel):
    """Fetch one post online, persist it, then favorite it"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    target: str = Field(min_length=1, max_length=1000)
    enable_comments: bool = True
    enable_sub_comments: bool = False
    max_comments: Optional[int] = Field(default=None, ge=1, le=MAX_API_LIMIT_COUNT)


class ContentFavorite(BaseModel):
    """A saved note/video with its snapshot and current local availability"""
    platform: str = Field(default="dy", min_length=1, max_length=120)
    note_id: str
    title: str = ""
    desc: str = ""
    author: str = ""
    likes: int = 0
    collected: int = 0
    comments: int = 0
    shares: int = 0
    keyword: str = ""
    url: str = ""
    published_at: Optional[int | str] = None
    media: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    source_file: str = ""
    saved_at: str = ""
    available: bool = False
    cover: str = ""
    creator_hash: str = ""
    creator_favorited: bool = False
    local_media: Optional[dict] = None


class ContentCreatorResolve(BaseModel):
    """Creator resolved from one saved note, ready to be favorited"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    creator_id: str
    nickname: str = ""
    unique_id: str = ""
    short_id: str = ""
    avatar: str = ""
    follower_count: int = 0
    creator_hash: str = ""
    source: str = ""
    favorited: bool = False


class ContentFavoriteListResponse(BaseModel):
    """Saved notes/videos across platforms"""
    favorites: list[ContentFavorite] = Field(default_factory=list)
    total: int = 0


class CreatorPost(BaseModel):
    """A creator post returned by the content-list preview"""
    id: str
    title: str = ""
    cover: str = ""
    likes: int = 0
    comments: int = 0
    shares: int = 0
    published_at: int = 0
    url: str = ""


class CreatorPostsRequest(BaseModel):
    """Fetch one batch of a creator's posts without saving them"""
    platform: PlatformEnum = PlatformEnum.DOUYIN
    creator_id: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=30, ge=1, le=100)
    cursor: str = Field(default="", max_length=100)


class CreatorPostsResponse(BaseModel):
    """Metadata-only creator post list"""
    creator_id: str
    nickname: str = ""
    avatar: str = ""
    creator_hash: str = ""
    aweme_count: int = 0
    account_status: str = ""
    posts: list[CreatorPost] = Field(default_factory=list)
    cursor: str = ""
    has_more: bool = False


class CollectedCreatorPost(BaseModel):
    """A locally collected work that belongs to one creator"""
    id: str
    title: str = ""
    url: str = ""
    cover: str = ""
    likes: int = 0
    comments: int = 0
    published_at: Optional[int] = None
    local_video: str = ""
    local_download: str = ""
    local_path: str = ""
    video_bytes: int = 0
    source_file: str = ""


class CollectedCreatorPostsResponse(BaseModel):
    """Collected works for one creator hash"""
    creator_hash: str
    total: int = 0
    # 全部作品 id，供前端判断「作品列表」里哪些已采集；items 只含当前页。
    ids: list[str] = Field(default_factory=list)
    # 全部已采集作品的最早 / 最晚发布时间，供「采集更新 / 更早」确定边界。
    newest_published_at: int = 0
    oldest_published_at: int = 0
    newest_published_id: str = ""
    oldest_published_id: str = ""
    items: list[CollectedCreatorPost] = Field(default_factory=list)


class LogEntry(BaseModel):
    """Log entry"""
    id: int
    timestamp: str
    level: Literal["info", "warning", "error", "success", "debug"]
    message: str


class DataFileInfo(BaseModel):
    """Data file information"""
    name: str
    path: str
    size: int
    modified_at: str
    record_count: Optional[int] = None
