import { create } from 'zustand'
import type {
  MusicSourceState,
  MusicViewId,
  MusicQualityOption,
  MusicTrack,
} from '@/types/music'

export interface MusicResolvedTarget {
  kind: string
  title: string
  total: number
}

interface MusicSearchPayload {
  searched: string
  resolved: MusicResolvedTarget | null
  results: MusicTrack[]
  /** 聚合搜索逐源状态；单源搜索为空。失败源只做页面内落点，不弹提示条 */
  sources?: MusicSourceState[]
  /** 后端的聚合提示（如「2/3 源返回结果」），同样只做页面内落点 */
  notice?: string
}

// 每个视图各自记住搜索条件与结果：切 tab 只是换视图，不能把刚搜到的东西清掉
interface MusicSearchSnapshot {
  query: string
  quality: MusicQualityOption
  searched: string
  resolved: MusicResolvedTarget | null
  results: MusicTrack[]
  sources: MusicSourceState[]
  notice: string
  /** 行内换源选定的来源，按结果行 id 记；随该视图快照一起缓存 */
  switched: Record<string, MusicTrack>
  /** 行内单独选的音质；没选过的行跟随顶部「默认音质」 */
  rowQuality: Record<string, MusicQualityOption>
  selected: Set<string>
}

// 搜索条件与结果留在全局：音乐页切走会卸载，local state 会连同已搜到的列表一起丢
interface MusicSearchState {
  platform: MusicViewId
  query: string
  quality: MusicQualityOption
  searched: string
  resolved: MusicResolvedTarget | null
  results: MusicTrack[]
  sources: MusicSourceState[]
  notice: string
  /** 行内换源选定的来源；只在聚合视图里产生，单源视图恒为空 */
  switched: Record<string, MusicTrack>
  /** 行内单独选的音质；跟随视图快照缓存，切 tab 不丢 */
  rowQuality: Record<string, MusicQualityOption>
  selected: Set<string>
  searching: boolean
  /** 搜索序号留在 store 里，切页期间返回的旧请求也能按新序号丢弃 */
  searchToken: number
  /** 在飞搜索所属视图：切 tab 后结果仍回到发起视图，不污染当前视图 */
  searchPlatform: MusicViewId | null
  cache: Partial<Record<MusicViewId, MusicSearchSnapshot>>
  setQuery: (query: string) => void
  setQuality: (quality: MusicQualityOption) => void
  setSelected: (selected: Set<string>) => void
  toggleSelected: (id: string) => void
  /** 行内「用此源 / 恢复」：传 null 即恢复该行的默认来源 */
  setSwitched: (rowId: string, track: MusicTrack | null) => void
  /** 行内音质：传 auto 即跟随顶部默认音质 */
  setRowQuality: (rowId: string, option: MusicQualityOption) => void
  clearResults: () => void
  switchPlatform: (platform: MusicViewId) => void
  beginSearch: () => number
  applyResults: (token: number, payload: MusicSearchPayload) => boolean
  failSearch: (token: number) => boolean
}

const emptyResults = {
  searched: '',
  resolved: null,
  results: [] as MusicTrack[],
  sources: [] as MusicSourceState[],
  notice: '',
  switched: {} as Record<string, MusicTrack>,
  rowQuality: {} as Record<string, MusicQualityOption>,
  selected: new Set<string>(),
  searching: false,
}

export const useMusicStore = create<MusicSearchState>((set, get) => ({
  // 进页面默认落在「全部平台」聚合视图（页签顺序也是 all 在第一位），
  // 不要先停在 QQ音乐再让用户自己点过去
  platform: 'all',
  query: '',
  quality: 'auto',
  ...emptyResults,
  searchToken: 0,
  searchPlatform: null,
  cache: {},
  setQuery: (query) => set({ query }),
  // 顶部音质是整批默认值：一改就重置行内单独选择，避免「一半跟默认、一半不跟」
  setQuality: (quality) => set({ quality, rowQuality: {} }),
  setSelected: (selected) => set({ selected }),
  toggleSelected: (id) =>
    set((state) => {
      const selected = new Set(state.selected)
      if (selected.has(id)) selected.delete(id)
      else selected.add(id)
      return { selected }
    }),
  setSwitched: (rowId, track) =>
    set((state) => {
      const switched = { ...state.switched }
      if (track) switched[rowId] = track
      else delete switched[rowId]
      // 换源后曲目可用的音质档位可能变了，行内单独选择退回默认值
      const rowQuality = { ...state.rowQuality }
      delete rowQuality[rowId]
      return { switched, rowQuality }
    }),
  setRowQuality: (rowId, option) =>
    set((state) => {
      const rowQuality = { ...state.rowQuality }
      if (option === 'auto') delete rowQuality[rowId]
      else rowQuality[rowId] = option
      return { rowQuality }
    }),
  clearResults: () =>
    set((state) => {
      const cache = { ...state.cache }
      delete cache[state.platform]
      return {
        ...emptyResults,
        selected: new Set<string>(),
        searchToken: state.searchToken + 1,
        searchPlatform: null,
        cache,
      }
    }),
  switchPlatform: (platform) => {
    const state = get()
    if (platform === state.platform) return
    const cache: Partial<Record<MusicViewId, MusicSearchSnapshot>> = {
      ...state.cache,
      [state.platform]: {
        query: state.query,
        quality: state.quality,
        searched: state.searched,
        resolved: state.resolved,
        results: state.results,
        sources: state.sources,
        notice: state.notice,
        switched: state.switched,
        rowQuality: state.rowQuality,
        selected: state.selected,
      },
    }
    const saved = cache[platform]
    set({
      platform,
      cache,
      query: saved?.query ?? '',
      quality: saved?.quality ?? 'auto',
      searched: saved?.searched ?? '',
      resolved: saved?.resolved ?? null,
      results: saved?.results ?? [],
      sources: saved?.sources ?? [],
      notice: saved?.notice ?? '',
      switched: saved?.switched ?? {},
      rowQuality: saved?.rowQuality ?? {},
      selected: saved?.selected ?? new Set<string>(),
      searching: state.searchPlatform === platform,
    })
  },
  beginSearch: () => {
    const token = get().searchToken + 1
    set({ searchToken: token, searchPlatform: get().platform, searching: true })
    return token
  },
  applyResults: (token, payload) => {
    const state = get()
    if (token !== state.searchToken) return false
    // 新一轮结果必然让上一轮的「换源」选择失效；单源搜索显式清空聚合状态
    const filled = {
      sources: payload.sources ?? [],
      notice: payload.notice ?? '',
      switched: {} as Record<string, MusicTrack>,
      rowQuality: {} as Record<string, MusicQualityOption>,
    }
    const origin = state.searchPlatform
    if (origin && origin !== state.platform) {
      const saved = state.cache[origin]
      set({
        searchPlatform: null,
        cache: {
          ...state.cache,
          [origin]: {
            query: saved?.query ?? '',
            quality: saved?.quality ?? 'auto',
            ...payload,
            ...filled,
            selected: new Set<string>(),
          },
        },
      })
      return true
    }
    set({
      ...payload,
      ...filled,
      selected: new Set<string>(),
      searching: false,
      searchPlatform: null,
    })
    return true
  },
  failSearch: (token) => {
    const state = get()
    if (token !== state.searchToken) return false
    if (state.searchPlatform && state.searchPlatform !== state.platform) {
      set({ searchPlatform: null })
      return true
    }
    set({ searching: false, searchPlatform: null })
    return true
  },
}))
