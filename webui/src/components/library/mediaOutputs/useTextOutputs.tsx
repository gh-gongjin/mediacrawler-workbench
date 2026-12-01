import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Check,
  Copy,
  Download,
  FileText,
  FolderOpen,
  Loader2,
  RotateCcw,
  Sparkles,
  Type,
  Undo2,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { companionApi, subtitleApi, textExtractApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatDuration } from '@/lib/format'
import { useNow } from '@/hooks/useCrawler'
import type { SubtitleStatusResponse } from '@/types/subtitle'
import type {
  TextExtractInspect,
  TextExtractTarget,
  TextExtractTask,
  TextPolishResponse,
} from '@/types/textExtract'
import { MiniButton, ProgressCard, EmptyBlock, ErrorNote, HintBox, LoadErrorBlock, LoadingBlock, Sect, SuccessNote } from './PanelBits'
import type { PanelView } from './types'

const TEXT_STAGES = [
  'preparing',
  'extracting',
  'loading_model',
  'transcribing',
  'reading',
  'writing',
] as const

// 窄面板里差异清单最多铺 12 行，其余用「还有 N 处」收口
const DIFF_ROWS = 12
type Feedback = { tone: 'good' | 'bad'; text: string } | null

interface Options {
  path: string
  target: TextExtractTarget
  open: boolean
  onClose: () => void
  onFinished?: () => void
}

