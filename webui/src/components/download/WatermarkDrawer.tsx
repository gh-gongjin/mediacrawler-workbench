import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, Check, Download, Eraser, ImagePlus, Loader2, Play, Plus, ScanEye, Sparkles, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog'
import { imageMakerApi, watermarkApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type {
  WatermarkQuality,
  WatermarkQualityOption,
  WatermarkRegion,
  WatermarkTarget,
  WatermarkTask,
} from '@/types/download'

interface WatermarkDrawerProps {
  target: WatermarkTarget
  open: boolean
  onOpenChange: (open: boolean) => void
  onFinished: () => void
}

type DragMode = 'move' | 'resize'

const MIN_BOX = 0.02

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function humanizeDuration(seconds: number, locale: string): string {
  const total = Math.max(0, Math.round(seconds))
  const formatter = (value: number, unit: 'second' | 'minute' | 'hour') =>
    new Intl.NumberFormat(locale, {
      style: 'unit',
      unit,
      unitDisplay: 'long',
      maximumFractionDigits: 0,
    }).format(value)
  if (total < 60) return formatter(total, 'second')
  if (total < 3600) {
    const minutes = Math.round(total / 60)
    return formatter(minutes, 'minute')
  }
  const hours = Math.floor(total / 3600)
  const minutes = Math.round((total % 3600) / 60)
  return minutes > 0
    ? `${formatter(hours, 'hour')} ${formatter(minutes, 'minute')}`
    : formatter(hours, 'hour')
}

export function WatermarkDrawer({ target, open, onOpenChange, onFinished }: WatermarkDrawerProps) {
  const { t, i18n } = useTranslation('download')
  const locale = i18n.language
  const targetKey = `${target.source_kind}:${target.source_ref}`
  const [quality, setQuality] = useState<WatermarkQuality>('balanced')
  const [regions, setRegions] = useState<WatermarkRegion[]>([])
  const [activeIndex, setActiveIndex] = useState(0)
  const [task, setTask] = useState<WatermarkTask | null>(null)
  const [previewBroken, setPreviewBroken] = useState(false)
  const [lamaPolling, setLamaPolling] = useState(false)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{
    index: number
    mode: DragMode
    startX: number
    startY: number
    box: WatermarkRegion
    width: number
    height: number
  } | null>(null)

  const inspectQuery = useQuery({
    queryKey: ['watermarkInspect', target.source_kind, target.source_ref],
    queryFn: async () => (await watermarkApi.inspect(target)).data,
    enabled: open,
    staleTime: 0,
  })
  const inspect = inspectQuery.data
  const region = regions[activeIndex] ?? regions[0] ?? null

  useEffect(() => {
    setTask(null)
    setRegions([])
    setActiveIndex(0)
  }, [targetKey])

  useEffect(() => {
    if (!inspect) return
    setQuality(inspect.task?.quality ?? inspect.options.find((item) => item.recommended)?.id ?? 'balanced')
    const initialRegions = inspect.regions?.length ? inspect.regions : [inspect.region]
    setRegions(initialRegions)
    setActiveIndex(0)
    setTask(inspect.task)
    setPreviewBroken(false)
  }, [inspect])

  const lamaQuery = useQuery({
    queryKey: ['watermarkLamaStatus'],
    queryFn: async () => (await watermarkApi.lamaStatus()).data,
    enabled: open && inspect?.media_kind === 'image' && (lamaPolling || !inspect?.lama_ready),
    refetchInterval: (query) => {
      const st = query.state.data?.status
      return st === 'downloading' ? 1000 : false
    },
  })

  useEffect(() => {
    if (lamaPolling && lamaQuery.data?.ready) {
      setLamaPolling(false)
      void inspectQuery.refetch()
    }
  }, [lamaPolling, lamaQuery.data?.ready, inspectQuery])

  const lamaDownloadMutation = useMutation({
    mutationFn: async () => (await watermarkApi.downloadLama()).data,
    onSuccess: () => {
      setLamaPolling(true)
      void lamaQuery.refetch()
    },
  })

  const sendToImageMakerMutation = useMutation({
    mutationFn: async () =>
      (
        await imageMakerApi.createFromSource({
          source_kind: target.source_kind,
          source_ref: target.source_ref,
        })
      ).data,
    onSuccess: (created) => {
      window.sessionStorage.setItem('im_pending_select', created.id)
      onOpenChange(false)
      window.location.hash = '#/image-maker'
    },
  })

  const activeId = task && (task.status === 'processing' || task.status === 'queued') ? task.id : null
  const taskQuery = useQuery({
    queryKey: ['watermarkTask', activeId],
    queryFn: async () => (await watermarkApi.task(activeId as string)).data,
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
    if (live.status === 'completed') finishedRef.current()
  }, [taskQuery.data])

  const startMutation = useMutation({
    mutationFn: async () => {
      const { data } = await watermarkApi.start({
        source_kind: target.source_kind,
        source_ref: target.source_ref,
        quality,
        region: regions[0] ?? undefined,
        regions: regions.length ? regions : undefined,
      })
      return data
    },
    onSuccess: (data) => {
      setTask(data)
    },
  })

  const cancelMutation = useMutation({
    mutationFn: async (taskId: string) => (await watermarkApi.cancel(taskId)).data,
    onSuccess: (data) => {
      setTask(data)
      onFinished()
    },
  })

  const beginDrag = (index: number, mode: DragMode) => (event: React.PointerEvent<HTMLDivElement>) => {
    const stage = stageRef.current
    const targetBox = regions[index]
    if (!stage || !targetBox) return
    event.preventDefault()
    event.stopPropagation()
    setActiveIndex(index)
    const rect = stage.getBoundingClientRect()
    dragRef.current = {
      index,
      mode,
      startX: event.clientX,
      startY: event.clientY,
      box: { ...targetBox },
      width: rect.width,
      height: rect.height,
    }
    const onMove = (moveEvent: PointerEvent) => {
      const drag = dragRef.current
      if (!drag) return
      const dx = (moveEvent.clientX - drag.startX) / Math.max(1, drag.width)
      const dy = (moveEvent.clientY - drag.startY) / Math.max(1, drag.height)
      const updated: WatermarkRegion =
        drag.mode === 'move'
          ? {
              ...drag.box,
              x: clamp(drag.box.x + dx, 0, 1 - drag.box.w),
              y: clamp(drag.box.y + dy, 0, 1 - drag.box.h),
            }
          : {
              ...drag.box,
              w: clamp(drag.box.w + dx, MIN_BOX, 1 - drag.box.x),
              h: clamp(drag.box.h + dy, MIN_BOX, 1 - drag.box.y),
            }
      setRegions((prev) => prev.map((item, i) => (i === drag.index ? updated : item)))
    }
    const onUp = () => {
      dragRef.current = null
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const addRegion = () => {
    if (regions.length >= 6) return
    const next: WatermarkRegion = {
      x: 0.72,
      y: 0.82,
      w: 0.22,
      h: 0.1,
    }
    setRegions((prev) => [...prev, next])
    setActiveIndex(regions.length)
  }

  const removeRegion = (index: number) => {
    if (regions.length <= 1) return
    setRegions((prev) => prev.filter((_, i) => i !== index))
    setActiveIndex((prevIdx) => Math.max(0, Math.min(prevIdx, regions.length - 2)))
  }

  const step = useMemo<'loading' | 'error' | 'config' | 'progress' | 'result'>(
    () => {
      if (inspectQuery.isError) return 'error'
      if (!inspect || !region) return 'loading'
      if (task?.status === 'completed') return 'result'
      if (task?.status === 'processing' || task?.status === 'queued') return 'progress'
      return 'config'
    },
    [inspect, inspectQuery.isError, region, task],
  )

  const boxPixels = inspect && region
    ? {
        x: Math.round(region.x * inspect.width),
        y: Math.round(region.y * inspect.height),
        w: Math.round(region.w * inspect.width),
        h: Math.round(region.h * inspect.height),
      }
    : null

  const boxLabel = boxPixels ? `${boxPixels.w}×${boxPixels.h}` : ''
  const selectedOption = inspect?.options.find((item) => item.id === quality)
  const isImage = inspect?.media_kind === 'image'

  // 后端只给默认中文 label/detail，用 id 覆盖成当前语言
  const qualityLabel = (option?: WatermarkQualityOption) =>
    option
      ? t(`watermark.option.${option.id}.label`, { defaultValue: option.label })
      : ''
  const qualityDetail = (option: WatermarkQualityOption) =>
    t(`watermark.option.${option.id}.detail`, { defaultValue: option.detail })

  const close = () => onOpenChange(false)

  const canClose = step !== 'progress'

  return (
    <Dialog open={open} onOpenChange={(next) => (next || canClose) && onOpenChange(next)}>
      <DialogContent
        className="left-auto right-0 top-0 h-[100dvh] max-h-[100dvh] w-full max-w-[440px] translate-x-0 translate-y-0 grid-rows-[auto_minmax(0,1fr)_auto] gap-0 rounded-none border-y-0 border-r-0 p-0"
        onPointerDownOutside={(event) => {
          if (!canClose) event.preventDefault()
        }}
        onEscapeKeyDown={(event) => {
          if (!canClose) event.preventDefault()
        }}
      >
        <header className="border-b border-line px-5 py-4 pr-12">
          <DialogTitle className="flex items-center gap-2 text-[14px]">
            <Eraser className="h-4 w-4 text-ink-muted" />
            {t('watermark.title')}
          </DialogTitle>
          <DialogDescription className="mt-1 text-[11.5px] leading-5">
            {t('watermark.subtitle')}
          </DialogDescription>
        </header>

        <div className="min-h-0 overflow-y-auto px-5 py-4">
          {step === 'loading' && (
            <div className="flex items-center gap-2 text-[12px] text-ink-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t('watermark.loading')}
            </div>
          )}

          {step === 'error' && (
            <div className="rounded-lg border border-bad/25 bg-bad-soft px-3 py-3 text-[12px] text-bad">
              <p className="font-medium">{t('watermark.loadFailed')}</p>
              <p className="mt-1 text-[11.5px] leading-5">
                {getApiErrorMessage(inspectQuery.error)}
              </p>
              <Button
                variant="outline"
                size="sm"
                className="mt-2 h-7 px-2 text-[11px]"
                onClick={() => void inspectQuery.refetch()}
              >
                {t('watermark.retry')}
              </Button>
            </div>
          )}

          {step === 'result' && task && (
            <div className="flex flex-col gap-4">
              <div className="rounded-lg border border-good/25 bg-good-soft px-3.5 py-3">
                <p className="flex items-center gap-1.5 text-[12.5px] font-semibold text-good">
                  <Check className="h-3.5 w-3.5" />
                  {t('watermark.resultTitle')}
                </p>
                <dl className="mt-2.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[11.5px]">
                  <dt className="text-ink-muted">{t('watermark.resultFile')}</dt>
                  <dd className="num truncate text-right text-ink">{task.output_name}</dd>
                  <dt className="text-ink-muted">{t('watermark.resultSize')}</dt>
                  <dd className="num text-right text-ink">
                    {t('watermark.sizeFromSource', {
                      size: formatBytes(task.output_size ?? 0),
                      source: formatBytes(task.source_size),
                    })}
                  </dd>
                  <dt className="text-ink-muted">
                    {isImage ? t('watermark.resultMethod') : t('watermark.resultCodec')}
                  </dt>
                  <dd className="num text-right text-ink">
                    {isImage
                      ? task.method === 'lama'
                        ? t('watermark.methodLama')
                        : t('watermark.methodDelogo')
                      : `${inspect?.options.find((item) => item.id === task.quality)?.codec ?? ''}${
                          task.method === 'smart_mask' ? ` · ${t('watermark.methodSmartMask')}` : ''
                        }${inspect ? ` · ${inspect.width}×${inspect.height}` : ''}`}
                  </dd>
                  {!isImage && (
                    <>
                      <dt className="text-ink-muted">{t('watermark.resultQuality')}</dt>
                      <dd className="text-right text-ink">
                        {qualityLabel(inspect?.options.find((item) => item.id === task.quality))}
                      </dd>
                    </>
                  )}
                </dl>
              </div>
              <p className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5 text-[11.5px] leading-5 text-ink-muted">
                {t('watermark.saveNote')}
              </p>
              <button
                type="button"
                onClick={() => {
                  setTask(null)
                  startMutation.reset()
                }}
                className="self-start text-[11.5px] text-ink-muted underline-offset-2 hover:text-ink hover:underline"
              >
                {isImage ? t('watermark.processAgainImage') : t('watermark.processAgain')}
              </button>
            </div>
          )}

          {step === 'progress' && task && (
            <div className="flex flex-col gap-4">
              <div className="flex justify-center overflow-hidden rounded-lg border border-line bg-black">
                {inspect && (
                  <div className="relative">
                    <img
                      src={watermarkApi.previewUrl(target)}
                      alt={t('watermark.previewAlt')}
                      className="block max-h-[32vh] w-auto opacity-60"
                      onError={() => setPreviewBroken(true)}
                    />
                    {!previewBroken &&
                      regions.map((item, idx) => (
                        <div
                          key={idx}
                          className="absolute rounded-sm border border-good/70 bg-good/10"
                          style={{
                            left: `${item.x * 100}%`,
                            top: `${item.y * 100}%`,
                            width: `${item.w * 100}%`,
                            height: `${item.h * 100}%`,
                          }}
                        />
                      ))}
                  </div>
                )}
                <div className="flex items-center gap-2 px-3 py-2 text-[11px] text-white/85">
                  <Eraser className="h-3 w-3" />
                  {isImage ? t('watermark.progressImage') : t('watermark.progressTitle')}
                </div>
              </div>
              {isImage ? (
                <div className="flex items-center gap-2 text-[12px] text-ink-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  {t('watermark.progressImage')}
                </div>
              ) : (
                <div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-app-surface-3">
                    <div
                      className="h-full rounded-full bg-ink transition-[width] duration-500"
                      style={{ width: `${task.progress}%` }}
                    />
                  </div>
                  <div className="num mt-1.5 flex items-center justify-between text-[11px] text-ink-muted">
                    <span>{task.progress}%</span>
                    {task.eta_seconds != null && task.eta_seconds > 0 && (
                      <span>
                        {t('watermark.etaLeft', {
                          time: humanizeDuration(task.eta_seconds, locale),
                        })}
                      </span>
                    )}
                  </div>
                </div>
              )}
              <p className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5 text-[11.5px] leading-5 text-ink-muted">
                {t('watermark.progressNote')}
              </p>
            </div>
          )}

          {step === 'config' && inspect && region && (
            <div className="flex flex-col gap-4">
              <div>
                <div className="flex justify-center overflow-hidden rounded-lg border border-line bg-black">
                  {previewBroken ? (
                    <div className="flex aspect-video w-full items-center justify-center text-[11.5px] text-white/70">
                      {t('watermark.previewFailed')}
                    </div>
                  ) : (
                    <div ref={stageRef} className="relative select-none">
                      <img
                        src={watermarkApi.previewUrl(target)}
                        alt={t('watermark.previewAlt')}
                        draggable={false}
                        className="block max-h-[44vh] w-auto"
                        onError={() => setPreviewBroken(true)}
                      />
                      {regions.map((item, idx) => {
                        const isActive = idx === activeIndex
                        const itemW = Math.round(item.w * inspect.width)
                        const itemH = Math.round(item.h * inspect.height)
                        return (
                          <div
                            key={idx}
                            onPointerDown={beginDrag(idx, 'move')}
                            className={cn(
                              'absolute cursor-move rounded-sm border border-dashed shadow-[0_0_0_1px_rgba(0,0,0,0.45)]',
                              isActive
                                ? 'z-10 border-warn-bright bg-warn/15'
                                : 'border-white/70 bg-white/10',
                            )}
                            style={{
                              left: `${item.x * 100}%`,
                              top: `${item.y * 100}%`,
                              width: `${item.w * 100}%`,
                              height: `${item.h * 100}%`,
                            }}
                          >
                            {isActive && (
                              <span className="absolute -bottom-[19px] left-0 whitespace-nowrap rounded bg-warn px-1 py-[1px] text-[9.5px] leading-[13px] text-white">
                                {t('watermark.boxLabel', { size: `${itemW}×${itemH}` })}
                              </span>
                            )}
                            {regions.length > 1 && (
                              <button
                                type="button"
                                onPointerDown={(e) => e.stopPropagation()}
                                onClick={(e) => {
                                  e.stopPropagation()
                                  removeRegion(idx)
                                }}
                                className="absolute -right-1.5 -top-1.5 flex h-3.5 w-3.5 items-center justify-center rounded-full bg-bad text-white shadow"
                                title="删除框"
                              >
                                <X className="h-2.5 w-2.5" />
                              </button>
                            )}
                            <span
                              onPointerDown={beginDrag(idx, 'resize')}
                              className="absolute -bottom-1 -right-1 h-3 w-3 cursor-nwse-resize rounded-sm border border-white bg-warn"
                            />
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
                <p className="mt-8 text-[11px] leading-5 text-ink-muted">
                  {inspect.region_source === 'preset'
                    ? t('watermark.presetNote')
                    : t('watermark.defaultNote')}
                </p>
              </div>

              <div>
                <div className="flex items-center justify-between text-[11.5px]">
                  <span className="flex items-center gap-1.5 font-medium text-ink">
                    <ScanEye className="h-3.5 w-3.5 text-ink-muted" />
                    {t('watermark.detected')}
                  </span>
                  <div className="flex items-center gap-2">
                    <span className="num text-ink-muted">
                      {t('watermark.detectedMeta', {
                        resolution: `${inspect.width}×${inspect.height}`,
                        size: boxLabel,
                      })}
                    </span>
                    {regions.length < 6 && (
                      <button
                        type="button"
                        onClick={addRegion}
                        className="inline-flex items-center gap-0.5 rounded border border-line px-1.5 py-0.5 text-[10.5px] text-ink hover:border-line-strong hover:bg-app-surface-2"
                      >
                        <Plus className="h-3 w-3" />
                        {t('watermark.addBox')}
                      </button>
                    )}
                  </div>
                </div>
              </div>

              {isImage ? (
                <div className="flex flex-col gap-2">
                  <p className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5 text-[11.5px] leading-5 text-ink-muted">
                    {t('watermark.imageNote')}
                  </p>
                  {inspect.lama_ready || lamaQuery.data?.ready ? (
                    <p className="flex items-center gap-1.5 rounded-lg border border-good/25 bg-good-soft px-3 py-2 text-[11.5px] text-good">
                      <Sparkles className="h-3.5 w-3.5 flex-none" />
                      {t('watermark.lamaReadyNote')}
                    </p>
                  ) : (
                    <div className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[11.5px] text-ink-muted">
                      <span className="leading-4">{t('watermark.lamaMissingNote')}</span>
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-7 flex-none gap-1 px-2 text-[11px]"
                        disabled={
                          lamaDownloadMutation.isPending ||
                          lamaQuery.data?.status === 'downloading'
                        }
                        onClick={() => lamaDownloadMutation.mutate()}
                      >
                        {lamaDownloadMutation.isPending ||
                        lamaQuery.data?.status === 'downloading' ? (
                          <>
                            <Loader2 className="h-3 w-3 animate-spin" />
                            {t('watermark.lamaDownloading', {
                              percent: lamaQuery.data?.percent ?? 0,
                            })}
                          </>
                        ) : (
                          <>
                            <Download className="h-3 w-3" />
                            {t('watermark.lamaDownload')}
                          </>
                        )}
                      </Button>
                    </div>
                  )}
                </div>
              ) : (
              <div>
                <div className="flex items-baseline justify-between">
                  <span className="text-[11.5px] font-medium text-ink">
                    {t('watermark.quality')}
                  </span>
                  <span className="text-[10.5px] text-ink-faint">
                    {t('watermark.qualityMeta', {
                      duration: humanizeDuration(inspect.duration, locale),
                      resolution: `${inspect.width}×${inspect.height}`,
                    })}
                  </span>
                </div>
                <div className="mt-2 flex flex-col gap-1.5">
                  {inspect.options.map((option) => {
                    const active = option.id === quality
                    return (
                      <button
                        key={option.id}
                        type="button"
                        onClick={() => setQuality(option.id)}
                        className={cn(
                          'flex items-center gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-colors',
                          active
                            ? 'border-ink bg-app-surface-2'
                            : 'border-line hover:border-line-strong hover:bg-app-surface-2',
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
                          <span className="flex items-center gap-1.5 text-[12px] font-medium text-ink">
                            {qualityLabel(option)}
                            {option.recommended && (
                              <span className="rounded bg-ink px-1 py-[1px] text-[9px] leading-3 text-app-surface">
                                {t('watermark.recommended')}
                              </span>
                            )}
                          </span>
                          <span className="mt-0.5 block truncate text-[10.5px] text-ink-muted">
                            {option.codec} · {qualityDetail(option)}
                          </span>
                        </span>
                        <span className="num flex-none text-right">
                          <span className="block text-[11.5px] font-medium text-ink">
                            {t('watermark.eta', {
                              time: humanizeDuration(option.eta_seconds, locale),
                            })}
                          </span>
                          <span className="block text-[10.5px] text-ink-muted">
                            {t('watermark.estimateSize', {
                              size: formatBytes(option.estimate_bytes),
                            })}
                          </span>
                        </span>
                      </button>
                    )
                  })}
                </div>
              </div>
              )}

              {startMutation.isError && (
                <p className="flex items-start gap-1.5 rounded-lg border border-bad/25 bg-bad-soft px-3 py-2 text-[11.5px] leading-5 text-bad">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none" />
                  {t('watermark.startFailed', {
                    message: getApiErrorMessage(startMutation.error),
                  })}
                </p>
              )}

              {task?.status === 'failed' && (
                <p className="flex items-start gap-1.5 rounded-lg border border-bad/25 bg-bad-soft px-3 py-2 text-[11.5px] leading-5 text-bad">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none" />
                  {t('watermark.failedNote', { message: task.error ?? '' })}
                </p>
              )}

              <p className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5 text-[11.5px] leading-5 text-ink-muted">
                {t('watermark.backgroundNote')}
              </p>

              {selectedOption && selectedOption.id === 'fast' && (
                <p className="flex items-start gap-1.5 text-[11px] leading-5 text-warn">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-none" />
                  {t('watermark.fastWarning')}
                </p>
              )}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
          {step === 'config' && (
            <>
              {isImage && (
                <Button
                  variant="outline"
                  size="sm"
                  className="mr-auto h-8 gap-1 px-2.5 text-[11.5px]"
                  disabled={sendToImageMakerMutation.isPending}
                  onClick={() => sendToImageMakerMutation.mutate()}
                >
                  {sendToImageMakerMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ImagePlus className="h-3.5 w-3.5" />
                  )}
                  {t('watermark.sendToImageMaker')}
                </Button>
              )}
              <Button variant="outline" size="sm" className="h-8 px-3 text-[12px]" onClick={close}>
                {t('watermark.cancel')}
              </Button>
              <Button
                size="sm"
                className="h-8 gap-1.5 px-3 text-[12px]"
                disabled={startMutation.isPending}
                onClick={() => startMutation.mutate()}
              >
                {startMutation.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                {startMutation.isPending ? t('watermark.starting') : t('watermark.start')}
              </Button>
            </>
          )}
          {step === 'progress' && task && (
            <>
              <Button
                variant="outline"
                size="sm"
                className="h-8 px-3 text-[12px] text-bad hover:bg-bad-soft hover:text-bad"
                disabled={cancelMutation.isPending}
                onClick={() => void cancelMutation.mutate(task.id)}
              >
                {cancelMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {t('watermark.cancelProcess')}
              </Button>
              <Button variant="outline" size="sm" className="h-8 px-3 text-[12px]" onClick={close}>
                {t('watermark.keepRunning')}
              </Button>
            </>
          )}
          {step === 'result' && (
            <Button size="sm" className="h-8 px-3 text-[12px]" onClick={close}>
              {t('watermark.done')}
            </Button>
          )}
          {step === 'error' && (
            <Button variant="outline" size="sm" className="h-8 px-3 text-[12px]" onClick={close}>
              {t('watermark.close')}
            </Button>
          )}
        </footer>
      </DialogContent>
    </Dialog>
  )
}
