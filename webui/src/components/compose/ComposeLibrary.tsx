import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  AlertTriangle,
  Clapperboard,
  Copy,
  FolderOpen,
  Loader2,
  Play,
  RotateCcw,
  Search,
  Send,
  Trash2,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { videoComposeApi } from '@/lib/api'
import { handoffToPublish } from '@/lib/publishHandoff'
import { cn } from '@/lib/utils'
import type { VideoComposeTask } from '@/types/videoCompose'
import { formatClipSpec, formatDuration } from './utils'

type StatusFilter = 'all' | 'ok' | 'bad'

interface ComposeLibraryProps {
  tasks: VideoComposeTask[]
  loading: boolean
  failed: boolean
  highlightId: string | null
  onRetryLoad: () => void
  onRetryTask: (task: VideoComposeTask) => void
  onCancelTask: (task: VideoComposeTask) => void
  onDeleteTask: (task: VideoComposeTask) => Promise<void>
  onRevealTask: (task: VideoComposeTask) => void
  onGoStudio: () => void
  onGoPublish?: () => void
}

function taskTime(task: VideoComposeTask): string {
  return (task.finished_at || task.created_at || '').replace('T', ' ').slice(0, 16)
}

function taskName(task: VideoComposeTask): string {
  return task.output_name || task.filename || task.title || task.id
}

function taskSpec(task: VideoComposeTask): string {
  return formatClipSpec({ width: task.width, height: task.height, fps: task.fps })
}

function isFailure(task: VideoComposeTask): boolean {
  return task.status === 'failed' || task.status === 'canceled'
}

async function copyText(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    return true
  } catch {
    const textarea = document.createElement('textarea')
    textarea.value = value
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(textarea)
    return ok
  }
}

