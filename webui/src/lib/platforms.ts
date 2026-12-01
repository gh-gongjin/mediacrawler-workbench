export const PLATFORM_CODES = [
  'dy',
  'tt',
  'ks',
  'bili',
  'xhs',
  'wb',
  'tieba',
  'zhihu',
  'yt',
  'ig',
  'x',
  'tk',
  'fb',
]

// 国外自媒体采集入口下的平台：顺序即界面显示顺序
export const FOREIGN_PLATFORM_CODES = [
  'yt',
  'tk',
  'fb',
  'x',
  'ig',
]

// RSS 订阅源采集入口下的平台
export const FEED_PLATFORM_CODES = ['feed']

// 支持自动追更的平台：顺序即追更弹窗页签顺序，与后端 SUPPORTED_PLATFORMS 一致
export const TRACKING_PLATFORM_CODES = ['dy', 'xhs', 'bili', 'wb', 'ks', 'zhihu', 'tt']

// 支持按续采游标增量追更的平台；其余平台只能按最新一批采集后去重
export const TRACKING_RESUME_PLATFORM_CODES = ['dy', 'xhs', 'bili', 'wb']

export function supportsTracking(platform: string): boolean {
  return TRACKING_PLATFORM_CODES.includes(platform)
}

export function supportsTrackingResume(platform: string): boolean {
  return TRACKING_RESUME_PLATFORM_CODES.includes(platform)
}

// 不启动浏览器、直接走接口的平台
export const NO_BROWSER_PLATFORM_CODES = [
  ...FOREIGN_PLATFORM_CODES,
  'feed',
]

// 只能靠 Cookie 登录的平台：头条还没有扫码登录，先只支持粘贴 Cookie
export const PLATFORM_LOGIN_TYPES: Record<string, string[]> = {
  tt: ['cookie'],
}

export function loginTypesFor(platform: string, all: string[]): string[] {
  const allowed = PLATFORM_LOGIN_TYPES[platform]
  if (!allowed) return all
  const filtered = all.filter((value) => allowed.includes(value))
  return filtered.length > 0 ? filtered : all
}

// 不支持关键词搜索的平台：公开接口需要鉴权，只能按账号或指定作品采集
export const NO_SEARCH_PLATFORM_CODES = ['feed', 'ig']

// 平台本身没有评论结构：订阅源条目没有评论区
export const NO_COMMENT_PLATFORM_CODES = ['feed']

// 只剩一种采集模式的平台：订阅源没有关键词检索，条目也没有可回查的 ID
export const PLATFORM_ONLY_MODES: Record<string, string[]> = {
  feed: ['creator'],
}

// 采集档位的名字要按平台的实际含义显示
export const PLATFORM_MODE_LABEL_KEYS: Record<string, Record<string, string>> = {
  feed: { creator: 'mode.feedCreator' },
}

// 采集单位随平台变：订阅源的单位是订阅源，不是创作者
export const PLATFORM_UNIT_LABEL_KEYS: Record<string, Record<string, string>> = {
  feed: {
    count: 'field.feedCount',
    limit: 'field.maxNotesFeed',
    limitHint: 'field.maxNotesFeedHint',
    per: 'quantity.perFeed',
    breakdown: 'quantity.breakdownFeeds',
    required: 'validation.feedSourceRequired',
  },
}

export function unitLabelKey(platform: string, key: string, fallback: string): string {
  return PLATFORM_UNIT_LABEL_KEYS[platform]?.[key] ?? fallback
}

export function modeLabelKey(platform: string, mode: string): string {
  return PLATFORM_MODE_LABEL_KEYS[platform]?.[mode] ?? `mode.${mode}`
}

export function isForeignPlatform(platform: string): boolean {
  return FOREIGN_PLATFORM_CODES.includes(platform)
}

/** 素材库与采集配置里 YouTube 的平台码是 yt（不是 youtube），这里兼容几种写法。 */
export function isYouTubePlatform(platform?: string): boolean {
  const key = (platform ?? '').trim().toLowerCase()
  return key === 'yt' || key === 'youtube' || key === 'youtube.com'
}

export function isNoBrowserPlatform(platform: string): boolean {
  return NO_BROWSER_PLATFORM_CODES.includes(platform)
}

export function supportsSearch(platform: string): boolean {
  return !NO_SEARCH_PLATFORM_CODES.includes(platform)
}

export function supportsComments(platform: string): boolean {
  return !NO_COMMENT_PLATFORM_CODES.includes(platform)
}

export function allowedModes(platform: string, modes: string[]): string[] {
  const only = PLATFORM_ONLY_MODES[platform]
  if (only) return only
  return modes.filter((mode) => (mode === 'search' ? supportsSearch(platform) : true))
}

/**
 * 平台主色：素材库的分类圆点与平台标签用。键同时收平台码、视频站分组名
 * 与站点域名，因为这三套口径都会作为素材的 platform 出现。
 */
export const PLATFORM_COLORS: Record<string, string> = {
  dy: '#111827',
  xhs: '#DB2777',
  bili: '#0EA5E9',
  tt: '#DC2626',
  wb: '#E11D48',
  ks: '#EA580C',
  tieba: '#2563EB',
  zhihu: '#0084FF',
  yt: '#FF0033',
  rdt: '#FF4500',
  bsy: '#118CFF',
  dvt: '#0F172A',
  mst: '#6364FF',
  ig: '#C13584',
  x: '#0F1419',
  tk: '#00B8C4',
  fb: '#1877F2',
  feed: '#64748B',
  web: '#64748B',
  // 视频站用平台 id 当键，和下面用中文分组名的口径并存
  qq: '#0A8C5A',
  youku: '#2F6FE4',
  iqiyi: '#00BE06',
  mgtv: '#FF6A00',
  migu: '#0F766E',
  sohu: '#D81E06',
  hongguo: '#F43F5E',
  优酷: '#2F6FE4',
  腾讯视频: '#0A8C5A',
  爱奇艺: '#00BE06',
  芒果tv: '#FF6A00',
  'douyin.com': '#111827',
  'xiaohongshu.com': '#DB2777',
  'bilibili.com': '#0EA5E9',
  'toutiao.com': '#DC2626',
  'weibo.com': '#E11D48',
  'kuaishou.com': '#EA580C',
  'zhihu.com': '#0084FF',
  'youku.com': '#2F6FE4',
  'v.qq.com': '#0A8C5A',
  'iqiyi.com': '#00BE06',
  'mgtv.com': '#FF6A00',
  'miguvideo.com': '#0F766E',
  'youtube.com': '#FF0033',
  'reddit.com': '#FF4500',
  'instagram.com': '#C13584',
  'tiktok.com': '#00B8C4',
}

const NEUTRAL_PLATFORM_COLOR = '#94A3B8'

/** 按候选键（平台码 / 分组名 / 域名）取主色，域名允许用子域命中。 */
export function platformColor(...candidates: Array<string | undefined>): string {
  for (const value of candidates) {
    const key = (value ?? '').trim().toLowerCase()
    if (!key) continue
    if (PLATFORM_COLORS[key]) return PLATFORM_COLORS[key]
    const host = Object.keys(PLATFORM_COLORS).find(
      (name) => name.includes('.') && (key === name || key.endsWith(`.${name}`)),
    )
    if (host) return PLATFORM_COLORS[host]
  }
  return NEUTRAL_PLATFORM_COLOR
}
