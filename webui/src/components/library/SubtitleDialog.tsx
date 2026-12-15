import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Captions, Download, FolderOpen, Loader2 } from 'lucide-react'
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
import { companionApi, modelSettingsApi, subtitleApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cuesToSrt, mergeBilingual, parseSrt } from '@/lib/subtitles'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { SubtitlePositionSelect } from '@/components/ui/subtitle-position-select'
import type {
  SubtitleLang,
  SubtitleModelSize,
  SubtitleStatusResponse,
  SubtitleTarget,
  SubtitleTask,
} from '@/types/subtitle'

interface SubtitleDialogProps {
  path: string
  title: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onGenerated?: () => void
  /** 纯音频没有画面，隐藏「字幕显示位置」这类只对视频有意义的选项 */
  audio?: boolean
}

const TARGETS: SubtitleTarget[] = ['zh', 'en', 'ko', 'ja']
const LANGS: SubtitleLang[] = ['zh', 'en', 'ko', 'ja']
const MODEL_SIZES: SubtitleModelSize[] = ['small', 'medium', 'large-v3']
const STAGES = [
  'extracting',
  'loading_model',
  'transcribing',
  'loading_translate',
  'translating',
  'writing',
] as const

function subtitleFlags(status?: SubtitleStatusResponse): Record<SubtitleLang, boolean> {
  return {
    zh: Boolean(status?.has_zh),
    en: Boolean(status?.has_en),
    ko: Boolean(status?.has_ko),
    ja: Boolean(status?.has_ja),
  }
}

