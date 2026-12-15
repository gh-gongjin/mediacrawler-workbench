export type VideoComposeStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'

export type VideoComposeStage = '' | 'probing' | 'preparing' | 'concat' | 'finalizing'

export type VideoComposeMode = 'auto' | 'transcode'

export type VideoComposeActualMode = '' | 'copy' | 'transcode'

export type VideoComposeClipKind = 'material' | 'import' | 'image'

export type VideoComposeSource = 'social' | 'video' | 'web' | 'local' | 'compose' | 'other'

/** 单屏画面版式：一段一屏，或一屏分成 2 格 / 4 格 / 9 格 */
export type VideoComposePresetLayout = 'single' | 'lr' | 'tb' | 'grid2x2' | 'grid3x3'

/** 成品版式：各屏版式不一致时后端记为 mixed */
export type VideoComposeLayout = VideoComposePresetLayout | 'mixed'

/** 一屏的编排：组内同时播放，组与组按顺序拼接 */
export interface VideoComposeGroup {
  /** 这一屏放几段（1–9） */
  size: number
  layout: VideoComposePresetLayout
}

/** 同组内短片段不足组时长时补黑还是循环 */
export type VideoComposeGroupAlign = 'pad' | 'loop'

/** 多格画面的声音来源 */
export type VideoComposeAudioMix = 'first' | 'mix' | 'mute'

/** 一屏格子的播放方式：同时播放（组时长取最长）/ 依次播放（先左后右，组时长取和） */
export type VideoComposeCellOrder = 'together' | 'sequence'

/** 片段放进格子时的适配方式：铺满裁切 / 完整显示（等比缩放并补黑边） */
export type VideoComposeFit = 'cover' | 'contain' | 'blur'
export type VideoComposeTransition = 'none' | 'fade' | 'dissolve'
export type VideoComposeQuality = 'fast' | 'standard' | 'high'

/** 水印落在九宫格的哪一格 */
export type VideoComposeWatermarkPosition =
  | 'tl' | 'tc' | 'tr'
  | 'ml' | 'mc' | 'mr'
  | 'bl' | 'bc' | 'br'

/** 文字水印字重（内置思源黑体，不依赖系统字体） */
export type VideoComposeWatermarkWeight = 'regular' | 'bold'

/** 角标相对文字的位置 */
export type VideoComposeWatermarkIconLayout = 'left' | 'top'

/** 水印字体来源：内置随包 / 本机系统字体 / 用户导入 */
export type VideoComposeWatermarkFontKind = 'builtin' | 'system' | 'custom'

export interface VideoComposeWatermarkFont {
  id: string
  kind: VideoComposeWatermarkFontKind
  /** 导入字体的显示名；内置与系统字体由前端按 id 取文案 */
  name: string
  available: boolean
  /** 是否有独立粗体字重文件（没有时由浏览器/渲染端模拟加粗） */
  bold: boolean
}

export interface VideoComposeWatermarkFontList {
  fonts: VideoComposeWatermarkFont[]
}

export interface VideoComposeWatermarkFontUpload {
  id: string
  name: string
}

/** 成片水印：文字或图片；开启后必须重编码一次 */
export interface VideoComposeWatermark {
  type: 'text' | 'image'
  /** 文字内容（type=text 时使用，最多 60 字） */
  text: string
  /** 上传接口返回的图片 id（type=image 时使用） */
  image_id: string
  /** 文字字重 */
  weight: VideoComposeWatermarkWeight
  /** 字体：hei/song/kai 随包，xingkai/lishu 读系统字体，其余为导入字体 id */
  font: string
  /** 文字颜色 #rrggbb */
  color: string
  /** 文字描边（按底色自动取反差色） */
  stroke: boolean
  /** 叠加在文字旁边的角标图片 id（可空） */
  icon_id: string
  icon_layout: VideoComposeWatermarkIconLayout
  position: VideoComposeWatermarkPosition
  /** 字号 / 图片最大边占画面短边的百分比 */
  size: number
  /** 不透明度 5–100 */
  opacity: number
}

export interface VideoComposeWatermarkImage {
  id: string
  width: number
  height: number
}

export interface VideoComposeBgm {
  audio_id: string
  name: string
  volume: number
  orig_volume: number
  loop: boolean
  fade_out: number
}

export interface VideoComposeBgmUpload {
  id: string
  name: string
  duration: number
}

export interface VideoComposeClipItem {
  id: string
  kind: VideoComposeClipKind
  title: string
  source: VideoComposeSource
  platform_label: string
  /** 剧集解析：从标题里的「第N季 / 第N集」得出，供「按剧分组」用 */
  series_key?: string
  series_name?: string
  /** 0 表示标题没标季 */
  season_no?: number
  /** 0 表示解析不出集数 */
  episode_no?: number
  /** 素材库带来的作者昵称；本机导入为空 */
  author: string
  local_path: string
  local_dir: string
  duration: number
  width: number
  height: number
  fps: number
  size: number
  has_audio: boolean
  cover: string
  preview_url: string
  thumb_url: string
}

export interface VideoComposeSeriesSeason {
  season: number
  /** 本季解析出集号的片段数（同一集多个文件只算一条） */
  count: number
  episode_min: number
  episode_max: number
  /** 区间内缺失的集号，过长时不返回 */
  missing: number[]
}

