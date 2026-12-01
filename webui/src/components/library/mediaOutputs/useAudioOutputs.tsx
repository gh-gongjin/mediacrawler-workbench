import { useEffect, useRef, useState } from 'react'
import type {
  KeyboardEvent as ReactKeyboardEvent,
  PointerEvent as ReactPointerEvent,
  ReactNode,
} from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  AudioLines,
  Loader2,
  Pause,
  Play,
  RotateCcw,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { audioExtractApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes, formatDuration } from '@/lib/format'
import { useNow } from '@/hooks/useCrawler'
import { cn } from '@/lib/utils'
import type {
  AudioExtractFormat,
  AudioExtractInspect,
  AudioExtractTarget,
  AudioExtractTask,
} from '@/types/audioExtract'
import {
  Chip,
  EmptyBlock,
  ErrorNote,
  HintBox,
  LoadErrorBlock,
  LoadingBlock,
  ProgressCard,
  RadioRow,
  Sect,
} from './PanelBits'
import type { PanelView } from './types'

const FORMATS: AudioExtractFormat[] = ['m4a', 'mp3', 'wav']

/** 成品与源视频同目录，流式预览接口只放行 media / downloads 下的文件。 */
export function outputMediaUrl(path: string): string | null {
  const relative = String(path || '').replace(/^data\//, '')
  if (!relative.includes('/media/') && !relative.startsWith('downloads/')) return null
  return `/api/data/media/${relative.split('/').map(encodeURIComponent).join('/')}`
}

function clock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0:00'
  const total = Math.floor(seconds)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

function OutputSeekBar({
  time,
  duration,
  onSeek,
  ariaLabel,
}: {
  time: number
  duration: number
  onSeek: (seconds: number) => void
  ariaLabel: string
}) {
  const [drag, setDrag] = useState<number | null>(null)
  const shown = drag ?? time
  const percent = duration > 0 ? Math.min(100, Math.max(0, (shown / duration) * 100)) : 0

  const timeFrom = (event: ReactPointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    if (rect.width <= 0 || duration <= 0) return 0
    const ratio = (event.clientX - rect.left) / rect.width
    return Math.min(duration, Math.max(0, ratio * duration))
  }

  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (duration <= 0) return
    if (event.key === 'ArrowLeft') {
      event.preventDefault()
      onSeek(Math.max(0, time - 5))
    } else if (event.key === 'ArrowRight') {
      event.preventDefault()
      onSeek(Math.min(duration, time + 5))
    }
  }

  return (
    <div
      role="slider"
      tabIndex={0}
      aria-label={ariaLabel}
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(shown)}
      className="group relative mt-1 flex h-4 cursor-pointer touch-none items-center"
      onPointerDown={(event) => {
        if (duration <= 0) return
        event.currentTarget.setPointerCapture(event.pointerId)
        setDrag(timeFrom(event))
      }}
      onPointerMove={(event) => {
        if (drag === null) return
        setDrag(timeFrom(event))
      }}
      onPointerUp={() => {
        if (drag !== null) onSeek(drag)
        setDrag(null)
      }}
      onPointerCancel={() => setDrag(null)}
      onKeyDown={onKeyDown}
    >
      <div className="h-1 w-full overflow-hidden rounded-full bg-line">
        <div
          className="h-full rounded-full bg-ink"
          style={{ width: `${percent}%` }}
        />
      </div>
      <span
        className={cn(
          'absolute h-2 w-2 -translate-x-1/2 rounded-full bg-ink shadow transition-opacity',
          drag !== null ? 'opacity-100' : 'opacity-70 group-hover:opacity-100',
        )}
        style={{ left: `${percent}%` }}
      />
    </div>
  )
}

interface Options {
  target: AudioExtractTarget
  open: boolean
  audioOnly: boolean
  /** 音频卡是否在前台；切成别的卡时暂停，但保留进度与已加载的音频元素 */
  visible: boolean
  onClose: () => void
  onFinished?: () => void
}

