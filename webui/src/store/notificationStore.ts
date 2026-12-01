import { create } from 'zustand'
import { readLocal, writeLocal } from '@/lib/storage'
import type {
  AppNotification,
  NotificationCategory,
  NotificationListResponse,
  NotificationReadResult,
} from '@/types/notification'

export type NotificationTab = 'all' | 'unread' | 'error'

export interface NotificationPrefs {
  crawl: boolean
  download: boolean
  account: boolean
  system: boolean
  publish: boolean
  toast: boolean
  sound: boolean
}

const PREFS_KEY = 'notification_prefs'
const MAX_ITEMS = 500

const DEFAULT_PREFS: NotificationPrefs = {
  crawl: true,
  download: true,
  account: true,
  system: true,
  publish: true,
  toast: true,
  sound: false,
}

function loadPrefs(): NotificationPrefs {
  try {
    const raw = readLocal(PREFS_KEY)
    if (!raw) return DEFAULT_PREFS
    const parsed = JSON.parse(raw) as Partial<NotificationPrefs>
    return { ...DEFAULT_PREFS, ...parsed }
  } catch {
    return DEFAULT_PREFS
  }
}

function emptyCounts(): Record<string, number> {
  return { crawl: 0, download: 0, account: 0, system: 0, publish: 0 }
}

function normalizeCounts(raw?: Record<string, number>): Record<string, number> {
  const counts = emptyCounts()
  for (const [key, value] of Object.entries(raw || {})) {
    if (typeof value === 'number' && value > 0) counts[key] = value
  }
  return counts
}

function sumCounts(counts: Record<string, number>): number {
  return Object.values(counts).reduce((total, value) => total + value, 0)
}

function sortItems(items: AppNotification[]): AppNotification[] {
  return [...items].sort(
    (a, b) => (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0),
  )
}

export function isCategoryVisible(
  category: NotificationCategory,
  prefs: NotificationPrefs,
): boolean {
  return prefs[category] !== false
}

export function visibleUnreadCount(
  counts: Record<string, number>,
  prefs: NotificationPrefs,
): number {
  return (Object.keys(counts) as NotificationCategory[]).reduce(
    (total, category) => total + (isCategoryVisible(category, prefs) ? counts[category] || 0 : 0),
    0,
  )
}

interface NotificationState {
  items: AppNotification[]
  unreadByCategory: Record<string, number>
  serverUnread: number
  lastId: string | null
  hasMore: boolean
  loaded: boolean
  loadingMore: boolean
  panelOpen: boolean
  settingsOpen: boolean
  tab: NotificationTab
  prefs: NotificationPrefs
  toasts: AppNotification[]
  applySnapshot: (snapshot: NotificationListResponse) => void
  mergeItems: (incoming: AppNotification[]) => AppNotification[]
  prependOlder: (snapshot: NotificationListResponse) => void
  markReadLocal: (ids: string[]) => void
  markAllReadLocal: () => void
  applyReadResult: (result: NotificationReadResult) => void
  setLoaded: (loaded: boolean) => void
  setLoadingMore: (loading: boolean) => void
  setPanelOpen: (open: boolean) => void
  setSettingsOpen: (open: boolean) => void
  setTab: (tab: NotificationTab) => void
  updatePrefs: (patch: Partial<NotificationPrefs>) => void
  pushToast: (notification: AppNotification) => void
  dismissToast: (id: string) => void
}

export const useNotificationStore = create<NotificationState>((set, get) => ({
  items: [],
  unreadByCategory: emptyCounts(),
  serverUnread: 0,
  lastId: null,
  hasMore: false,
  loaded: false,
  loadingMore: false,
  panelOpen: false,
  settingsOpen: false,
  tab: 'all',
  prefs: loadPrefs(),
  toasts: [],

  applySnapshot: (snapshot) =>
    set({
      items: sortItems(snapshot.items).slice(0, MAX_ITEMS),
      lastId: snapshot.last_id ?? snapshot.items[0]?.id ?? null,
      hasMore: Boolean(snapshot.has_more),
      unreadByCategory: normalizeCounts(snapshot.unread_counts),
      serverUnread: snapshot.unread_count,
      loaded: true,
    }),

  mergeItems: (incoming) => {
    const fresh: AppNotification[] = []
    set((state) => {
      const map = new Map(state.items.map((item) => [item.id, item]))
      const counts = { ...state.unreadByCategory }
      for (const item of incoming) {
        const existing = map.get(item.id)
        if (!existing) {
          fresh.push(item)
          if (!item.read) {
            counts[item.category] = (counts[item.category] || 0) + 1
          }
        } else if (Boolean(existing.read) !== Boolean(item.read)) {
          const delta = item.read ? -1 : 1
          counts[item.category] = Math.max(0, (counts[item.category] || 0) + delta)
        }
        map.set(item.id, { ...existing, ...item })
      }
      const items = sortItems([...map.values()]).slice(0, MAX_ITEMS)
      return {
        items,
        lastId: items[0]?.id ?? state.lastId,
        unreadByCategory: counts,
        serverUnread: sumCounts(counts),
      }
    })
    return fresh
  },

  prependOlder: (snapshot) =>
    set((state) => {
      const seen = new Set(state.items.map((item) => item.id))
      const older = snapshot.items.filter((item) => !seen.has(item.id))
      return {
        items: sortItems([...state.items, ...older]).slice(0, MAX_ITEMS),
        hasMore: Boolean(snapshot.has_more),
        loadingMore: false,
      }
    }),

  markReadLocal: (ids) => {
    const wanted = new Set(ids)
    if (wanted.size === 0) return
    set((state) => {
      const counts = { ...state.unreadByCategory }
      const items = state.items.map((item) => {
        if (!wanted.has(item.id) || item.read) return item
        counts[item.category] = Math.max(0, (counts[item.category] || 0) - 1)
        return { ...item, read: true }
      })
      return { items, unreadByCategory: counts, serverUnread: sumCounts(counts) }
    })
  },

  markAllReadLocal: () =>
    set((state) => ({
      items: state.items.map((item) => (item.read ? item : { ...item, read: true })),
      unreadByCategory: emptyCounts(),
      serverUnread: 0,
    })),

  applyReadResult: (result) =>
    set({
      unreadByCategory: normalizeCounts(result.unread_counts),
      serverUnread: result.unread_count,
    }),

  setLoaded: (loaded) => set({ loaded }),
  setLoadingMore: (loadingMore) => set({ loadingMore }),
  setPanelOpen: (panelOpen) =>
    set((state) => ({ panelOpen, settingsOpen: panelOpen ? state.settingsOpen : false })),
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setTab: (tab) => set({ tab }),

  updatePrefs: (patch) => {
    const prefs = { ...get().prefs, ...patch }
    writeLocal(PREFS_KEY, JSON.stringify(prefs))
    set({ prefs })
  },

  pushToast: (notification) =>
    set((state) => {
      if (!isCategoryVisible(notification.category, state.prefs)) return {}
      if (!state.prefs.toast || !notification.toast) return {}
      if (state.panelOpen) return {}
      if (state.toasts.some((item) => item.id === notification.id)) return {}
      return { toasts: [...state.toasts, notification].slice(-3) }
    }),

  dismissToast: (id) =>
    set((state) => ({ toasts: state.toasts.filter((item) => item.id !== id) })),
}))
