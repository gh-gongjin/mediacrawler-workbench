import { useEffect, useRef, useState, type MouseEvent } from 'react'

interface VoiceWaveformProps {
  peaks: number[]
  duration: number
  /** 0–1，只有正在播放当前音色时才有意义 */
  progress: number
  active: boolean
  onSeek: (ratio: number) => void
  /** 可选裁剪区间 [startSec, endSec]，传入后支持拖拽框选 */
  selection?: [number, number] | null
  onSelectionChange?: (range: [number, number]) => void
}

function fmtTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) seconds = 0
  const minutes = Math.floor(seconds / 60)
  return `${minutes}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`
}

/** 从主题变量取 rgb 三元组；深色主题切换后重画即可跟随 */
function rgbOf(name: string, fallback: string): string {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  const parts = raw.split(/[\s,]+/).filter(Boolean)
  return parts.length >= 3 ? parts.slice(0, 3).join(', ') : fallback
}

function roundedBar(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
): void {
  const radius = width / 2
  const bottom = y + height
  ctx.beginPath()
  ctx.moveTo(x, y + radius)
  ctx.arcTo(x, y, x + radius, y, radius)
  ctx.arcTo(x + width, y, x + width, y + radius, radius)
  ctx.lineTo(x + width, bottom - radius)
  ctx.arcTo(x + width, bottom, x + width - radius, bottom, radius)
  ctx.arcTo(x, bottom, x, bottom - radius, radius)
  ctx.lineTo(x, y + radius)
  ctx.closePath()
  ctx.fill()
}