export interface VideoComposeSeriesItem {
  key: string
  name: string
  source: VideoComposeSource
  platform_label: string
  count: number
  /** 全剧都没标季：界面上把这一季显示成「作品」 */
  loose: boolean
  seasons: VideoComposeSeriesSeason[]
}

export interface VideoComposeSeriesResponse {
  series: VideoComposeSeriesItem[]
  /** 未归入任何剧的片段数 */
  loose: number
}

export interface VideoComposeClipListResponse {
  items: VideoComposeClipItem[]
  /** 过滤后的总数，不受分页影响 */
  total: number
  counts: Record<string, number>
  /** 本页起始下标；后端老版本不返回时为 undefined */
  offset?: number
  /** 还有下一页时后端返回 true */
  has_more?: boolean
}

export interface VideoComposeClip {
  kind: VideoComposeClipKind
  ref: string
  start: number
  end?: number | null
  duration?: number | null
  ken_burns?: boolean
  speed?: number
  volume?: number
  rotate?: 0 | 90 | 180 | 270
}

export interface VideoComposePlan {
  clips: VideoComposeClip[]
  mode: VideoComposeMode
  resolution: string
  fps: string
  normalize_audio: boolean
  /** 旧任务记录里没有这几个字段，缺省即单屏顺序拼接 */
  layout?: VideoComposeLayout
  group_align?: VideoComposeGroupAlign
  audio_mix?: VideoComposeAudioMix
  /** 旧任务没有这个字段；缺省按完整显示还原 */
  fit?: VideoComposeFit
  /** 旧任务没有这个字段；缺省组内同时播放 */
  cell_order?: VideoComposeCellOrder
  /** 逐屏编排；旧任务为空，按 layout 固定分段还原 */
  groups?: VideoComposeGroup[]
  bgm?: VideoComposeBgm | null
  transition?: VideoComposeTransition
  transition_duration?: number
  quality?: VideoComposeQuality
  filename: string
  output_dir: string
}

export interface VideoComposeTask {
  id: string
  status: VideoComposeStatus
  stage: VideoComposeStage
  stage_index: number
  stage_total: number
  progress: number
  title: string
  filename: string
  clip_count: number
  duration: number
  width: number
  height: number
  fps: number
  mode: VideoComposeMode
  actual_mode: VideoComposeActualMode
  normalize_audio: boolean
  layout: VideoComposeLayout
  group_align: VideoComposeGroupAlign
  audio_mix: VideoComposeAudioMix
  fit: VideoComposeFit
  /** 一屏格子同时播还是依次播 */
  cell_order: VideoComposeCellOrder
  /** 一组几段：各屏段数一致时是那一屏的段数，否则为 1 */
  group_size: number
  group_count: number
  /** 逐屏编排；旧任务为空 */
  groups: VideoComposeGroup[]
  watermark?: VideoComposeWatermark | null
  bgm?: VideoComposeBgm | null
  transition?: VideoComposeTransition
  transition_duration?: number
  quality?: VideoComposeQuality
  output_dir: string
  output_path: string
  output_name: string
  output_size: number | null
  error: string | null
  plan: VideoComposePlan
  created_at: string
  finished_at: string | null
}

export interface VideoComposeTasksResponse {
  tasks: VideoComposeTask[]
}

export interface VideoComposeSettings {
  output_dir: string
  default_output_dir: string
}

export interface VideoComposeFolderItem {
  name: string
  path: string
}

export interface VideoComposeFolderPlace {
  key: string
  path: string
}

export interface VideoComposeFolderList {
  current: string
  parent: string
  segments: VideoComposeFolderItem[]
  entries: VideoComposeFolderItem[]
  places: VideoComposeFolderPlace[]
  roots: VideoComposeFolderItem[]
  truncated: boolean
}

export interface VideoComposeImportResponse {
  dir: string
  files: VideoComposeClipItem[]
  total: number
  skipped: number
}

export interface VideoComposeStartPayload {
  clips: VideoComposeClip[]
  filename?: string
  mode?: VideoComposeMode
  resolution?: string
  fps?: string
  normalize_audio?: boolean
  /** 逐屏编排；不传则按 layout 固定分段 */
  groups?: VideoComposeGroup[]
  layout?: VideoComposeLayout
  group_align?: VideoComposeGroupAlign
  audio_mix?: VideoComposeAudioMix
  fit?: VideoComposeFit
  /** 一屏格子同时播（默认）还是依次播 */
  cell_order?: VideoComposeCellOrder
  /** 开启后成品必须重编码一次（不传 = 不加水印） */
  watermark?: VideoComposeWatermark | null
  bgm?: VideoComposeBgm | null
  transition?: VideoComposeTransition
  transition_duration?: number
  quality?: VideoComposeQuality
  output_dir?: string
}

/** 合成台上的一个片段：素材 id + 裁切区间，仅前端使用 */
export interface ComposeClip {
  uid: string
  item: VideoComposeClipItem
  start: number
  end: number
  ken_burns?: boolean
  speed?: number
  volume?: number
  rotate?: 0 | 90 | 180 | 270
}
