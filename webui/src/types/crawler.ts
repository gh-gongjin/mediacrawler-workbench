export type CreatorScope = 'latest' | 'all' | 'since'
export type CreatorResume = 'none' | 'newer' | 'older'
export type HeadlessMode = 'auto' | 'headless' | 'headed'

export interface CrawlerConfig {
  platform: string
  login_type: string
  crawler_type: string
  keywords: string
  specified_ids: string
  creator_ids: string
  // 平台配置里保存的账号槽；空串表示平台默认账号
  account_id: string
  creator_scope: CreatorScope
  creator_since_date: string
  creator_resume?: CreatorResume
  creator_boundary?: number
  creator_boundary_id?: string
  creator_totals?: Record<string, number>
  creator_skip_collected?: boolean
  start_page: number
  enable_comments: boolean
  enable_sub_comments: boolean
  enable_media: boolean
  /** YouTube 下载媒体时附带平台字幕：'' / 'zh' / 'zh,en' / 'en' */
  subtitle_langs?: string
  save_option: string
  cookies: string
  headless: HeadlessMode
  max_notes_count: number | null
  max_comments_count: number | null
  /** 首页推荐流预览：只拉候选列表给用户勾选，不入库 */
  preview_only?: boolean
}

export interface CrawlerProgressTargets {
  unit: 'keyword' | 'content' | 'creator'
  units: number
  max_contents: number
  discovered_contents?: number | null
  max_comments: number
  max_contents_per_unit: number
  max_comments_per_content: number
  comments_enabled: boolean
  creator_scope?: CreatorScope | null
  creator_since_date?: string | null
  creator_resume?: 'newer' | 'older' | null
  creator_boundary?: number | null
}

export interface CrawlerFailure {
  target: string
  reason: 'unparsed' | 'unresolved' | 'unavailable' | 'error'
  detail: string
}

export interface CrawlerProgress {
  run_id: string
  started_at: string | null
  finished_at: string | null
  platform: string | null
  crawler_type: string | null
  save_option: string | null
  origin?: 'manual' | 'auto' | 'mobile'
  queries?: string[]
  /** 详情模式下「用户输入的链接 -> 作品标题」，采集器拿到详情后回写 */
  titles?: Record<string, string>
  tracking: boolean
  counting?: boolean
  /** 本地已有、被跳过的作品数（后端 crawl_progress 的 state["skipped"]） */
  skipped?: number
  counts: {
    contents: number
    comments: number
  }
  targets: CrawlerProgressTargets | null
  failures?: CrawlerFailure[]
  updated_at: number | null
  stopped?: boolean
  stop_reason?: string | null
  stop_detail?: string | null
}

export type CrawlerRunStatus = 'idle' | 'running' | 'stopping' | 'error'

export interface CrawlerStatus {
  status: CrawlerRunStatus
  platform: string | null
  crawler_type: string | null
  started_at: string | null
  error_message: string | null
  progress: CrawlerProgress | null
  /** 跨平台并发时各平台的运行明细（平台名 -> 状态） */
  platforms?: Record<string, CrawlerStatus>
}

export type CrawlRunState = 'running' | 'completed' | 'failed' | 'stopped' | 'retried'

export interface CrawlRun {
  run_id: string
  started_at: string | null
  finished_at: string | null
  platform: string | null
  crawler_type: string | null
  save_option: string | null
  origin?: 'manual' | 'auto' | 'mobile'
  queries: string[]
  /** 详情模式下「用户输入的链接 -> 作品标题」 */
  titles?: Record<string, string>
  targets: CrawlerProgressTargets | null
  counts: {
    contents: number
    comments: number
  }
  /** 本地已有、被跳过的作品数（与历史分类 run_history.classify 同源） */
  skipped?: number
  stopped?: boolean
  stop_reason?: string | null
  stop_detail?: string | null
  /** 无头被平台拦下、已自动改用有头重跑：这一条是那次被接管的尝试 */
  retried_headed?: boolean
  failures?: CrawlerFailure[]
  /** 启动请求的快照（登录方式、账号、是否预览等），重试与展示用 */
  settings?: Record<string, unknown> | null
  /** 搜索模式的断点：中断时最后完成的页，续跑时从下一页继续 */
  checkpoint?: {
    mode?: string
    keyword_index?: number
    page?: number
    keyword?: string
  } | null
  state: CrawlRunState
  stopping?: boolean
  vault_item_id?: string | null
  library_material_id?: string | null
}

