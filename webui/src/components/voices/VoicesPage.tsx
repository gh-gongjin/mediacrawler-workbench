import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  AudioLines,
  BookOpen,
  Download,
  Film,
  GitCompare,
  Loader2,
  Mic,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Scissors,
  Search,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  X,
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
import { TtsPronunciationDialog } from '@/components/library/tts/TtsPronunciationDialog'
import { TtsVoiceDialog } from '@/components/library/tts/TtsVoiceDialog'
import { VoiceCompareDialog } from '@/components/voices/VoiceCompareDialog'
import { VoiceDesignDialog } from '@/components/voices/VoiceDesignDialog'
import { VoiceDubDialog } from '@/components/voices/VoiceDubDialog'
import { VideoDubDialog } from '@/components/voices/VideoDubDialog'
import { VoiceEngineDialog } from '@/components/voices/VoiceEngineDialog'
import { VoicePreviewDialog } from '@/components/voices/VoicePreviewDialog'
import { VoiceWaveform } from '@/components/voices/VoiceWaveform'
import { ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import { useVoiceDubHandoffStore } from '@/store/voiceDubHandoffStore'
import type { TtsVoice } from '@/types/tts'

interface Draft {
  name: string
  prompt: string
  tags: string[]
  defaultSpeed: number
  defaultInstruct: string
}

const TAG_PRESETS = ['男声', '女声', '口播', '解说', '旁白', '剧情']
const INSTRUCT_PRESETS = ['自然口播', '开心兴奋', '温柔旁白', '低沉悬疑']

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
  const statusQuery = useQuery({
    queryKey: ['tts', 'status'],
    queryFn: async () => (await ttsApi.status()).data,
    staleTime: 15000,
    refetchInterval: (query) => {
      const data = query.state.data
      const busy =
        data?.runtime.download.status === 'downloading' ||
        data?.models.download.status === 'downloading'
      return busy ? 1500 : false
    },
  })
  const runtimeReady = Boolean(statusQuery.data?.runtime.ready)
  const modelsReady = Boolean(statusQuery.data?.models.ready)
  const activeProvider = statusQuery.data?.active_provider || 'cosyvoice3'
  const isExternal = activeProvider !== 'cosyvoice3'
  const externalMeta = statusQuery.data?.engines?.find((item) => item.id === activeProvider)
  const externalReady = Boolean(statusQuery.data?.external_ready)
  const engineReady = isExternal ? externalReady : runtimeReady && modelsReady
  const engineStatusLabel = isExternal
    ? externalReady
      ? `${externalMeta?.name || activeProvider} 已就绪`
      : `${externalMeta?.name || activeProvider} 待配置 · 点击设置`
    : engineReady
      ? 'CosyVoice3 已就绪'
      : !runtimeReady && modelsReady
        ? '语音引擎未安装（模型已就绪）· 点击安装'
        : runtimeReady && !modelsReady
          ? '模型权重未下载 · 点击下载'
          : '引擎与模型未就绪 · 点击安装'
  const voices = useMemo(() => voicesQuery.data ?? [], [voicesQuery.data])

  const [selectedId, setSelectedId] = useState('')
  const [query, setQuery] = useState('')
  const [qualityFilter, setQualityFilter] = useState<'all' | 'good' | 'improve'>('all')
  const [tagFilter, setTagFilter] = useState('')
  const [tagInput, setTagInput] = useState('')
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [createOpen, setCreateOpen] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [dubOpen, setDubOpen] = useState(false)
  const [dubInitial, setDubInitial] = useState<{ title?: string; text?: string }>({})
  const [dictOpen, setDictOpen] = useState(false)
  const [compareOpen, setCompareOpen] = useState(false)
  const [designOpen, setDesignOpen] = useState(false)
  const [videoDubOpen, setVideoDubOpen] = useState(false)
  const [engineOpen, setEngineOpen] = useState(false)
  const [pendingDelete, setPendingDelete] = useState<TtsVoice | null>(null)
  const [deleteError, setDeleteError] = useState('')
  const [playingId, setPlayingId] = useState('')
  const [playhead, setPlayhead] = useState(0)
  const [audioTotal, setAudioTotal] = useState(0)
  const [trimOpen, setTrimOpen] = useState(false)
  const [trimStart, setTrimStart] = useState(0)
  const [trimEnd, setTrimEnd] = useState(10)
  const [denoiseOpt, setDenoiseOpt] = useState(false)
  const [audioStamp, setAudioStamp] = useState(0)

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const pendingSeek = useRef<number | null>(null)
  const selectionEndRef = useRef<number | null>(null)
  const importInputRef = useRef<HTMLInputElement | null>(null)

  const allTags = useMemo(() => {
    const set = new Set<string>()
    for (const voice of voices) {
      for (const tag of voice.tags ?? []) {
        if (tag) set.add(tag)
      }
    }
    return Array.from(set)
  }, [voices])

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    return voices.filter((voice) => {
      if (qualityFilter === 'good' && voice.quality?.level !== 'good') return false
      if (
        qualityFilter === 'improve' &&
        (!voice.quality || voice.quality.level === 'good')
      ) {
        return false
      }
      if (tagFilter && !(voice.tags ?? []).includes(tagFilter)) return false
      if (keyword) {
        const hay = `${voice.name} ${(voice.tags ?? []).join(' ')}`.toLowerCase()
        if (!hay.includes(keyword)) return false
      }
      return true
    })
  }, [voices, query, qualityFilter, tagFilter])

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

  useEffect(() => {
    if (voices.length === 0) return
    const pending = useVoiceDubHandoffStore.getState().consume()
    if (!pending) return
    if (!selectedId) setSelectedId(voices[0].id)
    setDubInitial({ title: pending.title, text: pending.text })
    setDubOpen(true)
  }, [voices, selectedId])

  const selected = voices.find((voice) => voice.id === selectedId) ?? null
  const waveformQuery = useQuery({
    queryKey: ['tts', 'waveform', selectedId],
    queryFn: async () => (await ttsApi.voiceWaveform(selectedId)).data,
    enabled: Boolean(selectedId),
    staleTime: 60000,
  })
  const draft = selected
    ? drafts[selected.id] ?? {
        name: selected.name,
        prompt: selected.prompt_text,
        tags: selected.tags ?? [],
        defaultSpeed: selected.default_speed ?? 1.0,
        defaultInstruct: selected.default_instruct ?? '',
      }
    : null
  const dirty = Boolean(
    selected &&
      draft &&
      (draft.name !== selected.name ||
        draft.prompt !== selected.prompt_text ||
        draft.tags.join('\u0000') !== (selected.tags ?? []).join('\u0000') ||
        draft.defaultSpeed !== (selected.default_speed ?? 1.0) ||
        draft.defaultInstruct !== (selected.default_instruct ?? '')),
  )

  useEffect(() => {
    const hasDrafts = Object.keys(drafts).length > 0
    if (!hasDrafts) return
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [drafts])

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['tts', 'voices'] })
    void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
  }

  const saveMutation = useMutation({
    mutationFn: async (payload: { id: string; draft: Draft }) =>
      ttsApi.updateVoice(payload.id, {
        name: payload.draft.name.trim(),
        prompt_text: payload.draft.prompt.trim(),
        tags: payload.draft.tags,
        default_speed: payload.draft.defaultSpeed,
        default_instruct: payload.draft.defaultInstruct.trim(),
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
        const base = current[voiceId] ?? {
          name: voice.name,
          prompt: voice.prompt_text,
          tags: voice.tags ?? [],
          defaultSpeed: voice.default_speed ?? 1.0,
          defaultInstruct: voice.default_instruct ?? '',
        }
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

  const optimizeMutation = useMutation({
    mutationFn: async (payload: {
      voiceId: string
      start?: number
      end?: number
      trim_silence?: boolean
      normalize?: boolean
      denoise?: boolean
    }) =>
      (
        await ttsApi.optimizeVoice(payload.voiceId, {
          start: payload.start,
          end: payload.end,
          trim_silence: payload.trim_silence ?? true,
          normalize: payload.normalize ?? true,
          denoise: payload.denoise ?? false,
        })
      ).data,
    onSuccess: (updated, vars) => {
      if (playingId === updated.id) stopPlayback()
      setAudioStamp(Date.now())
      setTrimOpen(false)
      queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], (current) =>
        current?.map((voice) => (voice.id === updated.id ? updated : voice)),
      )
      void queryClient.invalidateQueries({ queryKey: ['tts', 'waveform', updated.id] })
      invalidate()
      if (vars.start !== undefined || vars.end !== undefined) {
        toast.success('参考音频已裁剪，建议点击「重新识别」同步参考文本')
      } else {
        toast.success('参考音频已优化并更新质检结果')
      }
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  const restoreMutation = useMutation({
    mutationFn: async (voiceId: string) => (await ttsApi.restoreVoice(voiceId)).data,
    onSuccess: (updated) => {
      if (playingId === updated.id) stopPlayback()
      setAudioStamp(Date.now())
      queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], (current) =>
        current?.map((voice) => (voice.id === updated.id ? updated : voice)),
      )
      void queryClient.invalidateQueries({ queryKey: ['tts', 'waveform', updated.id] })
      invalidate()
      toast.success('已还原原始参考音频')
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  const importMutation = useMutation({
    mutationFn: async (file: File) => (await ttsApi.importVoice(file)).data,
    onSuccess: (voice) => {
      setQuery('')
      queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], (current) => [
        ...(current ?? []),
        voice,
      ])
      setSelectedId(voice.id)
      invalidate()
      toast.success(`已导入音色「${voice.name}」`)
    },
    onError: (error) => toast.error(getApiErrorMessage(error)),
  })

  const restoreBuiltinsMutation = useMutation({
    mutationFn: async () => (await ttsApi.restoreBuiltins()).data.voices,
    onSuccess: (list) => {
      queryClient.setQueryData<TtsVoice[]>(['tts', 'voices'], list)
      if (!selectedId && list.length > 0) setSelectedId(list[0].id)
      invalidate()
      toast.success('已恢复内置风格音色')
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
        tags: current[selected.id]?.tags ?? (selected.tags ?? []),
        defaultSpeed: current[selected.id]?.defaultSpeed ?? (selected.default_speed ?? 1.0),
        defaultInstruct: current[selected.id]?.defaultInstruct ?? (selected.default_instruct ?? ''),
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
    selectionEndRef.current = null
    setPlayingId('')
    setPlayhead(0)
    setAudioTotal(0)
  }

  const startPlayback = (voice: TtsVoice, ratio = 0, selectionEnd: number | null = null) => {
    const audio = audioRef.current
    if (!audio) return
    setPlayingId(voice.id)
    setPlayhead(ratio)
    setAudioTotal(0)
    pendingSeek.current = ratio
    selectionEndRef.current = selectionEnd
    const baseUrl = ttsApi.fileUrl(voice.ref_path)
    audio.src = audioStamp ? `${baseUrl}&v=${audioStamp}` : baseUrl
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
    if (selectionEndRef.current !== null && audio.currentTime >= selectionEndRef.current) {
      stopPlayback()
      return
    }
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

  const sourceLabel = (voice: TtsVoice) => {
    if (voice.source === 'builtin') return '系统内置'
    if (voice.source === 'import') return '导入'
    return voice.source === 'material' ? t('sourceMaterial') : t('sourceUpload')
  }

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
            {statusQuery.data && (
              <button
                type="button"
                onClick={() => setEngineOpen(true)}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] transition-opacity hover:opacity-85',
                  engineReady
                    ? 'border-good/30 bg-good-soft/40 text-good'
                    : 'border-warn/30 bg-warn-soft/50 text-warn',
                )}
              >
                <i
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    engineReady ? 'bg-good' : 'bg-warn',
                  )}
                />
                {engineStatusLabel}
              </button>
            )}
            <Button variant="outline" size="sm" onClick={() => setDesignOpen(true)}>
              <Sparkles />
              文本捏音色
            </Button>
            <Button variant="outline" size="sm" onClick={() => setVideoDubOpen(true)}>
              <Film />
              视频译制
            </Button>
            <Button variant="outline" size="sm" onClick={() => setCompareOpen(true)}>
              <GitCompare />
              对比试听
            </Button>
            <Button variant="outline" size="sm" onClick={() => setDictOpen(true)}>
              <BookOpen />
              发音词典
            </Button>
            <input
              ref={importInputRef}
              type="file"
              accept=".zip,application/zip"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file) importMutation.mutate(file)
              }}
            />
            <Button
              variant="outline"
              size="sm"
              disabled={restoreBuiltinsMutation.isPending}
              onClick={() => restoreBuiltinsMutation.mutate()}
              title="恢复系统内置的常用风格音色"
            >
              {restoreBuiltinsMutation.isPending ? (
                <Loader2 className="animate-spin" />
              ) : (
                <Sparkles />
              )}
              恢复内置
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={importMutation.isPending}
              onClick={() => importInputRef.current?.click()}
            >
              {importMutation.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
              导入音色
            </Button>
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
            <div className="mt-4 flex items-center gap-2">
              <Button size="sm" onClick={() => setCreateOpen(true)}>
                <Plus />
                {t('createFirst')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={restoreBuiltinsMutation.isPending}
                onClick={() => restoreBuiltinsMutation.mutate()}
              >
                {restoreBuiltinsMutation.isPending ? (
                  <Loader2 className="animate-spin" />
                ) : (
                  <Sparkles />
                )}
                恢复内置音色
              </Button>
            </div>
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

              <div className="flex flex-wrap gap-1 border-b border-line px-2.5 py-2">
                {(
                  [
                    { key: 'all', label: '全部' },
                    { key: 'good', label: '优质' },
                    { key: 'improve', label: '待优化' },
                  ] as const
                ).map((chip) => (
                  <button
                    key={chip.key}
                    type="button"
                    onClick={() => setQualityFilter(chip.key)}
                    className={cn(
                      'rounded-full border px-2 py-[1px] text-[10.5px] transition-colors',
                      qualityFilter === chip.key
                        ? 'border-ink bg-ink text-app-surface'
                        : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                    )}
                  >
                    {chip.label}
                  </button>
                ))}
                {allTags.map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    onClick={() => setTagFilter((prev) => (prev === tag ? '' : tag))}
                    className={cn(
                      'rounded-full border px-2 py-[1px] text-[10.5px] transition-colors',
                      tagFilter === tag
                        ? 'border-info bg-info/15 text-info'
                        : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong',
                    )}
                  >
                    #{tag}
                  </button>
                ))}
              </div>

              <div className="flex max-h-[calc(100vh-295px)] flex-col gap-0.5 overflow-y-auto p-1.5">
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
                          selection={trimOpen ? [trimStart, trimEnd] : null}
                          onSelectionChange={
                            trimOpen
                              ? ([s, e]) => {
                                  setTrimStart(s)
                                  setTrimEnd(e)
                                }
                              : undefined
                          }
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
                          <label className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] text-ink-secondary">
                            <input
                              type="checkbox"
                              checked={denoiseOpt}
                              onChange={(e) => setDenoiseOpt(e.target.checked)}
                              className="h-3 w-3 accent-ink"
                            />
                            降噪
                          </label>
                          <button
                            type="button"
                            disabled={optimizeMutation.isPending}
                            onClick={() =>
                              optimizeMutation.mutate({
                                voiceId: selected.id,
                                trim_silence: true,
                                normalize: true,
                                denoise: denoiseOpt,
                              })
                            }
                            className="inline-flex items-center gap-1 text-[10.5px] text-info transition-colors hover:underline disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {optimizeMutation.isPending ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Wand2 className="h-3 w-3" />
                            )}
                            一键净化
                          </button>
                          {selected.has_original && (
                            <button
                              type="button"
                              disabled={restoreMutation.isPending}
                              onClick={() => restoreMutation.mutate(selected.id)}
                              className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              <RotateCcw className="h-3 w-3" />
                              还原原音
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setTrimStart(0)
                              setTrimEnd(Number(selected.duration.toFixed(1)))
                              setTrimOpen((v) => !v)
                            }}
                            className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink"
                          >
                            <Scissors className="h-3 w-3" />
                            区间裁剪
                          </button>
                        </div>
                        {trimOpen && (
                          <div className="mt-2 flex flex-wrap items-center gap-2 rounded border border-line bg-app-surface px-2.5 py-2 text-[11px]">
                            <span className="text-ink-muted">起止(秒):</span>
                            <input
                              type="number"
                              min={0}
                              max={Math.max(0, selected.duration - 3)}
                              step={0.1}
                              value={trimStart}
                              onChange={(e) => setTrimStart(Math.max(0, Number(e.target.value) || 0))}
                              className="h-6 w-16 rounded border border-line bg-app-surface-2 px-1.5 text-[11px] text-ink"
                            />
                            <span className="text-ink-faint">–</span>
                            <input
                              type="number"
                              min={3}
                              max={selected.duration}
                              step={0.1}
                              value={trimEnd}
                              onChange={(e) =>
                                setTrimEnd(Math.min(selected.duration, Number(e.target.value) || selected.duration))
                              }
                              className="h-6 w-16 rounded border border-line bg-app-surface-2 px-1.5 text-[11px] text-ink"
                            />
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              className="ml-auto h-6 gap-1 px-2 text-[11px]"
                              disabled={trimEnd - trimStart < 0.5}
                              onClick={() => {
                                const total = Math.max(0.1, totalSeconds || selected.duration)
                                startPlayback(selected, Math.min(1, trimStart / total), trimEnd)
                              }}
                            >
                              <Play className="h-2.5 w-2.5" />
                              试听选区
                            </Button>
                            <Button
                              size="sm"
                              className="h-6 px-2.5 text-[11px]"
                              disabled={optimizeMutation.isPending || trimEnd - trimStart < 3}
                              onClick={() =>
                                optimizeMutation.mutate({
                                  voiceId: selected.id,
                                  start: trimStart,
                                  end: trimEnd,
                                  trim_silence: false,
                                  normalize: false,
                                })
                              }
                            >
                              应用裁剪
                            </Button>
                          </div>
                        )}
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

                    <div className="flex flex-col gap-2 rounded-lg border border-line bg-app-surface-2 px-3.5 py-2.5">
                      <div className="flex items-center justify-between text-[11.5px] font-semibold text-ink-secondary">
                        <span>默认合成预设</span>
                        <span className="text-[10.5px] font-normal text-ink-faint">
                          试听与配音时自动带入
                        </span>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className="flex-none text-[11px] text-ink-muted">默认语速</span>
                        <input
                          type="range"
                          min={0.5}
                          max={2.0}
                          step={0.1}
                          value={draft.defaultSpeed}
                          onChange={(e) => updateDraft({ defaultSpeed: Number(e.target.value) })}
                          className="h-1 flex-1 accent-ink"
                        />
                        <span className="num w-10 text-right font-mono text-[11px] text-ink-muted">
                          {draft.defaultSpeed.toFixed(1)}×
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <input
                          value={draft.defaultInstruct}
                          maxLength={200}
                          placeholder="默认语气指令（可选），如：自然口播、温柔旁白"
                          onChange={(e) => updateDraft({ defaultInstruct: e.target.value })}
                          className="h-7 min-w-[200px] flex-1 rounded border border-line bg-app-surface px-2 text-[11.5px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
                        />
                        {INSTRUCT_PRESETS.map((preset) => (
                          <button
                            key={preset}
                            type="button"
                            onClick={() =>
                              updateDraft({
                                defaultInstruct: draft.defaultInstruct === preset ? '' : preset,
                              })
                            }
                            className={cn(
                              'rounded border px-1.5 py-[2px] text-[10px] transition-colors',
                              draft.defaultInstruct === preset
                                ? 'border-ink bg-ink text-app-surface'
                                : 'border-line bg-app-surface text-ink-muted hover:border-line-strong',
                            )}
                          >
                            {preset}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="flex flex-col gap-1.5">
                      <div className="flex items-center justify-between text-[11.5px] font-semibold text-ink-secondary">
                        <span>音色标签</span>
                        <div className="flex flex-wrap gap-1 font-normal">
                          {TAG_PRESETS.map((preset) => {
                            const has = draft.tags.includes(preset)
                            return (
                              <button
                                key={preset}
                                type="button"
                                onClick={() =>
                                  updateDraft({
                                    tags: has
                                      ? draft.tags.filter((x) => x !== preset)
                                      : [...draft.tags, preset].slice(0, 8),
                                  })
                                }
                                className={cn(
                                  'rounded border px-1.5 py-[1px] text-[10px] transition-colors',
                                  has
                                    ? 'border-ink bg-ink text-app-surface'
                                    : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong',
                                )}
                              >
                                {preset}
                              </button>
                            )
                          })}
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {draft.tags.map((tag) => (
                          <span
                            key={tag}
                            className="inline-flex items-center gap-1 rounded-md border border-line bg-app-surface-2 px-2 py-0.5 text-[11px] text-ink"
                          >
                            #{tag}
                            <button
                              type="button"
                              onClick={() =>
                                updateDraft({ tags: draft.tags.filter((x) => x !== tag) })
                              }
                              className="text-ink-faint hover:text-bad"
                            >
                              <X className="h-2.5 w-2.5" />
                            </button>
                          </span>
                        ))}
                        {draft.tags.length < 8 && (
                          <input
                            value={tagInput}
                            maxLength={16}
                            placeholder="输入自定义标签后回车"
                            onChange={(e) => setTagInput(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key !== 'Enter') return
                              e.preventDefault()
                              const clean = tagInput.trim()
                              if (!clean || draft.tags.includes(clean)) return
                              updateDraft({ tags: [...draft.tags, clean].slice(0, 8) })
                              setTagInput('')
                            }}
                            className="h-6 w-36 rounded border border-line bg-app-surface px-2 text-[11px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
                          />
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-3 rounded-b-xl border-t border-line bg-app-surface-2 px-5 py-2.5">
                    {dirty && (
                      <span className="inline-flex items-center gap-1.5 text-[11px] text-warn">
                        <span className="h-1.5 w-1.5 rounded-full bg-warn" />
                        {t('dirty')}
                      </span>
                    )}
                    <div className="ml-auto flex items-center gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          setDubInitial({})
                          setDubOpen(true)
                        }}
                      >
                        <AudioLines />
                        文本配音
                      </Button>
                      <Button variant="outline" size="sm" onClick={() => setPreviewOpen(true)}>
                        <Sparkles />
                        {t('previewSample')}
                      </Button>
                      <a
                        href={ttsApi.exportVoiceUrl(selected.id)}
                        download={`${selected.name}.zip`}
                        className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-app-surface px-2.5 text-[12px] font-medium text-ink transition-colors hover:border-line-strong hover:bg-app-surface-2"
                      >
                        <Download className="h-3.5 w-3.5" />
                        导出音色
                      </a>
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

      <VoiceDubDialog
        open={dubOpen}
        onOpenChange={setDubOpen}
        voice={selected}
        voices={voices}
        initialTitle={dubInitial.title}
        initialText={dubInitial.text}
      />

      <VoiceCompareDialog
        open={compareOpen}
        onOpenChange={setCompareOpen}
        voices={voices}
      />

      <VoiceDesignDialog
        open={designOpen}
        onOpenChange={setDesignOpen}
        onCreated={(voice) => setSelectedId(voice.id)}
      />

      <VideoDubDialog
        open={videoDubOpen}
        onOpenChange={setVideoDubOpen}
        voices={voices}
        defaultVoiceId={selected?.id ?? ''}
      />

      <VoiceEngineDialog open={engineOpen} onOpenChange={setEngineOpen} />

      <TtsPronunciationDialog
        open={dictOpen}
        onOpenChange={setDictOpen}
        voiceId={selected?.id ?? ''}
        voiceName={selected?.name ?? ''}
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
