/** 高光剪辑：分析结果与候选片段。字段与 server/api/schemas/highlights.py 对齐。 */

export type HighlightKind = 'claim' | 'method' | 'conclusion' | 'story' | 'transition' | 'action'

export interface HighlightSegment {
  i: number
  start: number
  end: number
  dur: number
  first: string
  text: string
  hook: number
  insight: number
  emotion: number
  standalone: number
  /** 切片权重下的总分（钩子与独立性优先） */
  shorts: number
  /** 合集权重下的总分（信息量与情绪优先） */
  comp: number
  /** 声音强度（喊叫/笑声/掌声/动作音效）；老记录与无音轨时为 null */
  sound?: number | null
  kind: HighlightKind
  why: string
  trim: number
  risky?: boolean
  thumb: string
  /** 跨素材候选池里标注来源；单素材时为 undefined */
  materialId?: string
  materialTitle?: string
}

export interface HighlightMaterialMeta {
  title: string
  author: string
  platform: string
  cover: string
}

/**
 * 全片每一段的时间与分数。
 *
 * 分析层先用话题分段覆盖全片、打分，再只留够格的几段当候选；被筛掉的段不进
 * `segments`，但时间轴留在这里——概览条要能看出「高光集中在片子的哪一段」，
 * 只剩入选段的话色块会等宽铺满，疏密信息全丢。
 */
export interface HighlightTimelineItem {
  i: number
  start: number
  end: number
  dur: number
  shorts: number
  comp: number
  /** 是否入选高光；false 的画淡且不可点 */
  keep: boolean
}

export interface HighlightSelection {
  floor: number
  kept: number
  total: number
}

export interface HighlightRecord {
  material_id: string
  duration: number
  language: string
  engine: string
  /** model = 模型打分；rule = 未配置模型时的规则兜底 */
  origin: string
  model: string
  prompt_version: number
  cue_count: number
  transcribed_at: string
  analyzed_at: string
  material: HighlightMaterialMeta
  segments: HighlightSegment[]
  /** 老记录没有 timeline/selection：那一版不筛选，全片每段都是候选 */
  timeline?: HighlightTimelineItem[]
  selection?: HighlightSelection | null
}

export interface HighlightSourceItem {
  material_id: string
  title: string
  author: string
  platform: string
  cover: string
  duration: number
  width: number
  height: number
  analyzed: boolean
  segment_count: number
  analyzed_at: string
  /** 剧集字段与视频生成同一口径：非剧集素材全为空 */
  series_key?: string
  series_name?: string
  season_no?: number
  episode_no?: number
}

export interface HighlightSourcesResponse {
  items: HighlightSourceItem[]
  analyzed_count: number
  total: number
  offset: number
  has_more: boolean
}

export interface HighlightSourceSeason {
  season: number
  count: number
  analyzed: number
  episode_min: number
  episode_max: number
  missing: number[]
}

export interface HighlightSourceSeries {
  key: string
  name: string
  source: string
  platform_label: string
  count: number
  analyzed: number
  loose: boolean
  seasons: HighlightSourceSeason[]
}

export interface HighlightSourceSeriesResponse {
  series: HighlightSourceSeries[]
  loose: number
}

export interface HighlightTask {
  id: string
  material_id: string
  title: string
  status: 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
  stage: string
  stage_index: number
  stage_total: number
  progress: number
  segment_count: number
  duration: number
  origin: string
  error: string | null
  cached: boolean
  created_at: string
  finished_at: string | null
}

export interface HighlightTasksResponse {
  tasks: HighlightTask[]
}

export interface HighlightRenderFile {
  name: string
  duration: number
  segment: number
  material_id: string
  title: string
  size: number
  /** 多平台批量出片时的来源平台；单条出片为空 */
  platform?: string
}

export interface HighlightRenderTask {
  id: string
  kind: 'clips' | 'comp'
  ratio: 'v' | 'h'
  resolution: string
  mix: string
  subs: boolean
  hook_first: boolean
  budget: number
  status: 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
  stage: string
  stage_index: number
  stage_total: number
  /** 实际阶段表：切片没有拼接那一步 */
  stages: string[]
  progress: number
  piece_total: number
  piece_done: number
  title: string
  outputs: HighlightRenderFile[]
  output_id: string
  duration: number
  error: string | null
  created_at: string
  finished_at: string | null
  /** 多平台批量出片时的来源平台 */
  platform?: string
}

