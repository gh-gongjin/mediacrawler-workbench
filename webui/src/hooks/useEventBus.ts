import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'

interface EventEnvelope {
  topic?: string
  ts?: number
  data?: Record<string, unknown>
}

/**
 * 全局 WebSocket 事件总线订阅（/api/ws/events）。
 * 替代高频轮询，收到后端状态变更后精准失效对应的 React Query 缓存。
 */
export function useEventBus(): void {
  const queryClient = useQueryClient()

  useEffect(() => {
    let closed = false
    let ws: WebSocket | null = null
    let reconnectTimer: number | null = null
    let pingTimer: number | null = null
    let retryDelay = 1500

    const connect = () => {
      if (closed) return
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      const url = `${proto}//${window.location.host}/api/ws/events`
      try {
        ws = new WebSocket(url)
      } catch {
        scheduleReconnect()
        return
      }

      ws.onopen = () => {
        retryDelay = 1500
        if (pingTimer !== null) window.clearInterval(pingTimer)
        pingTimer = window.setInterval(() => {
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send('ping')
          }
        }, 25000)
      }

      ws.onmessage = (event) => {
        if (event.data === 'pong') return
        let msg: EventEnvelope
        try {
          msg = JSON.parse(String(event.data)) as EventEnvelope
        } catch {
          return
        }
        switch (msg.topic) {
          case 'library.changed':
            void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
            void queryClient.invalidateQueries({ queryKey: ['libraryDuplicates'] })
            break
          case 'semantic.updated':
            void queryClient.invalidateQueries({ queryKey: ['semanticStatus'] })
            break
          case 'engine.updated':
            void queryClient.invalidateQueries({ queryKey: ['enginesStatus'] })
            break
          case 'video_dub.updated':
            void queryClient.invalidateQueries({ queryKey: ['videoDubTasks'] })
            break
          default:
            break
        }
      }

      ws.onclose = () => {
        if (pingTimer !== null) {
          window.clearInterval(pingTimer)
          pingTimer = null
        }
        scheduleReconnect()
      }

      ws.onerror = () => {
        try {
          ws?.close()
        } catch {
          // ignore
        }
      }
    }

    const scheduleReconnect = () => {
      if (closed) return
      reconnectTimer = window.setTimeout(connect, retryDelay)
      retryDelay = Math.min(retryDelay * 1.5, 15000)
    }

    connect()

    return () => {
      closed = true
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      if (pingTimer !== null) window.clearInterval(pingTimer)
      try {
        ws?.close()
      } catch {
        // ignore
      }
    }
  }, [queryClient])
}
