import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  GripVertical,
  ImagePlus,
  Loader2,
  Play,
  RotateCw,
  Trash2,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import type {
  ComposeClip,
  VideoComposeAudioMix,
  VideoComposeCellOrder,
  VideoComposeFit,
  VideoComposeGroupAlign,
  VideoComposePresetLayout,
  VideoComposeTask,
  VideoComposeWatermark,
} from '@/types/videoCompose'
import {
  formatDuration,
  resolveClipRange,
  resolveMediaUrl,
  retryThumbOnce,
  type TrimDraft,
} from './utils'
import { videoComposeApi } from '@/lib/api'
import { LAYOUT_PRESETS, LAYOUT_SPECS, screenDuration, type ComposeScreen } from './layout'
import { LayoutPreview } from './LayoutPreview'

interface ClipTimelineProps {
  clips: ComposeClip[]
  trims: Record<string, TrimDraft>
  /** 每一屏放哪几段、用哪种格子版式 */
  screens: ComposeScreen<ComposeClip>[]
  preset: VideoComposePresetLayout | null
  groupAlign: VideoComposeGroupAlign
  cellOrder: VideoComposeCellOrder
  audioMix: VideoComposeAudioMix
  fit: VideoComposeFit
  /** 已填好内容的水印，画布预览实时叠加 */
  watermark: VideoComposeWatermark | null
  watermarkAspect?: number
  onApplyPreset: (layout: VideoComposePresetLayout) => void
  onScreenLayoutChange: (firstUid: string, layout: VideoComposePresetLayout) => void
  onTrimChange: (uid: string, field: 'start' | 'end', value: string) => void
  onClipAdjust: (
    uid: string,
    patch: { speed?: number; volume?: number; rotate?: 0 | 90 | 180 | 270; ken_burns?: boolean; duration?: number },
  ) => void
  onAddImageClip?: () => void
  onReset: (uid: string) => void
  onMove: (uid: string, delta: number) => void
  onRemove: (uid: string) => void
  onReorder: (fromUid: string, targetUid: string, after: boolean) => void
  onPreview: (clip: ComposeClip) => void
  onClear: () => void
  task: VideoComposeTask | null
  canceling: boolean
  onCancel: () => void
}

function rowValues(clip: ComposeClip, draft?: TrimDraft) {
  return resolveClipRange(clip, draft)
}

function clipThumb(clip: ComposeClip) {
  return resolveMediaUrl(
    clip.item.thumb_url,
    videoComposeApi.clipThumbUrl(clip.item.kind, clip.item.id),
  )
}

