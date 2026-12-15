# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光剪辑的出入参。"""

from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class HighlightSegment(BaseModel):
    i: int
    start: float
    end: float
    dur: float
    first: str
    text: str
    hook: float
    insight: float
    emotion: float
    standalone: float
    shorts: float
    comp: float
    # 声音强度（喊叫/笑声/掌声/动作音效），老记录与无音轨时为 null
    sound: Optional[float] = None
    kind: str
    why: str
    trim: int
    risky: bool = False
    thumb: str = ""


class HighlightMaterialMeta(BaseModel):
    title: str = ""
    author: str = ""
    platform: str = ""
    cover: str = ""


class HighlightTimelineItem(BaseModel):
    """全片每一段的时间与分数，只用于概览条画高光分布，不含文本。"""

    i: int
    start: float = 0
    end: float = 0
    dur: float = 0
    shorts: float = 0
    comp: float = 0
    # 是否入选高光段；false 的画淡且不可点
    keep: bool = False


class HighlightSelection(BaseModel):
    """筛选口径，界面用它说明「全片 20 段里选了哪几段」。"""

    floor: float = 0
    kept: int = 0
    total: int = 0


class HighlightRecord(BaseModel):
    material_id: str
    fingerprint: dict = Field(default_factory=dict)
    duration: float = 0
    language: str = ""
    engine: str = ""
    origin: str = "model"
    model: str = ""
    prompt_version: int = 1
    cue_count: int = 0
    transcribed_at: str = ""
    analyzed_at: str = ""
    material: HighlightMaterialMeta = Field(default_factory=HighlightMaterialMeta)
    segments: List[HighlightSegment] = Field(default_factory=list)
    timeline: List[HighlightTimelineItem] = Field(default_factory=list)
    # 老记录没有这一项（那一版是覆盖全片不筛选），前端据此决定要不要兜底收窄
    selection: Optional[HighlightSelection] = None


class HighlightSourceItem(BaseModel):
    material_id: str
    title: str = ""
    author: str = ""
    platform: str = ""
    cover: str = ""
    duration: float = 0
    width: int = 0
    height: int = 0
    analyzed: bool = False
    segment_count: int = 0
    analyzed_at: str = ""
    # 剧集字段与视频生成同一口径：非剧集素材全为空
    series_key: str = ""
    series_name: str = ""
    season_no: int = 0
    episode_no: int = 0


class HighlightSourcesResponse(BaseModel):
    items: List[HighlightSourceItem] = Field(default_factory=list)
    analyzed_count: int = 0
    total: int = 0
    offset: int = 0
    has_more: bool = False


class HighlightSourceSeason(BaseModel):
    season: int = 0
    count: int = 0
    analyzed: int = 0
    episode_min: int = 0
    episode_max: int = 0
    missing: List[int] = Field(default_factory=list)


class HighlightSourceSeries(BaseModel):
    key: str
    name: str = ""
    source: str = "other"
    platform_label: str = ""
    count: int = 0
    analyzed: int = 0
    loose: bool = False
    seasons: List[HighlightSourceSeason] = Field(default_factory=list)


class HighlightSourceSeriesResponse(BaseModel):
    series: List[HighlightSourceSeries] = Field(default_factory=list)
    loose: int = 0


class HighlightAnalyzeRequest(BaseModel):
    material_id: str
    # 换产出方式/画幅不重跑分析；只有用户显式点「重新分析」才传 force
    force: bool = False


class HighlightTask(BaseModel):
    id: str
    material_id: str
    title: str = ""
    status: str = "queued"
    stage: str = ""
    stage_index: int = 0
    stage_total: int = 5
    progress: int = 0
    segment_count: int = 0
    duration: float = 0
    origin: str = "model"
    error: Optional[str] = None
    cached: bool = False
    created_at: str = ""
    finished_at: Optional[str] = None


class HighlightTasksResponse(BaseModel):
    tasks: List[HighlightTask] = Field(default_factory=list)


