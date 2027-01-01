export type MaterialSource = 'social' | 'video' | 'web' | 'music' | 'live' | 'compose' | 'ebooks'

export type MaterialType = 'video' | 'gallery' | 'article' | 'audio'

export type MaterialLocalFilter = 'all' | 'yes' | 'no'

export type MaterialSort = 'time' | 'published' | 'likes' | 'size'

export interface MaterialStats {
  likes: number
  collected: number
  comments: number
  shares: number
}

export interface Material {
  id: string
  source: MaterialSource
  platform: string
  platform_label: string
  type: MaterialType
  title: string
  author: string
  /** 提取层留的匿名哈希，用于和收藏创作者对上号 */
  creator_hash?: string
  /** 已收藏的创作者才有：详情里「查看创作者作品 / 关注」要用它 */
  creator_id?: string
  /** 该平台能否按作品反查出作者，没收藏过的作者靠它兜住 */
  creator_resolvable?: boolean
  url: string
  /** 作品发布时间；下载任务没有这个概念，会是 null */
  published_at: number | null
  /** 采集入库 / 下载完成时间：素材库的「采集时间」列、默认排序都按它 */
  collected_at: number | null
  batch_id: string
  batch_label: string
  /** 自媒体素材手动挂的分组；空串表示未分组（下载成品用 job.group_id） */
  group_id?: string
  local: boolean
  local_path: string
  local_dir: string
  size: number | null
  cover: string
  media_count: number
  media_paths: string[]
  stats: MaterialStats
  ref: Record<string, string>
  /** 直播录制独有：房间、会话、时长与协议 */
  live?: {
    room_id: string
    platform: string
    session_id: string
    duration: number
    segments: number
    protocol: string
  }
  /** 仅在 hidden=all 的请求里有值；素材库默认把隐藏的过滤掉了 */
  hidden?: boolean
  tags?: string[]
}

export interface MaterialPlatformFacet {
  key: string
  label: string
  count: number
}

export interface MaterialBatchFacet {
  id: string
  label: string
  source: MaterialSource
  count: number
}

export interface MaterialFacets {
  sources: Record<MaterialSource, number>
  platforms: MaterialPlatformFacet[]
  types: Record<MaterialType, number>
  batches: MaterialBatchFacet[]
  /** 创作者清单（自媒体素材 author 去重，按计数降序） */
  creators: Array<{ name: string; count: number }>
  local: { yes: number; no: number }
  tags?: Array<{ name: string; count: number }>
}

export interface LibraryCollection {
  id: string
  name: string
  item_ids: string[]
  created_at: string
}

export interface DuplicateGroup {
  key: string
  reason: string
  reclaimable_bytes: number
  items: Array<{
    id: string
    title: string
    source: string
    platform_label: string
    local: boolean
    size: number
    collected_at: number
  }>
}

export interface DuplicatesScanResponse {
  groups: DuplicateGroup[]
  total_groups: number
  reclaimable_bytes: number
  space_by_source: Record<string, { count: number; bytes: number }>
}

export interface MaterialSummary {
  total: number
  sources: Record<MaterialSource, number>
  types: Record<MaterialType, number>
  local: number
  platform_count: number
  batch_count: number
}

export interface MaterialListResponse {
  items: Material[]
  total: number
  page: number
  page_size: number
  facets: MaterialFacets
  summary: MaterialSummary
  hidden_total?: number
}

export interface MaterialQuery {
  source?: string
  platform?: string
  type?: string
  local?: string
  favorited?: string
  batch?: string
  /** 创作者精确匹配（"all" 为不过滤） */
  author?: string
  q?: string
  /** 按本地文件精确找素材（数据目录内相对路径） */
  path?: string
  since?: string
  until?: string
  sort?: MaterialSort
  page?: number
  page_size?: number
  /** hide=只看未隐藏（默认），show=只看已隐藏，all=全部（采集结果页用） */
  hidden?: 'hide' | 'show' | 'all'
  broken?: 'all' | 'yes'
  min_duration?: number
  max_duration?: number
  min_size?: number
  max_size?: number
  collection?: string
  tag?: string
}

export interface MaterialActionResult {
  queued?: number
  deleted?: number
  skipped?: Array<{ id: string; reason: string }>
  failed?: Array<{ id: string; reason: string }>
}

/** 按作品反查出来的创作者（没收藏过的作者要回平台读一次作品详情才拿得到） */
export interface MaterialCreatorResolve {
  platform: string
  creator_id: string
  nickname: string
  unique_id: string
  avatar: string
  creator_hash: string
  source: string
  note_id: string
  favorited: boolean
}

/** 重新采集单条作品封面的结果；cover 带版本号，可直接替换列表里的旧地址 */
export interface MaterialCoverRefresh {
  platform: string
  note_id: string
  cover: string
  path: string
  size: number
  version: number
}

/** 素材正文详情：文章类素材按 ref 拉取的原始记录内容 */
export interface NoteDetail {
  platform: string
  note_id: string
  title: string
  author: string
  url: string
  published_at: number | null
  content_markdown: string
  excerpt: string
  notice: string
  images: string[]
}