export function ClipTimeline({
  clips,
  trims,
  screens,
  preset,
  groupAlign,
  cellOrder,
  audioMix,
  fit,
  watermark,
  watermarkAspect,
  onApplyPreset,
  onScreenLayoutChange,
  onTrimChange,
  onClipAdjust,
  onAddImageClip,
  onReset,
  onMove,
  onRemove,
  onReorder,
  onPreview,
  onClear,
  task,
  canceling,
  onCancel,
}: ClipTimelineProps) {
  const { t } = useTranslation('compose')
  const [dragUid, setDragUid] = useState('')
  const [overUid, setOverUid] = useState('')
  const [overAfter, setOverAfter] = useState(false)
  const [activeGroup, setActiveGroup] = useState(0)
  const [nowMs, setNowMs] = useState(() => Date.now())

  useEffect(() => {
    if (!task) return
    setNowMs(Date.now())
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [task?.id])

  const groups = useMemo(() => screens.map((screen) => screen.items), [screens])
  const groupLayouts = useMemo(() => screens.map((screen) => screen.layout), [screens])
  const groupCaps = useMemo(
    () => groupLayouts.map((layout) => LAYOUT_SPECS[layout].cap),
    [groupLayouts],
  )

  useEffect(() => {
    setActiveGroup((current) => Math.min(current, Math.max(0, groups.length - 1)))
  }, [groups.length])

  const usedOf = (clip: ComposeClip) => rowValues(clip, trims[clip.uid]).used
  // 同时播每屏取最长一段；依次播是各格相加
  const durations = groups.map((group) =>
    screenDuration(group.map((clip) => usedOf(clip)), cellOrder),
  )
  // 成品时长：多格版式每组取最长的一段，组时长相加
  const total = durations.reduce((sum, value) => sum + value, 0)
  const groupIndex = Math.min(activeGroup, Math.max(0, groups.length - 1))
  const currentGroup = groups[groupIndex] ?? []
  const currentCap = groupCaps[groupIndex] ?? 1
  const running = Boolean(task)

  const stageText = (() => {
    if (!task) return ''
    if (task.stage === 'preparing') {
      const index = Math.max(1, task.stage_index)
      const count = Math.max(1, task.stage_total)
      const byScreen = Boolean(task.groups?.length) || task.group_size > 1
      return byScreen
        ? t('task.groupStage', { index, total: count })
        : t('task.preparingStage', { index, total: count })
    }
    if (task.stage === 'probing') return t('task.probing')
    if (task.stage === 'concat') return t('task.concat')
    if (task.stage === 'finalizing') return t('task.finalizing')
    return t('task.preparing')
  })()

  return (
    <section className="flex min-h-0 flex-1 flex-col rounded-xl border border-line bg-app-surface">
      <div className="flex flex-none items-center justify-between gap-2 border-b border-line px-3.5 py-2.5">
        <h2 className="text-[13px] font-semibold text-ink">
          {t('clips.title')}
          <span className="ml-2 font-normal text-ink-faint">
            {t('clips.count', { count: clips.length })}
          </span>
        </h2>
        <div className="flex items-center gap-2.5">
          <span className="font-mono text-[11px] text-ink-muted">
            {t('clips.total', { time: formatDuration(total) })}
          </span>
          {onAddImageClip && (
            <button
              type="button"
              disabled={running}
              onClick={onAddImageClip}
              className="inline-flex items-center gap-1 rounded border border-line bg-app-surface-2 px-2 py-0.5 text-[11px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink disabled:opacity-40"
            >
              <ImagePlus className="h-3 w-3" />
              {t('clips.addImage')}
            </button>
          )}
          <button
            type="button"
            disabled={clips.length === 0}
            onClick={onClear}
            className="text-[11.5px] text-ink-muted transition-colors hover:text-bad disabled:cursor-not-allowed disabled:opacity-40"
          >
            {t('clips.clear')}
          </button>
        </div>
      </div>

      <div className="flex flex-none flex-wrap items-center gap-1 px-3.5 pb-2 pt-2.5">
        <span className="mr-1 text-[11px] text-ink-muted">{t('layout.title')}</span>
        {LAYOUT_PRESETS.map((key) => {
          const option = LAYOUT_SPECS[key]
          const active = preset === key
          return (
            <button
              key={key}
              type="button"
              role="radio"
              aria-checked={active}
              disabled={running}
              title={t(`layout.tip.${key}`)}
              onClick={() => onApplyPreset(key)}
              className={cn(
                'flex items-center gap-1.5 rounded-lg border px-2 py-[3px] text-[11.5px] transition-colors',
                active
                  ? 'border-ink bg-ink font-semibold text-app-surface'
                  : 'border-line text-ink-secondary hover:border-line-strong hover:text-ink',
                running && 'cursor-not-allowed opacity-40',
              )}
            >
              <span
                aria-hidden
                className="grid h-[14px] w-[22px] flex-none gap-[1.5px]"
                style={{
                  gridTemplateColumns: `repeat(${option.cols},1fr)`,
                  gridTemplateRows: `repeat(${option.rows},1fr)`,
                }}
              >
                {Array.from({ length: option.cap }).map((_, cell) => (
                  <i key={cell} className="rounded-[1.5px] bg-current opacity-50" />
                ))}
              </span>
              {t(`layout.${key}`)}
            </button>
          )
        })}
      </div>
      <p className="flex-none px-3.5 pb-2 text-[10.5px] leading-4 text-ink-faint">
        {t('layout.hint')}
      </p>

      {clips.length === 0 ? (
        <div className="mx-3.5 mb-2 flex h-[86px] flex-none flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-line-strong bg-app-surface-2 text-ink-faint">
          <span className="text-[11.5px]">{t('canvas.empty')}</span>
        </div>
      ) : (
        <div className="flex-none px-3.5 pb-1">
          <LayoutPreview
            groups={groups}
            trims={trims}
            spec={LAYOUT_SPECS[groupLayouts[groupIndex] ?? 'single']}
            groupAlign={groupAlign}
            cellOrder={cellOrder}
            audioMix={audioMix}
            fit={fit}
            watermark={watermark}
            watermarkAspect={watermarkAspect}
            activeGroup={groupIndex}
            onGroupChange={setActiveGroup}
            onPreview={onPreview}
            disabled={running}
          />
          <div className="flex items-center justify-between gap-2 pt-1.5 text-[11px] text-ink-muted">
            <span>
              {t('canvas.groupLabel', { index: groupIndex + 1, total: groups.length })}
              <span className="mx-1 text-ink-faint">·</span>
              {t('canvas.groupDuration', { time: formatDuration(durations[groupIndex] ?? 0) })}
            </span>
            <span className="flex items-center gap-0.5">
              <button
                type="button"
                aria-label={t('canvas.prev')}
                title={t('canvas.prev')}
                disabled={groupIndex <= 0}
                onClick={() => setActiveGroup(groupIndex - 1)}
                className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-app-surface-2 hover:text-ink disabled:opacity-30"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                aria-label={t('canvas.next')}
                title={t('canvas.next')}
                disabled={groupIndex >= groups.length - 1}
                onClick={() => setActiveGroup(groupIndex + 1)}
                className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-app-surface-2 hover:text-ink disabled:opacity-30"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </span>
          </div>
          {currentCap > 1 && currentGroup.length < currentCap && (
            <p className="pt-1 text-[10.5px] leading-4 text-warn">
              {t('canvas.padHint', {
                count: currentGroup.length,
                empty: currentCap - currentGroup.length,
              })}
            </p>
          )}
        </div>
      )}

      {groups.length > 0 && (
        <div className="flex flex-none gap-0.5 px-3.5 pt-2">
          {groups.map((_, index) => {
            const share = total > 0 ? durations[index] / total : 0
            return (
              <button
                key={index}
                type="button"
                onClick={() => setActiveGroup(index)}
                title={
                  groupCaps[index] > 1
                    ? t('timeline.groupTitle', {
                        index: index + 1,
                        layout: t(`layout.${groupLayouts[index]}`),
                        time: formatDuration(durations[index]),
                        count: groups[index].length,
                      })
                    : `${groups[index][0]?.item.title ?? ''} · ${formatDuration(durations[index])}`
                }
                style={{ flexGrow: Math.max(3.2, share * 100) }}
                className={cn(
                  'flex h-4 items-center justify-center overflow-hidden rounded-[3px] font-mono text-[9px] transition',
                  index === groupIndex ? 'text-white ring-1 ring-ink' : 'text-white/85',
                  index % 2 === 0 ? 'bg-info/80' : 'bg-info/60',
                )}
              >
                {groupCaps[index] > 1
                  ? t('timeline.group', { index: index + 1 })
                  : String(index + 1).padStart(2, '0')}
              </button>
            )
          })}
        </div>
      )}

      <div className="flex flex-none items-center justify-between gap-2 px-3.5 pb-1.5 pt-1.5 text-[10.5px] text-ink-faint">
        <span>{clips.length > 0 ? t('clips.dragHint') : ''}</span>
        <span className="font-mono">{clips.length > 0 ? formatDuration(total) : '—'}</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-2.5">
        {clips.length === 0 ? (
          <div className="flex h-full min-h-[220px] flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-line px-6 text-center">
            <span className="flex h-9 w-9 items-center justify-center rounded-full bg-app-surface-2">
              <Play className="h-4 w-4 text-ink-faint" />
            </span>
            <b className="text-[12.5px] font-medium text-ink-secondary">{t('clips.emptyTitle')}</b>
            <p className="max-w-[280px] text-[11.5px] leading-5 text-ink-faint">
              {t('clips.emptyDesc')}
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-1.5">
            {groups.map((group, groupAt) => (
              <div key={groupAt} className="flex flex-col gap-1.5">
                {groupCaps[groupAt] > 1 && (
                  <div
                    className={cn(
                      'flex flex-wrap items-center gap-x-1.5 gap-y-0.5 px-1 pt-1 text-[11px] text-ink-muted',
                      groupAt > 0 && 'mt-1 border-t border-line pt-2',
                    )}
                  >
                    <b className="font-semibold text-ink-secondary">
                      {t('groups.head', { index: groupAt + 1 })}
                    </b>
                    <span className="text-ink-faint">·</span>
                    {group.length === 2 ? (
                      <span className="flex items-center gap-0.5">
                        {(['lr', 'tb'] as const).map((option) => (
                          <button
                            key={option}
                            type="button"
                            role="radio"
                            aria-checked={groupLayouts[groupAt] === option}
                            disabled={running}
                            title={t(`layout.tip.${option}`)}
                            onClick={() => onScreenLayoutChange(group[0].uid, option)}
                            className={cn(
                              'rounded px-1.5 py-[1px] transition-colors',
                              groupLayouts[groupAt] === option
                                ? 'bg-ink font-semibold text-app-surface'
                                : 'bg-app-surface-2 text-ink-secondary hover:text-ink',
                              running && 'cursor-not-allowed opacity-40',
                            )}
                          >
                            {t(`layout.${option}`)}
                          </button>
                        ))}
                      </span>
                    ) : (
                      <span>{t(`layout.${groupLayouts[groupAt]}`)}</span>
                    )}
                    {cellOrder === 'sequence' && (
                      <>
                        <span className="text-ink-faint">·</span>
                        <span className="rounded-full bg-info-soft px-1.5 py-[1px] text-[9.5px] font-semibold text-info">
                          {t('groups.sequence')}
                        </span>
                      </>
                    )}
                    <span className="text-ink-faint">·</span>
                    <span className="font-mono">{formatDuration(durations[groupAt])}</span>
                    <span className="text-ink-faint">
                      {t('groups.cells', { filled: group.length, cap: groupCaps[groupAt] })}
                    </span>
                    {groupAt === groupIndex && (
                      <em className="ml-auto rounded-full bg-info-soft px-1.5 py-[1px] text-[9.5px] font-semibold not-italic text-info">
                        {t('groups.previewing')}
                      </em>
                    )}
                  </div>
                )}
                {group.map((clip, cell) => {
                  const index = clips.findIndex((item) => item.uid === clip.uid)
                  const { draft, valid, used } = rowValues(clip, trims[clip.uid])
                  const dragging = dragUid === clip.uid
                  const cap = groupCaps[groupAt]
                  const cellNo = cap > 1 ? cell + 1 : 0
                  return (
                    <article
                      key={clip.uid}
                      onDragOver={(event) => {
                        if (!dragUid || dragUid === clip.uid) return
                        event.preventDefault()
                        const rect = event.currentTarget.getBoundingClientRect()
                        setOverUid(clip.uid)
                        setOverAfter(event.clientY > rect.top + rect.height / 2)
                      }}
                      onDragLeave={(event) => {
                        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                          setOverUid('')
                        }
                      }}
                      onDrop={(event) => {
                        event.preventDefault()
                        if (dragUid && dragUid !== clip.uid) {
                          onReorder(dragUid, clip.uid, overAfter)
                        }
                        setDragUid('')
                        setOverUid('')
                      }}
                      className={cn(
                        'rounded-lg border bg-app-surface px-2 py-2 transition-colors',
                        dragging ? 'border-dashed border-line-strong opacity-45' : 'border-line',
                        overUid === clip.uid && overAfter && 'shadow-[0_2px_0_0] shadow-info',
                        overUid === clip.uid && !overAfter && 'shadow-[0_-2px_0_0] shadow-info',
                      )}
                    >
                      <div className="flex items-start gap-2">
                        <span
                          draggable
                          onDragStart={(event) => {
                            event.dataTransfer.effectAllowed = 'move'
                            setDragUid(clip.uid)
                          }}
                          onDragEnd={() => {
                            setDragUid('')
                            setOverUid('')
                          }}
                          title={t('clips.dragHint')}
                          className="mt-1 cursor-grab text-ink-faint active:cursor-grabbing"
                        >
                          <GripVertical className="h-3.5 w-3.5" />
                        </span>
                        <span className="mt-1 w-5 flex-none font-mono text-[10.5px] text-ink-faint">
                          {String(index + 1).padStart(2, '0')}
                        </span>
                        <button
                          title={t('clips.preview')}
                          className="group relative h-[42px] w-[72px] flex-none overflow-hidden rounded-md bg-app-surface-3"
                        >
                          <img
                            src={clipThumb(clip)}
                            alt=""
                            loading="lazy"
                            className="h-full w-full object-cover"
                            onError={(event) =>
                              retryThumbOnce(
                                event,
                                videoComposeApi.clipThumbUrl(clip.item.kind, clip.item.id),
                              )
                            }
                          />
                          <em className="absolute bottom-0.5 right-0.5 rounded bg-black/55 px-1 font-mono text-[9.5px] not-italic text-white">
                            {formatDuration(clip.item.duration)}
                          </em>
                          <span className="absolute inset-0 hidden items-center justify-center bg-black/35 text-white group-hover:flex">
                            <Play className="h-4 w-4" />
                          </span>
                        </button>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            {cellNo > 0 && (
                              <em className="flex-none rounded bg-info-soft px-1 py-[0.5px] font-sans text-[9.5px] font-semibold not-italic text-info">
                                {t('canvas.cell', { index: cellNo })}
                              </em>
                            )}
                            <span className="truncate text-[12.5px] font-medium text-ink">
                              {clip.item.title}
                            </span>
                            <em className="flex-none rounded border border-line px-1 py-[0.5px] font-sans text-[9.5px] not-italic text-ink-muted">
                              {clip.item.width > 0 ? `${clip.item.width}×${clip.item.height}` : '—'}
                            </em>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[10.5px] text-ink-faint">
                            <span className="truncate">
                              {clip.item.platform_label || t('picker.local')}
                            </span>
                            {clip.item.fps > 0 && (
                              <>
                                <span>·</span>
                                <span>{Math.round(clip.item.fps * 100) / 100} fps</span>
                              </>
                            )}
                          </div>
                          {clip.item.kind === 'image' ? (
                            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10.5px] text-ink-muted">
                              <div className="flex items-center gap-1">
                                <span className="text-ink-faint">{t('clips.imageDuration')}</span>
                                <Select
                                  value={String(Math.round(clip.end - clip.start))}
                                  onValueChange={(v) =>
                                    onClipAdjust(clip.uid, { duration: Number(v) })
                                  }
                                >
                                  <SelectTrigger className="h-6 w-[62px] px-1.5 font-mono text-[10.5px]">
                                    <SelectValue />
                                  </SelectTrigger>
                                  <SelectContent>
                                    {[1, 2, 3, 4, 5, 8, 10, 15, 20].map((sec) => (
                                      <SelectItem key={sec} value={String(sec)} className="font-mono text-[11px]">
                                        {sec}s
                                      </SelectItem>
                                    ))}
                                  </SelectContent>
                                </Select>
                              </div>
                              <label className="flex items-center gap-1">
                                <input
                                  type="checkbox"
                                  checked={Boolean(clip.ken_burns)}
                                  onChange={(e) =>
                                    onClipAdjust(clip.uid, { ken_burns: e.target.checked })
                                  }
                                  className="accent-info"
                                />
                                <span>{t('clips.kenBurns')}</span>
                              </label>
                              <button
                                type="button"
                                onClick={() => {
                                  const nextRotate = (((clip.rotate ?? 0) + 90) % 360) as 0 | 90 | 180 | 270
                                  onClipAdjust(clip.uid, { rotate: nextRotate })
                                }}
                                className={cn(
                                  'inline-flex h-6 items-center gap-1 rounded border px-1.5 font-mono text-[10.5px] transition-colors',
                                  (clip.rotate ?? 0) > 0
                                    ? 'border-info/40 bg-info-soft text-info'
                                    : 'border-line bg-app-surface-2 text-ink-muted hover:text-ink',
                                )}
                              >
                                <RotateCw className="h-3 w-3" />
                                {clip.rotate ?? 0}°
                              </button>
                            </div>
                          ) : (
                            <>
                              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-ink-muted">
                                <span className="text-ink-faint">{t('clips.trim')}</span>
                                <label className="flex items-center gap-1">
                                  {t('clips.start')}
                                  <input
                                    value={draft.start}
                                    onChange={(event) =>
                                      onTrimChange(clip.uid, 'start', event.target.value)
                                    }
                                    inputMode="numeric"
                                    className={cn(
                                      'h-6 w-[56px] rounded border bg-app-surface-2 px-1.5 font-mono text-[10.5px] text-ink focus:outline-none focus:ring-1 focus:ring-ink/15',
                                      valid ? 'border-line' : 'border-bad text-bad',
                                    )}
                                  />
                                </label>
                                <span>–</span>
                                <label className="flex items-center gap-1">
                                  {t('clips.end')}
                                  <input
                                    value={draft.end}
                                    onChange={(event) => onTrimChange(clip.uid, 'end', event.target.value)}
                                    inputMode="numeric"
                                    className={cn(
                                      'h-6 w-[56px] rounded border bg-app-surface-2 px-1.5 font-mono text-[10.5px] text-ink focus:outline-none focus:ring-1 focus:ring-ink/15',
                                      valid ? 'border-line' : 'border-bad text-bad',
                                    )}
                                  />
                                </label>
                                <button
                                  type="button"
                                  onClick={() => onReset(clip.uid)}
                                  className="text-info hover:underline"
                                >
                                  {t('clips.useFull')}
                                </button>
                                <span className="ml-auto font-mono text-ink-faint">
                                  {t('clips.used', { time: formatDuration(used) })}
                                </span>
                              </div>
                              <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10.5px] text-ink-muted">
                                <div className="flex items-center gap-1">
                                  <span className="text-ink-faint">{t('clips.speed')}</span>
                                  <Select
                                    value={String(clip.speed ?? 1)}
                                    onValueChange={(v) => onClipAdjust(clip.uid, { speed: Number(v) })}
                                  >
                                    <SelectTrigger className="h-6 w-[64px] px-1.5 font-mono text-[10.5px]">
                                      <SelectValue />
                                    </SelectTrigger>
                                    <SelectContent>
                                      {[0.5, 0.75, 1, 1.25, 1.5, 2].map((v) => (
                                        <SelectItem key={v} value={String(v)} className="font-mono text-[11px]">
                                          {v}×
                                        </SelectItem>
                                      ))}
                                    </SelectContent>
                                  </Select>
                                </div>
                                <div className="flex items-center gap-1">
                                  <span className="text-ink-faint">{t('clips.volume')}</span>
                                  <Select
                                    value={String(clip.volume ?? 1)}
                                    onValueChange={(v) => onClipAdjust(clip.uid, { volume: Number(v) })}
                                  >
                                    <SelectTrigger className="h-6 w-[68px] px-1.5 font-mono text-[10.5px]">
                                      <SelectValue />
                                    </SelectTrigger>
                                    <SelectContent>
                                      <SelectItem value="0" className="text-[11px]">{t('clips.muted')}</SelectItem>
                                      <SelectItem value="0.5" className="font-mono text-[11px]">50%</SelectItem>
                                      <SelectItem value="1" className="font-mono text-[11px]">100%</SelectItem>
                                      <SelectItem value="1.5" className="font-mono text-[11px]">150%</SelectItem>
                                      <SelectItem value="2" className="font-mono text-[11px]">200%</SelectItem>
                                    </SelectContent>
                                  </Select>
                                </div>
                                <button
                                  type="button"
                                  onClick={() => {
                                    const nextRotate = (((clip.rotate ?? 0) + 90) % 360) as 0 | 90 | 180 | 270
                                    onClipAdjust(clip.uid, { rotate: nextRotate })
                                  }}
                                  className={cn(
                                    'inline-flex h-6 items-center gap-1 rounded border px-1.5 font-mono text-[10.5px] transition-colors',
                                    (clip.rotate ?? 0) > 0
                                      ? 'border-info/40 bg-info-soft text-info'
                                      : 'border-line bg-app-surface-2 text-ink-muted hover:text-ink',
                                  )}
                                >
                                  <RotateCw className="h-3 w-3" />
                                  {clip.rotate ?? 0}°
                                </button>
                              </div>
                            </>
                          )}
                        </div>
                        <div className="flex flex-none items-center gap-0.5">
                          <button
                            type="button"
                            disabled={index === 0}
                            title={t('clips.up')}
                            onClick={() => onMove(clip.uid, -1)}
                            className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-app-surface-2 hover:text-ink disabled:opacity-30"
                          >
                            <ChevronUp className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={index === clips.length - 1}
                            title={t('clips.down')}
                            onClick={() => onMove(clip.uid, 1)}
                            className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-app-surface-2 hover:text-ink disabled:opacity-30"
                          >
                            <ChevronDown className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title={t('clips.remove')}
                            onClick={() => onRemove(clip.uid)}
                            className="flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:bg-bad-soft hover:text-bad"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                      {!valid && (
                        <p className="mt-1 pl-[92px] text-[10.5px] text-bad">
                          {t('clips.invalid', { time: formatDuration(clip.item.duration) })}
                        </p>
                      )}
                    </article>
                  )
                })}
                {groupCaps[groupAt] > 1 && group.length < groupCaps[groupAt] && (
                  <div className="rounded-lg border border-dashed border-line px-2 py-1.5 text-center text-[10.5px] text-ink-faint">
                    {t('groups.emptyCells', { count: groupCaps[groupAt] - group.length })}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {task && (
        <div className="flex-none border-t border-line bg-app-surface-2 px-3.5 py-2.5">
          <div className="flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-info" />
            <b className="min-w-0 flex-1 truncate text-[12px] font-medium text-ink">
              {task.filename || task.title}
            </b>
            <button
              type="button"
              disabled={canceling}
              onClick={onCancel}
              className="text-[11.5px] text-ink-muted transition-colors hover:text-bad disabled:opacity-40"
            >
              {t('task.cancel')}
            </button>
          </div>
          <div className="mt-1.5 flex items-center justify-between gap-2 text-[10.5px] text-ink-muted">
            <span>
              {stageText}
              {(() => {
                const createdMs = Date.parse(task.created_at || '')
                if (!Number.isFinite(createdMs)) return null
                const elapsed = Math.max(0, Math.floor((nowMs - createdMs) / 1000))
                const eta =
                  task.progress >= 3 && task.progress < 100
                    ? Math.max(1, Math.round((elapsed * (100 - task.progress)) / task.progress))
                    : null
                return (
                  <span className="ml-2 font-mono text-ink-faint">
                    {eta !== null
                      ? t('task.elapsedEta', {
                          elapsed: formatDuration(elapsed),
                          eta: formatDuration(eta),
                        })
                      : t('task.elapsed', { elapsed: formatDuration(elapsed) })}
                  </span>
                )
              })()}
            </span>
            <span className="font-mono">{t('task.progress', { progress: task.progress })}</span>
          </div>
          <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
            <i
              className="block h-full rounded-full bg-info transition-[width] duration-500"
              style={{ width: `${Math.min(100, Math.max(0, task.progress))}%` }}
            />
          </div>
        </div>
      )}
    </section>
  )
}