export function ComposeLibrary({
  tasks,
  loading,
  failed,
  highlightId,
  onRetryLoad,
  onRetryTask,
  onCancelTask,
  onDeleteTask,
  onRevealTask,
  onGoStudio,
  onGoPublish,
}: ComposeLibraryProps) {
  const { t } = useTranslation('compose')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  const [deleting, setDeleting] = useState<VideoComposeTask | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [playing, setPlaying] = useState<VideoComposeTask | null>(null)
  const cardRefs = useRef<Record<string, HTMLElement | null>>({})

  const counts = useMemo(
    () => ({
      all: tasks.length,
      ok: tasks.filter((task) => task.status === 'completed').length,
      bad: tasks.filter(isFailure).length,
    }),
    [tasks],
  )

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    return tasks.filter((task) => {
      if (status === 'ok' && task.status !== 'completed') return false
      if (status === 'bad' && !isFailure(task)) return false
      if (!keyword) return true
      return taskName(task).toLowerCase().includes(keyword)
    })
  }, [tasks, query, status])

  const latestCompleted = useMemo(
    () => tasks.find((task) => task.status === 'completed')?.id ?? '',
    [tasks],
  )

  useEffect(() => {
    if (!highlightId) return
    const element = cardRefs.current[highlightId]
    if (element) element.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [highlightId, filtered])

  const confirmDelete = async () => {
    if (!deleting) return
    setDeleteBusy(true)
    try {
      await onDeleteTask(deleting)
      toast.success(t('library.deleted'))
      setDeleting(null)
    } catch {
      // 失败提示由页面统一弹出，这里只保留弹窗让用户重试
    } finally {
      setDeleteBusy(false)
    }
  }

  const copyPath = async (task: VideoComposeTask) => {
    const ok = await copyText(task.output_path || task.output_dir)
    if (ok) toast.success(t('library.copied'))
  }

  const renderActions = (task: VideoComposeTask) => {
    if (task.status === 'queued' || task.status === 'processing') {
      return (
        <button
          type="button"
          onClick={() => onCancelTask(task)}
          className="text-[11px] text-ink-muted transition-colors hover:text-bad"
        >
          {t('task.cancel')}
        </button>
      )
    }
    return (
      <span className="flex items-center gap-0.5">
        {task.status === 'completed' && (
          <button
            type="button"
            title={t('library.reveal')}
            onClick={() => onRevealTask(task)}
            className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-app-surface-2 hover:text-ink"
          >
            <FolderOpen className="h-3.5 w-3.5" />
          </button>
        )}
        <button
          type="button"
          title={t('library.retry')}
          onClick={() => onRetryTask(task)}
          className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-app-surface-2 hover:text-ink"
        >
          <RotateCcw className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          title={t('library.delete')}
          onClick={() => setDeleting(task)}
          className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-bad-soft hover:text-bad"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </span>
    )
  }

  const card = (task: VideoComposeTask) => {
    const highlighted = highlightId === task.id
    const completed = task.status === 'completed'
    const failure = isFailure(task)
    const running = task.status === 'queued' || task.status === 'processing'

    return (
      <article
        key={task.id}
        ref={(element) => {
          cardRefs.current[task.id] = element
        }}
        className={cn(
          'flex flex-col overflow-hidden rounded-xl border bg-app-surface transition-shadow',
          highlighted ? 'border-info shadow-[0_0_0_2px] shadow-info/30' : 'border-line',
        )}
      >
        <div className="relative aspect-video bg-app-surface-3">
          {completed ? (
            <>
              <img
                src={videoComposeApi.thumbUrl(task.id)}
                alt=""
                loading="lazy"
                className="h-full w-full object-cover"
                onError={(event) => {
                  event.currentTarget.style.visibility = 'hidden'
                }}
              />
              {task.id === latestCompleted && (
                <span className="absolute left-2 top-2 rounded bg-ink/80 px-1.5 py-0.5 text-[10px] font-medium text-app-surface">
                  {t('library.latest')}
                </span>
              )}
              <span className="absolute bottom-2 right-2 rounded bg-black/55 px-1.5 py-0.5 font-mono text-[10px] text-white">
                {formatDuration(task.duration)}
              </span>
              <button
                type="button"
                title={t('library.play')}
                onClick={() => setPlaying(task)}
                className="absolute inset-0 flex items-center justify-center bg-black/25 text-white opacity-0 transition-opacity hover:opacity-100 focus:outline-none focus-visible:opacity-100"
              >
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-black/55">
                  <Play className="ml-0.5 h-5 w-5" />
                </span>
              </button>
            </>
          ) : failure ? (
            <div className="flex h-full flex-col items-center justify-center gap-1.5 text-bad">
              <AlertTriangle className="h-6 w-6" />
              <span className="text-[11.5px]">{t('library.notGenerated')}</span>
            </div>
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-2 px-4">
              <Loader2 className="h-5 w-5 animate-spin text-info" />
              <span className="text-[11.5px] text-ink-secondary">
                {running && task.status === 'queued'
                  ? t('library.statusQueued')
                  : t('library.statusProcessing', { progress: task.progress })}
              </span>
              <span className="h-1.5 w-3/4 overflow-hidden rounded-full bg-app-surface-2">
                <i
                  className="block h-full rounded-full bg-info transition-[width] duration-500"
                  style={{ width: `${Math.min(100, Math.max(0, task.progress))}%` }}
                />
              </span>
            </div>
          )}
        </div>

        <div className="flex min-w-0 flex-1 flex-col gap-1 px-3 py-2.5">
          <span className="truncate text-[12.5px] font-medium text-ink" title={taskName(task)}>
            {taskName(task)}
          </span>
          {failure ? (
            <>
              <span
                className="line-clamp-2 text-[11px] leading-4 text-bad"
                title={task.error || t('library.unknown')}
              >
                {task.error || t('library.failedTitle')}
              </span>
              <span className="mt-auto truncate font-mono text-[10.5px] text-ink-faint">
                {t('library.failedMeta', {
                  count: task.clip_count,
                  spec: taskSpec(task),
                })}
              </span>
            </>
          ) : (
            <>
              <span className="truncate text-[11px] text-ink-muted">
                {task.layout && task.layout !== 'single' && `${t(`layout.${task.layout}`)} · `}
                {taskSpec(task)} · {t('settings.clipsValue', { count: task.clip_count })}
              </span>
              <span className="mt-auto flex items-center gap-1">
                <code
                  className="min-w-0 flex-1 truncate font-mono text-[10.5px] text-ink-faint"
                  title={task.output_path || task.output_dir}
                >
                  {task.output_path || task.output_dir || '—'}
                </code>
                <button
                  type="button"
                  title={t('library.copy')}
                  disabled={!task.output_path}
                  onClick={() => void copyPath(task)}
                  className="flex h-5 w-5 flex-none items-center justify-center rounded text-ink-faint hover:bg-app-surface-2 hover:text-ink disabled:opacity-30"
                >
                  <Copy className="h-3 w-3" />
                </button>
              </span>
            </>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-line px-3 py-1.5">
          <span className="flex items-center gap-1.5 font-mono text-[10.5px] text-ink-faint">
            <i
              className={cn(
                'h-1.5 w-1.5 rounded-full',
                completed ? 'bg-good' : failure ? 'bg-bad' : 'bg-info',
              )}
            />
            {taskTime(task)}
          </span>
          {renderActions(task)}
        </div>
      </article>
    )
  }

  return (
    <section className="flex min-h-0 flex-1 flex-col rounded-xl border border-line bg-app-surface">
      <div className="flex flex-none flex-wrap items-center gap-2 border-b border-line px-3.5 py-2.5">
        <div className="relative min-w-[200px] flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t('library.search')}
            autoComplete="off"
            className="h-8 w-full rounded-lg border border-line bg-app-surface-2 pl-8 pr-2.5 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
          />
        </div>
        <div className="flex flex-wrap gap-1.5">
          {(['all', 'ok', 'bad'] as StatusFilter[]).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setStatus(key)}
              className={cn(
                'rounded-full border px-2.5 py-[3px] text-[11.5px] transition-colors',
                status === key
                  ? 'border-ink bg-ink text-app-surface'
                  : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong hover:text-ink',
              )}
            >
              {t(`library.${key}`)}
              <span className="ml-1 font-mono text-[10px] opacity-70">{counts[key]}</span>
            </button>
          ))}
        </div>
        <span className="text-[11px] text-ink-faint">
          {t('library.count', { count: filtered.length })}
        </span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3.5">
        {loading && tasks.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-16 text-[12px] text-ink-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            {t('library.loading')}
          </div>
        ) : failed ? (
          <div className="flex flex-col items-center gap-2 py-16 text-[12px] text-ink-muted">
            <span>{t('library.loadFailed')}</span>
            <Button variant="outline" size="sm" className="h-7" onClick={onRetryLoad}>
              {t('library.retryLoad')}
            </Button>
          </div>
        ) : filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-2">
              <Clapperboard className="h-5 w-5 text-ink-faint" />
            </span>
            <b className="text-[13px] font-medium text-ink-secondary">
              {tasks.length === 0 ? t('library.empty') : t('library.emptySearch')}
            </b>
            {tasks.length === 0 && (
              <>
                <p className="max-w-[320px] text-[11.5px] leading-5 text-ink-faint">
                  {t('library.emptyDesc')}
                </p>
                <Button size="sm" className="mt-1 h-7" onClick={onGoStudio}>
                  {t('tabs.studio')}
                </Button>
              </>
            )}
          </div>
        ) : (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(264px,1fr))] gap-3">
            {filtered.map(card)}
          </div>
        )}
      </div>

      <Dialog open={Boolean(playing)} onOpenChange={(open) => !open && setPlaying(null)}>
        <DialogContent className="max-w-[860px]">
          <DialogHeader>
            <DialogTitle className="truncate text-[14px]">
              {playing ? taskName(playing) : ''}
            </DialogTitle>
          </DialogHeader>
          {playing && (
            <video
              key={playing.id}
              src={videoComposeApi.fileUrl(playing.id)}
              controls
              autoPlay
              className="max-h-[70vh] w-full rounded-lg bg-black"
            />
          )}
          {playing && playing.status === 'completed' && onGoPublish && (
            <DialogFooter>
              <Button
                size="sm"
                title="跳转到发布页并选中这条视频"
                onClick={() => {
                  setPlaying(null)
                  handoffToPublish(
                    {
                      workId: `compose:${playing.id}`,
                      title: playing.title || playing.filename,
                      includePublished: true,
                    },
                    onGoPublish,
                  )
                }}
              >
                <Send className="h-3.5 w-3.5" />
                {t('library.publish')}
              </Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(deleting)} onOpenChange={(open) => !open && setDeleting(null)}>
        <DialogContent className="max-w-[440px]">
          <DialogHeader>
            <DialogTitle>{t('library.deleteTitle')}</DialogTitle>
            <DialogDescription>
              {t('library.deleteDesc', { name: deleting ? taskName(deleting) : '' })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setDeleting(null)}>
              {t('import.cancel')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={deleteBusy}
              onClick={() => void confirmDelete()}
            >
              {t('library.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  )
}
