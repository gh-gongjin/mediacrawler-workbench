import { create } from 'zustand'
import type { DiscoverScope } from '@/types/discover'

export type CrawlScope = 'domestic' | 'foreign' | 'feed'
export type DownloadsTab = 'social' | 'video' | 'web' | 'music'
export type WebLibraryView = 'media' | 'content'

// 采集与采集结果的页签归属全局：切到别的页再回来还停在原页签
interface NavTabsState {
  crawlScope: CrawlScope
  downloadsTab: DownloadsTab
  /** 网页页签内部的子视图：媒体下载记录 / 已保存文章 */
  webLibraryView: WebLibraryView
  /** 发现页：范围与两侧面板各自记住平台，切走再回来不丢现场 */
  discoverScope: DiscoverScope
  discoverHotPlatform: string
  discoverFeedPlatform: string
  /** 热榜自动刷新档位（分钟），最小 5 分钟 */
  discoverRefreshMinutes: number
  setCrawlScope: (scope: CrawlScope) => void
  setDownloadsTab: (tab: DownloadsTab) => void
  setWebLibraryView: (view: WebLibraryView) => void
  setDiscoverScope: (scope: DiscoverScope) => void
  setDiscoverHotPlatform: (platform: string) => void
  setDiscoverFeedPlatform: (platform: string) => void
  setDiscoverRefreshMinutes: (minutes: number) => void
}

export const useNavTabsStore = create<NavTabsState>((set) => ({
  crawlScope: 'domestic',
  downloadsTab: 'social',
  webLibraryView: 'media',
  discoverScope: 'domestic',
  // 与 discover/platforms.ts 里国内热榜页签的首位保持一致，避免「第一个页签不是当前选中」
  discoverHotPlatform: 'dy',
  discoverFeedPlatform: 'dy',
  discoverRefreshMinutes: 5,
  setCrawlScope: (crawlScope) => set({ crawlScope }),
  setDownloadsTab: (downloadsTab) => set({ downloadsTab }),
  setWebLibraryView: (webLibraryView) => set({ webLibraryView }),
  setDiscoverScope: (discoverScope) => set({ discoverScope }),
  setDiscoverHotPlatform: (discoverHotPlatform) => set({ discoverHotPlatform }),
  setDiscoverFeedPlatform: (discoverFeedPlatform) => set({ discoverFeedPlatform }),
  setDiscoverRefreshMinutes: (discoverRefreshMinutes) => set({ discoverRefreshMinutes }),
}))