export interface LogEntry {
  id: number
  timestamp: string
  level: 'info' | 'warning' | 'error' | 'success' | 'debug'
  message: string
}

export interface DataFile {
  name: string
  path: string
  platform?: string
  size: number
  modified_at: number
  record_count: number | null
  type: string
}

export interface Platform {
  value: string
  label: string
  icon: string
}

export interface ConfigOption {
  value: string
  label: string
}

export interface DataRun {
  id: string
  kind: 'run' | 'legacy'
  platform: string
  crawler_type: string
  queries: string[]
  // 详情任务「原始输入 -> 作品标题」，后端回填后列表用它替代一串链接
  titles?: Record<string, string>
  save_option: string | null
  started_at: string | null
  finished_at: string | null
  targets?: CrawlerProgressTargets | null
  notes: number
  comments: number
}

export interface DataSummary {
  notes: number
  comments: number
  files: number
  total_size: number
  latest_modified_at: number | null
  platforms: Array<{
    value: string
    notes: number
    comments: number
    files: number
  }>
}

export interface LocalMediaFile {
  path: string
  url: string
  size: number
  mime: string
}

export interface LocalVideo extends LocalMediaFile {
  download_url: string
}

export interface LocalMediaCover {
  path: string
  url: string
}

export interface LocalMedia {
  video?: LocalVideo
  cover?: LocalMediaCover
  images?: LocalMediaFile[]
}

export interface NoteRecord {
  id: string
  platform: string
  title: string
  desc: string
  author: string
  likes: number
  collected: number
  comments: number
  shares: number
  keyword: string
  url: string
  published_at: number | string | null
  media: string[]
  tags: string[]
  source_file: string
  local_media?: LocalMedia | null
  raw: Record<string, unknown>
}

export interface CommentRecord {
  id: string
  platform: string
  content: string
  author: string
  likes: number
  note_id: string
  parent_id: string
  reply_to?: string
  ip_location?: string
  avatar?: string
  sub_count: number
  published_at: number | string | null
  source_file: string
  replies?: CommentRecord[]
  raw: Record<string, unknown>
}

export interface CreatorCandidate {
  creator_id: string
  sec_uid: string
  nickname: string
  unique_id: string
  short_id: string
  follower_count: number
  aweme_count: number
  avatar: string
}

export interface CreatorResolveResult {
  query: string
  candidates: CreatorCandidate[]
  error: string | null
}

export interface CreatorFavorite {
  platform: string
  creator_id: string
  nickname: string
  unique_id: string
  avatar: string
  source: string
  creator_hash: string
  tags?: string[]
  legacy_creator_ids?: string[]
  legacy_creator_hashes?: string[]
  account_status?: 'active' | 'deactivated' | 'private' | ''
  created_at: string
  updated_at: string
  position: number
  /** 比上次点开这个创作者更新的作品数；0 表示没有未读 */
  unread_count?: number
  /** 未读作品里最新一条的发布时间（秒） */
  latest_unread_at?: number
}

export interface CreatorPost {
  id: string
  title: string
  cover: string
  likes: number
  comments: number
  shares: number
  published_at: number
  url: string
}

export interface AccountHealthItem {
  platform: string
  account_id: string
  status: 'healthy' | 'cooldown' | 'verify_required' | 'expired'
  risk_count: number
  cooldown_remaining: number
  last_detail: string
  updated_at: string
}

export interface RadarRule {
  id: string
  keyword: string
  platforms: string[]
  interval_hours: number
  max_notes: number
  min_likes: number
  enable_media: boolean
  enable_comments: boolean
  enabled: boolean
  last_run_at: number
  last_run_text: string
  created_at: string
}

export interface AggregateSearchCandidate {
  platform: string
  run_id: string
  aweme_id: string
  title: string
  cover: string
  author: string
  liked_count: number
  duration_ms: number
  kind: 'video' | 'gallery'
  url: string
  collected: boolean
}

