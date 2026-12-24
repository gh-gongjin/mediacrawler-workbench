import { create } from 'zustand'
import type { PluginStatusFilter } from './PrivatePluginsTab'
import type { SearchResultItem } from './types'

export type PrivateTabKey = 'discover' | 'offline' | 'tasks' | 'favorites' | 'history' | 'plugins'

interface PrivateContentState {
  activeTab: PrivateTabKey
  incognito: boolean
  sessionUnlocked: boolean
  queryText: string
  kindFilter: string
  sourceFilter: string
  results: SearchResultItem[]
  filteredCount: number
  currentPage: number
  lastQuery: string | null
  pluginQuery: string
  pluginStatusFilter: PluginStatusFilter
  favoriteGroupFilter: string
  setActiveTab: (tab: PrivateTabKey) => void
  setIncognito: (value: boolean) => void
  setSessionUnlocked: (value: boolean) => void
  setQueryText: (value: string) => void
  setKindFilter: (value: string) => void
  setSourceFilter: (value: string) => void
  setResults: (updater: SearchResultItem[] | ((prev: SearchResultItem[]) => SearchResultItem[])) => void
  setFilteredCount: (updater: number | ((prev: number) => number)) => void
  setCurrentPage: (value: number) => void
  setLastQuery: (value: string | null) => void
  setPluginQuery: (value: string) => void
  setPluginStatusFilter: (value: PluginStatusFilter) => void
  setFavoriteGroupFilter: (value: string) => void
  clearSensitiveResults: () => void
}

export const usePrivateContentStore = create<PrivateContentState>((set) => ({
  activeTab: 'discover',
  incognito: false,
  sessionUnlocked: false,
  queryText: '',
  kindFilter: 'all',
  sourceFilter: 'all',
  results: [],
  filteredCount: 0,
  currentPage: 1,
  lastQuery: null,
  pluginQuery: '',
  pluginStatusFilter: 'all',
  favoriteGroupFilter: 'all',
  setActiveTab: (activeTab) => set({ activeTab }),
  setIncognito: (incognito) => set({ incognito }),
  setSessionUnlocked: (sessionUnlocked) => set({ sessionUnlocked }),
  setQueryText: (queryText) => set({ queryText }),
  setKindFilter: (kindFilter) => set({ kindFilter }),
  setSourceFilter: (sourceFilter) => set({ sourceFilter }),
  setResults: (updater) =>
    set((state) => ({
      results: typeof updater === 'function' ? updater(state.results) : updater,
    })),
  setFilteredCount: (updater) =>
    set((state) => ({
      filteredCount: typeof updater === 'function' ? updater(state.filteredCount) : updater,
    })),
  setCurrentPage: (currentPage) => set({ currentPage }),
  setLastQuery: (lastQuery) => set({ lastQuery }),
  setPluginQuery: (pluginQuery) => set({ pluginQuery }),
  setPluginStatusFilter: (pluginStatusFilter) => set({ pluginStatusFilter }),
  setFavoriteGroupFilter: (favoriteGroupFilter) => set({ favoriteGroupFilter }),
  clearSensitiveResults: () =>
    set({
      results: [],
      filteredCount: 0,
      lastQuery: null,
      currentPage: 1,
      sessionUnlocked: false,
    }),
}))
