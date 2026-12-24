import { useEffect, useMemo, useRef, useState } from 'react'
import { liveApi, obsApi } from '@/lib/api'
import type { LiveDanmakuItem, LiveSession } from '@/types/live'
import type { ObsLyricsOverlayState } from '@/types/obs'

type OverlayKind = 'danmaku' | 'subtitle' | 'lyrics'

interface OverlayOptions {
  kind: OverlayKind
  sid: string
  fontSize: number
  maxLines: number
  align: 'left' | 'center' | 'right'
  bg: 'transparent' | 'dark'
  showPlatform: boolean
  targetLang: string
}

function buildWsUrl(path: string): string {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${window.location.host}/api${path}`
}

function parseOverlayHash(): OverlayOptions {
  const hash = window.location.hash || ''
  const [rawPath, rawQuery = ''] = hash.replace(/^#\/?/, '').split('?')
  const seg = rawPath.split('/')[1] || 'danmaku'
  const kind: OverlayKind =
    seg === 'subtitle' || seg === 'lyrics' ? seg : 'danmaku'
  const params = new URLSearchParams(rawQuery)
  const fontSize = Math.max(12, Math.min(64, Number(params.get('fontSize')) || 22))
  const maxLines = Math.max(1, Math.min(40, Number(params.get('maxLines')) || 12))
  const rawAlign = params.get('align')
  const align =
    rawAlign === 'center' || rawAlign === 'right' ? rawAlign : 'left'
  const bg = params.get('bg') === 'dark' ? 'dark' : 'transparent'
  const showPlatform = params.get('showPlatform') !== '0'
  const sid = (params.get('sid') || '').trim()
  const targetLang = (params.get('targetLang') || 'zh').trim() || 'zh'
  return { kind, sid, fontSize, maxLines, align, bg, showPlatform, targetLang }
}

const TEXT_OUTLINE = {
  textShadow:
    '0 1px 4px rgba(0, 0, 0, 0.92), 0 0 2px rgba(0, 0, 0, 0.9)',
}

const PLATFORM_LABEL: Record<string, string> = {
  dy: '抖音',
  douyin: '抖音',
  bili: 'B站',
  bilibili: 'B站',
  douyu: '斗鱼',
  huya: '虎牙',
  twitch: 'Twitch',
  kick: 'Kick',
  youtube: 'YouTube',
  iptv: 'IPTV',
}

function DanmakuOverlay({ opts }: { opts: OverlayOptions }) {
  const [messages, setMessages] = useState<
    Array<LiveDanmakuItem & { _sid: string; _platform: string }>
  >([])
  const seenRef = useRef<Set<string>>(new Set())

  useEffect(() => {
    let closed = false
    let ws: WebSocket | null = null
    let reconnectTimer: number | null = null

    const connect = () => {
      if (closed) return
      ws = new WebSocket(buildWsUrl('/live/ws/live'))
      ws.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data) as {
            items?: LiveSession[]
            danmaku?: Record<string, LiveDanmakuItem[]>
          }
          const sessions = data.items || []
          const bySid = data.danmaku || {}
          const sessionMap = new Map(sessions.map((s) => [s.sid, s]))
          const nextBatch: Array<
            LiveDanmakuItem & { _sid: string; _platform: string }
          > = []
          for (const [sid, list] of Object.entries(bySid)) {
            if (opts.sid && sid !== opts.sid) continue
            const sess = sessionMap.get(sid)
            const platform = sess?.platform || ''
            for (const msg of list || []) {
              const uid = `${sid}:${msg.seq}`
              if (seenRef.current.has(uid)) continue
              seenRef.current.add(uid)
              nextBatch.push({ ...msg, _sid: sid, _platform: platform })
            }
          }
          if (nextBatch.length > 0) {
            if (seenRef.current.size > 1500) {
              seenRef.current = new Set(Array.from(seenRef.current).slice(-600))
            }
            setMessages((prev) =>
              [...prev, ...nextBatch].slice(-opts.maxLines),
            )
          }
        } catch {
          // 忽略单帧解析异常
        }
      }
      ws.onclose = () => {
        if (!closed) {
          reconnectTimer = window.setTimeout(connect, 2000)
        }
      }
    }

    connect()
    return () => {
      closed = true
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      if (ws) ws.close()
    }
  }, [opts.sid, opts.maxLines])

  const alignClass =
    opts.align === 'center'
      ? 'items-center text-center'
      : opts.align === 'right'
        ? 'items-end text-right'
        : 'items-start text-left'

  return (
    <div
      className={`flex h-screen w-screen flex-col justify-end gap-1.5 overflow-hidden p-4 ${alignClass}`}
      style={{ fontSize: `${opts.fontSize}px`, lineHeight: 1.4 }}
    >
      {messages.map((msg) => {
        const text = msg.content || ''
        const user = msg.user || ''
        const plat = PLATFORM_LABEL[msg._platform] || msg._platform
        return (
          <div
            key={`${msg._sid}-${msg.seq}`}
            className="max-w-full rounded-lg bg-black/40 px-3 py-1 text-white backdrop-blur-[2px] transition-all"
            style={TEXT_OUTLINE}
          >
            {opts.showPlatform && plat ? (
              <span className="mr-1.5 inline-block rounded bg-white/15 px-1.5 py-0.5 text-[0.65em] font-semibold text-emerald-300">
                {plat}
              </span>
            ) : null}
            {user ? (
              <span className="mr-1.5 font-semibold text-amber-300">
                {user}:
              </span>
            ) : null}
            <span className="break-words">{text}</span>
          </div>
        )
      })}
    </div>
  )
}

function SubtitleOverlay({ opts }: { opts: OverlayOptions }) {
  const [subtitle, setSubtitle] = useState<{
    text: string
    translated: string
  } | null>(null)

  useEffect(() => {
    let active = true
    const poll = async () => {
      try {
        let targetSid = opts.sid
        if (!targetSid) {
          const { data } = await liveApi.getSessions()
          const recording = (data.items || []).find(
            (s) => s.record && (s.status === 'running' || s.status === 'recording'),
          )
          targetSid = recording?.sid || data.items?.[0]?.sid || ''
        }
        if (!targetSid) {
          if (active) setSubtitle(null)
          return
        }
        const { data } = await liveApi.getSessionSubtitles(
          targetSid,
          opts.targetLang,
        )
        if (active && (data.text || data.translated)) {
          setSubtitle({
            text: data.text || '',
            translated: data.translated || '',
          })
        }
      } catch {
        // 静默重试
      }
    }
    void poll()
    const timer = window.setInterval(poll, 1800)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [opts.sid, opts.targetLang])

  const alignClass =
    opts.align === 'left'
      ? 'items-start text-left'
      : opts.align === 'right'
        ? 'items-end text-right'
        : 'items-center text-center'

  if (!subtitle || (!subtitle.text && !subtitle.translated)) {
    return null
  }

  return (
    <div
      className={`flex h-screen w-screen flex-col justify-end gap-2 overflow-hidden p-6 ${alignClass}`}
      style={{ fontSize: `${opts.fontSize}px`, lineHeight: 1.4 }}
    >
      <div
        className="max-w-[92%] rounded-xl bg-black/55 px-4 py-2 text-white backdrop-blur-sm"
        style={TEXT_OUTLINE}
      >
        {subtitle.translated ? (
          <>
            <div className="font-semibold text-white">
              {subtitle.translated}
            </div>
            {subtitle.text ? (
              <div className="mt-0.5 text-[0.72em] text-white/80">
                {subtitle.text}
              </div>
            ) : null}
          </>
        ) : (
          <div className="font-semibold text-white">{subtitle.text}</div>
        )}
      </div>
    </div>
  )
}

function LyricsOverlay({ opts }: { opts: OverlayOptions }) {
  const [state, setState] = useState<ObsLyricsOverlayState | null>(null)

  useEffect(() => {
    let closed = false
    let ws: WebSocket | null = null
    let reconnectTimer: number | null = null

    const connect = () => {
      if (closed) return
      ws = new WebSocket(buildWsUrl('/obs/ws/overlay/lyrics'))
      ws.onmessage = (ev) => {
        try {
          setState(JSON.parse(ev.data) as ObsLyricsOverlayState)
        } catch {
          // ignore
        }
      }
      ws.onclose = () => {
        if (!closed) {
          reconnectTimer = window.setTimeout(connect, 2000)
        }
      }
    }

    void obsApi
      .getLyricsOverlay()
      .then(({ data }) => {
        if (!closed) setState(data)
      })
      .catch(() => {})

    connect()
    return () => {
      closed = true
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      if (ws) ws.close()
    }
  }, [])

  const alignClass =
    opts.align === 'left'
      ? 'items-start text-left'
      : opts.align === 'right'
        ? 'items-end text-right'
        : 'items-center text-center'

  if (!state || (!state.line_text && !state.title)) {
    return null
  }

  return (
    <div
      className={`flex h-screen w-screen flex-col justify-end overflow-hidden p-5 ${alignClass}`}
      style={{ fontSize: `${opts.fontSize}px`, lineHeight: 1.45 }}
    >
      <div
        className="max-w-[92%] rounded-xl bg-black/45 px-5 py-3 text-white backdrop-blur-sm"
        style={TEXT_OUTLINE}
      >
        {state.title ? (
          <div className="mb-1 text-[0.62em] font-medium text-emerald-300/95">
            ♪ {state.title}
            {state.artist ? ` — ${state.artist}` : ''}
          </div>
        ) : null}
        {state.line_text ? (
          <div className="font-bold tracking-wide text-white">
            {state.line_text}
          </div>
        ) : null}
        {state.line_trans ? (
          <div className="mt-0.5 text-[0.76em] text-amber-200/95">
            {state.line_trans}
          </div>
        ) : null}
        {state.line_roma ? (
          <div className="mt-0.5 text-[0.68em] text-white/75">
            {state.line_roma}
          </div>
        ) : null}
        {state.next_text ? (
          <div className="mt-1.5 text-[0.7em] text-white/60">
            {state.next_text}
          </div>
        ) : null}
      </div>
    </div>
  )
}

export function ObsOverlayPage() {
  const [opts, setOpts] = useState<OverlayOptions>(() => parseOverlayHash())

  useEffect(() => {
    const onHash = () => setOpts(parseOverlayHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  useEffect(() => {
    const prevHtmlBg = document.documentElement.style.background
    const prevBodyBg = document.body.style.background
    const bg = opts.bg === 'dark' ? '#111827' : 'transparent'
    document.documentElement.style.background = bg
    document.body.style.background = bg
    return () => {
      document.documentElement.style.background = prevHtmlBg
      document.body.style.background = prevBodyBg
    }
  }, [opts.bg])

  const view = useMemo(() => {
    if (opts.kind === 'subtitle') return <SubtitleOverlay opts={opts} />
    if (opts.kind === 'lyrics') return <LyricsOverlay opts={opts} />
    return <DanmakuOverlay opts={opts} />
  }, [opts])

  return view
}
