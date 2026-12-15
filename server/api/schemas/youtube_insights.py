"""YouTube 增长诊断的请求/响应模型。

字段按「事实优先」组织：所有比例都由后端算好再下发，前端只负责展示，
不在页面里二次推算 CTR / 留存，避免两处口径不一致。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class YtReachState(BaseModel):
    state: str = ""
    job_id: str = ""
    last_poll: str = ""
    last_error: str = ""
    until: str = ""


class YtInsightsStatus(BaseModel):
    configured: bool = False
    authorized: bool = False
    analytics_ready: bool = False
    account_name: str = ""
    channel_id: str = ""
    channel_title: str = ""
    has_data: bool = False
    last_sync: str = ""
    data_until: str = ""
    subscribers: int = 0
    data_path: str = ""
    reach: YtReachState = Field(default_factory=YtReachState)


class YtSyncRequest(BaseModel):
    days: int = Field(default=90, ge=7, le=365)
    limit: int = Field(default=120, ge=10, le=500)


class YtSyncResponse(BaseModel):
    ok: bool = True
    channel_id: str = ""
    channel_title: str = ""
    videos: int = 0
    analytics_rows: int = 0
    daily_rows: int = 0
    range: Dict[str, str] = Field(default_factory=dict)
    synced_at: str = ""
    warnings: List[str] = Field(default_factory=list)
    reach: Dict[str, Any] = Field(default_factory=dict)


class YtTotals(BaseModel):
    videos: int = 0
    impressions: float = 0
    views: float = 0
    ctr: float = 0
    avg_duration: float = 0
    avg_percentage: float = 0
    likes: float = 0
    comments: float = 0
    shares: float = 0
    subscribers: float = 0
    engagement_rate: float = 0


class YtDailyPoint(BaseModel):
    day: str = ""
    impressions: float = 0
    views: float = 0
    ctr: float = 0
    avg_duration: float = 0
    avg_percentage: float = 0
    subscribers: float = 0


class YtVideoInsight(BaseModel):
    video_id: str = ""
    title: str = ""
    thumbnail: str = ""
    published_at: str = ""
    duration_sec: int = 0
    views: float = 0
    likes: float = 0
    comments: float = 0
    impressions: float = 0
    ctr: float = 0
    avg_duration: float = 0
    avg_percentage: float = 0
    shares: float = 0
    subscribers: float = 0
    engagement_rate: float = 0
    flags: List[str] = Field(default_factory=list)
    verdict: str = ""
    action: str = ""


class YtPattern(BaseModel):
    key: str = ""
    label: str = ""
    samples: int = 0
    ctr: float = 0
    retention: float = 0
    views: float = 0
    note: str = ""


class YtBottleneck(BaseModel):
    key: str = ""
    label: str = ""
    value: float = 0
    baseline: float = 0
    unit: str = ""
    evidence: str = ""
    action: str = ""


class YtTrafficSource(BaseModel):
    source: str = ""
    views: float = 0
    impressions: float = 0


class YtOverview(BaseModel):
    channel_id: str = ""
    channel_title: str = ""
    channel_thumbnail: str = ""
    subscribers: int = 0
    range: Dict[str, str] = Field(default_factory=dict)
    totals: YtTotals = Field(default_factory=YtTotals)
    series: List[YtDailyPoint] = Field(default_factory=list)
    videos: List[YtVideoInsight] = Field(default_factory=list)
    patterns: List[YtPattern] = Field(default_factory=list)
    bottleneck: YtBottleneck = Field(default_factory=YtBottleneck)
    traffic: List[YtTrafficSource] = Field(default_factory=list)
    generated_at: str = ""
    data_state: str = ""
    reach_available: bool = False
    reach_state: str = ""
    reach_until: str = ""
    notes: List[str] = Field(default_factory=list)
    sample_size: int = 0


class YtReportRequest(BaseModel):
    days: int = Field(default=90, ge=7, le=365)
    locale: str = "zh-CN"
    force: bool = False


class YtTitleIdea(BaseModel):
    based_on: str = ""
    title: str = ""
    why: str = ""


class YtAction(BaseModel):
    title: str = ""
    why: str = ""
    how: str = ""


class YtReport(BaseModel):
    summary: str = ""
    wins: List[str] = Field(default_factory=list)
    leaks: List[str] = Field(default_factory=list)
    actions: List[YtAction] = Field(default_factory=list)
    title_ideas: List[YtTitleIdea] = Field(default_factory=list)
    used_ai: bool = False
    generated_at: str = ""
    note: str = ""


class YtRetentionPoint(BaseModel):
    ratio: float = 0
    audience: float = 0
    relative: float = 0


class YtRetentionResponse(BaseModel):
    available: bool = False
    video_id: str = ""
    points: List[YtRetentionPoint] = Field(default_factory=list)
    note: str = ""
    raw: Dict[str, Any] = Field(default_factory=dict)
