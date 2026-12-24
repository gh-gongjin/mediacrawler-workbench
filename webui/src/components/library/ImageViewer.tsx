import { useCallback, useEffect, useRef, useState, type PointerEvent, type ReactNode, type WheelEvent } from 'react'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import {
  ArrowLeftRight,
  ChevronLeft,
  ChevronRight,
  Columns2,
  ExternalLink,
  Maximize2,
  Minus,
  Pause,
  Play,
  Plus,
  Rows3,
  Square,
  X,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'

const MIN_SCALE = 1
const MAX_SCALE = 6
const WHEEL_STEP = 1.12
const BUTTON_STEP = 1.25
const DOUBLE_CLICK_SCALE = 2.5

function clampScale(value: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, value))
}

interface ImageViewerProps {
  /** 一组可查看的图片地址，至少一个；为空时由父级直接不渲染该组件。 */
  srcs: string[]
  index: number
  onIndexChange: (index: number) => void
  title?: string
  onClose: () => void
  initialMode?: 'single' | 'double' | 'webtoon'
  onModeChange?: (mode: 'single' | 'double' | 'webtoon') => void
}

/**
 * 素材图片的查看器，支持一组图片逐张翻看。
 *
 * 1 倍时按 `object-contain` 完整显示原图（不裁剪），滚轮或按钮可放大到 6 倍查看细节，
 * 放大后可拖拽平移，双击在「适应屏幕」与 2.5 倍之间切换；换图时缩放与平移自动复位。
 *
 * 采用嵌套 Radix Dialog 而非自绘浮层：ESC 只关最上层、焦点留在查看器内、body 滚动锁由 Radix 统一计数。
 */
