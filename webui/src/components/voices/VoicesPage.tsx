import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  AudioLines,
  Loader2,
  Mic,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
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
import { TtsVoiceDialog } from '@/components/library/tts/TtsVoiceDialog'
import { VoicePreviewDialog } from '@/components/voices/VoicePreviewDialog'
import { VoiceWaveform } from '@/components/voices/VoiceWaveform'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { TtsVoice } from '@/types/tts'

interface Draft {
  name: string
  prompt: string
}

function fmtTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) seconds = 0
  const minutes = Math.floor(seconds / 60)
  return `${minutes}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`
}

/** 后端给的是 2026-11-10T09:12:00，界面上只留到分钟 */
function fmtDateTime(value: string): string {
  return (value || '').replace('T', ' ').slice(0, 16)
}

export function VoicesPage() {
  const { t } = useTranslation('voices')
  const queryClient = useQueryClient()

  const voicesQuery = useQuery({
    queryKey: ['tts', 'voices'],
    queryFn: async () => (await ttsApi.voices()).data.voices,
    staleTime: 15000,
  })
  const voices = useMemo(() => voicesQuery.data ?? [], [voicesQuery.data])

  const [selectedId, setSelectedId] = useState('')
  const [query, setQuery] = useState('')
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [createOpen, setCreateOpen] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [pendingDelete, setPendingDelete] = useState<TtsVoice | null>(null)
  const [deleteError, setDeleteError] = useState('')
  const [playingId, setPlayingId] = useState('')
  const [playhead, setPlayhead] = useState(0)
  const [audioTotal, setAudioTotal] = useState(0)

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const pendingSeek = useRef<number | null>(null)

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    if (!keyword) return voices
    return voices.filter((voice) => voice.name.toLowerCase().includes(keyword))
  }, [voices, query])

  useEffect(() => {
    if (voices.length === 0) {
      if (selectedId) setSelectedId('')
      return
    }
    // 搜索把当前音色过滤掉时退到可见的第一条
    if (filtered.length === 0) return
    if (filtered.some((voice) => voice.id === selectedId)) return
    setSelectedId(filtered[0].id)
  }, [voices, filtered, selectedId])

  const selected = voices.find((voice) => voice.id === selectedId) ?? null
  const waveformQuery = useQuery({
    queryKey: ['tts', 'waveform', selectedId],
    queryFn: async () => (await ttsApi.voiceWaveform(selectedId)).data,
    enabled: Boolean(selectedId),
    staleTime: 60000,
  })
  const draft = selected
    ? drafts[selected.id] ?? { name: selected.name, prompt: selected.prompt_text }
    : null
  const dirty = Boolean(
    selected && draft && (draft.name !== selected.name || draft.prompt !== selected.prompt_text),
  )

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['tts', 'voices'] })
    void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
  }

  const saveMutation = useMutation({
    mutationFn: async (payload: { id: string; draft: Draft }) =>
      ttsApi.updateVoice(payload.id, {
        name: payload.draft.name.trim(),
        prompt_text: payload.draft.prompt.trim(),
      }),
    onSuccess: (response, payload) => {
      setDrafts((current) => {
        const next = { ...current }
        delete next[payload.id]
        return next
      })
      queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], (current) =>
        current?.map((voice) => (voice.id === payload.id ? response.data : voice)),
      )
      invalidate()
      toast.success(t('saveSuccess'))
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  const transcribeMutation = useMutation({
    mutationFn: async (voiceId: string) => (await ttsApi.transcribeVoice(voiceId)).data.text,
    onSuccess: (text, voiceId) => {
      setDrafts((current) => {
        const voice = voices.find((item) => item.id === voiceId)
        if (!voice) return current
        const base = current[voiceId] ?? { name: voice.name, prompt: voice.prompt_text }
        return { ...current, [voiceId]: { ...base, prompt: text } }
      })
      toast.success(t('transcribeSuccess'))
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  const qualityMutation = useMutation({
    mutationFn: async (voiceId: string) => (await ttsApi.voiceQuality(voiceId, true)).data,
    onSuccess: (quality, voiceId) => {
      queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], (current) =>
        current?.map((voice) => (voice.id === voiceId ? { ...voice, quality } : voice)),
      )
      invalidate()
      // 分数常常与上次一致，不报一次用户会以为按钮没反应
      toast.success(
        t('quality.rechecked', {
          score: quality.score,
          level: t(`quality.level.${quality.level}`),
        }),
      )
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  const deleteMutation = useMutation({
    mutationFn: async (voiceId: string) => ttsApi.deleteVoice(voiceId),    onSuccess: (_response, voiceId) => {
      setDrafts((current) => {
        const next = { ...current }
        delete next[voiceId]
        return next
      })
      if (playingId === voiceId) stopPlayback()
      const index = voices.findIndex((voice) => voice.id === voiceId)
      const rest = voices.filter((voice) => voice.id !== voiceId)
      const nextVoice = rest[Math.max(0, index - 1)] ?? rest[0]
      setSelectedId(nextVoice?.id ?? '')
      queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], rest)
      setPendingDelete(null)
      invalidate()
      toast.success(t('deletedSuccess'))
    },
    onError: (error) => setDeleteError(getApiErrorMessage(error)),
  })

  const updateDraft = (patch: Partial<Draft>) => {
    if (!selected) return
    setDrafts((current) => ({
      ...current,
      [selected.id]: {
        name: current[selected.id]?.name ?? selected.name,
        prompt: current[selected.id]?.prompt ?? selected.prompt_text,
        ...patch,
      },
    }))
  }

  const selectVoice = (voiceId: string) => {
    if (playingId && playingId !== voiceId) stopPlayback()
    setSelectedId(voiceId)
    setPlayhead(0)
  }

  function stopPlayback() {
    audioRef.current?.pause()
    pendingSeek.current = null
    setPlayingId('')
    setPlayhead(0)
    setAudioTotal(0)
  }

  const startPlayback = (voice: TtsVoice, ratio = 0) => {
    const audio = audioRef.current
    if (!audio) return
    setPlayingId(voice.id)
    setPlayhead(ratio)
    setAudioTotal(0)
    pendingSeek.current = ratio
    audio.src = ttsApi.fileUrl(voice.ref_path)
    audio.play().then(
      () => undefined,
      () => {
        setPlayingId('')
        setPlayhead(0)
      },
    )
  }

  const togglePlay = (voice: TtsVoice) => {
    if (playingId === voice.id) {
      stopPlayback()
      return
    }
    if (selectedId !== voice.id) setSelectedId(voice.id)
    startPlayback(voice, 0)
  }

  const handleLoadedMetadata = () => {
    const audio = audioRef.current
    const ratio = pendingSeek.current
    pendingSeek.current = null
    if (!audio || !Number.isFinite(audio.duration)) return
    setAudioTotal(audio.duration)
    if (ratio === null) return
    audio.currentTime = ratio * audio.duration
    setPlayhead(ratio)
  }

  const handleTimeUpdate = () => {
    const audio = audioRef.current
    if (!audio) return
    const total = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0
    if (!total) return
    setPlayhead(Math.min(1, audio.currentTime / total))
  }

  const handleSeek = (voice: TtsVoice, ratio: number) => {
    const audio = audioRef.current
    if (!audio) return
    if (playingId !== voice.id) {
      if (selectedId !== voice.id) setSelectedId(voice.id)
      startPlayback(voice, ratio)
      return
    }
    const total = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : voice.duration
    audio.currentTime = ratio * Math.max(0.05, total)
    setPlayhead(ratio)
  }

  const handleSave = () => {
    if (!selected || !draft) return
    const name = draft.name.trim()
    if (!name) {
      toast.error(t('nameRequired'))
      return
    }
    if (voices.some((voice) => voice.id !== selected.id && voice.name === name)) {
      toast.error(t('duplicateName'))
      return
    }
    saveMutation.mutate({ id: selected.id, draft })
  }

  const openDelete = () => {
    if (!selected) return
    setDeleteError('')
    setPendingDelete(selected)
  }

  const sourceLabel = (voice: TtsVoice) =>
    voice.source === 'material' ? t('sourceMaterial') : t('sourceUpload')

  const qualityTone = (level: 'good' | 'fair' | 'poor') =>
    level === 'good'
      ? 'bg-good-soft text-good'
      : level === 'poor'
        ? 'bg-bad-soft text-bad'
        : 'bg-warn-soft text-warn'
  const qualityText = (level: 'good' | 'fair' | 'poor') =>
    level === 'good' ? 'text-good' : level === 'poor' ? 'text-bad' : 'text-warn'
  const issueText = (issue: string) => t(`quality.issues.${issue}`)

  const totalSeconds =
    (playingId === selected?.id ? audioTotal : 0) || selected?.duration || 0

  const loading = voicesQuery.isPending
  const failed = voicesQuery.isError
  const empty = !loading && !failed && voices.length === 0

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-5 py-5 lg:px-7 lg:py-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('title')}</h1>
            <p className="mt-1 text-[12px] text-ink-muted">
              {voices.length > 0 ? t('subtitle', { count: voices.length }) : t('subtitleEmpty')}
            </p>
          </div>
          <div className="flex flex-none items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={voicesQuery.isFetching}
              onClick={() => {
                void voicesQuery.refetch()
                if (selectedId) {
                  void queryClient.invalidateQueries({ queryKey: ['tts', 'waveform', selectedId] })
                }
              }}
            >
              <RefreshCw className={cn(voicesQuery.isFetching && 'animate-spin')} />
              {t('refresh')}
            </Button>
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              <Plus />
              {t('create')}
            </Button>
          </div>
        </header>

        {loading && (
          <div className="flex h-[240px] items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('title')}…
          </div>
        )}

        {failed && (
          <div className="mt-4 flex flex-col items-center gap-2 rounded-xl border border-line bg-app-surface px-6 py-14 text-center">
            <span className="text-[13px] font-medium text-ink">{t('loadFailed')}</span>
            <span className="max-w-md text-[12px] leading-5 text-ink-muted">
              {getApiErrorMessage(voicesQuery.error)}
            </span>
            <Button variant="outline" size="sm" className="mt-1" onClick={() => void voicesQuery.refetch()}>
              {t('retry')}
            </Button>
          </div>
        )}

        {empty && (
          <div className="mt-4 flex flex-col items-center rounded-xl border border-line bg-app-surface px-6 py-16 text-center">
            <span className="grid h-[52px] w-[52px] place-items-center rounded-2xl bg-app-surface-3 text-ink-muted">
              <Mic className="h-6 w-6" />
            </span>
            <h2 className="mt-3.5 text-[14px] font-semibold text-ink">{t('emptyTitle')}</h2>
            <p className="mt-1 max-w-[380px] text-[12px] leading-5 text-ink-muted">{t('emptyDesc')}</p>
            <Button size="sm" className="mt-4" onClick={() => setCreateOpen(true)}>
              <Plus />
              {t('createFirst')}
            </Button>
          </div>
        )}

        {!loading && !failed && voices.length > 0 && (
          <div className="mt-4 grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)] lg:items-start">
            <section className="rounded-xl border border-line bg-app-surface shadow-card lg:sticky lg:top-0">
              <div className="flex items-center gap-2 border-b border-line px-2.5 py-2.5">
                <div className="flex h-7 min-w-0 flex-1 items-center gap-1.5 rounded-md border border-line bg-app-surface-2 px-2 focus-within:border-line-strong">
                  <Search className="h-3 w-3 flex-none text-ink-faint" />
                  <input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder={t('searchPlaceholder')}
                    className="min-w-0 flex-1 bg-transparent text-[12px] text-ink outline-none placeholder:text-ink-faint"
                  />
                </div>
                <span className="num flex-none text-[10.5px] text-ink-faint">{filtered.length}</span>
              </div>

              <div className="flex max-h-[calc(100vh-260px)] flex-col gap-0.5 overflow-y-auto p-1.5">
                {filtered.map((voice) => {
                  const active = voice.id === selectedId
                  const playing = playingId === voice.id
                  return (
                    <button
                      key={voice.id}
                      type="button"
                      onClick={() => selectVoice(voice.id)}
                      className={cn(
                        'flex items-center gap-2.5 rounded-lg border px-2 py-2 text-left transition-colors',
                        active
                          ? 'border-info/25 bg-info-soft'
                          : 'border-transparent hover:bg-app-surface-2',
                      )}
                    >
                      <span
                        role="button"
                        tabIndex={0}
                        aria-label={playing ? t('stop') : t('play')}
                        className={cn(
                          'grid h-[26px] w-[26px] flex-none place-items-center rounded-full border bg-app-surface',
                          active
                            ? 'border-info/35 text-info'
                            : 'border-line text-ink-secondary',
                        )}
                        onClick={(event) => {
                          event.stopPropagation()
                          togglePlay(voice)
                        }}
                        onKeyDown={(event) => {
                          if (event.key !== 'Enter' && event.key !== ' ') return
                          event.preventDefault()
                          event.stopPropagation()
                          togglePlay(voice)
                        }}
                      >
                        {playing ? <Pause className="h-2.5 w-2.5" /> : <Play className="h-2.5 w-2.5" />}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12.5px] font-medium text-ink">
                          {voice.name}
                        </span>
                        <span className="num mt-0.5 block truncate text-[10.5px] text-ink-muted">
                          {t('seconds', { duration: voice.duration.toFixed(1) })} ·{' '}
                          {sourceLabel(voice)} · {voice.created_at.slice(5, 10)}
                          {voice.quality && (
                            <span className={cn('ml-1 font-medium', qualityText(voice.quality.level))}>
                              {t('quality.scoreShort', { score: voice.quality.score })}
                            </span>
                          )}
                        </span>
                      </span>
                    </button>
                  )
                })}
                {filtered.length === 0 && (
                  <p className="px-3 py-7 text-center text-[11.5px] text-ink-muted">{t('emptySearch')}</p>
                )}
              </div>
            </section>

            {selected && draft && (
              <section className="min-w-0">
                <div className="rounded-xl border border-line bg-app-surface shadow-card">
                  <div className="border-b border-line px-5 py-3.5">
                    <input
                      value={draft.name}
                      maxLength={40}
                      aria-label={t('namePlaceholder')}
                      onChange={(event) => updateDraft({ name: event.target.value })}
                      className="-ml-1.5 w-full rounded-md border border-transparent bg-transparent px-1.5 py-0.5 text-[15px] font-semibold tracking-tight text-ink outline-none transition-colors hover:border-line focus:border-line-strong focus:bg-app-surface focus:ring-2 focus:ring-ink/10"
                    />
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-ink-muted">
                      <span className="inline-flex h-[17px] items-center rounded-[5px] bg-info-soft px-1.5 text-[10px] font-medium text-info">
                        {t('createdFrom', { source: sourceLabel(selected) })}
                      </span>
                      {selected.quality && (
                        <span
                          className={cn(
                            'inline-flex h-[17px] items-center rounded-[5px] px-1.5 text-[10px] font-medium',
                            qualityTone(selected.quality.level),
                          )}
                          title={selected.quality.issues.map(issueText).join(' · ') || undefined}
                        >
                          {t('quality.badge', {
                            score: selected.quality.score,
                            level: t(`quality.level.${selected.quality.level}`),
                          })}
                        </span>
                      )}
                      <span>{t('createdAt', { time: fmtDateTime(selected.created_at) })}</span>
                      <span className="text-ink-faint">·</span>
                      <span className="num">
                        {t('seconds', { duration: selected.duration.toFixed(1) })}
                      </span>
                      <span className="text-ink-faint">·</span>
                      <span className="num min-w-0 truncate font-mono text-[10.5px]" title={selected.ref_path}>
                        {selected.ref_path}
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-col gap-4 px-5 py-4">
                    <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-3">
                      <div className="flex items-center gap-3">
                        <button
                          type="button"
                          aria-label={playingId === selected.id ? t('stop') : t('play')}
                          onClick={() => togglePlay(selected)}
                          className="grid h-9 w-9 flex-none place-items-center rounded-full bg-ink text-app-surface transition-opacity hover:opacity-90"
                        >
                          {playingId === selected.id ? (
                            <Pause className="h-3.5 w-3.5" />
                          ) : (
                            <Play className="ml-0.5 h-3.5 w-3.5" />
                          )}
                        </button>
                        <VoiceWaveform
                          peaks={waveformQuery.data?.peaks ?? []}
                          duration={totalSeconds || selected.duration}
                          progress={playingId === selected.id ? playhead : 0}
                          active={playingId === selected.id}
                          onSeek={(ratio) => handleSeek(selected, ratio)}
                        />
                        <span className="num flex-none text-[11px] tabular-nums text-ink-muted">
                          {fmtTime(playingId === selected.id ? playhead * totalSeconds : 0)} /{' '}
                          {fmtTime(totalSeconds)}
                        </span>
                      </div>
                      <div className="mt-2 flex justify-between text-[10.5px] text-ink-faint">
                        <span>{t('refCaption')}</span>
                        <span>{t('refHint')}</span>
                      </div>
                    </div>

                    {selected.quality && (
                      <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <span
                            className={cn(
                              'h-1.5 w-1.5 flex-none rounded-full',
                              selected.quality.level === 'good'
                                ? 'bg-good'
                                : selected.quality.level === 'poor'
                                  ? 'bg-bad'
                                  : 'bg-warn',
                            )}
                          />
                          <b className="text-[11.5px] font-semibold text-ink">
                            {t('quality.title')}
                          </b>
                          <span className="num text-[12px] font-semibold text-ink">
                            {selected.quality.score}
                          </span>
                          <span className="text-[10.5px] text-ink-muted">
                            {t(`quality.level.${selected.quality.level}`)}
                          </span>
                          <span className="num ml-auto text-[10px] text-ink-faint">
                            {t('quality.metrics', {
                              peak: selected.quality.peak_dbfs,
                              silence: Math.round(selected.quality.silence_ratio * 100),
                              clip: (selected.quality.clip_ratio * 100).toFixed(2),
                              snr:
                                selected.quality.snr_db === null
                                  ? '—'
                                  : selected.quality.snr_db.toFixed(1),
                            })}
                          </span>
                          <button
                            type="button"
                            disabled={qualityMutation.isPending}
                            onClick={() => qualityMutation.mutate(selected.id)}
                            className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <RefreshCw
                              className={cn(qualityMutation.isPending && 'animate-spin')}
                              style={{ width: 12, height: 12 }}
                            />
                            {qualityMutation.isPending
                              ? t('quality.rechecking')
                              : t('quality.recheck')}
                          </button>
                        </div>
                        {selected.quality.issues.length > 0 ? (
                          <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                            {selected.quality.issues.map(issueText).join(' · ')}
                          </p>
                        ) : (
                          <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                            {t('quality.clean')}
                          </p>
                        )}
                        <p className="mt-1 text-[10px] leading-[1.6] text-ink-faint">
                          {t('quality.hint')}
                        </p>
                      </div>
                    )}

                    <label className="flex flex-col gap-1.5">
                      <span className="flex items-center justify-between text-[11.5px] font-semibold text-ink-secondary">
                        {t('promptLabel')}
                        <span className="flex items-center gap-2.5 text-[10.5px] font-normal text-ink-faint">
                          <button
                            type="button"
                            disabled={transcribeMutation.isPending}
                            onClick={() => transcribeMutation.mutate(selected.id)}
                            className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {transcribeMutation.isPending ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <RefreshCw className="h-3 w-3" />
                            )}
                            {t('transcribe')}
                          </button>
                          <span className="num">{t('counter', { count: draft.prompt.length })}</span>
                        </span>
                      </span>
                      <textarea
                        value={draft.prompt}
                        rows={3}
                        maxLength={2000}
                        placeholder={t('promptPlaceholder')}
                        onChange={(event) => updateDraft({ prompt: event.target.value })}
                        className="w-full resize-none rounded-lg border border-line bg-app-surface px-2.5 py-2 text-[12.5px] leading-6 text-ink placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
                      />
                      <span className="text-[11px] leading-5 text-ink-muted">{t('promptHint')}</span>
                    </label>
                  </div>

                  <div className="flex items-center gap-3 rounded-b-xl border-t border-line bg-app-surface-2 px-5 py-2.5">
                    {dirty && (
                      <span className="inline-flex items-center gap-1.5 text-[11px] text-warn">
                        <span className="h-1.5 w-1.5 rounded-full bg-warn" />
                        {t('dirty')}
                      </span>
                    )}
                    <div className="ml-auto flex items-center gap-2">
                      <Button variant="outline" size="sm" onClick={() => setPreviewOpen(true)}>
                        <Sparkles />
                        {t('previewSample')}
                      </Button>
                      <Button variant="destructive" size="sm" onClick={openDelete}>
                        <Trash2 />
                        {t('delete')}
                      </Button>
                      <Button size="sm" disabled={!dirty || saveMutation.isPending} onClick={handleSave}>
                        {saveMutation.isPending && <Loader2 className="animate-spin" />}
                        {t('save')}
                      </Button>
                    </div>
                  </div>
                </div>
              </section>
            )}
          </div>
        )}
      </div>

      <audio
        ref={audioRef}
        className="hidden"
        onLoadedMetadata={handleLoadedMetadata}
        onTimeUpdate={handleTimeUpdate}
        onEnded={stopPlayback}
      />

      <TtsVoiceDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreated={(voice) => {
          setQuery('')
          queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], (current) => [
            ...(current ?? []),
            voice,
          ])
          setSelectedId(voice.id)
          invalidate()
          toast.success(t('createdSuccess'))
        }}
      />

      <VoicePreviewDialog
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        voice={selected}
        prompt={draft?.prompt ?? ''}
        savedPrompt={selected?.prompt_text ?? ''}
      />

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open && !deleteMutation.isPending) {
            setPendingDelete(null)
            setDeleteError('')
          }
        }}
      >
        <DialogContent className="max-w-[420px]">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <AudioLines className="h-4 w-4 text-ink-secondary" />
              {t('deleteTitle')}
            </DialogTitle>
            <DialogDescription>
              {t('deleteDesc', { name: pendingDelete?.name ?? '' })}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-2">
            <div className="rounded-lg border border-bad/20 bg-bad-soft px-3 py-2.5 text-[11.5px] leading-5 text-bad">
              {t('deleteHint')}
            </div>
            {deleteError && <p className="text-[11px] leading-5 text-bad">{deleteError}</p>}
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              size="sm"
              disabled={deleteMutation.isPending}
              onClick={() => setPendingDelete(null)}
            >
              {t('cancel')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={deleteMutation.isPending}
              onClick={() => pendingDelete && deleteMutation.mutate(pendingDelete.id)}
            >
              {deleteMutation.isPending && <Loader2 className="animate-spin" />}
              {t('confirmDelete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
