import { create } from 'zustand'
import type { LinkParseResult } from '@/types/download'

export type LibraryView = 'list' | 'group' | 'cloud'
export type WebTab = 'media' | 'content'

interface DownloadParseState {
  url: string
  parseResult: LinkParseResult | null
  selectedId: string | null
  parseError: string | null
  parsing: boolean
  libraryView: LibraryView
  librarySelectedId: string | null
  libraryGroupId: string | null
  libraryCollapsed: Record<string, boolean>
  socialView: LibraryView
  socialSelectedId: string | null
  socialBatchId: string | null
  socialCollapsed: Record<string, boolean>
  webTab: WebTab
  webContentUrl: string
  setUrl: (url: string) => void
  setParseResult: (result: LinkParseResult | null) => void
  setSelectedId: (id: string | null) => void
  setParseError: (error: string | null) => void
  setParsing: (parsing: boolean) => void
  setLibraryView: (view: LibraryView) => void
  setLibrarySelectedId: (id: string | null) => void
  setLibraryGroupId: (id: string | null) => void
  setLibraryCollapsed: (id: string, collapsed: boolean) => void
  setSocialView: (view: LibraryView) => void
  setSocialSelectedId: (id: string | null) => void
  setSocialBatchId: (id: string | null) => void
  setSocialCollapsed: (id: string, collapsed: boolean) => void
  setWebTab: (tab: WebTab) => void
  setWebContentUrl: (url: string) => void
  expandGroups: (ids: Array<string | null | undefined>) => void
  reset: () => void
}

const initial = {
  url: '',
  parseResult: null,
  selectedId: null,
  parseError: null,
  parsing: false,
  libraryView: 'list' as LibraryView,
  librarySelectedId: null,
  libraryGroupId: null,
  libraryCollapsed: {} as Record<string, boolean>,
  socialView: 'list' as LibraryView,
  socialSelectedId: null,
  socialBatchId: null,
  socialCollapsed: {} as Record<string, boolean>,
  webTab: 'media' as WebTab,
  webContentUrl: '',
}

export const useDownloadParseStore = create<DownloadParseState>((set) => ({
  ...initial,
  setUrl: (url) => set({ url }),
  setParseResult: (parseResult) => set({ parseResult }),
  setSelectedId: (selectedId) => set({ selectedId }),
  setParseError: (parseError) => set({ parseError }),
  setParsing: (parsing) => set({ parsing }),
  setLibraryView: (libraryView) => set({ libraryView }),
  setLibrarySelectedId: (librarySelectedId) => set({ librarySelectedId }),
  setLibraryGroupId: (libraryGroupId) => set({ libraryGroupId }),
  setLibraryCollapsed: (id, collapsed) =>
    set((state) => ({ libraryCollapsed: { ...state.libraryCollapsed, [id]: collapsed } })),
  setSocialView: (socialView) => set({ socialView }),
  setSocialSelectedId: (socialSelectedId) => set({ socialSelectedId }),
  setSocialBatchId: (socialBatchId) => set({ socialBatchId }),
  setSocialCollapsed: (id, collapsed) =>
    set((state) => ({ socialCollapsed: { ...state.socialCollapsed, [id]: collapsed } })),
  setWebTab: (webTab) => set({ webTab }),
  setWebContentUrl: (webContentUrl) => set({ webContentUrl }),
  expandGroups: (ids) =>
    set((state) => {
      const next = { ...state.libraryCollapsed }
      for (const id of ids) {
        if (id) next[id] = false
      }
      return { libraryCollapsed: next }
    }),
  reset: () => set(initial),
}))
