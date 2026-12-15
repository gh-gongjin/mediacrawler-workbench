import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Captions,
  ChevronDown,
  Download,
  Film,
  FolderOpen,
  Loader2,
  Play,
  RotateCcw,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { SubtitlePositionSelect } from '@/components/ui/subtitle-position-select'
import { VideoStage } from '@/components/ui/video-stage'
import { companionApi, libraryApi, modelSettingsApi, subtitleApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cuesToSrt, mergeBilingual, parseSrt } from '@/lib/subtitles'
import { useSubtitleLine } from '@/lib/subtitlePrefs'
import { isYouTubePlatform } from '@/lib/platforms'
import { formatDuration } from '@/lib/format'
import { cn } from '@/lib/utils'
import { useNow } from '@/hooks/useCrawler'
import type {
  PlatformSubtitleResponse,
  SubtitleBurnTask,
  SubtitleLang,
  SubtitleModelSize,
  SubtitleModelsResponse,
  SubtitleStatusResponse,
  SubtitleTarget,
  SubtitleTask,
} from '@/types/subtitle'
import {
  Badge,
  Chip,
  EmptyBlock,
  ErrorNote,
  HintBox,
  LoadErrorBlock,
  LoadingBlock,
  MiniButton,
  ProgressCard,
  Sect,
  SuccessNote,
} from './PanelBits'
import type { PanelView } from './types'

const TARGETS: SubtitleTarget[] = ['zh', 'en', 'ko', 'ja']
const LANGS: SubtitleLang[] = ['zh', 'en', 'ko', 'ja']
const MODEL_SIZES: SubtitleModelSize[] = ['small', 'medium', 'large-v3']

function burnMediaUrl(relative: string, download = false): string {
  const encoded = relative.split('/').map(encodeURIComponent).join('/')
  return `/api/data/media/${encoded}${download ? '?download=1' : ''}`
}

function subtitleFlags(status?: SubtitleStatusResponse): Record<SubtitleLang, boolean> {
  return {
    zh: Boolean(status?.has_zh),
    en: Boolean(status?.has_en),
    ko: Boolean(status?.has_ko),
    ja: Boolean(status?.has_ja),
  }
}

interface Options {
  path: string
  open: boolean
  audioOnly: boolean
  /** 素材平台（YouTube 才显示平台原字幕） */
  platform?: string
  /** 作品原始链接，补字幕时用来定位视频；缺省时后端从文件名取 */
  url?: string
  onClose: () => void
  onFinished?: () => void
}

