export type VideoSitePlatformId =
  | 'qq'
  | 'youku'
  | 'iqiyi'
  | 'mgtv'
  | 'migu'
  | 'sohu'
  | 'bili'
  | 'hongguo'

export const VIDEO_SITE_PLATFORMS: VideoSitePlatformId[] = [
  'qq',
  'youku',
  'iqiyi',
  'mgtv',
  'migu',
  'sohu',
  'bili',
  'hongguo',
]

// 支持粘贴播放页链接采集的平台，与后端 resolve-link 的域名白名单一致
export const LINK_RESOLVE_PLATFORMS: VideoSitePlatformId[] = [
  'qq',
  'youku',
  'iqiyi',
  'mgtv',
  'migu',
  'sohu',
  'bili',
]

export interface VideoSitePlatform {
  id: VideoSitePlatformId
  name: string
}

export interface VideoSiteItem {
  id: string
  platform: string
  title: string
  subtitle: string
  cover: string
  description: string
  episode_total: number
  source: string
  url: string
}

export interface VideoSiteSearchResult {
  platform: string
  keyword: string
  page: number
  items: VideoSiteItem[]
  total: number
  notice: string
}

export interface VideoSiteResolveLinkResult {
  item: VideoSiteItem
}

export interface VideoSiteEpisode {
  index: number
  title: string
  name: string
  label: string
  url: string
  duration: number
  cover: string
  // 爱奇艺的分集标识；红果短剧用 vid 存集 id，下载管线靠它换播放模型
  tvid: string
  vid: string
  member: boolean
}

export interface VideoSiteEpisodesResult {
  platform: string
  item_id: string
  title: string
  episodes: VideoSiteEpisode[]
  total: number
  notice: string
}

export type VideoSiteItemStatus =
  | 'pending'
  | 'running'
  | 'merging'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'canceled'

export interface VideoSiteDownloadItem {
  index: number
  title: string
  status: VideoSiteItemStatus
  job_id: string
  error: string
  path: string
  quality: string
  size: number
  downloaded: number
  progress: number | null
  speed: number
  started_at: string
  finished_at: string
  elapsed: number
}

export interface VideoSiteDownloadTask {
  id: string
  platform: string
  item_id: string
  title: string
  status: 'running' | 'paused' | 'completed' | 'failed' | 'canceled'
  total: number
  finished: number
  failed: number
  items: VideoSiteDownloadItem[]
  created_at: string
  started_at: string
  finished_at: string
  elapsed: number
  notice: string
}

export interface VideoSiteDownloadsResult {
  tasks: VideoSiteDownloadTask[]
}
