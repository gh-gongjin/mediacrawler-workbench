import { create } from 'zustand'
import {
  VIDEO_SITE_PLATFORMS,
  type VideoSiteEpisode,
  type VideoSiteItem,
  type VideoSitePlatformId,
} from '@/types/videoSite'

/**
 * 一个平台的搜索现场：关键词、结果、选集、勾选都归它自己。
 * 切到别的平台再切回来，这份现场还在，不用重新搜一遍。
 */
interface VideoSiteSlot {
  keyword: string
  items: VideoSiteItem[]
  searchedKeyword: string
  notice: string
  searchError: string | null
  /** 已经拿到的结果页数；「加载更多」按 page+1 续取 */
  page: number
  hasMore: boolean
  activeItemId: string | null
  episodes: VideoSiteEpisode[]
  episodesTitle: string
  episodesNotice: string
  episodesError: string | null
  episodesLoaded: boolean
  selectedIndexes: number[]
}

const emptySlot = (): VideoSiteSlot => ({
  keyword: '',
  items: [],
  searchedKeyword: '',
  notice: '',
  searchError: null,
  page: 0,
  hasMore: false,
  activeItemId: null,
  episodes: [],
  episodesTitle: '',
  episodesNotice: '',
  episodesError: null,
  episodesLoaded: false,
  selectedIndexes: [],
})

const emptySlots = (): Record<VideoSitePlatformId, VideoSiteSlot> =>
  VIDEO_SITE_PLATFORMS.reduce(
    (acc, id) => {
      acc[id] = emptySlot()
      return acc
    },
    {} as Record<VideoSitePlatformId, VideoSiteSlot>,
  )

interface VideoSiteState extends VideoSiteSlot {
  platform: VideoSitePlatformId
  slots: Record<VideoSitePlatformId, VideoSiteSlot>
  searching: boolean
  loadingEpisodes: boolean
  setPlatform: (platform: VideoSitePlatformId) => void
  setKeyword: (keyword: string) => void
  setSearchResult: (
    items: VideoSiteItem[],
    searchedKeyword: string,
    notice: string,
    platform?: VideoSitePlatformId,
    hasMore?: boolean,
  ) => void
  appendSearchResult: (
    items: VideoSiteItem[],
    notice: string,
    platform?: VideoSitePlatformId,
    hasMore?: boolean,
  ) => void
  setSearching: (searching: boolean) => void
  setSearchError: (error: string | null, platform?: VideoSitePlatformId) => void
  setActiveItem: (itemId: string | null, platform?: VideoSitePlatformId) => void
  setEpisodes: (
    episodes: VideoSiteEpisode[],
    title: string,
    notice: string,
    platform?: VideoSitePlatformId,
  ) => void
  setItemEpisodeTotal: (
    itemId: string,
    total: number,
    platform?: VideoSitePlatformId,
  ) => void
  setLoadingEpisodes: (loading: boolean) => void
  setEpisodesError: (error: string | null, platform?: VideoSitePlatformId) => void
  toggleIndex: (index: number) => void
  setSelectedIndexes: (indexes: number[]) => void
  clearSelection: () => void
  removeSearchItem: (itemId: string, platform?: VideoSitePlatformId) => void
  clearSearchResults: (platform?: VideoSitePlatformId) => void
}

/** 写某个平台的槽；不是当前平台就只落槽，不动界面上正在显示的东西。 */
const patchSlot = (
  state: VideoSiteState,
  target: VideoSitePlatformId,
  patch: Partial<VideoSiteSlot>,
): Partial<VideoSiteState> => {
  if (target === state.platform) return patch
  const slot = state.slots[target] ?? emptySlot()
  return { slots: { ...state.slots, [target]: { ...slot, ...patch } } }
}