export function SubtitleDialog({ path, title, open, onOpenChange, onGenerated, audio }: SubtitleDialogProps) {
  const { t } = useTranslation('library')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()
  const [target, setTarget] = useState<SubtitleTarget>('en')
  const [keepSource, setKeepSource] = useState(false)
  // 默认离线（本地 M2M100）；勾上才把字幕分批发给设置页配置的大模型
  const [highQuality, setHighQuality] = useState(false)
  const [modelSize, setModelSize] = useState<SubtitleModelSize>('small')
  const [task, setTask] = useState<SubtitleTask | null>(null)
  const [bilingualPending, setBilingualPending] = useState<string | null>(null)
  const modelInitialized = useRef(false)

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
      return
    }
    setTask(statusQuery.data?.task ?? null)
  }, [open, statusQuery.data])

  const activeId = task && (task.status === 'processing' || task.status === 'queued') ? task.id : null
  const taskQuery = useQuery({
    queryKey: ['subtitleTask', activeId],
    queryFn: async () => (await subtitleApi.task(activeId as string)).data,
    enabled: Boolean(activeId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'processing' || status === 'queued' ? 1200 : false
    },
    refetchIntervalInBackground: true,
  })

  useEffect(() => {
    const live = taskQuery.data
    if (!live) return
    setTask(live)
    if (live.status === 'completed') {
      toast.success(t(audio ? 'subtitle.completedAudio' : 'subtitle.completed'))
      void queryClient.invalidateQueries({ queryKey: ['subtitleStatus', path] })
      void queryClient.invalidateQueries({ queryKey: ['subtitleFiles', path] })
      onGenerated?.()
    }
  }, [taskQuery.data, onGenerated, path, queryClient, t, audio])

  const startMutation = useMutation({
    mutationFn: async () =>
      (
        await subtitleApi.generate(
          path,
          target,
          keepSource,
          modelSize,
          false,
          highQuality && target !== 'en',
        )
      ).data,
    onSuccess: (data) => {
      setTask(data)
      // 识别要跑很久，别把人锁在弹窗里：任务转后台，进度去任务页看
      onOpenChange(false)
      toast.success(t('subtitle.backgroundStarted'))
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error) || t('subtitle.generateFailed'))
    },
  })
  const cancelMutation = useMutation({
    mutationFn: async (taskId: string) => (await subtitleApi.cancel(taskId)).data,
    onSuccess: (data) => setTask(data),
  })
  const downloadMutation = useMutation({
    mutationFn: async () => {
      const wanted = missingModels.length > 0 ? missingModels : 'all'
      return (await subtitleApi.downloadModels(wanted, modelSize)).data
    },
    onSuccess: (data) => {
      queryClient.setQueryData(['subtitleModels'], data)
      downloadStatusRef.current = data.download.status
      if (data.download.status === 'completed') {
        toast.success(t('subtitle.downloadDone'))
      }
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error) || t('subtitle.downloadFailed'))
    },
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

  const downloadStatusRef = useRef<string>('idle')
  useEffect(() => {
    const state = download?.status ?? 'idle'
    if (state === 'completed' && downloadStatusRef.current === 'downloading') {
      toast.success(t('subtitle.downloadDone'))
      void queryClient.invalidateQueries({ queryKey: ['subtitleModels'] })
      void queryClient.invalidateQueries({ queryKey: ['subtitleStatus', path] })
    }
    if (state === 'failed' && downloadStatusRef.current === 'downloading' && download?.error) {
      toast.error(download.error)
    }
    downloadStatusRef.current = state
  }, [download?.status, download?.error, path, queryClient, t])

  const processing = task?.status === 'processing' || task?.status === 'queued'
  const flags = subtitleFlags(status)
  const present = LANGS.filter((lang) => flags[lang])
  const hasExisting = present.length > 0
  const bilingualPairs = TARGETS.filter((lang) => flags[lang]).flatMap((lang) => {
    // 源轨优先中文；目标本身就是中文时，退到另一种已有语种当源（英文原轨 + 中文译文）
    const source =
      flags.zh && lang !== 'zh'
        ? 'zh'
        : LANGS.find((item) => item !== lang && flags[item])
    return source ? [{ source, target: lang }] : []
  })
  const fileStem = path.split('/').pop()?.replace(/\.[^.]+$/, '') || 'subtitles'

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
  const stageLabel =
    task?.status === 'queued'
      ? t('subtitle.stage.queued')
      : task?.stage && (STAGES as readonly string[]).includes(task.stage)
        ? t(`subtitle.stage.${task.stage}`)
        : t('subtitle.stage.queued')

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex w-full max-w-md flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-line px-5 py-3.5">
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <Captions className="h-4 w-4" />
            {audio ? t('subtitle.audioTitle') : t('subtitle.title')}
          </DialogTitle>
          <DialogDescription className="line-clamp-1 text-[12px]">
            {title}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 px-5 py-4">
          {processing && task ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2 text-[12.5px] text-ink-secondary">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span className="font-medium text-ink">{t(`subtitle.lang.${task.target}`)}</span>
                <span>{stageLabel}</span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
                <div
                  className="h-full rounded-full bg-ink transition-[width] duration-500"
                  style={{ width: `${task.progress}%` }}
                />
              </div>
              <div className="num flex items-center justify-between text-[11px] text-ink-muted">
                <span>{task.progress}%</span>
                {task.duration > 0 && (
                  <span>{t('subtitle.duration', { seconds: Math.round(task.duration) })}</span>
                )}
              </div>
              <p className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5 text-[11.5px] leading-5 text-ink-muted">
                {t('subtitle.progressNote')}
              </p>
            </div>
          ) : (
            <>
              <div className="space-y-1.5">
                <label
                  htmlFor="subtitle-target"
                  className="block text-[11.5px] font-medium text-ink-secondary"
                >
                  {t('subtitle.targetLabel')}
                </label>
                <Select
                  value={target}
                  onValueChange={(value) => setTarget(value as SubtitleTarget)}
                >
                  <SelectTrigger id="subtitle-target" aria-label={t('subtitle.targetLabel')}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {TARGETS.map((lang) => (
                      <SelectItem key={lang} value={lang}>
                        {t(`subtitle.lang.${lang}`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              {(needsWhisper || !senseVoiceReady) && (
                <div className="space-y-1.5">
                  <label
                    htmlFor="subtitle-model"
                    className="block text-[11.5px] font-medium text-ink-secondary"
                  >
                    {t('subtitle.modelLabel')}
                  </label>
                  <Select
                    value={modelSize}
                    onValueChange={(value) => setModelSize(value as SubtitleModelSize)}
                  >
                    <SelectTrigger id="subtitle-model" aria-label={t('subtitle.modelLabel')}>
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
                  <p className="text-[11px] leading-4 text-ink-faint">
                    {t(needsWhisper ? 'subtitle.modelDescTranslate' : 'subtitle.modelDesc')}
                  </p>
                </div>
              )}
              {!audio && (
                <div className="flex items-center justify-between gap-3 rounded-lg border border-line px-3 py-2.5">
                  <div className="min-w-0">
                    <p className="text-[12.5px] font-medium text-ink">{t('subtitle.position')}</p>
                    <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
                      {t('subtitle.positionDesc')}
                    </p>
                  </div>
                  <SubtitlePositionSelect />
                </div>
              )}
              {target !== 'en' && (
                <div className="rounded-lg border border-line px-3 py-2.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[12.5px] font-medium text-ink">
                        {t('subtitle.highQuality')}
                      </p>
                      <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
                        {t('subtitle.highQualityDesc')}
                      </p>
                    </div>
                    <Switch
                      checked={highQuality}
                      onCheckedChange={setHighQuality}
                      aria-label={t('subtitle.highQuality')}
                    />
                  </div>
                  {llmMissing && (
                    <p className="mt-2 text-[10.5px] leading-4 text-warn">
                      {t('subtitle.highQualityUnconfigured')}
                    </p>
                  )}
                </div>
              )}
              <div className="flex items-start justify-between gap-3 rounded-lg border border-line px-3 py-2.5">
                <div className="min-w-0">
                  <p className="text-[12.5px] font-medium text-ink">{t('subtitle.keepSource')}</p>
                  <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
                    {t('subtitle.keepSourceDesc')}
                  </p>
                </div>
                <Switch
                  checked={keepSource}
                  onCheckedChange={setKeepSource}
                  aria-label={t('subtitle.keepSource')}
                />
              </div>
              <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
                <p className="text-[11px] leading-5 text-ink-muted">{t('subtitle.localOnly')}</p>
                <div className="mt-2 flex items-center justify-between gap-2 text-[10.5px] text-ink-muted">
                  <span className="shrink-0">{t('subtitle.modelsDir')}</span>
                  <span
                    className="min-w-0 truncate font-mono text-ink-faint"
                    title={models?.models_dir}
                  >
                    {models?.models_dir || '…'}
                  </span>
                </div>
                <div className="mt-1 flex items-center justify-between gap-2 text-[10.5px] text-ink-muted">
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
                {downloading ? (
                  <div className="mt-2 space-y-1.5">
                    <div className="flex items-center justify-between text-[11px] text-ink-muted">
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
                ) : modelsMissing ? (
                  <div className="mt-2 space-y-2">
                    <p className="text-[11.5px] text-warn">{t('subtitle.modelsMissing')}</p>
                    <ul className="space-y-0.5 text-[10.5px] text-ink-muted">
                      {missingModels.includes('sense_voice') && (
                        <li>· {t('subtitle.asrModel')}</li>
                      )}
                      {missingModels.includes('whisper') && (
                        <li>
                          · {t('subtitle.whisperModel')} ·{' '}
                          {t(`subtitle.modelName.${modelSize}`)}
                        </li>
                      )}
                      {missingModels.includes('translate') && (
                        <li>· {t('subtitle.translateModel')}</li>
                      )}
                    </ul>
                    <p
                      className="flex min-w-0 items-baseline gap-1 text-[10px] text-ink-muted"
                      title={models?.models_dir}
                    >
                      <span className="shrink-0">{t('subtitle.modelsDownloadTo')}</span>
                      <span className="min-w-0 truncate font-mono text-ink-secondary">
                        {models?.models_dir || '…'}
                      </span>
                    </p>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={pickModels.isPending || downloadMutation.isPending}
                        onClick={() => pickModels.mutate()}
                      >
                        {pickModels.isPending ? (
                          <Loader2 className="animate-spin" />
                        ) : (
                          <FolderOpen />
                        )}
                        {t('subtitle.chooseDir')}
                      </Button>
                      <Button
                        size="sm"
                        disabled={downloadMutation.isPending}
                        onClick={() => downloadMutation.mutate()}
                      >
                        {downloadMutation.isPending ? (
                          <Loader2 className="animate-spin" />
                        ) : (
                          <Download />
                        )}
                        {t('subtitle.downloadModels')}
                      </Button>
                    </div>
                  </div>
                ) : senseVoiceRuntimeMissing ? (
                  <p className="mt-1.5 text-[10.5px] leading-4 text-warn">
                    {t('subtitle.runtimeMissing')}
                  </p>
                ) : models ? (
                  <p className="mt-1.5 text-[10.5px] text-good">{t('subtitle.modelsReady')}</p>
                ) : null}
                {!downloading && download?.status === 'failed' && download.error && (
                  <p className="mt-1.5 text-[10.5px] leading-4 text-bad">{download.error}</p>
                )}
              </div>
              {task?.status === 'failed' && (
                <p className="rounded-lg border border-bad/40 bg-bad-soft/20 px-3 py-2.5 text-[11.5px] leading-5 text-bad">
                  {task.error || t('subtitle.generateFailed')}
                </p>
              )}
              {hasExisting && (
                <div className="space-y-1.5">
                  <p className="text-[11.5px] font-medium text-ink-secondary">
                    {t('subtitle.existing')}
                  </p>
                  {present.map((lang) => (
                    <div
                      key={lang}
                      className="flex items-center justify-between rounded-lg border border-line px-3 py-2"
                    >
                      <span className="text-[12px] text-ink-secondary">
                        {t(`subtitle.track.${lang}`)}
                      </span>
                      <Button size="sm" variant="outline" asChild>
                        <a href={subtitleApi.downloadUrl(path, lang)} download>
                          <Download className="h-3.5 w-3.5" />
                          {t('subtitle.download')}
                        </a>
                      </Button>
                    </div>
                  ))}
                  {bilingualPairs.map(({ source, target: to }) => {
                    const pendingKey = `${source}-${to}`
                    return (
                      <div
                        key={pendingKey}
                        className="flex items-center justify-between rounded-lg border border-line px-3 py-2"
                      >
                        <span className="text-[12px] text-ink-secondary">
                          {t('subtitle.track.bilingual', {
                            source: t(`subtitle.lang.${source}`),
                            target: t(`subtitle.lang.${to}`),
                          })}
                        </span>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={bilingualPending !== null}
                          onClick={() => void downloadBilingual(source, to)}
                        >
                          {bilingualPending === pendingKey ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Download className="h-3.5 w-3.5" />
                          )}
                          {t('subtitle.download')}
                        </Button>
                      </div>
                    )
                  })}
                  {!audio && (
                    <p className="text-[11px] text-ink-faint">{t('subtitle.loadedHint')}</p>
                  )}
                </div>
              )}
            </>
          )}
        </div>

        <DialogFooter className="border-t border-line bg-app-surface px-5 py-3">
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            {tc('action.close')}
          </Button>
          {processing && task ? (
            <Button
              variant="outline"
              size="sm"
              disabled={cancelMutation.isPending}
              onClick={() => cancelMutation.mutate(task.id)}
            >
              {t('subtitle.cancel')}
            </Button>
          ) : (
            <Button
              size="sm"
              disabled={
                !path ||
                startMutation.isPending ||
                statusQuery.isLoading ||
                modelsQuery.isLoading ||
                modelsMissing ||
                llmMissing ||
                downloading
              }
              onClick={() => startMutation.mutate()}
            >
              {startMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {modelsMissing
                ? t('subtitle.downloadFirst')
                : llmMissing
                  ? t('subtitle.highQualityNeedSetup')
                  : flags[target]
                    ? t('subtitle.regenerate')
                    : t('subtitle.start')}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}