export function useAudioOutputs({
  target,
  open,
  audioOnly,
  visible,
  onClose,
  onFinished,
}: Options): PanelView & { inspect?: AudioExtractInspect; element: ReactNode } {
  const { t } = useTranslation('library')
  const queryClient = useQueryClient()
  const targetKey = `${target.source_kind}:${target.source_ref}`
  const inspectKey = ['audioExtractInspect', target.source_kind, target.source_ref]
  const [format, setFormat] = useState<AudioExtractFormat>('m4a')
  const [trackIndex, setTrackIndex] = useState<number | null>(null)
  const [task, setTask] = useState<AudioExtractTask | null>(null)
  const [playing, setPlaying] = useState<string | null>(null)
  const [activePath, setActivePath] = useState<string | null>(null)
  const [position, setPosition] = useState({ current: 0, duration: 0 })
  const activePathRef = useRef<string | null>(null)
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const audioSrcRef = useRef<string | null>(null)

  const resetPlayback = () => {
    activePathRef.current = null
    setActivePath(null)
    setPlaying(null)
    setPosition({ current: 0, duration: 0 })
    audioRef.current?.pause()
    audioSrcRef.current = null
  }

  const syncPosition = () => {
    const audio = audioRef.current
    if (!audio || !activePathRef.current) return
    const duration = Number.isFinite(audio.duration) ? audio.duration : 0
    const current = Number.isFinite(audio.currentTime) ? audio.currentTime : 0
    setPosition({ current, duration })
  }

  const seekOutput = (seconds: number) => {
    const audio = audioRef.current
    if (!audio) return
    const total = Number.isFinite(audio.duration) ? audio.duration : 0
    const next = total > 0 ? Math.min(total, Math.max(0, seconds)) : Math.max(0, seconds)
    audio.currentTime = next
    setPosition((previous) => ({ ...previous, current: next }))
  }

  const inspectQuery = useQuery({
    queryKey: inspectKey,
    queryFn: async () => (await audioExtractApi.inspect(target)).data,
    enabled: open && !audioOnly,
    staleTime: 0,
    retry: false,
  })
  const inspect = inspectQuery.data

  useEffect(() => {
    setTask(null)
    setTrackIndex(null)
    setFormat('m4a')
    activePathRef.current = null
    setActivePath(null)
    setPlaying(null)
    setPosition({ current: 0, duration: 0 })
    audioRef.current?.pause()
    audioSrcRef.current = null
  }, [targetKey])

  useEffect(() => {
    if (!open) {
      activePathRef.current = null
      setActivePath(null)
      setPlaying(null)
      setPosition({ current: 0, duration: 0 })
      audioRef.current?.pause()
      audioSrcRef.current = null
    }
  }, [open])

  // 离开音频卡只暂停，不清进度：音频元素常驻在弹窗里，切回来点播放能从原处继续
  useEffect(() => {
    if (visible) return
    audioRef.current?.pause()
    setPlaying(null)
  }, [visible])

  useEffect(() => {
    if (!inspect) return
    setTask(inspect.task)
    setFormat(inspect.task?.format ?? 'm4a')
    setTrackIndex(
      inspect.task?.track_index ??
        inspect.tracks.find((track) => track.default)?.index ??
        inspect.tracks[0]?.index ??
        null,
    )
  }, [inspect])

  const toggleOutput = (path: string) => {
    const audio = audioRef.current
    const url = outputMediaUrl(path)
    if (!audio || !url) return
    if (playing === path) {
      audio.pause()
      setPlaying(null)
      return
    }
    // 元素被重建过（没有 src）时也必须重新赋值，否则 play() 静默失败后再也播不出来
    if (audioSrcRef.current !== url || !audio.getAttribute('src')) {
      audio.src = url
      audioSrcRef.current = url
      activePathRef.current = path
      setActivePath(path)
      setPosition({ current: 0, duration: 0 })
    }
    void audio.play().catch(() => {
      setPlaying(null)
      activePathRef.current = null
      setActivePath(null)
      setPosition({ current: 0, duration: 0 })
    })
    setPlaying(path)
  }

  const activeId =
    task && (task.status === 'processing' || task.status === 'queued') ? task.id : null
  const taskQuery = useQuery({
    queryKey: ['audioExtractTask', activeId],
    queryFn: async () => (await audioExtractApi.task(activeId as string)).data,
    enabled: Boolean(activeId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'processing' || status === 'queued' ? 1200 : false
    },
  })

  const finishedRef = useRef(onFinished)
  finishedRef.current = onFinished
  useEffect(() => {
    const live = taskQuery.data
    if (!live) return
    setTask(live)
    if (live.status === 'completed') {
      finishedRef.current?.()
      void queryClient.invalidateQueries({ queryKey: inspectKey })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    }
  }, [queryClient, inspectKey, taskQuery.data])

  const startMutation = useMutation({
    mutationFn: async (force: boolean) =>
      (
        await audioExtractApi.start({
          source_kind: target.source_kind,
          source_ref: target.source_ref,
          format,
          track_index: trackIndex ?? undefined,
          force,
        })
      ).data,
    onSuccess: (data) => {
      resetPlayback()
      setTask(data)
    },
  })

  const cancelMutation = useMutation({
    mutationFn: async (taskId: string) => (await audioExtractApi.cancel(taskId)).data,
    onSuccess: (data) => {
      setTask(data)
      void queryClient.invalidateQueries({ queryKey: inspectKey })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    },
  })

  const outputs = inspect?.outputs ?? []
  const active = task?.status === 'processing' || task?.status === 'queued'
  const now = useNow(active)
  const failed = task?.status === 'failed'
  const stage: PanelView['stage'] = audioOnly
    ? 'empty'
    : inspectQuery.isError
      ? 'error'
      : !inspect
        ? 'loading'
        : active
          ? 'progress'
          : outputs.length > 0
            ? 'ready'
            : 'empty'
  const track = inspect?.tracks.find((item) => item.index === trackIndex)

  const meta: PanelView['meta'] = active
    ? {
        tone: 'busy',
        text: t('mediaOutputs.meta.busyAudio', { progress: task?.progress ?? 0 }),
      }
    : outputs.length > 0
      ? { tone: 'has', text: t('mediaOutputs.meta.outputs', { count: outputs.length }) }
      : { tone: 'idle', text: t('mediaOutputs.meta.none') }

  const renderOutputs = () => {
    if (outputs.length === 0) return null
    return (
      <Sect label={t('audioExtract.outputs')} aside={t('mediaOutputs.alongside')}>
        <div className="flex flex-col gap-1.5">
          {outputs.map((item) => {
            const isPlaying = playing === item.path
            const isActive = activePath === item.path
            const playable = Boolean(outputMediaUrl(item.path))
            return (
              <div
                key={item.task_id}
                className={cn(
                  'flex items-center gap-2.5 rounded-[9px] border px-2.5 py-2 transition-colors',
                  isPlaying
                    ? 'border-ink bg-app-surface-2'
                    : 'border-line bg-app-surface hover:border-line-strong hover:bg-app-surface-2',
                )}
              >
                <button
                  type="button"
                  disabled={!playable}
                  aria-label={isPlaying ? t('audioExtract.pause') : t('audioExtract.play')}
                  title={isPlaying ? t('audioExtract.pause') : t('audioExtract.play')}
                  onClick={() => toggleOutput(item.path)}
                  className={cn(
                    'flex h-[26px] w-[26px] flex-none items-center justify-center rounded-full border transition-colors',
                    isPlaying
                      ? 'border-ink bg-ink text-app-surface'
                      : 'border-line-strong text-ink-muted hover:border-ink hover:text-ink',
                    !playable &&
                      'cursor-not-allowed opacity-40 hover:border-line-strong hover:text-ink-muted',
                  )}
                >
                  {isPlaying ? (
                    <Pause className="h-3 w-3" />
                  ) : (
                    <Play className="h-3 w-3 translate-x-[1px]" />
                  )}
                </button>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[11.5px] text-ink">{item.name}</span>
                  <span className="num mt-0.5 flex items-center justify-between gap-2 text-[10px] text-ink-muted">
                    <span className="truncate">
                      {formatBytes(item.size)} ·{' '}
                      {item.mode === 'copy'
                        ? t('audioExtract.modeCopy')
                        : t('audioExtract.modeTranscode')}
                    </span>
                    {isActive && (
                      <span className="flex-none tabular-nums">
                        {clock(position.current)} / {clock(position.duration)}
                      </span>
                    )}
                  </span>
                  {isActive && (
                    <OutputSeekBar
                      time={position.current}
                      duration={position.duration}
                      onSeek={seekOutput}
                      ariaLabel={t('audioExtract.seek')}
                    />
                  )}
                </span>
              </div>
            )
          })}
        </div>
      </Sect>
    )
  }

  const settings = inspect ? (
    <>
      <Sect label={t('audioExtract.formatLabel')}>
        <div className="flex flex-wrap gap-1.5">
          {FORMATS.map((id) => (
            <Chip
              key={id}
              active={id === format}
              badge={
                id === 'm4a' ? (
                  <span className="rounded bg-ink px-1 py-[1px] text-[8.5px] font-semibold leading-3 text-app-surface">
                    {t('audioExtract.recommended')}
                  </span>
                ) : undefined
              }
              onClick={() => setFormat(id)}
            >
              {t(`audioExtract.format.${id}.label`)}
            </Chip>
          ))}
        </div>
        <p className="text-[10.5px] leading-[1.6] text-ink-muted">
          {t(`audioExtract.format.${format}.detail`, { codec: track?.codec || '' })}
        </p>
      </Sect>

      {inspect.tracks.length > 1 ? (
        <Sect label={t('audioExtract.track')}>
          <div className="flex flex-col gap-1.5">
            {inspect.tracks.map((item) => (
              <RadioRow
                key={item.index}
                active={item.index === trackIndex}
                title={t('audioExtract.trackLabel', { index: item.index })}
                badge={
                  item.default ? (
                    <span className="rounded bg-ink px-1 py-[1px] text-[9px] leading-3 text-app-surface">
                      {t('audioExtract.trackDefault')}
                    </span>
                  ) : undefined
                }
                meta={t('audioExtract.trackMeta', {
                  codec: item.codec || '—',
                  channels: item.channels,
                  rate: item.sample_rate,
                })}
                onClick={() => setTrackIndex(item.index)}
              />
            ))}
          </div>
        </Sect>
      ) : inspect.tracks[0] ? (
        <p className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-ink-muted">
          <span className="h-1 w-1 rounded-full bg-ink-faint" />
          <span>
            {t('audioExtract.trackLabel', { index: inspect.tracks[0].index })} ·{' '}
            {inspect.tracks[0].codec || '—'} · {inspect.tracks[0].channels} 声道 ·{' '}
            {inspect.tracks[0].sample_rate} Hz
          </span>
          {inspect.tracks[0].default && (
            <span className="text-ink-faint">{t('audioExtract.trackDefault')}</span>
          )}
        </p>
      ) : null}
    </>
  ) : null

  let body: PanelView['body'] = null
  if (stage === 'loading') {
    body = <LoadingBlock label={t('mediaOutputs.loading')} />
  } else if (stage === 'error') {
    body = (
      <LoadErrorBlock
        title={t('audioExtract.loadFailed')}
        message={getApiErrorMessage(inspectQuery.error)}
        retryLabel={t('audioExtract.retry')}
        onRetry={() => void inspectQuery.refetch()}
      />
    )
  } else if (stage === 'progress' && task) {
    body = (
      <ProgressCard
        title={t('audioExtract.progressTitle')}
        progress={task.progress}
        aside={t('mediaOutputs.progressElapsed', { time: formatDuration(task.created_at, now) })}
        note={t('audioExtract.progressNote')}
      />
    )
  } else if (inspect) {
    body = (
      <>
        {settings}
        {renderOutputs()}
        {outputs.length === 0 && (
          <EmptyBlock
            icon={<AudioLines className="h-3.5 w-3.5" />}
            title={t('audioExtract.emptyTitle')}
            text={t('audioExtract.emptyText', { ext: format })}
          />
        )}
        {startMutation.isError && (
          <ErrorNote>
            {t('audioExtract.startFailed', {
              message: getApiErrorMessage(startMutation.error),
            })}
          </ErrorNote>
        )}
        {failed && !active && (
          <ErrorNote>{t('audioExtract.failedNote', { message: task?.error ?? '' })}</ErrorNote>
        )}
        <HintBox>{t('mediaOutputs.hint.audio')}</HintBox>
      </>
    )
  }

  // 音频元素常驻在弹窗壳里，不随面板正文一起卸载；切成文字 / 字幕再切回来仍能播放
  const element = (
    <audio
      ref={audioRef}
      preload="none"
      className="hidden"
      onLoadedMetadata={syncPosition}
      onDurationChange={syncPosition}
      onTimeUpdate={syncPosition}
      onSeeked={syncPosition}
      onEnded={() => {
        setPlaying(null)
        setPosition((previous) => ({ ...previous, current: 0 }))
      }}
    />
  )

  let footer: PanelView['footer'] = null
  if (stage === 'progress' && task) {
    footer = (
      <>
        <Button
          variant="destructive"
          size="sm"
          className="h-8 px-3 text-[12px]"
          disabled={cancelMutation.isPending}
          onClick={() => void cancelMutation.mutate(task.id)}
        >
          {cancelMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {t('mediaOutputs.cancelTask')}
        </Button>
        <div className="flex-1" />
        <Button size="sm" className="h-8 px-3 text-[12px]" onClick={onClose}>
          {t('mediaOutputs.keepRunning')}
        </Button>
      </>
    )
  } else if (stage === 'error') {
    footer = (
      <Button variant="outline" size="sm" className="ml-auto h-8 px-3 text-[12px]" onClick={onClose}>
        {t('mediaOutputs.close')}
      </Button>
    )
  } else if (stage === 'ready') {
    footer = (
      <div className="ml-auto flex items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1.5 px-3 text-[12px]"
          disabled={startMutation.isPending}
          onClick={() => startMutation.mutate(true)}
        >
          {startMutation.isPending ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RotateCcw className="h-3.5 w-3.5" />
          )}
          {t('mediaOutputs.againAudio')}
        </Button>
        <Button size="sm" className="h-8 px-3 text-[12px]" onClick={onClose}>
          {t('mediaOutputs.done')}
        </Button>
      </div>
    )
  } else {
    footer = (
      <>
        <Button variant="outline" size="sm" className="h-8 px-3 text-[12px]" onClick={onClose}>
          {t('mediaOutputs.close')}
        </Button>
        <div className="flex-1" />
        <Button
          size="sm"
          className="h-8 gap-1.5 px-3 text-[12px]"
          disabled={startMutation.isPending || trackIndex === null}
          onClick={() => startMutation.mutate(false)}
        >
          {startMutation.isPending ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          {startMutation.isPending ? t('audioExtract.starting') : t('mediaOutputs.startAudio')}
        </Button>
      </>
    )
  }

  return {
    stage,
    meta,
    body,
    footer,
    element,
    loaded: audioOnly || inspectQuery.isFetched || inspectQuery.isError,
    busy: Boolean(active),
    inspect,
  }
}
