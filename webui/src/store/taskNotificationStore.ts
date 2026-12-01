import { create } from 'zustand'
import { toast } from 'sonner'

export type TaskNotificationCategory =
  | 'watermark'
  | 'web_download'
  | 'video_download'
  | 'social_crawl'
  | 'auto_tracking'
  | 'mobile_dispatch'
  | 'ai_transcript'

export type TaskNotificationStatus = 'completed' | 'failed'

export interface TaskNotificationItem {
  id: string
  category: TaskNotificationCategory
  status: TaskNotificationStatus
  title: string
  description: string
  createdAt: number
  read: boolean
  targetModule?: 'library' | 'crawl' | 'video' | 'web' | 'tracking' | 'favorites' | 'tasks'
  targetSubView?: string
  itemId?: string
  runId?: string
}

export interface TrackedWatermarkTask {
  taskId: string
  title: string
  sourceKind: string
  sourceRef: string
  startedAt: number
}

interface TaskNotificationStoreState {
  notifications: TaskNotificationItem[]
  soundEnabled: boolean
  desktopPushEnabled: boolean
  activeWatermarkTasks: Record<string, TrackedWatermarkTask>
  pushNotification: (
    payload: Omit<TaskNotificationItem, 'id' | 'createdAt' | 'read'> & {
      dedupKey?: string
      onNavigate?: (item: TaskNotificationItem) => void
    },
  ) => void
  hydrateHistoryItems: (items: TaskNotificationItem[]) => void
  markAllRead: () => void
  markRead: (id: string) => void
  clearAll: () => void
  setSoundEnabled: (enabled: boolean) => void
  setDesktopPushEnabled: (enabled: boolean) => void
  trackWatermarkTask: (task: TrackedWatermarkTask) => void
  untrackWatermarkTask: (taskId: string) => void
}

const STORAGE_NOTIFICATIONS_KEY = 'mwb_task_notifications_v1'
const STORAGE_SOUND_KEY = 'mwb_notify_sound_enabled'
const STORAGE_DESKTOP_KEY = 'mwb_notify_desktop_enabled'
const notifiedKeys = new Set<string>()

function loadSavedNotifications(): TaskNotificationItem[] {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(STORAGE_NOTIFICATIONS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.slice(0, 60)
  } catch {
    return []
  }
}

function saveNotifications(items: TaskNotificationItem[]) {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(STORAGE_NOTIFICATIONS_KEY, JSON.stringify(items.slice(0, 60)))
  } catch {
    // ignore storage quota errors
  }
}

/**
 * 使用 Web Audio API 合成柔和清脆的 Apple 风格完成提示音（无需外部音频资源）
 */
function playTaskChime(status: TaskNotificationStatus) {
  if (typeof window === 'undefined') return
  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
    if (!AudioCtx) return
    const ctx = new AudioCtx()
    const now = ctx.currentTime

    if (status === 'completed') {
      // 清脆上扬双音和弦 (C5 -> G5)
      const freqs = [523.25, 783.99]
      freqs.forEach((freq, idx) => {
        const osc = ctx.createOscillator()
        const gain = ctx.createGain()
        osc.type = 'sine'
        osc.frequency.setValueAtTime(freq, now + idx * 0.09)
        gain.gain.setValueAtTime(0.0001, now + idx * 0.09)
        gain.gain.exponentialRampToValueAtTime(0.08, now + idx * 0.09 + 0.02)
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.09 + 0.36)
        osc.connect(gain)
        gain.connect(ctx.destination)
        osc.start(now + idx * 0.09)
        osc.stop(now + idx * 0.09 + 0.38)
      })
    } else {
      // 柔和低音提示 (A4 -> E4)
      const freqs = [440, 329.63]
      freqs.forEach((freq, idx) => {
        const osc = ctx.createOscillator()
        const gain = ctx.createGain()
        osc.type = 'triangle'
        osc.frequency.setValueAtTime(freq, now + idx * 0.11)
        gain.gain.setValueAtTime(0.0001, now + idx * 0.11)
        gain.gain.exponentialRampToValueAtTime(0.07, now + idx * 0.11 + 0.02)
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.32)
        osc.connect(gain)
        gain.connect(ctx.destination)
        osc.start(now + idx * 0.11)
        osc.stop(now + idx * 0.11 + 0.34)
      })
    }
    window.setTimeout(() => {
      void ctx.close().catch(() => {})
    }, 900)
  } catch {
    // ignore audio context restrictions
  }
}

/**
 * 触发 macOS / 浏览器原生系统桌面通知
 */
