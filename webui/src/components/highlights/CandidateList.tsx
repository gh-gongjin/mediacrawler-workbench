import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import type { HighlightKind, HighlightSegment } from '@/types/highlights'
import { highlightsApi } from '@/lib/api'
import {
  KIND_ORDER,
  SCORE_STEPS,
  clock,
  emptyFilter,
  gapForSegment,
  segKey,
  segScore,
  type DurBucket,
  type OutputKind,
  type SegFilter,
} from './utils'

const KIND_CLASS: Record<HighlightKind, string> = {
  claim: 'bg-warn-soft text-warn',
  method: 'bg-info-soft text-info',
  conclusion: 'bg-good-soft text-good',
  story: 'bg-app-surface-3 text-ink-muted',
  transition: 'bg-app-surface-3 text-ink-faint',
  action: 'bg-bad-soft text-bad',
}

const DIMS: { key: 'hook' | 'insight' | 'emotion' | 'standalone' }[] = [
  { key: 'hook' },
  { key: 'insight' },
  { key: 'emotion' },
  { key: 'standalone' },
]

const DUR_OPTIONS: DurBucket[] = ['any', 's', 'm', 'l']

interface Props {
  /** 已按当前口径排好序的候选 */
  ordered: HighlightSegment[]
  /** 筛后可见的段键 */
  visible: Set<string>
  picked: Set<string>
  filter: SegFilter
  kind: OutputKind
  budget: number
  hiddenPickedCount: number
  note: string
  pickAllLabel: string
  pickAllDisabled: boolean
  /** 候选池里出现的素材（跨素材时用来做来源筛选与徽标序号） */
  sources: { materialId: string; title: string }[]
  onFilter: (filter: SegFilter) => void
  onToggle: (segment: HighlightSegment) => void
  onPickAll: () => void
}