class HighlightAnalyzedItem(BaseModel):
    material_id: str
    title: str = ""
    author: str = ""
    duration: float = 0
    segment_count: int = 0
    origin: str = "model"
    analyzed_at: str = ""


class HighlightAnalyzedResponse(BaseModel):
    items: List[HighlightAnalyzedItem] = Field(default_factory=list)


class HighlightPick(BaseModel):
    material_id: str
    i: int
    # 起点相对段首的后移秒数；0 表示从原段首开始
    start_offset: float = 0
    # 编辑后的裁切时长；0/缺省表示从起点到段尾
    dur: float = 0


class HighlightRenderRequest(BaseModel):
    picks: List[HighlightPick]
    kind: str = "clips"
    ratio: str = ""
    resolution: str = ""
    mix: str = ""
    subs: bool = True
    sub_style: str = "classic"
    hook_first: bool = False
    budget: int = 0
    title: str = ""
    # 多平台批量出片时标记来源平台，写进成品库供界面分组
    platform: str = ""


class HighlightRenderFile(BaseModel):
    name: str
    duration: float = 0
    segment: int = 0
    material_id: str = ""
    title: str = ""
    size: int = 0
    platform: str = ""


class HighlightRenderTask(BaseModel):
    id: str
    kind: str = "clips"
    ratio: str = "v"
    resolution: str = ""
    mix: str = ""
    subs: bool = True
    sub_style: str = "classic"
    hook_first: bool = False
    budget: int = 0
    status: str = "queued"
    stage: str = ""
    stage_index: int = 0
    stage_total: int = 3
    # 实际阶段表：切片没有拼接这一步
    stages: List[str] = Field(default_factory=list)
    progress: int = 0
    piece_total: int = 0
    piece_done: int = 0
    title: str = ""
    outputs: List[HighlightRenderFile] = Field(default_factory=list)
    output_id: str = ""
    duration: float = 0
    error: Optional[str] = None
    created_at: str = ""
    finished_at: Optional[str] = None
    # 多平台批量出片时标记来源平台；单条出片为空
    platform: str = ""


class HighlightRenderTasksResponse(BaseModel):
    tasks: List[HighlightRenderTask] = Field(default_factory=list)


class HighlightOutput(BaseModel):
    id: str
    kind: str = "clips"
    ratio: str = "v"
    resolution: str = ""
    mix: str = ""
    subs: bool = True
    hook_first: bool = False
    title: str = ""
    duration: float = 0
    size: int = 0
    segment_count: int = 0
    source_count: int = 0
    material_ids: List[str] = Field(default_factory=list)
    cover_material_id: str = ""
    cover_segment: int = 0
    files: List[HighlightRenderFile] = Field(default_factory=list)
    created_at: str = ""
    task_id: str = ""
    # 多平台批量出片的来源平台；旧成品为空
    platform: str = ""


class HighlightOutputsResponse(BaseModel):
    items: List[HighlightOutput] = Field(default_factory=list)
    total_size: int = 0


# ---------------------------------------------------------------- 一键出片


class HighlightPlatform(BaseModel):
    code: str
    label: str
    short: str = ""
    ratio: str = "v"
    resolution: str = ""
    max_duration: int = 0
    max_title: int = 0
    max_tags: int = 0


class HighlightPlatformsResponse(BaseModel):
    items: List[HighlightPlatform] = Field(default_factory=list)


class HighlightAutoPreviewRequest(BaseModel):
    material_id: str
    platforms: List[str] = Field(default_factory=list)
    per: int = Field(3, ge=1, le=12)
    # 0 = 不限时长
    limit: int = Field(60, ge=0, le=1800)
    # clips=单段独立切片 / comp=多段串联合集
    kind: str = "clips"
    hook_first: bool = False
    # general=通用 / talk=口播干货 / drama=短剧剧情 / action=动作燃剪
    preset: str = "general"


class HighlightAutoPick(BaseModel):
    material_id: str
    i: int
    start: float = 0
    end: float = 0
    dur: float = 0
    start_offset: float = 0
    kind: str = ""
    score: float = 0
    first: str = ""
    text: str = ""
    thumb: str = ""
    why: str = ""