export function useSubtitleOutputs({
  path,
  open,
  audioOnly,
  platform,
  url,
  onClose,
  onFinished,
}: Options): PanelView & {
  status?: SubtitleStatusResponse
  models?: SubtitleModelsResponse
} {
  const { t } = useTranslation('library')
  const queryClient = useQueryClient()
  const [target, setTarget] = useState<SubtitleTarget>('en')
  const [keepSource, setKeepSource] = useState(false)
  const [fastMode, setFastMode] = useState(false)
  // 默认离线（本地 M2M100）；勾上才把字幕分批发给设置页配置的大模型
  const [highQuality, setHighQuality] = useState(false)
  const [modelSize, setModelSize] = useState<SubtitleModelSize>('small')
  const [advanced, setAdvanced] = useState(false)
  const [task, setTask] = useState<SubtitleTask | null>(null)
  const [burnTask, setBurnTask] = useState<SubtitleBurnTask | null>(null)
  const [burnLangs, setBurnLangs] = useState<SubtitleLang[]>(['zh'])
  const [playBurn, setPlayBurn] = useState<{ path: string; filename: string } | null>(null)
  const [bilingualPending, setBilingualPending] = useState<string | null>(null)
  const [platformLangs, setPlatformLangs] = useState<SubtitleLang[]>([])
  const [platformResult, setPlatformResult] = useState<PlatformSubtitleResponse | null>(null)
  const platformInitialized = useRef('')
  const isYouTube = isYouTubePlatform(platform)
  const modelInitialized = useRef(false)
  const line = useSubtitleLine()

  const statusQuery = useQuery({
    queryKey: ['subtitleStatus', path],
    queryFn: async () => (await subtitleApi.status(path)).data,
    enabled: open && Boolean(path),
    staleTime: 0,
    retry: false,
  })
  const status = statusQuery.data

  const modelsQuery = useQuery({
    queryKey: ['subtitleModels'],
    queryFn: async () => (await subtitleApi.models()).data,
    enabled: open,
    staleTime: 0,
    refetchInterval: (query) =>
      query.state.data?.download.status === 'downloading' ? 1000 : false,
    refetchIntervalInBackground: true,
  })
  const models = modelsQuery.data
  const download = models?.download
  const downloading = download?.status === 'downloading'
  const whisperTier = models?.whisper_tiers?.find((tier) => tier.size === modelSize)
  const whisperReady = whisperTier ? whisperTier.ready : Boolean(models?.whisper.ready)
  const senseVoiceFiles = Boolean(models?.sense_voice?.ready)
  const senseVoiceReady = senseVoiceFiles && models?.sense_voice?.runtime !== false
  const senseVoiceRuntimeMissing = senseVoiceFiles && !senseVoiceReady
  // 英文轨要靠 Whisper 做翻译，其余语种只需要识别 + 翻译模型
  const needsWhisper = target === 'en'
  // 高质量模式把翻译交给大模型，本地翻译权重就不是前提了
  const useLlm = highQuality && target !== 'en'
  const settingsQuery = useQuery({
    queryKey: ['modelSettings'],
    queryFn: async () => (await modelSettingsApi.get()).data,
    enabled: open && useLlm,
    staleTime: 60000,
  })
  const llmMissing = useLlm && settingsQuery.data != null && !settingsQuery.data.configured
  const missingModels: ('sense_voice' | 'whisper' | 'translate')[] = []
  if (models && !senseVoiceFiles && !(needsWhisper && whisperReady)) {
    missingModels.push('sense_voice')
  }
  if (models && needsWhisper && !whisperReady) missingModels.push('whisper')
  if (models && target !== 'en' && !useLlm && !models.translate.ready) {
    missingModels.push('translate')
  }
  const modelsMissing = missingModels.length > 0

  useEffect(() => {
    if (!models || modelInitialized.current) return
    modelInitialized.current = true
    setModelSize(models.whisper.size ?? 'small')
  }, [models])

  useEffect(() => {
    if (!open) {
      modelInitialized.current = false
      setAdvanced(false)
      return
    }
    setTask(statusQuery.data?.task ?? null)
    setBurnTask(statusQuery.data?.burn_task ?? null)
  }, [open, statusQuery.data])

  const activeId =
    task && (task.status === 'processing' || task.status === 'queued') ? task.id : null
  const taskQuery = useQuery({
    queryKey: ['subtitleTask', activeId],
    queryFn: async () => (await subtitleApi.task(activeId as string)).data,
    enabled: Boolean(activeId),
    refetchInterval: (query) => {
      const state = query.state.data?.status
      return state === 'processing' || state === 'queued' ? 1200 : false
    },
    refetchIntervalInBackground: true,
  })

  const finishedRef = useRef(onFinished)
  finishedRef.current = onFinished
  useEffect(() => {
    const live = taskQuery.data
    if (!live) return
    setTask(live)
    if (live.status === 'completed') {
      finishedRef.current?.()
      void queryClient.invalidateQueries({ queryKey: ['subtitleStatus', path] })
      void queryClient.invalidateQueries({ queryKey: ['subtitleFiles', path] })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    }
  }, [taskQuery.data, path, queryClient])

  const burnActiveId =
    burnTask && (burnTask.status === 'processing' || burnTask.status === 'queued')
      ? burnTask.id
      : null
  const burnQuery = useQuery({
    queryKey: ['subtitleBurn', burnActiveId],
    queryFn: async () => (await subtitleApi.burnTask(burnActiveId as string)).data,
    enabled: Boolean(burnActiveId),
    refetchInterval: (query) => {
      const state = query.state.data?.status
      return state === 'processing' || state === 'queued' ? 1200 : false
    },
    refetchIntervalInBackground: true,
  })
  useEffect(() => {
    const live = burnQuery.data
    if (!live) return
    setBurnTask(live)
    if (live.status === 'completed') {
      finishedRef.current?.()
      void queryClient.invalidateQueries({ queryKey: ['subtitleStatus', path] })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    }
  }, [burnQuery.data, path, queryClient])

  const burnMutation = useMutation({
    mutationFn: async (langs: SubtitleLang[]) => (await subtitleApi.burn(path, langs)).data,
    onSuccess: (data) => setBurnTask(data),
    onError: (error: unknown) =>
      toast.error(t('subtitle.burn.failed', { message: getApiErrorMessage(error) })),
  })
  const cancelBurnMutation = useMutation({
    mutationFn: async (taskId: string) => (await subtitleApi.cancelBurn(taskId)).data,
    onSuccess: (data) => {
      setBurnTask(data)
      void queryClient.invalidateQueries({ queryKey: ['subtitleStatus', path] })
    },
  })
  const revealBurn = useMutation({
    mutationFn: async (relative: string) => (await libraryApi.reveal(relative)).data,
    onError: (error: unknown) => toast.error(getApiErrorMessage(error)),
  })

  const startMutation = useMutation({
    mutationFn: async () =>
      (
        await subtitleApi.generate(
          path,
          target,
          keepSource,
          modelSize,
          fastMode,
          highQuality && target !== 'en',
        )
      ).data,
    onSuccess: (data) => setTask(data),
  })
  const cancelMutation = useMutation({
    mutationFn: async (taskId: string) => (await subtitleApi.cancel(taskId)).data,
    onSuccess: (data) => {
      setTask(data)
      void queryClient.invalidateQueries({ queryKey: ['subtitleStatus', path] })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    },
  })
  const downloadMutation = useMutation({
    mutationFn: async () => {
      const wanted = missingModels.length > 0 ? missingModels : 'all'
      return (await subtitleApi.downloadModels(wanted, modelSize)).data
    },
    onSuccess: (data) => queryClient.setQueryData(['subtitleModels'], data),
    onError: (error: unknown) => toast.error(getApiErrorMessage(error)),
  })
  const pickModels = useMutation({
    mutationFn: async () => (await companionApi.pickModelsDir()).data,
    onSuccess: (config) => {
      if (!config.picked) {
        if (config.error) toast.error(config.error)
        return
      }
      toast.success(t('subtitle.modelsDirChanged', { path: config.models_dir }))
      void queryClient.invalidateQueries({ queryKey: ['subtitleModels'] })
      void queryClient.invalidateQueries({ queryKey: ['modelsConfig'] })
    },
    onError: (error: unknown) => toast.error(getApiErrorMessage(error)),
  })

  const platformMutation = useMutation({
    mutationFn: async () =>
      (await subtitleApi.platform(path, url || '', platformLangs)).data,
    onSuccess: (data) => {
      setPlatformResult(data)
      const fetched = data.items
        .filter((item) => item.status !== 'missing')
        .map((item) => item.lang)
      setPlatformLangs((current) => current.filter((lang) => !fetched.includes(lang)))
      void queryClient.invalidateQueries({ queryKey: ['subtitleStatus', path] })
      void queryClient.invalidateQueries({ queryKey: ['subtitleFiles', path] })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
      if (data.items.some((item) => item.status === 'saved')) finishedRef.current?.()
    },
    onError: (error: unknown) =>
      toast.error(t('subtitle.platform.failed', { message: getApiErrorMessage(error) })),
  })

  const processing = task?.status === 'processing' || task?.status === 'queued'
  const burning = burnTask?.status === 'processing' || burnTask?.status === 'queued'
  const now = useNow(processing || burning)
  const flags = subtitleFlags(status)
  const present = LANGS.filter((lang) => flags[lang])
  const burnOptions: { langs: SubtitleLang[]; label: string }[] = []
  const singleBurnLang = flags.zh ? 'zh' : flags.en ? 'en' : present[0]
  if (singleBurnLang) {
    burnOptions.push({
      langs: [singleBurnLang],
      label: t('subtitle.burn.mode.single', { lang: t(`subtitle.lang.${singleBurnLang}`) }),
    })
  }
  if (flags.zh && flags.en) {
    burnOptions.push({
      langs: ['zh', 'en'],
      label: t('subtitle.burn.mode.bilingual'),
    })
  }
  const burnChoice =
    burnOptions.find((option) => option.langs.join('+') === burnLangs.join('+')) ??
    burnOptions[0]
  const burnOutputs = status?.burns ?? []
  const bilingualPairs = TARGETS.filter((lang) => flags[lang]).flatMap((lang) => {
    // 源轨优先中文；目标本身就是中文时，退到另一种已有语种当源（英文原轨 + 中文译文）
    const source =
      flags.zh && lang !== 'zh'
        ? 'zh'
        : LANGS.find((item) => item !== lang && flags[item])
    return source ? [{ source, target: lang }] : []
  })
  const fileStem = path.split('/').pop()?.replace(/\.[^.]+$/, '') || 'subtitles'

  // 首次打开时预选一个缺失语言；关闭后丢弃上次结果
  useEffect(() => {
    if (!open) {
      platformInitialized.current = ''
      setPlatformResult(null)
      return
    }
    if (!isYouTube || audioOnly || !status) return
    if (platformInitialized.current === path) return
    platformInitialized.current = path
    const flagsNow = subtitleFlags(status)
    const firstMissing = LANGS.find((lang) => !flagsNow[lang])
    setPlatformLangs(firstMissing ? [firstMissing] : [])
    setPlatformResult(null)
  }, [open, isYouTube, audioOnly, path, status])

  const stage: PanelView['stage'] = statusQuery.isError
    ? 'error'
    : !status
      ? 'loading'
      : processing
        ? 'progress'
        : present.length > 0
          ? 'ready'
          : 'empty'

  const meta: PanelView['meta'] = processing
    ? {
        tone: 'busy',
        text: t('mediaOutputs.meta.busySubtitle', { progress: task?.progress ?? 0 }),
      }
    : present.length > 0
      ? { tone: 'has', text: t('mediaOutputs.meta.outputs', { count: present.length }) }
      : { tone: 'idle', text: t('mediaOutputs.meta.noSubtitle') }

  const downloadBilingual = async (source: SubtitleLang, to: SubtitleLang) => {
    const pendingKey = `${source}-${to}`
    setBilingualPending(pendingKey)
    try {
      const [sourceRes, targetRes] = await Promise.all([
        subtitleApi.file(path, source),
        subtitleApi.file(path, to),
      ])
      const merged = mergeBilingual(
        parseSrt(sourceRes.data.content),
        parseSrt(targetRes.data.content),
      )
      if (merged.length === 0) throw new Error('empty')
      const url = URL.createObjectURL(
        new Blob([cuesToSrt(merged)], { type: 'application/x-subrip' }),
      )
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `${fileStem}.bilingual-${to}.srt`
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch {
      toast.error(t('subtitle.bilingualFailed'))
    } finally {
      setBilingualPending(null)
    }
  }

  const positionLabel =
    line === 0 ? t('subtitle.positionShort.bottom') : t('subtitle.positionShort.percent', { value: line })
  const advancedSummary = t('subtitle.moreSummary', {
    model: t(`subtitle.modelShort.${modelSize}`),
    position: audioOnly ? '—' : positionLabel,
    keep: keepSource ? t('subtitle.on') : t('subtitle.off'),
  })

  const savedPlatform = platformResult?.items.filter((item) => item.status === 'saved') ?? []
  const missingPlatform = platformResult?.items.filter((item) => item.status === 'missing') ?? []

  let body: PanelView['body'] = null
  if (stage === 'loading') {
    body = <LoadingBlock label={t('mediaOutputs.loading')} />
  } else if (stage === 'error') {
    body = (
      <LoadErrorBlock
        title={t('mediaOutputs.loadFailed')}
        message={getApiErrorMessage(statusQuery.error)}
        retryLabel={t('mediaOutputs.retry')}
        onRetry={() => void statusQuery.refetch()}
      />
    )
  } else if (stage === 'progress' && task) {
    body = (
      <ProgressCard
        title={t('subtitle.progressTitle', { lang: t(`subtitle.lang.${task.target}`) })}
        progress={task.progress}
        aside={t('mediaOutputs.progressElapsed', { time: formatDuration(task.created_at, now) })}
        note={t('subtitle.progressNote')}
      />
    )
  } else if (status) {
    body = (
      <>
        {isYouTube && !audioOnly && (
          <Sect
            label={
              <span className="flex items-center gap-1.5">
                {t('subtitle.platform.title')}
                <span className="inline-flex h-[15px] items-center rounded bg-[#c4302b] px-1 text-[8.5px] font-semibold tracking-[0.02em] text-white">
                  YouTube
                </span>
              </span>
            }
            aside={t('subtitle.platform.autoHint')}
          >
            <div className="flex flex-col gap-2 rounded-[10px] border border-line bg-app-surface-2 px-2.5 py-2.5">
              <div className="flex flex-wrap gap-1.5">
                {LANGS.map((lang) => {
                  const exists = flags[lang]
                  return (
                    <Chip
                      key={lang}
                      active={platformLangs.includes(lang) && !exists}
                      disabled={exists || platformMutation.isPending}
                      badge={exists ? <Badge>{t('subtitle.platform.exists')}</Badge> : undefined}
                      onClick={() =>
                        setPlatformLangs((current) =>
                          current.includes(lang)
                            ? current.filter((item) => item !== lang)
                            : [...current, lang],
                        )
                      }
                    >
                      {t(`subtitle.lang.${lang}`)}
                    </Chip>
                  )
                })}
              </div>
              <p className="text-[10.5px] leading-[1.6] text-ink-muted">
                {t('subtitle.platform.hint')}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  className="h-7 gap-1 px-2.5 text-[11.5px]"
                  disabled={platformMutation.isPending || platformLangs.length === 0}
                  onClick={() => platformMutation.mutate()}
                >
                  {platformMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Download className="h-3.5 w-3.5" />
                  )}
                  {platformMutation.isPending
                    ? t('subtitle.platform.fetching')
                    : t('subtitle.platform.fetch')}
                </Button>
                <span className="text-[10px] text-ink-muted">
                  {platformLangs.length > 0
                    ? t('subtitle.platform.selected', { count: platformLangs.length })
                    : t('subtitle.platform.selectHint')}
                </span>
              </div>
              {platformResult?.rate_limited && (
                <div className="rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[10.5px] leading-4 text-warn">
                  {t('subtitle.platform.rateLimited')}
                </div>
              )}
              {platformResult?.error && (
                <ErrorNote>
                  {t('subtitle.platform.failed', { message: platformResult.error })}
                </ErrorNote>
              )}
              {savedPlatform.length > 0 && (
                <SuccessNote>
                  <span className="flex flex-wrap items-center gap-1.5">
                    {savedPlatform.map((item) => (
                      <span key={item.lang} className="inline-flex items-center gap-1">
                        <span className="font-mono text-[10px]">{item.filename}</span>
                        {item.auto && (
                          <span className="rounded border border-line-strong px-1 text-[9px] text-ink-muted">
                            {t('subtitle.platform.auto')}
                          </span>
                        )}
                      </span>
                    ))}
                    <span>{t('subtitle.platform.saved')}</span>
                  </span>
                </SuccessNote>
              )}
              {missingPlatform.length > 0 && (
                <div className="rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[10.5px] leading-4 text-warn">
                  {missingPlatform
                    .map((item) =>
                      t('subtitle.platform.missing', {
                        lang: t(`subtitle.lang.${item.lang}`),
                      }),
                    )
                    .join(' ')}{' '}
                  {t('subtitle.platform.missingHint')}
                </div>
              )}
            </div>
          </Sect>
        )}

        <Sect label={t('subtitle.generatedTitle')}>
          <div className="flex flex-wrap gap-1.5">
            {TARGETS.map((lang) => (
              <Chip
                key={lang}
                active={lang === target}
                badge={flags[lang] ? <Badge>{t('subtitle.generated')}</Badge> : undefined}
                onClick={() => {
                  setTarget(lang)
                  // 快速模式只出英文，切到别的语种就自动关掉，避免留下无效选择
                  if (lang !== 'en') setFastMode(false)
                }}
              >
                {t(`subtitle.lang.${lang}`)}
              </Chip>
            ))}
          </div>
          <p className="text-[10.5px] leading-[1.6] text-ink-muted">{t('subtitle.hint')}</p>
          {target === 'en' && (
            <div className="flex items-center justify-between gap-3 rounded-[10px] border border-line bg-app-surface px-2.5 py-2">
              <span className="min-w-0">
                <span className="block text-[11.5px] font-medium text-ink-secondary">
                  {t('subtitle.fastMode')}
                </span>
                <span className="mt-0.5 block text-[10px] leading-4 text-ink-muted">
                  {t('subtitle.fastModeDesc')}
                </span>
              </span>
              <Switch
                checked={fastMode}
                onCheckedChange={(value) => {
                  setFastMode(value)
                  if (value) setKeepSource(false)
                }}
                aria-label={t('subtitle.fastMode')}
              />
            </div>
          )}
          {target !== 'en' && (
            <div className="rounded-[10px] border border-line bg-app-surface px-2.5 py-2">
              <div className="flex items-center justify-between gap-3">
                <span className="min-w-0">
                  <span className="block text-[11.5px] font-medium text-ink-secondary">
                    {t('subtitle.highQuality')}
                  </span>
                  <span className="mt-0.5 block text-[10px] leading-4 text-ink-muted">
                    {t('subtitle.highQualityDesc')}
                  </span>
                </span>
                <Switch
                  checked={highQuality}
                  onCheckedChange={setHighQuality}
                  aria-label={t('subtitle.highQuality')}
                />
              </div>
              {llmMissing && (
                <p className="mt-1.5 text-[10px] leading-4 text-warn">
                  {t('subtitle.highQualityUnconfigured')}
                </p>
              )}
            </div>
          )}
        </Sect>

        {modelsMissing && (
          <div className="rounded-lg border border-warn/25 bg-warn-soft px-3 py-2.5">
            <p className="text-[11.5px] font-medium text-warn">{t('subtitle.modelsMissing')}</p>
            <ul className="mt-1 space-y-0.5 text-[10.5px] leading-4 text-ink-muted">
              {missingModels.includes('sense_voice') && <li>· {t('subtitle.asrModel')}</li>}
              {missingModels.includes('whisper') && (
                <li>
                  · {t('subtitle.whisperModel')} · {t(`subtitle.modelName.${modelSize}`)}
                </li>
              )}
              {missingModels.includes('translate') && <li>· {t('subtitle.translateModel')}</li>}
            </ul>
            <p
              className="mt-1.5 flex min-w-0 items-baseline gap-1 text-[10px] leading-4 text-ink-muted"
              title={models?.models_dir}
            >
              <span className="shrink-0">{t('subtitle.modelsDownloadTo')}</span>
              <span className="min-w-0 truncate font-mono text-ink-secondary">
                {models?.models_dir || '…'}
              </span>
            </p>
            {downloading ? (
              <div className="mt-2 space-y-1.5">
                <div className="flex items-center justify-between text-[10.5px] text-ink-muted">
                  <span className="inline-flex items-center gap-1.5">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    {t('subtitle.downloading')}
                  </span>
                  <span className="num">
                    {t('subtitle.sizeMb', {
                      size: Math.round((download?.bytes ?? 0) / 1048576),
                    })}
                    {' / '}
                    {t('subtitle.sizeMb', {
                      size: Math.round((download?.expected_bytes ?? 0) / 1048576),
                    })}
                  </span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                  <div
                    className="h-full rounded-full bg-ink transition-[width] duration-500"
                    style={{ width: `${download?.progress ?? 0}%` }}
                  />
                </div>
              </div>
            ) : (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={downloadMutation.isPending || pickModels.isPending}
                  onClick={() => downloadMutation.mutate()}
                >
                  {downloadMutation.isPending ? (
                    <Loader2 className="animate-spin" />
                  ) : (
                    <Download />
                  )}
                  {t('subtitle.downloadModels')}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={pickModels.isPending || downloadMutation.isPending}
                  onClick={() => pickModels.mutate()}
                >
                  {pickModels.isPending ? <Loader2 className="animate-spin" /> : <FolderOpen />}
                  {t('subtitle.chooseDir')}
                </Button>
              </div>
            )}
            {!downloading && download?.status === 'failed' && download.error && (
              <p className="mt-1.5 text-[10.5px] leading-4 text-bad">{download.error}</p>
            )}
          </div>
        )}

        <div className="flex flex-col gap-1.5">
          <button
            type="button"
            onClick={() => setAdvanced((value) => !value)}
            className="flex items-center justify-between gap-2.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2 text-left transition-colors hover:border-line-strong"
          >
            <span className="min-w-0 truncate text-[11px] text-ink-muted">
              <b className="mr-1.5 font-medium text-ink-secondary">{t('subtitle.moreOptions')}</b>
              {advancedSummary}
            </span>
            <ChevronDown
              className={`h-3.5 w-3.5 flex-none text-ink-muted transition-transform ${advanced ? 'rotate-180' : ''}`}
            />
          </button>

          {advanced && (
            <div className="flex flex-col gap-1.5">
              {(needsWhisper || !senseVoiceReady) && (
                <div className="flex items-center justify-between gap-3 rounded-lg border border-line px-2.5 py-2">
                  <span className="shrink-0 text-[11.5px] text-ink-secondary">
                    {t('subtitle.modelLabel')}
                  </span>
                  <Select
                    value={modelSize}
                    onValueChange={(value) => setModelSize(value as SubtitleModelSize)}
                  >
                    <SelectTrigger
                      className="h-7 w-[168px] text-[11.5px]"
                      aria-label={t('subtitle.modelLabel')}
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {MODEL_SIZES.map((size) => {
                        const tier = models?.whisper_tiers?.find((item) => item.size === size)
                        const state = tier
                          ? ` · ${tier.ready ? t('subtitle.modelDownloaded') : t('subtitle.modelNotDownloaded')}`
                          : ''
                        return (
                          <SelectItem key={size} value={size}>
                            {`${t(`subtitle.modelName.${size}`)}${state}`}
                          </SelectItem>
                        )
                      })}
                    </SelectContent>
                  </Select>
                </div>
              )}

              {!audioOnly && (
                <div className="flex items-center justify-between gap-3 rounded-lg border border-line px-2.5 py-2">
                  <span className="min-w-0">
                    <span className="block text-[11.5px] text-ink-secondary">
                      {t('subtitle.position')}
                    </span>
                    <span className="mt-0.5 block text-[10px] leading-4 text-ink-muted">
                      {t('subtitle.positionDesc')}
                    </span>
                  </span>
                  <SubtitlePositionSelect compact />
                </div>
              )}

              <div
                className={cn(
                  'flex items-center justify-between gap-3 rounded-lg border border-line px-2.5 py-2',
                  fastMode && 'opacity-60',
                )}
              >
                <span className="min-w-0">
                  <span className="block text-[11.5px] text-ink-secondary">
                    {t('subtitle.keepSource')}
                  </span>
                  <span className="mt-0.5 block text-[10px] leading-4 text-ink-muted">
                    {fastMode ? t('subtitle.fastModeNoSource') : t('subtitle.keepSourceDesc')}
                  </span>
                </span>
                <Switch
                  checked={keepSource}
                  disabled={fastMode}
                  onCheckedChange={setKeepSource}
                  aria-label={t('subtitle.keepSource')}
                />
              </div>

              <div className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
                <div className="flex items-center justify-between gap-2 text-[10px] text-ink-muted">
                  <span className="shrink-0">{t('subtitle.modelsDir')}</span>
                  <span
                    className="min-w-0 truncate font-mono text-ink-faint"
                    title={models?.models_dir}
                  >
                    {models?.models_dir || '…'}
                  </span>
                </div>
                <div className="mt-1 flex items-center justify-between gap-2 text-[10px] text-ink-muted">
                  <span className="shrink-0">{t('subtitle.device')}</span>
                  <span
                    className={models?.device === 'cuda' ? 'text-good' : 'text-ink-faint'}
                    title={
                      models?.device === 'cuda'
                        ? t('subtitle.deviceGpuHint')
                        : t('subtitle.deviceCpuHint')
                    }
                  >
                    {models?.device === 'cuda'
                      ? t('subtitle.deviceGpu')
                      : t('subtitle.deviceCpu')}
                  </span>
                </div>
                {models && !modelsMissing && !downloading && (
                  <p className="mt-1 text-[10px] text-good">{t('subtitle.modelsReady')}</p>
                )}
                {senseVoiceRuntimeMissing && (
                  <p className="mt-1 text-[10px] leading-4 text-warn">
                    {t('subtitle.runtimeMissing')}
                  </p>
                )}
              </div>
            </div>
          )}
        </div>

        {task?.status === 'failed' && (
          <ErrorNote>{task.error || t('subtitle.generateFailed')}</ErrorNote>
        )}

        {present.length > 0 && (
          <Sect label={t('subtitle.existing')} aside={t('mediaOutputs.alongside')}>
            <div className="flex flex-col gap-1.5">
              {present.map((lang) => (
                <div
                  key={lang}
                  className="flex items-center gap-2.5 rounded-[9px] border border-line bg-app-surface px-2.5 py-2"
                >
                  <span className="grid h-[26px] w-[26px] flex-none place-items-center rounded-[7px] bg-app-surface-3 text-ink-secondary">
                    <Captions className="h-3.5 w-3.5" />
                  </span>
                  <span className="min-w-0 flex-1 text-[11.5px] text-ink">
                    {`${fileStem}.${lang}.srt`}
                  </span>
                  <MiniButton
                    icon={<Download className="h-3 w-3" />}
                    href={subtitleApi.downloadUrl(path, lang)}
                    download
                  >
                    {t('subtitle.download')}
                  </MiniButton>
                </div>
              ))}
              {bilingualPairs.map(({ source, target: to }) => {
                const pendingKey = `${source}-${to}`
                return (
                  <div
                    key={pendingKey}
                    className="flex items-center gap-2.5 rounded-[9px] border border-line bg-app-surface px-2.5 py-2"
                  >
                    <span className="grid h-[26px] w-[26px] flex-none place-items-center rounded-[7px] bg-app-surface-3 text-ink-secondary">
                      <Captions className="h-3.5 w-3.5" />
                    </span>
                    <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">
                      {t('subtitle.track.bilingual', {
                        source: t(`subtitle.lang.${source}`),
                        target: t(`subtitle.lang.${to}`),
                      })}{' '}
                      <Badge>{t('subtitle.bilingualBadge')}</Badge>
                    </span>
                    <MiniButton
                      icon={
                        bilingualPending === pendingKey ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Download className="h-3 w-3" />
                        )
                      }
                      disabled={bilingualPending !== null}
                      onClick={() => void downloadBilingual(source, to)}
                    >
                      {t('subtitle.download')}
                    </MiniButton>
                  </div>
                )
              })}
            </div>
            {!audioOnly && (
              <p className="text-[10.5px] text-ink-faint">{t('subtitle.loadedHint')}</p>
            )}
          </Sect>
        )}

        {!audioOnly && present.length > 0 && burnOptions.length > 0 && (
          <Sect label={t('subtitle.burn.title')} aside={t('subtitle.burn.qualityNote')}>
            <div className="flex flex-col gap-2 rounded-[10px] border border-line bg-app-surface-2 px-2.5 py-2.5">
              <div className="flex flex-wrap gap-1.5">
                {burnOptions.map((option) => (
                  <Chip
                    key={option.langs.join('+')}
                    active={option.langs.join('+') === burnChoice?.langs.join('+')}
                    disabled={burning || burnMutation.isPending}
                    onClick={() => setBurnLangs(option.langs)}
                  >
                    {option.label}
                  </Chip>
                ))}
              </div>
              <p className="text-[10.5px] leading-[1.6] text-ink-muted">{t('subtitle.burn.hint')}</p>
              {burning && burnTask ? (
                <div className="flex flex-col gap-1.5">
                  <div className="flex items-center justify-between text-[10.5px] text-ink-muted">
                    <span className="inline-flex items-center gap-1.5">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      {t('subtitle.burn.progress', { progress: burnTask.progress })}
                    </span>
                    <span className="num">{formatDuration(burnTask.created_at, now)}</span>
                  </div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                    <div
                      className="h-full rounded-full bg-ink transition-[width] duration-500"
                      style={{ width: `${burnTask.progress}%` }}
                    />
                  </div>
                  <div className="flex items-start justify-between gap-2">
                    <span className="min-w-0 text-[10px] leading-4 text-ink-muted">
                      {t('subtitle.burn.runningNote')}
                    </span>
                    <MiniButton
                      icon={<X className="h-3 w-3" />}
                      disabled={cancelBurnMutation.isPending}
                      onClick={() => void cancelBurnMutation.mutate(burnTask.id)}
                    >
                      {t('subtitle.burn.cancel')}
                    </MiniButton>
                  </div>
                </div>
              ) : (
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    className="h-7 gap-1 px-2.5 text-[11.5px]"
                    disabled={burnMutation.isPending || !burnChoice}
                    onClick={() => burnChoice && burnMutation.mutate(burnChoice.langs)}
                  >
                    {burnMutation.isPending ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Film className="h-3.5 w-3.5" />
                    )}
                    {burnMutation.isPending
                      ? t('subtitle.burn.starting')
                      : t('subtitle.burn.start')}
                  </Button>
                  <span className="text-[10px] text-ink-muted">{t('subtitle.burn.playHint')}</span>
                </div>
              )}
              {burnTask?.status === 'failed' && burnTask.error && (
                <ErrorNote>
                  {t('subtitle.burn.failed', { message: burnTask.error })}
                </ErrorNote>
              )}
              {burnTask?.status === 'completed' && burnOutputs.length === 0 && (
                <SuccessNote>
                  {t('subtitle.burn.done', { file: burnTask.output_name })}
                </SuccessNote>
              )}
              {burnOutputs.length > 0 && (
                <div className="flex flex-col gap-1.5">
                  {burnOutputs.map((output) => (
                    <div
                      key={output.path}
                      className="flex items-center gap-2 rounded-[9px] border border-line bg-app-surface px-2.5 py-2"
                    >
                      <span className="grid h-[26px] w-[26px] flex-none place-items-center rounded-[7px] bg-app-surface-3 text-ink-secondary">
                        <Film className="h-3.5 w-3.5" />
                      </span>
                      <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">
                        {output.filename}
                      </span>
                      <MiniButton
                        icon={<Play className="h-3 w-3" />}
                        onClick={() => setPlayBurn(output)}
                      >
                        {t('subtitle.burn.play')}
                      </MiniButton>
                      <MiniButton
                        icon={<FolderOpen className="h-3 w-3" />}
                        disabled={revealBurn.isPending}
                        onClick={() => revealBurn.mutate(output.path)}
                      >
                        {t('subtitle.burn.openFolder')}
                      </MiniButton>
                      <MiniButton
                        icon={<Download className="h-3 w-3" />}
                        href={burnMediaUrl(output.path, true)}
                        download
                      >
                        {t('subtitle.burn.download')}
                      </MiniButton>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Sect>
        )}

        {playBurn && (
          <VideoStage
            src={burnMediaUrl(playBurn.path)}
            title={playBurn.filename}
            exitLabel={t('detail.exitFullscreen', { defaultValue: '退出全屏' })}
            onClose={() => setPlayBurn(null)}
          />
        )}

        {present.length === 0 && (
          <EmptyBlock
            icon={<Captions className="h-3.5 w-3.5" />}
            title={t('subtitle.emptyTitle')}
            text={t('subtitle.emptyText')}
          />
        )}

        {startMutation.isError && (
          <ErrorNote>
            {t('subtitle.startFailed', { message: getApiErrorMessage(startMutation.error) })}
          </ErrorNote>
        )}

        <HintBox>{t('mediaOutputs.hint.subtitle')}</HintBox>
      </>
    )
  }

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
  } else if (stage === 'ready' && flags[target]) {
    footer = (
      <div className="ml-auto flex items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1.5 px-3 text-[12px]"
          disabled={startMutation.isPending || modelsMissing || downloading || llmMissing}
          onClick={() => startMutation.mutate()}
        >
          {startMutation.isPending ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RotateCcw className="h-3.5 w-3.5" />
          )}
          {t('mediaOutputs.againSubtitle')}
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
          {stage === 'ready' ? t('mediaOutputs.done') : t('mediaOutputs.close')}
        </Button>
        <div className="flex-1" />
        <Button
          size="sm"
          className="h-8 gap-1.5 px-3 text-[12px]"
          disabled={!path || startMutation.isPending || statusQuery.isLoading || modelsQuery.isLoading || modelsMissing || downloading || llmMissing}
          onClick={() => startMutation.mutate()}
        >
          {startMutation.isPending ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Captions className="h-3.5 w-3.5" />
          )}
          {modelsMissing
            ? t('subtitle.downloadFirst')
            : llmMissing
              ? t('subtitle.highQualityNeedSetup')
              : t('mediaOutputs.startSubtitle')}
        </Button>
      </>
    )
  }

  return {
    stage,
    meta,
    body,
    footer,
    loaded: statusQuery.isFetched || statusQuery.isError,
    busy: Boolean(processing),
    status,
    models,
  }
}
