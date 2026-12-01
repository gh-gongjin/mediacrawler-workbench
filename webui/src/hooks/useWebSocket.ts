import { useEffect, useRef } from 'react'
import { API_BASE } from '@/lib/api'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CrawlerProgress, CrawlerStatus, LogEntry } from '@/types/crawler'

// 模块级单例，确保全局只有一个 WebSocket 连接
let globalWs: WebSocket | null = null
let globalReconnectTimer: ReturnType<typeof setTimeout> | null = null
let connectionCount = 0  // 跟踪连接使用者数量

// VITE_API_BASE 指向绝对地址时（桌面壳/独立部署）跟着它走，否则用当前页面同源
function resolveWsUrl(path: string): string {
  const base = API_BASE.replace(/\/$/, '')
  if (/^https?:\/\//.test(base)) {
    return `${base.replace(/^http/, 'ws')}${path}`
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}${base}${path}`
}

export function useLogWebSocket() {
  const addLog = useCrawlerStore((state) => state.addLog)
  const addLogRef = useRef(addLog)

  // 保持 addLog 引用最新
  useEffect(() => {
    addLogRef.current = addLog
  }, [addLog])

  useEffect(() => {
    connectionCount++

    const connect = () => {
      if (globalReconnectTimer) {
        clearTimeout(globalReconnectTimer)
        globalReconnectTimer = null
      }

      // 如果已经连接或正在连接，不重复创建
      if (globalWs && (globalWs.readyState === WebSocket.OPEN || globalWs.readyState === WebSocket.CONNECTING)) {
        return
      }

      const wsUrl = resolveWsUrl('/ws/logs')

      const ws = new WebSocket(wsUrl)
      globalWs = ws

      ws.onopen = () => {
        if (globalWs !== ws) return
        console.log('WebSocket connected')
      }

      ws.onmessage = (event) => {
        if (globalWs !== ws) return
        if (event.data === 'ping') {
          ws.send('pong')
          return
        }
        if (event.data === 'pong') {
          return
        }

        try {
          const log: LogEntry = JSON.parse(event.data)
          if (log.id && log.message) {
            addLogRef.current(log)
          }
        } catch (e) {
          console.warn('Failed to parse WebSocket message:', event.data)
        }
      }

      ws.onclose = () => {
        if (globalWs !== ws) return
        console.log('WebSocket disconnected')
        globalWs = null
        // 只在还有使用者时才重连
        if (connectionCount > 0) {
          globalReconnectTimer = setTimeout(connect, 2000)
        }
      }

      ws.onerror = (error) => {
        if (globalWs !== ws) return
        console.error('WebSocket error:', error)
      }
    }

    // 首次连接
    connect()

    // Heartbeat
    const heartbeat = setInterval(() => {
      if (globalWs && globalWs.readyState === WebSocket.OPEN) {
        globalWs.send('ping')
      }
    }, 30000)

    return () => {
      connectionCount--
      clearInterval(heartbeat)

      // 只在没有使用者时才断开连接
      if (connectionCount === 0) {
        if (globalReconnectTimer) {
          clearTimeout(globalReconnectTimer)
          globalReconnectTimer = null
        }
        if (globalWs) {
          const ws = globalWs
          globalWs = null
          ws.close()
        }
      }
    }
  }, [])  // 空依赖数组

  return { ws: globalWs }
}

// 模块级单例，全站共用一个状态推送连接
let statusWs: WebSocket | null = null
let statusReconnectTimer: ReturnType<typeof setTimeout> | null = null
let statusFallbackTimer: ReturnType<typeof setInterval> | null = null
let statusConnectionCount = 0

export function useStatusWebSocket() {
  const setStatus = useCrawlerStore((state) => state.setStatus)
  const setRunningInfo = useCrawlerStore((state) => state.setRunningInfo)
  const setProgress = useCrawlerStore((state) => state.setProgress)

  const applyRef = useRef({ setStatus, setRunningInfo, setProgress })
  useEffect(() => {
    applyRef.current = { setStatus, setRunningInfo, setProgress }
  }, [setStatus, setRunningInfo, setProgress])

  useEffect(() => {
    statusConnectionCount++

    const applyStatus = (data: CrawlerStatus & {
      platforms?: Record<string, {
        status?: string
        crawler_type?: string | null
        started_at?: string | null
        progress?: CrawlerProgress | null
      }>
    }) => {
      if (!data || typeof data.status !== 'string') return
      const { applyRunState, runs } = useCrawlerStore.getState()
      const platforms = data.platforms
      if (platforms) {
        // 跨平台并发：每个平台的运行状态各存一份
        for (const [plat, run] of Object.entries(platforms)) {
          applyRunState(plat, {
            status: (run.status as CrawlerStatus['status']) ?? 'idle',
            crawlerType: run.crawler_type ?? null,
            startedAt: run.started_at ?? null,
            progress: run.progress ?? null,
          })
        }
        // 后端已不存在的平台（服务重启等）状态回落到 idle
        for (const plat of Object.keys(runs)) {
          if (!(plat in platforms)) {
            applyRunState(plat, {
              status: 'idle',
              crawlerType: null,
              startedAt: null,
              progress: null,
            })
          }
        }
        return
      }
      // 旧后端没有 platforms 明细，退回单任务语义
      applyRef.current.setStatus(data.status)
      applyRef.current.setRunningInfo(data.platform, data.crawler_type, data.started_at)
      applyRef.current.setProgress(data.progress ?? null)
    }

    // WebSocket 断开期间用 HTTP 轮询兜底，连上后立即停止
    const pollStatus = async () => {
      try {
        const response = await fetch(`${API_BASE}/crawler/status`)
        if (!response.ok) return
        applyStatus(await response.json())
      } catch {
        // 服务未就绪时保持当前状态，等下一次轮询或重连
      }
    }

    const stopFallback = () => {
      if (statusFallbackTimer) {
        clearInterval(statusFallbackTimer)
        statusFallbackTimer = null
      }
    }

    const startFallback = () => {
      if (statusFallbackTimer) return
      void pollStatus()
      statusFallbackTimer = setInterval(pollStatus, 2000)
    }

    const connect = () => {
      if (statusReconnectTimer) {
        clearTimeout(statusReconnectTimer)
        statusReconnectTimer = null
      }
      if (
        statusWs &&
        (statusWs.readyState === WebSocket.OPEN || statusWs.readyState === WebSocket.CONNECTING)
      ) {
        return
      }

      const ws = new WebSocket(resolveWsUrl('/ws/status'))
      statusWs = ws

      ws.onopen = () => {
        if (statusWs !== ws) return
        stopFallback()
      }

      ws.onmessage = (event) => {
        if (statusWs !== ws) return
        try {
          applyStatus(JSON.parse(event.data))
        } catch (e) {
          console.warn('Failed to parse status WebSocket message:', event.data)
        }
      }

      ws.onclose = () => {
        if (statusWs !== ws) return
        statusWs = null
        if (statusConnectionCount > 0) {
          startFallback()
          statusReconnectTimer = setTimeout(connect, 2000)
        }
      }

      ws.onerror = (error) => {
        if (statusWs !== ws) return
        console.error('Status WebSocket error:', error)
      }
    }

    connect()

    return () => {
      statusConnectionCount--
      if (statusConnectionCount === 0) {
        if (statusReconnectTimer) {
          clearTimeout(statusReconnectTimer)
          statusReconnectTimer = null
        }
        stopFallback()
        if (statusWs) {
          const ws = statusWs
          statusWs = null
          ws.close()
        }
      }
    }
  }, [])
}
