export type BriefingRegion = 'domestic' | 'overseas'
export type BriefingSourceType =
  | 'shiliu_hot'
  | 'shiliu_kb'
  | 'shiliu_radar'
  | 'rss'
  | 'hackernews'
  | 'github'
  | 'telegram'
  | 'reddit'
export type BriefingChannelType = 'feishu' | 'dingtalk' | 'wecom'

export interface BriefingSource {
  id: string
  name: string
  type: BriefingSourceType
  region: BriefingRegion
  enabled: boolean
  config: Record<string, unknown>
  last_status: 'idle' | 'ok' | 'error'
  last_count: number
  last_error: string
  last_fetched_at: string
  created_at: string
}

export interface BriefingProfile {
  id: string
  name: string
  description: string
  region: 'domestic' | 'overseas' | 'all'
  source_ids: string[]
  editorial_prompt: string
  blocked_keywords: string[]
  min_score: number
  max_items: number
  dedupe_window_hours: number
  language: 'zh' | 'en' | 'bilingual'
  enable_enrich: boolean
  score_model_id?: string
  compose_model_id?: string
  channel_ids: string[]
  schedule_enabled: boolean
  schedule_time: string
  schedule_days?: 'daily' | 'weekdays' | 'weekly_mon'
  last_scheduled_date: string
  is_default: boolean
  created_at: string
  updated_at: string
}

export interface BriefingChannel {
  id: string
  name: string
  type: BriefingChannelType
  webhook_url: string
  has_secret: boolean
  enabled: boolean
  last_status: 'idle' | 'ok' | 'error'
  last_error: string
  last_pushed_at: string
  created_at: string
}

export interface BriefingItem {
  audit_id: string
  fingerprint: string
  source_id: string
  source_name: string
  source_type: string
  region: BriefingRegion
  merged_sources: string[]
  score: number | null
  title: string
  headline: string
  headline_en?: string
  url: string
  summary: string
  summary_en?: string
  key_points?: string[]
  why_it_matters: string
  why_it_matters_en?: string
  angle: string
  angle_en?: string
  tags: string[]
  references?: Array<{ title: string; url: string }>
}

export interface BriefingAudioMeta {
  style: 'broadcast' | 'podcast'
  voice: string
  partner_voice?: string
  rate?: string
  script: string
  turns?: Array<{ speaker: 'host_a' | 'host_b'; text: string }>
  bytes?: number
  created_at: string
  audio_url: string
}

export interface BriefingVoiceOption {
  id: string
  name: string
  lang: string
}

export interface BriefingFeedbackItem {
  id: string
  briefing_id: string
  item_fingerprint: string
  title: string
  action: 'like' | 'dislike'
  note: string
  profile_id?: string
  source_name?: string
  created_at: string
}

export interface BriefingPushRecord {
  channel_id: string
  channel_name?: string
  channel_type?: string
  ok: boolean
  message: string
  pushed_at?: string
}

export interface BriefingRecord {
  id: string
  run_id: string
  profile_id: string
  profile_name: string
  date_str: string
  title: string
  title_en?: string
  overview: string
  overview_en?: string
  items: BriefingItem[]
  markdown: string
  language: string
  item_count: number
  pushed_channels: BriefingPushRecord[]
  has_audio?: boolean
  audio_meta?: BriefingAudioMeta | null
  has_poster?: boolean
  has_video?: boolean
  created_at: string
}

export type BriefingVideoTheme = 'tech_dark' | 'clean_light' | 'finance_gold'
export type BriefingVideoScriptMode = 'single_deep' | 'multi_digest'
export type BriefingVideoBgmStyle = 'auto' | 'news_pulse' | 'tech_drive' | 'deep_focus' | 'custom'
export type BriefingVideoTtsProvider = 'edge' | 'volcengine' | 'minimax' | 'openai_compat'

export interface BriefingVideoMeta {
  briefing_id: string
  work_id: string
  theme: BriefingVideoTheme
  voice: string
  rate: string
  script_mode?: BriefingVideoScriptMode
  bgm_style?: BriefingVideoBgmStyle
  tts_provider?: BriefingVideoTtsProvider
  tts_warning?: string
  broll_video_count?: number
  duration: number
  width: number
  height: number
  bytes: number
  douyin_title: string
  douyin_desc: string
  douyin_tags: string[]
  cover_title: string
  cover_subtitle: string
  scene_count: number
  video_url: string
  cover_url: string
  enable_bgm?: boolean
  enable_bg_media?: boolean
  enable_avatar?: boolean
  avatar_warning?: string
  publish_task_ids?: string[]
  last_publish_at?: string
  created_at: string
}

export interface BriefingVideoStudioConfig {
  has_pexels_key: boolean
  pexels_key_masked: string
  has_pixabay_key: boolean
  pixabay_key_masked: string
  tts_provider: BriefingVideoTtsProvider
  has_tts_key: boolean
  tts_key_masked: string
  tts_app_id: string
  tts_endpoint: string
  tts_voice_id: string
  tts_model: string
  bgm_style: BriefingVideoBgmStyle
  custom_bgm_file: string
  bgm_files: string[]
}

export interface BriefingAvatarConfig {
  provider: 'custom_webhook' | 'heygen'
  endpoint_url: string
  has_api_key: boolean
  api_key_masked: string
  avatar_id: string
  layout: 'pip_circle' | 'pip_rounded'
  timeout_sec: number
}

export interface BriefingVideoStatus {
  briefing_id: string
  briefing_title?: string
  status: 'idle' | 'running' | 'completed' | 'failed'
  progress: number
  stage_detail: string
  error: string
  meta: BriefingVideoMeta | null
}

export interface BriefingSocialCopy {
  platform: 'xhs' | 'wechat' | 'weibo'
  title: string
  body: string
  tags: string[]
}

export interface BriefingAuditItem {
  id: string
  run_id: string
  source_id: string
  source_name: string
  source_type: string
  region: BriefingRegion
  title: string
  url: string
  summary: string
  author: string
  published_at: string
  metrics: Record<string, unknown>
  fingerprint: string
  score: number | null
  decision: string
  reason: string
  cluster_key: string
  merged_sources: string[]
  enriched_text: string
  created_at: string
}

export interface BriefingRun {
  id: string
  profile_id: string
  profile_name: string
  status: 'running' | 'completed' | 'failed'
  stage: string
  progress: number
  stage_detail: string
  stats: {
    trigger?: string
    sources_total?: number
    sources_ok?: number
    raw_count?: number
    deduped_count?: number
    scored_count?: number
    kept_count?: number
    merged_count?: number
    dropped_count?: number
    enriched_count?: number
    enrich_cache_hits?: number
    estimated_tokens?: number
    ingest_ms?: number
    dedupe_ms?: number
    score_ms?: number
    cluster_ms?: number
    enrich_ms?: number
    compose_ms?: number
    total_ms?: number
    score_model?: string
    compose_model?: string
    briefing_id?: string
  }
  error: string
  started_at: string
  finished_at: string
  audit_items?: BriefingAuditItem[]
}