class HighlightAutoPreview(BaseModel):
    material_id: str
    analyzed: bool = False
    duration: float = 0
    title: str = ""
    kind: str = "clips"
    hook_first: bool = False
    preset: str = "general"
    picks: List[HighlightAutoPick] = Field(default_factory=list)
    platform_picks: Dict[str, List[int]] = Field(default_factory=dict)
    files: int = 0
    output_seconds: float = 0
    seconds: int = 0
    bytes: int = 0
    analysis_seconds: int = 0
    note: str = ""
    warnings: List[str] = Field(default_factory=list)


class HighlightAutoRequest(HighlightAutoPreviewRequest):
    subs: bool = True
    sub_style: str = "classic"
    bundle: bool = True
    # 画幅填充：skip=单画面裁切铺满 / blur=模糊铺底 / black=黑边
    mix: str = "skip"


class HighlightAutoBatchRequest(BaseModel):
    material_ids: List[str] = Field(default_factory=list)
    platforms: List[str] = Field(default_factory=list)
    per: int = Field(3, ge=1, le=12)
    limit: int = Field(60, ge=0, le=1800)
    kind: str = "clips"
    hook_first: bool = False
    preset: str = "general"
    subs: bool = True
    sub_style: str = "classic"
    bundle: bool = True
    mix: str = "skip"


class HighlightAutoFile(BaseModel):
    platform: str
    name: str
    duration: float = 0
    segment: int = 0
    material_id: str = ""
    size: int = 0
    output_id: str = ""
    index: int = 0
    # 发布页作品 ID：{输出记录 id}-{记录内序号}
    work_id: str = ""


class HighlightAutoClipMeta(BaseModel):
    """单段成品的发布文案：标题与简介都只讲这一段。"""

    i: int = 0
    title: str = ""
    desc: str = ""


class HighlightAutoBundle(BaseModel):
    titles: List[str] = Field(default_factory=list)
    desc: str = ""
    tags: List[str] = Field(default_factory=list)
    cover: str = ""
    items: List[HighlightAutoClipMeta] = Field(default_factory=list)


class HighlightAutoJob(BaseModel):
    id: str
    material_id: str
    title: str = ""
    status: str = "queued"
    stage: str = ""
    stage_index: int = 0
    stages: List[str] = Field(default_factory=list)
    progress: int = 0
    platforms: List[str] = Field(default_factory=list)
    per: int = 3
    limit: int = 60
    kind: str = "clips"
    hook_first: bool = False
    preset: str = "general"
    subs: bool = True
    sub_style: str = "classic"
    bundle: bool = True
    mix: str = "skip"
    picks: List[HighlightAutoPick] = Field(default_factory=list)
    platform_picks: Dict[str, List[int]] = Field(default_factory=dict)
    files: List[HighlightAutoFile] = Field(default_factory=list)
    duration: float = 0
    size: int = 0
    note: str = ""
    warnings: List[str] = Field(default_factory=list)
    bundle_meta: Optional[HighlightAutoBundle] = None
    error: Optional[str] = None
    created_at: str = ""
    finished_at: Optional[str] = None
    applied_at: str = ""
    # 编辑重出期间记录本次要换掉的平台；跑完清空
    dirty_platforms: List[str] = Field(default_factory=list)


class HighlightAutoJobsResponse(BaseModel):
    items: List[HighlightAutoJob] = Field(default_factory=list)


class HighlightAutoApplyPick(BaseModel):
    material_id: str
    i: int
    start_offset: float = 0
    dur: float = 0


class HighlightAutoApplyRequest(BaseModel):
    picks: List[HighlightAutoApplyPick]
    platforms: List[str] = Field(default_factory=list)


class HighlightAutoBundleUpdateRequest(BaseModel):
    titles: List[str] = Field(default_factory=list)
    desc: str = ""
    tags: List[str] = Field(default_factory=list)
    items: List[HighlightAutoClipMeta] = Field(default_factory=list)


class HighlightAutoBundleResponse(BaseModel):
    path: str
    size: int = 0
    url: str = ""
