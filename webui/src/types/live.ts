// 直播能力的前端契约，字段与 server/api/routers/live.py 保持一致。

export interface LiveSettings {
  max_concurrency: number
  queue_capacity: number
  auto_record: boolean
  prefetch_enabled: boolean
  prefetch_max_mb: number
  reconnect_max: number
  record_max_gb: number
  // 只看不录的环形缓冲长度（秒）：调大只影响观看时的临时分片占用，
  // 换来补录时前面那段还在盘上。
  watch_buffer_seconds: number
  watch_flv_direct?: boolean
  auto_highlights?: boolean
  disk_auto_prune?: boolean
  auto_split_minutes?: number
  webhook_url?: string
}

export interface LiveSettingsResponse extends LiveSettings {
  running: number
  recording: number
  watching: number
  queued: number
  effective_limit: number
  over_quota: boolean
  p0_pending: boolean
  p0_message: string
}

export interface LivePlatformGroup {
  id: string
  label: string
  count: number
  implemented: number
}

// 平台探针巡检（docs/10 §25）：只读验证「取流链路现在还通不通」。
// 与 probe_status 分开：那是 P0 当初的静态证据，这是每 5 分钟一轮的实测。
// status='' 表示已接入但还没巡检过，页面要显示「未检测」，不许当正常。
export interface LiveLinkCheck {
  status: string
  room_id: string
  lines: number
  sample_count: number
  checked_at: number
  duration_ms: number
  reason: string
  error_kind: string
  message: string
  next_action: string
  refresh_mode: string
}

export interface LiveProbePatrolSnapshot {
  interval_seconds: number
  running: boolean
  ticking: boolean
  last_run_at: number
  last_duration_ms: number
  last_error: string
  skipped_reason: string
  rounds: number
  ok: number
  failed: number
  skipped: number
  not_implemented: number
  platforms: Record<string, LiveLinkCheck>
}

export interface LivePlatformItem {
  id: string
  name: string
  group: string
  group_label: string
  implemented: boolean
  probe_status: 'p0_pending' | 'not_implemented' | 'available' | 'api_changed' | 'needs_login'
  requires_login: boolean | null
  retired: boolean
  capabilities: string[]
  link_check: LiveLinkCheck
  next_action: string
}

export interface LivePlatformsResponse {
  groups: LivePlatformGroup[]
  items: LivePlatformItem[]
  total: number
  implemented_total: number
  p0_pending: boolean
}

export interface LiveRoom {
  id: string
  platform: string
  platform_name: string
  room_id: string
  name: string
  // 两个字段正交，别混用：
  // watch = 在不在关注列表（列表显示意图）
  // auto_record = 开播后要不要无人值守自动录（录制意图）
  watch: boolean
  auto_record: boolean
  status: string
  // 巡检最近一轮看到的开播态（live/offline/unknown），与落盘的 status 分开：
  // status 是「意图 + 适配器可用性」，live_status 是「上一轮真实看到了什么」。
  live_status?: string
  live_checked_at?: number
  note: string
  created_at: number
  preferred_quality?: string
  record_keywords?: string
  record_schedule?: string
}

export interface LivePatrolPlatform {
  checked: number
  live: number
  unknown?: number
  failed: number
  error: string
  // batch=平台批量接口一次问完；per_room=逐个查询（慢且易触发风控）
  refresh_mode?: string
}

export interface LivePatrolSnapshot {
  enabled: boolean
  interval_seconds: number
  running: boolean
  ticking: boolean
  last_run_at: number
  last_duration_ms: number
  last_error: string
  skipped_reason: string
  rooms_checked: number
  rounds: number
  started: { room_key: string; room_id?: string; sid?: string; reason: string }[]
  stopped: { room_key: string; sid?: string; reason: string }[]
  platforms: Record<string, LivePatrolPlatform>
  rooms: Record<string, { status: string; checked_at: number }>
}

export interface LiveRoomsResponse {
  items: LiveRoom[]
  total: number
}

export interface LiveSession {
  sid: string
  // room_key 是关注列表里的房间主键，room_id 是平台房间号；前端匹配用前者
  room_key: string
  room_id: string
  platform: string
  status: string
  // true = 录制并入库；false = 只看不录（默认）。分片只是环形缓冲，结束不入库。
  record: boolean
  reason: string
  title: string
  anchor_name: string
  protocol: string
  quality_id: string
  applied_quality_id: string
  // 服务端实给档位的中文标签；平台没给档位码时为空，页面不许把 qn 当文案
  applied_quality_label: string
  quality_unconfirmed: boolean
  // 会话中途从「只看不录」补录的时间点（秒）；0 = 全程按起播时的开关走
  record_upgraded_at: number
  error_code: string
  created_at: number
  started_at: number
  ended_at: number
  wall_seconds: number
  bytes: number
  segments: number
  merged_path: string
  reconnects: number
}

