export type HotTrend = 'up' | 'down' | 'new' | 'flat'
export type HotKind = 'keyword' | 'content'
export type HotSourceStatus = 'ok' | 'login_required' | 'unsupported' | 'error'

export interface HotItem {
  id: string
  platform: string
  rank: number
  title: string
  url: string
  heat: number | null
  heat_label: string
  trend: HotTrend
  trend_delta: number | null
  kind: HotKind
  content_id: string | null
  cover: string | null
  author: string | null
  fetched_at: number
}

export interface HotSource {
  platform: string
  status: HotSourceStatus
  fetched_at: number | null
  error: string | null
}

export interface HotListResponse {
  items: HotItem[]
  sources: HotSource[]
  cached: boolean
}

export type DiscoverScope = 'domestic' | 'foreign'
