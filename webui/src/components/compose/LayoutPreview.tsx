import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Pause, Play, RotateCcw } from 'lucide-react'
import { cn } from '@/lib/utils'
import { videoComposeApi } from '@/lib/api'
import type {
  ComposeClip,
  VideoComposeAudioMix,
  VideoComposeCellOrder,
  VideoComposeFit,
  VideoComposeGroupAlign,
  VideoComposeWatermark,
} from '@/types/videoCompose'
import type { LayoutSpec } from './layout'
import {
  formatDuration,
  resolveClipRange,
  resolveMediaUrl,
  type TrimDraft,
} from './utils'
import { WatermarkStamp, containFrame } from './WatermarkStamp'

interface LayoutPreviewProps {
  groups: ComposeClip[][]
  trims: Record<string, TrimDraft>
  spec: LayoutSpec
  groupAlign: VideoComposeGroupAlign
  cellOrder: VideoComposeCellOrder
  audioMix: VideoComposeAudioMix
  fit: VideoComposeFit
  /** 已填好内容的水印；画布按成片同一套规则实时叠一层 */
  watermark?: VideoComposeWatermark | null
  /** 水印图片的宽高比（宽/高），用来按最大边等比缩放 */
  watermarkAspect?: number
  activeGroup: number
  onGroupChange: (index: number) => void
  onPreview: (clip: ComposeClip) => void
  disabled: boolean
}

function clipSource(clip: ComposeClip) {
  return resolveMediaUrl(
    clip.item.preview_url,
    videoComposeApi.clipFileUrl(clip.item.kind, clip.item.id),
  )
}

function clipPoster(clip: ComposeClip) {
  return resolveMediaUrl(
    clip.item.thumb_url,
    videoComposeApi.clipThumbUrl(clip.item.kind, clip.item.id),
  )
}

/**
 * 画布实时预览：多路 video 按成片规则同步播放。
 * 每格按 fit 铺满裁切或完整显示（等比缩放补黑边）；同时播放时组时长 = 组内最长片段，
 * pad 模式短片段播完定格最后一帧（后端 tpad clone），loop 模式在裁切区间内循环；
 * 依次播放时按格子顺序一段接一段，没轮到的格子停在首帧、播完定格末帧；
 * 空位保持黑格；一组播完自动切下一组；声音按 audioMix 决定哪几格出声。
 */
