import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { API_BASE } from '@/lib/api'
import { LIVE_QUERY_KEYS } from '@/hooks/useLive'
import type { LiveSessionsResponse } from '@/types/live'

// 与 useNotificationStream 保持同一种解析方式：浏览器同源 /api，独立部署可用完整地址
function resolveWsUrl(path: string): string {
  const base = API_BASE.replace(/\/$/, '')
  if (/^https?:\/\//.test(base)) {
    return `${base.replace(/^http/, 'ws')}${path}`
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}${base}${path}`
}

const RECONNECT_MIN_MS = 1_000
const RECONNECT_MAX_MS = 15_000

/**
 * 订阅 `/ws/live` 的会话快照（docs/10 §6）。
 *
 * 服务端每秒推一次**全量快照**，形状与 `GET /sessions` 一致，所以这里直接写进
 * react-query 缓存，页面无需区分「来自 WS 还是 HTTP」。连上之后 `useLiveSessions`
 * 会停掉轮询；断开时 hook 自动退避重连，期间轮询兜底，页面不会停在旧数字上。
 */
export function useLiveStream(enabled = true): { connected: boolean } {
  const queryClient = useQueryClient()
  const [connected, setConnected] = useState(false)
  const socketRef = useRef<WebSocket | null>(null)

  useEffect(() => {
    if (!enabled) {
      setConnected(false)
      return
    }
    let disposed = false
    let attempt = 0
    let timer: number | null = null

    const apply = (frame: LiveSessionsResponse) => {
      queryClient.setQueryData(LIVE_QUERY_KEYS.sessions, frame)
      // 起停会话会改槽位计数：一起同步设置缓存，否则统计卡停在旧值
      queryClient.setQueryData(LIVE_QUERY_KEYS.settings, (old: unknown) => {
        if (!old || typeof old !== 'object') return old
        return {
          ...(old as Record<string, unknown>),
          running: frame.running,
          queued: frame.queued,
          effective_limit: frame.effective_limit,
        }
      })
    }

    const connect = () => {
      if (disposed) return
      // 直播路由挂在 /api/live 下（routers/live.py 的 prefix="/live"），
      // 所以 WebSocket 是 /api/live/ws/live，不是 /api/ws/live。
      // 少这一段会拿到 403，页面退回 5 秒轮询，而 HTTP /sessions 不带 danmaku，
      // 弹幕列表就永远是空的（2026-12 实测 /api/ws/live=403、/api/live/ws/live=101）。
      const socket = new WebSocket(resolveWsUrl('/live/ws/live'))
      socketRef.current = socket

      socket.onopen = () => {
        if (disposed) return
        attempt = 0
        setConnected(true)
      }

      socket.onmessage = (event) => {
        if (disposed) return
        let data: unknown
        try {
          data = JSON.parse(event.data as string)
        } catch {
          return
        }
        if (!data || typeof data !== 'object') return
        const frame = data as LiveSessionsResponse & { type?: string }
        if (frame.type !== 'live_snapshot' || !Array.isArray(frame.items)) return
        apply(frame)
      }

      const scheduleReconnect = () => {
        if (disposed) return
        setConnected(false)
        const delay = Math.min(RECONNECT_MAX_MS, RECONNECT_MIN_MS * 2 ** attempt)
        attempt += 1
        timer = window.setTimeout(connect, delay)
      }

      socket.onclose = scheduleReconnect
      socket.onerror = () => socket.close()
    }

    connect()

    return () => {
      disposed = true
      if (timer !== null) window.clearTimeout(timer)
      const socket = socketRef.current
      socketRef.current = null
      socket?.close()
    }
  }, [enabled, queryClient])

  return { connected }
}