export interface AggregateSearchPreviewResult {
  platforms: Array<{
    platform: string
    run_id: string
    running: boolean
    fetched: number
    fetched_at: string | null
  }>
  running_platforms: string[]
  candidates: AggregateSearchCandidate[]
}

export interface CreatorPostsResult {
  creator_id: string
  nickname: string
  avatar: string
  creator_hash: string
  aweme_count: number
  account_status?: 'active' | 'deactivated' | 'private' | ''
  posts: CreatorPost[]
  cursor: string
  has_more: boolean
}

export interface CollectedCreatorPost {
  id: string
  title: string
  url: string
  cover: string
  likes: number
  comments: number
  /** 下载成品没有作品发布时间，是 null */
  published_at: number | null
  local_video: string
  local_download: string
  /** 链接下载成品的本地路径（相对数据目录）；整理记录没有这一项 */
  local_path?: string
  video_bytes: number
  source_file: string
}

export interface CollectedCreatorPostsResult {
  creator_hash: string
  total: number
  /** 全部作品 id；items 只包含当前页 */
  ids?: string[]
  newest_published_at?: number
  oldest_published_at?: number
  newest_published_id?: string
  oldest_published_id?: string
  items: CollectedCreatorPost[]
}

export interface ContentFavorite {
  platform: string
  note_id: string
  title: string
  desc: string
  author: string
  likes: number
  collected: number
  comments: number
  shares: number
  keyword: string
  url: string
  published_at: number | string | null
  media: string[]
  tags: string[]
  source_file: string
  saved_at: string
  available: boolean
  cover: string
  creator_hash: string
  creator_favorited: boolean
  local_media?: LocalMedia | null
}

export interface ContentCreatorResolve {
  platform: string
  creator_id: string
  nickname: string
  unique_id: string
  short_id: string
  avatar: string
  follower_count: number
  creator_hash: string
  source: string
  favorited: boolean
}

export interface RecordListResponse<T> {
  items: T[]
  total: number
  total_captured?: number
  page: number
  page_size: number
  platforms: Record<string, number>
}

export type RecordKind = 'note' | 'comment'
export type RecordSort = 'time' | 'likes'

export type TrackingInterval = 3 | 6 | 12 | 24

export interface PlatformTrackingSettings {
  interval_hours: TrackingInterval
  per_creator: number
  comments_enabled: boolean
  comments_count: number
  media_enabled: boolean
}

export interface AutoTrackingSettings extends PlatformTrackingSettings {
  enabled: boolean
  /** 平铺字段镜像抖音分片，仅为兼容旧端；新代码读写 per_platform */
  per_platform: Record<string, PlatformTrackingSettings>
}

export interface TrackedCreator {
  platform: string
  creator_id: string
  nickname: string
  unique_id: string
  avatar: string
}

export interface AutoTrackingCurrent extends TrackedCreator {
  run_id: string
  started_at: number
}

export type AutoTrackingFailureReason =
  | 'risk_control'
  | 'unavailable'
  | 'error'
  | 'login_required'
  | 'human_verification'
  | 'interrupted'

export interface AutoTrackingFailure {
  reason: AutoTrackingFailureReason
  detail: string
  at: number
}

export type AutoTrackingPauseReason = 'login_required' | 'risk_control'

export interface AutoTrackingPlatformPause {
  reason: AutoTrackingPauseReason
  detail: string
  /** 0 表示等登录恢复；>0 表示到该时间点自动恢复 */
  until: number
}

export interface AutoTrackingRiskBackoff {
  strikes: number
  until: number
}

export interface AutoTrackingRuntime {
  last_run_at: number
  next_run_at: number
  next_run_at_by_platform: Record<string, number>
  cycle_active: boolean
  cycle_total: number
  cycle_done: number
  current: AutoTrackingCurrent | null
  queue: TrackedCreator[]
  failures: Record<string, AutoTrackingFailure>
  login_paused: boolean
  platform_paused: Record<string, AutoTrackingPlatformPause>
  risk_backoff: Record<string, AutoTrackingRiskBackoff>
}

export interface AutoTrackingState {
  settings: AutoTrackingSettings
  creators: TrackedCreator[]
  runtime: AutoTrackingRuntime
}
