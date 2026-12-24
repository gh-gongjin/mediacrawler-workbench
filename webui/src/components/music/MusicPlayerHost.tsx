import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type {
  KeyboardEvent as ReactKeyboardEvent,
  PointerEvent as ReactPointerEvent,
  ReactNode,
} from 'react'
import { useTranslation } from 'react-i18next'
import {
  Download,
  FileText,
  Loader2,
  Maximize2,
  Minus,
  Music2,
  Pause,
  Play,
  Repeat,
  Repeat1,
  RotateCcw,
  RotateCw,
  Shuffle,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import { musicApi, obsApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import { useMusicPlayerStore } from '@/store/musicPlayerStore'
import { LyricLineContent, lyricsFromDocument, useLyrics } from './lyrics'

const PLAYER_KEY = 'mw.musicPlayer.position'
const BUBBLE_KEY = 'mw.musicPlayer.bubble'
const SKIP_SECONDS = 15
const EDGE = 8
const BUBBLE_SIZE = 54

interface Point {
  left: number
  bottom: number
}

function clampPoint(left: number, bottom: number, width: number, height: number): Point {
  const maxLeft = Math.max(EDGE, window.innerWidth - width - EDGE)
  const maxBottom = Math.max(EDGE, window.innerHeight - height - EDGE)
  return {
    left: Math.min(Math.max(EDGE, left), maxLeft),
    bottom: Math.min(Math.max(EDGE, bottom), maxBottom),
  }
}

function readPoint(key: string): Point | null {
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<Point>
    if (typeof parsed.left !== 'number' || typeof parsed.bottom !== 'number') return null
    return { left: parsed.left, bottom: parsed.bottom }
  } catch {
    return null
  }
}

function savePoint(key: string, point: Point) {
  try {
    window.localStorage.setItem(key, JSON.stringify(point))
  } catch {
    // 隐私模式下 localStorage 不可用，位置仅在本次会话生效
  }
}

function clock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0:00'
  const total = Math.floor(seconds)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

function Cover({ src, className }: { src: string; className?: string }) {
  const [broken, setBroken] = useState(false)
  useEffect(() => setBroken(false), [src])
  if (!src || broken) {
    return (
      <span
        className={cn(
          'flex items-center justify-center bg-app-surface-3 text-ink-muted',
          className,
        )}
      >
        <Music2 className="h-1/3 w-1/3" />
      </span>
    )
  }
  return (
    <img
      src={src}
      alt=""
      draggable={false}
      onError={() => setBroken(true)}
      className={cn('shrink-0 object-cover', className)}
    />
  )
}

function SeekBar({
  time,
  duration,
  onSeek,
  ariaLabel,
  className,
}: {
  time: number
  duration: number
  onSeek: (seconds: number) => void
  ariaLabel: string
  className?: string
}) {
  const [drag, setDrag] = useState<number | null>(null)
  const shown = drag ?? time
  const percent = duration > 0 ? Math.min(100, Math.max(0, (shown / duration) * 100)) : 0

  const timeFrom = (event: ReactPointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    if (rect.width <= 0 || duration <= 0) return 0
    const ratio = (event.clientX - rect.left) / rect.width
    return Math.min(duration, Math.max(0, ratio * duration))
  }

  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (duration <= 0) return
    if (event.key === 'ArrowLeft') {
      event.preventDefault()
      onSeek(Math.max(0, time - 5))
    } else if (event.key === 'ArrowRight') {
      event.preventDefault()
      onSeek(Math.min(duration, time + 5))
    }
  }

  return (
    <div
      role="slider"
      tabIndex={0}
      aria-label={ariaLabel}
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(shown)}
      className={cn('group relative flex h-5 cursor-pointer touch-none items-center', className)}
      onPointerDown={(event) => {
        if (duration <= 0) return
        event.currentTarget.setPointerCapture(event.pointerId)
        setDrag(timeFrom(event))
      }}
      onPointerMove={(event) => {
        if (drag === null) return
        setDrag(timeFrom(event))
      }}
      onPointerUp={() => {
        if (drag !== null) onSeek(drag)
        setDrag(null)
      }}
      onPointerCancel={() => setDrag(null)}
      onKeyDown={onKeyDown}
    >
      <div className="h-1 w-full overflow-hidden rounded-full bg-line">
        <div className="h-full rounded-full bg-ink transition-[width] duration-150" style={{ width: `${percent}%` }} />
      </div>
      <span
        className={cn(
          'absolute h-2.5 w-2.5 -translate-x-1/2 rounded-full bg-ink shadow transition-opacity',
          drag !== null ? 'opacity-100' : 'opacity-0 group-hover:opacity-100',
        )}
        style={{ left: `${percent}%` }}
      />
    </div>
  )
}

