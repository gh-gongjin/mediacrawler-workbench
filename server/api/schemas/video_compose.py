# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频生成接口的数据结构。

片段有两种来源：``material`` 是素材库里已落盘的视频（按素材 id 引用），
``import`` 是从本机文件夹导入并登记过的文件（按导入 id 引用）。两种都不接受
请求里的裸路径，避免把任意路径直接交给 ffmpeg。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

VideoComposeStatus = Literal["queued", "processing", "completed", "failed", "canceled"]
VideoComposeStage = Literal["", "probing", "preparing", "concat", "finalizing"]
VideoComposeMode = Literal["auto", "transcode"]
VideoComposeClipKind = Literal["material", "import", "image"]
VideoComposeSource = Literal["social", "video", "web", "local", "compose", "other"]
# 单屏顺序拼接沿用原有路线；其余版式每 N 段拼成一屏、组与组顺序播放
# mixed 只出现在任务回显里：表示每一屏的版式不同
VideoComposeLayout = Literal["single", "lr", "tb", "grid2x2", "grid3x3", "mixed"]
# 同组内短片段不足组时长时：补黑 / 循环
VideoComposeGroupAlign = Literal["pad", "loop"]
# 多格画面合成后的声音来源
VideoComposeAudioMix = Literal["first", "mix", "mute"]
# 一屏格子的播放方式：同时播放（组时长取最长） / 依次播放（按格子顺序一段接一段，组时长取和）
VideoComposeCellOrder = Literal["together", "sequence"]
# 片段放进格子（或整屏）时的适配方式：铺满裁切 / 完整显示等比缩放并补黑边
VideoComposeFit = Literal["cover", "contain", "blur"]
VideoComposeTransition = Literal["none", "fade", "dissolve"]
VideoComposeQuality = Literal["fast", "standard", "high"]
# 水印落在画面的哪一角 / 哪一边
VideoComposeWatermarkPosition = Literal[
    "tl", "tc", "tr", "ml", "mc", "mr", "bl", "bc", "br"
]
# 文字水印的字重（内置思源黑体子集，不依赖系统字体）
VideoComposeWatermarkWeight = Literal["regular", "bold"]
# 角标相对文字的位置
VideoComposeWatermarkIconLayout = Literal["left", "top"]
# 水印字体来源：内置随包（hei/song/kai）、本机系统字体（xingkai/lishu）、用户导入
VideoComposeWatermarkFontKind = Literal["builtin", "system", "custom"]


class VideoComposeWatermarkFont(BaseModel):
    """可选字体：内置与系统字体由前端按 id 取文案，自定义字体带上传时的显示名。"""

    id: str
    kind: VideoComposeWatermarkFontKind
    name: str = ""
    available: bool = True
    # 是否有独立的粗体字重文件（没有时加粗由渲染端模拟）
    bold: bool = False


class VideoComposeWatermarkFontList(BaseModel):
    fonts: List[VideoComposeWatermarkFont] = Field(default_factory=list)


class VideoComposeWatermarkFontUpload(BaseModel):
    id: str
    name: str


class VideoComposeWatermark(BaseModel):
    """叠加到成片画面上的水印。

    ``size`` 是字号（图片则是最大边）占画面短边的百分比；文字只允许 1–60 字。
    图片水印先用 raw-body 上传，这里只引用登记过的 ``image_id``，不接受裸路径；
    ``icon_id`` 是叠加在文字旁边的角标（同一套上传登记）。
    """

    type: Literal["text", "image"] = "text"
    text: str = Field(default="", max_length=60)
    image_id: str = Field(default="", max_length=64)
    weight: VideoComposeWatermarkWeight = "bold"
    # 字体：hei/song/kai 随包，xingkai/lishu 读本机系统字体，其余为导入字体的 id
    font: str = Field(default="hei", max_length=64)
    color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    stroke: bool = True
    icon_id: str = Field(default="", max_length=64)
    icon_layout: VideoComposeWatermarkIconLayout = "left"
    position: VideoComposeWatermarkPosition = "br"
    size: int = Field(default=9, ge=2, le=40)
    opacity: int = Field(default=65, ge=5, le=100)

    def active(self) -> bool:
        if self.type == "image":
            return bool(self.image_id)
        return bool(self.text.strip() or self.icon_id)