/** 参考音频波形：2px 圆角细柱，已播段用品牌蓝渐变，带播放头与悬停时间 */
export function VoiceWaveform({
  peaks,
  duration,
  progress,
  active,
  onSeek,
  selection,
  onSelectionChange,
}: VoiceWaveformProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const dragStartRef = useRef<number | null>(null)
  const didDragRef = useRef(false)
  const [size, setSize] = useState({ width: 0, height: 0 })
  const [themeTick, setThemeTick] = useState(0)
  const [hover, setHover] = useState<{ x: number; ratio: number } | null>(null)

  useEffect(() => {
    const wrap = wrapRef.current
    if (!wrap) return
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect
      if (rect) setSize({ width: rect.width, height: rect.height })
    })
    observer.observe(wrap)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const canvas = canvasRef.current
    const { width, height } = size
    if (!canvas || width <= 0 || height <= 0) return
    const dpr = Math.max(1, window.devicePixelRatio || 1)
    canvas.width = Math.round(width * dpr)
    canvas.height = Math.round(height * dpr)
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

    const info = rgbOf('--app-info', '58, 95, 138')
    const ink = rgbOf('--app-ink', '28, 28, 26')
    const ink4 = rgbOf('--app-ink-4', '170, 170, 160')
    const mid = height / 2

    if (peaks.length === 0) {
      ctx.fillStyle = `rgba(${ink4},.5)`
      ctx.fillRect(0, Math.round(mid), width, 1)
      return
    }

    const barWidth = 2
    const gap = 1.4
    const step = barWidth + gap
    const count = Math.max(1, Math.floor((width + gap) / step))
    const amp = Math.max(1, height / 2 - 3)

    const playedGradient = ctx.createLinearGradient(0, 2, 0, height - 2)
    playedGradient.addColorStop(0, `rgba(${info},.55)`)
    playedGradient.addColorStop(0.5, `rgba(${info},.95)`)
    playedGradient.addColorStop(1, `rgba(${info},.55)`)
    const idleGradient = ctx.createLinearGradient(0, 2, 0, height - 2)
    idleGradient.addColorStop(0, `rgba(${ink4},.42)`)
    idleGradient.addColorStop(0.5, `rgba(${ink4},.62)`)
    idleGradient.addColorStop(1, `rgba(${ink4},.42)`)

    const playedUntil = progress * width
    for (let index = 0; index < count; index += 1) {
      const source = Math.round((index / Math.max(1, count - 1)) * (peaks.length - 1))
      const value = Math.min(1, Math.max(0, peaks[source] ?? 0))
      const barHeight = Math.max(2, value * amp * 2)
      const x = index * step
      ctx.fillStyle = x + barWidth / 2 <= playedUntil ? playedGradient : idleGradient
      roundedBar(ctx, x, mid - barHeight / 2, barWidth, barHeight)
    }

    ctx.fillStyle = `rgba(${ink},.08)`
    ctx.fillRect(0, Math.round(mid), width, 1)

    if (active && progress > 0) {
      const x = Math.max(0.75, Math.min(width - 0.75, progress * width))
      ctx.fillStyle = `rgba(${ink},.85)`
      ctx.fillRect(x - 0.75, 2, 1.5, height - 4)
      ctx.beginPath()
      ctx.arc(x, 5, 3, 0, Math.PI * 2)
      ctx.fillStyle = `rgb(${ink})`
      ctx.fill()
      ctx.beginPath()
      ctx.arc(x, 5, 1.2, 0, Math.PI * 2)
      ctx.fillStyle = `rgb(${rgbOf('--app-surface', '255, 255, 255')})`
      ctx.fill()
    }
  }, [peaks, progress, active, size, themeTick])

  useEffect(() => {
    const root = document.documentElement
    const observer = new MutationObserver(() => setThemeTick((tick) => tick + 1))
    observer.observe(root, { attributes: true, attributeFilter: ['class', 'style'] })
    return () => observer.disconnect()
  }, [])

  const ratioFrom = (event: MouseEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    if (rect.width <= 0) return 0
    return Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
  }

  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div
        ref={wrapRef}
        className="relative h-[64px] w-full select-none cursor-crosshair"
        onMouseDown={(event) => {
          if (!onSelectionChange || duration <= 0) return
          dragStartRef.current = ratioFrom(event)
          didDragRef.current = false
        }}
        onMouseMove={(event) => {
          const ratio = ratioFrom(event)
          setHover({ x: ratio * event.currentTarget.clientWidth, ratio })
          if (dragStartRef.current !== null && onSelectionChange && duration > 0) {
            const delta = Math.abs(ratio - dragStartRef.current)
            if (delta * duration >= 0.2) {
              didDragRef.current = true
              const a = Math.min(dragStartRef.current, ratio) * duration
              const b = Math.max(dragStartRef.current, ratio) * duration
              onSelectionChange([Number(a.toFixed(1)), Number(b.toFixed(1))])
            }
          }
        }}
        onMouseUp={(event) => {
          if (dragStartRef.current !== null) {
            const wasDrag = didDragRef.current
            dragStartRef.current = null
            didDragRef.current = false
            if (wasDrag) return
          }
          onSeek(ratioFrom(event))
        }}
        onMouseLeave={() => {
          setHover(null)
          dragStartRef.current = null
          didDragRef.current = false
        }}
      >
        <canvas ref={canvasRef} className="block h-full w-full" />
        {selection && duration > 0 && (
          <div
            className="pointer-events-none absolute inset-y-0 border-x-2 border-info bg-info/15"
            style={{
              left: `${Math.max(0, Math.min(100, (selection[0] / duration) * 100))}%`,
              width: `${Math.max(0, Math.min(100, ((selection[1] - selection[0]) / duration) * 100))}%`,
            }}
          />
        )}
        {hover && (
          <>
            <span
              className="pointer-events-none absolute inset-y-0 w-px bg-ink/20"
              style={{ left: hover.x }}
            />
            <span
              className="num pointer-events-none absolute top-0 rounded bg-ink px-1 py-0.5 text-[9.5px] leading-none text-app-surface"
              style={{ left: Math.min(Math.max(hover.x, 18), size.width - 18), transform: 'translateX(-50%)' }}
            >
              {fmtTime(hover.ratio * duration)}
            </span>
          </>
        )}
      </div>
      <div className="num flex justify-between pt-1 text-[9.5px] text-ink-faint">
        {[0, 0.2, 0.4, 0.6, 0.8, 1].map((fraction) => (
          <span key={fraction} className="relative">
            <span className="absolute -top-1 left-0 h-1 w-px bg-line-strong" />
            {fmtTime(fraction * duration)}
          </span>
        ))}
      </div>
    </div>
  )
}