function IconButton({
  label,
  onClick,
  disabled,
  children,
  className,
}: {
  label: string
  onClick: () => void
  disabled?: boolean
  children: ReactNode
  className?: string
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        'flex h-7 w-7 items-center justify-center rounded-full text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-35',
        className,
      )}
    >
      {children}
    </button>
  )
}

export function MusicPlayerHost() {
  const { t } = useTranslation('music')
  const queue = useMusicPlayerStore((state) => state.queue)
  const index = useMusicPlayerStore((state) => state.index)
  const playing = useMusicPlayerStore((state) => state.playing)
  const playMode = useMusicPlayerStore((state) => state.playMode)
  const volume = useMusicPlayerStore((state) => state.volume)
  const muted = useMusicPlayerStore((state) => state.muted)
  const lyricsOpen = useMusicPlayerStore((state) => state.lyricsOpen)
  const collapsed = useMusicPlayerStore((state) => state.collapsed)
  const currentTime = useMusicPlayerStore((state) => state.currentTime)
  const duration = useMusicPlayerStore((state) => state.duration)
  const clip = useMusicPlayerStore((state) => state.clip)
  const error = useMusicPlayerStore((state) => state.error)
  const toggle = useMusicPlayerStore((state) => state.toggle)
  const next = useMusicPlayerStore((state) => state.next)
  const prev = useMusicPlayerStore((state) => state.prev)
  const seek = useMusicPlayerStore((state) => state.seek)
  const cyclePlayMode = useMusicPlayerStore((state) => state.cyclePlayMode)
  const setVolume = useMusicPlayerStore((state) => state.setVolume)
  const toggleMute = useMusicPlayerStore((state) => state.toggleMute)
  const close = useMusicPlayerStore((state) => state.close)
  const setLyricsOpen = useMusicPlayerStore((state) => state.setLyricsOpen)
  const setCollapsed = useMusicPlayerStore((state) => state.setCollapsed)
  const current = queue[index]

  useEffect(() => {
    if (!current) return
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return
      }
      if (event.code === 'Space') {
        event.preventDefault()
        toggle()
      } else if (event.key === 'ArrowLeft' && event.altKey) {
        event.preventDefault()
        prev()
      } else if (event.key === 'ArrowRight' && event.altKey) {
        event.preventDefault()
        next()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [current, next, prev, toggle])
  const activeLineRef = useRef<HTMLButtonElement | null>(null)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const bubbleRef = useRef<HTMLButtonElement | null>(null)
  const lyricsInnerRef = useRef<HTMLDivElement | null>(null)

  const [position, setPosition] = useState<Point | null>(() => readPoint(PLAYER_KEY))
  const [bubblePosition, setBubblePosition] = useState<Point | null>(() => readPoint(BUBBLE_KEY))
  const [dragging, setDragging] = useState(false)
  const [bubbleDragging, setBubbleDragging] = useState(false)
  const dragRef = useRef<{
    pointerId: number
    startX: number
    startY: number
    left: number
    bottom: number
  } | null>(null)
  const bubbleDragRef = useRef<{
    pointerId: number
    startX: number
    startY: number
    left: number
    bottom: number
    moved: boolean
  } | null>(null)
  const suppressBubbleClick = useRef(false)

  // M2-c1：统一歌词文档（逐字 / 译文 / 罗马音）；旧后端只给 {content} 时自动回落
  const lyricsQuery = useLyrics(
    current?.path ?? '',
    Boolean(current?.hasLyrics) && (lyricsOpen || playing),
  )

  const lines = useMemo(
    () => lyricsFromDocument(lyricsQuery.data),
    [lyricsQuery.data],
  )
  const hasTrans = lines.some((line) => line.trans)
  const hasRoma = lines.some((line) => line.roma)

  const activeIndex = useMemo(() => {
    let active = -1
    for (let i = 0; i < lines.length; i += 1) {
      if (lines[i].t <= currentTime + 0.15) active = i
      else break
    }
    return active
  }, [lines, currentTime])

  useEffect(() => {
    if (!lyricsOpen || activeIndex < 0) return
    activeLineRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [activeIndex, lyricsOpen])

  // 同步当前播放曲目与歌词行到 OBS 浏览器源叠加层
  useEffect(() => {
    const active = activeIndex >= 0 ? lines[activeIndex] : undefined
    const nextLine = activeIndex >= 0 ? lines[activeIndex + 1] : lines[0]
    void obsApi
      .updateLyricsOverlay({
        playing,
        title: current?.title ?? '',
        artist: current?.artist ?? '',
        current_time: currentTime,
        line_text: active?.text ?? '',
        line_trans: active?.trans ?? '',
        line_roma: active?.roma ?? '',
        next_text: nextLine?.text ?? '',
      })
      .catch(() => {})
  }, [playing, current?.id, current?.title, current?.artist, activeIndex, lines])

  // 首次渲染与尺寸变化后把窗口夹回可视区；歌词展开后高度变大也要重新夹
  useLayoutEffect(() => {
    const el = collapsed ? bubbleRef.current : rootRef.current
    if (!el) return
    const width = el.offsetWidth
    const height = el.offsetHeight
    if (!width || !height) return
    const base = collapsed ? bubblePosition : position
    const next = base
      ? clampPoint(base.left, base.bottom, width, height)
      : clampPoint(window.innerWidth - width - 24, 24, width, height)
    if (collapsed) {
      if (!bubblePosition || bubblePosition.left !== next.left || bubblePosition.bottom !== next.bottom) {
        setBubblePosition(next)
      }
      return
    }
    if (!position || position.left !== next.left || position.bottom !== next.bottom) {
      setPosition(next)
    }
  }, [collapsed, lyricsOpen, current?.id, position, bubblePosition])

  useEffect(() => {
    const onResize = () => {
      const player = rootRef.current
      const bubble = bubbleRef.current
      setPosition((prev) => {
        if (!prev) return prev
        const next = clampPoint(
          prev.left,
          prev.bottom,
          player?.offsetWidth ?? 352,
          player?.offsetHeight ?? 0,
        )
        return next.left === prev.left && next.bottom === prev.bottom ? prev : next
      })
      setBubblePosition((prev) => {
        if (!prev) return prev
        const next = clampPoint(
          prev.left,
          prev.bottom,
          bubble?.offsetWidth ?? BUBBLE_SIZE,
          bubble?.offsetHeight ?? BUBBLE_SIZE,
        )
        return next.left === prev.left && next.bottom === prev.bottom ? prev : next
      })
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  useEffect(() => {
    if (position && !dragging) savePoint(PLAYER_KEY, position)
  }, [position, dragging])

  useEffect(() => {
    if (bubblePosition && !bubbleDragging) savePoint(BUBBLE_KEY, bubblePosition)
  }, [bubblePosition, bubbleDragging])

  useEffect(() => {
    if (!collapsed && !lyricsOpen) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (lyricsOpen) {
        setLyricsOpen(false)
        return
      }
      if (!collapsed) setCollapsed(true)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [collapsed, lyricsOpen, setLyricsOpen, setCollapsed])

  useEffect(() => {
    if (!current || !('mediaSession' in navigator)) return
    const session = navigator.mediaSession
    session.metadata = new MediaMetadata({
      title: current.title,
      artist: current.artist,
      album: current.album || undefined,
      artwork: current.cover ? [{ src: current.cover }] : [],
    })
    const handlers: [MediaSessionAction, MediaSessionActionHandler][] = [
      ['play', () => {
        if (!useMusicPlayerStore.getState().playing) useMusicPlayerStore.getState().toggle()
      }],
      ['pause', () => {
        if (useMusicPlayerStore.getState().playing) useMusicPlayerStore.getState().toggle()
      }],
      ['previoustrack', () => useMusicPlayerStore.getState().prev()],
      ['nexttrack', () => useMusicPlayerStore.getState().next()],
      ['seekto', (details) => {
        if (typeof details.seekTime === 'number') useMusicPlayerStore.getState().seek(details.seekTime)
      }],
    ]
    const bind = (action: MediaSessionAction, handler: MediaSessionActionHandler | null) => {
      try {
        session.setActionHandler(action, handler)
      } catch {
        // 平台未实现该动作时忽略
      }
    }
    for (const [action, handler] of handlers) bind(action, handler)
    return () => {
      for (const [action] of handlers) bind(action, null)
    }
  }, [current])

  if (!current) return null

  const total = duration || current.duration || 0
  const percent = total > 0 ? Math.min(100, Math.max(0, (currentTime / total) * 100)) : 0

  // 指针捕获在部分环境（WebView / 无头浏览器）按下即失效，拖动统一用 window 级监听兜底
  const listenDrag = (
    pointerId: number,
    captureTarget: HTMLElement | null,
    onMove: (event: PointerEvent) => void,
    onFinish: () => void,
  ) => {
    const move = (event: PointerEvent) => {
      if (event.pointerId !== pointerId) return
      onMove(event)
    }
    const finish = (event?: PointerEvent) => {
      if (event && event.pointerId !== pointerId) return
      window.removeEventListener('pointermove', move, true)
      window.removeEventListener('pointerup', finish, true)
      window.removeEventListener('pointercancel', finish, true)
      window.removeEventListener('blur', blur)
      try {
        if (captureTarget?.hasPointerCapture(pointerId)) captureTarget.releasePointerCapture(pointerId)
      } catch {
        // 捕获已释放时忽略
      }
      onFinish()
    }
    const blur = () => finish()
    window.addEventListener('pointermove', move, true)
    window.addEventListener('pointerup', finish, true)
    window.addEventListener('pointercancel', finish, true)
    window.addEventListener('blur', blur)
  }

  const startDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    if ((event.target as HTMLElement).closest('button, [role="slider"]')) return
    const el = rootRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      left: position?.left ?? rect.left,
      bottom: position?.bottom ?? window.innerHeight - rect.bottom,
    }
    dragRef.current = drag
    const target = event.currentTarget
    try {
      target.setPointerCapture(event.pointerId)
    } catch {
      // 捕获不可用时靠 window 监听
    }
    setDragging(true)
    listenDrag(
      event.pointerId,
      target,
      (moveEvent) => {
        const node = rootRef.current
        if (!node) return
        setPosition(
          clampPoint(
            drag.left + moveEvent.clientX - drag.startX,
            drag.bottom - (moveEvent.clientY - drag.startY),
            node.offsetWidth,
            node.offsetHeight,
          ),
        )
      },
      () => {
        if (dragRef.current === drag) dragRef.current = null
        setDragging(false)
      },
    )
  }

  const startBubbleDrag = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return
    const el = bubbleRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      left: bubblePosition?.left ?? rect.left,
      bottom: bubblePosition?.bottom ?? window.innerHeight - rect.bottom,
      moved: false,
    }
    bubbleDragRef.current = drag
    const target = event.currentTarget
    try {
      target.setPointerCapture(event.pointerId)
    } catch {
      // 捕获不可用时靠 window 监听
    }
    listenDrag(
      event.pointerId,
      target,
      (moveEvent) => {
        const node = bubbleRef.current
        if (!node) return
        const dx = moveEvent.clientX - drag.startX
        const dy = moveEvent.clientY - drag.startY
        if (!drag.moved && Math.hypot(dx, dy) > 4) {
          drag.moved = true
          suppressBubbleClick.current = true
          setBubbleDragging(true)
        }
        if (!drag.moved) return
        setBubblePosition(
          clampPoint(drag.left + dx, drag.bottom - dy, node.offsetWidth, node.offsetHeight),
        )
      },
      () => {
        if (bubbleDragRef.current !== drag) return
        bubbleDragRef.current = null
        if (drag.moved) {
          window.setTimeout(() => {
            suppressBubbleClick.current = false
          }, 0)
        }
        setBubbleDragging(false)
      },
    )
  }

  const toggleLyrics = () => {
    if (!current.hasLyrics) return
    if (lyricsOpen) {
      setLyricsOpen(false)
      return
    }
    const el = rootRef.current
    if (el && position) {
      // 底部锚定，展开前先量出歌词区高度，贴顶时整体下移，避免越界又被夹回
      const extra = 8 + (lyricsInnerRef.current?.offsetHeight ?? 0)
      const targetHeight = el.offsetHeight + extra
      if (window.innerHeight - position.bottom - targetHeight < EDGE) {
        const next = clampPoint(
          position.left,
          window.innerHeight - targetHeight - EDGE,
          el.offsetWidth,
          targetHeight,
        )
        setPosition(next)
        savePoint(PLAYER_KEY, next)
      }
    }
    setLyricsOpen(true)
  }

  const collapseToBubble = () => {
    if (position) {
      const next = clampPoint(position.left, position.bottom, BUBBLE_SIZE, BUBBLE_SIZE)
      setBubblePosition(next)
      savePoint(BUBBLE_KEY, next)
    }
    setCollapsed(true)
  }

  const restorePlayer = () => {
    if (suppressBubbleClick.current) {
      suppressBubbleClick.current = false
      return
    }
    setCollapsed(false)
  }

  const downloadLyrics = () => {
    if (!current.hasLyrics) return
    const link = document.createElement('a')
    link.href = musicApi.lyricsDownloadUrl(current.path)
    link.rel = 'noopener'
    document.body.appendChild(link)
    link.click()
    link.remove()
  }

  const skipBy = (delta: number) => {
    if (total <= 0) return
    seek(Math.min(total, Math.max(0, currentTime + delta)))
  }

  const playButton = (
    <button
      type="button"
      onClick={toggle}
      aria-label={playing ? t('player.pause') : t('player.play')}
      title={playing ? t('player.pause') : t('player.play')}
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-ink text-app-bg transition-transform hover:scale-105"
    >
      {playing ? <Pause className="h-4 w-4" /> : <Play className="ml-0.5 h-4 w-4" />}
    </button>
  )

  if (collapsed) {
    return (
      <button
        ref={bubbleRef}
        type="button"
        aria-label={t('player.restore')}
        title={t('player.restore')}
        style={{
          left: bubblePosition?.left,
          bottom: bubblePosition?.bottom,
          background: `conic-gradient(rgb(var(--app-ink)) ${percent}%, rgb(var(--app-line)) 0)`,
        }}
        className={cn(
          'group fixed z-[60] flex h-[54px] w-[54px] touch-none select-none items-center justify-center rounded-full p-[3px] shadow-pop animate-in fade-in zoom-in-95 duration-150',
          !bubblePosition && 'bottom-6 right-6',
          bubbleDragging ? 'transition-none' : 'transition-[transform] duration-150 hover:scale-105',
        )}
        onPointerDown={startBubbleDrag}
        onDragStart={(event) => event.preventDefault()}
        onClick={restorePlayer}
      >
        <span className="relative flex h-full w-full items-center justify-center overflow-hidden rounded-full bg-app-surface">
          <Cover src={current.cover} className="h-full w-full rounded-full" />
          <span className="absolute inset-0 flex items-center justify-center rounded-full bg-app-bg/50 opacity-0 transition-opacity group-hover:opacity-100">
            <Maximize2 className="h-4 w-4 text-ink" />
          </span>
        </span>
      </button>
    )
  }

  return (
    <div
      ref={rootRef}
      role="region"
      aria-label={t('player.title')}
      style={position ? { left: position.left, bottom: position.bottom } : undefined}
      className={cn(
        'fixed z-[60] w-[352px] max-w-[calc(100vw-16px)] select-none rounded-[14px] border border-line bg-app-surface/95 p-3 shadow-[0_18px_50px_-18px_rgb(20_20_18_/_0.45)] backdrop-blur-xl animate-in fade-in slide-in-from-bottom-2 duration-150',
        !position && 'bottom-6 right-6',
        dragging ? 'transition-none' : 'transition-[bottom] duration-200 ease-out',
      )}
    >
      <div
        className="cursor-grab touch-none active:cursor-grabbing"
        title={t('player.drag')}
        onPointerDown={startDrag}
        onDragStart={(event) => event.preventDefault()}
      >
        <div className="flex justify-center pb-1.5">
          <span className="h-1 w-8 rounded-full bg-line-strong/70" />
        </div>

        <div className="flex items-center gap-3">
          <Cover src={current.cover} className="h-[58px] w-[58px] rounded-[10px] border border-line" />
          <div className="min-w-0 flex-1">
            <p className="flex min-w-0 items-center gap-1.5 text-[13.5px] font-semibold text-ink">
              <span className="truncate">{current.title}</span>
              {clip !== 0 && (
                <span className="shrink-0 rounded border border-warn/25 bg-warn-soft px-1 py-px text-[9.5px] font-medium text-warn">
                  {clip > 0
                    ? t('player.previewClip', { seconds: clip })
                    : t('player.previewClipUnknown')}
                </span>
              )}
            </p>
            <p className={cn('truncate text-[11.5px]', error ? 'text-bad' : 'text-ink-muted')}>
              {error ? t('player.playFailed') : current.artist}
            </p>
            {current.album && !error && (
              <p className="truncate text-[10.5px] text-ink-faint">{current.album}</p>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-0.5">
            <IconButton label={t('player.collapseToBubble')} onClick={collapseToBubble}>
              <Minus className="h-4 w-4" />
            </IconButton>
            <IconButton label={t('player.close')} onClick={close}>
              <X className="h-4 w-4" />
            </IconButton>
          </div>
        </div>
      </div>

      <div
        className={cn(
          'grid transition-[grid-template-rows,opacity,margin] duration-200 ease-out',
          lyricsOpen ? 'mt-2 grid-rows-[1fr] opacity-100' : 'mt-0 grid-rows-[0fr] opacity-0',
        )}
        aria-hidden={!lyricsOpen}
      >
        <div className="min-h-0 overflow-hidden">
          <div
            ref={lyricsInnerRef}
            className="flex h-[228px] flex-col overflow-hidden rounded-[10px] border border-line bg-app-surface-2/50"
          >
            <div className="flex flex-none items-center justify-between gap-2 px-2.5 pb-1 pt-2">
              <span
                className="truncate text-[10.5px] text-ink-faint"
                title={t('player.lyricsHint')}
                data-lyric-mode={
                  lines.length === 0
                    ? 'none'
                    : lyricsQuery.data?.has_word_timing
                      ? 'word'
                      : 'line'
                }
                data-lyric-extras={[hasTrans ? 'trans' : '', hasRoma ? 'roma' : ''].filter(Boolean).join(',')}
              >
                {lyricsQuery.data?.has_word_timing ? `${t('player.wordLyrics')} · ` : ''}
                {hasTrans ? `${t('player.translated')} · ` : ''}
                {hasRoma ? `${t('player.romanized')} · ` : ''}
                {t('player.lyricsHint')}
              </span>
              <button
                type="button"
                onClick={downloadLyrics}
                tabIndex={lyricsOpen ? 0 : -1}
                disabled={!current.hasLyrics}
                className="flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-[10.5px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-35"
              >
                <Download className="h-3 w-3" />
                {t('player.downloadLyrics')}
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-1 pb-2">
              {!current.hasLyrics ? (
                <p className="py-16 text-center text-[12px] text-ink-muted">{t('player.noLyrics')}</p>
              ) : lyricsQuery.isLoading ? (
                <p className="flex items-center justify-center gap-2 py-16 text-[12px] text-ink-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  {t('player.lyricsLoading')}
                </p>
              ) : lyricsQuery.isError ? (
                <p className="py-16 text-center text-[12px] text-bad">{t('player.lyricsFailed')}</p>
              ) : lines.length === 0 ? (
                <p className="py-16 text-center text-[12px] text-ink-muted">{t('player.noLyrics')}</p>
              ) : (
                <div className="flex flex-col gap-0.5">
                  {lines.map((line, lineIndex) => (
                    <button
                      key={`${line.t}-${lineIndex}`}
                      type="button"
                      ref={lineIndex === activeIndex ? activeLineRef : undefined}
                      tabIndex={lyricsOpen ? 0 : -1}
                      onClick={() => seek(line.t)}
                      className={cn(
                        'w-full rounded-md px-3 py-1.5 text-left text-[13.5px] leading-relaxed transition-colors',
                        lineIndex === activeIndex
                          ? 'bg-app-surface-3 font-semibold text-ink'
                          : 'text-ink-muted/70 hover:bg-app-surface-3/60 hover:text-ink',
                      )}
                    >
                      <LyricLineContent line={line} currentTime={currentTime} />
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>

      <div className="mt-2 flex items-center gap-2">
        <span className="num w-9 shrink-0 text-right text-[10px] text-ink-faint">
          {clock(currentTime)}
        </span>
        <SeekBar
          time={currentTime}
          duration={total}
          onSeek={seek}
          ariaLabel={t('player.seek')}
          className="min-w-0 flex-1"
        />
        <span className="num w-9 shrink-0 text-[10px] text-ink-faint">{clock(total)}</span>
      </div>

      <div className="mt-1 flex items-center justify-between gap-1">
        <div className="flex items-center gap-0.5">
          <IconButton
            label={
              playMode === 'single'
                ? '单曲循环'
                : playMode === 'shuffle'
                  ? '随机播放'
                  : '列表循环'
            }
            onClick={cyclePlayMode}
          >
            {playMode === 'single' ? (
              <Repeat1 className="h-3.5 w-3.5 text-ink" />
            ) : playMode === 'shuffle' ? (
              <Shuffle className="h-3.5 w-3.5 text-ink" />
            ) : (
              <Repeat className="h-3.5 w-3.5" />
            )}
          </IconButton>
          <IconButton label={t('player.prev')} onClick={prev}>
            <SkipBack className="h-3.5 w-3.5" />
          </IconButton>
          <IconButton label={t('player.rewind')} onClick={() => skipBy(-SKIP_SECONDS)}>
            <RotateCcw className="h-3.5 w-3.5" />
          </IconButton>
          {playButton}
          <IconButton label={t('player.forward')} onClick={() => skipBy(SKIP_SECONDS)}>
            <RotateCw className="h-3.5 w-3.5" />
          </IconButton>
          <IconButton label={t('player.next')} onClick={next}>
            <SkipForward className="h-3.5 w-3.5" />
          </IconButton>
        </div>
        <div className="flex items-center gap-1">
          <div className="flex items-center gap-1 pr-0.5">
            <IconButton label={muted ? '取消静音' : '静音'} onClick={toggleMute}>
              {muted || volume === 0 ? (
                <VolumeX className="h-3.5 w-3.5" />
              ) : (
                <Volume2 className="h-3.5 w-3.5" />
              )}
            </IconButton>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={muted ? 0 : volume}
              aria-label="音量"
              onChange={(e) => setVolume(Number(e.target.value))}
              className="h-1 w-12 cursor-pointer accent-ink"
            />
          </div>
          <button
            type="button"
            onClick={toggleLyrics}
            aria-label={t('player.lyrics')}
            aria-pressed={lyricsOpen}
            title={current.hasLyrics ? t('player.lyrics') : t('player.noLyrics')}
            disabled={!current.hasLyrics}
            className={cn(
              'flex items-center gap-1 rounded-full px-2 py-1 text-[11px] transition-colors disabled:cursor-not-allowed disabled:opacity-40',
              lyricsOpen
                ? 'bg-app-surface-3 text-ink'
                : 'text-ink-muted hover:bg-app-surface-3 hover:text-ink',
            )}
          >
            <FileText className="h-3.5 w-3.5" />
            {t('player.lyrics')}
          </button>
        </div>
      </div>
    </div>
  )
}