export function ImageViewer({
  srcs,
  index,
  onIndexChange,
  title,
  onClose,
  initialMode = 'single',
  onModeChange,
}: ImageViewerProps) {
  const { t } = useTranslation('library')
  const total = srcs.length
  const safeIndex = Math.min(Math.max(index, 0), total - 1)
  const src = srcs[safeIndex]
  const multi = total > 1
  const stageRef = useRef<HTMLDivElement>(null)
  const scaleRef = useRef(MIN_SCALE)
  const offsetRef = useRef({ x: 0, y: 0 })
  const dragRef = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null)
  /** 本次按下是否产生了位移，用来区分「拖拽平移」与「点击空白关闭」。 */
  const movedRef = useRef(false)
  const [scale, setScale] = useState(MIN_SCALE)
  const [offset, setOffset] = useState(offsetRef.current)
  const [dragging, setDragging] = useState(false)
  const [broken, setBroken] = useState(false)
  const [readingMode, setReadingMode] = useState<'single' | 'double' | 'webtoon'>(initialMode)
  const [rtl, setRtl] = useState(false)
  const [autoPlay, setAutoPlay] = useState(false)

  const changeReadingMode = (next: 'single' | 'double' | 'webtoon') => {
    setReadingMode(next)
    onModeChange?.(next)
  }

  const commit = useCallback((nextScale: number, nextOffset: { x: number; y: number }) => {
    scaleRef.current = nextScale
    offsetRef.current = nextOffset
    setScale(nextScale)
    setOffset(nextOffset)
  }, [])

  const reset = useCallback(() => commit(MIN_SCALE, { x: 0, y: 0 }), [commit])

  // 换图时把缩放、平移和加载失败标记一起复位；放在渲染期做，避免新图带着旧变换闪一帧
  const [prevSrc, setPrevSrc] = useState(src)
  if (prevSrc !== src) {
    setPrevSrc(src)
    setBroken(false)
    commit(MIN_SCALE, { x: 0, y: 0 })
  }

  const step = useCallback(
    (delta: number) => {
      const jump = readingMode === 'double' ? delta * 2 : delta
      const next = Math.min(Math.max(safeIndex + jump, 0), total - 1)
      if (next !== safeIndex) onIndexChange(next)
    },
    [onIndexChange, readingMode, safeIndex, total],
  )

  useEffect(() => {
    if (!multi) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'ArrowLeft') {
        event.preventDefault()
        step(rtl ? 1 : -1)
      } else if (event.key === 'ArrowRight') {
        event.preventDefault()
        step(rtl ? -1 : 1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [multi, rtl, step])

  // 静默预加载后 3 页，减少翻页等待
  useEffect(() => {
    if (!multi) return
    for (let i = 1; i <= 3; i++) {
      const nextUrl = srcs[safeIndex + i]
      if (nextUrl) {
        const img = new window.Image()
        img.referrerPolicy = 'no-referrer'
        img.src = nextUrl
      }
    }
  }, [multi, safeIndex, srcs])

  // 自动翻页幻灯片模式
  useEffect(() => {
    if (!autoPlay || !multi) return
    if (safeIndex >= total - 1) {
      setAutoPlay(false)
      return
    }
    const timer = window.setInterval(() => step(1), 4000)
    return () => window.clearInterval(timer)
  }, [autoPlay, multi, safeIndex, step, total])

  /** 以 anchor（视口坐标）为锚点缩放，保持锚点下的像素不动；不传 anchor 则按中心缩放。 */
  const zoomTo = useCallback(
    (rawScale: number, anchor?: { x: number; y: number }) => {
      const prev = scaleRef.current
      const next = clampScale(rawScale)
      if (next === prev) return

      if (next === MIN_SCALE) {
        commit(MIN_SCALE, { x: 0, y: 0 })
        return
      }

      const ratio = next / prev
      const rect = stageRef.current?.getBoundingClientRect()
      let nextOffset: { x: number; y: number }

      if (rect && anchor) {
        const ax = anchor.x - rect.left - rect.width / 2
        const ay = anchor.y - rect.top - rect.height / 2
        nextOffset = {
          x: ax - (ax - offsetRef.current.x) * ratio,
          y: ay - (ay - offsetRef.current.y) * ratio,
        }
      } else {
        nextOffset = {
          x: offsetRef.current.x * ratio,
          y: offsetRef.current.y * ratio,
        }
      }

      commit(next, nextOffset)
    },
    [commit],
  )

  // 滚轮缩放：用 React 的 onWheel（挂在 stage 上），原生 addEventListener 在 Portal 首帧
  // 拿不到 ref 就会永久漏绑，这里不做第二套监听。
  const handleWheel = (event: WheelEvent<HTMLDivElement>) => {
    const factor = event.deltaY < 0 ? WHEEL_STEP : 1 / WHEEL_STEP
    zoomTo(scaleRef.current * factor, { x: event.clientX, y: event.clientY })
  }

  const handlePointerDown = (event: PointerEvent<HTMLDivElement>) => {
    movedRef.current = false
    if (scaleRef.current <= MIN_SCALE) return
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = {
      x: event.clientX,
      y: event.clientY,
      ox: offsetRef.current.x,
      oy: offsetRef.current.y,
    }
    setDragging(true)
  }

  const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag) return
    const dx = event.clientX - drag.x
    const dy = event.clientY - drag.y
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) movedRef.current = true
    const next = { x: drag.ox + dx, y: drag.oy + dy }
    offsetRef.current = next
    setOffset(next)
  }

  const handlePointerEnd = () => {
    dragRef.current = null
    setDragging(false)
  }

  const zoomed = scale > MIN_SCALE + 0.001

  return (
    <DialogPrimitive.Root
      open
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[9998] bg-black/90 backdrop-blur-sm data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0" />
        <DialogPrimitive.Content
          className="fixed inset-0 z-[9999] flex flex-col outline-none data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0"
          onOpenAutoFocus={(event) => event.preventDefault()}
        >
          <DialogPrimitive.Title className="sr-only">{title || t('detail.viewImage')}</DialogPrimitive.Title>
          <DialogPrimitive.Description className="sr-only">
            {t('detail.viewerHint')}
          </DialogPrimitive.Description>

          <div className="flex shrink-0 items-center gap-3 border-b border-white/10 bg-black/60 px-4 py-2.5 text-white">
            <span className="min-w-0 flex-1 truncate text-[13px] font-medium">
              {title || t('detail.viewImage')}
            </span>
            {multi && (
              <span className="shrink-0 rounded-md bg-white/10 px-2 py-0.5 text-[11.5px] tabular-nums text-white/85">
                {safeIndex + 1} / {total}
              </span>
            )}
            <span className="shrink-0 rounded-md bg-white/10 px-2 py-0.5 text-[11.5px] tabular-nums text-white/85">
              {Math.round(scale * 100)}%
            </span>
            <div className="flex shrink-0 items-center gap-1">
              {multi && (
                <>
                  <ViewerButton
                    label="单页模式"
                    disabled={readingMode === 'single'}
                    onClick={() => changeReadingMode('single')}
                  >
                    <Square className="h-3.5 w-3.5" />
                  </ViewerButton>
                  <ViewerButton
                    label="双页模式"
                    disabled={readingMode === 'double'}
                    onClick={() => changeReadingMode('double')}
                  >
                    <Columns2 className="h-3.5 w-3.5" />
                  </ViewerButton>
                  <ViewerButton
                    label="条漫模式"
                    disabled={readingMode === 'webtoon'}
                    onClick={() => changeReadingMode('webtoon')}
                  >
                    <Rows3 className="h-3.5 w-3.5" />
                  </ViewerButton>
                  <ViewerButton
                    label={rtl ? '日漫右翻左：开' : '日漫右翻左：关'}
                    onClick={() => setRtl((v) => !v)}
                  >
                    <ArrowLeftRight className={cn('h-3.5 w-3.5', rtl && 'text-amber-400')} />
                  </ViewerButton>
                  <ViewerButton
                    label={autoPlay ? '暂停自动翻页' : '自动翻页 (4s)'}
                    onClick={() => setAutoPlay((v) => !v)}
                  >
                    {autoPlay ? (
                      <Pause className="h-3.5 w-3.5 text-amber-400" />
                    ) : (
                      <Play className="h-3.5 w-3.5" />
                    )}
                  </ViewerButton>
                  <ViewerButton
                    label={t('detail.prevImage')}
                    disabled={safeIndex === 0}
                    onClick={() => step(-1)}
                  >
                    <ChevronLeft className="h-4 w-4" />
                  </ViewerButton>
                  <ViewerButton
                    label={t('detail.nextImage')}
                    disabled={safeIndex >= total - 1}
                    onClick={() => step(1)}
                  >
                    <ChevronRight className="h-4 w-4" />
                  </ViewerButton>
                </>
              )}
              <ViewerButton
                label={t('detail.zoomOut')}
                disabled={!zoomed}
                onClick={() => zoomTo(scaleRef.current / BUTTON_STEP)}
              >
                <Minus className="h-4 w-4" />
              </ViewerButton>
              <ViewerButton
                label={t('detail.zoomIn')}
                disabled={scale >= MAX_SCALE}
                onClick={() => zoomTo(scaleRef.current * BUTTON_STEP)}
              >
                <Plus className="h-4 w-4" />
              </ViewerButton>
              <ViewerButton label={t('detail.fitScreen')} disabled={!zoomed} onClick={reset}>
                <Maximize2 className="h-4 w-4" />
              </ViewerButton>
              <a
                href={src}
                target="_blank"
                rel="noreferrer noopener"
                title={t('detail.openOriginal')}
                className="inline-flex h-8 w-8 items-center justify-center rounded-md text-white/85 transition hover:bg-white/15 hover:text-white"
              >
                <ExternalLink className="h-4 w-4" />
              </a>
              <ViewerButton label={t('detail.closeViewer')} onClick={onClose}>
                <X className="h-4 w-4" />
              </ViewerButton>
            </div>
          </div>

          {readingMode === 'webtoon' && multi ? (
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
              <div className="mx-auto flex max-w-3xl flex-col items-center gap-2">
                {srcs.map((itemSrc, idx) => (
                  <img
                    key={`${itemSrc}-${idx}`}
                    src={itemSrc}
                    alt={`${title || ''} ${idx + 1}`}
                    loading="lazy"
                    referrerPolicy="no-referrer"
                    className="w-full select-none rounded object-contain"
                  />
                ))}
              </div>
            </div>
          ) : (
            <div
              ref={stageRef}
              className={cn(
                'relative flex min-h-0 flex-1 items-center justify-center overflow-hidden p-4',
                zoomed ? (dragging ? 'cursor-grabbing' : 'cursor-grab') : 'cursor-zoom-in',
              )}
              onPointerDown={handlePointerDown}
              onWheel={handleWheel}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerEnd}
              onPointerCancel={handlePointerEnd}
              onDoubleClick={(event) => {
                if (zoomed) reset()
                else zoomTo(DOUBLE_CLICK_SCALE, { x: event.clientX, y: event.clientY })
              }}
              onClick={(event) => {
                if (movedRef.current) {
                  movedRef.current = false
                  return
                }
                if (event.target === event.currentTarget) onClose()
              }}
            >
              {broken ? (
                <span className="text-[13px] text-white/70">{t('detail.imageBroken')}</span>
              ) : readingMode === 'double' && multi ? (
                <div
                  className={cn(
                    'flex max-h-full max-w-full items-center justify-center gap-2',
                    rtl && 'flex-row-reverse',
                  )}
                >
                  <img
                    src={src}
                    alt={title || ''}
                    draggable={false}
                    referrerPolicy="no-referrer"
                    onError={() => setBroken(true)}
                    className="max-h-full max-w-[49%] select-none object-contain"
                  />
                  {safeIndex + 1 < total && (
                    <img
                      src={srcs[safeIndex + 1]}
                      alt={title || ''}
                      draggable={false}
                      referrerPolicy="no-referrer"
                      className="max-h-full max-w-[49%] select-none object-contain"
                    />
                  )}
                </div>
              ) : (
                <img
                  src={src}
                  alt={title || ''}
                  draggable={false}
                  referrerPolicy="no-referrer"
                  onError={() => setBroken(true)}
                  className="max-h-full max-w-full select-none object-contain"
                  style={{
                    transform: `translate3d(${offset.x}px, ${offset.y}px, 0) scale(${scale})`,
                    transition: dragging ? 'none' : 'transform 140ms ease-out',
                  }}
                />
              )}
            </div>
          )}

          <div className="shrink-0 border-t border-white/10 bg-black/60 px-4 py-2 text-center text-[11.5px] text-white/55">
            {t('detail.viewerHint')}
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

function ViewerButton({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string
  disabled?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      className="inline-flex h-8 w-8 items-center justify-center rounded-md text-white/85 transition hover:bg-white/15 hover:text-white disabled:pointer-events-none disabled:opacity-35"
    >
      {children}
    </button>
  )
}