export interface HighlightRenderTasksResponse {
  tasks: HighlightRenderTask[]
}

export interface HighlightOutput {
  id: string
  kind: 'clips' | 'comp'
  ratio: 'v' | 'h'
  resolution: string
  mix: string
  subs: boolean
  hook_first: boolean
  title: string
  duration: number
  size: number
  segment_count: number
  source_count: number
  material_ids: string[]
  cover_material_id: string
  cover_segment: number
  files: HighlightRenderFile[]
  created_at: string
  task_id: string
  /** 多平台批量出片的来源平台；旧成品为空 */
  platform?: string
}

export interface HighlightOutputsResponse {
  items: HighlightOutput[]
  total_size: number
}

// ---------------------------------------------------------------- 一键出片

/** 出片配方：尺寸、时长与字数上限只由后端下发，前端不再抄一份。 */
export interface HighlightPlatform {
  code: string
  label: string
  short: string
  ratio: 'v' | 'h'
  resolution: string
  max_duration: number
  max_title: number
  max_tags: number
}

export interface HighlightPlatformsResponse {
  items: HighlightPlatform[]
}

export interface HighlightAutoPick {
  material_id: string
  i: number
  start: number
  end: number
  dur: number
  start_offset?: number
  kind: string
  score: number
  first: string
  text: string
  thumb: string
  why: string
}

export interface HighlightAutoPreview {
  material_id: string
  analyzed: boolean
  duration: number
  title: string
  kind?: 'clips' | 'comp'
  hook_first?: boolean
  preset?: HighlightPreset
  picks: HighlightAutoPick[]
  /** 平台码 → 该平台要出的段号；不同平台时长上限不同，选段可能不一样 */
  platform_picks: Record<string, number[]>
  files: number
  output_seconds: number
  /** 预估耗时（秒） */
  seconds: number
  bytes: number
  /** 其中分析占多少秒；已分析过为 0 */
  analysis_seconds: number
  note: string
  warnings: string[]
}

export interface HighlightAutoFile {
  platform: string
  name: string
  duration: number
  segment: number
  material_id: string
  size: number
  output_id: string
  index: number
  /** 发布页作品 ID：{输出记录 id}-{序号} */
  work_id: string
}

export interface HighlightAutoClipMeta {
  i: number
  title: string
  desc: string
}

export interface HighlightAutoBundle {
  /** 整批标题候选（ZIP 里的 meta.json 仍用这份） */
  titles: string[]
  /** 整批合并简介 */
  desc: string
  tags: string[]
  cover: string
  /** 每段一套的发布文案；载入发布时按成品所属段取 */
  items?: HighlightAutoClipMeta[]
}

export type HighlightSubStyle = 'classic' | 'bold_yellow' | 'boxed' | 'safe_top'

export type HighlightPreset = 'general' | 'talk' | 'drama' | 'action'

export interface HighlightAutoJob {
  id: string
  material_id: string
  title: string
  status: 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
  stage: string
  stage_index: number
  stages: string[]
  progress: number
  platforms: string[]
  per: number
  limit: number
  kind?: 'clips' | 'comp'
  hook_first?: boolean
  preset?: HighlightPreset
  subs: boolean
  sub_style?: HighlightSubStyle
  bundle: boolean
  mix?: 'skip' | 'blur' | 'black'
  picks: HighlightAutoPick[]
  platform_picks: Record<string, number[]>
  files: HighlightAutoFile[]
  duration: number
  size: number
  note: string
  warnings: string[]
  bundle_meta: HighlightAutoBundle | null
  error: string | null
  created_at: string
  finished_at: string | null
  applied_at: string
  /** 编辑后待重出的平台；跑完清空 */
  dirty_platforms: string[]
}

export interface HighlightAutoJobsResponse {
  items: HighlightAutoJob[]
}