function sendNativeDesktopNotification(
  item: TaskNotificationItem,
  onNavigate?: (item: TaskNotificationItem) => void,
) {
  if (typeof window === 'undefined' || !('Notification' in window)) return
  const fire = () => {
    try {
      const n = new window.Notification(item.title, {
        body: item.description,
        silent: true, // 由我们自己的 Web Audio 控制提示音，避免重复响铃
      })
      n.onclick = () => {
        window.focus()
        onNavigate?.(item)
        n.close()
      }
    } catch {
      // ignore
    }
  }

  if (window.Notification.permission === 'granted') {
    fire()
  } else if (window.Notification.permission === 'default') {
    void window.Notification.requestPermission().then((perm) => {
      if (perm === 'granted') fire()
    })
  }
}

export const useTaskNotificationStore = create<TaskNotificationStoreState>((set, get) => ({
  notifications: loadSavedNotifications(),
  soundEnabled:
    typeof window !== 'undefined'
      ? window.localStorage.getItem(STORAGE_SOUND_KEY) !== 'false'
      : true,
  desktopPushEnabled:
    typeof window !== 'undefined'
      ? window.localStorage.getItem(STORAGE_DESKTOP_KEY) !== 'false'
      : true,
  activeWatermarkTasks: {},

  pushNotification: ({ dedupKey, onNavigate, ...rest }) => {
    const key = dedupKey || `${rest.category}:${rest.status}:${rest.title}:${rest.description}`
    if (notifiedKeys.has(key)) return
    notifiedKeys.add(key)

    const newItem: TaskNotificationItem = {
      ...rest,
      id: `ntf_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      createdAt: Date.now(),
      read: false,
    }

    const updated = [newItem, ...get().notifications].slice(0, 60)
    saveNotifications(updated)
    set({ notifications: updated })

    // 1. 播放完成提示音
    if (get().soundEnabled) {
      playTaskChime(newItem.status)
    }

    // 2. 右上角应用内 Toast 横幅通知
    const actionLabel =
      newItem.targetModule === 'library'
        ? '查看素材'
        : newItem.targetModule === 'tasks'
          ? '查看任务'
          : '立即查看'

    if (newItem.status === 'completed') {
      toast.success(newItem.title, {
        description: newItem.description,
        duration: 7000,
        action: onNavigate
          ? {
              label: actionLabel,
              onClick: () => {
                get().markRead(newItem.id)
                onNavigate(newItem)
              },
            }
          : undefined,
      })
    } else {
      toast.error(newItem.title, {
        description: newItem.description,
        duration: 9000,
        action: onNavigate
          ? {
              label: '查看详情',
              onClick: () => {
                get().markRead(newItem.id)
                onNavigate(newItem)
              },
            }
          : undefined,
      })
    }

    // 3. 发送 macOS 原生系统通知
    if (get().desktopPushEnabled) {
      sendNativeDesktopNotification(newItem, onNavigate)
    }
  },

  hydrateHistoryItems: (incoming) => {
    if (!incoming || incoming.length === 0) return
    const existing = get().notifications
    const existingIds = new Set(existing.map((item) => item.id))
    let changed = false
    const merged = [...existing]
    for (const item of incoming) {
      notifiedKeys.add(item.id)
      if (!existingIds.has(item.id)) {
        existingIds.add(item.id)
        merged.push(item)
        changed = true
      }
    }
    if (!changed) return
    merged.sort((a, b) => b.createdAt - a.createdAt)
    const trimmed = merged.slice(0, 60)
    saveNotifications(trimmed)
    set({ notifications: trimmed })
  },

  markAllRead: () => {
    const updated = get().notifications.map((n) => ({ ...n, read: true }))
    saveNotifications(updated)
    set({ notifications: updated })
  },

  markRead: (id) => {
    const updated = get().notifications.map((n) => (n.id === id ? { ...n, read: true } : n))
    saveNotifications(updated)
    set({ notifications: updated })
  },

  clearAll: () => {
    saveNotifications([])
    set({ notifications: [] })
  },

  setSoundEnabled: (enabled) => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_SOUND_KEY, String(enabled))
    }
    set({ soundEnabled: enabled })
  },

  setDesktopPushEnabled: (enabled) => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_DESKTOP_KEY, String(enabled))
      if (enabled && 'Notification' in window && window.Notification.permission === 'default') {
        void window.Notification.requestPermission()
      }
    }
    set({ desktopPushEnabled: enabled })
  },

  trackWatermarkTask: (task) => {
    set((state) => ({
      activeWatermarkTasks: {
        ...state.activeWatermarkTasks,
        [task.taskId]: task,
      },
    }))
  },

  untrackWatermarkTask: (taskId) => {
    set((state) => {
      const next = { ...state.activeWatermarkTasks }
      delete next[taskId]
      return { activeWatermarkTasks: next }
    })
  },
}))