export function CandidateList({
  ordered,
  visible,
  picked,
  filter,
  kind,
  hiddenPickedCount,
  note,
  pickAllLabel,
  pickAllDisabled,
  sources,
  onFilter,
  onToggle,
  onPickAll,
}: Props) {
  const { t } = useTranslation('highlights')
  const [menu, setMenu] = useState<'kind' | 'dur' | 'src' | null>(null)
  const barRef = useRef<HTMLDivElement>(null)

  // 弹层只在点自己时开；点空白处与 Esc 都要收起来
  useEffect(() => {
    if (!menu) return
    const onDown = (event: MouseEvent) => {
      if (!barRef.current?.contains(event.target as Node)) setMenu(null)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMenu(null)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [menu])

  const toggleKind = (value: HighlightKind) => {
    const next = new Set(filter.kinds)
    if (next.has(value)) {
      // 最后一项不可取消：否则会出现「一段都不显示」的死状态
      if (next.size === 1) return
      next.delete(value)
    } else {
      next.add(value)
    }
    onFilter({ ...filter, kinds: next })
  }

  const toggleSource = (materialId: string) => {
    const next = new Set(filter.srcs)
    if (next.has(materialId)) next.delete(materialId)
    else next.add(materialId)
    // 空集等于「全部」；手动把最后一条也取消时直接回到全部，别留个空结果
    onFilter({ ...filter, srcs: next.size === sources.length ? new Set() : next })
  }

  const shown = ordered.filter((segment) => visible.has(segKey(segment)))
  const kindActive = filter.kinds.size !== KIND_ORDER.length
  const durActive = filter.dur !== 'any'
  const srcActive = filter.srcs.size > 0
  const durLabel = durActive ? t(`durations.${filter.dur}`) : t('filter.duration')
  const multi = sources.length > 1

  return (
    <>
      <div
        ref={barRef}
        className="flex flex-none flex-wrap items-center gap-1.5 border-b border-line bg-app-surface-2 px-3.5 py-[7px]"
      >
        <span className="mr-0.5 text-[10.5px] text-ink-faint">{t('filter.label')}</span>

        <div className="flex gap-0.5 rounded-[7px] bg-app-surface-3 p-0.5">
          {SCORE_STEPS.map((step) => (
            <button
              key={step}
              type="button"
              onClick={() => onFilter({ ...filter, min: step })}
              className={cn(
                'h-[21px] rounded-[5px] px-1.5 font-mono text-[11px] tabular-nums transition-colors',
                filter.min === step
                  ? 'bg-app-surface font-bold text-ink shadow-sm'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              {step === 0 ? t('filter.any') : `≥${step.toFixed(1)}`}
            </button>
          ))}
        </div>

        <div className="relative">
          <button
            type="button"
            onClick={() => setMenu(menu === 'kind' ? null : 'kind')}
            aria-expanded={menu === 'kind'}
            className={cn(
              'flex h-6 items-center gap-1 rounded-md border px-1.5 text-[10.5px] transition-colors',
              kindActive
                ? 'border-ink font-semibold text-ink'
                : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
            )}
          >
            {kindActive ? `${t('filter.kind')} ${filter.kinds.size}` : t('filter.kind')}
            <ChevronDown className="h-2.5 w-2.5 text-ink-faint" />
          </button>
          {menu === 'kind' && (
            <div className="absolute left-0 top-[calc(100%+4px)] z-20 min-w-[138px] rounded-[9px] border border-line bg-app-surface p-1 shadow-lg">
              {KIND_ORDER.map((value) => {
                const on = filter.kinds.has(value)
                return (
                  <button
                    key={value}
                    type="button"
                    onClick={() => toggleKind(value)}
                    className="flex w-full items-center gap-1.5 rounded-md px-1.5 py-[5px] text-left text-[11.5px] text-ink-secondary hover:bg-app-surface-2"
                  >
                    <span
                      className={cn(
                        'flex h-[13px] w-[13px] flex-none items-center justify-center rounded-[3px] border-[1.5px]',
                        on ? 'border-ink bg-ink text-app-surface' : 'border-line-strong text-transparent',
                      )}
                    >
                      <Check className="h-2 w-2" />
                    </span>
                    {t(`kinds.${value}`)}
                    <span className="ml-auto font-mono text-[10px] text-ink-faint">
                      {ordered.filter((segment) => segment.kind === value).length}
                    </span>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        <div className="relative">
          <button
            type="button"
            onClick={() => setMenu(menu === 'dur' ? null : 'dur')}
            aria-expanded={menu === 'dur'}
            className={cn(
              'flex h-6 items-center gap-1 rounded-md border px-1.5 text-[10.5px] transition-colors',
              durActive
                ? 'border-ink font-semibold text-ink'
                : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
            )}
          >
            {durLabel}
            <ChevronDown className="h-2.5 w-2.5 text-ink-faint" />
          </button>
          {menu === 'dur' && (
            <div className="absolute left-0 top-[calc(100%+4px)] z-20 min-w-[120px] rounded-[9px] border border-line bg-app-surface p-1 shadow-lg">
              {DUR_OPTIONS.map((value) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => {
                    onFilter({ ...filter, dur: value })
                    setMenu(null)
                  }}
                  className="flex w-full items-center gap-1.5 rounded-md px-1.5 py-[5px] text-left text-[11.5px] text-ink-secondary hover:bg-app-surface-2"
                >
                  <span
                    className={cn(
                      'flex h-[13px] w-[13px] flex-none items-center justify-center rounded-[3px] border-[1.5px]',
                      filter.dur === value
                        ? 'border-ink bg-ink text-app-surface'
                        : 'border-line-strong text-transparent',
                    )}
                  >
                    <Check className="h-2 w-2" />
                  </span>
                  {t(`durations.${value}`)}
                </button>
              ))}
            </div>
          )}
        </div>

        {multi && (
          <div className="relative">
            <button
              type="button"
              onClick={() => setMenu(menu === 'src' ? null : 'src')}
              aria-expanded={menu === 'src'}
              className={cn(
                'flex h-6 max-w-[136px] items-center gap-1 rounded-md border px-1.5 text-[10.5px] transition-colors',
                srcActive
                  ? 'border-ink font-semibold text-ink'
                  : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
              )}
            >
              <span className="truncate">
                {srcActive ? t('filter.srcCount', { count: filter.srcs.size }) : t('filter.source')}
              </span>
              <ChevronDown className="h-2.5 w-2.5 flex-none text-ink-faint" />
            </button>
            {menu === 'src' && (
              <div className="absolute left-0 top-[calc(100%+4px)] z-20 min-w-[190px] rounded-[9px] border border-line bg-app-surface p-1 shadow-lg">
                {sources.map((source, index) => {
                  const on = filter.srcs.size === 0 || filter.srcs.has(source.materialId)
                  return (
                    <button
                      key={source.materialId}
                      type="button"
                      onClick={() => toggleSource(source.materialId)}
                      className="flex w-full items-center gap-1.5 rounded-md px-1.5 py-[5px] text-left text-[11.5px] text-ink-secondary hover:bg-app-surface-2"
                    >
                      <span
                        className={cn(
                          'flex h-[13px] w-[13px] flex-none items-center justify-center rounded-[3px] border-[1.5px]',
                          on ? 'border-ink bg-ink text-app-surface' : 'border-line-strong text-transparent',
                        )}
                      >
                        <Check className="h-2 w-2" />
                      </span>
                      <span className="truncate">
                        {index + 1}. {source.title || source.materialId}
                      </span>
                    </button>
                  )
                })}
              </div>
            )}
          </div>
        )}

        <button
          type="button"
          onClick={() => onFilter({ ...filter, onlyPicked: !filter.onlyPicked })}
          aria-pressed={filter.onlyPicked}
          className={cn(
            'h-6 rounded-md border px-2 text-[10.5px] transition-colors',
            filter.onlyPicked
              ? 'border-ink bg-ink font-semibold text-app-surface'
              : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
          )}
        >
          {t('filter.onlyPicked')}
        </button>

        <button
          type="button"
          onClick={onPickAll}
          disabled={pickAllDisabled}
          className="h-6 rounded-md border border-line bg-app-surface px-2 text-[10.5px] text-ink-secondary transition-colors hover:border-line-strong disabled:cursor-not-allowed disabled:opacity-45"
        >
          {pickAllLabel}
        </button>

        <span className="ml-auto flex items-center gap-2">
          {note && (
            <span className="max-w-[330px] truncate text-[10.5px] text-info">{note}</span>
          )}
          {hiddenPickedCount > 0 && (
            <button
              type="button"
              onClick={() => onFilter(emptyFilter())}
              className="whitespace-nowrap text-[10.5px] font-semibold text-warn hover:underline"
            >
              {t('filter.hiddenPicked', { count: hiddenPickedCount })}
            </button>
          )}
          <span className="whitespace-nowrap font-mono text-[10.5px] text-ink-faint">
            {t('filter.count', { shown: shown.length, total: ordered.length })}
          </span>
        </span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {shown.length === 0 ? (
          <div className="px-4 py-7 text-center">
            <b className="mb-1 block text-[12.5px] text-ink">{t('filter.emptyTitle')}</b>
            <p className="mx-auto mb-2.5 max-w-[280px] text-[11.5px] leading-[1.6] text-ink-muted">
              {t('filter.emptyDesc')}
            </p>
            <button
              type="button"
              onClick={() => onFilter(emptyFilter())}
              className="rounded-md border border-line px-2.5 py-1 text-[11.5px] text-ink-secondary hover:border-line-strong"
            >
              {t('filter.reset')}
            </button>
          </div>
        ) : (
          <div className="flex flex-col gap-1.5 p-2.5">
            {shown.map((segment) => (
              <CandidateCard
                key={segKey(segment)}
                segment={segment}
                all={ordered}
                picked={picked.has(segKey(segment))}
                kind={kind}
                hidden={!visible.has(segKey(segment))}
                sourceIndex={sources.findIndex((item) => item.materialId === segment.materialId)}
                multi={multi}
                onToggle={() => onToggle(segment)}
              />
            ))}
          </div>
        )}
      </div>
    </>
  )
}

interface CardProps {
  segment: HighlightSegment
  all: HighlightSegment[]
  picked: boolean
  kind: OutputKind
  hidden: boolean
  sourceIndex: number
  multi: boolean
  onToggle: () => void
}

function CandidateCard({
  segment,
  all,
  picked,
  kind,
  hidden,
  sourceIndex,
  multi,
  onToggle,
}: CardProps) {
  const { t } = useTranslation('highlights')
  const gap = gapForSegment(all, segment)
  const score = segScore(segment, kind)
  const hiddenByFilter = hidden && picked

  return (
    <div
      data-seg={segKey(segment)}
      role="button"
      tabIndex={0}
      onClick={onToggle}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onToggle()
        }
      }}
      aria-pressed={picked}
      className={cn(
        'flex cursor-pointer gap-2.5 rounded-[10px] border bg-app-surface p-1.5 transition-colors',
        picked ? 'border-ink bg-app-surface-2' : 'border-line hover:border-line-strong hover:bg-app-surface-2',
      )}
      style={hiddenByFilter ? { opacity: 0.55 } : undefined}
    >
      <button
        type="button"
        onClick={(event) => {
          event.stopPropagation()
          onToggle()
        }}
        tabIndex={-1}
        aria-hidden="true"
        className={cn(
          'mt-0.5 flex h-[15px] w-[15px] flex-none items-center justify-center rounded-[4px] border-[1.5px]',
          picked ? 'border-ink bg-ink text-app-surface' : 'border-line-strong bg-app-surface text-transparent',
        )}
      >
        <Check className="h-2.5 w-2.5" />
      </button>

      <div className="relative h-[47px] w-[84px] flex-none overflow-hidden rounded-md bg-app-surface-3">
        {segment.thumb ? (
          <img
            src={highlightsApi.thumbUrl(segment.materialId ?? '', segment.i)}
            alt=""
            className="h-full w-full object-cover"
            loading="lazy"
          />
        ) : null}
        <em className="absolute bottom-0.5 right-0.5 rounded-sm bg-black/60 px-1 py-px font-mono text-[9.5px] not-italic text-white">
          {Math.round(segment.dur)}s
        </em>
        {multi && (
          <span
            className="absolute left-0.5 top-0.5 rounded-sm bg-black/65 px-1 py-px font-mono text-[9px] font-semibold text-white"
            title={segment.materialTitle}
          >
            S{sourceIndex + 1}
          </span>
        )}
      </div>

      <div className="flex min-w-0 flex-1 flex-col gap-[3px]">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className="flex-none font-mono text-[10.5px] text-ink-muted">{clock(segment.start)}</span>
          <span
            className={cn(
              'flex-none rounded-[3px] px-1 py-px text-[9.5px] font-semibold',
              KIND_CLASS[segment.kind],
            )}
          >
            {t(`kinds.${segment.kind}`)}
          </span>
          {segment.risky && (
            <span
              title={t('dims.standalone')}
              className="flex-none rounded-[3px] bg-bad-soft px-1 py-px text-[9.5px] font-semibold text-bad"
            >
              {t('dims.risky')}
            </span>
          )}
          <span
            className={cn(
              'ml-auto flex-none rounded-[3px] px-1 py-px font-mono text-[9.5px]',
              gap.kind === 'first'
                ? 'text-ink-muted'
                : gap.kind === 'jump'
                  ? 'bg-warn-soft font-semibold text-warn'
                  : gap.kind === 'switch'
                    ? 'bg-info-soft font-semibold text-info'
                    : 'bg-app-surface-3 text-ink-faint',
            )}
            title={
              gap.kind === 'jump'
                ? t('gap.jumpTip', { sec: gap.seconds })
                : gap.kind === 'switch'
                  ? t('gap.switchTip')
                  : undefined
            }
          >
            {gap.kind === 'first'
              ? t('gap.first')
              : gap.kind === 'jump'
                ? t('gap.jump', { sec: gap.seconds })
                : gap.kind === 'switch'
                  ? t('gap.switch')
                  : `+${gap.seconds}s`}
          </span>
        </div>

        <div className="truncate text-[12.5px] leading-[1.4] text-ink">
          {segment.first || t(`kinds.${segment.kind}`)}
        </div>
        <div className="truncate text-[11px] leading-[1.4] text-ink-muted">{segment.why}</div>

        <div className="flex gap-2 pt-px">
          {segment.kind === 'action' ? (
            <div className="flex w-[40px] flex-col gap-[2px]">
              <span className="text-[9px] text-ink-faint">{t('dims.sound')}</span>
              <i className="relative block h-[3px] rounded-full bg-ink/20">
                <b
                  className={cn(
                    'absolute inset-y-0 left-0 rounded-full',
                    !segment.sound ? 'bg-ink-secondary' : segment.sound >= 7 ? 'bg-bad' : 'bg-ink-secondary',
                  )}
                  style={{ width: `${Math.min(100, Math.max(0, (segment.sound ?? 0) * 10))}%` }}
                />
              </i>
            </div>
          ) : (
            DIMS.map((dim) => {
              const value = segment[dim.key]
              return (
                <div key={dim.key} className="flex w-[40px] flex-col gap-[2px]">
                  <span className="text-[9px] text-ink-faint">{t(`dims.${dim.key}`)}</span>
                  <i className="relative block h-[3px] rounded-full bg-ink/20">
                    <b
                      className={cn(
                        'absolute inset-y-0 left-0 rounded-full',
                        value < 4 ? 'bg-bad' : value >= 7 ? 'bg-good' : 'bg-ink-secondary',
                      )}
                      style={{ width: `${Math.min(100, Math.max(0, value * 10))}%` }}
                    />
                  </i>
                </div>
              )
            })
          )}
        </div>
      </div>

      <div className="flex flex-none flex-col items-end gap-px">
        <b className="font-mono text-[15px] font-bold leading-none text-ink">{score.toFixed(1)}</b>
        <span className="text-[9px] text-ink-faint">
          {kind === 'comp' ? t('settings.scoreComp') : t('settings.scoreClips')}
        </span>
      </div>
    </div>
  )
}
