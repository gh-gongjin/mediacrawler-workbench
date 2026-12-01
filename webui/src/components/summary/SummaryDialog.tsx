import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { isAxiosError } from 'axios'
import {
  AlertCircle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Copy,
  Loader2,
  RotateCcw,
  Sparkles,
  X,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { summaryApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { SummaryResult, SummaryTask } from '@/types/summary'

interface SummaryDialogProps {
  /** 数据目录内的视频相对路径，摘要结果写在视频旁 */
  path: string
  title: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onGenerated?: () => void
  poster?: string
}

interface SummaryFailure {
  message: string
  detail: string
}

const STAGES = ['locating', 'extracting', 'transcribing', 'summarizing', 'writing'] as const

const PLAYER_MIN_HEIGHT = 160
const PLAYER_MAX_HEIGHT = 720

// 16:9 视频铺满弹窗宽度时约 420px，会把总结区挤到只剩半屏；
// 默认给正文留出主位，用户仍可拖分割条放大播放器
function defaultPlayerHeight(): number {
  return Math.max(200, Math.min(320, Math.round(window.innerHeight * 0.34)))
}

function clampPlayerHeight(value: number): number {
  return Math.max(
    PLAYER_MIN_HEIGHT,
    Math.min(PLAYER_MAX_HEIGHT, Math.round(window.innerHeight * 0.7), value),
  )
}

function mediaPreviewUrl(localPath: string): string | null {
  if (!localPath) return null
  const relative = localPath.replace(/^data\//, '')
  if (!relative.includes('/media/') && !relative.startsWith('downloads/')) return null
  return `/api/data/media/${relative.split('/').map(encodeURIComponent).join('/')}`
}

function formatTime(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
  }
  return `${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function failureOf(error: unknown): SummaryFailure {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (detail && typeof detail === 'object') {
      const payload = detail as { message?: unknown; detail?: unknown }
      return {
        message:
          typeof payload.message === 'string' && payload.message.trim()
            ? payload.message
            : getApiErrorMessage(error),
        detail: typeof payload.detail === 'string' ? payload.detail : '',
      }
    }
  }
  return { message: getApiErrorMessage(error), detail: '' }
}

function resultText(result: SummaryResult): string {
  const lines: string[] = [result.overview, '']
  for (const point of result.points) {
    lines.push(`${formatTime(point.start)} ${point.title}`)
    if (point.detail) lines.push(point.detail)
  }
  if (result.keywords.length > 0) {
    lines.push('', `关键词：${result.keywords.join('、')}`)
  }
  if (result.quote) {
    lines.push('', `金句：${result.quote.text}`)
  }
  return lines.join('\n').trim()
}

function StatusChip({ state }: { state: 'done' | 'running' | 'failed' | 'none' }) {
  const { t } = useTranslation('ai')
  if (state === 'done') {
    return (
      <span className="inline-flex h-6 items-center gap-1 rounded-full border border-good/30 bg-good-soft px-2.5 text-[11px] text-good">
        <CheckCircle2 className="h-3 w-3" />
        {t('summary.statusDone')}
      </span>
    )
  }
  if (state === 'running') {
    return (
      <span className="inline-flex h-6 items-center gap-1 rounded-full border border-info/30 bg-info-soft px-2.5 text-[11px] text-info">
        <Loader2 className="h-3 w-3 animate-spin" />
        {t('summary.statusRunning')}
      </span>
    )
  }
  if (state === 'failed') {
    return (
      <span className="inline-flex h-6 items-center gap-1 rounded-full border border-bad/30 bg-bad-soft px-2.5 text-[11px] text-bad">
        <XCircle className="h-3 w-3" />
        {t('summary.statusFailed')}
      </span>
    )
  }
  return null
}

interface SummaryPanelProps {
  path: string
  title: string
  /** 面板是否激活：嵌在详情弹窗里时由宿主在显示时传 true */
  open: boolean
  onClose: () => void
  onGenerated?: () => void
  poster?: string
  /** 嵌在详情弹窗内时不再叠第二层遮罩，顶部改为「返回 + 关闭」 */
  embedded?: boolean
}

/** 摘要内容本体：独立弹窗和详情弹窗内嵌共用同一套渲染。 */
export function SummaryPanel({
  path,
  title,
  open,
  onClose,
  onGenerated,
  poster,
  embedded = false,
}: SummaryPanelProps) {
  const { t } = useTranslation('ai')
  const queryClient = useQueryClient()
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const [tab, setTab] = useState<'summary' | 'transcript'>('summary')
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null)
  const [failure, setFailure] = useState<SummaryFailure | null>(null)
  const [playerHeight, setPlayerHeight] = useState(defaultPlayerHeight)
  const playerDrag = useRef<{ startY: number; startHeight: number } | null>(null)

  const preview = mediaPreviewUrl(path)

  useEffect(() => {
    setActiveTaskId(null)
    setFailure(null)
    setTab('summary')
  }, [path])

  const lookupQuery = useQuery({
    queryKey: ['summaryLookup', [path]],
    queryFn: async () => (await summaryApi.lookup([path])).data.items,
    enabled: open && Boolean(path),
    staleTime: 0,
    retry: false,
    refetchInterval: (query) =>
      query.state.data?.[path]?.state === 'running' ? 1500 : false,
  })
  const item = lookupQuery.data?.[path]

  const runningTaskId =
    activeTaskId ?? (item?.state === 'running' ? item.task_id ?? null : null)

  const taskQuery = useQuery({
    queryKey: ['summaryTask', runningTaskId],
    queryFn: async () => (await summaryApi.task(runningTaskId as string)).data,
    enabled: open && Boolean(runningTaskId),
    staleTime: 0,
    retry: false,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'queued' || status === 'processing' ? 1200 : false
    },
  })
  const task = taskQuery.data

  useEffect(() => {
    if (!task) return
    if (task.status === 'completed') {
      setActiveTaskId(null)
      void queryClient.invalidateQueries({ queryKey: ['summaryLookup'] })
      void queryClient.invalidateQueries({ queryKey: ['summaryResult', path] })
    } else if (task.status === 'failed' || task.status === 'canceled') {
      void queryClient.invalidateQueries({ queryKey: ['summaryLookup'] })
      setActiveTaskId(null)
    }
  }, [task, queryClient, path])

  const resultQuery = useQuery({
    queryKey: ['summaryResult', path],
    queryFn: async () => (await summaryApi.result(path)).data,
    enabled: open && item?.state === 'done',
    staleTime: 30_000,
    retry: false,
  })

  const generate = useMutation({
    mutationFn: async (force: boolean) => (await summaryApi.generate(path, force, title)).data,
    onSuccess: (created: SummaryTask) => {
      setFailure(null)
      if (created.status === 'completed') {
        setActiveTaskId(null)
      } else {
        setActiveTaskId(created.id)
      }
      void queryClient.invalidateQueries({ queryKey: ['summaryLookup'] })
      void queryClient.invalidateQueries({ queryKey: ['summaryTasks'] })
      onGenerated?.()
    },
    onError: (error) => setFailure(failureOf(error)),
  })

  const cancel = useMutation({
    mutationFn: async (taskId: string) => (await summaryApi.cancel(taskId)).data,
    onSuccess: () => {
      setActiveTaskId(null)
      void queryClient.invalidateQueries({ queryKey: ['summaryLookup'] })
      void queryClient.invalidateQueries({ queryKey: ['summaryTasks'] })
      toast.message(t('summary.canceled'))
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  const running =
    Boolean(activeTaskId) ||
    item?.state === 'running' ||
    generate.isPending ||
    task?.status === 'queued' ||
    task?.status === 'processing'

  const progress = task?.progress ?? item?.progress ?? (generate.isPending ? 2 : 0)
  const stage = task?.stage ?? ''
  const state: 'done' | 'running' | 'failed' | 'none' | 'loading' = lookupQuery.isLoading
    ? 'loading'
    : running
      ? 'running'
      : item?.state === 'done'
        ? 'done'
        : item?.state === 'failed' || failure || generate.isError
          ? 'failed'
          : 'none'

  const failedMessage =
    task?.status === 'failed' || task?.status === 'canceled'
      ? task.error || failure?.message || t('summary.errorFallback')
      : failure?.message || item?.error || t('summary.errorFallback')
  const errorText = task?.error || item?.error || ''
  const failedDetail =
    failure?.detail ||
    task?.detail ||
    item?.detail ||
    (errorText.includes('语音识别模型') ? 'whisper' : errorText.includes('模型') ? 'models' : '')

  const [elapsed, setElapsed] = useState(0)
  const runStartRef = useRef<number | null>(null)
  useEffect(() => {
    if (state !== 'running') {
      runStartRef.current = null
      setElapsed(0)
      return
    }
    if (runStartRef.current == null) runStartRef.current = Date.now()
    const tick = () => {
      const base = task?.created_at ? Date.parse(task.created_at) : runStartRef.current
      setElapsed(Math.max(0, Math.floor((Date.now() - (base ?? Date.now())) / 1000)))
    }
    tick()
    const id = setInterval(tick, 1000)
    return () => clearInterval(id)
  }, [state, task?.created_at])

  const seek = (seconds: number) => {
    const player = videoRef.current
    if (!player) return
    player.currentTime = Math.max(0, seconds)
    void player.play().catch(() => undefined)
  }

  const copySummary = async () => {
    const result = resultQuery.data
    if (!result) return
    try {
      await navigator.clipboard.writeText(resultText(result))
      toast.success(t('summary.copied'))
    } catch {
      toast.error(t('summary.copyFailed'))
    }
  }

  const goModels = () => {
    onClose()
    window.location.hash = '#/models'
  }

  const headerActions = useMemo(() => {
    if (state === 'running') {
      const taskId = activeTaskId || item?.task_id
      return (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!taskId || cancel.isPending}
          onClick={() => taskId && cancel.mutate(taskId)}
        >
          {cancel.isPending && <Loader2 className="animate-spin" />}
          {t('summary.cancel')}
        </Button>
      )
    }
    if (state === 'done') {
      return (
        <>
          <Button type="button" variant="outline" size="sm" onClick={() => void copySummary()}>
            <Copy className="h-3.5 w-3.5" />
            {t('summary.copy')}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={generate.isPending}
            onClick={() => generate.mutate(true)}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {t('summary.regenerate')}
          </Button>
        </>
      )
    }
    return null
  }, [state, activeTaskId, item?.task_id, cancel.isPending, generate.isPending, t, copySummary])

  const result = resultQuery.data
  const showFailure = state === 'failed'
  const stageKey = (STAGES as readonly string[]).includes(stage)
    ? `summary.stage${stage.charAt(0).toUpperCase()}${stage.slice(1)}`
    : ''

  const meta = (
    <>
      <StatusChip state={state === 'loading' ? 'none' : state} />
      {item?.state === 'done' && item.created_at && (
        <span>{t('summary.generatedAt', { time: item.created_at.replace('T', ' ') })}</span>
      )}
      {result?.transcript_source === 'subtitle' && (
        <span>{t('summary.transcriptSourceSubtitle')}</span>
      )}
    </>
  )

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <DialogHeader
        className={cn(
          'flex flex-row items-start gap-3 border-b border-line px-5 py-4',
          embedded ? 'pr-5' : 'pr-12',
        )}
      >
        <div className="flex min-w-0 flex-1 items-start gap-2">
          {embedded && (
            <button
              type="button"
              onClick={onClose}
              title={t('summary.back')}
              aria-label={t('summary.back')}
              className="mt-0.5 flex h-7 w-7 flex-none items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <ArrowLeft className="h-4 w-4" />
            </button>
          )}
          <div className="min-w-0 flex-1">
            {embedded ? (
              <h2 className="flex items-center gap-2 text-[15px] font-semibold leading-6 tracking-tight text-ink">
                <Sparkles className="h-4 w-4 flex-none text-info" />
                <span className="truncate">{title || t('summary.title')}</span>
              </h2>
            ) : (
              <DialogTitle className="flex items-center gap-2 text-[15px]">
                <Sparkles className="h-4 w-4 flex-none text-info" />
                <span className="truncate">{title || t('summary.title')}</span>
              </DialogTitle>
            )}
            {embedded ? (
              <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
                {meta}
              </p>
            ) : (
              <DialogDescription className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
                {meta}
              </DialogDescription>
            )}
          </div>
        </div>
        <div className="flex flex-none items-center gap-1.5">
          {headerActions}
          {embedded && (
            <button
              type="button"
              onClick={onClose}
              title={t('summary.close')}
              aria-label={t('summary.close')}
              className="flex h-7 w-7 items-center justify-center rounded-md text-ink-muted opacity-80 transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </DialogHeader>

        {preview && (
          <>
            <div className="shrink-0 bg-black" style={{ height: playerHeight }}>
              <video
                ref={videoRef}
                key={path}
                src={preview}
                poster={poster}
                controls
                playsInline
                preload="metadata"
                className="mx-auto h-full w-full bg-black object-contain"
              />
            </div>
            <div
              role="separator"
              aria-orientation="horizontal"
              aria-label={t('summary.resizePlayer')}
              title={t('summary.resizePlayer')}
              className="group flex h-2.5 shrink-0 cursor-row-resize touch-none items-center justify-center border-b border-line bg-app-surface-2 transition-colors hover:bg-app-surface-3"
              onPointerDown={(event) => {
                event.preventDefault()
                event.currentTarget.setPointerCapture(event.pointerId)
                playerDrag.current = { startY: event.clientY, startHeight: playerHeight }
              }}
              onPointerMove={(event) => {
                const drag = playerDrag.current
                if (!drag) return
                setPlayerHeight(clampPlayerHeight(drag.startHeight + event.clientY - drag.startY))
              }}
              onPointerUp={(event) => {
                playerDrag.current = null
                if (event.currentTarget.hasPointerCapture(event.pointerId)) {
                  event.currentTarget.releasePointerCapture(event.pointerId)
                }
              }}
              onPointerCancel={() => {
                playerDrag.current = null
              }}
              onDoubleClick={() => setPlayerHeight(defaultPlayerHeight())}
            >
              <span className="h-1 w-10 rounded-full bg-ink-faint/50 transition-colors group-hover:bg-info" />
            </div>
          </>
        )}

        {state === 'loading' && (
          <div className="flex min-h-[240px] items-center justify-center gap-2 text-[12.5px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('summary.loadingTitle')}
          </div>
        )}

        {state === 'none' && (
          <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
            <span className="flex h-11 w-11 items-center justify-center rounded-full bg-info-soft text-info">
              <Sparkles className="h-5 w-5" />
            </span>
            <h3 className="mt-3 text-[14px] font-semibold text-ink">{t('summary.emptyTitle')}</h3>
            <p className="mt-1 max-w-md text-[12px] leading-[1.7] text-ink-muted">
              {t('summary.emptyDesc')}
            </p>
            <Button
              type="button"
              className="mt-4"
              disabled={generate.isPending}
              onClick={() => generate.mutate(false)}
            >
              {generate.isPending ? (
                <Loader2 className="animate-spin" />
              ) : (
                <Sparkles className="h-4 w-4" />
              )}
              {t('summary.generate')}
            </Button>
            <p className="mt-2 text-[10.5px] text-ink-faint">{t('summary.emptyNote')}</p>
          </div>
        )}

        {state === 'running' && (
          <div className="px-6 py-6">
            <div className="flex items-center justify-between gap-3">
              <div className="inline-flex items-center gap-2 text-[13px] font-medium text-ink">
                <Loader2 className="h-4 w-4 animate-spin text-info" />
                {t('summary.loadingTitle')}
              </div>
              <span className="num font-mono text-[12px] tabular-nums text-ink-secondary">
                {t('summary.elapsed', { time: formatTime(elapsed) })} · {Math.max(0, Math.min(100, progress))}%
              </span>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
              <div
                className="h-full rounded-full bg-info transition-[width] duration-500"
                style={{ width: `${Math.max(2, Math.min(100, progress))}%` }}
              />
            </div>
            <div className="mt-1.5 flex items-center justify-between text-[10.5px] text-ink-faint">
              <span>{stageKey ? t(stageKey) : t('summary.stageLocating')}</span>
              <span>{item?.state === 'done' ? '' : t('summary.emptyNote')}</span>
            </div>

            <ol className="mt-5 space-y-2">
              {[
                { key: 'input', done: progress >= 12, active: progress < 12 },
                {
                  key: 'transcribe',
                  done: progress >= 72,
                  active: progress >= 12 && progress < 72,
                },
                {
                  key: 'summarize',
                  done: progress >= 95,
                  active: progress >= 72 && progress < 95,
                },
              ].map((step) => (
                <li key={step.key} className="flex items-center gap-2 text-[12px]">
                  <span
                    className={cn(
                      'flex h-5 w-5 items-center justify-center rounded-full border',
                      step.done
                        ? 'border-good/40 bg-good-soft text-good'
                        : step.active
                          ? 'border-info/40 bg-info-soft text-info'
                          : 'border-line bg-app-surface-3 text-ink-faint',
                    )}
                  >
                    {step.done ? (
                      <Check className="h-3 w-3" />
                    ) : step.active ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : null}
                  </span>
                  <span className={step.done || step.active ? 'text-ink' : 'text-ink-faint'}>
                    {t(`summary.step${step.key.charAt(0).toUpperCase()}${step.key.slice(1)}`)}
                  </span>
                </li>
              ))}
            </ol>
            <p className="mt-4 rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[11px] leading-5 text-ink-muted">
              {t('summary.emptyDesc')}
            </p>
          </div>
        )}

        {showFailure && (
          <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
            <span className="flex h-11 w-11 items-center justify-center rounded-full bg-bad-soft text-bad">
              <AlertCircle className="h-5 w-5" />
            </span>
            <h3 className="mt-3 text-[14px] font-semibold text-ink">{t('summary.failedTitle')}</h3>
            <p className="mt-1 max-w-md text-[12px] leading-[1.7] text-ink-muted">
              {failedDetail === 'models' ? t('summary.modelsMissing') : failedMessage}
            </p>
            {failedDetail === 'whisper' && (
              <p className="mt-2 max-w-md text-[11.5px] leading-[1.7] text-warn">
                {t('summary.whisperMissing')}
              </p>
            )}
            <div className="mt-4 flex items-center gap-2">
              {failedDetail === 'models' ? (
                <Button type="button" onClick={goModels}>
                  {t('summary.goModels')}
                </Button>
              ) : (
                <Button
                  type="button"
                  disabled={generate.isPending}
                  onClick={() => {
                    setFailure(null)
                    generate.mutate(true)
                  }}
                >
                  {generate.isPending ? (
                    <Loader2 className="animate-spin" />
                  ) : (
                    <RotateCcw className="h-4 w-4" />
                  )}
                  {t('summary.retry')}
                </Button>
              )}
              <Button type="button" variant="outline" onClick={onClose}>
                {t('summary.close')}
              </Button>
            </div>
          </div>
        )}

        {state === 'done' && (
          <>
            <div className="flex shrink-0 items-center gap-1 border-b border-line px-5">
              <button
                type="button"
                onClick={() => setTab('summary')}
                className={cn(
                  'relative inline-flex h-9 items-center gap-1.5 px-2 text-[12.5px] transition-colors',
                  tab === 'summary'
                    ? 'font-semibold text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t('summary.tabSummary')}
                {tab === 'summary' && (
                  <span className="absolute bottom-0 left-1 right-1 h-[2px] rounded-full bg-ink" />
                )}
              </button>
              <button
                type="button"
                onClick={() => setTab('transcript')}
                className={cn(
                  'relative inline-flex h-9 items-center gap-1.5 px-2 text-[12.5px] transition-colors',
                  tab === 'transcript'
                    ? 'font-semibold text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t('summary.tabTranscript')}
                <span className="num rounded bg-app-surface-3 px-1 font-mono text-[10px] text-ink-muted">
                  {t('summary.transcriptCount', { count: result?.transcript.length ?? 0 })}
                </span>
                {tab === 'transcript' && (
                  <span className="absolute bottom-0 left-1 right-1 h-[2px] rounded-full bg-ink" />
                )}
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              {resultQuery.isLoading && (
                <div className="flex min-h-[180px] items-center justify-center gap-2 text-[12px] text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {t('summary.loadingTitle')}
                </div>
              )}
              {resultQuery.isError && (
                <div className="flex min-h-[180px] flex-col items-center justify-center gap-2 text-center">
                  <p className="text-[12px] text-bad">{getApiErrorMessage(resultQuery.error)}</p>
                  <Button variant="outline" size="sm" onClick={() => void resultQuery.refetch()}>
                    {t('summary.retry')}
                  </Button>
                </div>
              )}
              {result && tab === 'summary' && (
                <div className="space-y-5">
                  {(result.partial_chunks ?? 0) > 0 && (
                    <p className="rounded-md border border-line bg-app-surface-2 px-3 py-2 text-[11.5px] leading-5 text-ink-muted">
                      {t('summary.partialChunks', { count: result.partial_chunks })}
                    </p>
                  )}
                  <section>
                    <h4 className="text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                      {t('summary.overview')}
                    </h4>
                    <p className="mt-1.5 text-[13px] leading-[1.8] text-ink">{result.overview}</p>
                  </section>

                  <section>
                    <div className="flex items-baseline justify-between gap-2">
                      <h4 className="text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                        {t('summary.outline')}
                      </h4>
                      <span className="text-[10.5px] text-ink-faint">{t('summary.jumpHint')}</span>
                    </div>
                    <div className="mt-2 divide-y divide-line rounded-lg border border-line">
                      {result.points.map((point, index) => (
                        <button
                          key={`${point.start}-${index}`}
                          type="button"
                          onClick={() => seek(point.start)}
                          className="flex w-full items-start gap-2.5 px-3 py-2.5 text-left transition-colors first:rounded-t-lg last:rounded-b-lg hover:bg-app-surface-2"
                        >
                          <span className="num mt-0.5 flex-none rounded border border-line bg-app-surface-2 px-1.5 py-0.5 font-mono text-[10.5px] tabular-nums text-info">
                            {formatTime(point.start)}
                          </span>
                          <span className="min-w-0">
                            <span className="block text-[12.5px] font-medium leading-5 text-ink">
                              {point.title}
                            </span>
                            {point.detail && (
                              <span className="mt-0.5 block text-[11.5px] leading-5 text-ink-muted">
                                {point.detail}
                              </span>
                            )}
                          </span>
                        </button>
                      ))}
                    </div>
                  </section>

                  {result.keywords.length > 0 && (
                    <section>
                      <h4 className="text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                        {t('summary.keywords')}
                      </h4>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {result.keywords.map((word) => (
                          <span
                            key={word}
                            className="inline-flex h-6 items-center rounded-full border border-line bg-app-surface-2 px-2.5 text-[11px] text-ink-secondary"
                          >
                            {word}
                          </span>
                        ))}
                      </div>
                    </section>
                  )}

                  {result.quote && (
                    <section>
                      <h4 className="text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                        {t('summary.quote')}
                      </h4>
                      <blockquote className="mt-1.5 rounded-lg border-l-2 border-info/50 bg-info-soft/40 px-3.5 py-2.5">
                        <p className="text-[13px] leading-[1.8] text-ink">“{result.quote.text}”</p>
                        <button
                          type="button"
                          onClick={() => seek(result.quote?.start ?? 0)}
                          className="mt-1 inline-flex items-center gap-1 text-[10.5px] text-ink-muted hover:text-info"
                        >
                          {formatTime(result.quote.start)} · {t('summary.fromVideo')}
                        </button>
                      </blockquote>
                    </section>
                  )}

                  <p className="border-t border-line pt-3 text-[10.5px] leading-5 text-ink-faint">
                    {t('summary.ground')}
                  </p>
                </div>
              )}

              {result && tab === 'transcript' && (
                <div>
                  <div className="flex items-baseline justify-between gap-2">
                    <h4 className="text-[11px] font-medium uppercase tracking-[0.04em] text-ink-muted">
                      {t('summary.transcript')}
                    </h4>
                    <span className="text-[10.5px] text-ink-faint">
                      {t('summary.transcriptHint')}
                    </span>
                  </div>
                  {result.transcript.length === 0 ? (
                    <p className="mt-3 text-[12px] text-ink-muted">{t('summary.noTranscript')}</p>
                  ) : (
                    <div className="mt-2 divide-y divide-line rounded-lg border border-line">
                      {result.transcript.map((cue, index) => (
                        <button
                          key={`${cue.start}-${index}`}
                          type="button"
                          onClick={() => seek(cue.start)}
                          className="flex w-full items-start gap-2.5 px-3 py-2 text-left transition-colors first:rounded-t-lg last:rounded-b-lg hover:bg-app-surface-2"
                        >
                          <span className="num mt-0.5 flex-none font-mono text-[10.5px] tabular-nums text-ink-faint">
                            {formatTime(cue.start)}
                          </span>
                          <span className="min-w-0 text-[12px] leading-5 text-ink-secondary">
                            {cue.text}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                  <p className="mt-3 text-[10.5px] leading-5 text-ink-faint">
                    {t('summary.ground')}
                  </p>
                </div>
              )}
            </div>
          </>
        )}
    </div>
  )
}

/** 独立入口用的摘要弹窗；详情弹窗内改用 SummaryPanel 就地切换，避免叠两层框。 */
export function SummaryDialog({
  path,
  title,
  open,
  onOpenChange,
  onGenerated,
  poster,
}: SummaryDialogProps) {
  return (
    // 弹窗内容 portal 到 body，但 React 事件仍沿组件树冒泡；卡片/列表行整块可点，
    // 不在这里截住的话，点摘要里的任何控件（含拖动手柄收尾的 click）都会顺带打开详情弹窗。
    <span className="contents" onClick={(event) => event.stopPropagation()}>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="flex max-h-[90vh] w-full max-w-[min(960px,92vw)] flex-col gap-0 overflow-hidden p-0">
          <SummaryPanel
            path={path}
            title={title}
            poster={poster}
            open={open}
            onClose={() => onOpenChange(false)}
            onGenerated={onGenerated}
          />
        </DialogContent>
      </Dialog>
    </span>
  )
}
