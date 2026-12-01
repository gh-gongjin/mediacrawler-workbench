import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, RefreshCw } from 'lucide-react'
import { BrandMark } from './BrandMark'
import { API_BASE } from '@/lib/api'

type GatePhase = 'loading' | 'ready' | 'down' | 'failed'

const POLL_INTERVAL_MS = 400
const DOWN_AFTER_MS = 15_000

/**
 * 本地引擎两阶段启动：端口先监听、业务依赖在后台导入。
 * 依赖没就绪前挂住工作台，只显示「依赖载入中」，避免半成品接口报错铺满页面。
 */
export function EngineGate({ children }: { children: React.ReactNode }) {
  const { t } = useTranslation()
  const [phase, setPhase] = useState<GatePhase>('loading')
  const [detail, setDetail] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    let timer: number | undefined
    const startedAt = Date.now()

    const poll = async () => {
      try {
        const response = await fetch(`${API_BASE}/boot-status`, { cache: 'no-store' })
        if (cancelled) return
        // 老版本后端没有这个接口：直接放行，别把能用的页面锁死
        if (response.status === 404) {
          setPhase('ready')
          return
        }
        const payload = (await response.json().catch(() => null)) as
          | { ready?: boolean; stage?: string; error?: string }
          | null
        if (response.ok && payload?.ready) {
          setPhase('ready')
          return
        }
        if (payload?.stage === 'failed') {
          setPhase('failed')
          setDetail(payload.error || '')
          return
        }
        setPhase('loading')
      } catch {
        if (cancelled) return
        if (Date.now() - startedAt > DOWN_AFTER_MS) {
          setPhase('down')
          return
        }
      }
      timer = window.setTimeout(poll, POLL_INTERVAL_MS)
    }

    void poll()
    return () => {
      cancelled = true
      if (timer) window.clearTimeout(timer)
    }
  }, [attempt])

  if (phase === 'ready') return <>{children}</>

  const blocked = phase === 'down' || phase === 'failed'
  return (
    <div className="flex h-screen flex-col items-center justify-center gap-4 bg-app-bg">
      <BrandMark />
      {blocked ? (
        <>
          <div className="text-[12px] text-ink">
            {phase === 'down' ? t('boot.engineDown') : t('boot.engineFailed')}
          </div>
          <div className="max-w-[520px] break-all px-6 text-center text-[11.5px] text-ink-muted">
            {detail || t('boot.engineDownHint')}
          </div>
          <button
            type="button"
            className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[12px] text-ink hover:bg-app-surface-2"
            onClick={() => {
              setPhase('loading')
              setDetail('')
              setAttempt((value) => value + 1)
            }}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {t('boot.retry')}
          </button>
        </>
      ) : (
        <div className="inline-flex items-center gap-2 text-[12px] text-ink-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          {t('boot.loadingEngine')}
        </div>
      )}
    </div>
  )
}
