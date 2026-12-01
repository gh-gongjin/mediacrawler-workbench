import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  FolderOpen,
  Loader2,
  Play,
  RefreshCw,
  Scissors,
  Send,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { highlightsApi } from '@/lib/api'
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
}

function pickDur(pick: HighlightAutoPick | ApplyPick): number {
  return Number((pick as ApplyPick).dur || 0)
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
}: Props) {
  const { t } = useTranslation('highlights')
  const [expanded, setExpanded] = useState(defaultOpen)
  const [draft, setDraft] = useState<ApplyPick[]>([])
  const [targets, setTargets] = useState<string[]>([])
  const [swapRow, setSwapRow] = useState<number | null>(null)
  const [preview, setPreview] = useState<{ file: HighlightAutoFile; index: number } | null>(null)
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

  const signature = job.picks.map((pick) => `${pick.i}:${pickDur(pick)}`).join('|')
  useEffect(() => {
    setDraft(
      job.picks.map((pick) => ({
        material_id: pick.material_id,
        i: pick.i,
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

  const baseline = job.picks.map((pick) => `${pick.i}:${pickDur(pick)}`).join('|')
  const current = draft.map((pick) => `${pick.i}:${pickDur(pick)}`).join('|')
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
              <div className="mt-1.5 space-y-1">
                {draft.map((pick, position) => {
                  const segment = record?.segments.find((item) => item.i === pick.i)
                  const original = job.picks.find((item) => item.i === pick.i)
                  // 分数与入选理由优先取当前分析记录：换过段之后也要显示新段的分数
                  const score = segment
                    ? Math.max(Number(segment.shorts) || 0, Number(segment.comp) || 0)
                    : Number(original?.score) || 0
                  const why = segment?.why || original?.why || ''
                  const full = segment ? Math.max(1, segment.end - segment.start) : pick.dur || 1
                  return (
                    <div
                      key={`${pick.i}-${position}`}
                      data-pick={pick.i}
                      className="rounded-lg border border-line bg-app-surface-2 px-2 py-1.5"
                    >
                      <div className="flex items-center gap-2">
                        <span className="relative h-[30px] w-[52px] flex-none overflow-hidden rounded bg-app-surface-3">
                          <img
                            src={highlightsApi.thumbUrl(pick.material_id, pick.i)}
                            alt=""
                            className="h-full w-full object-cover"
                            loading="lazy"
                          />
                        </span>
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
                              {clock(segment?.start ?? 0)}–{clock(segment?.end ?? 0)}
                            </span>
                            <span className="text-[10.5px] text-ink-faint">
                              {length(pick.dur)} · {t(`kinds.${segment?.kind ?? 'claim'}`)}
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
                      <div className="mt-1 flex items-center gap-1.5 pl-[60px]">
                        <Scissors className="h-3 w-3 text-ink-faint" />
                        <span className="text-[10.5px] text-ink-faint">{t('auto.job.trim')}</span>
                        <input
                          type="range"
                          min={1}
                          max={Math.max(1, Math.round(full))}
                          step={1}
                          value={Math.min(Math.max(1, Math.round(pick.dur)), Math.max(1, Math.round(full)))}
                          onChange={(event) => {
                            const value = Number(event.target.value)
                            setDraft((rows) =>
                              rows.map((row, index) =>
                                index === position ? { ...row, dur: value } : row,
                              ),
                            )
                          }}
                          className="h-1 w-32 accent-ink"
                        />
                        <span className="font-mono text-[10.5px] tabular-nums text-ink-muted">
                          {Math.round(pick.dur)}s / {Math.round(full)}s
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
              <div className="flex items-center justify-between">
                <h3 className="text-[12px] font-semibold text-ink">{t('auto.bundle.title')}</h3>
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
              {job.bundle_meta ? (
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

      <Dialog open={Boolean(preview)} onOpenChange={(open) => !open && setPreview(null)}>
        <DialogContent className="max-w-[720px]">
          <DialogHeader>
            <DialogTitle className="truncate text-[13px]">{preview?.file.name}</DialogTitle>
          </DialogHeader>
          {preview && (
            <video
              key={`${job.id}-${preview.index}`}
              src={highlightsApi.autoJobFileUrl(job.id, preview.index)}
              controls
              autoPlay
              className="max-h-[70vh] w-full rounded-lg bg-black"
            />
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
