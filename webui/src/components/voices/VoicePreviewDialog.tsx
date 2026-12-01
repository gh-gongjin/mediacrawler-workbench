import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, AudioLines, Loader2, Pause, Play, Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { TtsVoice, TtsVoicePreview } from '@/types/tts'

const TEXT_LIMIT = 100

interface VoicePreviewDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  voice: TtsVoice | null
  /** 详情页当前草稿里的参考文本，未保存也算 */
  prompt: string
  /** 已保存的参考文本：草稿有改动时后端还是旧值，得先保存才能试听 */
  savedPrompt: string
}

function fmtTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) seconds = 0
  const minutes = Math.floor(seconds / 60)
  return `${minutes}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`
}

export function VoicePreviewDialog({
  open,
  onOpenChange,
  voice,
  prompt,
  savedPrompt,
}: VoicePreviewDialogProps) {
  const { t } = useTranslation('voices')
  const [text, setText] = useState('')
  const [result, setResult] = useState<TtsVoicePreview | null>(null)
  const [stamp, setStamp] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [playhead, setPlayhead] = useState(0)
  const [audioTotal, setAudioTotal] = useState(0)
  const [error, setError] = useState('')
  const audioRef = useRef<HTMLAudioElement | null>(null)

  const statusQuery = useQuery({
    queryKey: ['tts', 'status'],
    queryFn: async () => (await ttsApi.status()).data,
    enabled: open,
    staleTime: 0,
  })
  const ready = Boolean(statusQuery.data?.runtime.ready && statusQuery.data?.models.ready)

  const needPrompt = !prompt.trim()
  const unsavedPrompt = !needPrompt && prompt.trim() !== savedPrompt.trim()
  const blocked = !ready || needPrompt || unsavedPrompt

  const stopAudio = () => {
    audioRef.current?.pause()
    setPlaying(false)
    setPlayhead(0)
  }

  useEffect(() => {
    if (!open) return
    setText(t('previewDefaultText'))
    setResult(null)
    setStamp(0)
    setError('')
    setPlaying(false)
    setPlayhead(0)
    setAudioTotal(0)
    // 每次打开都回到样例；语言切换不重置正在编辑的文本
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, voice?.id])

  const previewMutation = useMutation({
    mutationFn: async () => {
      if (!voice) throw new Error(t('previewNeedPrompt'))
      return (await ttsApi.previewVoice(voice.id, { text: text.trim() })).data
    },
    onSuccess: (data) => {
      stopAudio()
      setError('')
      setResult(data)
      setAudioTotal(data.duration)
      setStamp(Date.now())
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  })

  const progressQuery = useQuery({
    queryKey: ['tts', 'preview-progress', voice?.id],
    queryFn: async () => {
      if (!voice) throw new Error(t('previewNeedPrompt'))
      return (await ttsApi.voicePreviewProgress(voice.id)).data
    },
    enabled: open && Boolean(voice) && previewMutation.isPending,
    refetchInterval: previewMutation.isPending ? 300 : false,
    staleTime: 0,
  })

  const progress = previewMutation.isPending ? progressQuery.data : null
  const progressPercent = progress?.percent ?? 0
  const progressLabel = (() => {
    if (!progress || progress.stage === 'idle') return t('previewStageWaiting')
    if (progress.stage === 'loading') return t('previewStageLoading')
    if (progress.stage === 'merging') return t('previewStageMerging')
    if (progress.stage === 'failed') return t('previewStageFailed')
    return t('previewStageSentence', {
      done: Math.min(progress.total || 1, progress.done + 1),
      total: progress.total,
    })
  })()

  const togglePlay = () => {
    const audio = audioRef.current
    if (!audio || !result) return
    if (playing) {
      audio.pause()
      setPlaying(false)
      return
    }
    void audio.play().then(
      () => setPlaying(true),
      () => setPlaying(false),
    )
  }

  const handleOpenChange = (next: boolean) => {
    if (!next) stopAudio()
    onOpenChange(next)
  }

  const previewDuration = result?.duration || audioTotal
  const canSubmit = Boolean(voice) && Boolean(text.trim()) && !blocked && !previewMutation.isPending

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-w-[520px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-ink-secondary" />
            {t('previewTitle')}
          </DialogTitle>
          <DialogDescription>
            {voice ? t('previewDesc', { name: voice.name }) : ''}
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3">
          {statusQuery.isPending && (
            <div className="flex items-center gap-2 text-[12px] text-ink-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t('previewChecking')}
            </div>
          )}

          {statusQuery.isError && (
            <p className="rounded-lg border border-bad/20 bg-bad-soft px-3 py-2.5 text-[11.5px] leading-5 text-bad">
              {getApiErrorMessage(statusQuery.error)}
            </p>
          )}

          {statusQuery.isSuccess && !ready && (
            <p className="flex items-start gap-2 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11px] leading-5 text-ink-secondary">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none text-warn" />
              <span>{t('previewNotReady')}</span>
            </p>
          )}

          {(needPrompt || unsavedPrompt) && (
            <p className="flex items-start gap-2 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11px] leading-5 text-ink-secondary">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none text-warn" />
              <span>{unsavedPrompt ? t('previewUnsavedPrompt') : t('previewNeedPrompt')}</span>
            </p>
          )}

          <label className="flex flex-col gap-1.5">
            <span className="flex items-center justify-between text-[11.5px] font-semibold text-ink-secondary">
              {t('previewTextLabel')}
              <span className="num text-[10.5px] font-normal text-ink-faint">
                {t('previewCounter', { count: text.length })}
              </span>
            </span>
            <textarea
              value={text}
              rows={3}
              maxLength={TEXT_LIMIT}
              onChange={(event) => setText(event.target.value)}
              className="w-full resize-none rounded-lg border border-line bg-app-surface px-2.5 py-2 text-[12.5px] leading-6 text-ink placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
            />
            <span className="text-[11px] leading-5 text-ink-muted">{t('previewTextHint')}</span>
          </label>

          {previewMutation.isPending && (
            <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <div className="flex items-center justify-between gap-2 text-[11px] text-ink-secondary">
                <span className="truncate">{progressLabel}</span>
                <span className="num flex-none tabular-nums text-[10.5px] text-ink-faint">
                  {progressPercent}%
                </span>
              </div>
              <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-app-surface-3">
                <div
                  className="h-full rounded-full bg-info transition-[width] duration-300"
                  style={{ width: `${progressPercent}%` }}
                />
              </div>
            </div>
          )}

          {result && voice && (
            <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  aria-label={playing ? t('stop') : t('play')}
                  onClick={togglePlay}
                  className="grid h-8 w-8 flex-none place-items-center rounded-full bg-ink text-app-surface transition-opacity hover:opacity-90"
                >
                  {playing ? <Pause className="h-3 w-3" /> : <Play className="ml-0.5 h-3 w-3" />}
                </button>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 text-[10.5px] text-ink-faint">
                    <AudioLines className="h-3 w-3 flex-none" />
                    <span className="truncate">{t('previewResult')}</span>
                  </div>
                  <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                    <div
                      className="h-full rounded-full bg-info transition-[width]"
                      style={{ width: `${Math.max(0, Math.min(100, playhead * 100))}%` }}
                    />
                  </div>
                </div>
                <span className="num flex-none text-[10.5px] tabular-nums text-ink-muted">
                  {fmtTime(playhead * previewDuration)} / {fmtTime(previewDuration)}
                </span>
              </div>
              <p className="mt-2 line-clamp-2 text-[11px] leading-5 text-ink-muted">{result.text}</p>
            </div>
          )}

          {error && <p className="text-[11px] leading-5 text-bad">{error}</p>}

          <audio
            ref={audioRef}
            className="hidden"
            src={result && voice ? ttsApi.previewAudioUrl(voice.id, stamp) : undefined}
            onLoadedMetadata={() => {
              const audio = audioRef.current
              if (audio && Number.isFinite(audio.duration)) setAudioTotal(audio.duration)
            }}
            onTimeUpdate={() => {
              const audio = audioRef.current
              const total = audioTotal || result?.duration || 0
              if (!audio || !total) return
              setPlayhead(Math.min(1, audio.currentTime / total))
            }}
            onEnded={() => {
              setPlaying(false)
              setPlayhead(0)
            }}
          />
        </div>

        <DialogFooter className="items-center">
          <span
            className={cn(
              'mr-auto min-w-0 text-[10.5px] leading-5',
              blocked ? 'text-warn' : 'text-ink-muted',
            )}
          >
            {t('previewNoTask')}
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={previewMutation.isPending}
            onClick={() => handleOpenChange(false)}
          >
            {t('previewClose')}
          </Button>
          <Button size="sm" disabled={!canSubmit} onClick={() => previewMutation.mutate()}>
            {previewMutation.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />}
            {result ? t('previewAgain') : t('previewGenerate')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
