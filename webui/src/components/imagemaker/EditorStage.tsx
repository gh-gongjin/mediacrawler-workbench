import { useEffect, useRef, useState } from 'react'
import type { DragEvent, PointerEvent as ReactPointerEvent } from 'react'
import { Eraser, ImagePlus, Loader2, Paintbrush, RotateCcw, RotateCw, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { imageMakerApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { ImageMakerItem, ImageMakerLine } from '@/types/imageMaker'
import { clamp, fontStack, isEraseOnlyLine, rendersLine, strokeColor } from './utils'
import { useCanvasViewport } from './useCanvasViewport'

interface Props {
  item: ImageMakerItem | null
  lines: ImageMakerLine[]
  selectedLineId: string
  busyLabel: string
  erasing: boolean
  onSelectLine: (lineId: string) => void
  onMoveLine: (lineId: string, cx: number, cy: number) => void
  onDeleteLine: (lineId: string) => void
  onAddEraseBox: (box: number[][]) => void
  onBrushErase: (maskBlob: Blob) => Promise<void>
  onPick: () => void
  onDropFiles: (files: File[]) => void
  // 顺时针角度：右转 90、左转 270；行坐标由服务端一起转
  onRotate: (degrees: 90 | 270) => void
  rotating: boolean
}

interface DragState {
  id: string
  startX: number
  startY: number
  cx: number
  cy: number
  scale: number
}

export function EditorStage({
  item,
  lines,
  selectedLineId,
  busyLabel,
  erasing,
  onSelectLine,
  onMoveLine,
  onDeleteLine,
  onAddEraseBox,
  onBrushErase,
  onPick,
  onDropFiles,
  onRotate,
  rotating,
}: Props) {
  const { t } = useTranslation('imageMaker')
  const containerRef = useRef<HTMLDivElement | null>(null)
  const stageCanvasRef = useRef<HTMLDivElement | null>(null)
  const brushCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const brushMaskRef = useRef<HTMLCanvasElement | null>(null)
  const brushLastPtRef = useRef<{ x: number; y: number } | null>(null)
  const brushDrawingRef = useRef(false)

  const [dragover, setDragover] = useState(false)
  const [eraseDrawMode, setEraseDrawMode] = useState(false)
  const [brushMode, setBrushMode] = useState(false)
  const [brushSize, setBrushSize] = useState(28)
  const [hasBrushStrokes, setHasBrushStrokes] = useState(false)
  const [drawRect, setDrawRect] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null)
  const dragRef = useRef<DragState | null>(null)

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
    width: item?.width ?? 0,
    height: item?.height ?? 0,
  })

  const clearBrush = () => {
    const vis = brushCanvasRef.current
    const msk = brushMaskRef.current
    if (vis) vis.getContext('2d')?.clearRect(0, 0, vis.width, vis.height)
    if (msk) {
      const ctx = msk.getContext('2d')
      if (ctx) {
        ctx.fillStyle = '#000000'
        ctx.fillRect(0, 0, msk.width, msk.height)
      }
    }
    setHasBrushStrokes(false)
  }

  useEffect(() => {
    setBrushMode(false)
    setEraseDrawMode(false)
    clearBrush()
  }, [item?.id])

  useEffect(() => {
    if (!item) return
    if (!brushMaskRef.current) {
      brushMaskRef.current = document.createElement('canvas')
    }
    const msk = brushMaskRef.current
    if (msk.width !== item.width || msk.height !== item.height) {
      msk.width = item.width
      msk.height = item.height
      const ctx = msk.getContext('2d')
      if (ctx) {
        ctx.fillStyle = '#000000'
        ctx.fillRect(0, 0, msk.width, msk.height)
      }
    }
  }, [item?.id, item?.width, item?.height])

  const beginDrag = (event: ReactPointerEvent<HTMLDivElement>, line: ImageMakerLine) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.stopPropagation()
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = {
      id: line.id,
      startX: event.clientX,
      startY: event.clientY,
      cx: line.cx,
      cy: line.cy,
      scale: scale || 1,
    }
    onSelectLine(line.id)
  }

  const moving = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag || !item) return
    const cx = clamp(Math.round(drag.cx + (event.clientX - drag.startX) / drag.scale), 0, item.width)
    const cy = clamp(Math.round(drag.cy + (event.clientY - drag.startY) / drag.scale), 0, item.height)
    onMoveLine(drag.id, cx, cy)
  }

  const endDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) return
    dragRef.current = null
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  const stagePoint = (clientX: number, clientY: number) => {
    const el = stageCanvasRef.current
    if (!el || !item) return null
    const rect = el.getBoundingClientRect()
    const factor = scale || 1
    return {
      x: clamp(Math.round((clientX - rect.left) / factor), 0, item.width),
      y: clamp(Math.round((clientY - rect.top) / factor), 0, item.height),
    }
  }

  const drawBrushSegment = (from: { x: number; y: number }, to: { x: number; y: number }) => {
    const visCtx = brushCanvasRef.current?.getContext('2d')
    const mskCtx = brushMaskRef.current?.getContext('2d')
    for (const [ctx, color] of [
      [visCtx, 'rgba(239, 68, 68, 0.55)'],
      [mskCtx, '#ffffff'],
    ] as const) {
      if (!ctx) continue
      ctx.save()
      ctx.strokeStyle = color
      ctx.fillStyle = color
      ctx.lineCap = 'round'
      ctx.lineJoin = 'round'
      ctx.lineWidth = brushSize
      ctx.beginPath()
      ctx.moveTo(from.x, from.y)
      ctx.lineTo(to.x, to.y)
      ctx.stroke()
      ctx.restore()
    }
  }

  const applyBrushErase = async () => {
    const msk = brushMaskRef.current
    if (!msk || !hasBrushStrokes) return
    const blob = await new Promise<Blob | null>((resolve) => msk.toBlob(resolve, 'image/png'))
    if (!blob) return
    await onBrushErase(blob)
    clearBrush()
  }

  const beginDrawErase = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (spacePressed || event.button === 1) return
    if (brushMode && event.button === 0 && item) {
      const pt = stagePoint(event.clientX, event.clientY)
      if (!pt) return
      event.preventDefault()
      event.stopPropagation()
      event.currentTarget.setPointerCapture(event.pointerId)
      brushDrawingRef.current = true
      brushLastPtRef.current = pt
      drawBrushSegment(pt, pt)
      setHasBrushStrokes(true)
      return
    }
    if (!eraseDrawMode || event.button !== 0 || !item) return
    const pt = stagePoint(event.clientX, event.clientY)
    if (!pt) return
    event.preventDefault()
    event.stopPropagation()
    event.currentTarget.setPointerCapture(event.pointerId)
    setDrawRect({ x0: pt.x, y0: pt.y, x1: pt.x, y1: pt.y })
  }

  const movingDrawErase = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (brushDrawingRef.current && brushMode) {
      const pt = stagePoint(event.clientX, event.clientY)
      if (!pt || !brushLastPtRef.current) return
      drawBrushSegment(brushLastPtRef.current, pt)
      brushLastPtRef.current = pt
      return
    }
    if (!drawRect || !eraseDrawMode) return
    const pt = stagePoint(event.clientX, event.clientY)
    if (!pt) return
    setDrawRect((prev) => (prev ? { ...prev, x1: pt.x, y1: pt.y } : null))
  }

  const endDrawErase = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (brushDrawingRef.current) {
      brushDrawingRef.current = false
      brushLastPtRef.current = null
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
    setEraseDrawMode(false)
    if (x1 - x0 >= 8 && y1 - y0 >= 8) {
      onAddEraseBox([
        [x0, y0],
        [x1, y0],
        [x1, y1],
        [x0, y1],
      ])
    }
  }

  const dropFiles = (event: DragEvent<HTMLElement>) => {
    event.preventDefault()
    setDragover(false)
    const files = Array.from(event.dataTransfer?.files ?? [])
    if (files.length) onDropFiles(files)
  }

  const displayWidth = item ? Math.round(item.width * scale) : 0
  const displayHeight = item ? Math.round(item.height * scale) : 0
  const imageUrl = item
    ? imageMakerApi.itemFileUrl(item.id, 'base', item.image_stamp || item.updated_at)
    : ''

  return (
    <section
      className={cn(
        'relative flex min-h-0 min-w-0 flex-1 flex-col bg-app-surface-2 transition-colors',
        dragover && 'bg-info-soft/60',
      )}
      onDragOver={(event) => {
        event.preventDefault()
        setDragover(true)
      }}
      onDragLeave={() => setDragover(false)}
      onDrop={dropFiles}
    >
      <div
        ref={containerRef}
        onWheel={onWheel}
        onPointerDown={(e) => beginPan(e, !eraseDrawMode && !brushMode)}
        onPointerMove={movePan}
        onPointerUp={endPan}
        onPointerCancel={endPan}
        className={cn(
          'relative flex min-h-0 flex-1 items-center justify-center overflow-hidden p-8',
          panning ? 'cursor-grabbing' : (spacePressed || (!eraseDrawMode && !brushMode)) && 'cursor-grab',
        )}
      >
        {item && (
          <div className="absolute left-1/2 top-0.5 z-10 flex -translate-x-1/2 flex-col items-center gap-1">
            <div className="flex items-center gap-0.5 rounded-full border border-line/70 bg-app-surface/90 px-1 py-0.5 shadow-sm backdrop-blur-sm">
              <button
                type="button"
                title={t('rotateLeft')}
                aria-label={t('rotateLeft')}
                disabled={rotating || Boolean(busyLabel)}
                onClick={() => onRotate(270)}
                className="flex h-6 items-center gap-1 rounded-full px-2 text-[11px] text-ink-muted transition-colors hover:bg-ink/[0.05] hover:text-ink disabled:opacity-40"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                {t('rotateLeftShort')}
              </button>
              <span className="h-3.5 w-px bg-line" aria-hidden="true" />
              <button
                type="button"
                title={t('rotateRight')}
                aria-label={t('rotateRight')}
                disabled={rotating || Boolean(busyLabel)}
                onClick={() => onRotate(90)}
                className="flex h-6 items-center gap-1 rounded-full px-2 text-[11px] text-ink-muted transition-colors hover:bg-ink/[0.05] hover:text-ink disabled:opacity-40"
              >
                <RotateCw className="h-3.5 w-3.5" />
                {t('rotateRightShort')}
              </button>
              <span className="h-3.5 w-px bg-line" aria-hidden="true" />
              <button
                type="button"
                title={t('drawEraseHint')}
                aria-label={t('drawErase')}
                disabled={rotating || Boolean(busyLabel)}
                onClick={() => {
                  setEraseDrawMode((prev) => !prev)
                  setBrushMode(false)
                }}
                className={cn(
                  'flex h-6 items-center gap-1 rounded-full px-2 text-[11px] transition-colors disabled:opacity-40',
                  eraseDrawMode
                    ? 'bg-warn text-white'
                    : 'text-ink-muted hover:bg-ink/[0.05] hover:text-ink',
                )}
              >
                <Eraser className="h-3.5 w-3.5" />
                {t('drawErase')}
              </button>
              <span className="h-3.5 w-px bg-line" aria-hidden="true" />
              <button
                type="button"
                title={t('brushEraseHint')}
                aria-label={t('brushErase')}
                disabled={rotating || Boolean(busyLabel)}
                onClick={() => {
                  setBrushMode((prev) => !prev)
                  setEraseDrawMode(false)
                }}
                className={cn(
                  'flex h-6 items-center gap-1 rounded-full px-2 text-[11px] transition-colors disabled:opacity-40',
                  brushMode
                    ? 'bg-bad text-white'
                    : 'text-ink-muted hover:bg-ink/[0.05] hover:text-ink',
                )}
              >
                <Paintbrush className="h-3.5 w-3.5" />
                {t('brushErase')}
              </button>
            </div>
            {brushMode && (
              <div className="flex items-center gap-2 rounded-full border border-line/70 bg-app-surface/95 px-3 py-1 text-[11px] shadow-sm backdrop-blur-sm">
                <span className="text-ink-secondary">{t('brushSize')}</span>
                <input
                  type="range"
                  min={8}
                  max={64}
                  step={2}
                  value={brushSize}
                  onChange={(e) => setBrushSize(Number(e.target.value))}
                  className="w-20 accent-bad"
                />
                <span className="w-8 font-mono text-[10.5px] text-ink-muted">{brushSize}px</span>
                <button
                  type="button"
                  disabled={!hasBrushStrokes || Boolean(busyLabel)}
                  onClick={clearBrush}
                  className="rounded px-1.5 py-0.5 text-ink-muted hover:bg-ink/[0.05] hover:text-ink disabled:opacity-40"
                >
                  {t('brushClear')}
                </button>
                <button
                  type="button"
                  disabled={!hasBrushStrokes || Boolean(busyLabel)}
                  onClick={() => void applyBrushErase()}
                  className="rounded-full bg-bad px-2.5 py-0.5 font-medium text-white hover:opacity-90 disabled:opacity-40"
                >
                  {t('brushApply')}
                </button>
              </div>
            )}
          </div>
        )}

        {!item && (
          <div className="flex w-[min(420px,80%)] flex-col items-center gap-2 rounded-2xl border border-dashed border-line-strong bg-app-surface px-8 py-10 text-center">
            <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-app-surface-3">
              <ImagePlus className="h-5 w-5 text-ink-muted" />
            </span>
            <h3 className="text-[13.5px] font-semibold text-ink">{t('emptyTitle')}</h3>
            <p className="text-[11.5px] leading-[1.7] text-ink-muted">{t('emptyDesc')}</p>
            <p className="text-[10.5px] text-ink-faint">{t('emptyHint')}</p>
            <Button size="sm" className="mt-1" onClick={onPick}>
              {t('pick')}
            </Button>
          </div>
        )}

        {item && (
          <div
            className="relative flex-none rounded-[3px] shadow-[0_14px_36px_rgba(28,28,26,0.22),0_0_0_1px_rgba(28,28,26,0.06)]"
            style={{
              width: displayWidth,
              height: displayHeight,
              transform: `translate(${pan.x}px, ${pan.y}px)`,
            }}
          >
            <div
              ref={stageCanvasRef}
              onPointerDown={beginDrawErase}
              onPointerMove={movingDrawErase}
              onPointerUp={endDrawErase}
              onPointerCancel={endDrawErase}
              className={cn(
                'absolute left-0 top-0 overflow-hidden',
                (eraseDrawMode || brushMode) && !spacePressed && 'cursor-crosshair',
              )}
              style={{
                width: item.width,
                height: item.height,
                transform: `scale(${scale})`,
                transformOrigin: 'top left',
              }}
            >
              <img
                src={imageUrl}
                alt={item.name}
                className="block h-full w-full select-none"
                draggable={false}
              />
              {lines.map((line, index) => {
                const selected = line.id === selectedLineId
                if (!rendersLine(line) || isEraseOnlyLine(line)) {
                  // 未替换或纯框选擦除区域：显示可点选轮廓，不渲染多余占位文字
                  const xs = line.box.map((point) => point[0])
                  const ys = line.box.map((point) => point[1])
                  const left = Math.min(...xs)
                  const top = Math.min(...ys)
                  const eraseOnly = isEraseOnlyLine(line)
                  return (
                    <button
                      key={line.id}
                      type="button"
                      data-im-keep={line.id}
                      onClick={() => onSelectLine(line.id)}
                      aria-label={t('lineLabel', { index: index + 1 })}
                      className={cn(
                        'absolute rounded-[3px] border border-dashed',
                        eraseOnly
                          ? selected
                            ? 'border-warn bg-warn/20'
                            : 'border-warn/50 hover:border-warn hover:bg-warn/15'
                          : selected
                            ? 'border-info bg-info-soft/25'
                            : 'border-transparent hover:border-info/50 hover:bg-info-soft/15',
                      )}
                      style={{
                        left,
                        top,
                        width: Math.max(2, Math.max(...xs) - left),
                        height: Math.max(2, Math.max(...ys) - top),
                      }}
                    />
                  )
                }
                const gradient =
                  line.color2 && line.color2 !== line.color
                    ? `linear-gradient(180deg, ${line.color}, ${line.color2})`
                    : undefined
                const align = line.align === 'left' || line.align === 'right' ? line.align : 'center'
                const translateX = align === 'left' ? '0%' : align === 'right' ? '-100%' : '-50%'
                const originX = align === 'left' ? 'left' : align === 'right' ? 'right' : 'center'
                const angle = Number(line.angle ?? 0) || 0
                const letterSpacing =
                  line.letter_spacing !== undefined && line.letter_spacing !== 0
                    ? `${line.letter_spacing}px`
                    : line.vertical
                      ? '2px'
                      : '0.5px'
                return (
                  <div
                    key={line.id}
                    data-im-line={line.id}
                    onPointerDown={(event) => beginDrag(event, line)}
                    onPointerMove={moving}
                    onPointerUp={endDrag}
                    onPointerCancel={endDrag}
                    className={cn(
                      'absolute flex cursor-move items-center justify-center rounded-[4px]',
                      selected && 'ring-2 ring-info ring-offset-2 ring-offset-transparent',
                    )}
                    style={{
                      left: line.cx,
                      top: line.cy,
                      transformOrigin: `${originX} center`,
                      transform: `translate(${translateX}, -50%) rotate(${angle}deg)`,
                      fontSize: line.size,
                      fontWeight: line.weight,
                      textAlign: align,
                      color: line.text ? (gradient ? 'transparent' : line.color) : 'rgba(122,122,122,0.95)',
                      fontFamily: fontStack(line.font),
                      backgroundImage: line.text ? gradient : undefined,
                      WebkitBackgroundClip: gradient ? 'text' : undefined,
                      backgroundClip: gradient ? 'text' : undefined,
                      WebkitTextStroke:
                        line.text && line.stroke
                          ? `${Math.max(1, line.size * 0.035)}px ${strokeColor(line.color)}`
                          : undefined,
                      textShadow: line.text
                        ? '0 2px 2px rgba(84,6,6,0.45)'
                        : '0 0 3px rgba(255,255,255,0.95),0 1px 2px rgba(0,0,0,0.35)',
                      letterSpacing,
                      writingMode: line.vertical ? 'vertical-rl' : undefined,
                      textOrientation: line.vertical ? 'upright' : undefined,
                      whiteSpace: line.vertical ? 'normal' : 'nowrap',
                      userSelect: 'none',
                      touchAction: 'none',
                    }}
                    title={t('dragHint')}
                    aria-label={t('lineLabel', { index: index + 1 })}
                  >
                    {line.text || t('linePlaceholder')}
                    {selected && (
                      <button
                        type="button"
                        aria-label={t('deleteLine')}
                        onPointerDown={(event) => event.stopPropagation()}
                        onClick={(event) => {
                          event.stopPropagation()
                          onDeleteLine(line.id)
                        }}
                        className="absolute -right-3 -top-3 flex h-[18px] w-[18px] items-center justify-center rounded-full border-2 border-white bg-bad text-white shadow"
                      >
                        <X className="h-2.5 w-2.5" />
                      </button>
                    )}
                  </div>
                )
              })}
              {drawRect && (
                <div
                  className="pointer-events-none absolute border-2 border-dashed border-warn bg-warn/15"
                  style={{
                    left: Math.min(drawRect.x0, drawRect.x1),
                    top: Math.min(drawRect.y0, drawRect.y1),
                    width: Math.abs(drawRect.x1 - drawRect.x0),
                    height: Math.abs(drawRect.y1 - drawRect.y0),
                  }}
                />
              )}
              <canvas
                ref={brushCanvasRef}
                width={item.width}
                height={item.height}
                className={cn(
                  'pointer-events-none absolute inset-0 h-full w-full',
                  !brushMode && !hasBrushStrokes && 'hidden',
                )}
              />
            </div>
          </div>
        )}

        {item && item.prepared && lines.length === 0 && (
          <p className="pointer-events-none absolute bottom-3 left-1/2 -translate-x-1/2 rounded-full bg-app-surface/90 px-3 py-1 text-[11px] text-ink-muted shadow-sm">
            {t('noLines')}
          </p>
        )}

        {busyLabel && (
          <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2.5 bg-app-surface/80 backdrop-blur-[2px]">
            <Loader2 className="h-6 w-6 animate-spin text-info" />
            <span className="text-[12.5px] text-ink-secondary">{busyLabel}</span>
          </div>
        )}
      </div>

      <div className="flex flex-none items-center justify-between gap-3 border-t border-line px-4 py-1.5 text-[10.5px] text-ink-faint">
        <div className="flex items-center gap-1.5 font-mono">
          <span>{item ? `${item.width} × ${item.height} · ${Math.round(scale * 100)}%` : ''}</span>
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
        <span className={cn(erasing ? 'text-info' : item?.prepared && !item.erased && 'text-warn')}>
          {item
            ? erasing
              ? t('erasing')
              : item.erased
                ? t('erasedHint')
                : t('notErasedHint')
            : ''}
        </span>
      </div>
    </section>
  )
}
