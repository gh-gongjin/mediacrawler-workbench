import { useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  AlertTriangle,
  AudioLines,
  BookOpen,
  Check,
  Download,
  History,
  Loader2,
  Mic,
  Pause,
  Pencil,
  Play,
  RotateCcw,
  Sparkles,
  Wand2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ttsApi, textExtractApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { AudioExtractTarget } from '@/types/audioExtract'
import type { TtsFormat, TtsOutput, TtsRuntimeVariant, TtsTask, TtsVoice } from '@/types/tts'
import { Chip, EmptyBlock, ErrorNote, HintBox } from '../mediaOutputs/PanelBits'
import { TtsPronunciationDialog } from './TtsPronunciationDialog'
import { TtsVoiceDialog } from './TtsVoiceDialog'

const SPEEDS = [0.75, 1, 1.25, 1.5]
const MAX_CHARS = 5000
const CHARS_PER_SECOND = 4.2
const MAX_INSTRUCT = 200
/** 语气指令是给中文引擎的原话，预设按界面语言翻译，用户仍可自定义 */
const INSTRUCT_PRESETS = ['', 'instructLight', 'instructCalm', 'instructWarm', 'instructSerious', 'instructExcited'] as const

interface TtsDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 素材库内的相对路径（data/…）；有它才能「从素材填入」并把成品写在源文件旁 */
  path?: string
  target?: AudioExtractTarget
  title?: string
  initialText?: string
  onFinished?: () => void
}

function clock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '00:00'
  const total = Math.floor(seconds)
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}

// 分句只有一两秒，mm:ss 会全显示成 00:00，这里改用带小数的秒
function shortClock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '—'
  return `${seconds.toFixed(1)}s`
}

