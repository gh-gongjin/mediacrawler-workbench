export type LinkOptionSource = 'ytdlp' | 'direct' | 'stream'

export interface LinkOption {
  id: string
  label: string
  format: string
  codec: string
  size: number | null
  height: number | null
  source: LinkOptionSource
}

export interface SniffedMedia {
  id: string
  url: string
  name: string
  kind: 'direct' | 'stream'
  label: string
  format: string
  merge: boolean
  size: number | null
}

export interface LinkParseResult {
  parse_id: string
  url: string
  source: 'ytdlp' | 'sniff' | 'gallery'
  title: string
  site: string
  duration: number | null
  thumbnail: string
  options: LinkOption[]
  sniffed: SniffedMedia[]
  notice: string
  elapsed: number
  save_dir: string
}

export type LinkDownloadStatus =
  | 'queued'
  | 'downloading'
  | 'merging'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'canceled'
  | 'rejected'

export type LinkDownloadPhase =
  | 'parsing'
  | 'downloading'
  | 'merging'
  | 'verifying'
  | 'done'
  | 'failed'

export type LinkDownloadErrorCode =
  | 'login_required'
  | 'geo_blocked'
  | 'rate_limited'
  | 'unsupported'
  | 'disk_full'
  | 'network'

export interface LinkDownloadJob {
  id: string
  title: string
  filename: string
  path: string
  quality: string
  source: string
  entry: 'web' | 'video' | 'pan'
  /** 采集结果按来源分页签：手机分享的自媒体作品走下载通道，但算自媒体 */
  catalog?: 'social' | 'video' | 'web' | 'pan'
  status: LinkDownloadStatus
  size: number | null
  downloaded: number
  progress: number | null
  error: string | null
  phase?: LinkDownloadPhase | null
  speed_bps?: number
  eta_seconds?: number | null
  track_index?: number | null
  track_total?: number | null
  track_label?: string
  error_code?: LinkDownloadErrorCode | string | null
  download_mode?: string
  fragment_concurrency?: number | null
  url: string
  /** 展示用平台名（优酷 / 抖音…）；普通网页为空，界面回退域名 */
  platform?: string
  media_url: string
  thumbnail: string
  group_id: string | null
  created_at: string
  finished_at: string | null
  queued_at: string | null
  queue_position: number | null
  attempts: number
  manual: boolean
  vault_deleted?: boolean
}

export interface LinkDownloadJobsResponse {
  jobs: LinkDownloadJob[]
  save_dir: string
}

export interface LinkDownloadGroup {
  id: string
  name: string
  parent_id?: string | null
  entry: 'web' | 'video' | 'pan' | 'social'
  created_at: string
}

export interface LinkDownloadGroupsResponse {
  groups: LinkDownloadGroup[]
}

export interface DownloadSettings {
  concurrency: number
  queue_capacity: number
  same_site: number
  priority_manual: boolean
  queue_timeout_minutes: number
  retry: number
  history_limit: number
  proxy: string
  adaptive_concurrency?: boolean
  direct_connections?: number
}

export interface DownloadSettingsResponse extends DownloadSettings {
  paused: boolean
}

export interface DownloadQueueStats {
  running: number
  queued: number
  concurrency: number
  capacity: number
  same_site: number
  rejected_today: number
}

export interface DownloadQueueResponse {
  settings: DownloadSettings
  paused: boolean
  running: LinkDownloadJob[]
  queued: LinkDownloadJob[]
  rejected: LinkDownloadJob[]
  stats: DownloadQueueStats
}

export type WatermarkQuality = 'fast' | 'balanced' | 'small'
export type WatermarkStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
export type WatermarkSourceKind = 'download' | 'material'
export type WatermarkMediaKind = 'video' | 'image'

/** 去水印的输入：链接下载任务 id，或素材库里的媒体文件相对路径 */
export interface WatermarkTarget {
  source_kind: WatermarkSourceKind
  source_ref: string
}

/** 水印框按 0~1 比例记录，换分辨率后仍对得上同一块区域 */
export interface WatermarkRegion {
  x: number
  y: number
  w: number
  h: number
}

export interface WatermarkQualityOption {
  id: WatermarkQuality
  label: string
  codec: string
  detail: string
  eta_seconds: number
  estimate_bytes: number
  recommended: boolean
}

export interface WatermarkTask {
  id: string
  source_kind: WatermarkSourceKind
  source_ref: string
  media_kind: WatermarkMediaKind
  title: string
  filename: string
  quality: WatermarkQuality
  region: WatermarkRegion
  regions?: WatermarkRegion[]
  method?: string
  status: WatermarkStatus
  progress: number
  eta_seconds: number | null
  duration: number
  source_size: number
  output_name: string
  output_size: number | null
  error: string | null
  created_at: string
  finished_at: string | null
}

export interface WatermarkInspect {
  source_kind: WatermarkSourceKind
  source_ref: string
  media_kind: WatermarkMediaKind
  title: string
  filename: string
  duration: number
  width: number
  height: number
  fps: number
  size: number
  preview_url: string
  region: WatermarkRegion
  regions?: WatermarkRegion[]
  region_source: 'preset' | 'default'
  lama_ready?: boolean
  options: WatermarkQualityOption[]
  task: WatermarkTask | null
}

export interface WatermarkLamaStatus {
  ready: boolean
  runtime_ready: boolean
  status: 'idle' | 'downloading' | 'ready' | 'error'
  percent: number
  error?: string
}

/** 内容提取(网页文章)的预览结果 */
export interface ContentExtractResult {
  url: string
  title: string
  author: string
  published_at: number
  markdown: string
  excerpt: string
  images: string[]
  videos: string[]
  embeds: string[]
  word_count: number
  elapsed: number
  notice: string
  rendered_by?: 'static' | 'browser'
}

export interface ContentDiscoverItem {
  url: string
  title: string
  same_host: boolean
  path_match: boolean
}

export interface ContentDiscoverResponse {
  url: string
  title: string
  total: number
  items: ContentDiscoverItem[]
}

export interface ContentBatchSaveItem {
  url: string
  ok: boolean
  article_id?: string
  title?: string
  images_saved?: number
  videos_saved?: number
  error?: string
}

export interface ContentBatchSaveResponse {
  total: number
  succeeded: number
  failed: number
  results: ContentBatchSaveItem[]
}

export interface ContentSaveResult {
  article_id: string
  title: string
  images_saved: number
  videos_saved: number
  media_failed: number
  notice: string
  record_path: string
}

/** 已保存到素材库的网页文章（最近提取记录） */
export interface ContentSavedItem {
  article_id: string
  title: string
  author: string
  url: string
  host: string
  saved_at: number
  word_count: number
  image_count: number
  video_count: number
  cover: string
}

export interface ContentRecentResponse {
  items: ContentSavedItem[]
  total: number
}

export interface ContentSavedDetail extends ContentSavedItem {
  markdown: string
  excerpt: string
  published_at: number
  notice: string
  images: string[]
  videos: string[]
}
