export type MusicPlatformId = 'qq' | 'soda' | 'netease' | 'kugou' | 'kuwo'
export const MUSIC_PLATFORM_IDS: MusicPlatformId[] = ['qq', 'soda', 'netease', 'kugou', 'kuwo']
/** 聚合视图是第四个页签，不是真实平台；调 API 时仍要落到具体平台 */
export type MusicViewId = MusicPlatformId | 'all'
export const MUSIC_VIEW_IDS: MusicViewId[] = ['all', ...MUSIC_PLATFORM_IDS]

export interface MusicSourceState {
  platform: string
  status: 'ok' | 'error'
  count: number
  error: string
}
export type MusicQuality = 'flac' | 'ape' | 'mp3_320' | 'mp3_192' | 'mp3_128' | 'aac' | 'unknown'
export type MusicQualityOption = 'auto' | 'flac' | 'mp3_320' | 'mp3_128'

export interface MusicPlatformInfo {
  id: MusicPlatformId
  name: string
  search: boolean
  login_url: string
  note: string
}

export interface MusicTrack {
  id: string
  songmid: string
  platform: string
  title: string
  artist: string
  album: string
  duration: number
  vip: boolean
  cover: string
  qualities: MusicQuality[]
  max_quality: string
  url: string
  size?: number
  /** 聚合搜索：跨平台同曲折叠后的其它来源，供行内「换源」直接消费 */
  candidates?: MusicTrack[]
  group_key?: string
  match_score?: number
}

export interface MusicSearchResult {
  platform: string
  keyword: string
  page: number
  total: number
  tracks: MusicTrack[]
  notice: string
  /** 单源搜索为空；聚合搜索逐源报告 ok / 超时 / 异常 */
  sources?: MusicSourceState[]
}

export interface MusicSwitchResult {
  platform: string
  name: string
  artist: string
  target: string
  total: number
  candidates: MusicTrack[]
  sources: MusicSourceState[]
}

export interface MusicResolveResult {
  platform: string
  kind: string
  title: string
  artist: string
  cover: string
  url: string
  total: number
  tracks: MusicTrack[]
}

// ---- M2-a 榜单 / 分类歌单入口：只读链接表，点开后复用 /music/resolve ----
export type MusicBrowseKind = 'toplist' | 'playlist'

export interface MusicBrowseEntry {
  entry_id: string
  platform: MusicPlatformId
  name: string
  category: string
  kind: MusicBrowseKind
  url: string
}

export interface MusicBrowseCategory {
  id: string
  name: string
  count: number
}

export interface MusicToplistsResult {
  platform: string
  total: number
  items: MusicBrowseEntry[]
  note: string
}

export interface MusicPlaylistCategoriesResult {
  platform: string
  total: number
  categories: MusicBrowseCategory[]
  note: string
}

export interface MusicCategoryPlaylistsResult {
  platform: string
  category: string
  total: number
  items: MusicBrowseEntry[]
  note: string
}

export type MusicJobStatus = 'waiting' | 'downloading' | 'completed' | 'failed' | 'cancelled'

export interface MusicJob {
  id: string
  platform: MusicPlatformId
  title: string
  artist: string
  album: string
  quality: string
  ext?: string
  bitrate?: number
  requested_quality: MusicQualityOption
  status: MusicJobStatus
  progress: number
  size: number
  downloaded: number
  speed: number
  duration: number
  path: string
  has_lyrics: boolean
  has_cover: boolean
  error: string
  created_at: string
  started_at: string
  finished_at: string
}

export interface MusicLoginState {
  logged_in: boolean
  account: string
  error?: string
}

export interface MusicLibraryTrack {
  id: string
  platform: string
  platform_label: string
  title: string
  artist: string
  album: string
  duration: number
  quality: string
  ext: string
  bitrate?: number
  size: number
  path: string
  media_path: string
  /** 原始作品/歌曲链接，元数据里有才填 */
  url: string
  cover: string
  cover_path: string
  has_cover: boolean
  has_lyrics: boolean
  collected_at: string
}

/** 播放器需要的扁平曲目：URL 已在构造时解析好。 */
export interface MusicPlayerTrack {
  id: string
  title: string
  artist: string
  album: string
  cover: string
  media: string
  path: string
  hasLyrics: boolean
  duration: number
  /** 试听片段：0 / 未设 = 整首；-1 = 只知是片段但时长未知；>0 = 片段秒数 */
  clipSeconds?: number
}

/** 试听解析结果：不下载，直接播；clip 表示平台只给了片段 */
export interface MusicPreviewInfo {
  clip: boolean
  seconds: number
  quality: string
  size: number
}

export interface MusicLibraryGroup {
  artist: string
  path: string
  count: number
  size: number
  tracks: MusicLibraryTrack[]
}

export interface MusicLibraryPlatformGroup {
  platform: string
  platform_label: string
  path: string
  count: number
  size: number
  tracks: MusicLibraryTrack[]
}

export interface MusicLyricsResult {
  filename: string
  content: string
}

// ---- M2-c1 统一歌词文档：逐字 / 译文 / 罗马音 ----
export interface MusicLyricWord {
  t: number
  text: string
}

export interface MusicLyricLine {
  t: number
  text: string
  trans: string
  roma: string
  /** 源数据没给 word-level 时间戳时恒为空，绝不按字数均分猜 */
  words: MusicLyricWord[]
}

export interface MusicLyricsDocument {
  filename: string
  content: string
  /** 旧后端忽略 format=json 时以下字段全部缺失，前端回落 lrc-kit 逐行解析 */
  format?: string
  schema_version?: string
  source?: string
  has_word_timing?: boolean
  lines?: MusicLyricLine[]
}

export interface MusicLibraryResult {
  total: number
  size: number
  groups: MusicLibraryGroup[]
  platform_groups: MusicLibraryPlatformGroup[]
}

export interface MusicLibraryDeleteFailure {
  path: string
  reason: string
}

export interface MusicLibraryDeleteResult {
  deleted: number
  failed: MusicLibraryDeleteFailure[]
  collections_changed: number
}

/** M2-b 本地歌单：条目只引用曲库成品路径，不复制文件。 */
export interface MusicCollectionTrack extends MusicLibraryTrack {
  /** 成品音频已被删除，只剩路径引用 */
  missing: boolean
  /** 只在 missing 时有值；候选全部来自本机音乐库，不会请求平台 */
  recovery: MusicLibraryTrack[]
}

export interface MusicCollection {
  collection_id: string
  name: string
  created_at: string
  count: number
  missing_count: number
  tracks: MusicCollectionTrack[]
}

export interface MusicCollectionsResult {
  collections: MusicCollection[]
  total: number
}

export interface MusicCollectionPatch {
  name?: string
  add_paths?: string[]
  remove_paths?: string[]
  /** 从失效路径换源恢复到本地成品 */
  replace?: { from: string; to: string }
}

/** 音乐成品设置：值就是设置页开关的实际状态，改完即时生效、不用重启服务 */
export interface MusicSettings {
  /** 下载完成后把歌名 / 歌手 / 专辑 / 歌词 / 封面写进音频文件自身 */
  embed_metadata: boolean
  max_concurrency?: number
  default_quality?: string
  auto_fallback_quality?: boolean
  filename_template?: string
}

export interface MusicSubscription {
  id: string
  platform: MusicPlatformId
  url: string
  title: string
  quality: MusicQualityOption
  known_count: number
  last_synced_at: number
  last_added: number
  created_at: number
}