function estimateText(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} 秒`
  return `${Math.floor(seconds / 60)} 分 ${Math.round(seconds % 60)} 秒`
}

function stemOf(path?: string): string {
  const name = (path || '').split('/').pop() || ''
  const index = name.lastIndexOf('.')
  return index > 0 ? name.slice(0, index) : name
}

export function TtsDialog({
  open,
  onOpenChange,
  path,
  target,
  title,
  initialText,
  onFinished,
}: TtsDialogProps) {
  const { t } = useTranslation('library')
  const queryClient = useQueryClient()

  const [text, setText] = useState(initialText || '')
  const [voiceId, setVoiceId] = useState('')
  const [speed, setSpeed] = useState(1)
  const [format, setFormat] = useState<TtsFormat>('wav')
  const [variant, setVariant] = useState<TtsRuntimeVariant>('cpu')
  const variantTouched = useRef(false)
  const [runTaskId, setRunTaskId] = useState<string | null>(null)
  const [switching, setSwitching] = useState(false)
  const [voiceDialogOpen, setVoiceDialogOpen] = useState(false)
  const [pronDialogOpen, setPronDialogOpen] = useState(false)
  const [instruct, setInstruct] = useState('')
  const [actionError, setActionError] = useState('')
  const [editingSegment, setEditingSegment] = useState<number | null>(null)
  const [segmentDrafts, setSegmentDrafts] = useState<Record<number, string>>({})
  const [regenIndex, setRegenIndex] = useState<number | null>(null)
  // 重读后分片与整条成品都换了内容，播放地址要换一个 query 才不吃旧缓存
  const [regenStamp, setRegenStamp] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [track, setTrack] = useState<{ key: string; label: string } | null>(null)
  const [playPos, setPlayPos] = useState(0)
  const [playDuration, setPlayDuration] = useState(0)
  const [tick, setTick] = useState(0)
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const notifiedRef = useRef('')
  const [expandedOutput, setExpandedOutput] = useState<string | null>(null)

  const statusQuery = useQuery({
    queryKey: ['tts', 'status'],
    queryFn: async () => (await ttsApi.status()).data,
    enabled: open,
    staleTime: 0,
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return false
      const busyDownload =
        data.runtime.download.status === 'downloading' ||
        data.models.download.status === 'downloading'
      const busyTask = data.active_task?.status === 'processing' || data.active_task?.status === 'queued'
      return busyDownload || busyTask ? 800 : false
    },
    refetchIntervalInBackground: true,
  })

  const status = statusQuery.data
  const voices = useMemo(() => status?.voices ?? [], [status?.voices])
  const runtimeReady = Boolean(status?.runtime.ready)
  const modelsReady = Boolean(status?.models.ready)
  const ready = runtimeReady && modelsReady
  // null 表示引擎还没回报能力，先放行；明确 false 才禁用输入
  const instructSupported = status?.instruct !== false
  const gpu = status?.gpu
  const installedVariant = status?.runtime.variant ?? null

  const startSwitch = () => {
    setActionError('')
    variantTouched.current = true
    setVariant(gpu?.cuda && installedVariant !== 'cuda' ? 'cuda' : 'cpu')
    setSwitching(true)
  }

  useEffect(() => {
    if (!open) return
    setActionError('')
    setText(initialText || '')
    setInstruct('')
    setEditingSegment(null)
    setSegmentDrafts({})
    if (status?.active_task) {
      setRunTaskId(status.active_task.id)
    }
    // 只在打开时取初值，避免轮询把用户正在编辑的文字覆盖
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // 刷新后 status 才是第一个知道有任务在跑的，记下来，任务结束后仍停在运行视图
  useEffect(() => {
    if (status?.active_task) setRunTaskId(status.active_task.id)
  }, [status?.active_task])

  useEffect(() => {
    if (open && status && !variantTouched.current) setVariant(gpu?.cuda ? 'cuda' : 'cpu')
  }, [open, status, gpu?.cuda])

  useEffect(() => {
    if (voices.length === 0) {
      if (voiceId) setVoiceId('')
      return
    }
    if (!voices.some((voice) => voice.id === voiceId)) setVoiceId(voices[0].id)
  }, [voices, voiceId])

  const statusMutation = useMutation({
    mutationFn: async (kind: 'install' | 'models') => {
      if (kind === 'install') return (await ttsApi.installRuntime(variant)).data
      return (await ttsApi.downloadModels()).data
    },
    onSuccess: () => {
      setActionError('')
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
    },
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const fillMutation = useMutation({
    mutationFn: async () => {
      if (!target) throw new Error(t('tts.compose.noSource'))
      const response = await textExtractApi.file(target)
      if (!response.data.content?.trim()) throw new Error(t('tts.compose.fillEmpty'))
      return response.data.content
    },
    onSuccess: (content) => {
      setActionError('')
      setText(content.slice(0, MAX_CHARS))
    },
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const generateMutation = useMutation({
    mutationFn: async () => {
      if (!text.trim()) throw new Error(t('tts.compose.textRequired'))
      if (!voiceId) throw new Error(t('tts.compose.voiceRequired'))
      return (
        await ttsApi.generate({
          text: text.trim(),
          voice_id: voiceId,
          speed,
          instruct: instruct.trim() || undefined,
          format,
          source_kind: target?.source_kind ?? null,
          source_ref: target?.source_ref ?? null,
          title: title || '',
        })
      ).data
    },
    onSuccess: (task) => {
      setActionError('')
      setRunTaskId(task.id)
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
    },
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const cancelMutation = useMutation({
    mutationFn: async () => {
      if (!runTaskId) return
      await ttsApi.cancel(runTaskId)
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] }),
    onError: (error) => setActionError(getApiErrorMessage(error)),
  })

  const currentTask: TtsTask | null = useMemo(() => {
    // 刷新后弹窗刚打开时 runTaskId 还是空的，只要有任务在跑就直接进运行视图
    if (status?.active_task) return status.active_task
    if (!runTaskId) return null
    if (status?.task && status.task.id === runTaskId) return status.task
    // 生成刚返回、status 还没刷到时先用 mutation 结果撑住「生成中」
    if (generateMutation.data?.id === runTaskId) return generateMutation.data
    return null
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runTaskId, status, generateMutation.data])

  const running =
    currentTask?.status === 'processing' || currentTask?.status === 'queued'
  const finished =
    currentTask?.status === 'completed' ||
    currentTask?.status === 'failed' ||
    currentTask?.status === 'canceled'
  const showRun = Boolean(currentTask) && (Boolean(running) || Boolean(finished))

  // 结束时最后一次分片可能晚于最后一轮轮询，停表后再补一次刷新，否则分句会少一条
  useEffect(() => {
    if (!finished || !currentTask?.id) return
    void queryClient.invalidateQueries({ queryKey: ['tts', 'segments', currentTask.id] })
  }, [finished, currentTask?.id, queryClient])

  // 本素材已落盘的成品：按文件找回，刷新页面后目录里的 .tts 文件仍会出现在这里
  const materialOutputsQuery = useQuery({
    queryKey: ['tts', 'outputs', target?.source_kind ?? '', target?.source_ref ?? ''],
    queryFn: async () =>
      (await ttsApi.outputs(target!.source_kind, target!.source_ref)).data.outputs,
    enabled: open && Boolean(target?.source_ref) && !showRun,
    staleTime: 0,
  })
  const materialOutputs = target?.source_ref ? materialOutputsQuery.data ?? [] : []

  const segmentQuery = useQuery({
    queryKey: ['tts', 'segments', currentTask?.id],
    queryFn: async () => (await ttsApi.segments(currentTask!.id)).data.segments,
    enabled: open && Boolean(currentTask?.id) && (currentTask?.sentence_done ?? 0) > 0,
    refetchInterval: running ? 1500 : false,
  })
  // 完成态也保留分片：可以逐句试听、改字后只重读这一句
  const segments = segmentQuery.data ?? []

  const regenMutation = useMutation({
    mutationFn: async (payload: { index: number; text: string }) => {
      if (!currentTask) throw new Error(t('tts.run.segmentNoTask'))
      return (await ttsApi.regenerateSegment(currentTask.id, payload.index, payload.text)).data
    },
    onMutate: (payload) => {
      setRegenIndex(payload.index)
      setActionError('')
    },
    onSuccess: (task) => {
      setEditingSegment(null)
      setSegmentDrafts({})
      setRegenStamp(Date.now())
      void queryClient.invalidateQueries({ queryKey: ['tts', 'segments', task.id] })
      void queryClient.invalidateQueries({ queryKey: ['tts', 'status'] })
      void queryClient.invalidateQueries({ queryKey: ['tts', 'outputs'] })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    },
    onError: (error) => setActionError(getApiErrorMessage(error)),
    onSettled: () => setRegenIndex(null),
  })

  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => setTick((value) => value + 1), 1000)
    return () => window.clearInterval(timer)
  }, [running])

  useEffect(() => {
    if (!currentTask || currentTask.status !== 'completed') return
    if (notifiedRef.current === currentTask.id) return
    notifiedRef.current = currentTask.id
    onFinished?.()
    void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    void queryClient.invalidateQueries({ queryKey: ['tts', 'outputs'] })
  }, [currentTask, onFinished, queryClient])

  const selectedVoice: TtsVoice | undefined = voices.find((voice) => voice.id === voiceId)
  const outputName = path ? `${stemOf(path)}.tts.${format}` : `data/tts/*.${format}`
  /** 重读后文件内容变了，换个 query 让浏览器重新拉 */
  const bust = (url: string) => (regenStamp ? `${url}?v=${regenStamp}` : url)

  /** 同一条音频再点就是暂停/继续，换一条才重新加载 */
  const play = (key: string, url: string, label = '') => {
    const audio = audioRef.current
    if (!audio) return
    if (track?.key === key) {
      if (playing) {
        audio.pause()
        return
      }
      if (audio.ended) audio.currentTime = 0
      void audio.play().catch(() => setPlaying(false))
      return
    }
    setTrack({ key, label })
    setPlayPos(0)
    setPlayDuration(0)
    audio.src = url
    void audio.play().catch(() => setPlaying(false))
  }

  const isPlaying = (key: string) => playing && track?.key === key

  const togglePlayback = () => {
    const audio = audioRef.current
    if (!audio || !track) return
    if (playing) {
      audio.pause()
      return
    }
    if (audio.ended) audio.currentTime = 0
    void audio.play().catch(() => setPlaying(false))
  }

  const seekPlayback = (event: ReactMouseEvent<HTMLDivElement>) => {
    const audio = audioRef.current
    if (!audio || !Number.isFinite(audio.duration) || audio.duration <= 0) return
    const rect = event.currentTarget.getBoundingClientRect()
    if (rect.width <= 0) return
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
    audio.currentTime = ratio * audio.duration
    setPlayPos(audio.currentTime)
  }

  // 没有素材来源（纯文本合成）时才退回全局最近一条成品
  const lastTask = useMemo(() => {
    if (target?.source_ref) return null
    const task = status?.task
    if (!task || runTaskId || !task.output_path) return null
    if (task.status === 'queued' || task.status === 'processing') return null
    if ((task.output_size ?? 0) <= 0) return null
    return task
  }, [status?.task, target?.source_ref, runTaskId])

  const stamp = (value: string) => (value ? value.replace('T', ' ').slice(5, 16) : '')

  const outputMeta = (item: TtsOutput) =>
    [
      clock(item.duration),
      formatBytes(item.size),
      stamp(item.created_at),
      item.voice_name ? t('mediaOutputs.tts.voice', { name: item.voice_name }) : '',
    ]
      .filter(Boolean)
      .join(' · ')

  const renderOutput = (item: TtsOutput) => {
    const key = `task:${item.task_id}`
    const openHistory = expandedOutput === item.task_id
    return (
      <div
        key={item.task_id}
        className={cn(
          'rounded-[10px] border transition-colors',
          isPlaying(key) ? 'border-ink bg-app-surface-2' : 'border-line bg-app-surface',
        )}
      >
        <div className="flex items-center gap-2.5 px-2.5 py-2">
          <span className="grid h-8 w-8 flex-none place-items-center rounded-lg bg-app-surface-3 text-ink-secondary">
            <AudioLines className="h-3.5 w-3.5" />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[12px] font-medium text-ink">{item.name}</span>
            <span className="num block truncate text-[10.5px] text-ink-muted">
              {outputMeta(item)}
            </span>
          </span>
          {item.history.length > 0 && (
            <button
              type="button"
              className="inline-flex h-7 flex-none items-center gap-1 rounded-md px-1.5 text-[10.5px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
              onClick={() => setExpandedOutput(openHistory ? null : item.task_id)}
            >
              <History className="h-3 w-3" />
              {t('mediaOutputs.tts.history', { count: item.history.length })}
            </button>
          )}
          <Button
            variant="outline"
            size="sm"
            className="h-7 gap-1 px-2 text-[11px]"
            onClick={() => play(key, ttsApi.audioUrl(item.task_id), item.name)}
          >
            {isPlaying(key) ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
            {t('tts.run.listen')}
          </Button>
          <Button variant="ghost" size="sm" className="h-7 gap-1 px-2 text-[11px]" asChild>
            <a href={`${ttsApi.audioUrl(item.task_id)}?download=1`} download>
              <Download className="h-3 w-3" />
              {t('tts.run.export')}
            </a>
          </Button>
        </div>
        {openHistory && (
          <ul className="border-t border-line bg-app-surface-2 px-2.5 py-1.5">
            {item.history.map((attempt) => (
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
                  {attempt.status === 'completed'
                    ? t('mediaOutputs.tts.statusDone')
                    : attempt.status === 'canceled'
                      ? t('mediaOutputs.tts.statusCanceled')
                      : t('mediaOutputs.tts.statusFailed')}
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

  const elapsed = useMemo(() => {
    if (!currentTask || !running) return 0
    const started = Date.parse(currentTask.created_at)
    if (!Number.isFinite(started)) return 0
    return Math.max(0, (Date.now() - started) / 1000)
    // tick 只是为了让进度时间每秒重算
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentTask, running, tick])

  const eta = useMemo(() => {
    const progress = currentTask?.progress ?? 0
    if (!running || progress < 3) return 0
    return (elapsed / progress) * (100 - progress)
  }, [running, currentTask?.progress, elapsed])

  const sentences = currentTask?.sentence_total ?? 0
  const doneCount = currentTask?.sentence_done ?? 0
  const currentIndex = Math.min(sentences || 1, doneCount + 1)
  const runTitle = currentTask
    ? currentTask.status === 'completed'
      ? t('tts.run.completedTitle', { count: sentences })
      : currentTask.status === 'failed'
        ? t('tts.run.failedTitle')
        : currentTask.status === 'canceled'
          ? t('tts.run.canceledTitle')
          : t('tts.run.progressTitle', {
              index: currentIndex,
              count: Math.max(1, sentences),
            })
    : ''

  const resetToCompose = () => {
    setRunTaskId(null)
    setActionError('')
  }

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      const audio = audioRef.current
      if (audio) {
        audio.pause()
        audio.currentTime = 0
      }
      setPlaying(false)
      setTrack(null)
      setPlayPos(0)
      setPlayDuration(0)
      setExpandedOutput(null)
      // 关掉就回到编辑态；任务还在跑的话，下次打开会由 active_task 重新进入运行视图
      setRunTaskId(null)
    }
    onOpenChange(next)
  }

  const estimate = estimateText((text.trim().length || 0) / CHARS_PER_SECOND)
  const busyInstall = statusMutation.isPending
  const runtimeDownload = status?.runtime.download
  const modelsDownload = status?.models.download

  useEffect(() => {
    if (!switching) return
    if (status?.runtime.ready && status.runtime.variant === variant) setSwitching(false)
  }, [switching, status?.runtime.ready, status?.runtime.variant, variant])

  return (
    <>
      <audio
        ref={audioRef}
        className="hidden"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => {
          setPlaying(false)
          setPlayPos(0)
        }}
        onLoadedMetadata={() => {
          const audio = audioRef.current
          if (audio && Number.isFinite(audio.duration)) setPlayDuration(audio.duration)
        }}
        onTimeUpdate={() => {
          const audio = audioRef.current
          if (!audio) return
          setPlayPos(audio.currentTime)
          if (Number.isFinite(audio.duration)) setPlayDuration(audio.duration)
        }}
      />
      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent
          className="flex w-full max-w-[640px] flex-col gap-0 overflow-hidden p-0"
          hideCloseButton
        >
          <DialogHeader className="flex-row items-start justify-between gap-3 border-b border-line px-5 py-3.5">
            <div className="min-w-0">
              <DialogTitle className="flex items-center gap-2 text-[15px]">
                <Sparkles className="h-4 w-4 text-ink-secondary" />
                {t('tts.title')}
              </DialogTitle>
              <DialogDescription className="mt-0.5 truncate text-[11.5px] text-ink-secondary">
                {t('tts.subtitle')}
              </DialogDescription>
            </div>
            <button
              type="button"
              aria-label={t('tts.close')}
              onClick={() => handleOpenChange(false)}
              className="rounded-md p-1 text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
            >
              <X className="h-4 w-4" />
            </button>
          </DialogHeader>

          <div className="flex max-h-[min(560px,68vh)] flex-col gap-3 overflow-y-auto px-5 pb-4 pt-3.5">
            {statusQuery.isLoading && (
              <div className="flex items-center gap-2 py-6 text-[12px] text-ink-muted">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {t('tts.loading')}
              </div>
            )}

            {statusQuery.isError && (
              <ErrorNote>{getApiErrorMessage(statusQuery.error)}</ErrorNote>
            )}

            {status && runtimeReady && switching && (
              <section className="flex flex-col gap-3">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="text-[12px] font-semibold text-ink">
                    {t('tts.install.switchTitle')}
                  </span>
                  <span className="min-w-0 truncate text-[10.5px] text-ink-muted">
                    {status.runtime.device}
                  </span>
                </div>
                <p className="text-[10.5px] leading-5 text-ink-muted">
                  {t('tts.install.switchHint')}
                </p>

                {runtimeDownload?.status === 'downloading' ? (
                  <DownloadRow
                    label={t('tts.install.switchingRuntime', {
                      variant: variant === 'cuda' ? 'CUDA' : 'CPU',
                    })}
                    progress={runtimeDownload.progress}
                    bytes={runtimeDownload.bytes}
                    expected={runtimeDownload.expected_bytes}
                    note={t('tts.install.canClose')}
                  />
                ) : (
                  <>
                    <div className="grid grid-cols-2 gap-2">
                      <RuntimeCard
                        active={variant === 'cpu'}
                        title={t('tts.install.cpuTitle')}
                        note={t('tts.install.cpuNote')}
                        onClick={() => {
                          variantTouched.current = true
                          setVariant('cpu')
                        }}
                      />
                      <RuntimeCard
                        active={variant === 'cuda'}
                        title={t('tts.install.cudaTitle')}
                        note={t('tts.install.cudaNote')}
                        disabled={!gpu?.cuda}
                        onClick={() => {
                          variantTouched.current = true
                          setVariant('cuda')
                        }}
                      />
                    </div>
                    {gpu?.cuda ? (
                      <p className="text-[10.5px] leading-5 text-ink-muted">
                        {t('tts.install.vramHint', {
                          free: (gpu.free_mb / 1024).toFixed(1),
                          total: (gpu.total_mb / 1024).toFixed(1),
                        })}
                      </p>
                    ) : (
                      <p className="text-[10.5px] leading-5 text-ink-muted">
                        {t('tts.install.noGpu')}
                      </p>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        className="h-8 gap-1.5 px-3 text-[12px]"
                        disabled={busyInstall || variant === installedVariant}
                        onClick={() => statusMutation.mutate('install')}
                      >
                        {busyInstall ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <RotateCcw className="h-3.5 w-3.5" />
                        )}
                        {t('tts.install.switchConfirm')}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-8 px-3 text-[12px]"
                        onClick={() => setSwitching(false)}
                      >
                        {t('tts.cancel')}
                      </Button>
                      {variant === installedVariant && (
                        <span className="text-[10.5px] text-ink-muted">
                          {t('tts.install.switchSame')}
                        </span>
                      )}
                    </div>
                  </>
                )}
                {runtimeDownload?.status === 'failed' && (
                  <ErrorNote>{runtimeDownload.error || t('tts.install.failed')}</ErrorNote>
                )}
                {actionError && <ErrorNote>{actionError}</ErrorNote>}
              </section>
            )}

            {status && !ready && !switching && (
              <section className="flex flex-col gap-3">
                <p className="flex items-start gap-2 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11px] leading-5 text-ink-secondary">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none text-warn" />
                  <span>{t('tts.install.banner')}</span>
                </p>

                <div className="flex flex-col gap-2">
                  <div className="flex items-baseline justify-between">
                    <span className="flex items-center gap-2 text-[12px] font-semibold text-ink">
                      <span className="grid h-[18px] w-[18px] place-items-center rounded-full bg-ink text-[10px] font-semibold text-app-surface">
                        1
                      </span>
                      {t('tts.install.stepRuntime')}
                    </span>
                    {gpu?.cuda && (
                      <span className="num text-[10.5px] text-ink-muted">
                        {t('tts.install.gpuDetected', {
                          name: gpu.name,
                          gb: (gpu.total_mb / 1024).toFixed(1),
                        })}
                      </span>
                    )}
                  </div>

                  {runtimeReady ? (
                    <div className="flex items-center gap-2">
                      <div className="min-w-0 flex-1">
                        <ReadyRow text={status.runtime.device || t('tts.install.runtimeReady')} />
                      </div>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-[11px]"
                        onClick={startSwitch}
                      >
                        {t('tts.install.switch')}
                      </Button>
                    </div>
                  ) : runtimeDownload?.status === 'downloading' ? (
                    <DownloadRow
                      label={t('tts.install.installingRuntime', {
                        variant: variant === 'cuda' ? 'CUDA' : 'CPU',
                      })}
                      progress={runtimeDownload.progress}
                      bytes={runtimeDownload.bytes}
                      expected={runtimeDownload.expected_bytes}
                      note={t('tts.install.canClose')}
                    />
                  ) : (
                    <>
                      <div className="grid grid-cols-2 gap-2">
                        <RuntimeCard
                          active={variant === 'cpu'}
                          title={t('tts.install.cpuTitle')}
                          note={t('tts.install.cpuNote')}
                          onClick={() => {
                            variantTouched.current = true
                            setVariant('cpu')
                          }}
                        />
                        <RuntimeCard
                          active={variant === 'cuda'}
                          title={t('tts.install.cudaTitle')}
                          note={t('tts.install.cudaNote')}
                          disabled={!gpu?.cuda}
                          onClick={() => {
                            variantTouched.current = true
                            setVariant('cuda')
                          }}
                        />
                      </div>
                      {gpu?.cuda ? (
                        <p className="text-[10.5px] leading-5 text-ink-muted">
                          {t('tts.install.vramHint', {
                            free: (gpu.free_mb / 1024).toFixed(1),
                            total: (gpu.total_mb / 1024).toFixed(1),
                          })}
                        </p>
                      ) : (
                        <p className="text-[10.5px] leading-5 text-ink-muted">
                          {t('tts.install.noGpu')}
                        </p>
                      )}
                      <div>
                        <Button
                          size="sm"
                          className="h-8 gap-1.5 px-3 text-[12px]"
                          disabled={busyInstall}
                          onClick={() => statusMutation.mutate('install')}
                        >
                          {busyInstall ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Download className="h-3.5 w-3.5" />
                          )}
                          {t('tts.install.installRuntime')}
                        </Button>
                      </div>
                    </>
                  )}
                  {runtimeDownload?.status === 'failed' && (
                    <ErrorNote>{runtimeDownload.error || t('tts.install.failed')}</ErrorNote>
                  )}
                </div>

                <div className="flex flex-col gap-2">
                  <div className="flex items-baseline justify-between">
                    <span className="flex items-center gap-2 text-[12px] font-semibold text-ink">
                      <span className="grid h-[18px] w-[18px] place-items-center rounded-full bg-ink text-[10px] font-semibold text-app-surface">
                        2
                      </span>
                      {t('tts.install.stepModels')}
                    </span>
                    <span className="num text-[10.5px] text-ink-muted">
                      {t('tts.install.modelsMeta', {
                        size: formatBytes(status.models.expected_bytes),
                      })}
                    </span>
                  </div>

                  {modelsReady ? (
                    <ReadyRow text={t('tts.install.modelsReady')} />
                  ) : modelsDownload?.status === 'downloading' ? (
                    <DownloadRow
                      label={t('tts.install.downloadingModels')}
                      progress={modelsDownload.progress}
                      bytes={modelsDownload.bytes}
                      expected={modelsDownload.expected_bytes}
                      detail={
                        modelsDownload.message
                          ? t('tts.install.currentFile', { name: modelsDownload.message })
                          : undefined
                      }
                      note={t('tts.install.canClose')}
                    />
                  ) : (
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        className="h-8 gap-1.5 px-3 text-[12px]"
                        disabled={!runtimeReady || busyInstall}
                        onClick={() => statusMutation.mutate('models')}
                      >
                        {busyInstall ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Download className="h-3.5 w-3.5" />
                        )}
                        {t('tts.install.downloadModels')}
                      </Button>
                      {!runtimeReady && (
                        <span className="text-[10.5px] text-ink-muted">
                          {t('tts.install.runtimeFirst')}
                        </span>
                      )}
                    </div>
                  )}
                  {modelsDownload?.status === 'failed' && (
                    <ErrorNote>{modelsDownload.error || t('tts.install.failed')}</ErrorNote>
                  )}
                </div>

                <HintBox>{t('tts.install.note')}</HintBox>
                {actionError && <ErrorNote>{actionError}</ErrorNote>}
              </section>
            )}

            {status && ready && !showRun && !switching && (
              <section className="flex flex-col gap-3">
                <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-1.5 text-[11px] text-ink-secondary">
                  <span className="h-1.5 w-1.5 rounded-full bg-good" />
                  <b className="font-semibold text-ink">{t('tts.compose.engineReady')}</b>
                  <span className="text-ink-faint">·</span>
                  <span className="min-w-0 truncate">{status.runtime.device}</span>
                  <button
                    type="button"
                    onClick={startSwitch}
                    className="ml-auto rounded px-1.5 py-0.5 text-[10.5px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                  >
                    {t('tts.install.switch')}
                  </button>
                </div>

                {materialOutputs.length > 0 && (
                  <section className="flex flex-col gap-1.5">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-[11px] font-semibold text-ink-secondary">
                        {t('tts.compose.outputsLabel')}
                      </span>
                      <span className="num text-[10px] text-ink-faint">
                        {t('tts.compose.outputsAside', { count: materialOutputs.length })}
                      </span>
                    </div>
                    {materialOutputs.map(renderOutput)}
                  </section>
                )}

                {target?.source_ref && !materialOutputs.length && !materialOutputsQuery.isPending && (
                  <p className="text-[10.5px] leading-[1.7] text-ink-muted">
                    {t('tts.compose.outputsEmpty')}
                  </p>
                )}

                {lastTask && (
                  <div className="flex items-center gap-2.5 rounded-[10px] border border-line bg-app-surface px-2.5 py-2">
                    <span className="grid h-8 w-8 flex-none place-items-center rounded-lg bg-app-surface-3 text-ink-secondary">
                      <AudioLines className="h-3.5 w-3.5" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[12px] font-medium text-ink">
                        {lastTask.output_name || lastTask.title}
                      </span>
                      <span className="num block truncate text-[10.5px] text-ink-muted">
                        {t('tts.compose.lastOutputMeta', {
                          duration: clock(lastTask.duration),
                          size: formatBytes(lastTask.output_size || 0),
                        })}
                      </span>
                    </span>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2 text-[11px]"
                      onClick={() =>
                        play(
                          `task:${lastTask.id}`,
                          ttsApi.audioUrl(lastTask.id),
                          lastTask.output_name || lastTask.title,
                        )
                      }
                    >
                      {isPlaying(`task:${lastTask.id}`) ? (
                        <Pause className="h-3 w-3" />
                      ) : (
                        <Play className="h-3 w-3" />
                      )}
                      {t('tts.run.listen')}
                    </Button>
                    <Button variant="ghost" size="sm" className="h-7 gap-1 px-2 text-[11px]" asChild>
                      <a href={`${ttsApi.audioUrl(lastTask.id)}?download=1`} download>
                        <Download className="h-3 w-3" />
                        {t('tts.run.export')}
                      </a>
                    </Button>
                  </div>
                )}

                <div className="grid grid-cols-[minmax(0,1fr)_240px] gap-3.5">
                  <div className="flex min-w-0 flex-col gap-1.5">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-[11px] font-semibold text-ink-secondary">
                        {t('tts.compose.textLabel')}
                      </span>
                      <button
                        type="button"
                        className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
                        disabled={!target || fillMutation.isPending}
                        onClick={() => fillMutation.mutate()}
                      >
                        {fillMutation.isPending ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Wand2 className="h-3 w-3" />
                        )}
                        {t('tts.compose.fill')}
                      </button>
                    </div>
                    <textarea
                      value={text}
                      maxLength={MAX_CHARS}
                      rows={7}
                      placeholder={t('tts.compose.placeholder')}
                      onChange={(event) => setText(event.target.value)}
                      className="min-h-[132px] w-full resize-none rounded-lg border border-line bg-app-surface px-3 py-2.5 text-[12.5px] leading-[1.75] text-ink placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
                    />
                    <div className="num flex items-center gap-1.5 text-[10.5px] text-ink-muted">
                      <span>
                        {text.length} / {MAX_CHARS}
                      </span>
                      <span>·</span>
                      <span>{t('tts.compose.estimate', { duration: estimate })}</span>
                      <span className="ml-auto">{t('tts.compose.languages')}</span>
                    </div>
                    <p className="text-[10px] leading-[1.7] text-ink-faint">
                      {t('tts.compose.textHint')}
                    </p>
                  </div>

                  <div className="flex min-w-0 flex-col gap-1.5">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-[11px] font-semibold text-ink-secondary">
                        {t('tts.compose.voiceLabel')}
                      </span>
                      <span className="flex flex-none items-center gap-2.5">
                        <button
                          type="button"
                          className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink"
                          onClick={() => setPronDialogOpen(true)}
                        >
                          <BookOpen className="h-3 w-3" />
                          {t('tts.compose.pronunciation')}
                        </button>
                        <button
                          type="button"
                          className="inline-flex items-center gap-1 text-[10.5px] text-ink-secondary transition-colors hover:text-ink"
                          onClick={() => setVoiceDialogOpen(true)}
                        >
                          <Mic className="h-3 w-3" />
                          {t('tts.compose.cloneVoice')}
                        </button>
                      </span>
                    </div>

                    {voices.length === 0 ? (
                      <EmptyBlock
                        icon={<Mic className="h-3.5 w-3.5" />}
                        title={t('tts.compose.noVoices')}
                        text={t('tts.compose.noVoicesHint')}
                      />
                    ) : (
                      <div
                        role="radiogroup"
                        aria-label={t('tts.compose.voiceLabel')}
                        className="flex max-h-[150px] flex-col gap-1.5 overflow-y-auto"
                      >
                        {voices.map((voice) => {
                          const active = voice.id === voiceId
                          const key = `voice:${voice.id}`
                          return (
                            <button
                              key={voice.id}
                              type="button"
                              role="radio"
                              aria-checked={active}
                              onClick={() => setVoiceId(voice.id)}
                              className={cn(
                                'flex items-center gap-2 rounded-lg border px-2 py-1.5 text-left transition-colors',
                                active
                                  ? 'border-ink bg-app-surface-2'
                                  : 'border-line bg-app-surface hover:border-line-strong hover:bg-app-surface-2',
                              )}
                            >
                              <span
                                className={cn(
                                  'flex h-3.5 w-3.5 flex-none items-center justify-center rounded-full border',
                                  active ? 'border-ink' : 'border-line-strong',
                                )}
                              >
                                {active && <span className="h-1.5 w-1.5 rounded-full bg-ink" />}
                              </span>
                              <span className="min-w-0 flex-1">
                                <span className="block truncate text-[12px] font-medium text-ink">
                                  {voice.name}
                                </span>
                                <span className="num block truncate text-[10px] text-ink-muted">
                                  {t('tts.compose.voiceMeta', {
                                    duration: voice.duration.toFixed(1),
                                  })}
                                </span>
                              </span>
                              <span
                                role="button"
                                tabIndex={0}
                                aria-label={t('tts.compose.preview')}
                                className="grid h-6 w-6 flex-none place-items-center rounded-md text-ink-secondary hover:bg-app-surface-3 hover:text-ink"
                                onClick={(event) => {
                                  event.stopPropagation()
                                  play(key, ttsApi.fileUrl(voice.ref_path), voice.name)
                                }}
                                onKeyDown={(event) => {
                                  if (event.key !== 'Enter' && event.key !== ' ') return
                                  event.preventDefault()
                                  event.stopPropagation()
                                  play(key, ttsApi.fileUrl(voice.ref_path), voice.name)
                                }}
                              >
                                {isPlaying(key) ? (
                                  <Pause className="h-3 w-3" />
                                ) : (
                                  <Play className="h-3 w-3" />
                                )}
                              </span>
                            </button>
                          )
                        })}
                      </div>
                    )}

                    {selectedVoice && (
                      <div className="flex items-center gap-2 rounded-lg border border-line bg-app-surface-2 px-2 py-1.5">
                        <AudioLines className="h-3.5 w-3.5 flex-none text-ink-secondary" />
                        <span className="min-w-0 flex-1">
                          <span className="block text-[11px] font-medium text-ink">
                            {t('tts.compose.refAudio')}
                          </span>
                          <span className="num block truncate text-[10px] text-ink-muted">
                            {selectedVoice.ref_path.split('/').pop()} ·{' '}
                            {selectedVoice.duration.toFixed(1)}s
                          </span>
                        </span>
                        <button
                          type="button"
                          className="inline-flex h-6 flex-none items-center gap-1 rounded-md border border-line-strong bg-app-surface px-2 text-[10.5px] text-ink-secondary hover:border-ink-muted hover:text-ink"
                          onClick={() =>
                            play('ref', ttsApi.fileUrl(selectedVoice.ref_path), t('tts.compose.refAudio'))
                          }
                        >
                          {isPlaying('ref') ? (
                            <Pause className="h-3 w-3" />
                          ) : (
                            <Play className="h-3 w-3" />
                          )}
                          {t('tts.compose.preview')}
                        </button>
                      </div>
                    )}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="mr-1 text-[11px] text-ink-secondary">
                    {t('tts.compose.speed')}
                  </span>
                  {SPEEDS.map((value) => (
                    <Chip key={value} active={speed === value} onClick={() => setSpeed(value)}>
                      {value.toFixed(2).replace(/0$/, '')}x
                    </Chip>
                  ))}
                  <span className="ml-2 mr-1 text-[11px] text-ink-secondary">
                    {t('tts.compose.format')}
                  </span>
                  <Chip active={format === 'wav'} onClick={() => setFormat('wav')}>
                    WAV · 24 kHz
                  </Chip>
                  <Chip active={format === 'mp3'} onClick={() => setFormat('mp3')}>
                    MP3
                  </Chip>
                </div>

                <div className="flex flex-col gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-[11px] font-semibold text-ink-secondary">
                      {t('tts.compose.instructLabel')}
                    </span>
                    <span className="num text-[10px] text-ink-faint">
                      {instructSupported
                        ? t('tts.compose.instructCount', {
                            count: instruct.length,
                            max: MAX_INSTRUCT,
                          })
                        : t('tts.compose.instructUnsupported')}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {INSTRUCT_PRESETS.map((key) => {
                      const value = key ? t(`tts.compose.${key}`) : ''
                      return (
                        <Chip
                          key={key || 'none'}
                          active={instruct === value}
                          disabled={!instructSupported}
                          onClick={() => setInstruct(value)}
                        >
                          {key ? value : t('tts.compose.instructNone')}
                        </Chip>
                      )
                    })}
                  </div>
                  <input
                    value={instruct}
                    maxLength={MAX_INSTRUCT}
                    disabled={!instructSupported}
                    placeholder={t('tts.compose.instructPlaceholder')}
                    onChange={(event) => setInstruct(event.target.value)}
                    className="h-8 w-full rounded-md border border-line bg-app-surface px-2 text-[11.5px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong focus:ring-2 focus:ring-ink/10 disabled:cursor-not-allowed disabled:opacity-50"
                  />
                  <p className="text-[10px] leading-[1.6] text-ink-faint">
                    {t('tts.compose.instructHint')}
                  </p>
                </div>

                {actionError && <ErrorNote>{actionError}</ErrorNote>}
              </section>
            )}

            {status && ready && showRun && currentTask && (
              <section className="flex flex-col gap-3">
                <div className="flex flex-col gap-2 rounded-[10px] border border-line bg-app-surface-2 p-3.5">
                  <div className="flex items-center gap-2 text-[12px] text-ink">
                    {running ? (
                      <Loader2 className="h-3.5 w-3.5 flex-none animate-spin text-ink-secondary" />
                    ) : currentTask.status === 'completed' ? (
                      <Check className="h-3.5 w-3.5 flex-none text-good" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5 flex-none text-warn" />
                    )}
                    <b className="min-w-0 flex-1 truncate font-semibold">{runTitle}</b>
                    <span className="num flex-none text-[11px] text-ink-secondary">
                      {currentTask.progress}%
                    </span>
                  </div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                    <div
                      className={cn(
                        'h-full rounded-full transition-[width] duration-500',
                        currentTask.status === 'failed' ? 'bg-bad' : 'bg-ink',
                      )}
                      style={{ width: `${Math.max(0, Math.min(100, currentTask.progress))}%` }}
                    />
                  </div>
                  <div className="num flex flex-wrap items-center gap-1.5 text-[10.5px] text-ink-muted">
                    {running ? (
                      <>
                        <span>{t('tts.run.elapsed', { time: clock(elapsed) })}</span>
                        <span>·</span>
                        <span>
                          {eta >= 1
                            ? t('tts.run.eta', { time: clock(eta) })
                            : t('tts.run.etaSoon')}
                        </span>
                      </>
                    ) : (
                      <span>
                        {currentTask.status === 'completed'
                          ? t('tts.run.duration', { time: clock(currentTask.duration) })
                          : t('tts.run.finishedAt', {
                              time: (currentTask.finished_at || '').replace('T', ' '),
                            })}
                      </span>
                    )}
                    <span className="ml-auto truncate">{status.runtime.device}</span>
                  </div>
                </div>

                {running && currentTask.current_sentence && (
                  <div className="rounded-lg border border-line bg-app-surface px-2.5 py-2">
                    <div className="text-[10px] font-semibold text-ink-muted">
                      {t('tts.run.currentSentence')}
                    </div>
                    <p className="mt-0.5 line-clamp-2 text-[11.5px] leading-[1.7] text-ink-secondary">
                      {currentTask.current_sentence}
                    </p>
                  </div>
                )}

                {currentTask.status === 'failed' && currentTask.error && (
                  <ErrorNote>{currentTask.error}</ErrorNote>
                )}

                {doneCount > 0 && (
                  <div className="flex items-center gap-2.5 rounded-[10px] border border-line bg-app-surface px-2.5 py-2">
                    <span className="grid h-8 w-8 flex-none place-items-center rounded-lg bg-app-surface-3 text-ink-secondary">
                      <AudioLines className="h-3.5 w-3.5" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[12px] font-medium text-ink">
                        {currentTask.output_name || outputName}
                      </span>
                      <span className="num block truncate text-[10.5px] text-ink-muted">
                        {currentTask.status === 'completed'
                          ? t('tts.run.outputReady', {
                              size: formatBytes(currentTask.output_size || 0),
                            })
                          : currentTask.status === 'processing' || currentTask.status === 'queued'
                            ? t('tts.run.liveReady', {
                                done: doneCount,
                                count: Math.max(1, sentences),
                                size: formatBytes(currentTask.output_size || 0),
                              })
                            : t('tts.run.sentencesDone', {
                                done: doneCount,
                                count: Math.max(1, sentences),
                              })}
                      </span>
                    </span>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2 text-[11px]"
                      onClick={() =>
                        play(
                          `task:${currentTask.id}`,
                          bust(ttsApi.audioUrl(currentTask.id)),
                          currentTask.output_name || outputName,
                        )
                      }
                    >
                      {isPlaying(`task:${currentTask.id}`) ? (
                        <Pause className="h-3 w-3" />
                      ) : (
                        <Play className="h-3 w-3" />
                      )}
                      {t('tts.run.listen')}
                    </Button>
                    {currentTask.status === 'completed' && (
                      <Button variant="ghost" size="sm" className="h-7 gap-1 px-2 text-[11px]" asChild>
                        <a href={`${ttsApi.audioUrl(currentTask.id)}?download=1`} download>
                          <Download className="h-3 w-3" />
                          {t('tts.run.export')}
                        </a>
                      </Button>
                    )}
                  </div>
                )}

                {segments.length > 0 && (
                  <div className="rounded-[10px] border border-line bg-app-surface">
                    <div className="flex items-center justify-between border-b border-line px-2.5 py-1.5">
                      <span className="text-[10px] font-semibold text-ink-muted">
                        {currentTask.status === 'completed'
                          ? t('tts.run.segmentsDone')
                          : t('tts.run.segments')}
                      </span>
                      <span className="num text-[10px] text-ink-faint">
                        {currentTask.status === 'completed'
                          ? t('tts.run.segmentsEditHint')
                          : segments.length}
                      </span>
                    </div>
                    <ul className="max-h-[220px] overflow-y-auto p-1">
                      {segments.map((segment) => {
                        const key = `seg:${currentTask.id}:${segment.index}`
                        const editing = editingSegment === segment.index
                        const draft = segmentDrafts[segment.index] ?? segment.text
                        const regenerating = regenIndex === segment.index
                        const canEdit = currentTask.status === 'completed'
                        return (
                          <li
                            key={segment.index}
                            className={cn(
                              'rounded-md px-1.5 py-1',
                              editing ? 'bg-app-surface-2' : 'hover:bg-app-surface-2',
                            )}
                          >
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                aria-label={t('tts.run.listen')}
                                onClick={() =>
                                  play(
                                    key,
                                    bust(ttsApi.segmentUrl(currentTask.id, segment.index)),
                                    t('tts.run.segment', { index: segment.index + 1 }),
                                  )
                                }
                                className="grid h-6 w-6 flex-none place-items-center rounded-full bg-app-surface-3 text-ink-secondary transition-colors hover:text-ink"
                              >
                                {isPlaying(key) ? (
                                  <Pause className="h-3 w-3" />
                                ) : (
                                  <Play className="h-3 w-3" />
                                )}
                              </button>
                              <span className="num w-4 flex-none text-[10px] text-ink-faint">
                                {segment.index + 1}
                              </span>
                              {editing ? (
                                <input
                                  autoFocus
                                  value={draft}
                                  maxLength={5000}
                                  aria-label={t('tts.run.segmentEdit')}
                                  onChange={(event) =>
                                    setSegmentDrafts((current) => ({
                                      ...current,
                                      [segment.index]: event.target.value,
                                    }))
                                  }
                                  className="h-7 min-w-0 flex-1 rounded-md border border-line bg-app-surface px-1.5 text-[11.5px] text-ink outline-none focus:border-line-strong focus:ring-2 focus:ring-ink/10"
                                />
                              ) : (
                                <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink-secondary">
                                  {segment.text ||
                                    t('tts.run.segment', { index: segment.index + 1 })}
                                </span>
                              )}
                              <span className="num flex-none text-[10px] text-ink-faint">
                                {shortClock(segment.seconds)}
                              </span>
                              {canEdit &&
                                (editing ? (
                                  <>
                                    <button
                                      type="button"
                                      className="flex-none rounded px-1 text-[10.5px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                                      onClick={() => {
                                        setEditingSegment(null)
                                        setSegmentDrafts((current) => {
                                          const next = { ...current }
                                          delete next[segment.index]
                                          return next
                                        })
                                      }}
                                    >
                                      {t('tts.run.segmentCancel')}
                                    </button>
                                    <Button
                                      variant="outline"
                                      size="sm"
                                      className="h-6 flex-none gap-1 px-1.5 text-[10.5px]"
                                      disabled={!draft.trim() || regenerating}
                                      onClick={() =>
                                        regenMutation.mutate({
                                          index: segment.index,
                                          text: draft.trim(),
                                        })
                                      }
                                    >
                                      {regenerating ? (
                                        <Loader2 className="h-3 w-3 animate-spin" />
                                      ) : (
                                        <Check className="h-3 w-3" />
                                      )}
                                      {t('tts.run.segmentRegenerate')}
                                    </Button>
                                  </>
                                ) : (
                                  <button
                                    type="button"
                                    title={t('tts.run.segmentEdit')}
                                    aria-label={t('tts.run.segmentEdit')}
                                    disabled={regenIndex !== null}
                                    onClick={() => {
                                      setEditingSegment(segment.index)
                                      setSegmentDrafts((current) => ({
                                        ...current,
                                        [segment.index]: segment.text,
                                      }))
                                    }}
                                    className="grid h-6 w-6 flex-none place-items-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
                                  >
                                    {regenerating ? (
                                      <Loader2 className="h-3 w-3 animate-spin" />
                                    ) : (
                                      <Pencil className="h-3 w-3" />
                                    )}
                                  </button>
                                ))}
                            </div>
                            {editing && (
                              <p className="mt-1 pl-14 text-[10px] leading-[1.6] text-ink-faint">
                                {t('tts.run.segmentEditNote')}
                              </p>
                            )}
                          </li>
                        )
                      })}
                    </ul>
                  </div>
                )}

                {running && doneCount > 0 && (
                  <p className="text-[10px] leading-[1.7] text-ink-faint">
                    {t('tts.run.liveHint')}
                  </p>
                )}

                {path && doneCount > 0 && (
                  <p className="text-[10px] leading-[1.7] text-ink-faint">
                    {t('tts.run.savedBeside')}
                  </p>
                )}
                {actionError && <ErrorNote>{actionError}</ErrorNote>}
              </section>
            )}
          </div>

          {track && (
            <div className="flex items-center gap-2.5 border-t border-line bg-app-surface-2 px-5 py-2">
              <button
                type="button"
                aria-label={playing ? t('tts.run.pause') : t('tts.run.listen')}
                onClick={togglePlayback}
                className="grid h-6 w-6 flex-none place-items-center rounded-full bg-ink text-app-surface transition-opacity hover:opacity-90"
              >
                {playing ? <Pause className="h-3 w-3" /> : <Play className="ml-0.5 h-3 w-3" />}
              </button>
              <span className="min-w-0 max-w-[150px] truncate text-[10.5px] text-ink-secondary">
                {track.label}
              </span>
              <span className="num w-8 flex-none text-right text-[10px] tabular-nums text-ink-faint">
                {clock(playPos)}
              </span>
              <div
                onClick={seekPlayback}
                className="relative h-1.5 min-w-[60px] flex-1 cursor-pointer rounded-full bg-app-surface-3"
              >
                <div
                  className="h-full rounded-full bg-info"
                  style={{
                    width: `${
                      playDuration > 0 ? Math.min(100, (playPos / playDuration) * 100) : 0
                    }%`,
                  }}
                />
              </div>
              <span className="num w-8 flex-none text-[10px] tabular-nums text-ink-faint">
                {clock(playDuration)}
              </span>
            </div>
          )}

          <div className="flex items-center gap-2 border-t border-line bg-app-surface px-5 py-3">
            {!ready ? (
              <>
                <span className="min-w-0 flex-1 truncate text-[10.5px] text-ink-muted">
                  {t('tts.footer.installNote')}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-8 px-3 text-[12px]"
                  onClick={() => handleOpenChange(false)}
                >
                  {t('tts.footer.background')}
                </Button>
              </>
            ) : showRun ? (
              <>
                <span className="min-w-0 flex-1 truncate text-[10.5px] text-ink-muted">
                  {running
                    ? t('tts.footer.runningNote')
                    : currentTask?.status === 'completed'
                      ? t('tts.footer.savedNote', { name: currentTask.output_name || outputName })
                      : currentTask?.status === 'canceled'
                        ? t('tts.footer.canceledNote')
                        : t('tts.footer.failedNote')}
                </span>
                {running ? (
                  <>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-8 gap-1.5 px-3 text-[12px] text-bad"
                      disabled={cancelMutation.isPending}
                      onClick={() => cancelMutation.mutate()}
                    >
                      {cancelMutation.isPending ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <X className="h-3.5 w-3.5" />
                      )}
                      {t('tts.footer.cancelTask')}
                    </Button>
                    <Button
                      size="sm"
                      className="h-8 px-3 text-[12px]"
                      onClick={() => handleOpenChange(false)}
                    >
                      {t('tts.footer.background')}
                    </Button>
                  </>
                ) : (
                  <>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-8 gap-1.5 px-3 text-[12px]"
                      onClick={resetToCompose}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      {t('tts.footer.again')}
                    </Button>
                    <Button
                      size="sm"
                      className="h-8 px-3 text-[12px]"
                      onClick={() => handleOpenChange(false)}
                    >
                      {t('tts.footer.done')}
                    </Button>
                  </>
                )}
              </>
            ) : (
              <>
                <span
                  className="min-w-0 flex-1 truncate text-[10.5px] text-ink-muted"
                  title={outputName}
                >
                  {t('tts.footer.output', { name: outputName })}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-8 px-3 text-[12px]"
                  onClick={() => handleOpenChange(false)}
                >
                  {t('tts.cancel')}
                </Button>
                <Button
                  size="sm"
                  className="h-8 gap-1.5 px-3 text-[12px]"
                  disabled={
                    generateMutation.isPending ||
                    !text.trim() ||
                    !voiceId ||
                    !ready
                  }
                  onClick={() => generateMutation.mutate()}
                >
                  {generateMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  {t('tts.footer.generate')}
                </Button>
              </>
            )}
          </div>
        </DialogContent>
      </Dialog>

      <TtsVoiceDialog
        open={voiceDialogOpen}
        onOpenChange={setVoiceDialogOpen}
        materialPath={path}
        onCreated={(voice) => setVoiceId(voice.id)}
      />

      <TtsPronunciationDialog
        open={pronDialogOpen}
        onOpenChange={setPronDialogOpen}
        voiceId={voiceId}
        voiceName={selectedVoice?.name ?? ''}
        sampleText={text}
      />
    </>
  )
}