class VideoComposeBgm(BaseModel):
    """全局背景音乐：在最终成片阶段混入，支持原声/配乐音量配比与片尾淡出。"""

    audio_id: str = Field(default="", max_length=64)
    name: str = Field(default="", max_length=120)
    volume: float = Field(default=0.35, ge=0.0, le=2.0)
    orig_volume: float = Field(default=1.0, ge=0.0, le=2.0)
    loop: bool = True
    fade_out: float = Field(default=1.5, ge=0.0, le=5.0)

    def active(self) -> bool:
        return bool(self.audio_id)


class VideoComposeBgmUpload(BaseModel):
    id: str
    name: str
    duration: float = 0.0


class VideoComposeGroup(BaseModel):
    """一屏的编排：组内按 cell_order 同时或依次播放，组与组按顺序拼接。"""

    size: int = Field(default=1, ge=1, le=9)
    layout: VideoComposeLayout = "single"


class VideoComposeClipItem(BaseModel):
    """可选片段：素材库里的本地视频，或从本机文件夹导入的文件。"""

    id: str
    kind: VideoComposeClipKind
    title: str
    source: VideoComposeSource = "other"
    platform_label: str = ""
    # 剧集解析：从标题里的「第N季」「第N集」得出，供合成台「按剧分组」用；
    # 单条作品、本机导入等解析不出集数时均为空 / 0。
    # series_key 形如 ``series::持械入宋``，是分组与整季拉取的唯一引用。
    series_key: str = ""
    series_name: str = ""
    # 0 表示标题没标季（单季剧或散集）
    season_no: int = 0
    # 0 表示解析不出集数
    episode_no: int = 0
    # 素材库带过来的作者昵称；本机导入为空
    author: str = ""
    local_path: str = ""
    local_dir: str = ""
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    size: int = 0
    has_audio: bool = False
    cover: str = ""
    preview_url: str = ""
    thumb_url: str = ""


class VideoComposeClipListResponse(BaseModel):
    items: List[VideoComposeClipItem] = Field(default_factory=list)
    # 过滤后的总数（不受分页影响），前端据此显示「共 N 条」
    total: int = 0
    counts: dict = Field(default_factory=dict)
    # 本页从第几条开始；has_more 为真时前端可以继续翻页
    offset: int = 0
    has_more: bool = False


class VideoComposeSeriesSeason(BaseModel):
    """一部剧里的一季：只给计数与集数缺口，不携带逐集明细。"""

    season: int = 0
    # 本季解析出集号的片段数（同一集有多个文件只算一条）
    count: int = 0
    # 解析到的集号区间；全部解析不出时为 0
    episode_min: int = 0
    episode_max: int = 0
    # 区间内缺失的集号（区间过长时不给，避免返回上千个数字）
    missing: List[int] = Field(default_factory=list)


class VideoComposeSeriesItem(BaseModel):
    key: str
    name: str
    # 取该剧第一条片段的来源，仅供展示
    source: VideoComposeSource = "other"
    platform_label: str = ""
    count: int = 0
    # 所有集都没标季时为真：前端把这一季显示成「作品」，不显示「第N季」
    loose: bool = False
    seasons: List[VideoComposeSeriesSeason] = Field(default_factory=list)


class VideoComposeSeriesResponse(BaseModel):
    series: List[VideoComposeSeriesItem] = Field(default_factory=list)
    # 未归入任何剧的片段数（单条作品、本机导入等），只在「全部素材」里可见
    loose: int = 0


class VideoComposeClip(BaseModel):
    kind: VideoComposeClipKind = "material"
    ref: str = Field(min_length=1, max_length=1024)
    start: float = Field(default=0, ge=0)
    end: Optional[float] = Field(default=None, gt=0)
    duration: Optional[float] = Field(default=None, ge=0.5, le=30.0)
    ken_burns: bool = False
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    rotate: Literal[0, 90, 180, 270] = 0


class VideoComposePlan(BaseModel):
    clips: List[VideoComposeClip] = Field(default_factory=list)
    mode: VideoComposeMode = "auto"
    resolution: str = "source"
    fps: str = "source"
    normalize_audio: bool = True
    # 旧任务记录里没有这三个字段，默认值代表原有的单屏顺序拼接
    layout: VideoComposeLayout = "single"
    group_align: VideoComposeGroupAlign = "pad"
    audio_mix: VideoComposeAudioMix = "first"
    fit: VideoComposeFit = "contain"
    # 一屏格子同时播还是依次播；旧任务缺省同时播
    cell_order: VideoComposeCellOrder = "together"
    # 逐屏编排；为空时按 layout 的固定分段还原
    groups: List[VideoComposeGroup] = Field(default_factory=list)
    # 开启后成品必须重编码一次（不传 = 不加水印，保留免转码快路径）
    watermark: Optional[VideoComposeWatermark] = None
    bgm: Optional[VideoComposeBgm] = None
    transition: VideoComposeTransition = "none"
    transition_duration: float = Field(default=0.5, ge=0.2, le=2.0)
    quality: VideoComposeQuality = "standard"
    filename: str = ""
    output_dir: str = ""