export function LayoutPreview({
  groups,
  trims,
  spec,
  groupAlign,
  cellOrder,
  audioMix,
  fit,
  watermark,
  watermarkAspect,
  activeGroup,
  onGroupChange,
  onPreview,
  disabled,
}: LayoutPreviewProps) {
  const { t } = useTranslation('compose')
  const [playing, setPlaying] = useState(false)
  // 画布实际像素尺寸：水印要贴着视频画面，不能按整个黑底容器铺
  const frameRef = useRef<HTMLDivElement>(null)
  const [frameBox, setFrameBox] = useState({ w: 0, h: 0 })
  // 视频真实宽高比（以 video 元数据为准，探测字段可能滞后）
  const [nativeAspect, setNativeAspect] = useState(0)

  useEffect(() => {
    const el = frameRef.current
    if (!el) return
    const update = () => setFrameBox({ w: el.clientWidth, h: el.clientHeight })
    update()
    const observer = new ResizeObserver(update)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const currentGroup = groups[activeGroup] ?? []
  const trimKey = currentGroup
    .map((clip) => {
      const range = resolveClipRange(clip, trims[clip.uid])
      return `${clip.uid}:${range.start}:${range.end}:${range.used}`
    })
    .join('|')

  const cells = useMemo(
    () =>
      currentGroup.map((clip) => {
        const range = resolveClipRange(clip, trims[clip.uid])
        const start = range.start ?? 0
        const end = range.end ?? 0
        return {
          clip,
          start,
          end,
          valid: range.valid,
          used: range.valid ? Math.max(0, end - start) : 0,
        }
      }),
    // trimKey 已经覆盖裁剪区间，避免草稿对象每次渲染换引用触发重算
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [trimKey, currentGroup],
  )
  const duration =
    cellOrder === 'sequence'
      ? cells.reduce((sum, cell) => sum + cell.used, 0)
      : cells.reduce((longest, cell) => Math.max(longest, cell.used), 0)
  // 换组/换片段后重新等新视频的元数据，避免拿上一条的宽高比定位水印
  const singleUid = spec.cap === 1 ? cells[0]?.clip.uid ?? '' : ''
  useEffect(() => {
    setNativeAspect(0)
  }, [singleUid])
  // 依次播放时每格的出场时间：第 1 格从 0 开始，后面各格依次累加前几段的时长
  const offsets = useMemo(() => {
    if (cellOrder !== 'sequence') return cells.map(() => 0)
    let cursor = 0
    return cells.map((cell) => {
      const begin = cursor
      cursor += cell.used
      return begin
    })
  }, [cellOrder, cells])

  const videoEls = useRef(new Map<string, HTMLVideoElement>())
  /** 模糊背景层：同一素材的第二路视频，铺满格子并被 CSS 模糊，不参与裁切时间轴 */
  const blurEls = useRef(new Map<string, HTMLVideoElement>())
  const fillRef = useRef<HTMLDivElement | null>(null)
  const timeRef = useRef<HTMLSpanElement | null>(null)
  const barRef = useRef<HTMLDivElement | null>(null)

  const playingRef = useRef(false)
  const elapsedRef = useRef(0)
  const startedAtRef = useRef(0)
  const rafRef = useRef(0)
  const autoAdvanceRef = useRef(false)

  const latest = useRef({ cells, offsets, duration, groupAlign, cellOrder, audioMix, activeGroup, groups })
  latest.current = { cells, offsets, duration, groupAlign, cellOrder, audioMix, activeGroup, groups }
  const changeRef = useRef(onGroupChange)
  changeRef.current = onGroupChange

  function isCellMuted(index: number) {
    const mix = latest.current.audioMix
    if (mix === 'mute') return true
    // 依次播放时轮到哪格出哪格的声音；没轮到 / 已播完的格子由 syncCell 静音
    if (latest.current.cellOrder === 'sequence') return false
    return mix === 'first' && index > 0
  }

  function paint(elapsed: number, total: number) {
    const ratio = total > 0 ? Math.min(1, Math.max(0, elapsed / total)) : 0
    if (fillRef.current) fillRef.current.style.width = `${(ratio * 100).toFixed(2)}%`
    if (timeRef.current) {
      timeRef.current.textContent = `${formatDuration(elapsed)} / ${formatDuration(total)}`
    }
  }

  function pauseVideos() {
    videoEls.current.forEach((video) => video.pause())
    blurEls.current.forEach((video) => video.pause())
  }

  /** 背景层跟随主视频的播放状态与进度；模糊后差半秒看不出来，只在偏差大时校正 */
  function syncBlurBg() {
    blurEls.current.forEach((video, uid) => {
      const main = videoEls.current.get(uid)
      if (!main) return
      if (main.paused && !video.paused) video.pause()
      else if (!main.paused && video.paused) void video.play().catch(() => {})
      if (Math.abs(video.currentTime - main.currentTime) > 0.5) {
        video.currentTime = main.currentTime
      }
    })
  }

  /** 定格在裁切区间最后一帧（不补黑），与后端 tpad stop_mode=clone 一致 */
  function holdLastFrame(video: HTMLVideoElement, cell: (typeof cells)[number]) {
    const hold = Math.max(0, cell.end - 0.04)
    if (Math.abs(video.currentTime - hold) > 0.15) video.currentTime = hold
    if (!video.paused) video.pause()
    video.muted = true
  }

  type Cell = (typeof cells)[number]

  /** 某一刻每格该处于什么状态：还没轮到 / 正在播（本地时间）/ 已播完 */
  function cellPlayhead(elapsed: number, index: number, cell: Cell) {
    const sequential = latest.current.cellOrder === 'sequence'
    const want = elapsed - (sequential ? (latest.current.offsets[index] ?? 0) : 0)
    if (sequential && want < 0) return { phase: 'waiting' as const, local: 0 }
    const looping = !sequential && latest.current.groupAlign === 'loop'
    if (cell.valid && cell.used > 0 && (want < cell.used || looping)) {
      return { phase: 'playing' as const, local: looping ? want % cell.used : want }
    }
    return { phase: 'done' as const, local: cell.used }
  }

  /** 按指定时刻摆放某一格（含暂停 / 拖动定位）：没轮到的停首帧，播完的定格末帧 */
  function placeCell(elapsed: number, index: number, cell: Cell) {
    const video = videoEls.current.get(cell.clip.uid)
    if (!video) return
    const { phase, local } = cellPlayhead(elapsed, index, cell)
    if (phase === 'waiting') {
      // 还没轮到：停在首帧，与后端 tpad start_mode=clone 一致
      if (Math.abs(video.currentTime - cell.start) > 0.15) video.currentTime = cell.start
      if (!video.paused) video.pause()
      video.muted = true
      return
    }
    if (phase === 'done') {
      if (cell.valid && cell.used > 0) holdLastFrame(video, cell)
      else {
        if (!video.paused) video.pause()
        video.muted = true
      }
      return
    }
    video.currentTime = cell.start + local
    video.muted = isCellMuted(index)
    if (playingRef.current) void video.play().catch(() => {})
  }

  function syncCell(cell: Cell, index: number, elapsed: number) {
    const video = videoEls.current.get(cell.clip.uid)
    if (!video) return
    const { phase, local } = cellPlayhead(elapsed, index, cell)
    if (phase !== 'playing') {
      placeCell(elapsed, index, cell)
      return
    }
    video.muted = isCellMuted(index)
    if (!playingRef.current) return
    const looping = latest.current.cellOrder !== 'sequence' && latest.current.groupAlign === 'loop'
    if (looping && video.currentTime >= cell.end - 0.05) {
      video.currentTime = cell.start
      return
    }
    if (video.paused) {
      if (video.readyState < 2) return
      video.currentTime = cell.start + local
      void video.play().catch(() => {})
    } else if (Math.abs(video.currentTime - (cell.start + local)) > 0.35) {
      // 长时间播放的轻微漂移靠周期性校正，避免每帧 seek 卡顿
      video.currentTime = cell.start + local
    }
  }

  function stopPlayback() {
    playingRef.current = false
    setPlaying(false)
    cancelAnimationFrame(rafRef.current)
    pauseVideos()
  }

  function tick() {
    if (!playingRef.current) return
    const { duration: total, cells: currentCells, activeGroup: index, groups: all } = latest.current
    let elapsed = (performance.now() - startedAtRef.current) / 1000
    if (total > 0 && elapsed >= total) {
      elapsed = total
      elapsedRef.current = elapsed
      currentCells.forEach((cell, cellIndex) => syncCell(cell, cellIndex, elapsed))
      paint(elapsed, total)
      if (index < all.length - 1) {
        autoAdvanceRef.current = true
        elapsedRef.current = 0
        startedAtRef.current = performance.now()
        changeRef.current(index + 1)
      } else {
        stopPlayback()
        paint(elapsed, total)
      }
      return
    }
    elapsedRef.current = elapsed
    currentCells.forEach((cell, cellIndex) => syncCell(cell, cellIndex, elapsed))
    syncBlurBg()
    paint(elapsed, total)
    rafRef.current = requestAnimationFrame(tick)
  }

  function startPlayback(from: number) {
    if (disabled || duration <= 0) return
    const target = from >= duration - 0.02 ? 0 : from
    elapsedRef.current = target
    // tick 用「起点时间」反推已播秒数，从中间续播要把起点往前挪，否则一帧就跳回 0
    startedAtRef.current = performance.now() - target * 1000
    playingRef.current = true
    setPlaying(true)
    cells.forEach((cell, index) => placeCell(target, index, cell))
    paint(target, duration)
    cancelAnimationFrame(rafRef.current)
    rafRef.current = requestAnimationFrame(tick)
  }

  function togglePlayback() {
    if (playingRef.current) {
      const elapsed = Math.min(
        duration,
        (performance.now() - startedAtRef.current) / 1000,
      )
      elapsedRef.current = elapsed
      stopPlayback()
      paint(elapsed, duration)
      cells.forEach((cell, index) => syncCell(cell, index, elapsed))
      return
    }
    // 整条片播完后「重播」从第 1 屏开始，而不是把最后一屏再放一遍
    if (finished && activeGroup > 0) {
      autoAdvanceRef.current = true
      changeRef.current(0)
      return
    }
    startPlayback(elapsedRef.current)
  }

  function seekTo(ratio: number) {
    if (duration <= 0) return
    const target = Math.min(duration, Math.max(0, ratio * duration))
    elapsedRef.current = target
    startedAtRef.current = performance.now() - target * 1000
    cells.forEach((cell, index) => placeCell(target, index, cell))
    paint(target, duration)
  }

  function scrub(event: React.PointerEvent<HTMLDivElement>) {
    const bar = barRef.current
    if (!bar) return
    const rect = bar.getBoundingClientRect()
    seekTo(rect.width > 0 ? (event.clientX - rect.left) / rect.width : 0)
  }

  // 组切换、裁切、版式、补黑/循环模式变化都要重置播放位置；自动切组时继续播
  useEffect(() => {
    const auto = autoAdvanceRef.current
    autoAdvanceRef.current = false
    stopPlayback()
    elapsedRef.current = 0
    startedAtRef.current = performance.now()
    cells.forEach((cell) => {
      const video = videoEls.current.get(cell.clip.uid)
      if (video) video.currentTime = cell.start
      const blur = blurEls.current.get(cell.clip.uid)
      if (blur) blur.currentTime = cell.start
    })
    paint(0, duration)
    if (auto) startPlayback(0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeGroup, groupAlign, cellOrder, trimKey, spec.cols, spec.rows])

  // 声音来源变更立即生效，不打断播放
  useEffect(() => {
    latest.current.cells.forEach((cell, index) => {
      const video = videoEls.current.get(cell.clip.uid)
      if (!video) return
      const { phase } = cellPlayhead(elapsedRef.current, index, cell)
      video.muted = phase !== 'playing' || isCellMuted(index)
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audioMix])

  useEffect(() => {
    if (!disabled) return
    stopPlayback()
    elapsedRef.current = 0
    paint(0, duration)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [disabled])

  // 时间/进度条是命令式写入的，React 重渲染会把手动写的文本还原，提交后补一次重绘
  useEffect(() => {
    paint(elapsedRef.current, duration)
  })

  useEffect(() => {
    return () => {
      cancelAnimationFrame(rafRef.current)
      pauseVideos()
      playingRef.current = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const canPlay = duration > 0 && !disabled
  const finished = duration > 0 && elapsedRef.current >= duration && !playing

  // 水印按成片规则叠：单屏完整显示时贴住视频实际显示区域，多格/铺满时以整个画幅为准
  const gridPad = 3
  const innerW = Math.max(0, frameBox.w - gridPad * 2)
  const innerH = Math.max(0, frameBox.h - gridPad * 2)
  const singleClip = spec.cap === 1 ? cells[0]?.clip : undefined
  const probedAspect =
    singleClip && singleClip.item.width > 0 && singleClip.item.height > 0
      ? singleClip.item.width / singleClip.item.height
      : 0
  const frameAspect = nativeAspect > 0 ? nativeAspect : probedAspect
  const inner = { left: gridPad, top: gridPad, width: innerW, height: innerH }
  const stampFrame =
    fit === 'contain' && frameAspect > 0 ? containFrame(inner, frameAspect) : inner

  return (
    <div className="flex flex-col gap-1.5">
      <div
        ref={frameRef}
        className="relative grid h-[148px] overflow-hidden rounded-[9px] bg-[#141412] p-[3px]"
        style={{
          gap: 3,
          gridTemplateColumns: `repeat(${spec.cols},1fr)`,
          gridTemplateRows: `repeat(${spec.rows},1fr)`,
        }}
      >
        {Array.from({ length: spec.cap }).map((_, cell) => {
          const item = cells[cell]
          if (!item) {
            return (
              <div
                key={cell}
                className="flex items-center justify-center rounded-[4px] border border-dashed border-white/15 px-1 text-center text-[9.5px] leading-3 text-white/40"
              >
                {t('canvas.emptyCell')}
              </div>
            )
          }
          const { clip } = item
          return (
            <div key={clip.uid} className="group relative overflow-hidden rounded-[4px] bg-black">
              {fit === 'blur' && (
                <video
                  ref={(el) => {
                    if (el) {
                      blurEls.current.set(clip.uid, el)
                      if (Math.abs(el.currentTime - item.start) > 0.1) el.currentTime = item.start
                    } else {
                      blurEls.current.delete(clip.uid)
                    }
                  }}
                  src={clipSource(clip)}
                  preload="metadata"
                  playsInline
                  muted
                  className="pointer-events-none absolute inset-0 h-full w-full scale-110 object-cover blur-[16px]"
                />
              )}
              {/* 多格版式后端按格子裁切铺满；单屏版式保留原画幅，不裁 */}
              <video
                ref={(el) => {
                  if (el) videoEls.current.set(clip.uid, el)
                  else videoEls.current.delete(clip.uid)
                }}
                src={clipSource(clip)}
                poster={clipPoster(clip)}
                preload="metadata"
                playsInline
                muted={isCellMuted(cell)}
                className={cn('h-full w-full', fit === 'cover' ? 'object-cover' : 'object-contain')}
                onLoadedMetadata={(event) => {
                  const video = event.currentTarget
                  if (spec.cap === 1 && video.videoWidth > 0) {
                    const next = video.videoWidth / video.videoHeight
                    setNativeAspect((current) =>
                      Math.abs(current - next) > 0.001 ? next : current,
                    )
                  }
                  if (!item.valid || item.used <= 0) return
                  const { phase, local } = cellPlayhead(elapsedRef.current, cell, item)
                  if (phase === 'waiting') {
                    video.currentTime = item.start
                    video.muted = true
                    return
                  }
                  if (phase === 'done') {
                    holdLastFrame(video, item)
                    return
                  }
                  video.currentTime = item.start + local
                  if (!playingRef.current) return
                  video.muted = isCellMuted(cell)
                  void video.play().catch(() => {})
                }}
              />
              <span className="pointer-events-none absolute inset-x-0 bottom-0 flex items-center gap-1 bg-gradient-to-t from-black/75 to-transparent px-1.5 pb-1 pt-3 text-[10px] text-white">
                <em className="flex-none not-italic font-mono text-[9px] text-white/70">
                  {t('canvas.cell', { index: cell + 1 })}
                </em>
                <span className="min-w-0 truncate">{clip.item.title}</span>
              </span>
              <button
                type="button"
                onClick={() => onPreview(clip)}
                title={`${clip.item.title} · ${t('clips.preview')}`}
                className="absolute inset-0 hidden items-center justify-center bg-black/35 text-white group-hover:flex"
              >
                <Play className="h-4 w-4" />
              </button>
            </div>
          )
        })}
        {watermark && watermark.size > 0 && (
          <WatermarkStamp frame={stampFrame} watermark={watermark} aspect={watermarkAspect} />
        )}
      </div>

      <div className="flex items-center gap-2 pt-0.5">
        <button
          type="button"
          disabled={!canPlay}
          onClick={togglePlayback}
          title={
            disabled
              ? t('canvas.previewDisabled')
              : playing
                ? t('canvas.pause')
                : finished
                  ? t('canvas.replay')
                  : t('canvas.play')
          }
          aria-label={
            playing ? t('canvas.pause') : finished ? t('canvas.replay') : t('canvas.play')
          }
          className="flex h-6 w-6 flex-none items-center justify-center rounded-full border border-line text-ink-secondary transition-colors hover:border-line-strong hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
        >
          {playing ? (
            <Pause className="h-3 w-3" />
          ) : finished ? (
            <RotateCcw className="h-3 w-3" />
          ) : (
            <Play className="ml-[1px] h-3 w-3" />
          )}
        </button>
        <div
          ref={barRef}
          role="slider"
          aria-label={t('canvas.seek')}
          aria-valuemin={0}
          aria-valuemax={Math.round(duration * 10) / 10}
          aria-valuenow={Math.round(Math.min(duration, elapsedRef.current) * 10) / 10}
          aria-disabled={!canPlay}
          onPointerDown={(event) => {
            if (!canPlay) return
            event.currentTarget.setPointerCapture(event.pointerId)
            scrub(event)
          }}
          onPointerMove={(event) => {
            if (!canPlay || !event.currentTarget.hasPointerCapture(event.pointerId)) return
            scrub(event)
          }}
          className={cn(
            'group relative h-4 flex-1 touch-none select-none',
            canPlay ? 'cursor-pointer' : 'cursor-not-allowed opacity-40',
          )}
        >
          <span className="absolute inset-x-0 top-1/2 h-1.5 -translate-y-1/2 overflow-hidden rounded-full bg-app-surface-3">
            <i
              ref={fillRef}
              className="absolute inset-y-0 left-0 block rounded-full bg-info"
              style={{ width: '0%' }}
            />
          </span>
        </div>
        <span ref={timeRef} className="flex-none font-mono text-[10.5px] text-ink-muted">
          {`${formatDuration(0)} / ${formatDuration(duration)}`}
        </span>
      </div>
    </div>
  )
}
