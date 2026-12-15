import { useEffect, useRef, useState } from 'react'
import type { DragEvent, PointerEvent as ReactPointerEvent } from 'react'
import {
  Copy,
  Crop,
  Download,
  Eye,
  FolderPlus,
  ImagePlus,
  Loader2,
  Scissors,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { imageMakerApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { ImageMakerItem, ImageMakerMattingStatus, MattingModelId } from '@/types/imageMaker'
import { copyPngToClipboard } from './export'
import { clamp } from './utils'
import { useCanvasViewport } from './useCanvasViewport'
import {
  MATTE_SIZE_PRESETS,
  type MatteSizePreset,
  computeForegroundRect,
  computeOutputDimensions,
} from './mattingLayout'

type BgKind = 'transparent' | 'color' | 'image'

const BG_PRESETS = [
  { id: 'white', color: '#ffffff' },
  { id: 'blue', color: '#438edb' },
  { id: 'red', color: '#d93025' },
  { id: 'dark', color: '#111827' },
]

const MAX_EXPORT_PIXELS = 64_000_000

const CHECKER_STYLE = {
  backgroundImage:
    'linear-gradient(45deg, #e5e7eb 25%, transparent 25%), ' +
    'linear-gradient(-45deg, #e5e7eb 25%, transparent 25%), ' +
    'linear-gradient(45deg, transparent 75%, #e5e7eb 75%), ' +
    'linear-gradient(-45deg, transparent 75%, #e5e7eb 75%)',
  backgroundSize: '16px 16px',
  backgroundPosition: '0 0, 0 8px, 8px -8px, -8px 0',
  backgroundColor: '#ffffff',
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.onload = () => resolve(img)
    img.onerror = () => reject(new Error('image load failed'))
    img.src = url
  })
}

async function renderMatteBlob(
  matteUrl: string,
  srcWidth: number,
  srcHeight: number,
  options: {
    bgKind: BgKind
    bgColor: string
    bgImageUrl: string
    scale: 1 | 2
    format: 'png' | 'jpeg'
    sizePreset?: MatteSizePreset
    subjectScale?: number
    subjectOffset?: { x: number; y: number }
  },
): Promise<{ blob: Blob; width: number; height: number; format: 'png' | 'jpeg' }> {
  const fg = await loadImage(matteUrl)
  const outDims = computeOutputDimensions(srcWidth, srcHeight, options.sizePreset ?? 'original')
  const width = outDims.width
  const height = outDims.height
  const scale: 1 | 2 =
    options.scale === 2 && width * 2 * height * 2 > MAX_EXPORT_PIXELS ? 1 : options.scale
  // 透明底必须导出 PNG，JPEG 不支持透明通道
  const format: 'png' | 'jpeg' =
    options.bgKind === 'transparent' ? 'png' : options.format
  const canvas = document.createElement('canvas')
  canvas.width = width * scale
  canvas.height = height * scale
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('canvas unavailable')
  ctx.scale(scale, scale)

  if (options.bgKind === 'color') {
    ctx.fillStyle = options.bgColor
    ctx.fillRect(0, 0, width, height)
  } else if (options.bgKind === 'image' && options.bgImageUrl) {
    const bg = await loadImage(options.bgImageUrl)
    const ratio = Math.max(width / Math.max(1, bg.width), height / Math.max(1, bg.height))
    const drawW = bg.width * ratio
    const drawH = bg.height * ratio
    ctx.drawImage(bg, (width - drawW) / 2, (height - drawH) / 2, drawW, drawH)
  }
  const fgRect = computeForegroundRect(
    srcWidth,
    srcHeight,
    width,
    height,
    options.subjectScale ?? 1,
    options.subjectOffset?.x ?? 0,
    options.subjectOffset?.y ?? 0,
  )
  ctx.drawImage(fg, fgRect.x, fgRect.y, fgRect.width, fgRect.height)

  const mime = format === 'jpeg' ? 'image/jpeg' : 'image/png'
  const blob = await new Promise<Blob | null>((resolve) =>
    canvas.toBlob(resolve, mime, format === 'jpeg' ? 0.94 : undefined),
  )
  if (!blob) throw new Error('canvas toBlob failed')
  return { blob, width: canvas.width, height: canvas.height, format }
}