class VideoComposeTask(BaseModel):
    id: str
    status: VideoComposeStatus
    stage: VideoComposeStage = ""
    stage_index: int = 0
    stage_total: int = 0
    progress: int = 0
    title: str = ""
    filename: str = ""
    clip_count: int = 0
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    mode: VideoComposeMode = "auto"
    # 实际执行的路线：规格完全一致且未裁切时是 copy，否则转码
    actual_mode: Literal["", "copy", "transcode"] = ""
    normalize_audio: bool = True
    layout: VideoComposeLayout = "single"
    group_align: VideoComposeGroupAlign = "pad"
    audio_mix: VideoComposeAudioMix = "first"
    # 旧任务没有这个字段；缺省按完整显示还原，画面不被裁切
    fit: VideoComposeFit = "contain"
    # 旧任务缺省组内同时播放
    cell_order: VideoComposeCellOrder = "together"
    # 一组几段；单屏顺序为 1，左右/上下 2 格为 2，宫格为 4 / 9
    group_size: int = 1
    group_count: int = 0
    # 逐屏编排；旧任务为空
    groups: List[VideoComposeGroup] = Field(default_factory=list)
    watermark: Optional[VideoComposeWatermark] = None
    bgm: Optional[VideoComposeBgm] = None
    transition: VideoComposeTransition = "none"
    transition_duration: float = 0.5
    quality: VideoComposeQuality = "standard"
    output_dir: str = ""
    output_path: str = ""
    output_name: str = ""
    output_size: Optional[int] = None
    error: Optional[str] = None
    plan: VideoComposePlan = Field(default_factory=VideoComposePlan)
    created_at: str
    finished_at: Optional[str] = None


class VideoComposeTasksResponse(BaseModel):
    tasks: List[VideoComposeTask] = Field(default_factory=list)


class VideoComposeStartRequest(BaseModel):
    clips: List[VideoComposeClip] = Field(min_length=1, max_length=100)
    filename: str = Field(default="", max_length=120)
    mode: VideoComposeMode = "auto"
    resolution: str = Field(default="source", pattern=r"^(auto|source|\d{2,5}x\d{2,5})$")
    fps: str = Field(default="source", pattern=r"^(source|\d{1,3}(\.\d+)?)$")
    normalize_audio: bool = True
    layout: VideoComposeLayout = "single"
    group_align: VideoComposeGroupAlign = "pad"
    audio_mix: VideoComposeAudioMix = "first"
    fit: VideoComposeFit = "contain"
    # 一屏格子同时播（默认）还是依次播：依次播时先播第 1 格，其余格子停在首帧等自己出场
    cell_order: VideoComposeCellOrder = "together"
    # 逐屏编排：每项一屏，size 之和必须等于 clips 数量；不传则按 layout 固定分段
    groups: Optional[List[VideoComposeGroup]] = None
    # 开启后成品必须重编码一次（不传 = 不加水印，保留免转码快路径）
    watermark: Optional[VideoComposeWatermark] = None
    bgm: Optional[VideoComposeBgm] = None
    transition: VideoComposeTransition = "none"
    transition_duration: float = Field(default=0.5, ge=0.2, le=2.0)
    quality: VideoComposeQuality = "standard"
    output_dir: Optional[str] = Field(default=None, max_length=1024)


class VideoComposeWatermarkImage(BaseModel):
    id: str
    width: int = 0
    height: int = 0


class VideoComposeSettings(BaseModel):
    output_dir: str
    default_output_dir: str


class VideoComposeSettingsUpdate(BaseModel):
    output_dir: str = Field(min_length=1, max_length=1024)


class VideoComposeImportRequest(BaseModel):
    dir: str = Field(min_length=1, max_length=1024)


class VideoComposeImportResponse(BaseModel):
    dir: str
    files: List[VideoComposeClipItem] = Field(default_factory=list)
    total: int = 0
    skipped: int = 0


class VideoComposeRevealRequest(BaseModel):
    task_id: str = ""
    dir: str = ""


class VideoComposeBgmFromPathRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    name: str = Field(default="", max_length=120)
