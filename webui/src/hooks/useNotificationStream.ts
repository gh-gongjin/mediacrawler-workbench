import { useEffect } from 'react'
import { playNotificationSound } from '@/components/notifications/notificationUi'
import { API_BASE, notificationApi } from '@/lib/api'
import { useNotificationStore } from '@/store/notificationStore'
import type { AppNotification } from '@/types/notification'

// 模块级单例：全站只连一条通知 WS，与 /ws/status 分开
let notificationWs: WebSocket | null = null
let reconnectTimer: ReturnType<typeof setTimeout> | null = null
let pollTimer: ReturnType<typeof setInterval> | null = null
let connectionCount = 0
let initialPromise: Promise<void> | null = null

function resolveWsUrl(path: string): string {
  const base = API_BASE.replace(/\/$/, '')
  if (/^https?:\/\//.test(base)) {
    return `${base.replace(/^http/, 'ws')}${path}`
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}${base}${path}`
}

function loadInitialOnce(): Promise<void> {
  if (useNotificationStore.getState().loaded) return Promise.resolve()
  if (initialPromise) return initialPromise
  initialPromise = notificationApi
    .list({ limit: 50 })
    .then((response) => useNotificationStore.getState().applySnapshot(response.data))
    .catch(() => undefined)
    .finally(() => {
      initialPromise = null
    })
  return initialPromise
}

async function catchUp(): Promise<void> {
  const { loaded, lastId } = useNotificationStore.getState()
  if (!loaded) {
    await loadInitialOnce()
    return
  }
  try {
    const response = await notificationApi.list({
      limit: 50,
      since_id: lastId ?? undefined,
    })
    const store = useNotificationStore.getState()
    if (response.data.items.length) {
      // 断线补齐不补弹历史 toast，避免一次弹一串
      store.mergeItems(response.data.items)
    }
    store.applyReadResult(response.data)
  } catch {
    // 服务未就绪时保持当前列表，等下一次重连
  }
}

function stopPolling(): void {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function startPolling(): void {
  if (pollTimer) return
  void catchUp()
  pollTimer = setInterval(() => void catchUp(), 15000)
}

export function useNotificationStream() {
  useEffect(() => {
    connectionCount++

    const connect = () => {
      if (reconnectTimer) {
        clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
      if (
        notificationWs &&
        (notificationWs.readyState === WebSocket.OPEN ||
          notificationWs.readyState === WebSocket.CONNECTING)
      ) {
        return
      }

      const ws = new WebSocket(resolveWsUrl('/ws/notifications'))
      notificationWs = ws

      ws.onopen = () => {
        if (notificationWs !== ws) return
        stopPolling()
      }

      ws.onmessage = (event) => {
        if (notificationWs !== ws) return
        let data: unknown
        try {
          data = JSON.parse(event.data)
        } catch {
          return
        }
        if (!data || typeof data !== 'object') return
        const frame = data as {
          type?: string
          unread_count?: number
          unread_counts?: Record<string, number>
          last_id?: string | null
          data?: AppNotification
        }
        if (frame.type === 'hello') {
          const store = useNotificationStore.getState()
          store.applyReadResult({
            unread_count: frame.unread_count ?? 0,
            unread_counts: frame.unread_counts ?? {},
          })
          if (store.loaded) void catchUp()
          else void loadInitialOnce()
          return
        }
        if (frame.type === 'notification' && frame.data) {
          const store = useNotificationStore.getState()
          const fresh = store.mergeItems([frame.data])
          if (!fresh.length) return
          const toastCount = store.toasts.length
          store.pushToast(frame.data)
          const next = useNotificationStore.getState()
          if (next.toasts.length !== toastCount && next.prefs.sound) {
            playNotificationSound()
          }
        }
      }

      ws.onclose = () => {
        if (notificationWs !== ws) return
        notificationWs = null
        if (connectionCount > 0) {
          startPolling()
          reconnectTimer = setTimeout(connect, 2000)
        }
      }

      ws.onerror = (error) => {
        if (notificationWs !== ws) return
        console.error('Notification WebSocket error:', error)
      }
    }

    void loadInitialOnce()
    connect()

    const handleVisibility = () => {
      if (document.visibilityState !== 'visible') return
      if (!notificationWs || notificationWs.readyState !== WebSocket.OPEN) {
        connect()
      }
      void catchUp()
    }
    document.addEventListener('visibilitychange', handleVisibility)

    return () => {
      document.removeEventListener('visibilitychange', handleVisibility)
      connectionCount--
      if (connectionCount === 0) {
        if (reconnectTimer) {
          clearTimeout(reconnectTimer)
          reconnectTimer = null
        }
        stopPolling()
        if (notificationWs) {
          const ws = notificationWs
          notificationWs = null
          ws.close()
        }
      }
    }
  }, [])
}
