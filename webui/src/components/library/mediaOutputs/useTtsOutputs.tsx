import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { AudioLines, Download, History, Pause, Play, Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { AudioExtractTarget } from '@/types/audioExtract'
import type { TtsOutput, TtsOutputAttempt } from '@/types/tts'
import {
  EmptyBlock,
  HintBox,
  LoadErrorBlock,
  LoadingBlock,
  MiniButton,
  ProgressCard,
  Sect,
} from './PanelBits'
import type { PanelView } from './types'

function clock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0:00'
  const total = Math.floor(seconds)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

function stamp(value: string): string {
  return value ? value.replace('T', ' ').slice(5, 16) : ''
}

interface Options {
  target: AudioExtractTarget
  open: boolean
  /** 语音合成卡是否在前台；切走时停下播放，回来不会假装还在播 */
  visible: boolean
  onClose: () => void
  /** 空态 / 重新合成时打开合成弹窗 */
  onCompose: () => void
}

export function useTtsOutputs({ target, open, visible, onClose, onCompose }: Options): PanelView {
  const { t } = useTranslation('library')
  const { source_kind: sourceKind, source_ref: sourceRef } = target
  const [expanded, setExpanded] = useState<string | null>(null)
  const [playing, setPlaying] = useState<string | null>(null)
  const [position, setPosition] = useState({ current: 0, duration: 0 })
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const trackRef = useRef<string | null>(null)

  const outputsQuery = useQuery({
    queryKey: ['tts', 'outputs', sourceKind, sourceRef],
    queryFn: async () => (await ttsApi.outputs(sourceKind, sourceRef)).data,
    enabled: open && Boolean(sourceRef),
    staleTime: 0,
    retry: false,
    refetchInterval: (query) => (query.state.data?.active_task ? 1500 : false),
  })
  const outputs = outputsQuery.data?.outputs ?? []
  const activeTask = outputsQuery.data?.active_task ?? null

  useEffect(() => {
    if (open) return
    audioRef.current?.pause()
    trackRef.current = null
    setPlaying(null)
    setPosition({ current: 0, duration: 0 })
    setExpanded(null)
  }, [open])

  useEffect(() => {
    if (visible) return
    audioRef.current?.pause()
    trackRef.current = null
    setPlaying(null)
    setPosition({ current: 0, duration: 0 })
  }, [visible])

  const toggle = (taskId: string) => {
    const audio = audioRef.current
    if (!audio) return
    if (playing === taskId) {
      audio.pause()
      return
    }
    if (trackRef.current !== taskId) {
      trackRef.current = taskId
      audio.src = ttsApi.audioUrl(taskId)
      setPosition({ current: 0, duration: 0 })
    } else if (audio.ended) {
      audio.currentTime = 0
    }
    void audio.play().catch(() => setPlaying(null))
    setPlaying(taskId)
  }

  const statusLabel = (attempt: TtsOutputAttempt) =>
    attempt.status === 'completed'
      ? t('mediaOutputs.tts.statusDone')
      : attempt.status === 'canceled'
        ? t('mediaOutputs.tts.statusCanceled')
        : t('mediaOutputs.tts.statusFailed')

  const renderRow = (item: TtsOutput) => {
    const isPlaying = playing === item.task_id
    const attempts = item.history
    const openHistory = expanded === item.task_id
    const meta = [
      clock(item.duration),
      formatBytes(item.size),
      stamp(item.created_at),
      item.voice_name ? t('mediaOutputs.tts.voice', { name: item.voice_name }) : '',
    ]
      .filter(Boolean)
      .join(' · ')
    return (
      <div
        key={item.task_id}
        className={cn(
          'rounded-[9px] border transition-colors',
          isPlaying
            ? 'border-ink bg-app-surface-2'
            : 'border-line bg-app-surface hover:border-line-strong',
        )}
      >
        <div className="flex items-center gap-2.5 px-2.5 py-2">
          <button
            type="button"
            aria-label={isPlaying ? t('tts.run.pause') : t('tts.run.listen')}
            title={isPlaying ? t('tts.run.pause') : t('tts.run.listen')}
            onClick={() => toggle(item.task_id)}
            className={cn(
              'flex h-[26px] w-[26px] flex-none items-center justify-center rounded-full border transition-colors',
              isPlaying
                ? 'border-ink bg-ink text-app-surface'
                : 'border-line-strong text-ink-muted hover:border-ink hover:text-ink',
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
              <span className="truncate">{meta}</span>
              {isPlaying && (
                <span className="flex-none tabular-nums">
                  {clock(position.current)} / {clock(position.duration)}
                </span>
              )}
            </span>
          </span>
          {attempts.length > 0 && (
            <MiniButton
              icon={<History className="h-3 w-3" />}
              onClick={() => setExpanded(openHistory ? null : item.task_id)}
            >
              {t('mediaOutputs.tts.history', { count: attempts.length })}
            </MiniButton>
          )}
          <MiniButton
            icon={<Download className="h-3 w-3" />}
            href={`${ttsApi.audioUrl(item.task_id)}?download=1`}
            download
          >
            {t('tts.run.export')}
          </MiniButton>
        </div>
        {openHistory && (
          <ul className="border-t border-line bg-app-surface-2 px-2.5 py-1.5">
            {attempts.map((attempt) => (
              <li
                key={attempt.task_id}
                className="num flex items-center gap-2 py-1 text-[10px] text-ink-muted"
              >
                <span
                  className={cn(
                    'flex-none',
                    attempt.status === 'completed' ? 'text-good' : 'text-bad',
                  )}
                >
                  {statusLabel(attempt)}
                </span>
                <span className="flex-none">{stamp(attempt.created_at)}</span>
                <span className="truncate">
                  {attempt.status === 'completed'
                    ? [
                        attempt.duration > 0 ? clock(attempt.duration) : '',
                        attempt.size > 0 ? formatBytes(attempt.size) : '',
                      ]
                        .filter(Boolean)
                        .join(' · ')
                    : attempt.error || ''}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }

  const stage: PanelView['stage'] = outputsQuery.isError
    ? 'error'
    : !outputsQuery.data
      ? 'loading'
      : activeTask
        ? 'progress'
        : outputs.length > 0
          ? 'ready'
          : 'empty'

  const meta: PanelView['meta'] = activeTask
    ? {
        tone: 'busy',
        text: t('mediaOutputs.meta.busyTts', { progress: activeTask.progress }),
      }
    : outputs.length > 0
      ? { tone: 'has', text: t('mediaOutputs.meta.outputs', { count: outputs.length }) }
      : { tone: 'idle', text: t('mediaOutputs.meta.none') }

  let body: PanelView['body'] = null
  if (stage === 'loading') {
    body = <LoadingBlock label={t('mediaOutputs.loading')} />
  } else if (stage === 'error') {
    body = (
      <LoadErrorBlock
        title={t('mediaOutputs.loadFailed')}
        message={getApiErrorMessage(outputsQuery.error)}
        retryLabel={t('mediaOutputs.retry')}
        onRetry={() => void outputsQuery.refetch()}
      />
    )
  } else {
    body = (
      <>
        {activeTask && (
          <ProgressCard
            title={t('mediaOutputs.tts.progressTitle', {
              done: activeTask.sentence_done,
              count: Math.max(1, activeTask.sentence_total),
            })}
            progress={activeTask.progress}
            note={t('tts.run.liveHint')}
          />
        )}
        {outputs.length > 0 && (
          <Sect label={t('mediaOutputs.tts.outputs')} aside={t('mediaOutputs.alongside')}>
            <div className="flex flex-col gap-1.5">{outputs.map(renderRow)}</div>
          </Sect>
        )}
        {outputs.length === 0 && !activeTask && (
          <EmptyBlock
            icon={<AudioLines className="h-3.5 w-3.5" />}
            title={t('mediaOutputs.tts.emptyTitle')}
            text={t('mediaOutputs.tts.emptyText')}
          />
        )}
        {outputsQuery.data ? <HintBox>{t('mediaOutputs.hint.tts')}</HintBox> : null}
        <audio
          ref={audioRef}
          preload="none"
          className="hidden"
          onPlay={() => setPlaying(trackRef.current)}
          onPause={() => {
            setPlaying(null)
            setPosition({ current: 0, duration: 0 })
          }}
          onEnded={() => {
            setPlaying(null)
            setPosition({ current: 0, duration: 0 })
          }}
          onTimeUpdate={() => {
            const audio = audioRef.current
            if (!audio) return
            setPosition({
              current: Number.isFinite(audio.currentTime) ? audio.currentTime : 0,
              duration: Number.isFinite(audio.duration) ? audio.duration : 0,
            })
          }}
        />
      </>
    )
  }

  let footer: PanelView['footer'] = null
  if (stage === 'progress') {
    footer = (
      <Button variant="outline" size="sm" className="ml-auto h-8 px-3 text-[12px]" onClick={onClose}>
        {t('mediaOutputs.keepRunning')}
      </Button>
    )
  } else if (stage === 'ready') {
    footer = (
      <div className="ml-auto flex items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1.5 px-3 text-[12px]"
          onClick={onCompose}
        >
          <Sparkles className="h-3.5 w-3.5" />
          {t('mediaOutputs.againTts')}
        </Button>
        <Button size="sm" className="h-8 px-3 text-[12px]" onClick={onClose}>
          {t('mediaOutputs.done')}
        </Button>
      </div>
    )
  } else if (stage === 'error') {
    footer = (
      <Button
        variant="outline"
        size="sm"
        className="ml-auto h-8 px-3 text-[12px]"
        onClick={onClose}
      >
        {t('mediaOutputs.close')}
      </Button>
    )
  } else if (stage === 'empty') {
    footer = (
      <>
        <Button variant="outline" size="sm" className="h-8 px-3 text-[12px]" onClick={onClose}>
          {t('mediaOutputs.close')}
        </Button>
        <div className="flex-1" />
        <Button size="sm" className="h-8 gap-1.5 px-3 text-[12px]" onClick={onCompose}>
          <Sparkles className="h-3.5 w-3.5" />
          {t('mediaOutputs.startTts')}
        </Button>
      </>
    )
  }

  return {
    stage,
    meta,
    body,
    footer,
    loaded: outputsQuery.isFetched || outputsQuery.isError,
    busy: Boolean(activeTask),
  }
}