function ReadyRow({ text }: { text: string }) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-good/25 bg-good-soft px-2.5 py-2 text-[11.5px] text-ink-secondary">
      <Check className="h-3.5 w-3.5 flex-none text-good" />
      <span className="min-w-0 truncate">{text}</span>
    </div>
  )
}

function DownloadRow({
  label,
  progress,
  bytes,
  expected,
  note,
  detail,
}: {
  label: string
  progress: number
  bytes: number
  expected: number
  note: string
  detail?: string
}) {
  return (
    <div className="flex flex-col gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
      <div className="flex items-center gap-2 text-[11.5px] text-ink">
        <Loader2 className="h-3.5 w-3.5 flex-none animate-spin text-ink-secondary" />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        <span className="num flex-none text-[10.5px] text-ink-muted">
          {progress}% · {formatBytes(bytes)} / {formatBytes(expected)}
        </span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
        <div
          className="h-full rounded-full bg-ink transition-[width] duration-500"
          style={{ width: `${Math.max(0, Math.min(100, progress))}%` }}
        />
      </div>
      {detail && <span className="truncate text-[10px] text-ink-muted">{detail}</span>}
      <span className="text-[10px] text-ink-muted">{note}</span>
    </div>
  )
}

function RuntimeCard({
  active,
  title,
  note,
  disabled,
  onClick,
}: {
  active: boolean
  title: string
  note: string
  disabled?: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'flex items-start gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors',
        active
          ? 'border-ink bg-app-surface-2'
          : 'border-line bg-app-surface hover:border-line-strong hover:bg-app-surface-2',
        disabled && 'cursor-not-allowed opacity-45 hover:border-line hover:bg-app-surface',
      )}
    >
      <span
        className={cn(
          'mt-0.5 flex h-3.5 w-3.5 flex-none items-center justify-center rounded-full border',
          active ? 'border-ink' : 'border-line-strong',
        )}
      >
        {active && <span className="h-1.5 w-1.5 rounded-full bg-ink" />}
      </span>
      <span className="min-w-0">
        <span className="block text-[12px] font-medium text-ink">{title}</span>
        <span className="num block text-[10px] text-ink-muted">{note}</span>
      </span>
    </button>
  )
}