interface Props {
  item: ImageMakerItem | null
  mattingStatus?: ImageMakerMattingStatus
  exportScale: 1 | 2
  exportFormat: 'png' | 'jpeg'
  onPick: () => void
  onDropFiles: (files: File[]) => void
  onDownloadModel: (model: MattingModelId) => void
  onItemUpdated: (item: ImageMakerItem) => void
  onSavedToLibrary: (filename: string) => void
  onSendToEdit: (blob: Blob, name: string) => Promise<void>
}

export function MattingWorkspace({
  item,
  mattingStatus,
  exportScale,
  exportFormat,
  onPick,
  onDropFiles,
  onDownloadModel,
  onItemUpdated,
  onSavedToLibrary,
  onSendToEdit,
}: Props) {
  const { t } = useTranslation('imageMaker')
  const containerRef = useRef<HTMLDivElement | null>(null)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const bgFileRef = useRef<HTMLInputElement | null>(null)
  const loadedModelsRef = useRef<Partial<Record<MattingModelId, boolean>>>({})

  const [dragover, setDragover] = useState(false)
  const [roiDrawMode, setRoiDrawMode] = useState(false)
  const [drawRect, setDrawRect] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null)
  const [model, setModel] = useState<MattingModelId>(item?.matte_model ?? 'birefnet')
  const [roi, setRoi] = useState<number[] | null>(null)
  const [decontaminate, setDecontaminate] = useState(true)
  const [feather, setFeather] = useState(0)
  const [erode, setErode] = useState(0)
  const [compareSource, setCompareSource] = useState(false)
  const [bgKind, setBgKind] = useState<BgKind>('transparent')
  const [bgColor, setBgColor] = useState('#ffffff')
  const [bgImageUrl, setBgImageUrl] = useState('')
  const [sizePreset, setSizePreset] = useState<MatteSizePreset>('original')
  const [subjectScale, setSubjectScale] = useState(1)
  const [subjectOffset, setSubjectOffset] = useState({ x: 0, y: 0 })
  const subjectDragRef = useRef<{ startX: number; startY: number; ox: number; oy: number } | null>(null)
  const [running, setRunning] = useState(false)
  const [runningFirstLoad, setRunningFirstLoad] = useState(false)
  const [saving, setSaving] = useState(false)
  const [copying, setCopying] = useState(false)
  const [sendingEdit, setSendingEdit] = useState(false)

  useEffect(() => {
    setModel(item?.matte_model ?? 'birefnet')
    setRoi(item?.matte_roi ?? null)
    setRoiDrawMode(false)
    setCompareSource(false)
    setSizePreset('original')
    setSubjectScale(1)
    setSubjectOffset({ x: 0, y: 0 })
  }, [item?.id])

  useEffect(() => {
    return () => {
      if (bgImageUrl) URL.revokeObjectURL(bgImageUrl)
    }
  }, [bgImageUrl])

  const outDims = computeOutputDimensions(item?.width ?? 0, item?.height ?? 0, sizePreset)
  const fgRect = item
    ? computeForegroundRect(
        item.width,
        item.height,
        outDims.width,
        outDims.height,
        subjectScale,
        subjectOffset.x,
        subjectOffset.y,
      )
    : { x: 0, y: 0, width: 0, height: 0 }

  const {
    scale,
    pan,
    spacePressed,
    panning,
    zoomBy,
    resetView,
    onWheel,
    beginPan,
    movePan,
    endPan,
  } = useCanvasViewport({
    containerRef,
    itemId: item?.id,
    width: outDims.width,
    height: outDims.height,
  })

  const isModelReady = (targetModel: MattingModelId) =>
    Boolean((mattingStatus?.models?.[targetModel] ?? (targetModel === 'birefnet' ? mattingStatus : undefined))?.ready)

  const isModelLoaded = (targetModel: MattingModelId) =>
    Boolean(
      loadedModelsRef.current[targetModel] ||
        (mattingStatus?.models?.[targetModel]?.loaded ??
          (targetModel === 'birefnet' ? mattingStatus?.loaded : false)),
    )

  const runMatting = async (
    nextRoi: number[] | null,
    nextDecontaminate = decontaminate,
    nextFeather = feather,
    nextErode = erode,
    force = false,
    nextModel: MattingModelId = model,
  ) => {
    if (!item || running) return
    if (!isModelReady(nextModel)) {
      toast.warning(t('mattingNeedModel'))
      return
    }
    setRunningFirstLoad(!isModelLoaded(nextModel))
    setRunning(true)
    try {
      const { data } = await imageMakerApi.matteItem(item.id, {
        model: nextModel,
        roi: nextRoi,
        decontaminate: nextDecontaminate,
        feather: nextFeather,
        erode: nextErode,
        force,
      })
      loadedModelsRef.current[nextModel] = true
      onItemUpdated(data)
      setCompareSource(false)
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setRunning(false)
    }
  }

  const stagePoint = (clientX: number, clientY: number) => {
    const el = stageRef.current
    if (!el || !item) return null
    const rect = el.getBoundingClientRect()
    const factor = scale || 1
    return {
      x: clamp(Math.round((clientX - rect.left) / factor), 0, item.width),
      y: clamp(Math.round((clientY - rect.top) / factor), 0, item.height),
    }
  }

  const beginDraw = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (spacePressed || event.button === 1) return
    if (!roiDrawMode && sizePreset !== 'original' && event.button === 0 && item) {
      event.preventDefault()
      event.stopPropagation()
      event.currentTarget.setPointerCapture(event.pointerId)
      subjectDragRef.current = {
        startX: event.clientX,
        startY: event.clientY,
        ox: subjectOffset.x,
        oy: subjectOffset.y,
      }
      return
    }
    if (!roiDrawMode || event.button !== 0 || !item) return
    const pt = stagePoint(event.clientX, event.clientY)
    if (!pt) return
    event.preventDefault()
    event.stopPropagation()
    event.currentTarget.setPointerCapture(event.pointerId)
    setDrawRect({ x0: pt.x, y0: pt.y, x1: pt.x, y1: pt.y })
  }

  const movingDraw = (event: ReactPointerEvent<HTMLDivElement>) => {
    const sdrag = subjectDragRef.current
    if (sdrag && outDims.width > 0 && outDims.height > 0) {
      const dx = (event.clientX - sdrag.startX) / (outDims.width * (scale || 1))
      const dy = (event.clientY - sdrag.startY) / (outDims.height * (scale || 1))
      setSubjectOffset({
        x: clamp(sdrag.ox + dx, -0.8, 0.8),
        y: clamp(sdrag.oy + dy, -0.8, 0.8),
      })
      return
    }
    if (!drawRect || !roiDrawMode) return
    const pt = stagePoint(event.clientX, event.clientY)
    if (!pt) return
    setDrawRect((prev) => (prev ? { ...prev, x1: pt.x, y1: pt.y } : null))
  }

  const endDraw = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (subjectDragRef.current) {
      subjectDragRef.current = null
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId)
      }
      return
    }
    if (!drawRect) return
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
    const x0 = Math.min(drawRect.x0, drawRect.x1)
    const x1 = Math.max(drawRect.x0, drawRect.x1)
    const y0 = Math.min(drawRect.y0, drawRect.y1)
    const y1 = Math.max(drawRect.y0, drawRect.y1)
    setDrawRect(null)
    setRoiDrawMode(false)
    if (x1 - x0 >= 8 && y1 - y0 >= 8) {
      const box = [x0, y0, x1, y1]
      setRoi(box)
      void runMatting(box)
    }
  }

  const buildComposite = async () => {
    if (!item || !item.matted) {
      throw new Error(t('mattingNotDone'))
    }
    const matteUrl = imageMakerApi.itemFileUrl(
      item.id,
      'matte',
      item.matte_stamp || item.updated_at,
    )
    return renderMatteBlob(matteUrl, item.width, item.height, {
      bgKind,
      bgColor,
      bgImageUrl,
      scale: exportScale,
      format: exportFormat,
      sizePreset,
      subjectScale,
      subjectOffset,
    })
  }

  const exportMatte = async () => {
    if (!item?.matted) {
      toast.warning(t('mattingNotDone'))
      return
    }
    try {
      const res = await buildComposite()
      const anchor = document.createElement('a')
      const href = URL.createObjectURL(res.blob)
      anchor.href = href
      anchor.download = `${item.name || 'image'}-抠图.${res.format === 'jpeg' ? 'jpg' : 'png'}`
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      window.setTimeout(() => URL.revokeObjectURL(href), 5000)
      toast.success(
        t('exportDone', {
          w: res.width,
          h: res.height,
          format: res.format === 'jpeg' ? 'JPG' : 'PNG',
        }),
      )
    } catch {
      toast.error(t('exportFailed'))
    }
  }

  const saveToLibrary = async () => {
    if (!item?.matted || saving) {
      if (!item?.matted) toast.warning(t('mattingNotDone'))
      return
    }
    setSaving(true)
    try {
      const res = await buildComposite()
      const { data } = await imageMakerApi.saveOutput(
        item.id,
        res.blob,
        res.format,
        `${item.name || '图片'}-抠图`,
      )
      onSavedToLibrary(data.filename)
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const copyMatte = async () => {
    if (!item?.matted || copying) {
      if (!item?.matted) toast.warning(t('mattingNotDone'))
      return
    }
    setCopying(true)
    try {
      const matteUrl = imageMakerApi.itemFileUrl(
        item.id,
        'matte',
        item.matte_stamp || item.updated_at,
      )
      const res = await renderMatteBlob(matteUrl, item.width, item.height, {
        bgKind,
        bgColor,
        bgImageUrl,
        scale: exportScale,
        format: 'png',
        sizePreset,
        subjectScale,
        subjectOffset,
      })
      await copyPngToClipboard(res.blob)
      toast.success(t('copyImageDone', { w: res.width, h: res.height }))
    } catch {
      toast.error(t('copyImageFailed'))
    } finally {
      setCopying(false)
    }
  }

  const sendToEdit = async () => {
    if (!item?.matted || sendingEdit) return
    setSendingEdit(true)
    try {
      const matteUrl = imageMakerApi.itemFileUrl(
        item.id,
        'matte',
        item.matte_stamp || item.updated_at,
      )
      const res = await renderMatteBlob(matteUrl, item.width, item.height, {
        bgKind,
        bgColor,
        bgImageUrl,
        scale: 1,
        format: 'png',
        sizePreset,
        subjectScale,
        subjectOffset,
      })
      await onSendToEdit(res.blob, `${item.name || '图片'}-抠图`)
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setSendingEdit(false)
    }
  }

  const dropFiles = (event: DragEvent<HTMLElement>) => {
    event.preventDefault()
    setDragover(false)
    const files = Array.from(event.dataTransfer?.files ?? [])
    if (files.length) onDropFiles(files)
  }

  const displayWidth = item ? Math.round(outDims.width * scale) : 0
  const displayHeight = item ? Math.round(outDims.height * scale) : 0
  const showMatte = Boolean(item?.matted && !compareSource)
  const previewUrl = item
    ? imageMakerApi.itemFileUrl(
        item.id,
        showMatte ? 'matte' : 'source',
        showMatte ? item.matte_stamp || item.updated_at : item.image_stamp || item.updated_at,
      )
    : ''

  const activeModelState =
    mattingStatus?.models?.[model] ?? (model === 'birefnet' ? mattingStatus : undefined)
  const activeModelReady = Boolean(activeModelState?.ready)
  const dl = activeModelState?.download
  const downloading = dl?.status === 'downloading'

  return (
    <div className="flex min-h-0 flex-1">
      <section
        className={cn(
          'relative flex min-h-0 min-w-0 flex-1 flex-col bg-app-surface-2 transition-colors',
          dragover && 'bg-info-soft/60',
        )}
        onDragOver={(e) => {
          e.preventDefault()
          setDragover(true)
        }}
        onDragLeave={() => setDragover(false)}
        onDrop={dropFiles}
      >
        <div
          ref={containerRef}
          onWheel={onWheel}
          onPointerDown={(e) => beginPan(e, !roiDrawMode && sizePreset === 'original')}
          onPointerMove={movePan}
          onPointerUp={endPan}
          onPointerCancel={endPan}
          className={cn(
            'relative flex min-h-0 flex-1 items-center justify-center overflow-hidden p-8',
            panning ? 'cursor-grabbing' : (spacePressed || (!roiDrawMode && sizePreset === 'original')) && 'cursor-grab',
          )}
        >
          {item && (
            <div className="absolute left-1/2 top-0.5 z-10 flex -translate-x-1/2 items-center gap-0.5 rounded-full border border-line/70 bg-app-surface/90 px-1 py-0.5 shadow-sm backdrop-blur-sm">
              <button
                type="button"
                disabled={running}
                onClick={() => setRoiDrawMode((prev) => !prev)}
                className={cn(
                  'flex h-6 items-center gap-1 rounded-full px-2 text-[11px] transition-colors disabled:opacity-40',
                  roiDrawMode
                    ? 'bg-warn text-white'
                    : 'text-ink-muted hover:bg-ink/[0.05] hover:text-ink',
                )}
              >
                <Crop className="h-3.5 w-3.5" />
                {t('mattingDrawRoi')}
              </button>
              {item.matted && (
                <>
                  <span className="h-3.5 w-px bg-line" aria-hidden="true" />
                  <button
                    type="button"
                    onClick={() => setCompareSource((v) => !v)}
                    className={cn(
                      'flex h-6 items-center gap-1 rounded-full px-2 text-[11px] transition-colors',
                      compareSource
                        ? 'bg-info-soft text-info'
                        : 'text-ink-muted hover:bg-ink/[0.05] hover:text-ink',
                    )}
                  >
                    <Eye className="h-3.5 w-3.5" />
                    {t('mattingCompare')}
                  </button>
                </>
              )}
            </div>
          )}

          {!item && (
            <div className="flex w-[min(420px,80%)] flex-col items-center gap-2 rounded-2xl border border-dashed border-line-strong bg-app-surface px-8 py-10 text-center">
              <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-app-surface-3">
                <ImagePlus className="h-5 w-5 text-ink-muted" />
              </span>
              <h3 className="text-[13.5px] font-semibold text-ink">{t('emptyTitle')}</h3>
              <p className="text-[11.5px] leading-[1.7] text-ink-muted">{t('mattingEmptyDesc')}</p>
              <Button size="sm" className="mt-1" onClick={onPick}>
                {t('pick')}
              </Button>
            </div>
          )}

          {item && (
            <div
              className="relative flex-none overflow-hidden rounded-[3px] shadow-[0_14px_36px_rgba(28,28,26,0.22),0_0_0_1px_rgba(28,28,26,0.06)]"
              style={{
                width: displayWidth,
                height: displayHeight,
                transform: `translate(${pan.x}px, ${pan.y}px)`,
                ...(showMatte && bgKind === 'transparent' ? CHECKER_STYLE : {}),
                ...(showMatte && bgKind === 'color' ? { backgroundColor: bgColor } : {}),
              }}
            >
              {showMatte && bgKind === 'image' && bgImageUrl && (
                <img
                  src={bgImageUrl}
                  alt=""
                  className="pointer-events-none absolute inset-0 h-full w-full object-cover"
                />
              )}
              <div
                ref={stageRef}
                onPointerDown={beginDraw}
                onPointerMove={movingDraw}
                onPointerUp={endDraw}
                onPointerCancel={endDraw}
                className={cn(
                  'relative h-full w-full',
                  roiDrawMode ? 'cursor-crosshair' : sizePreset !== 'original' && !spacePressed && 'cursor-move',
                )}
              >
                <img
                  src={previewUrl}
                  alt={item.name}
                  className={cn(
                    'select-none',
                    sizePreset === 'original' ? 'block h-full w-full object-contain' : 'pointer-events-none absolute',
                  )}
                  style={
                    sizePreset === 'original'
                      ? undefined
                      : {
                          left: fgRect.x * scale,
                          top: fgRect.y * scale,
                          width: fgRect.width * scale,
                          height: fgRect.height * scale,
                        }
                  }
                  draggable={false}
                />
                {roi && (
                  <div
                    className="pointer-events-none absolute border border-dashed border-info bg-info/10"
                    style={{
                      left: roi[0] * scale,
                      top: roi[1] * scale,
                      width: (roi[2] - roi[0]) * scale,
                      height: (roi[3] - roi[1]) * scale,
                    }}
                  />
                )}
                {drawRect && (
                  <div
                    className="pointer-events-none absolute border-2 border-dashed border-warn bg-warn/15"
                    style={{
                      left: Math.min(drawRect.x0, drawRect.x1) * scale,
                      top: Math.min(drawRect.y0, drawRect.y1) * scale,
                      width: Math.abs(drawRect.x1 - drawRect.x0) * scale,
                      height: Math.abs(drawRect.y1 - drawRect.y0) * scale,
                    }}
                  />
                )}
              </div>
            </div>
          )}

          {running && (
            <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2.5 bg-app-surface/80 backdrop-blur-[2px]">
              <Loader2 className="h-6 w-6 animate-spin text-info" />
              <span className="text-[12.5px] text-ink-secondary">
                {runningFirstLoad ? t('mattingRunningFirst') : t('mattingRunning')}
              </span>
            </div>
          )}
        </div>

        <div className="flex flex-none items-center justify-between gap-3 border-t border-line px-4 py-1.5 text-[10.5px] text-ink-faint">
          <div className="flex items-center gap-1.5 font-mono">
            <span>{item ? `${outDims.width} × ${outDims.height} · ${Math.round(scale * 100)}%` : ''}</span>
            {item && (
              <>
                <button
                  type="button"
                  onClick={() => zoomBy(1 / 1.2)}
                  className="rounded border border-line px-1 text-ink-muted hover:text-ink"
                >
                  -
                </button>
                <button
                  type="button"
                  onClick={() => zoomBy(1.2)}
                  className="rounded border border-line px-1 text-ink-muted hover:text-ink"
                >
                  +
                </button>
                <button
                  type="button"
                  onClick={resetView}
                  className="rounded border border-line px-1.5 text-ink-muted hover:text-ink"
                >
                  {t('zoomFit')}
                </button>
              </>
            )}
          </div>
          <span>
            {item
              ? item.matted
                ? compareSource
                  ? t('mattingViewingSource')
                  : t('mattingReadyHint')
                : t('mattingPendingHint')
              : ''}
          </span>
        </div>
      </section>

      <aside className="flex w-[300px] flex-none flex-col border-l border-line bg-app-surface-3">
        {!item ? (
          <div className="flex flex-1 items-center justify-center px-6 text-center text-[11.5px] leading-[1.7] text-ink-faint">
            {t('mattingPanelEmpty')}
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-3.5 py-3.5">
            {!activeModelReady && (
              <div className="rounded-lg border border-warn/30 bg-warn-soft px-3 py-2.5 text-[11.5px] text-warn">
                <p className="font-medium">
                  {model === 'ppmattingv2' ? t('mattingPortraitModelTitle') : t('mattingModelTitle')}
                </p>
                <p className="mt-1 text-[11px] leading-4 opacity-90">
                  {model === 'ppmattingv2' ? t('mattingPortraitModelDesc') : t('mattingModelDesc')}
                </p>
                <Button
                  size="sm"
                  variant="outline"
                  className="mt-2 h-7 w-full gap-1 text-[11px]"
                  disabled={downloading}
                  onClick={() => onDownloadModel(model)}
                >
                  {downloading ? (
                    <>
                      <Loader2 className="h-3 w-3 animate-spin" />
                      {t('downloadingPercent', { percent: dl?.percent ?? 0 })}
                    </>
                  ) : (
                    <>
                      <Download className="h-3 w-3" />
                      {t('mattingModelDownload')}
                    </>
                  )}
                </Button>
              </div>
            )}

            <div className="space-y-2 rounded-lg border border-line bg-app-surface p-3">
              <div className="flex items-center justify-between">
                <span className="text-[12px] font-semibold text-ink">{t('mattingActionTitle')}</span>
                {roi && (
                  <button
                    type="button"
                    onClick={() => {
                      setRoi(null)
                      void runMatting(null)
                    }}
                    className="inline-flex items-center gap-0.5 text-[10.5px] text-ink-muted hover:text-ink"
                  >
                    <Trash2 className="h-3 w-3" />
                    {t('mattingClearRoi')}
                  </button>
                )}
              </div>
              <div className="grid grid-cols-2 gap-1 rounded-md border border-line bg-app-surface-2 p-0.5">
                {(['birefnet', 'ppmattingv2'] as const).map((id) => (
                  <button
                    key={id}
                    type="button"
                    disabled={running}
                    onClick={() => setModel(id)}
                    className={cn(
                      'rounded-[5px] px-2 py-1 text-[11px] transition-colors',
                      model === id
                        ? 'bg-app-surface font-medium text-ink shadow-xs'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {id === 'birefnet' ? t('mattingModelGeneral') : t('mattingModelPortrait')}
                  </button>
                ))}
              </div>
              <div className="flex gap-1.5">
                <Button
                  size="sm"
                  className="h-8 flex-1 gap-1.5 text-[12px]"
                  disabled={running || !activeModelReady}
                  onClick={() =>
                    void runMatting(
                      null,
                      decontaminate,
                      feather,
                      erode,
                      Boolean(item.matted && !roi && item.matte_model === model),
                      model,
                    )
                  }
                >
                  <Scissors className="h-3.5 w-3.5" />
                  {item.matted && !roi ? t('mattingRerun') : t('mattingAutoFull')}
                </Button>
                <Button
                  size="sm"
                  variant={roiDrawMode ? 'default' : 'outline'}
                  className="h-8 gap-1 px-2.5 text-[11.5px]"
                  disabled={running || !activeModelReady}
                  onClick={() => setRoiDrawMode((v) => !v)}
                >
                  <Crop className="h-3.5 w-3.5" />
                  {t('mattingRoiBtn')}
                </Button>
              </div>
              {roi && (
                <p className="font-mono text-[10.5px] text-ink-muted">
                  ROI: {roi[2] - roi[0]}×{roi[3] - roi[1]}
                </p>
              )}
            </div>

            <div className="space-y-2.5 rounded-lg border border-line bg-app-surface p-3">
              <span className="block text-[12px] font-semibold text-ink">{t('mattingRefineTitle')}</span>
              <div className="flex items-center justify-between text-[11.5px]">
                <span className="text-ink-secondary">{t('mattingDecontaminate')}</span>
                <Switch
                  checked={decontaminate}
                  disabled={running}
                  onCheckedChange={(checked) => {
                    setDecontaminate(checked)
                    if (item.matted) void runMatting(roi, checked, feather, erode, false)
                  }}
                />
              </div>
              <div className="space-y-1">
                <div className="flex items-center justify-between text-[11px] text-ink-secondary">
                  <span>{t('mattingFeather')}</span>
                  <span className="font-mono">{feather} px</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={6}
                  step={0.5}
                  value={feather}
                  disabled={running}
                  onChange={(e) => setFeather(Number(e.target.value))}
                  onMouseUp={() => {
                    if (item.matted) void runMatting(roi, decontaminate, feather, erode, false)
                  }}
                  onTouchEnd={() => {
                    if (item.matted) void runMatting(roi, decontaminate, feather, erode, false)
                  }}
                  className="w-full accent-info"
                />
              </div>
              <div className="space-y-1">
                <div className="flex items-center justify-between text-[11px] text-ink-secondary">
                  <span>{t('mattingErode')}</span>
                  <span className="font-mono">{erode} px</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={4}
                  step={0.5}
                  value={erode}
                  disabled={running}
                  onChange={(e) => setErode(Number(e.target.value))}
                  onMouseUp={() => {
                    if (item.matted) void runMatting(roi, decontaminate, feather, erode, false)
                  }}
                  onTouchEnd={() => {
                    if (item.matted) void runMatting(roi, decontaminate, feather, erode, false)
                  }}
                  className="w-full accent-info"
                />
              </div>
            </div>

            <div className="space-y-2.5 rounded-lg border border-line bg-app-surface p-3">
              <span className="block text-[12px] font-semibold text-ink">{t('mattingBgTitle')}</span>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  title={t('mattingBgTransparent')}
                  onClick={() => setBgKind('transparent')}
                  className={cn(
                    'h-7 w-7 rounded-md border',
                    bgKind === 'transparent' ? 'border-info ring-2 ring-info/30' : 'border-line-strong',
                  )}
                  style={CHECKER_STYLE}
                />
                {BG_PRESETS.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    aria-label={preset.id}
                    onClick={() => {
                      setBgKind('color')
                      setBgColor(preset.color)
                    }}
                    className={cn(
                      'h-7 w-7 rounded-md border',
                      bgKind === 'color' && bgColor.toLowerCase() === preset.color
                        ? 'border-info ring-2 ring-info/30'
                        : 'border-line-strong',
                    )}
                    style={{ backgroundColor: preset.color }}
                  />
                ))}
                <label
                  className="relative flex h-7 w-7 cursor-pointer items-center justify-center rounded-md border border-dashed border-line-strong text-[11px] text-ink-muted"
                  title={t('color')}
                >
                  +
                  <input
                    type="color"
                    value={bgColor}
                    onChange={(e) => {
                      setBgKind('color')
                      setBgColor(e.target.value)
                    }}
                    className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                  />
                </label>
                <button
                  type="button"
                  onClick={() => bgFileRef.current?.click()}
                  className={cn(
                    'ml-auto inline-flex h-7 items-center gap-1 rounded-md border px-2 text-[11px]',
                    bgKind === 'image'
                      ? 'border-info/40 bg-info-soft text-info'
                      : 'border-line text-ink-muted hover:text-ink',
                  )}
                >
                  <Upload className="h-3 w-3" />
                  {t('mattingBgImage')}
                </button>
              </div>
              <input
                ref={bgFileRef}
                type="file"
                accept="image/*"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ''
                  if (!file) return
                  const nextUrl = URL.createObjectURL(file)
                  setBgImageUrl((prev) => {
                    if (prev) URL.revokeObjectURL(prev)
                    return nextUrl
                  })
                  setBgKind('image')
                }}
              />
            </div>

            <div className="space-y-2.5 rounded-lg border border-line bg-app-surface p-3">
              <div className="flex items-center justify-between">
                <span className="text-[12px] font-semibold text-ink">{t('mattingSizeTitle')}</span>
                {sizePreset !== 'original' && (
                  <button
                    type="button"
                    onClick={() => {
                      setSubjectScale(1)
                      setSubjectOffset({ x: 0, y: 0 })
                    }}
                    className="text-[10.5px] text-ink-muted hover:text-ink"
                  >
                    {t('mattingSizeCenter')}
                  </button>
                )}
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                {MATTE_SIZE_PRESETS.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => {
                      setSizePreset(preset.id)
                      setSubjectOffset({ x: 0, y: 0 })
                    }}
                    className={cn(
                      'flex items-center justify-between rounded-md border px-2 py-1 text-[11px] transition-colors',
                      sizePreset === preset.id
                        ? 'border-info bg-info-soft text-info'
                        : 'border-line text-ink-secondary hover:text-ink',
                    )}
                  >
                    <span>{t(preset.labelKey)}</span>
                    {preset.spec && <span className="font-mono text-[9.5px] opacity-75">{preset.spec}</span>}
                  </button>
                ))}
              </div>
              {sizePreset !== 'original' && (
                <div className="space-y-1.5 pt-0.5">
                  <div className="flex items-center justify-between text-[11px] text-ink-secondary">
                    <span>{t('mattingSubjectScale')}</span>
                    <span className="font-mono">{Math.round(subjectScale * 100)}%</span>
                  </div>
                  <input
                    type="range"
                    min={0.7}
                    max={1.8}
                    step={0.05}
                    value={subjectScale}
                    onChange={(e) => setSubjectScale(Number(e.target.value))}
                    className="w-full accent-info"
                  />
                  <p className="text-[10px] text-ink-faint">{t('mattingSizeDragHint')}</p>
                </div>
              )}
            </div>

            <div className="mt-auto space-y-2 pt-2">
              <div className="flex gap-1.5">
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 flex-1 gap-1 text-[11.5px]"
                  disabled={!item.matted}
                  onClick={() => void exportMatte()}
                >
                  <Download className="h-3.5 w-3.5" />
                  {t('mattingExport')}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 flex-1 gap-1 text-[11.5px]"
                  disabled={!item.matted || copying}
                  onClick={() => void copyMatte()}
                >
                  {copying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Copy className="h-3.5 w-3.5" />}
                  {t('copyImage')}
                </Button>
              </div>
              <div className="flex gap-1.5">
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 flex-1 gap-1 text-[11.5px]"
                  disabled={!item.matted || saving}
                  onClick={() => void saveToLibrary()}
                >
                  {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderPlus className="h-3.5 w-3.5" />}
                  {t('saveToLibrary')}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 flex-1 gap-1 text-[11.5px]"
                  disabled={!item.matted || sendingEdit}
                  onClick={() => void sendToEdit()}
                >
                  {sendingEdit ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                  {t('mattingToEdit')}
                </Button>
              </div>
            </div>
          </div>
        )}
      </aside>
    </div>
  )
}