export const useVideoSiteStore = create<VideoSiteState>((set) => ({
  platform: 'qq',
  slots: emptySlots(),
  keyword: '',
  items: [],
  searchedKeyword: '',
  notice: '',
  searching: false,
  searchError: null,
  page: 0,
  hasMore: false,
  activeItemId: null,
  episodes: [],
  episodesTitle: '',
  episodesNotice: '',
  loadingEpisodes: false,
  episodesError: null,
  episodesLoaded: false,
  selectedIndexes: [],
  setPlatform: (platform) =>
    set((state) => {
      if (platform === state.platform) return {}
      // 离开当前平台：先把界面上这份现场存进它自己的槽
      const slots = {
        ...state.slots,
        [state.platform]: {
          keyword: state.keyword,
          items: state.items,
          searchedKeyword: state.searchedKeyword,
          notice: state.notice,
          searchError: state.searchError,
          page: state.page,
          hasMore: state.hasMore,
          activeItemId: state.activeItemId,
          episodes: state.episodes,
          episodesTitle: state.episodesTitle,
          episodesNotice: state.episodesNotice,
          episodesError: state.episodesError,
          episodesLoaded: state.episodesLoaded,
          selectedIndexes: state.selectedIndexes,
        },
      }
      // 切进来：把那个平台之前留下的现场搬回界面
      const next = slots[platform] ?? emptySlot()
      return {
        platform,
        slots,
        keyword: next.keyword,
        items: next.items,
        searchedKeyword: next.searchedKeyword,
        notice: next.notice,
        searchError: next.searchError,
        page: next.page,
        hasMore: next.hasMore,
        activeItemId: next.activeItemId,
        episodes: next.episodes,
        episodesTitle: next.episodesTitle,
        episodesNotice: next.episodesNotice,
        episodesError: next.episodesError,
        episodesLoaded: next.episodesLoaded,
        selectedIndexes: next.selectedIndexes,
        searching: false,
        loadingEpisodes: false,
      }
    }),
  setKeyword: (keyword) =>
    set((state) => patchSlot(state, state.platform, { keyword })),
  setSearchResult: (items, searchedKeyword, notice, platform, hasMore = false) =>
    set((state) =>
      patchSlot(state, platform ?? state.platform, {
        items,
        searchedKeyword,
        notice,
        searchError: null,
        page: 1,
        hasMore,
      }),
    ),
  appendSearchResult: (items, notice, platform, hasMore = false) =>
    set((state) => {
      const target = platform ?? state.platform
      const slot = target === state.platform ? state : (state.slots[target] ?? emptySlot())
      const known = new Set(slot.items.map((item) => item.id))
      return patchSlot(state, target, {
        items: [...slot.items, ...items.filter((item) => !known.has(item.id))],
        notice,
        searchError: null,
        page: slot.page + 1,
        hasMore,
      })
    }),
  setSearching: (searching) => set({ searching }),
  setSearchError: (searchError, platform) =>
    set((state) =>
      patchSlot(state, platform ?? state.platform, {
        searchError,
        items: [],
        searchedKeyword: '',
        page: 0,
        hasMore: false,
      }),
    ),
  setActiveItem: (itemId, platform) =>
    set((state) =>
      patchSlot(state, platform ?? state.platform, {
        activeItemId: itemId,
        selectedIndexes: [],
      }),
    ),
  setEpisodes: (episodes, episodesTitle, episodesNotice, platform) =>
    set((state) =>
      patchSlot(state, platform ?? state.platform, {
        episodes,
        episodesTitle,
        episodesNotice,
        episodesError: null,
        episodesLoaded: true,
      }),
    ),
  setItemEpisodeTotal: (itemId, total, platform) =>
    set((state) => {
      const target = platform ?? state.platform
      const items =
        target === state.platform
          ? state.items
          : (state.slots[target] ?? emptySlot()).items
      const patched = items.map((item) =>
        item.id === itemId ? { ...item, episode_total: total } : item,
      )
      return patchSlot(state, target, { items: patched })
    }),
  setLoadingEpisodes: (loadingEpisodes) => set({ loadingEpisodes }),
  setEpisodesError: (episodesError, platform) =>
    set((state) =>
      patchSlot(state, platform ?? state.platform, {
        episodesError,
        episodes: [],
        episodesLoaded: true,
        selectedIndexes: [],
      }),
    ),
  toggleIndex: (index) =>
    set((state) => {
      const selected = state.selectedIndexes.includes(index)
        ? state.selectedIndexes.filter((value) => value !== index)
        : [...state.selectedIndexes, index].sort((a, b) => a - b)
      return patchSlot(state, state.platform, { selectedIndexes: selected })
    }),
  setSelectedIndexes: (selectedIndexes) =>
    set((state) => patchSlot(state, state.platform, { selectedIndexes })),
  clearSelection: () =>
    set((state) => patchSlot(state, state.platform, { selectedIndexes: [] })),
  removeSearchItem: (itemId, platform) =>
    set((state) => {
      const target = platform ?? state.platform
      const currentSlot =
        target === state.platform ? state : (state.slots[target] ?? emptySlot())
      const nextItems = currentSlot.items.filter((item) => item.id !== itemId)
      const isRemovingActive = currentSlot.activeItemId === itemId
      return patchSlot(state, target, {
        items: nextItems,
        ...(nextItems.length === 0 ? { notice: '' } : {}),
        ...(isRemovingActive
          ? {
              activeItemId: null,
              episodes: [],
              episodesTitle: '',
              episodesNotice: '',
              episodesError: null,
              episodesLoaded: false,
              selectedIndexes: [],
            }
          : {}),
      })
    }),
  clearSearchResults: (platform) =>
    set((state) => {
      const target = platform ?? state.platform
      return patchSlot(state, target, {
        items: [],
        searchedKeyword: '',
        notice: '',
        searchError: null,
        page: 0,
        hasMore: false,
        activeItemId: null,
        episodes: [],
        episodesTitle: '',
        episodesNotice: '',
        episodesError: null,
        episodesLoaded: false,
        selectedIndexes: [],
      })
    }),
}))
