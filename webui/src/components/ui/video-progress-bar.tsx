import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { Pause, Play, Volume2, VolumeX } from 'lucide-react'

interface VideoProgressBarProps {
  videoRef?: RefObject<HTMLVideoElement | null>
  selector?: string
  srcKey?: string | number
  variant?: 'panel' | 'dark'
  className?: string
}

const PLAYBACK_RATES = [1, 1.25, 1.5, 2, 0.75] as const

function formatMediaTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00'
  const total = Math.floor(seconds)
  const hrs = Math.floor(total / 3600)
  const mins = Math.floor((total % 3600) / 60)
  const secs = total % 60
  const mm = String(mins).padStart(2, '0')
  const ss = String(secs).padStart(2, '0')
  if (hrs > 0) {
    return `${hrs}:${mm}:${ss}`
  }
  return `${mm}:${ss}`
}

export function VideoProgressBar({
  videoRef,
  selector,
  srcKey,
  variant = 'panel',
  className = '',
}: VideoProgressBarProps) {
  const trackRef = useRef<HTMLDivElement | null>(null)
  const draggingRef = useRef(false)

  const [playing, setPlaying] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const [bufferedEnd, setBufferedEnd] = useState(0)
  const [muted, setMuted] = useState(false)
  const [rate, setRate] = useState<number>(1)

  const resolveVideo = useCallback((): HTMLVideoElement | null => {
    if (videoRef?.current) return videoRef.current
    if (selector && typeof document !== 'undefined') {
      return document.querySelector<HTMLVideoElement>(selector)
    }
    return null
  }, [videoRef, selector])

  useEffect(() => {
    setPlaying(false)
    setCurrentTime(0)
    setDuration(0)
    setBufferedEnd(0)

    const video = resolveVideo()
    if (!video) return

    const syncFromVideo = () => {
      if (!draggingRef.current) {
        setCurrentTime(video.currentTime || 0)
      }
      if (Number.isFinite(video.duration) && video.duration > 0) {
        setDuration(video.duration)
      }
      setPlaying(!video.paused && !video.ended)
      setMuted(video.muted || video.volume === 0)
      setRate(video.playbackRate || 1)
      try {
        if (video.buffered && video.buffered.length > 0) {
          setBufferedEnd(video.buffered.end(video.buffered.length - 1))
        }
      } catch {
        // ignore buffered range error
      }
    }

    syncFromVideo()
    video.addEventListener('timeupdate', syncFromVideo)
    video.addEventListener('loadedmetadata', syncFromVideo)
    video.addEventListener('durationchange', syncFromVideo)
    video.addEventListener('progress', syncFromVideo)
    video.addEventListener('play', syncFromVideo)
    video.addEventListener('pause', syncFromVideo)
    video.addEventListener('ended', syncFromVideo)
    video.addEventListener('volumechange', syncFromVideo)
    video.addEventListener('ratechange', syncFromVideo)

    return () => {
      video.removeEventListener('timeupdate', syncFromVideo)
      video.removeEventListener('loadedmetadata', syncFromVideo)
      video.removeEventListener('durationchange', syncFromVideo)
      video.removeEventListener('progress', syncFromVideo)
      video.removeEventListener('play', syncFromVideo)
      video.removeEventListener('pause', syncFromVideo)
      video.removeEventListener('ended', syncFromVideo)
      video.removeEventListener('volumechange', syncFromVideo)
      video.removeEventListener('ratechange', syncFromVideo)
    }
  }, [resolveVideo, srcKey])

  const seekToClientX = useCallback(
    (clientX: number) => {
      const video = resolveVideo()
      const track = trackRef.current
      if (!video || !track) return
      const effDuration =
        Number.isFinite(video.duration) && video.duration > 0 ? video.duration : duration
      if (!effDuration || effDuration <= 0) return
      const rect = track.getBoundingClientRect()
      if (rect.width <= 0) return
      const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width))
      const targetTime = ratio * effDuration
      setCurrentTime(targetTime)
      video.currentTime = targetTime
    },
    [resolveVideo, duration],
  )

  const handleTogglePlay = () => {
    const video = resolveVideo()
    if (!video) return
    if (video.paused || video.ended) {
      void video.play().catch(() => {})
    } else {
      video.pause()
    }
  }

  const handleToggleMute = () => {
    const video = resolveVideo()
    if (!video) return
    video.muted = !video.muted
    setMuted(video.muted)
  }

  const handleCycleRate = () => {
    const video = resolveVideo()
    if (!video) return
    const idx = PLAYBACK_RATES.indexOf(rate as (typeof PLAYBACK_RATES)[number])
    const nextRate = PLAYBACK_RATES[(idx + 1) % PLAYBACK_RATES.length]
    video.playbackRate = nextRate
    setRate(nextRate)
  }

  const progressPct = duration > 0 ? Math.min(100, Math.max(0, (currentTime / duration) * 100)) : 0
  const bufferedPct = duration > 0 ? Math.min(100, Math.max(0, (bufferedEnd / duration) * 100)) : 0

  const isDark = variant === 'dark'

  return (
    <div
      className={`flex items-center gap-2.5 rounded-lg border px-3 py-2 select-none ${
        isDark
          ? 'border-white/15 bg-black/85 text-white'
          : 'border-line bg-app-surface-2 text-ink'
      } ${className}`}
    >
      <button
        type="button"
        onClick={handleTogglePlay}
        title={playing ? '暂停' : '播放'}
        className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md transition ${
          isDark
            ? 'bg-white/15 text-white hover:bg-sky-500'
            : 'bg-app-surface text-ink hover:bg-sky-500 hover:text-white'
        }`}
      >
        {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5 translate-x-[0.5px]" />}
      </button>

      <span
        className={`num shrink-0 font-mono text-[11px] font-medium ${
          isDark ? 'text-white/90' : 'text-ink-secondary'
        }`}
      >
        {formatMediaTime(currentTime)}
      </span>

      <div
        ref={trackRef}
        role="slider"
        aria-label="播放进度"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration || 0)}
        aria-valuenow={Math.round(currentTime)}
        tabIndex={0}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId)
          draggingRef.current = true
          seekToClientX(event.clientX)
        }}
        onPointerMove={(event) => {
          if (!draggingRef.current) return
          seekToClientX(event.clientX)
        }}
        onPointerUp={(event) => {
          if (!draggingRef.current) return
          draggingRef.current = false
          seekToClientX(event.clientX)
          try {
            event.currentTarget.releasePointerCapture(event.pointerId)
          } catch {
            // ignore
          }
        }}
        onKeyDown={(event) => {
          const video = resolveVideo()
          if (!video || !duration) return
          if (event.key === 'ArrowRight') {
            event.preventDefault()
            video.currentTime = Math.min(duration, video.currentTime + 5)
          } else if (event.key === 'ArrowLeft') {
            event.preventDefault()
            video.currentTime = Math.max(0, video.currentTime - 5)
          }
        }}
        className="group/scrub relative flex h-6 flex-1 cursor-pointer items-center"
      >
        <div
          className={`relative h-1.5 w-full overflow-hidden rounded-full transition-all group-hover/scrub:h-2 ${
            isDark ? 'bg-white/20' : 'bg-black/15 dark:bg-white/20'
          }`}
        >
          <div
            className={`absolute inset-y-0 left-0 rounded-full ${
              isDark ? 'bg-white/30' : 'bg-sky-500/25'
            }`}
            style={{ width: `${bufferedPct}%` }}
          />
          <div
            className="absolute inset-y-0 left-0 rounded-full bg-sky-500"
            style={{ width: `${progressPct}%` }}
          />
        </div>

        <div
          className="pointer-events-none absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-sky-500 shadow transition-transform group-hover/scrub:scale-125"
          style={{ left: `${progressPct}%` }}
        />
      </div>

      <span
        className={`num shrink-0 font-mono text-[11px] ${
          isDark ? 'text-white/70' : 'text-ink-muted'
        }`}
      >
        {formatMediaTime(duration)}
      </span>

      <button
        type="button"
        onClick={handleCycleRate}
        title="切换播放倍速"
        className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10.5px] font-semibold transition ${
          isDark
            ? 'bg-white/10 text-white/85 hover:bg-white/20'
            : 'bg-app-surface text-ink-secondary hover:bg-sky-500/15 hover:text-sky-500'
        }`}
      >
        {rate}x
      </button>

      <button
        type="button"
        onClick={handleToggleMute}
        title={muted ? '取消静音' : '静音'}
        className={`flex h-6 w-6 shrink-0 items-center justify-center rounded transition ${
          isDark
            ? 'text-white/80 hover:bg-white/15 hover:text-white'
            : 'text-ink-secondary hover:bg-app-surface hover:text-ink'
        }`}
      >
        {muted ? <VolumeX className="h-3.5 w-3.5 text-rose-400" /> : <Volume2 className="h-3.5 w-3.5" />}
      </button>
    </div>
  )
}
