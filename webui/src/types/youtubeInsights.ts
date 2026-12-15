export interface YtReachState {
  state: string
  job_id: string
  last_poll: string
  last_error: string
  until: string
}

export interface YtInsightsStatus {
  configured: boolean
  authorized: boolean
  analytics_ready: boolean
  account_name: string
  channel_id: string
  channel_title: string
  has_data: boolean
  last_sync: string
  data_until: string
  subscribers: number
  data_path: string
  reach?: YtReachState
}

export interface YtSyncRequest {
  days?: number
  limit?: number
}

export interface YtSyncResult {
  ok: boolean
  channel_id: string
  channel_title: string
  videos: number
  analytics_rows: number
  daily_rows: number
  range: { start?: string; end?: string }
  synced_at: string
  warnings: string[]
  reach?: {
    state: string
    code?: string
    message?: string
    job_id?: string
    new_reports?: number
    new_rows?: number
    until?: string
  }
}

export interface YtTotals {
  videos: number
  impressions: number
  views: number
  ctr: number
  avg_duration: number
  avg_percentage: number
  likes: number
  comments: number
  shares: number
  subscribers: number
  engagement_rate: number
}

export interface YtDailyPoint {
  day: string
  impressions: number
  views: number
  ctr: number
  avg_duration: number
  avg_percentage: number
  subscribers: number
}

export interface YtVideoInsight {
  video_id: string
  title: string
  thumbnail: string
  published_at: string
  duration_sec: number
  views: number
  likes: number
  comments: number
  impressions: number
  ctr: number
  avg_duration: number
  avg_percentage: number
  shares: number
  subscribers: number
  engagement_rate: number
  flags: string[]
  verdict: string
  action: string
}

export interface YtPattern {
  key: string
  label: string
  samples: number
  ctr: number
  retention: number
  views: number
  note: string
}

export interface YtBottleneck {
  key: string
  label: string
  value: number
  baseline: number
  unit: string
  evidence: string
  action: string
}

export interface YtTrafficSource {
  source: string
  views: number
  impressions: number
}

export interface YtOverview {
  channel_id: string
  channel_title: string
  channel_thumbnail: string
  subscribers: number
  range: { start?: string; end?: string }
  totals: YtTotals
  series: YtDailyPoint[]
  videos: YtVideoInsight[]
  patterns: YtPattern[]
  bottleneck: YtBottleneck
  traffic: YtTrafficSource[]
  generated_at: string
  data_state: string
  reach_available: boolean
  reach_state?: string
  reach_until?: string
  notes: string[]
  sample_size: number
}

export interface YtAction {
  title: string
  why: string
  how: string
}

export interface YtTitleIdea {
  based_on: string
  title: string
  why: string
}

export interface YtReport {
  summary: string
  wins: string[]
  leaks: string[]
  actions: YtAction[]
  title_ideas: YtTitleIdea[]
  used_ai: boolean
  generated_at: string
  note: string
}

export interface YtRetentionPoint {
  ratio: number
  audience: number
  relative: number
}

export interface YtRetention {
  available: boolean
  video_id: string
  points: YtRetentionPoint[]
  note: string
}