// 会话状态机（docs/10 §7）：正常链路 + 异常分支，前端展示与按钮可用性都按这套判
export const LIVE_ACTIVE_STATES = ['resolving', 'starting', 'live', 'reconnecting'] as const
export const LIVE_QUEUE_STATES = ['queued'] as const
// watched = 只看不录正常结束（无成品），不是失败
export const LIVE_TERMINAL_STATES = ['completed', 'failed', 'canceled', 'expired', 'watched'] as const

export function isLiveSessionActive(session: LiveSession | undefined): boolean {
  if (!session) return false
  return (LIVE_ACTIVE_STATES as readonly string[]).includes(session.status)
}

export function isLiveSessionOpen(session: LiveSession | undefined): boolean {
  if (!session) return false
  return (
    isLiveSessionActive(session) ||
    (LIVE_QUEUE_STATES as readonly string[]).includes(session.status)
  )
}

export interface LiveStartSessionResponse {
  session: LiveSession | null
  code: string
}

// 起播前查到的可选清晰度（GET /live/rooms/{id}/qualities）
export interface LiveQualityOption {
  id: string
  label: string
}

export interface LiveRoomQualities {
  room_key: string
  platform: string
  implemented: boolean
  items: LiveQualityOption[]
  applied_quality_id: string
  applied_quality_label: string
  // 查询失败的原因（主播未开播 / 平台风控 / 接口改版）；空串表示正常
  reason: string
}

export interface LiveDanmakuItem {
  id: string
  seq: number
  type: 'chat' | 'gift' | 'like' | 'member'
  user_id: string
  user: string
  content: string
  ts: number
}

export interface LiveSessionsResponse {
  items: LiveSession[]
  // running = 占着槽位的会话总数（观看与录制都占）；recording / watching 是拆分
  running: number
  recording: number
  watching: number
  queued: number
  effective_limit: number
  over_quota: boolean
  p0_pending: boolean
  p0_message: string
  danmaku?: Record<string, LiveDanmakuItem[]>
}

export type LiveSettingsDraft = Pick<
  LiveSettings,
  | 'max_concurrency'
  | 'auto_record'
  | 'prefetch_enabled'
  | 'watch_buffer_seconds'
> & {
  watch_flv_direct: boolean
  auto_highlights: boolean
  disk_auto_prune: boolean
  auto_split_minutes: number
  webhook_url: string
}

export const LIVE_SETTING_KEYS: (keyof LiveSettings)[] = [
  'max_concurrency',
  'queue_capacity',
  'auto_record',
  'prefetch_enabled',
  'prefetch_max_mb',
  'reconnect_max',
  'record_max_gb',
  'watch_buffer_seconds',
  'watch_flv_direct',
  'auto_highlights',
  'disk_auto_prune',
  'auto_split_minutes',
  'webhook_url',
]

export function toLiveDraft(value: LiveSettings): LiveSettingsDraft {
  return {
    max_concurrency: value.max_concurrency,
    auto_record: value.auto_record,
    prefetch_enabled: value.prefetch_enabled,
    watch_buffer_seconds: value.watch_buffer_seconds ?? 36,
    watch_flv_direct: value.watch_flv_direct ?? true,
    auto_highlights: Boolean(value.auto_highlights),
    disk_auto_prune: Boolean(value.disk_auto_prune),
    auto_split_minutes: value.auto_split_minutes ?? 0,
    webhook_url: value.webhook_url ?? '',
  }
}

export function isSameLiveDraft(a: LiveSettingsDraft, b: LiveSettingsDraft): boolean {
  return (
    a.max_concurrency === b.max_concurrency &&
    a.auto_record === b.auto_record &&
    a.prefetch_enabled === b.prefetch_enabled &&
    a.watch_buffer_seconds === b.watch_buffer_seconds &&
    a.watch_flv_direct === b.watch_flv_direct &&
    a.auto_highlights === b.auto_highlights &&
    a.disk_auto_prune === b.disk_auto_prune &&
    a.auto_split_minutes === b.auto_split_minutes &&
    a.webhook_url === b.webhook_url
  )
}

export interface LiveRoomSearchCandidate {
  sec_uid: string
  nickname: string
  unique_id: string
  short_id: string
  follower_count: number
  aweme_count: number
  avatar: string
  is_live: boolean
  web_rid: string
  live_room_id: string
  live_title: string
}

export interface LiveRoomSearchResponse {
  platform: string
  query: string
  items: LiveRoomSearchCandidate[]
}

export interface LiveCategoryItem {
  id: string
  name: string
}

export interface LiveRecommendItem {
  platform: string
  room_id: string
  anchor_name: string
  title: string
  cover: string
  online: number
  area: string
}

export interface LiveM3uChannel {
  name: string
  group: string
  url: string
}

export interface LiveDanmakuDensity {
  total: number
  bucket_seconds: number
  peak_sec: number
  highlights: number[]
  buckets: { start_sec: number; count: number; highlight: boolean }[]
}
