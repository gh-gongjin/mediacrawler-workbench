export type KBPlatform = 'dy' | 'xhs' | 'bili' | 'zhihu'

export type KBScope = 'all' | 'since90' | 'latest100' | 'custom'

export type PoolStatus = 'todo' | 'doing' | 'done'

export type KBWorkKind = 'video' | 'image' | 'answer' | 'article'

export interface KBCapabilities {
  link: boolean
  search: boolean
}

export interface KBSyncProgress {
  phase: string
  label: string
  done: number
  total: number
  updated_at: string
}

export interface KBCreator {
  platform: KBPlatform
  creator_id: string
  nickname: string
  avatar?: string
  profile_url?: string
  follower_count?: number
  work_count: number
  scope: KBScope
  custom_days?: number | null
  custom_count?: number | null
  state: 'idle' | 'syncing' | 'error'
  last_sync_at?: string
  last_sync_label?: string
  error?: string
  warning?: string
  sync_progress?: KBSyncProgress | null
  capabilities: KBCapabilities
  syncing: boolean
  position?: number
  created_at?: string
  updated_at?: string
}

export interface KBPlatformMeta {
  key: KBPlatform
  label: string
  search: boolean
  link: boolean
}

export interface KBStorageStats {
  creators: number
  works: number
  bytes: number
}

export interface KBOverview {
  creators: KBCreator[]
  platforms: KBPlatformMeta[]
  storage: KBStorageStats
  recent_sync_at: string
}

export interface KBSummary {
  total: number
  kinds: Record<KBWorkKind, number>
  avg_rate: number
  median_rate: number
  hit_count: number
  hit_rate: number
  recent30: number
  avg_likes: number
}

export interface KBWork {
  content_id: string
  kind: KBWorkKind
  title: string
  desc: string
  tags: string[]
  duration: number
  published_at: number
  likes: number
  collects: number
  comments: number
  shares: number
  cover: string
  media_path: string
  url: string
  series: string
  source?: string
  author?: string
  author_avatar?: string
  creator_id?: string
  platform?: string
  // 以下字段只出现在作品列表行；卡片接口返回的是存储里的原始 work
  rate?: number
  vs?: number
  hook?: string
  hook_type?: string
  card_tags?: string[]
  audience?: string
  card_origin?: string
  has_card?: boolean
  text_status?: string
}

export interface KBWorkList {
  creator: KBCreator
  summary: KBSummary
  items: KBWork[]
  total: number
  next_cursor: number | null
}

export interface KBTranscriptSegment {
  start: number
  end: number
  text: string
}

export interface KBCardText {
  platform?: string
  transcript?: string
  segments?: KBTranscriptSegment[]
  status?: string
  error?: string
  language?: string
  duration?: number
}

export interface KBCard {
  content_id: string
  hook_type: string
  hook: string
  primary: string
  tags: string[]
  points: string[]
  quotes: string[]
  struct: { step: number; text: string }[]
  audience: string
  series: string
  compare: { median: number; current: number; multiple: number }
  text: KBCardText
  origin: 'rule' | 'llm'
  version: number
  generated_at: string
  fingerprint?: string
  updated_at?: string
}

export interface KBCardResponse {
  card: KBCard
  work: KBWork
  creator: KBCreator
}

export interface KBSeriesItem {
  name: string
  count: number
  avg_rate: number
  auto: boolean
  hint?: string
}

export interface KBAnalysis {
  platform: KBPlatform
  creator_id: string
  fingerprint: string
  generated_at: string
  sample: { total: number; threshold: number; insufficient: boolean }
  stats: KBSummary
  radar: {
    sat: { name: string; count: number; avg_rate: number; auto?: boolean }[]
    go: { name: string; count: number; avg_rate: number; auto?: boolean }[]
    profile: {
      types: { key: string; label: string; count: number; pct: number }[]
      freq: string
      dur: string
      note: string
    }
    gap: { available: boolean; reason: string; items: unknown[] }
  }
  attrib: {
    hours: number[]
    peak: { start: number; end: number; count: number; avg_rate: number; lift: number }
    overall_rate: number
    median_rate: number
    dur: { label: string; multiple: number; count: number; hot?: boolean }[]
    hooks: { key: string; label: string; multiple: number; count: number; hot?: boolean }[]
  }
  series: KBSeriesItem[]
  singles: { content_id: string; title: string; vs: number; rate: number }[]
  ideas: KBIdea[]
  notes: string[]
}

export interface KBIdeaRef {
  content_id: string
  title: string
  vs: number
  rate: number
}

export interface KBIdea {
  title: string
  why: string
  kind: 'series' | 'single'
  score: number
  refs: KBIdeaRef[]
}

export interface KBPoolItem {
  id: string
  title: string
  creator: string
  platform: string
  score?: number
  refs: KBIdeaRef[]
  hook?: string
  status: PoolStatus
  created_at: string
  updated_at: string
}

export interface KBSearchCandidate {
  creator_id: string
  nickname: string
  unique_id?: string
  short_id?: string
  follower_count?: number
  aweme_count?: number
  avatar?: string
}

export interface KBAddCreatorPayload {
  platform: KBPlatform
  url?: string
  creator_id?: string
  nickname?: string
  scope: KBScope
  custom_days?: number
  custom_count?: number
}

export interface KBWorkQuery {
  kind?: 'all' | 'video' | 'image'
  hot?: boolean
  q?: string
  cursor?: number
  limit?: number
}
