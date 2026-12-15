export type AppTab =
  | 'library'
  | 'discover'
  | 'crawl'
  | 'video'
  | 'web'
  | 'pan'
  | 'music'
  | 'live'
  | 'tasks'
  | 'downloads'
  | 'favorites'
  | 'knowledge'
  | 'ebooks'
  | 'yt-insights'
  | 'voices'
  | 'compose'
  | 'highlights'
  | 'image-maker'
  | 'publish'
  | 'logs'
  | 'platform-config'
  | 'publish-settings'
  | 'models'
  | 'settings'
  | 'live-settings'

export const APP_TABS: AppTab[] = [
  'library',
  'discover',
  'crawl',
  'video',
  'web',
  'pan',
  'music',
  'live',
  'tasks',
  'downloads',
  'favorites',
  'knowledge',
  'ebooks',
  'yt-insights',
  'voices',
  'compose',
  'highlights',
  'image-maker',
  'publish',
  'logs',
  'platform-config',
  'publish-settings',
  'models',
  'settings',
  'live-settings',
]

// 旧地址栏 hash 落到合并后的入口；#/download 是更早版本的网页下载页
const LEGACY_TABS: Record<string, AppTab> = {
  download: 'web',
  foreign: 'crawl',
  feed: 'crawl',
  data: 'downloads',
  'download-video': 'downloads',
  'download-web': 'downloads',
  'user-center': 'settings',
  pricing: 'settings',
  plan: 'settings',
}

export function readTabFromHash(hash: string): AppTab {
  const value = hash.replace(/^#\/?/, '')
  if (APP_TABS.includes(value as AppTab)) return value as AppTab
  return LEGACY_TABS[value] ?? 'crawl'
}

export function tabHash(tab: AppTab): string {
  return `#/${tab}`
}
