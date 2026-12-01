import { useEffect, useRef, useState } from 'react'
import type { DragEvent, PointerEvent as ReactPointerEvent } from 'react'
import { ImagePlus, Loader2, RotateCcw, RotateCw, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { imageMakerApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { ImageMakerItem, ImageMakerLine } from '@/types/imageMaker'
import { clamp, fitScale, fontStack, rendersLine, strokeColor } from './utils'

interface Props {
  item: ImageMakerItem | null
  lines: ImageMakerLine[]
  selectedLineId: string
  busyLabel: string
  erasing: boolean
  onSelectLine: (lineId: string) => void
  onMoveLine: (lineId: string, cx: number, cy: number) => void
  onDeleteLine: (lineId: string) => void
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
  onPick,
  onDropFiles,
  onRotate,
  rotating,
}: Props) {
  const { t } = useTranslation('imageMaker')
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [scale, setScale] = useState(1)
  const [dragover, setDragover] = useState(false)
  const dragRef = useRef<DragState | null>(null)

  useEffect(() => {
    const element = containerRef.current
    if (!element || !item) return
    const measure = () => {
      setScale(
        fitScale(element.clientWidth - 64, element.clientHeight - 64, item.width, item.height),
      )
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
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
        className="relative flex min-h-0 flex-1 items-center justify-center overflow-hidden p-8"
      >
        {item && (
          <div className="absolute left-1/2 top-0.5 z-10 flex -translate-x-1/2 items-center gap-0.5 rounded-full border border-line/70 bg-app-surface/90 px-1 py-0.5 shadow-sm backdrop-blur-sm">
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
            style={{ width: displayWidth, height: displayHeight }}
          >
            <div
              className="absolute left-0 top-0 overflow-hidden"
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
                if (!rendersLine(line)) {
                  // 未替换的行保持原图像素，只给一个可点选的虚框，不能拖动
                  const xs = line.box.map((point) => point[0])
                  const ys = line.box.map((point) => point[1])
                  const left = Math.min(...xs)
                  const top = Math.min(...ys)
                  return (
                    <button
                      key={line.id}
                      type="button"
                      data-im-keep={line.id}
                      onClick={() => onSelectLine(line.id)}
                      aria-label={t('lineLabel', { index: index + 1 })}
                      className={cn(
                        'absolute rounded-[3px] border border-dashed',
                        selected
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
                // 行号只能进 aria-label：sr-only 文本在这个缩放层里会被合成层再画一遍，真机上叠出第二份字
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
                      transform: 'translate(-50%, -50%)',
                      fontSize: line.size,
                      fontWeight: line.weight,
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
                      letterSpacing: line.vertical ? '2px' : '0.5px',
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
        <span className="font-mono">
          {item ? `${item.width} × ${item.height} · ${Math.round(scale * 100)}%` : ''}
        </span>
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
