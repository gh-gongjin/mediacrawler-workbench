import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Check,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  Copy,
  Download,
  FolderOpen,
  Loader2,
  Pencil,
  Play,
  RefreshCw,
  Scissors,
  Send,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { highlightsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type {
  HighlightAutoFile,
  HighlightAutoJob,
  HighlightAutoPick,
  HighlightPlatform,
  HighlightRecord,
  HighlightSegment,
} from '@/types/highlights'

/** 段首句；动作段没有台词，给一句说明而不是留空（否则列表里只剩一行空白）。 */
function headlineOf(segment: HighlightSegment | undefined, t: (key: string) => string): string {
  if (!segment) return ''
  if (segment.first || segment.text) return segment.first || segment.text
  return t(segment.kind === 'action' ? 'kinds.actionHint' : `kinds.${segment.kind}`)
}
import { clock, fileSize, length } from './utils'

export interface ApplyPick {
  material_id: string
  i: number
  start_offset: number
  dur: number
}

interface Props {
  job: HighlightAutoJob
  platforms: HighlightPlatform[]
  defaultOpen: boolean
  applying: boolean
  deleting: boolean
  onCancel: () => void
  onDelete: () => void
  onApply: (jobId: string, picks: ApplyPick[], platforms: string[]) => void
  onPublish: (job: HighlightAutoJob, file: HighlightAutoFile) => void
  onSendToCompose?: (clips: { materialId: string; start: number; end: number }[]) => void
}

function pickDur(pick: HighlightAutoPick | ApplyPick): number {
  return Number((pick as ApplyPick).dur || 0)
}

function pickOffset(pick: HighlightAutoPick | ApplyPick): number {
  return Number((pick as ApplyPick).start_offset || 0)
}

function stageLabel(t: (key: string, options?: Record<string, unknown>) => string, stage: string): string {
  if (stage === 'picking') return t('auto.picking')
  if (stage === 'render') return t('render.title')
  if (stage === 'bundle') return t('auto.bundleStage')
  return t(`run.stages.${stage}`, { defaultValue: stage })
}

export function AutoJobCard({
  job,
  platforms,
  defaultOpen,
  applying,
  deleting,
  onCancel,
  onDelete,
  onApply,
  onPublish,
  onSendToCompose,
}: Props) {
  const { t } = useTranslation('highlights')
  const queryClient = useQueryClient()
  const [expanded, setExpanded] = useState(defaultOpen)
  const [draft, setDraft] = useState<ApplyPick[]>([])
  const [targets, setTargets] = useState<string[]>([])
  const [swapRow, setSwapRow] = useState<number | null>(null)
  const [preview, setPreview] = useState<{ file: HighlightAutoFile; index: number } | null>(null)
  const [safeGuide, setSafeGuide] = useState(true)
  const [editingBundle, setEditingBundle] = useState(false)
  const [savingBundle, setSavingBundle] = useState(false)
  const [polishingBundle, setPolishingBundle] = useState(false)
  const [bundleDraft, setBundleDraft] = useState<{
    titles: string[]
    desc: string
    tagsText: string
    items: { i: number; title: string; desc: string }[]
  }>({ titles: [], desc: '', tagsText: '', items: [] })
  const [clipPreview, setClipPreview] = useState<{
    materialId: string
    i: number
    start: number
    end: number
    title: string
  } | null>(null)
  const clipVideoRef = useRef<HTMLVideoElement | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)

  const platformMap = useMemo(
    () => new Map(platforms.map((item) => [item.code, item])),
    [platforms],
  )

  const recordQuery = useQuery({
    queryKey: ['highlights', 'record', job.material_id],
    queryFn: async () => (await highlightsApi.record(job.material_id)).data,
    enabled: expanded && job.picks.length > 0,
    retry: false,
    staleTime: 10000,
  })
  const record: HighlightRecord | undefined = recordQuery.data

  const signature = job.picks
    .map((pick) => `${pick.i}:${pickOffset(pick)}:${pickDur(pick)}`)
    .join('|')
  useEffect(() => {
    setDraft(
      job.picks.map((pick) => ({
        material_id: pick.material_id,
        i: pick.i,
        start_offset: pickOffset(pick),
        dur: pickDur(pick),
      })),
    )
  }, [job.id, signature])

  const dirtyTargets = job.dirty_platforms.join(',')
  useEffect(() => {
    const withFiles = job.platforms.filter((code) =>
      job.files.some((file) => file.platform === code),
    )
    setTargets(job.dirty_platforms.length ? job.dirty_platforms : withFiles)
  }, [job.id, job.applied_at, dirtyTargets])

  const baseline = job.picks
    .map((pick) => `${pick.i}:${pickOffset(pick)}:${pickDur(pick)}`)
    .join('|')
  const current = draft
    .map((pick) => `${pick.i}:${pickOffset(pick)}:${pickDur(pick)}`)
    .join('|')
  const changed = baseline !== current
  const canApply =
    changed && draft.length > 0 && targets.length > 0 && !applying && job.status !== 'processing'

  const stageSeconds = (index: number) => {
    if (!job.stages.length) return ''
    return `${index + 1}/${job.stages.length}`
  }
  const running = job.status === 'queued' || job.status === 'processing'

  const alternatives = useMemo(() => {
    if (swapRow === null || !record) return []
    const taken = new Set(draft.map((pick) => pick.i))
    return [...(record.segments ?? [])]
      .filter((segment) => !taken.has(segment.i) && segment.kind !== 'transition')
      .sort(
        (left, right) =>
          Math.max(right.shorts, right.comp) - Math.max(left.shorts, left.comp),
      )
      .slice(0, 12)
  }, [swapRow, record, draft])

  const fileGroups = job.platforms
    .map((code) => ({
      code,
      label: platformMap.get(code)?.label ?? code,
      spec: platformMap.get(code),
      rows: job.files
        .map((file, index) => ({ file, index }))
        .filter(({ file }) => file.platform === code),
    }))
    .filter((group) => group.rows.length > 0)

  const toggleTarget = (code: string) => {
    setTargets((previous) =>
      previous.includes(code) ? previous.filter((item) => item !== code) : [...previous, code],
    )
  }

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(t('auto.copied'))
    } catch {
      toast.error(t('auto.copyFailed'))
    }
  }

  return (
    <article
      data-job={job.id}
      data-status={job.status}
      className="overflow-hidden rounded-xl border border-line bg-app-surface shadow-card"
    >
      <header className="flex items-center gap-2.5 px-3.5 py-2.5">
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
        >
          <span
            className={cn(
              'h-[7px] w-[7px] flex-none rounded-full',
              job.status === 'completed' && 'bg-good',
              running && 'animate-pulse bg-info',
              job.status === 'failed' && 'bg-bad',
              job.status === 'canceled' && 'bg-ink-faint',
              job.status === 'queued' && 'bg-warn',
            )}
          />
          <span className="min-w-0 flex-1">
            <span className="flex items-baseline gap-1.5">
              <b className="truncate text-[12.5px] text-ink">{job.title || job.material_id}</b>
              <span className="flex-none text-[10.5px] text-ink-faint">
                {t(`auto.status.${job.status}`)}
              </span>
            </span>
            <span className="mt-0.5 block truncate text-[10.5px] text-ink-muted">
              {job.kind === 'comp' ? `${t('settings.comp')} · ` : ''}
              {job.platforms
                .map((code) => platformMap.get(code)?.label ?? code)
                .join(' · ')}
              {job.status === 'completed'
                ? ` · ${t('auto.job.files', { count: job.files.length })}`
                : ''}
              {job.applied_at ? ` · ${t('auto.job.applied')}` : ''}
              {job.created_at ? ` · ${job.created_at.replace('T', ' ').slice(0, 16)}` : ''}
            </span>
          </span>
          {expanded ? (
            <ChevronUp className="h-3.5 w-3.5 flex-none text-ink-faint" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5 flex-none text-ink-faint" />
          )}
        </button>
        <button
          type="button"
          title={t('auto.job.delete')}
          aria-label={t('auto.job.delete')}
          onClick={() => setConfirmDelete(true)}
          className="grid h-6 w-6 flex-none place-items-center rounded-md text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-bad"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </header>

      {running && (
        <div className="border-t border-line bg-app-surface-2 px-3.5 py-2">
          <div className="flex items-center gap-2 text-[11.5px]">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-muted" />
            <b className="text-ink">{stageLabel(t, job.stage)}</b>
            <span className="text-ink-faint">{stageSeconds(job.stage_index - 1)}</span>
            <span className="ml-auto font-mono text-[11px] text-ink-muted">{job.progress}%</span>
            <button
              type="button"
              onClick={onCancel}
              className="text-[11px] text-ink-faint hover:text-bad"
            >
              {t('auto.cancel')}
            </button>
          </div>
          <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-app-surface-3">
            <i
              className="block h-full rounded-full bg-ink transition-[width] duration-500"
              style={{ width: `${job.progress}%` }}
            />
          </div>
        </div>
      )}

      {job.status === 'failed' && job.error && (
        <p className="border-t border-line bg-bad-soft px-3.5 py-2 text-[11.5px] text-bad">
          {job.error}
        </p>
      )}

      {expanded && (
        <div className="border-t border-line">
          {job.note && (
            <p className="border-b border-line px-3.5 py-1.5 text-[11px] text-ink-faint">
              {t('auto.note')}：{job.note}
            </p>
          )}
          {job.warnings.length > 0 && (
            <ul className="space-y-0.5 border-b border-line bg-warn-soft px-3.5 py-1.5 text-[11px] text-warn">
              {job.warnings.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}

          {job.picks.length > 0 && (
            <div className="border-b border-line px-3.5 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-[12px] font-semibold text-ink">{t('auto.job.picksTitle')}</h3>
                <span className="text-[10.5px] text-ink-faint">{t('auto.job.picksHint')}</span>
              </div>
              {record?.timeline && record.timeline.length > 0 && (
                <div className="mt-1.5 space-y-1">
                  <div className="flex items-center justify-between text-[10px] text-ink-faint">
                    <span>{t('auto.job.heatmap')}</span>
                    <span>{t('auto.job.heatmapHint')}</span>
                  </div>
                  <div className="flex h-3.5 w-full gap-[1px] overflow-hidden rounded bg-app-surface-3 p-[1px]">
                    {record.timeline.map((item) => {
                      const segScore = Math.max(Number(item.shorts) || 0, Number(item.comp) || 0)
                      const picked = draft.some((row) => row.i === item.i)
                      const seg = record.segments.find((row) => row.i === item.i)
                      const canClick = item.keep && Boolean(seg)
                      return (
                        <button
                          key={item.i}
                          type="button"
                          disabled={!canClick}
                          style={{ flexGrow: Math.max(1, item.dur || 1), flexBasis: 0 }}
                          title={
                            canClick
                              ? `#${item.i} ${clock(item.start)}–${clock(item.end)} · ${segScore.toFixed(1)}分（${picked ? t('auto.job.heatmapPicked') : t('auto.job.heatmapAdd')}）`
                              : `#${item.i} ${clock(item.start)}–${clock(item.end)} · ${segScore.toFixed(1)}分`
                          }
                          onClick={() => {
                            if (!seg) return
                            if (picked) {
                              setClipPreview({
                                materialId: job.material_id,
                                i: seg.i,
                                start: seg.start,
                                end: seg.end,
                                title: `#${seg.i} ${headlineOf(seg, t)}`.trim(),
                              })
                              return
                            }
                            setDraft((rows) => [
                              ...rows,
                              {
                                material_id: job.material_id,
                                i: seg.i,
                                start_offset: 0,
                                dur: Math.max(1, Math.round(seg.end - seg.start)),
                              },
                            ])
                          }}
                          className={cn(
                            'h-full min-w-[2px] rounded-[1px] transition-opacity',
                            picked
                              ? 'bg-ink opacity-100'
                              : item.keep
                                ? segScore >= 7.5
                                  ? 'bg-good opacity-85 hover:opacity-100'
                                  : segScore >= 6.0
                                    ? 'bg-info opacity-80 hover:opacity-100'
                                    : 'bg-warn opacity-75 hover:opacity-100'
                                : 'cursor-default bg-ink-faint/25',
                          )}
                        />
                      )
                    })}
                  </div>
                </div>
              )}
              <div className="mt-1.5 space-y-1">
                {draft.map((pick, position) => {
                  const segment = record?.segments.find((item) => item.i === pick.i)
                  const original = job.picks.find((item) => item.i === pick.i)
                  // 分数与入选理由优先取当前分析记录：换过段之后也要显示新段的分数
                  const score = segment
                    ? Math.max(Number(segment.shorts) || 0, Number(segment.comp) || 0)
                    : Number(original?.score) || 0
                  const why = segment?.why || original?.why || ''
                  const segStart = segment?.start ?? (original ? original.start - pickOffset(original) : 0)
                  const segEnd = segment?.end ?? (original ? segStart + Math.max(original.dur + pickOffset(original), pick.dur + pick.start_offset) : pick.dur)
                  const full = Math.max(1, segEnd - segStart)
                  const maxOffset = Math.max(0, Math.floor(full) - 1)
                  const offset = Math.min(Math.max(0, Math.round(pick.start_offset)), maxOffset)
                  const avail = Math.max(1, Math.round(full) - offset)
                  const curDur = Math.min(Math.max(1, Math.round(pick.dur)), avail)
                  return (
                    <div
                      key={`${pick.i}-${position}`}
                      data-pick={pick.i}
                      className="rounded-lg border border-line bg-app-surface-2 px-2 py-1.5"
                    >
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() =>
                            setClipPreview({
                              materialId: pick.material_id,
                              i: pick.i,
                              start: segStart + offset,
                              end: segStart + offset + curDur,
                              title: `#${pick.i} ${headlineOf(segment, t)}`.trim(),
                            })
                          }
                          title={t('auto.job.previewSource')}
                          aria-label={t('auto.job.previewSource')}
                          className="group relative h-[30px] w-[52px] flex-none overflow-hidden rounded bg-app-surface-3"
                        >
                          <img
                            src={highlightsApi.thumbUrl(pick.material_id, pick.i)}
                            alt=""
                            className="h-full w-full object-cover"
                            loading="lazy"
                          />
                          <span className="absolute inset-0 flex items-center justify-center bg-black/35 text-white opacity-80 transition-opacity group-hover:opacity-100">
                            <Play className="h-3 w-3" />
                          </span>
                        </button>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-baseline gap-1.5 text-[11.5px]">
                            <b className="text-ink">#{pick.i}</b>
                            <span
                              data-pick-score={score.toFixed(1)}
                              className="rounded bg-app-surface-3 px-1 font-mono text-[10px] tabular-nums text-ink-secondary"
                            >
                              {t('auto.job.score', { score: score.toFixed(1) })}
                            </span>
                            <span className="font-mono text-[10.5px] text-ink-muted">
                              {clock(segStart + offset)}–{clock(segStart + offset + curDur)}
                            </span>
                            <span className="text-[10.5px] text-ink-faint">
                              {length(curDur)} · {t(`kinds.${segment?.kind ?? 'claim'}`)}
                            </span>
                          </div>
                          <p className="mt-0.5 truncate text-[11px] text-ink-secondary">
                            {headlineOf(segment, t)}
                          </p>
                          {why && (
                            <p
                              data-pick-why
                              className="mt-0.5 truncate text-[10.5px] text-ink-faint"
                              title={why}
                            >
                              {t('auto.job.why', { text: why })}
                            </p>
                          )}
                        </div>
                        <div className="flex flex-none items-center gap-1">
                          <button
                            type="button"
                            onClick={() => setSwapRow(swapRow === position ? null : position)}
                            className="rounded border border-line bg-app-surface px-1.5 py-[2px] text-[10.5px] text-ink-secondary hover:border-line-strong"
                          >
                            {t('auto.job.swap')}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setDraft((rows) =>
                                rows.length <= 1
                                  ? rows
                                  : rows.filter((_row, index) => index !== position),
                              )
                            }
                            disabled={draft.length <= 1}
                            className="rounded border border-line bg-app-surface px-1.5 py-[2px] text-[10.5px] text-ink-secondary hover:border-line-strong disabled:opacity-40"
                          >
                            {t('auto.job.drop')}
                          </button>
                        </div>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 pl-[60px]">
                        <span className="inline-flex items-center gap-1">
                          <Scissors className="h-3 w-3 text-ink-faint" />
                          <span className="text-[10.5px] text-ink-faint">{t('auto.job.trimStart')}</span>
                          <input
                            type="range"
                            min={0}
                            max={maxOffset}
                            step={1}
                            value={offset}
                            onChange={(event) => {
                              const nextOffset = Number(event.target.value)
                              const nextAvail = Math.max(1, Math.round(full) - nextOffset)
                              setDraft((rows) =>
                                rows.map((row, index) =>
                                  index === position
                                    ? {
                                        ...row,
                                        start_offset: nextOffset,
                                        dur: Math.min(Math.max(1, Math.round(row.dur)), nextAvail),
                                      }
                                    : row,
                                ),
                              )
                            }}
                            className="h-1 w-20 accent-ink"
                          />
                          <span className="font-mono text-[10.5px] tabular-nums text-ink-muted">
                            +{offset}s
                          </span>
                        </span>
                        <span className="inline-flex items-center gap-1">
                          <span className="text-[10.5px] text-ink-faint">{t('auto.job.trim')}</span>
                          <input
                            type="range"
                            min={1}
                            max={avail}
                            step={1}
                            value={curDur}
                            onChange={(event) => {
                              const value = Number(event.target.value)
                              setDraft((rows) =>
                                rows.map((row, index) =>
                                  index === position ? { ...row, dur: value } : row,
                                ),
                              )
                            }}
                            className="h-1 w-24 accent-ink"
                          />
                          <span className="font-mono text-[10.5px] tabular-nums text-ink-muted">
                            {curDur}s / {Math.round(full)}s
                          </span>
                        </span>
                      </div>

                      {swapRow === position && (
                        <div className="mt-1.5 rounded-md border border-line bg-app-surface p-1.5">
                          <div className="mb-1 flex items-center justify-between">
                            <span className="text-[10.5px] text-ink-muted">
                              {t('auto.job.swapTitle')}
                            </span>
                            <button
                              type="button"
                              onClick={() => setSwapRow(null)}
                              className="text-ink-faint hover:text-ink"
                            >
                              <X className="h-3 w-3" />
                            </button>
                          </div>
                          {recordQuery.isLoading ? (
                            <div className="flex justify-center py-2">
                              <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-faint" />
                            </div>
                          ) : alternatives.length === 0 ? (
                            <p className="py-1 text-[10.5px] text-ink-faint">
                              {t('auto.job.swapEmpty')}
                            </p>
                          ) : (
                            <div className="max-h-40 space-y-1 overflow-y-auto">
                              {alternatives.map((segment) => (
                                <button
                                  key={segment.i}
                                  type="button"
                                  onClick={() => {
                                    setDraft((rows) =>
                                      rows.map((row, index) =>
                                        index === position
                                          ? {
                                              material_id: job.material_id,
                                              i: segment.i,
                                              start_offset: 0,
                                              dur: Math.max(1, segment.end - segment.start),
                                            }
                                          : row,
                                      ),
                                    )
                                    setSwapRow(null)
                                  }}
                                  className="flex w-full items-center gap-2 rounded px-1.5 py-1 text-left text-[11px] hover:bg-app-surface-2"
                                >
                                  <b className="flex-none text-ink">#{segment.i}</b>
                                  <span className="font-mono text-[10px] text-ink-faint">
                                    {length(segment.dur)}
                                  </span>
                                  <span className="min-w-0 flex-1 truncate text-ink-secondary">
                                    {headlineOf(segment, t)}
                                  </span>
                                  <span className="flex-none font-mono text-[10px] text-ink-muted">
                                    {Math.max(segment.shorts, segment.comp).toFixed(1)}
                                  </span>
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>

              <div className="mt-2 flex flex-wrap items-center gap-2">
                <div className="flex items-center gap-1">
                  <span className="text-[10.5px] text-ink-faint">{t('auto.job.regenerateFor')}</span>
                  {job.platforms.map((code) => {
                    const on = targets.includes(code)
                    return (
                      <button
                        key={code}
                        type="button"
                        onClick={() => toggleTarget(code)}
                        className={cn(
                          'rounded-full border px-2 py-[1px] text-[10.5px] transition-colors',
                          on
                            ? 'border-ink bg-ink text-app-surface'
                            : 'border-line bg-app-surface text-ink-muted hover:border-line-strong',
                        )}
                      >
                        {platformMap.get(code)?.label ?? code}
                      </button>
                    )
                  })}
                </div>
                <div className="ml-auto flex items-center gap-1.5">
                  {onSendToCompose && draft.length > 0 && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-6 gap-1 px-2 text-[11px]"
                      onClick={() => {
                        const clips = draft.map((pick) => {
                          const seg = record?.segments.find((item) => item.i === pick.i)
                          const orig = job.picks.find((item) => item.i === pick.i)
                          const segStart = seg?.start ?? (orig ? orig.start - pickOffset(orig) : 0)
                          const offset = Math.max(0, pick.start_offset || 0)
                          const start = segStart + offset
                          const dur = Math.max(1, pick.dur || 1)
                          return {
                            materialId: pick.material_id,
                            start,
                            end: start + dur,
                          }
                        })
                        onSendToCompose(clips)
                      }}
                    >
                      <Clapperboard className="h-3 w-3" />
                      {t('auto.job.sendToCompose')}
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[11px] text-ink-muted"
                    disabled={!changed || applying || running}
                      onClick={() =>
                      setDraft(
                        job.picks.map((pick) => ({
                          material_id: pick.material_id,
                          i: pick.i,
                          start_offset: pickOffset(pick),
                          dur: pickDur(pick),
                        })),
                      )
                    }
                  >
                    {t('auto.job.undo')}
                  </Button>
                  <Button
                    size="sm"
                    className="h-6 gap-1 px-2.5 text-[11px]"
                    disabled={!canApply}
                    onClick={() => onApply(job.id, draft, targets)}
                  >
                    {applying ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3 w-3" />
                    )}
                    {applying ? t('auto.job.regenerating') : t('auto.job.regenerate')}
                  </Button>
                </div>
              </div>
            </div>
          )}

          {fileGroups.length > 0 && (
            <div className="space-y-2 border-b border-line px-3.5 py-2.5">
              <h3 className="text-[12px] font-semibold text-ink">{t('auto.job.filesTitle')}</h3>
              {fileGroups.map((group) => (
                <div key={group.code} data-file-platform={group.code}>
                  <div className="mb-1 flex items-baseline gap-1.5 text-[11px]">
                    <b className="text-ink-secondary">{group.label}</b>
                    {group.spec && (
                      <span className="text-[10px] text-ink-faint">
                        {group.spec.short} · {group.spec.resolution} · ≤{group.spec.max_duration}s
                      </span>
                    )}
                  </div>
                  <div className="space-y-1">
                    {group.rows.map(({ file, index }) => (
                      <div
                        key={`${file.name}-${index}`}
                        className="flex items-center gap-2 rounded-lg border border-line bg-app-surface-2 px-2 py-1.5"
                      >
                        <button
                          type="button"
                          onClick={() => setPreview({ file, index })}
                          className="flex h-[26px] w-[26px] flex-none items-center justify-center rounded-full border border-line bg-app-surface text-ink-secondary hover:border-line-strong"
                          title={t('auto.job.play')}
                        >
                          <Play className="ml-[1px] h-3 w-3" />
                        </button>
                        <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">
                          {file.name}
                        </span>
                        <span className="flex-none font-mono text-[10.5px] text-ink-muted">
                          {length(file.duration)} · {fileSize(file.size)}
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            void highlightsApi.revealAuto(job.id, index).catch(() => {
                              toast.error(t('toast.revealFailed'))
                            })
                          }}
                          className="flex-none text-ink-faint hover:text-ink"
                          title={t('auto.job.reveal')}
                        >
                          <FolderOpen className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={!file.work_id}
                          onClick={() => onPublish(job, file)}
                          className="flex flex-none items-center gap-1 rounded border border-line bg-app-surface px-1.5 py-[2px] text-[10.5px] text-info hover:border-line-strong disabled:opacity-40"
                        >
                          <Upload className="h-3 w-3" />
                          {t('auto.job.publish')}
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}

          {(job.bundle_meta || job.bundle) && (
            <div className="border-b border-line px-3.5 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-[12px] font-semibold text-ink">{t('auto.bundle.title')}</h3>
                <div className="flex items-center gap-1.5">
                  {job.bundle_meta && !editingBundle && (
                    <>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-6 gap-1 px-2 text-[10.5px] text-ink-secondary"
                        disabled={polishingBundle}
                        onClick={async () => {
                          setPolishingBundle(true)
                          try {
                            await highlightsApi.polishAutoBundle(job.id)
                            await queryClient.invalidateQueries({ queryKey: ['highlights', 'auto', 'jobs'] })
                            toast.success(t('auto.bundle.polished'))
                          } catch (error) {
                            toast.error(t('auto.bundle.polishFailed'), {
                              description: getApiErrorMessage(error),
                            })
                          } finally {
                            setPolishingBundle(false)
                          }
                        }}
                      >
                        {polishingBundle ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Sparkles className="h-3 w-3" />
                        )}
                        {t('auto.bundle.polish')}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-6 gap-1 px-2 text-[10.5px] text-ink-secondary"
                        onClick={() => {
                          const meta = job.bundle_meta
                          if (!meta) return
                          setBundleDraft({
                            titles: [...(meta.titles ?? [])],
                            desc: meta.desc ?? '',
                            tagsText: (meta.tags ?? []).join(' '),
                            items: (meta.items ?? []).map((item) => ({ ...item })),
                          })
                          setEditingBundle(true)
                        }}
                      >
                        <Pencil className="h-3 w-3" />
                        {t('auto.bundle.edit')}
                      </Button>
                    </>
                  )}
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-6 gap-1 px-2 text-[10.5px]"
                    onClick={() => {
                      const anchor = document.createElement('a')
                      anchor.href = highlightsApi.autoBundleUrl(job.id)
                      anchor.download = ''
                      anchor.click()
                    }}
                  >
                    <Download className="h-3 w-3" />
                    {t('auto.job.bundle')}
                  </Button>
                </div>
              </div>
              {editingBundle && job.bundle_meta ? (
                <div className="mt-2 space-y-2 rounded-lg border border-line bg-app-surface-2 p-2.5">
                  {bundleDraft.items.length > 0 ? (
                    <div className="space-y-2">
                      {bundleDraft.items.map((item, idx) => (
                        <div key={item.i} className="space-y-1 rounded border border-line bg-app-surface p-2">
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono text-[10.5px] text-ink-faint">#{item.i}</span>
                            <input
                              value={item.title}
                              onChange={(event) => {
                                const val = event.target.value
                                setBundleDraft((prev) => ({
                                  ...prev,
                                  items: prev.items.map((row, rIdx) =>
                                    rIdx === idx ? { ...row, title: val } : row,
                                  ),
                                }))
                              }}
                              className="h-7 flex-1 rounded border border-line bg-app-surface-2 px-2 text-[11.5px] text-ink outline-none focus:border-line-strong"
                            />
                          </div>
                          <textarea
                            rows={2}
                            value={item.desc}
                            onChange={(event) => {
                              const val = event.target.value
                              setBundleDraft((prev) => ({
                                ...prev,
                                items: prev.items.map((row, rIdx) =>
                                  rIdx === idx ? { ...row, desc: val } : row,
                                ),
                              }))
                            }}
                            className="w-full rounded border border-line bg-app-surface-2 px-2 py-1 text-[11px] text-ink-secondary outline-none focus:border-line-strong"
                          />
                        </div>
                      ))}
                    </div>
                  ) : (
                    <>
                      <div className="space-y-1">
                        <span className="text-[10.5px] text-ink-faint">{t('auto.bundle.titles')}</span>
                        <input
                          value={bundleDraft.titles[0] ?? ''}
                          onChange={(event) => {
                            const val = event.target.value
                            setBundleDraft((prev) => ({
                              ...prev,
                              titles: [val, ...prev.titles.slice(1)],
                            }))
                          }}
                          className="h-7 w-full rounded border border-line bg-app-surface px-2 text-[11.5px] text-ink outline-none focus:border-line-strong"
                        />
                      </div>
                      <div className="space-y-1">
                        <span className="text-[10.5px] text-ink-faint">{t('auto.bundle.desc')}</span>
                        <textarea
                          rows={2}
                          value={bundleDraft.desc}
                          onChange={(event) =>
                            setBundleDraft((prev) => ({ ...prev, desc: event.target.value }))
                          }
                          className="w-full rounded border border-line bg-app-surface px-2 py-1 text-[11px] text-ink-secondary outline-none focus:border-line-strong"
                        />
                      </div>
                    </>
                  )}
                  <div className="space-y-1">
                    <span className="text-[10.5px] text-ink-faint">{t('auto.bundle.tags')}</span>
                    <input
                      value={bundleDraft.tagsText}
                      onChange={(event) =>
                        setBundleDraft((prev) => ({ ...prev, tagsText: event.target.value }))
                      }
                      placeholder="用空格分隔话题词"
                      className="h-7 w-full rounded border border-line bg-app-surface px-2 text-[11px] text-ink-secondary outline-none focus:border-line-strong"
                    />
                  </div>
                  <div className="flex justify-end gap-1.5">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 px-2 text-[11px]"
                      disabled={savingBundle}
                      onClick={() => setEditingBundle(false)}
                    >
                      {t('auto.cancel')}
                    </Button>
                    <Button
                      size="sm"
                      className="h-6 gap-1 px-2.5 text-[11px]"
                      disabled={savingBundle}
                      onClick={async () => {
                        setSavingBundle(true)
                        try {
                          const tags = bundleDraft.tagsText
                            .split(/[\s,，]+/)
                            .map((s) => s.trim().replace(/^#/, ''))
                            .filter(Boolean)
                          await highlightsApi.updateAutoBundle(job.id, {
                            titles: bundleDraft.titles,
                            desc: bundleDraft.desc,
                            tags,
                            items: bundleDraft.items,
                          })
                          await queryClient.invalidateQueries({ queryKey: ['highlights', 'auto', 'jobs'] })
                          setEditingBundle(false)
                          toast.success(t('auto.bundle.saved'))
                        } catch {
                          toast.error(t('auto.bundle.saveFailed'))
                        } finally {
                          setSavingBundle(false)
                        }
                      }}
                    >
                      {savingBundle ? <Loader2 className="h-3 w-3 animate-spin" /> : <Check className="h-3 w-3" />}
                      {t('auto.bundle.save')}
                    </Button>
                  </div>
                </div>
              ) : job.bundle_meta ? (
                <div className="mt-1.5 space-y-1.5">
                  {job.bundle_meta.items && job.bundle_meta.items.length > 0 ? (
                    <>
                      <p data-bundle-perclip className="text-[10px] text-ink-faint">
                        {t('auto.bundle.perClip')}
                      </p>
                      <div className="space-y-1">
                        {job.bundle_meta.items.map((item) => {
                          const pick = job.picks.find((row) => row.i === item.i)
                          return (
                            <div
                              key={item.i}
                              data-bundle-clip={item.i}
                              className="rounded-md border border-line bg-app-surface-2 px-2 py-1"
                            >
                              <div className="flex items-center gap-1.5">
                                <span className="flex-none font-mono text-[10px] text-ink-faint">
                                  #{item.i}
                                  {pick ? ` ${clock(pick.start)}–${clock(pick.end)}` : ''}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => void copy(item.title)}
                                  className="flex min-w-0 flex-1 items-center gap-1 rounded px-1 py-0.5 text-left text-[11.5px] text-ink hover:bg-app-surface-3"
                                  title={t('auto.bundle.copy')}
                                >
                                  <span className="min-w-0 flex-1 truncate">{item.title}</span>
                                  <Copy className="h-3 w-3 flex-none text-ink-faint" />
                                </button>
                              </div>
                              <div className="mt-0.5 flex items-start gap-1 pl-0.5">
                                <span className="flex-none text-[10px] leading-[1.45] text-ink-faint">
                                  {t('auto.bundle.desc')}
                                </span>
                                <p className="min-w-0 flex-1 whitespace-pre-line text-[10.5px] leading-[1.45] text-ink-muted">
                                  {item.desc}
                                </p>
                                <button
                                  type="button"
                                  onClick={() => void copy(item.desc)}
                                  className="flex-none text-ink-faint hover:text-ink"
                                  title={t('auto.bundle.copy')}
                                >
                                  <Copy className="h-3 w-3" />
                                </button>
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    </>
                  ) : (
                    <>
                      <div className="flex items-start gap-1.5">
                        <span className="w-[52px] flex-none text-[10.5px] text-ink-faint">
                          {t('auto.bundle.titles')}
                        </span>
                        <div className="min-w-0 flex-1 space-y-0.5">
                          {job.bundle_meta.titles.map((title) => (
                            <button
                              key={title}
                              type="button"
                              onClick={() => void copy(title)}
                              className="flex w-full items-center gap-1 rounded px-1 py-0.5 text-left text-[11px] text-ink-secondary hover:bg-app-surface-2"
                              title={t('auto.bundle.copy')}
                            >
                              <span className="min-w-0 flex-1 truncate">{title}</span>
                              <Copy className="h-3 w-3 flex-none text-ink-faint" />
                            </button>
                          ))}
                        </div>
                      </div>
                      <div className="flex items-start gap-1.5">
                        <span className="w-[52px] flex-none text-[10.5px] text-ink-faint">
                          {t('auto.bundle.desc')}
                        </span>
                        <div className="flex min-w-0 flex-1 items-start gap-1">
                          <p className="min-w-0 flex-1 whitespace-pre-line text-[11px] leading-[1.5] text-ink-secondary">
                            {job.bundle_meta.desc}
                          </p>
                          <button
                            type="button"
                            onClick={() => void copy(job.bundle_meta?.desc ?? '')}
                            className="flex-none text-ink-faint hover:text-ink"
                            title={t('auto.bundle.copy')}
                          >
                            <Copy className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    </>
                  )}
                  {job.bundle_meta.tags.length > 0 && (
                    <div className="flex items-start gap-1.5">
                      <span className="w-[52px] flex-none text-[10.5px] text-ink-faint">
                        {t('auto.bundle.tags')}
                      </span>
                      <div className="flex min-w-0 flex-1 flex-wrap gap-1">
                        {job.bundle_meta.tags.map((tag) => (
                          <span
                            key={tag}
                            className="rounded border border-line bg-app-surface-2 px-1.5 py-[1px] text-[10.5px] text-ink-muted"
                          >
                            #{tag}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              ) : (
                <p className="mt-1 text-[10.5px] text-ink-faint">{t('auto.job.bundleOnDemand')}</p>
              )}
            </div>
          )}
        </div>
      )}

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent className="max-w-[360px]">
          <DialogHeader>
            <DialogTitle className="text-[13px]">{t('auto.job.delete')}</DialogTitle>
          </DialogHeader>
          <p className="text-[11.5px] text-ink-muted">
            {t('auto.job.confirmDelete')}
          </p>
          <DialogFooter>
            <Button
              variant="ghost"
              size="sm"
              disabled={deleting}
              onClick={() => setConfirmDelete(false)}
            >
              {t('auto.job.cancel')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={deleting}
              onClick={() => {
                setConfirmDelete(false)
                onDelete()
              }}
            >
              {t('auto.job.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(clipPreview)} onOpenChange={(open) => !open && setClipPreview(null)}>
        <DialogContent className="max-w-[720px]">
          <DialogHeader>
            <DialogTitle className="truncate text-[13px]">
              {clipPreview?.title}
              {clipPreview ? (
                <span className="ml-2 font-mono text-[11px] font-normal text-ink-muted">
                  {clock(clipPreview.start)}–{clock(clipPreview.end)}
                </span>
              ) : null}
            </DialogTitle>
          </DialogHeader>
          {clipPreview && (
            <video
              ref={clipVideoRef}
              key={`${clipPreview.materialId}-${clipPreview.i}-${clipPreview.start}`}
              src={highlightsApi.sourceUrl(clipPreview.materialId)}
              controls
              autoPlay
              onLoadedMetadata={(event) => {
                event.currentTarget.currentTime = clipPreview.start
              }}
              onTimeUpdate={(event) => {
                if (event.currentTarget.currentTime >= clipPreview.end) {
                  event.currentTarget.pause()
                }
              }}
              className="max-h-[70vh] w-full rounded-lg bg-black"
            />
          )}
          {clipPreview && (
            <DialogFooter>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const video = clipVideoRef.current
                  if (!video) return
                  video.currentTime = clipPreview.start
                  void video.play()
                }}
              >
                <Play className="h-3.5 w-3.5" />
                {t('auto.job.replayClip')}
              </Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(preview)} onOpenChange={(open) => !open && setPreview(null)}>
        <DialogContent className="max-w-[720px]">
          <DialogHeader>
            <DialogTitle className="flex items-center justify-between gap-2 truncate text-[13px]">
              <span className="truncate">{preview?.file.name}</span>
              {preview && platformMap.get(preview.file.platform)?.ratio === 'v' && (
                <button
                  type="button"
                  onClick={() => setSafeGuide((v) => !v)}
                  className={cn(
                    'mr-5 inline-flex flex-none items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] font-normal transition-colors',
                    safeGuide
                      ? 'border-info bg-info/10 text-info'
                      : 'border-line text-ink-muted hover:border-line-strong',
                  )}
                >
                  <ShieldCheck className="h-3 w-3" />
                  {t('auto.job.safeGuide')}
                </button>
              )}
            </DialogTitle>
          </DialogHeader>
          {preview && (
            <div className="relative mx-auto flex w-full justify-center overflow-hidden rounded-lg bg-black">
              <video
                key={`${job.id}-${preview.index}`}
                src={highlightsApi.autoJobFileUrl(job.id, preview.index)}
                controls
                autoPlay
                className="max-h-[70vh] w-full"
              />
              {safeGuide && platformMap.get(preview.file.platform)?.ratio === 'v' && (
                <div className="pointer-events-none absolute inset-0 mx-auto aspect-[9/16] max-h-[70vh] border border-dashed border-info/50">
                  <div className="absolute bottom-[18%] right-2 top-[35%] w-[14%] rounded border border-dashed border-warn/70 bg-warn/10">
                    <span className="block px-0.5 text-[9px] text-warn">互动区</span>
                  </div>
                  <div className="absolute bottom-0 left-0 right-0 h-[18%] border-t border-dashed border-warn/70 bg-warn/10 px-2 pt-1">
                    <span className="text-[9px] text-warn">底部文案/进度条遮挡区（字幕请避让此区）</span>
                  </div>
                </div>
              )}
            </div>
          )}
          {preview?.file.work_id && (
            <DialogFooter>
              <Button
                size="sm"
                onClick={() => {
                  onPublish(job, preview.file)
                  setPreview(null)
                }}
              >
                <Send className="h-3.5 w-3.5" />
                {t('auto.job.publish')}
              </Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>
    </article>
  )
}
