export interface PublishVisibility {
  code: string
  label: string
  hint: string
}

export interface PublishFieldOption {
  value: string
  label: string
}

export interface PublishFieldSpec {
  key: string
  label: string
  kind: string
  required: boolean
  options: PublishFieldOption[]
  hint: string
}

export interface PublishChannelCapabilities {
  scheduled: boolean
  cover: boolean
  playlist: boolean
  subtitles: boolean
  resumable: boolean
  progress: boolean
  zero_config?: boolean
}

export type PublishAuthState = 'saved' | 'expired' | 'incomplete' | 'missing'

export interface PublishAuthStatus {
  platform: string
  configured: boolean
  state: PublishAuthState
  label: string
  account_name: string
  checked_at: string
  note: string
}

export interface PublishQuota {
  used: number
  limit: number
  reset_at: string
}

/** 发布授权状态，与「采集登录」的 auth 快照语义分开（docs/14 §4.2）。 */
export interface PublishAuthorization {
  authorized: boolean
  state: string
  label: string
  reason: string
  account_name: string
  checked_at: string
  masked_client_id: string
  client_id: string
  quota: PublishQuota
}

export interface PublishChannel {
  code: string
  name: string
  label: string
  implemented: boolean
  ready: boolean
  reason: string
  auth: PublishAuthStatus
  capabilities: PublishChannelCapabilities
  /** 该通道真正支持的可见性码（Studio 没有「公开」） */
  visibilities?: string[]
  credential_source?: string
  authorized?: boolean
  authorization?: PublishAuthorization
  quota?: PublishQuota
  default?: boolean
}

export interface PublishPlatform {
  code: string
  name: string
  group: string
  planned: boolean
  available: boolean
  default_visibility: string
  visibilities: PublishVisibility[]
  fields: PublishFieldSpec[]
  channels: PublishChannel[]
  auth: PublishAuthStatus | null
  publish_ready: boolean
  unavailable_reason: string
}

export interface PublishPlatformListResponse {
  platforms: PublishPlatform[]
  notes: string[]
  implemented_channels: number
  notice: string
}

export interface PublishWork {
  id: string
  title: string
  author: string
  source: string
  platform_label: string
  path: string
  size: number
  duration: number
  width: number
  height: number
  fps: number
  vcodec: string
  has_audio: boolean
  has_subtitle: boolean
  subtitle_langs: string[]
  cover: string
  thumb_url: string
  ready: boolean
  /** 画幅：tall 竖屏 / wide 横屏 / square 方形；还没探测时为空串 */
  ratio: PublishWorkRatio | ''
  /** 时长档位：s ≤60 秒 / m 1–3 分 / l >3 分；还没探测时为空串 */
  duration_bucket: PublishWorkDuration | ''
  probed: boolean
  /** 已成功发布过的次数；>0 的条目默认不进「待发布」列表 */
  published: boolean
  published_count: number
}

/** 画幅筛选项：只按素材自身比例分，不掺任何平台的专有概念 */
export type PublishWorkRatio = 'tall' | 'wide' | 'square'
/** 时长筛选项：客观档位，同样是平台无关口径 */
export type PublishWorkDuration = 's' | 'm' | 'l'

export interface PublishWorksParams {
  ratio?: PublishWorkRatio | 'all'
  duration?: PublishWorkDuration | 'all'
  /** 只看有字幕的成品 */
  subtitled?: boolean
  /** 把已发布过的也列进来（默认只列待发布） */
  includePublished?: boolean
}

export interface PublishWorkListResponse {
  items: PublishWork[]
  /** 过滤后的总数，不受分页影响 */
  total: number
  counts: Record<string, number>
  /** 本页起始下标；后端老版本不返回时为 undefined */
  offset?: number
  /** 还有下一页时后端返回 true */
  has_more?: boolean
}

export interface PublishTitleSuggestion {
  title: string
  style: string
  reason: string
}

export interface PublishTitleSuggestResponse {
  items: PublishTitleSuggestion[]
  used_ai: boolean
  note: string
}

// --- M3 发布任务与记录（docs/14 §5/§6）---------------------------------

export type PublishTaskStatus =
  | 'queued'
  | 'preparing'
  | 'uploading'
  | 'verifying'
  | 'succeeded'
  | 'failed'
  | 'canceled'

export interface PublishTask {
  id: string
  work_id: string
  title: string
  platform: string
  platform_name: string
  channel: string
  channel_label: string
  requested_visibility: string
  actual_visibility: string
  platform_item_id: string
  platform_url: string
  warnings: string[]
  verified: boolean
  status: PublishTaskStatus
  stage: string
  progress: number
  error: string
  retry_count: number
  created_at: string
  finished_at: string
  scheduled_at?: string
}

export interface PublishTaskListResponse {
  items: PublishTask[]
  total: number
  counts: Record<string, number>
}

export interface PublishTaskCreate {
  work_id: string
  platforms: string[]
  channels: Record<string, string>
  /** 平台码 → 可见性码；不传则按平台默认（YouTube 私密） */
  visibilities?: Record<string, string>
  title: string
  description: string
  tags: string[]
  duration: number
  options: Record<string, boolean>
  scheduled_at?: string
}

export interface PublishTaskCreateResponse {
  task_ids: string[]
  tasks: PublishTask[]
  duplicates: PublishTask[]
}

export interface PublishTaskDeleteResponse {
  ok: boolean
  id: string
}

// --- M1 发布授权 ---------------------------------------------------------

export interface OAuthStartResponse {
  auth_url: string
  state: string
  expires_at: string
}

export interface OAuthStatusResponse {
  status: string
  authorized: boolean
  reason: string
}

export interface PublishAuthStatusResponse {
  youtube: {
    studio: PublishAuthorization
    api_v3: PublishAuthorization
  }
  bilibili: PublishAuthorization
  douyin: PublishAuthorization
  oauth: OAuthStatusResponse
}

export interface StudioStatusResponse {
  authorized: boolean
  account_name: string
  checked_at: string
  reason: string
}
