import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import type { HighlightSegment } from '@/types/highlights'
import {
  clock,
  overviewScore,
  relativeLevel,
  type OutputKind,
  type OverviewSeg,
} from './utils'

// 已选是绿色，未选必须明显偏灰，否则在缩略图上分不出「选中的」和「分数高的」
const LEVEL_CLASS: Record<1 | 2 | 3 | 4, string> = {
  1: 'bg-ink/[0.13]',
  2: 'bg-ink/[0.24]',
  3: 'bg-ink/[0.36]',
  4: 'bg-ink/[0.52]',
}

export interface OverviewGroup {
  materialId: string
  title: string
  duration: number
  /** 全片每一段（含被筛掉的），见 utils.overviewSegments */
  segments: OverviewSeg[]
}

interface Props {
  groups: OverviewGroup[]
  picked: Set<string>
  visible: Set<string>
  kind: OutputKind
  onToggle: (segment: HighlightSegment) => void
  onClear: () => void
}

export function SegmentOverview({ groups, picked, visible, kind, onToggle, onClear }: Props) {
  const { t } = useTranslation('highlights')
  const all = groups.flatMap((group) => group.segments)
  // 只统计入选段：被筛掉的段既不能选，也不该算进「已选 / 可选」
  const keptSegments = all.filter((segment) => segment.keep)
  const pickedSegments = keptSegments
    .filter((segment) => picked.has(segment.key))
    .sort((left, right) => left.start - right.start)
  // 分档按候选池算：跨素材时各片分数区间不一样，分开算就没有可比性
  const scores = keptSegments.map((segment) => overviewScore(segment, kind))
  const lo = scores.length ? Math.min(...scores) : 0
  const hi = scores.length ? Math.max(...scores) : 10
  const multi = groups.length > 1

  return (
    <div className="flex-none border-b border-line px-3.5 pb-2 pt-3">
      <div className="mb-1.5 flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5 text-[11.5px] text-ink-muted">
        <span>
          {multi ? (
            t('overview.leadMulti', { count: groups.length })
          ) : (
            <>
              {t('overview.lead')} <b className="font-semibold text-ink-secondary">{clock(groups[0]?.duration ?? 0)}</b>
            </>
          )}
        </span>
        <span className="text-ink-faint">·</span>
        <span>{t('overview.sliced', { count: all.length })}</span>
        {/* 老记录没有筛选过，全片每段都是候选，这时候说「选出 N 段」等于复述上一句 */}
        {keptSegments.length < all.length && (
          <>
            <span className="text-ink-faint">·</span>
            <b className="font-semibold text-ink-secondary">
              {t('overview.kept', { count: keptSegments.length })}
            </b>
          </>
        )}
        <span className="text-ink-faint">·</span>
        <span>{t('overview.picked', { count: pickedSegments.length })}</span>
      </div>

      <div className="flex flex-col gap-[3px]">
        {groups.map((group, groupIndex) => {
          const ticks = [0, 0.25, 0.5, 0.75, 1].map((ratio) => clock(group.duration * ratio))
          return (
            <div key={group.materialId}>
              <div className="flex items-stretch gap-1.5">
                {multi && (
                  <span
                    className="w-[54px] flex-none truncate text-[10px] leading-[26px] text-ink-faint"
                    title={group.title}
                  >
                    {groupIndex + 1}. {group.title || group.materialId}
                  </span>
                )}
                <div className="flex h-[26px] flex-1 items-stretch gap-0.5">
                  {group.segments.map((segment) => {
                    const isPicked = picked.has(segment.key)
                    return (
                      <button
                        key={segment.key}
                        type="button"
                        data-ov-seg={segment.key}
                        data-ov-keep={segment.keep ? '1' : '0'}
                        disabled={!segment.keep}
                        onClick={() => {
                          if (segment.segment) onToggle(segment.segment)
                        }}
                        title={
                          segment.keep
                            ? `${clock(segment.start)}–${clock(segment.end)} · ${overviewScore(segment, kind).toFixed(1)}`
                            : `${clock(segment.start)}–${clock(segment.end)} · ${t('overview.dropped')}`
                        }
                        aria-label={`${clock(segment.start)} ${segment.keep ? '' : t('overview.dropped')}`}
                        aria-pressed={isPicked}
                        style={{
                          flexGrow: Math.max(1, segment.dur),
                          opacity: segment.keep && !visible.has(segment.key) ? 0.14 : 1,
                        }}
                        className={cn(
                          'min-w-[3px] rounded-[2px]',
                          segment.keep && 'transition-transform hover:scale-y-110',
                          // 被筛掉的段只留一条极淡的底，读起来是「这里没有高光」
                          isPicked
                            ? 'bg-good'
                            : segment.keep
                              ? LEVEL_CLASS[relativeLevel(overviewScore(segment, kind), lo, hi)]
                              : 'bg-ink/[0.07]',
                        )}
                      />
                    )
                  })}
                </div>
              </div>
              {!multi && (
                <div className="mt-1 flex justify-between font-mono text-[10px] text-ink-faint">
                  {ticks.map((tick, index) => (
                    <span key={index}>{tick}</span>
                  ))}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {multi && (
        <div className="mt-1 flex justify-between font-mono text-[10px] text-ink-faint">
          <span>00:00</span>
          <span>{t('overview.perTrack')}</span>
        </div>
      )}

      {pickedSegments.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1 border-t border-dashed border-line pt-2">
          <span className="mr-0.5 text-[10.5px] text-ink-faint">{t('overview.pickedLabel')}</span>
          {pickedSegments.map((segment) => {
            const groupIndex = groups.findIndex(
              (group) => group.materialId === (segment.segment?.materialId ?? ''),
            )
            return (
              <button
                key={segment.key}
                type="button"
                onClick={() => {
                  if (segment.segment) onToggle(segment.segment)
                }}
                title={segment.segment?.first}
                className="rounded border border-good/25 bg-good-soft px-1.5 py-0.5 font-mono text-[10px] text-good hover:bg-good hover:text-app-surface"
              >
                {multi ? `${groupIndex + 1}·` : ''}
                {clock(segment.start)} · {Math.round(segment.dur)}s
              </button>
            )
          })}
          <button
            type="button"
            onClick={onClear}
            className="ml-auto text-[10.5px] text-ink-faint hover:text-bad"
          >
            {t('overview.clear')}
          </button>
        </div>
      )}
    </div>
  )
}