export function useTextOutputs({
  path,
  target,
  open,
  onClose,
  onFinished,
}: Options): PanelView & {
  inspect?: TextExtractInspect
  status?: SubtitleStatusResponse
} {
  const { t } = useTranslation('library')
  const queryClient = useQueryClient()
  const targetKey = `${target.source_kind}:${target.source_ref}`
  const inspectKey = ['textExtractInspect', target.source_kind, target.source_ref]
  const [task, setTask] = useState<TextExtractTask | null>(null)
  const [copied, setCopied] = useState(false)
  const [polishReview, setPolishReview] = useState<TextPolishResponse | null>(null)
  // 操作反馈一律落在面板里：校对相关贴着文字卡，模型相关贴着模型区
  const [polishFeedback, setPolishFeedback] = useState<Feedback>(null)
  const [modelFeedback, setModelFeedback] = useState<Feedback>(null)
  const [showOriginal, setShowOriginal] = useState(false)

  const inspectQuery = useQuery({
    queryKey: inspectKey,
    queryFn: async () => (await textExtractApi.inspect(target)).data,
    enabled: open,
    staleTime: 0,
    retry: false,
  })
  const inspect = inspectQuery.data

  // 与字幕面板共用同一份状态缓存：文字提取会优先复用已有字幕
  const statusQuery = useQuery({
    queryKey: ['subtitleStatus', path],
    queryFn: async () => (await subtitleApi.status(path)).data,
    enabled: open && Boolean(path),
    staleTime: 30_000,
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
  const modelSize = models?.whisper.size ?? 'small'
  // 两套识别引擎任一就绪即可提取文字；权重齐了但推理组件缺失仍只算可回退
  const voiceFiles = Boolean(models?.sense_voice?.ready)
  const senseVoiceReady = voiceFiles && models?.sense_voice?.runtime !== false
  const whisperReady = Boolean(models?.whisper.ready)
  const asrReady = senseVoiceReady || whisperReady
  const downloading = models?.download.status === 'downloading'

  useEffect(() => {
    setTask(null)
    setCopied(false)
    setPolishReview(null)
    setPolishFeedback(null)
    setModelFeedback(null)
    setShowOriginal(false)
  }, [targetKey])

  useEffect(() => {
    if (!inspect) return
    setTask(inspect.task)
  }, [inspect])

  useEffect(() => {
    if (!copied) return
    const timer = window.setTimeout(() => setCopied(false), 1600)
    return () => window.clearTimeout(timer)
  }, [copied])

  const activeId =
    task && (task.status === 'processing' || task.status === 'queued') ? task.id : null
  const taskQuery = useQuery({
    queryKey: ['textExtractTask', activeId],
    queryFn: async () => (await textExtractApi.task(activeId as string)).data,
    enabled: Boolean(activeId),
    refetchInterval: (query) => {
      const state = query.state.data?.status
      return state === 'processing' || state === 'queued' ? 1200 : false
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
        await textExtractApi.start({
          source_kind: target.source_kind,
          source_ref: target.source_ref,
          force,
        })
      ).data,
    onSuccess: (data) => {
      setTask(data)
      setPolishReview(null)
    },
  })

  const cancelMutation = useMutation({
    mutationFn: async (taskId: string) => (await textExtractApi.cancel(taskId)).data,
    onSuccess: (data) => {
      setTask(data)
      void queryClient.invalidateQueries({ queryKey: inspectKey })
      void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
    },
  })

  const downloadMutation = useMutation({
    mutationFn: async () => (await subtitleApi.downloadModels('sense_voice')).data,
    onSuccess: (data) => {
      queryClient.setQueryData(['subtitleModels'], data)
      setModelFeedback(null)
    },
    onError: (error: unknown) =>
      setModelFeedback({ tone: 'bad', text: getApiErrorMessage(error) }),
  })
  const pickModels = useMutation({
    mutationFn: async () => (await companionApi.pickModelsDir()).data,
    onSuccess: (config) => {
      if (!config.picked) {
        if (config.error) setModelFeedback({ tone: 'bad', text: config.error })
        return
      }
      setModelFeedback({
        tone: 'good',
        text: t('subtitle.modelsDirChanged', { path: config.models_dir }),
      })
      void queryClient.invalidateQueries({ queryKey: ['subtitleModels'] })
      void queryClient.invalidateQueries({ queryKey: ['modelsConfig'] })
    },
    onError: (error: unknown) =>
      setModelFeedback({ tone: 'bad', text: getApiErrorMessage(error) }),
  })

  const outputs = inspect?.outputs ?? []
  const output = outputs[0]
  const hasSubtitles = Boolean(
    status?.has_zh || status?.has_en || status?.has_ko || status?.has_ja,
  )
  const noAudio = inspect?.has_audio === false && !hasSubtitles
  // 多语种引擎缺失时也要提示：否则会静默回退到旧的 Whisper，质量差却毫无说明
  const showModelPrompt = Boolean(models) && !senseVoiceReady && !hasSubtitles
  // 两套引擎都没有才拦住「提取文字」；有 Whisper 可回退就照常能用
  const asrBlocked = Boolean(models) && !asrReady && !hasSubtitles
  const active = task?.status === 'processing' || task?.status === 'queued'
  const now = useNow(active)
  const failed = task?.status === 'failed'
  const stage: PanelView['stage'] = inspectQuery.isError
    ? 'error'
    : !inspect
      ? 'loading'
      : active
        ? 'progress'
        : outputs.length > 0
          ? 'ready'
          : 'empty'

  const meta: PanelView['meta'] = active
    ? {
        tone: 'busy',
        text: t('mediaOutputs.meta.busyText', { progress: task?.progress ?? 0 }),
      }
    : output
      ? {
          tone: 'has',
          text: t('mediaOutputs.meta.chars', { count: output.char_count }),
        }
      : { tone: 'idle', text: t('mediaOutputs.meta.none') }

  const fileKey = [
    'textExtractFile',
    target.source_kind,
    target.source_ref,
    output?.task_id ?? '',
  ]
  const contentQuery = useQuery({
    queryKey: fileKey,
    queryFn: async () => (await textExtractApi.file(target)).data,
    enabled: open && stage === 'ready' && Boolean(output),
    staleTime: 30_000,
    retry: false,
  })

  const refreshAfterPolish = () => {
    void queryClient.invalidateQueries({ queryKey: fileKey })
    void queryClient.invalidateQueries({ queryKey: inspectKey })
    void queryClient.invalidateQueries({ queryKey: ['mediaOutputsSummary'] })
  }

  const polishMutation = useMutation({
    mutationFn: async () => (await textExtractApi.polish(target)).data,
    onSuccess: (data) => {
      setPolishReview(data)
      setShowOriginal(false)
      setPolishFeedback(null)
    },
    onError: (error: unknown) =>
      setPolishFeedback({
        tone: 'bad',
        text: t('textExtract.polishFailed', { message: getApiErrorMessage(error) }),
      }),
  })

  const applyPolishMutation = useMutation({
    mutationFn: async (content: string) =>
      (await textExtractApi.applyPolish({ ...target, content })).data,
    onSuccess: (data) => {
      setPolishReview(null)
      setShowOriginal(false)
      queryClient.setQueryData(fileKey, data)
      refreshAfterPolish()
      setPolishFeedback({ tone: 'good', text: t('textExtract.polishApplied') })
    },
    onError: (error: unknown) =>
      setPolishFeedback({
        tone: 'bad',
        text: t('textExtract.polishFailed', { message: getApiErrorMessage(error) }),
      }),
  })

  const revertPolishMutation = useMutation({
    mutationFn: async () => (await textExtractApi.revertPolish(target)).data,
    onSuccess: (data) => {
      setPolishReview(null)
      setShowOriginal(false)
      queryClient.setQueryData(fileKey, data)
      refreshAfterPolish()
      setPolishFeedback({ tone: 'good', text: t('textExtract.polishReverted') })
    },
    onError: (error: unknown) =>
      setPolishFeedback({
        tone: 'bad',
        text: t('textExtract.polishFailed', { message: getApiErrorMessage(error) }),
      }),
  })

  const copyText = async () => {
    const content = polishReview?.content ?? contentQuery.data?.content
    if (!content) return
    try {
      await navigator.clipboard.writeText(content)
      setCopied(true)
      setPolishFeedback(null)
    } catch {
      setPolishFeedback({ tone: 'bad', text: t('textExtract.copyFailed') })
    }
  }

  const stageLabel = active
    ? task?.status === 'queued'
      ? t('subtitle.stage.queued')
      : task?.stage && (TEXT_STAGES as readonly string[]).includes(task.stage)
        ? t(`textExtract.stage.${task.stage}`)
        : t('subtitle.stage.queued')
    : ''

  const settings = (
    <Sect label={t('textExtract.settings')}>
      <div className="grid grid-cols-2 gap-2">
        <div className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
          <span className="block text-[10px] text-ink-muted">{t('textExtract.language')}</span>
          <b className="mt-0.5 block text-[11.5px] font-medium text-ink">
            {t('textExtract.languageAuto')}
            <em className="ml-1 text-[10px] font-normal not-italic text-ink-faint">
              {t('textExtract.languageAutoHint')}
            </em>
          </b>
        </div>
        <div className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
          <span className="block text-[10px] text-ink-muted">{t('textExtract.model')}</span>
          <b className="mt-0.5 block text-[11.5px] font-medium text-ink">
            {senseVoiceReady
              ? t('textExtract.modelMultilingual')
              : whisperReady
                ? t('textExtract.modelFallback', {
                    model: t(`subtitle.modelShort.${modelSize}`),
                  })
                : t('textExtract.modelNotReady')}
            {asrReady && (
              <em className="ml-1 text-[10px] font-normal not-italic text-ink-faint">
                {t('textExtract.modelLocal')}
              </em>
            )}
          </b>
        </div>
      </div>
    </Sect>
  )

  let body: PanelView['body'] = null
  if (stage === 'loading') {
    body = <LoadingBlock label={t('mediaOutputs.loading')} />
  } else if (stage === 'error') {
    body = (
      <LoadErrorBlock
        title={t('mediaOutputs.loadFailed')}
        message={getApiErrorMessage(inspectQuery.error)}
        retryLabel={t('mediaOutputs.retry')}
        onRetry={() => void inspectQuery.refetch()}
      />
    )
  } else if (stage === 'progress' && task) {
    body = (
      <ProgressCard
        title={stageLabel}
        progress={task.progress}
        aside={t('mediaOutputs.progressElapsed', { time: formatDuration(task.created_at, now) })}
        note={t('textExtract.progressNote')}
      />
    )
  } else if (inspect) {
    body = (
      <>
        {settings}

        {showModelPrompt && (
          <div
            className={
              asrReady
                ? 'rounded-lg border border-line bg-app-surface-2 px-3 py-2.5'
                : 'rounded-lg border border-warn/25 bg-warn-soft px-3 py-2.5'
            }
          >
            <p
              className={
                asrReady
                  ? 'text-[11.5px] font-medium text-ink'
                  : 'text-[11.5px] font-medium text-warn'
              }
            >
              {voiceFiles && !senseVoiceReady
                ? t('textExtract.runtimeMissingTitle')
                : asrReady
                  ? t('textExtract.modelFallbackTitle')
                  : t('textExtract.modelMissing')}
            </p>
            <p className="mt-0.5 text-[10.5px] leading-4 text-ink-muted">
              {voiceFiles && !senseVoiceReady
                ? t('textExtract.runtimeMissingHint')
                : asrReady
                  ? t('textExtract.modelFallbackHint')
                  : t('textExtract.modelMissingHint')}
            </p>
            <p
              className="mt-1 flex min-w-0 items-baseline gap-1 text-[10px] leading-4 text-ink-muted"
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
                      size: Math.round((models?.download.bytes ?? 0) / 1048576),
                    })}
                    {' / '}
                    {t('subtitle.sizeMb', {
                      size: Math.round((models?.download.expected_bytes ?? 0) / 1048576),
                    })}
                  </span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                  <div
                    className="h-full rounded-full bg-ink transition-[width] duration-500"
                    style={{ width: `${models?.download.progress ?? 0}%` }}
                  />
                </div>
              </div>
            ) : (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {!voiceFiles && (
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
                    {t('textExtract.downloadModel')}
                  </Button>
                )}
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
            {!downloading && models?.download.status === 'failed' && models.download.error && (
              <p className="mt-1.5 text-[10.5px] leading-4 text-bad">{models.download.error}</p>
            )}
          </div>
        )}

        {noAudio && <ErrorNote>{t('textExtract.noAudio')}</ErrorNote>}

        {output && (
          <Sect
            label={t('textExtract.existing')}
            aside={
              output.origin === 'subtitle'
                ? t('textExtract.origin.subtitle', { file: output.subtitle_file })
                : t('textExtract.origin.whisper')
            }
          >
            <div className="overflow-hidden rounded-[10px] border border-line bg-app-surface-2">
              <div className="flex flex-wrap items-center gap-2 border-b border-line px-2.5 py-2">
                <span className="min-w-0 flex-1 truncate text-[10.5px] text-ink-muted">
                  {output.name} · {t('mediaOutputs.alongside')}
                </span>
                <MiniButton
                  icon={copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                  onClick={() => void copyText()}
                  disabled={!contentQuery.data?.content}
                >
                  {copied ? t('textExtract.copied') : t('textExtract.copy')}
                </MiniButton>
                <MiniButton
                  icon={<Download className="h-3 w-3" />}
                  href={textExtractApi.downloadUrl(target)}
                  download
                >
                  {t('textExtract.download')}
                </MiniButton>
                {contentQuery.data?.polished ? (
                  <MiniButton
                    icon={
                      revertPolishMutation.isPending ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Undo2 className="h-3 w-3" />
                      )
                    }
                    onClick={() => revertPolishMutation.mutate()}
                    disabled={revertPolishMutation.isPending}
                  >
                    {t('textExtract.polishRevert')}
                  </MiniButton>
                ) : (
                  <MiniButton
                    icon={
                      polishMutation.isPending ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Sparkles className="h-3 w-3" />
                      )
                    }
                    onClick={() => polishMutation.mutate()}
                    disabled={polishMutation.isPending || !contentQuery.data?.content}
                  >
                    {polishMutation.isPending
                      ? t('textExtract.polishing')
                      : t('textExtract.polish')}
                  </MiniButton>
                )}
              </div>
              {polishReview && (
                <div className="border-b border-line bg-app-surface px-2.5 py-2">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span className="inline-flex items-center gap-1 text-[10.5px] font-medium text-ink">
                      <Sparkles className="h-3 w-3" />
                      {t('textExtract.polishReview', { model: polishReview.model })}
                    </span>
                    <span className="num text-[10px] text-ink-muted">
                      {polishReview.changed > 0
                        ? t('textExtract.polishChanges', { count: polishReview.changed })
                        : t('textExtract.polishNoChanges')}
                    </span>
                    <span className="ml-auto inline-flex items-center gap-1.5">
                      <MiniButton
                        icon={
                          applyPolishMutation.isPending ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Check className="h-3 w-3" />
                          )
                        }
                        onClick={() => applyPolishMutation.mutate(polishReview.content)}
                        disabled={
                          applyPolishMutation.isPending || polishReview.changed === 0
                        }
                      >
                        {t('textExtract.polishApply')}
                      </MiniButton>
                      <MiniButton
                        icon={<Undo2 className="h-3 w-3" />}
                        onClick={() => setPolishReview(null)}
                        disabled={applyPolishMutation.isPending}
                      >
                        {t('textExtract.polishDiscard')}
                      </MiniButton>
                    </span>
                  </div>
                  {polishReview.skipped > 0 && (
                    <p className="mt-1 text-[10px] leading-4 text-warn">
                      {t('textExtract.polishSkipped', { count: polishReview.skipped })}
                    </p>
                  )}
                  {polishReview.lyrics && (
                    <p className="mt-1 text-[10px] leading-4 text-warn">
                      {t('textExtract.polishLyricsHint')}
                    </p>
                  )}
                  <div className="mt-1.5 flex items-center justify-between gap-2 border-t border-line pt-1.5">
                    <span className="text-[10px] font-medium text-ink-secondary">
                      {polishReview.diffs.length > 0
                        ? t('textExtract.polishDiffTitle', { count: polishReview.changed })
                        : t('textExtract.polishNoChanges')}
                    </span>
                    <MiniButton
                      icon={<FileText className="h-3 w-3" />}
                      onClick={() => setShowOriginal((value) => !value)}
                    >
                      {showOriginal
                        ? t('textExtract.polishShowPolished')
                        : t('textExtract.polishShowOriginal')}
                    </MiniButton>
                  </div>
                  {polishReview.diffs.length > 0 && (
                    <div className="mt-1 max-h-[132px] space-y-1 overflow-y-auto">
                      {polishReview.diffs.slice(0, DIFF_ROWS).map((item, index) => (
                        <p
                          key={`${index}-${item.before}`}
                          className="break-all text-[10px] leading-[1.7] text-ink-muted"
                        >
                          <span>{item.prefix}</span>
                          <del className="rounded bg-bad-soft px-0.5 text-bad">
                            {item.before || '（无）'}
                          </del>
                          <span className="mx-0.5 text-ink-faint">→</span>
                          <ins className="rounded bg-good-soft px-0.5 text-good no-underline">
                            {item.after || '（无）'}
                          </ins>
                          <span>{item.suffix}</span>
                        </p>
                      ))}
                      {polishReview.diffs.length > DIFF_ROWS && (
                        <p className="text-[10px] text-ink-faint">
                          {t('textExtract.polishDiffMore', {
                            count: polishReview.diffs.length - DIFF_ROWS,
                          })}
                        </p>
                      )}
                    </div>
                  )}
                  <p className="mt-1 text-[10px] leading-4 text-ink-faint">
                    {t('textExtract.polishHint')}
                  </p>
                </div>
              )}
              <div className="max-h-[132px] overflow-y-auto whitespace-pre-line px-3 py-2.5 text-[11.5px] leading-[1.85] text-ink-secondary">
                {polishReview
                  ? showOriginal
                    ? polishReview.original
                    : polishReview.content
                  : contentQuery.isLoading
                    ? t('textExtract.previewLoading')
                    : contentQuery.isError
                      ? t('textExtract.previewFailed')
                      : contentQuery.data?.content}
              </div>
            </div>
            {polishFeedback &&
              (polishFeedback.tone === 'good' ? (
                <SuccessNote>{polishFeedback.text}</SuccessNote>
              ) : (
                <ErrorNote>{polishFeedback.text}</ErrorNote>
              ))}
          </Sect>
        )}

        {!output && (
          <EmptyBlock
            icon={<Type className="h-3.5 w-3.5" />}
            title={t('textExtract.emptyTitle')}
            text={t('textExtract.emptyText')}
          />
        )}

        {startMutation.isError && (
          <ErrorNote>
            {t('textExtract.startFailed', { message: getApiErrorMessage(startMutation.error) })}
          </ErrorNote>
        )}
        {failed && !active && (
          <ErrorNote>{t('textExtract.failedNote', { message: task?.error ?? '' })}</ErrorNote>
        )}

        {modelFeedback &&
          (modelFeedback.tone === 'good' ? (
            <SuccessNote>{modelFeedback.text}</SuccessNote>
          ) : (
            <ErrorNote>{modelFeedback.text}</ErrorNote>
          ))}

        <HintBox>{t('mediaOutputs.hint.text')}</HintBox>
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
          {t('mediaOutputs.againText')}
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
          disabled={
            startMutation.isPending ||
            inspectQuery.isLoading ||
            asrBlocked ||
            noAudio ||
            downloading
          }
          onClick={() => startMutation.mutate(false)}
        >
          {startMutation.isPending ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <FileText className="h-3.5 w-3.5" />
          )}
          {t('mediaOutputs.startText')}
        </Button>
      </>
    )
  }

  return {
    stage,
    meta,
    body,
    footer,
    loaded: inspectQuery.isFetched || inspectQuery.isError,
    busy: Boolean(active),
    inspect,
    status,
  }
}
