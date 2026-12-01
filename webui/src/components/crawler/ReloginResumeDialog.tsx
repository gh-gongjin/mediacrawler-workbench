import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, ShieldAlert } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { platformAuthApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'

type Phase = 'idle' | 'scanning' | 'resuming' | 'failed'

interface ReloginResumeDialogProps {
  open: boolean
  platform: string
  runId: string | null
  /** 服务端给的停止原因（`stop_detail`），没有就用兜底文案 */
  reasonText?: string | null
  onOpenChange: (open: boolean) => void
  /** 登录保存成功后由父级提交续采（走带断点的重试），抛错就地报在框里 */
  onResume: (runId: string) => Promise<void>
}

const POLL_INTERVAL_MS = 1500

/**
 * 「登录凭证失效 → 重新扫码 → 自动续采」。
 *
 * 只在**本次停留在采集页期间**有任务因登录失效收尾时弹出（父级控制），
 * 不进页面就翻旧账。框里所有反馈都落在框内：等待扫码、正在提交续采、
 * 失败原因都在同一处就地变化，不弹顶部提示条。
 */
export function ReloginResumeDialog({
  open,
  platform,
  runId,
  reasonText,
  onOpenChange,
  onResume,
}: ReloginResumeDialogProps) {
  const { t } = useTranslation('config')
  const [phase, setPhase] = useState<Phase>('idle')
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState('')
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  // 每次打开都从干净状态开始，免得上一次的失败文案串到新一轮
  useEffect(() => {
    if (!open) return
    setPhase('idle')
    setSessionId(null)
    setErrorMsg('')
  }, [open])

  const cancelSession = useCallback((id: string | null) => {
    if (!id) return
    void platformAuthApi.cancelScanLogin(id).catch(() => {})
  }, [])

  const handleClose = (next: boolean) => {
    if (phase === 'resuming') return
    if (!next) cancelSession(sessionId)
    setSessionId(null)
    setPhase('idle')
    setErrorMsg('')
    onOpenChange(next)
  }

  const handleStartScan = async () => {
    setPhase('scanning')
    setErrorMsg('')
    try {
      const { data } = await platformAuthApi.startScanLogin(platform)
      if (!mountedRef.current) return
      setSessionId(data.session_id)
    } catch (error) {
      if (!mountedRef.current) return
      setPhase('failed')
      setErrorMsg(getApiErrorMessage(error))
    }
  }

  // 扫码结果靠轮询会话状态回显：登录保存成功即提交续采
  useEffect(() => {
    if (!open || phase !== 'scanning' || !sessionId) return
    let stopped = false
    const timer = window.setInterval(async () => {
      try {
        const { data: next } = await platformAuthApi.scanLoginStatus(sessionId)
        if (stopped || !mountedRef.current) return
        if (next.status === 'saved') {
          window.clearInterval(timer)
          setSessionId(null)
          setPhase('resuming')
          try {
            if (runId) await onResume(runId)
            if (!mountedRef.current) return
            setPhase('idle')
            onOpenChange(false)
          } catch (error) {
            if (!mountedRef.current) return
            setPhase('failed')
            setErrorMsg(getApiErrorMessage(error))
          }
        } else if (next.status === 'failed' || next.status === 'cancelled') {
          window.clearInterval(timer)
          setSessionId(null)
          setPhase('failed')
          setErrorMsg(next.message || t('relogin.scanFailed'))
        }
      } catch {
        // 单次轮询失败不打断等待：浏览器窗口还开着，下一次再来
      }
    }, POLL_INTERVAL_MS)
    return () => {
      stopped = true
      window.clearInterval(timer)
    }
  }, [open, phase, sessionId, runId, onResume, onOpenChange, t])

  const busy = phase === 'scanning' || phase === 'resuming'
  const statusLine =
    phase === 'scanning'
      ? t('relogin.waiting')
      : phase === 'resuming'
        ? t('relogin.resuming')
        : ''

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="w-[452px] max-w-[calc(100vw-32px)]">
        <DialogHeader className="flex-row items-start gap-3 space-y-0">
          <span className="mt-0.5 flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg border border-warn/30 bg-warn-soft text-warn">
            <ShieldAlert className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <DialogTitle className="text-[15px]">{t('relogin.title')}</DialogTitle>
            <DialogDescription className="mt-1 text-[12.5px] leading-[1.7]">
              {t('relogin.fallbackReason')}
            </DialogDescription>
          </div>
        </DialogHeader>

        <div
          className={cn(
            'mt-3 rounded-lg border px-3 py-2 text-[12px] leading-[1.6]',
            phase === 'failed'
              ? 'border-bad/30 bg-bad-soft text-bad'
              : busy
                ? 'border-info/30 bg-info-soft text-info'
                : 'border-line bg-app-surface-2 text-ink-muted',
          )}
        >
          {phase === 'failed' ? (
            errorMsg
          ) : busy ? (
            <span className="flex items-center gap-2">
              <Loader2 className="h-3.5 w-3.5 flex-shrink-0 animate-spin" />
              <span className="min-w-0">{statusLine}</span>
            </span>
          ) : (
            <span className="line-clamp-3">
              {reasonText ? t('relogin.reason', { reason: reasonText }) : t('relogin.reasonUnknown')}
            </span>
          )}
        </div>

        <p className="mt-2 text-[11.5px] leading-[1.6] text-ink-faint">{t('relogin.hint')}</p>

        <DialogFooter className="mt-1">
          <Button
            variant="outline"
            size="sm"
            disabled={phase === 'resuming'}
            onClick={() => handleClose(false)}
          >
            {t('relogin.cancel')}
          </Button>
          <Button
            size="sm"
            disabled={busy || !runId}
            onClick={() => void handleStartScan()}
          >
            {busy ? t('relogin.working') : t('relogin.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
