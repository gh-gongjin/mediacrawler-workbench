import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import type { MouseEvent as ReactMouseEvent } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  ExternalLink,
  Eye,
  Gauge,
  Info,
  LineChart,
  Loader2,
  MousePointerClick,
  RefreshCw,
  Search,
  Sparkles,
  Timer,
  TrendingUp,
  Users,
  Youtube,
  Zap,
} from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import {
  formatRetentionClock,
  nearestRetentionPoint,
  retentionYPercent,
  usableRetentionPoints,
} from '@/components/youtubeinsights/retentionChart'
import { filterAndSortVideos, type InsightSortKey } from '@/components/youtubeinsights/videoList'
import {
  useYtInsightsOverview,
  useYtInsightsReport,
  useYtInsightsStatus,
  useYtInsightsSync,
  useYtRetention,
} from '@/hooks/useYoutubeInsights'
import { getApiErrorCode, getApiErrorDetail, getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import { publishApi } from '@/lib/api'
import type {
  YtDailyPoint,
  YtPattern,
  YtRetention,
  YtRetentionPoint,
  YtVideoInsight,
} from '@/types/youtubeInsights'

const RANGES = [28, 90, 180, 365] as const

const PLATFORM_TABS = [
  { id: 'yt', key: 'platform.yt', logo: 'YT', color: '#ff0033' },
  { id: 'dy', key: 'platform.dy', logo: '抖', color: '#161823' },
  { id: 'bili', key: 'platform.bili', logo: 'B', color: '#fb7299' },
  { id: 'xhs', key: 'platform.xhs', logo: '红', color: '#ff2442' },
] as const

type PlatformTabId = (typeof PLATFORM_TABS)[number]['id']

function fmtInt(value: number | undefined): string {
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(value || 0)
}

function fmtPct(value: number | undefined, digits = 1): string {
  return `${(value || 0).toFixed(digits)}%`
}

function reachInt(value: number | undefined, available: boolean): string {
  return available ? fmtInt(value) : '—'
}

function reachPct(value: number | undefined, available: boolean, digits = 1): string {
  return available ? fmtPct(value, digits) : '—'
}

function fmtDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds || 0))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

function fmtDate(value: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleDateString()
}

function fmtSync(value: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}

function MiniLine({
  points,
  accessor,
  color,
  label,
  formatValue = fmtInt,
}: {
  points: YtDailyPoint[]
  accessor: (point: YtDailyPoint) => number
  color: string
  label?: string
  formatValue?: (value: number) => string
}) {
  const [active, setActive] = useState<number | null>(null)
  const data = points.map(accessor)
  if (data.length < 2) {
    return <div className="h-full min-h-24 rounded-md bg-app-surface-2" />
  }
  const low = Math.min(...data)
  const high = Math.max(...data)
  const span = high - low || Math.max(high, 1)
  const coords = data
    .map((value, index) => {
      const x = (index / (data.length - 1)) * 100
      const y = 92 - ((value - low) / span) * 84
      return `${x.toFixed(2)},${y.toFixed(2)}`
    })
    .join(' ')
  const activeIndex = active !== null && active < data.length ? active : null
  const activeX = activeIndex === null ? 0 : (activeIndex / (data.length - 1)) * 100
  const activeY = activeIndex === null ? 0 : 92 - ((data[activeIndex] - low) / span) * 84
  const tooltipBelow = activeY < 28
  return (
    <div
      className="relative h-full min-h-24 w-full"
      onMouseLeave={() => setActive(null)}
    >
      <span className="absolute left-0 top-0 font-mono text-[9px] text-ink-faint">{fmtInt(high)}</span>
      <span className="absolute bottom-0 left-0 font-mono text-[9px] text-ink-faint">{fmtInt(low)}</span>
      <div className="absolute inset-y-2 left-7 right-0">
        <svg
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          className="h-full w-full"
          role="img"
          aria-label={label || '趋势图'}
        >
          {[8, 36, 64, 92].map((y) => (
            <line
              key={y}
              x1="0"
              y1={y}
              x2="100"
              y2={y}
              stroke="currentColor"
              strokeWidth="1"
              opacity="0.12"
              vectorEffect="non-scaling-stroke"
            />
          ))}
          <polygon
            points={`0,100 ${coords} 100,100`}
            fill={color}
            opacity="0.09"
          />
          <polyline
            points={coords}
            fill="none"
            stroke={color}
            strokeWidth="1.6"
            vectorEffect="non-scaling-stroke"
          />
          {activeIndex !== null && (
            <line
              x1={activeX}
              y1="0"
              x2={activeX}
              y2="100"
              stroke={color}
              strokeWidth="1"
              opacity="0.35"
              vectorEffect="non-scaling-stroke"
            />
          )}
          {data.map((_, index) => {
            const x = (index / (data.length - 1)) * 100
            const half = 50 / (data.length - 1)
            const start = Math.max(0, x - half)
            const end = Math.min(100, x + half)
            return (
              <rect
                key={index}
                x={start}
                y="0"
                width={end - start}
                height="100"
                fill="transparent"
                pointerEvents="all"
                onMouseEnter={() => setActive(index)}
              />
            )
          })}
        </svg>
        {activeIndex !== null && (
          <>
            <span
              className="pointer-events-none absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-app-surface"
              style={{ left: `${activeX}%`, top: `${activeY}%`, backgroundColor: color }}
            />
            <div
              className="pointer-events-none absolute z-10 whitespace-nowrap rounded-md border border-line bg-app-surface px-2.5 py-1.5 text-[10px] shadow-md"
              style={{
                left: `${activeX}%`,
                top: `${activeY}%`,
                transform: `translate(${activeX < 8 ? '0%' : activeX > 92 ? '-100%' : '-50%'}, ${tooltipBelow ? '10px' : 'calc(-100% - 10px)'})`,
              }}
            >
              <div className="font-mono text-ink-faint">{points[activeIndex]?.day || ''}</div>
              <div className="mt-0.5 text-ink">
                {label ? `${label} ` : ''}
                <b className="font-mono font-semibold">{formatValue(data[activeIndex])}</b>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function FunnelBar({
  label,
  value,
  width,
  locked,
}: {
  label: string
  value: string
  width: number
  locked?: boolean
}) {
  return (
    <div className="mt-2.5 flex items-center gap-2.5">
      <span className={cn('w-[76px] flex-none text-[11px]', locked ? 'text-ink-faint' : 'text-ink-secondary')}>{label}</span>
      {locked ? (
        <div className="h-2.5 flex-1 rounded-full border border-dashed border-line-strong bg-[repeating-linear-gradient(135deg,#fafaff,#fafaff_6px,#f4f4fb_6px,#f4f4fb_12px)]" />
      ) : (
        <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-app-surface-3">
          <div
            className="h-full rounded-full bg-gradient-to-r from-violet-600 to-violet-400 transition-[width] duration-500"
            style={{ width: `${Math.max(2, Math.min(100, width))}%` }}
          />
        </div>
      )}
      <span
        className={cn(
          'w-[54px] flex-none text-right font-mono text-[11.5px] font-semibold',
          locked ? 'text-ink-faint' : 'text-ink',
        )}
      >
        {value}
      </span>
    </div>
  )
}

function KpiCard({
  icon: Icon,
  label,
  value,
  hint,
  accent,
  locked,
  action,
}: {
  icon: typeof Eye
  label: string
  value: string
  hint?: string
  accent?: string
  locked?: boolean
  action?: { label: string; onClick: () => void }
}) {
  return (
    <div
      className={cn(
        'rounded-lg border bg-app-surface p-3',
        locked ? 'border-dashed border-line-strong bg-app-surface-2/60' : 'border-line',
      )}
    >
      <div className="flex items-center gap-1.5 text-[10.5px] text-ink-faint">
        <Icon className="h-3.5 w-3.5" />
        {label}
      </div>
      <div
        className={cn(
          'mt-1.5 font-mono text-[19px] font-semibold leading-none',
          locked ? 'text-ink-faint' : cn('text-ink', accent),
        )}
      >
        {value}
      </div>
      {(hint || action) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px] text-ink-faint">
          {hint && <span className="truncate">{hint}</span>}
          {action && (
            <button type="button" onClick={action.onClick} className="font-semibold text-violet-600 hover:underline dark:text-violet-400">
              {action.label}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

function RetentionChart({
  points,
  duration,
  t,
}: {
  points: YtRetentionPoint[]
  duration?: number
  t: TFunction
}) {
  const [hovered, setHovered] = useState<YtRetentionPoint | null>(null)
  const usable = useMemo(() => usableRetentionPoints(points), [points])
  if (!usable.length) {
    return <p className="text-[11px] text-ink-faint">{t('detail.retentionEmpty')}</p>
  }
  const coords = usable
    .map((point) => `${(point.ratio * 100).toFixed(2)},${retentionYPercent(point.audience).toFixed(2)}`)
    .join(' ')
  const hoveredY = hovered ? retentionYPercent(hovered.audience) : 0
  const tipLeft = hovered ? Math.min(0.86, Math.max(0.14, hovered.ratio)) * 100 : 0
  const tipBelow = hoveredY <= 34
  const tipPosition =
    duration && duration > 0
      ? t('detail.hoverAt', {
          position: formatRetentionClock(hovered ? hovered.ratio * duration : 0),
          duration: formatRetentionClock(duration),
        })
      : t('detail.hoverProgress', { percent: hovered ? Math.round(hovered.ratio * 100) : 0 })

  const handleMove = (event: ReactMouseEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    if (!rect.width) return
    const point = nearestRetentionPoint(usable, (event.clientX - rect.left) / rect.width)
    setHovered((current) => (current === point ? current : point))
  }

  return (
    <div>
      <div className="relative h-36">
        <span className="absolute left-0 top-0 font-mono text-[9px] text-ink-faint">100%</span>
        <span className="absolute left-0 top-1/2 -translate-y-1/2 font-mono text-[9px] text-ink-faint">50%</span>
        <span className="absolute bottom-0 left-0 font-mono text-[9px] text-ink-faint">0%</span>
        <div
          className="absolute inset-y-2 left-8 right-1 cursor-crosshair"
          onMouseMove={handleMove}
          onMouseLeave={() => setHovered(null)}
        >
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="h-full w-full">
            {[8, 50, 92].map((y) => (
              <line
                key={y}
                x1="0"
                y1={y}
                x2="100"
                y2={y}
                stroke="currentColor"
                strokeWidth="1"
                opacity="0.12"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            <polygon points={`0,100 ${coords} 100,100`} fill="#8b5cf6" opacity="0.09" />
            <polyline points={coords} fill="none" stroke="#8b5cf6" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
          </svg>
          {hovered && (
            <>
              <div
                className="pointer-events-none absolute inset-y-0 w-px bg-violet-500/40"
                style={{ left: `${hovered.ratio * 100}%` }}
              />
              <div
                className="pointer-events-none absolute h-1.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-violet-500 ring-2 ring-app-surface"
                style={{ left: `${hovered.ratio * 100}%`, top: `${hoveredY}%` }}
              />
              <div
                className="pointer-events-none absolute z-10 whitespace-nowrap rounded-md border border-line bg-app-surface px-2 py-1.5 shadow-lg"
                style={{
                  left: `${tipLeft}%`,
                  top: `${hoveredY}%`,
                  transform: tipBelow
                    ? 'translate(-50%, 10px)'
                    : 'translate(-50%, calc(-100% - 10px))',
                }}
              >
                <div className="font-mono text-[10px] text-ink-faint">{tipPosition}</div>
                <div className="mt-0.5 text-[11px] font-semibold text-ink">
                  {t('detail.hoverAudience', { percent: hovered.audience.toFixed(1) })}
                </div>
              </div>
            </>
          )}
        </div>
        <div className="absolute -bottom-5 left-8 right-1 flex justify-between font-mono text-[9px] text-ink-faint">
          <span>0%</span>
          <span>25%</span>
          <span>50%</span>
          <span>75%</span>
          <span>100%</span>
        </div>
      </div>
      <div className="mt-7 flex justify-between text-[10px] text-ink-faint">
        <span>{t('detail.start')}</span>
        <span>{t('detail.end')}</span>
      </div>
    </div>
  )
}

function VideoRow({
  video,
  active,
  onSelect,
  t,
  reachAvailable,
}: {
  video: YtVideoInsight
  active: boolean
  onSelect: () => void
  t: TFunction
  reachAvailable: boolean
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        'grid w-full grid-cols-[minmax(0,1fr)_64px_56px_56px_56px_72px_20px] items-center gap-2 border-b border-line px-2.5 py-2 text-left transition-colors last:border-b-0',
        active ? 'bg-app-surface-3' : 'hover:bg-app-surface-2',
      )}
    >
      <div className="flex min-w-0 items-center gap-2">
        <span className="relative h-8 w-14 shrink-0 overflow-hidden rounded bg-app-surface-3">
          {video.thumbnail ? (
            <img src={video.thumbnail} alt="" className="h-full w-full object-cover" loading="lazy" />
          ) : (
            <Youtube className="absolute left-1/2 top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 text-ink-faint" />
          )}
        </span>
        <span className="min-w-0">
          <span className={cn('block truncate text-[11.5px] font-medium', active ? 'text-violet-600 dark:text-violet-400' : 'text-ink')}>
            {video.title || video.video_id}
          </span>
          <span className="mt-0.5 block text-[9.5px] text-ink-faint">
            {fmtDate(video.published_at)} · {fmtDuration(video.duration_sec)}
          </span>
        </span>
      </div>
      <span className="text-right font-mono text-[11.5px] text-ink">{fmtInt(video.views)}</span>
      <span className="text-right font-mono text-[11.5px] text-ink-secondary">{reachPct(video.ctr, reachAvailable)}</span>
      <span className="text-right font-mono text-[11.5px] text-ink-secondary">{fmtPct(video.avg_percentage)}</span>
      <span className="text-right font-mono text-[11.5px] text-ink-secondary">{fmtPct(video.engagement_rate)}</span>
      <span className="flex justify-end">
        <span
          className={cn(
            'inline-flex max-w-full items-center truncate rounded-full px-1.5 py-0.5 text-[9.5px] font-medium',
            video.verdict === 'winner'
              ? 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400'
              : video.verdict === 'packaging_weak'
                ? 'bg-amber-500/12 text-amber-700 dark:text-amber-400'
                : video.verdict === 'retention_weak'
                  ? 'bg-rose-500/12 text-rose-600 dark:text-rose-400'
                  : video.verdict === 'both_weak'
                    ? 'bg-rose-500/15 text-rose-700 dark:text-rose-400'
                    : 'bg-app-surface-3 text-ink-muted',
          )}
        >
          {t(`verdict.${video.verdict || 'steady'}`)}
        </span>
      </span>
      <ChevronRight
        className={cn('h-3.5 w-3.5 justify-self-end text-ink-faint transition-transform', active && 'rotate-90 text-violet-500')}
      />
    </button>
  )
}

function VideoCheckup({
  video,
  retention,
  t,
  reachAvailable,
}: {
  video: YtVideoInsight
  retention: { data?: YtRetention; isFetching: boolean }
  t: TFunction
  reachAvailable: boolean
}) {
  const metrics = [
    { label: t('detail.impressions'), value: reachInt(video.impressions, reachAvailable), accent: 'text-ink' },
    {
      label: t('detail.ctr'),
      value: reachPct(video.ctr, reachAvailable, 2),
      accent: 'text-sky-600 dark:text-sky-400',
    },
    { label: t('detail.retention'), value: fmtPct(video.avg_percentage), accent: 'text-violet-600 dark:text-violet-400' },
    { label: t('detail.avgDuration'), value: fmtDuration(video.avg_duration), accent: 'text-ink' },
    { label: t('detail.plays'), value: fmtInt(video.views), accent: 'text-ink' },
    { label: t('detail.engagement'), value: fmtPct(video.engagement_rate), accent: 'text-ink' },
  ]
  return (
    <div
      data-video-checkup={video.video_id}
      className="border-b border-line bg-app-surface-2/40 px-3 pb-4 pt-3 last:border-b-0"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[12px] font-semibold text-ink">{t('checkup.title')}</span>
        <a
          href={`https://www.youtube.com/watch?v=${encodeURIComponent(video.video_id)}`}
          target="_blank"
          rel="noreferrer"
          className="inline-flex shrink-0 items-center gap-1 text-[10.5px] text-ink-muted hover:text-ink"
        >
          YouTube <ArrowUpRight className="h-3 w-3" />
        </a>
      </div>
      <div className="mt-2 flex items-start gap-3">
        {video.thumbnail && (
          <img src={video.thumbnail} alt="" className="h-12 w-20 shrink-0 rounded object-cover" />
        )}
        <div className="min-w-0">
          <div className="line-clamp-2 text-[11.5px] font-semibold text-ink">{video.title}</div>
          <p className="mt-0.5 text-[10px] text-ink-faint">
            {fmtDate(video.published_at)} · {t(`verdict.${video.verdict}`)} · {t(`action.${video.action}`)}
          </p>
        </div>
      </div>
      <div className="mt-2.5 grid grid-cols-3 gap-2 sm:grid-cols-6">
        {metrics.map((metric) => (
          <div key={metric.label} className="rounded-md bg-app-surface px-2.5 py-2">
            <div className="text-[9.5px] text-ink-faint">{metric.label}</div>
            <div className={cn('mt-0.5 font-mono text-[13px] font-semibold', metric.accent)}>{metric.value}</div>
          </div>
        ))}
      </div>
      <div className="mt-3 border-t border-line pt-2.5">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-[11px] font-semibold text-ink">{t('detail.retentionCurve')}</h3>
          {retention.isFetching && <Loader2 className="h-3 w-3 animate-spin text-ink-faint" />}
        </div>
        {retention.data?.available ? (
          <RetentionChart points={retention.data.points} duration={video.duration_sec} t={t} />
        ) : (
          <p className="text-[10.5px] text-ink-faint">{retention.data?.note || t('detail.retentionEmpty')}</p>
        )}
      </div>
    </div>
  )
}

function PatternGrid({
  patterns,
  t,
  reachAvailable,
}: {
  patterns: YtPattern[]
  t: TFunction
  reachAvailable: boolean
}) {
  if (!patterns.length) return <p className="text-[11px] text-ink-faint">{t('patterns.empty')}</p>
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {patterns.map((item) => (
        <div key={item.key} className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11.5px] font-medium text-ink">{t(`patterns.${item.key}`)}</span>
            <span className="text-[9.5px] text-ink-faint">{t('patterns.samples', { count: item.samples })}</span>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10.5px] text-ink-muted">
            {reachAvailable && (
              <span>
                CTR <b className="font-mono font-semibold text-ink">{fmtPct(item.ctr)}</b>
              </span>
            )}
            <span>
              {t('patterns.views')} <b className="font-mono font-semibold text-ink">{fmtInt(item.views)}</b>
            </span>
            <span>
              {t('patterns.retention')} <b className="font-mono font-semibold text-ink">{fmtPct(item.retention)}</b>
            </span>
          </div>
          <div
            className={cn(
              'mt-1 text-[10px]',
              ['higher_ctr', 'higher_retention'].includes(item.note)
                ? 'text-emerald-600 dark:text-emerald-400'
                : ['lower_ctr', 'lower_retention'].includes(item.note)
                  ? 'text-rose-600 dark:text-rose-400'
                  : 'text-ink-faint',
            )}
          >
            {t(`patterns.note.${item.note}`)}
          </div>
        </div>
      ))}
    </div>
  )
}

function CapabilityDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('insights')
  const rows = [
    ['YouTube', t('capability.rowYt'), t('capability.rowYtSource')],
    [t('platform.dy'), t('capability.rowDy'), t('capability.rowDySource')],
    [t('platform.bili'), t('capability.rowBili'), t('capability.rowBiliSource')],
    [t('platform.xhs'), t('capability.rowXhs'), t('capability.rowXhsSource')],
    [t('capability.rowPlanned'), t('capability.rowPlannedSource'), t('capability.rowPlannedTail')],
  ]
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] max-w-[560px] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="text-[15px]">{t('capability.title')}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3 text-[12px] leading-6 text-ink-secondary">
          <section>
            <h3 className="text-[12px] font-semibold text-ink">{t('capability.whyTitle')}</h3>
            <p className="mt-1">{t('capability.whyBody')}</p>
          </section>
          <section>
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-[12px] font-semibold text-ink">{t('capability.sourceTitle')}</h3>
              <a
                href="https://console.cloud.google.com/apis/library/youtubereporting.googleapis.com"
                target="_blank"
                rel="noreferrer"
                className="inline-flex shrink-0 items-center gap-1 text-[11px] text-ink-muted hover:text-ink"
              >
                {t('capability.sourceLink')} <ArrowUpRight className="h-3 w-3" />
              </a>
            </div>
            <ul className="mt-1 list-disc space-y-1 pl-5">
              <li>{t('capability.source1')}</li>
              <li>{t('capability.source2')}</li>
              <li>{t('capability.source3')}</li>
              <li>{t('capability.source4')}</li>
            </ul>
          </section>
          <section>
            <h3 className="text-[12px] font-semibold text-ink">{t('capability.afterTitle')}</h3>
            <p className="mt-1">{t('capability.afterBody')}</p>
          </section>
          <section>
            <h3 className="text-[12px] font-semibold text-ink">{t('capability.platformsTitle')}</h3>
            <table className="mt-1 w-full border-collapse text-[11px]">
              <thead>
                <tr>
                  <th className="border-b border-line px-2 py-1.5 text-left text-[10px] font-semibold text-ink-faint">
                    {t('capability.colPlatform')}
                  </th>
                  <th className="border-b border-line px-2 py-1.5 text-left text-[10px] font-semibold text-ink-faint">
                    {t('capability.colDiagnose')}
                  </th>
                  <th className="border-b border-line px-2 py-1.5 text-left text-[10px] font-semibold text-ink-faint">
                    {t('capability.colSource')}
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row[0]}>
                    {row.map((cell, index) => (
                      <td key={index} className="border-b border-line-soft px-2 py-1.5 align-top leading-5">
                        {cell}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <section>
            <h3 className="text-[12px] font-semibold text-ink">{t('capability.boundaryTitle')}</h3>
            <p className="mt-1">{t('capability.boundaryBody')}</p>
          </section>
        </div>
      </DialogContent>
    </Dialog>
  )
}

export function YoutubeInsightsPage({
  onGoSettings,
  onGoHighlights,
}: {
  onGoSettings?: () => void
  onGoHighlights?: () => void
}) {
  const { t, i18n } = useTranslation('insights')
  const [platform, setPlatform] = useState<PlatformTabId>('yt')
  const [days, setDays] = useState<number>(90)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [weakOnly, setWeakOnly] = useState(false)
  const [sortKey, setSortKey] = useState<InsightSortKey>('views')
  const [trendMetric, setTrendMetric] = useState<'views' | 'ctr'>('views')
  const [capabilityOpen, setCapabilityOpen] = useState(false)
  const [authPolling, setAuthPolling] = useState(false)
  const [copied, setCopied] = useState<string | null>(null)
  const worksRef = useRef<HTMLDivElement | null>(null)

  const isYt = platform === 'yt'
  const platformMeta = PLATFORM_TABS.find((item) => item.id === platform) ?? PLATFORM_TABS[0]

  const status = useYtInsightsStatus(authPolling)
  const ready = Boolean(status.data?.authorized && status.data?.analytics_ready)
  const overview = useYtInsightsOverview(days, ready)
  const sync = useYtInsightsSync()
  const report = useYtInsightsReport()
  const retention = useYtRetention(selectedId)

  const data = overview.data
  const reachAvailable = data?.reach_available === true
  // pending = 报表任务已建、首份报表未到；ready 但窗口内无曝光也属「已开通」。
  // 这两种情况都不能再渲染成「去开通」，否则刚启用过的用户会以为开关没生效。
  const reachState = reachAvailable ? 'ready' : data?.reach_state || 'off'
  const reachPending = reachState === 'pending'
  const reachFailed = reachState === 'error'
  const reachReadyEmpty = reachState === 'ready'
  const reachNeedsEnable = reachState === 'off' || reachState === 'api_disabled'
  const videos = useMemo(() => data?.videos ?? [], [data?.videos])
  const visibleVideos = useMemo(
    () => filterAndSortVideos(videos, { query, weakOnly, sortKey }),
    [videos, query, weakOnly, sortKey],
  )
  // 展开的条目被搜索/筛选隐藏时同步收起，避免详情悬在不相关的行下面
  useEffect(() => {
    if (selectedId && !visibleVideos.some((video) => video.video_id === selectedId)) {
      setSelectedId(null)
    }
  }, [visibleVideos, selectedId])

  useEffect(() => {
    if (status.data?.analytics_ready) setAuthPolling(false)
  }, [status.data?.analytics_ready])

  useEffect(() => {
    if (!authPolling) return
    // 用户可能在同意屏关掉窗口；轮询最多等 2 分钟，别无限打状态接口
    const timer = window.setTimeout(() => setAuthPolling(false), 120000)
    return () => window.clearTimeout(timer)
  }, [authPolling])

  useEffect(() => {
    if (!reachAvailable && trendMetric === 'ctr') setTrendMetric('views')
  }, [reachAvailable, trendMetric])

  useEffect(() => {
    report.reset()
    setSelectedId(null)
  }, [days]) // eslint-disable-line react-hooks/exhaustive-deps

  const handleSync = () => {
    sync.reset()
    sync.mutate(
      { days, limit: 180 },
      {
        onSuccess: (result) => {
          toast.success(t('toast.synced', { count: result.videos }))
          if (result.warnings?.length) toast.warning(result.warnings[0])
          void overview.refetch()
          void status.refetch()
        },
        onError: (error) => {
          const message = getApiErrorMessage(error)
          const detail = getApiErrorDetail(error)
          toast.error(message, detail && detail !== message ? { description: detail } : undefined)
        },
      },
    )
  }

  const reachHint = (readyHint: string) =>
    reachAvailable
      ? readyHint
      : reachPending
        ? t('kpi.reachPending')
        : reachFailed
          ? t('kpi.reachFailed')
          : reachReadyEmpty
            ? t('kpi.reachEmpty')
            : t('kpi.reachLocked')
  const reachAction = reachAvailable || reachPending || reachReadyEmpty
    ? undefined
    : reachFailed
      ? { label: t('kpi.retry'), onClick: handleSync }
      : { label: t('kpi.enable'), onClick: () => setCapabilityOpen(true) }

  const handleAuth = async () => {
    try {
      const response = await publishApi.startYoutubeAuth()
      window.open(response.data.auth_url, '_blank', 'noopener,noreferrer')
      setAuthPolling(true)
      toast.info(t('toast.authStarted'))
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const handleReport = () => {
    report.mutate(
      { days, locale: i18n.language || 'zh-CN' },
      {
        onError: (error) => toast.error(error.message),
      },
    )
  }

  const showEvidence = () => {
    setWeakOnly(true)
    toast.info(t('bottleneck.evidenceToast'))
    worksRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const copyTitle = async (title: string) => {
    try {
      await navigator.clipboard.writeText(title)
      setCopied(title)
      toast.success(t('toast.copied'))
      window.setTimeout(() => setCopied(null), 2000)
    } catch {
      toast.error(t('toast.copyFailed'))
    }
  }

  const totals = data?.totals
  const bottleneck = data?.bottleneck
  const reportData = report.data
  const trafficTotal = (data?.traffic || []).reduce((sum, item) => sum + item.views, 0)
  const trafficMax = (data?.traffic || []).reduce((max, item) => Math.max(max, item.views), 1)
  const syncErrorMessage = sync.error ? getApiErrorMessage(sync.error) : ''
  const syncErrorDetail = sync.error ? getApiErrorDetail(sync.error) : ''
  const syncErrorCode = sync.error ? getApiErrorCode(sync.error) : ''
  const syncNeedsAuth = ['analytics_scope_missing', 'youtube_auth_expired', 'youtube_not_authorized'].includes(
    syncErrorCode,
  )
  const syncApiDisabled = syncErrorCode === 'analytics_api_disabled'
  const syncHint = syncApiDisabled
    ? t('sync.apiDisabledHint')
    : syncErrorCode === 'analytics_scope_missing'
      ? t('sync.scopeMissingHint')
      : syncErrorCode === 'youtube_auth_expired' || syncErrorCode === 'youtube_not_authorized'
        ? t('sync.authExpiredHint')
        : syncErrorCode === 'youtube_rate_limited'
          ? t('sync.rateLimitHint')
          : ''

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <header className="flex flex-none flex-wrap items-start justify-between gap-3 px-5 pb-3 pt-5 lg:px-7 lg:pt-6">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('page.title')}</h1>
            <span className="rounded-[5px] border border-violet-500/25 bg-violet-500/10 px-1.5 py-px text-[9.5px] font-semibold tracking-wide text-violet-700 dark:text-violet-300">
              {t('page.tagline')}
            </span>
          </div>
          <p className="mt-1 max-w-2xl text-[11.5px] leading-5 text-ink-muted">{t('page.description')}</p>
        </div>
        {isYt ? (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="text-[10.5px] text-ink-faint">
              {t('page.lastSync')} <b className="font-mono font-normal text-ink-secondary">{fmtSync(status.data?.last_sync || '')}</b>
              {status.data?.data_until ? (
                <span className="ml-2">
                  {t('page.dataUntil')} <b className="font-mono font-normal text-ink-secondary">{status.data.data_until}</b>
                </span>
              ) : null}
            </span>
            <div className="inline-flex overflow-hidden rounded-md border border-line-strong bg-app-surface">
              {RANGES.map((value) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setDays(value)}
                  className={cn(
                    'h-[28px] border-r border-line px-2 text-[11px] transition-colors last:border-r-0',
                    days === value ? 'bg-ink text-app-surface' : 'text-ink-secondary hover:bg-app-surface-2',
                  )}
                >
                  {t('page.rangeDays', { count: value })}
                </button>
              ))}
            </div>
            <Button
              type="button"
              size="sm"
              onClick={handleSync}
              disabled={!ready || sync.isPending}
              className="h-[30px] gap-1 px-2.5 text-[12px]"
            >
              {sync.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
              {sync.isPending ? t('page.syncing') : t('page.sync')}
            </Button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="text-[10.5px] text-ink-faint">{t('page.notConnected')}</span>
            <Button variant="outline" size="sm" className="h-[30px] gap-1 text-[12px]" onClick={onGoSettings}>
              {t('platform.connect')} <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        )}
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="px-5 pt-1 lg:px-7">
          <section className="rounded-xl border border-line bg-app-surface p-2.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="flex items-center gap-0.5 rounded-lg border border-line-soft bg-app-surface-2 p-[3px]">
                {PLATFORM_TABS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setPlatform(item.id)}
                    className={cn(
                      'inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-[11.5px] transition-colors',
                      platform === item.id
                        ? 'border border-line bg-app-surface font-medium text-ink shadow-sm'
                        : 'text-ink-secondary hover:bg-app-surface-3',
                    )}
                  >
                    <span
                      className="flex h-4 w-4 flex-none items-center justify-center rounded-[5px] text-[8.5px] font-bold leading-none text-white"
                      style={{ backgroundColor: item.color }}
                    >
                      {item.logo}
                    </span>
                    {t(item.key)}
                    <span
                      className={cn(
                        'h-1.5 w-1.5 rounded-full',
                        item.id === 'yt' && ready ? 'bg-emerald-500' : 'bg-line-strong',
                      )}
                      aria-hidden
                    />
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => toast.info(t('platform.moreToast'))}
                  className="inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-[11.5px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                >
                  <span className="flex h-4 w-4 flex-none items-center justify-center rounded-[5px] bg-line-strong text-[9px] font-bold leading-none text-app-surface">
                    +
                  </span>
                  {t('platform.more')}
                </button>
              </div>
              {isYt && (status.data?.channel_title || status.data?.account_name) && (
                <button
                  type="button"
                  onClick={onGoSettings}
                  title={t('platform.connect')}
                  className="ml-auto inline-flex min-w-0 items-center gap-2 rounded-lg border border-line bg-app-surface px-2.5 py-1 text-left transition-colors hover:bg-app-surface-2"
                >
                  <span className="flex h-6 w-6 flex-none items-center justify-center rounded-full bg-gradient-to-br from-violet-500 to-indigo-600 text-[10px] font-bold text-white">
                    {(status.data?.channel_title || status.data?.account_name || '?').slice(0, 1)}
                  </span>
                  <span className="min-w-0">
                    <span className="block max-w-[190px] truncate text-[12px] font-semibold leading-4 text-ink">
                      {status.data?.channel_title || status.data?.account_name}
                    </span>
                    {status.data?.channel_id && (
                      <span className="block max-w-[190px] truncate font-mono text-[9.5px] leading-4 text-ink-faint">
                        {status.data.channel_id}
                      </span>
                    )}
                  </span>
                  <ChevronDown className="h-3.5 w-3.5 flex-none text-ink-faint" />
                </button>
              )}
            </div>
            <div className="mt-2.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-dashed border-line pt-2.5 text-[11px] text-ink-muted">
              {isYt && ready && data?.data_state === 'ready' ? (
                <>
                  <span>
                    {t('dataStrip.window')}{' '}
                    <span className="font-mono text-ink-secondary">
                      {data.range.start || '—'} → {data.range.end || '—'}
                    </span>
                  </span>
                  <span className="text-ink-faint" aria-hidden>·</span>
                  <span>{t('page.sample', { count: data.sample_size })}</span>
                  {data.range.end && (
                    <span className="rounded border border-line px-1.5 py-px text-[10px] text-ink-muted">
                      {t('dataStrip.analyticsUntil', { date: data.range.end })}
                    </span>
                  )}
                  {data.reach_until && (
                    <span className="rounded border border-line px-1.5 py-px text-[10px] text-ink-muted">
                      {t('dataStrip.reachUntil', { date: data.reach_until })}
                    </span>
                  )}
                </>
              ) : isYt ? (
                <span>{t('dataStrip.waiting')}</span>
              ) : (
                <>
                  <span>{t('page.notConnected')}</span>
                  <span className="text-ink-faint" aria-hidden>·</span>
                  <span>{t('dataStrip.waiting')}</span>
                </>
              )}
              <span className="rounded border border-line px-1.5 py-px text-[10px] text-ink-muted">{t('dataStrip.readonly')}</span>
              <button
                type="button"
                onClick={() => setCapabilityOpen(true)}
                className="ml-auto inline-flex items-center gap-1 text-[11px] font-medium text-violet-600 hover:underline dark:text-violet-300"
              >
                {t('dataStrip.capability')}
              </button>
            </div>
            {isYt && data?.notes?.length ? (
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-amber-600 dark:text-amber-400">
                {data.notes.map((note) => (
                  <span key={note} className="inline-flex items-center gap-1">
                    <AlertTriangle className="h-3 w-3" /> {note}
                  </span>
                ))}
              </div>
            ) : null}
          </section>
        </div>
        {!isYt && (
          <div className="px-5 pt-3 lg:px-7">
            <div className="flex flex-wrap items-center gap-5 rounded-xl border border-line bg-app-surface p-5">
              <span
                className="flex h-[84px] w-[84px] flex-none items-center justify-center rounded-[22px]"
                style={{ backgroundColor: `${platformMeta.color}14`, color: platformMeta.color }}
              >
                <LineChart className="h-8 w-8" />
              </span>
              <div className="min-w-[260px] flex-1">
                <div className="text-[15px] font-semibold text-ink">
                  {t('platform.connectTitle', { name: t(platformMeta.key) })}
                </div>
                <p className="mt-1.5 max-w-[560px] text-[12px] leading-6 text-ink-muted">
                  {t(`platform.connectDesc.${platform}`)}
                </p>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <Button type="button" size="sm" className="h-[30px] text-[12px]" onClick={onGoSettings}>
                    {t('platform.connect')}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-[30px] text-[12px]"
                    onClick={() => setCapabilityOpen(true)}
                  >
                    {t('platform.viewCapability')}
                  </Button>
                </div>
              </div>
            </div>
            <div className="mt-4 flex items-center gap-1.5 text-[11px] text-ink-faint">
              <Info className="h-3 w-3" /> {t('platform.previewTitle')}
            </div>
            <div className="mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-5">
              {t(`platform.metrics.${platform}`)
                .split('|')
                .map((metric, index) => (
                  <div key={metric} className="rounded-lg border border-dashed border-line-strong bg-app-surface p-3">
                    <div className="text-[12px] font-semibold text-ink-secondary">{metric}</div>
                    <div className="mt-1 text-[10px] leading-5 text-ink-faint">
                      {index === 0 ? t('platform.previewSlotFirst') : t('platform.previewSlotOther')}
                    </div>
                  </div>
                ))}
            </div>
            <div className="mt-2.5 rounded-lg border border-line-soft bg-app-surface-2 px-3 py-2 text-[10.5px] leading-6 text-ink-faint">
              {t('platform.previewNote', { source: t(`platform.source.${platform}`) })}
            </div>
          </div>
        )}

        {isYt && (
          <>
        {sync.isPending && (
          <div
            className="sticky top-0 z-20 border-b border-line bg-app-surface/95 px-5 py-2.5 backdrop-blur lg:px-7"
            role="status"
            aria-live="polite"
          >
            <div className="flex items-start gap-2.5">
              <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-sky-500" />
              <div className="min-w-0">
                <div className="text-[12px] font-semibold text-ink">{t('sync.progressTitle')}</div>
                <p className="mt-0.5 text-[10.5px] leading-5 text-ink-muted">{t('sync.progressBody')}</p>
              </div>
            </div>
            <div className="mt-2 h-0.5 overflow-hidden rounded-full bg-app-surface-3">
              <div className="h-full w-1/2 animate-pulse rounded-full bg-gradient-to-r from-sky-500 to-violet-500" />
            </div>
          </div>
        )}

        {sync.isError && (
          <div className="mx-5 mt-3 rounded-xl border border-rose-500/25 bg-rose-500/5 p-3.5 lg:mx-7">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-500" />
              <div className="min-w-0 flex-1">
                <div className="text-[12px] font-semibold text-ink">{t('sync.failed')}</div>
                <p className="mt-1 break-words text-[11.5px] leading-5 text-ink-secondary">{syncErrorMessage}</p>
                {syncErrorDetail && syncErrorDetail !== syncErrorMessage && (
                  <p className="mt-1 break-all text-[10.5px] leading-5 text-ink-muted">{syncErrorDetail}</p>
                )}
                {syncHint && <p className="mt-1.5 text-[10.5px] leading-5 text-ink-muted">{syncHint}</p>}
              </div>
              {syncApiDisabled && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-[28px] shrink-0 gap-1 text-[11px]"
                  onClick={() =>
                    window.open(
                      'https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com',
                      '_blank',
                      'noopener,noreferrer',
                    )
                  }
                >
                  <ExternalLink className="h-3.5 w-3.5" /> {t('sync.enableApi')}
                </Button>
              )}
              {syncNeedsAuth && (
                <Button
                  type="button"
                  size="sm"
                  className="h-[28px] shrink-0 gap-1 text-[11px]"
                  onClick={handleAuth}
                >
                  <ExternalLink className="h-3.5 w-3.5" /> {t('auth.reauth')}
                </Button>
              )}
              {syncErrorCode === 'youtube_rate_limited' && (
                <Button type="button" size="sm" className="h-[28px] shrink-0 gap-1 text-[11px]" onClick={handleSync}>
                  <RefreshCw className="h-3.5 w-3.5" /> {t('sync.retry')}
                </Button>
              )}
            </div>
          </div>
        )}

        {status.isLoading && (
          <div className="flex h-full items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> {t('page.loading')}
          </div>
        )}

        {!status.isLoading && !status.data?.configured && (
          <div className="mx-auto max-w-2xl px-6 py-14">
            <div className="rounded-xl border border-line bg-app-surface p-6">
              <div className="flex items-center gap-2 text-[13px] font-semibold text-ink">
                <AlertTriangle className="h-4 w-4 text-amber-500" /> {t('auth.configuredTitle')}
              </div>
              <p className="mt-2 text-[11.5px] leading-5 text-ink-muted">{t('auth.configuredBody')}</p>
              <Button type="button" size="sm" className="mt-4 h-[30px] text-[12px]" onClick={onGoSettings}>
                {t('auth.goSettings')} <ChevronRight className="ml-1 h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        )}

        {!status.isLoading && status.data?.configured && !status.data?.analytics_ready && (
          <div className="mx-auto max-w-3xl px-6 py-10">
            <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 p-5">
              <div className="flex items-center gap-2 text-[13px] font-semibold text-ink">
                <AlertTriangle className="h-4 w-4 text-amber-500" /> {t('auth.analyticsTitle')}
              </div>
              <p className="mt-2 text-[11.5px] leading-5 text-ink-muted">{t('auth.analyticsBody')}</p>
              <div className="mt-4 flex flex-wrap items-center gap-2">
                <Button type="button" size="sm" className="h-[30px] gap-1 text-[12px]" onClick={handleAuth}>
                  <ExternalLink className="h-3.5 w-3.5" /> {t('auth.reauth')}
                </Button>
                {authPolling && (
                  <span className="inline-flex items-center gap-1 text-[11px] text-ink-muted">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" /> {t('auth.waiting')}
                  </span>
                )}
              </div>
              <p className="mt-2 text-[10.5px] text-ink-faint">{t('auth.scopeHint')}</p>
            </div>
          </div>
        )}

        {ready && overview.isLoading && (
          <div className="flex h-40 items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> {t('page.loading')}
          </div>
        )}

        {ready && overview.isError && (
          <div className="mx-auto max-w-3xl px-6 py-8">
            <div className="rounded-xl border border-rose-500/25 bg-rose-500/5 p-4 text-[11.5px] text-ink">
              {getApiErrorMessage(overview.error)}
            </div>
          </div>
        )}

        {ready && data && (
          <div className="space-y-3 px-5 pb-6 pt-3 lg:px-7">
            {data.data_state !== 'ready' && !sync.isError && (
              <div className="rounded-xl border border-dashed border-line-strong bg-app-surface-2 px-5 py-10 text-center">
                <Gauge className="mx-auto h-7 w-7 text-ink-faint" />
                <div className="mt-2 text-[13px] font-medium text-ink">{t('empty.title')}</div>
                <p className="mx-auto mt-1 max-w-lg text-[11px] leading-5 text-ink-muted">{t('empty.body')}</p>
                <Button type="button" size="sm" className="mt-3 h-[30px] gap-1 text-[12px]" onClick={handleSync} disabled={sync.isPending}>
                  {sync.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                  {sync.isPending ? t('page.syncing') : t('empty.action')}
                </Button>
              </div>
            )}

            {data.data_state === 'ready' && (
              <>
                <div
                  className={cn(
                    'flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-[11.5px]',
                    reachAvailable
                      ? 'border-emerald-500/25 bg-emerald-500/5 text-emerald-700 dark:text-emerald-400'
                      : 'border-violet-500/20 bg-violet-500/5 text-violet-800 dark:text-violet-300',
                  )}
                >
                  {reachAvailable ? <Check className="h-4 w-4 flex-none" /> : <Info className="h-4 w-4 flex-none" />}
                  <span className="min-w-0 flex-1 leading-5">
                    {reachAvailable
                      ? t('notice.ready')
                      : reachPending
                        ? t('notice.pending')
                        : reachFailed
                          ? t('notice.error')
                          : reachReadyEmpty
                            ? t('notice.readyEmpty')
                            : t('notice.locked')}
                  </span>
                  {!reachFailed && (
                    <button
                      type="button"
                      onClick={() => setCapabilityOpen(true)}
                      className="flex-none text-[10.5px] font-semibold text-violet-600 hover:underline dark:text-violet-300"
                    >
                      {reachNeedsEnable ? t('notice.enable') : t('notice.view')}
                    </button>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-6">
                  <KpiCard
                    icon={Eye}
                    label={t('kpi.impressions')}
                    value={reachInt(totals?.impressions, reachAvailable)}
                    hint={reachHint(t('kpi.impressionsHint'))}
                    locked={!reachAvailable}
                    action={reachAction}
                  />
                  <KpiCard icon={MousePointerClick} label={t('kpi.views')} value={fmtInt(totals?.views)} hint={t('kpi.viewsHint')} />
                  <KpiCard
                    icon={TrendingUp}
                    label={t('kpi.ctr')}
                    value={reachPct(totals?.ctr, reachAvailable, 2)}
                    hint={reachHint(t('kpi.ctrHint'))}
                    accent="text-sky-600 dark:text-sky-400"
                    locked={!reachAvailable}
                    action={reachAction}
                  />
                  <KpiCard icon={Timer} label={t('kpi.retention')} value={fmtPct(totals?.avg_percentage)} hint={t('kpi.retentionHint', { duration: fmtDuration(totals?.avg_duration || 0) })} accent="text-violet-600 dark:text-violet-400" />
                  <KpiCard icon={Users} label={t('kpi.subscribers')} value={`+${fmtInt(totals?.subscribers)}`} hint={t('kpi.subscribersHint')} />
                  <KpiCard icon={Sparkles} label={t('kpi.engagement')} value={fmtPct(totals?.engagement_rate)} hint={t('kpi.engagementHint')} />
                </div>

                <div className="grid gap-3 lg:grid-cols-[5fr_7fr]">
                  <section className="rounded-xl border border-line bg-app-surface p-4">
                    <div className="flex items-center justify-between gap-2">
                      <h2 className="text-[12.5px] font-semibold text-ink">{t('funnel.title')}</h2>
                      <span className="text-[10.5px] text-ink-faint">{t('funnel.hint')}</span>
                    </div>
                    <div className="mt-1">
                      <FunnelBar
                        label={t('funnel.impressions')}
                        value={
                          reachAvailable
                            ? fmtInt(totals?.impressions)
                            : reachPending
                              ? t('funnel.pending')
                              : reachFailed
                                ? t('funnel.failed')
                                : reachReadyEmpty
                                  ? t('funnel.empty')
                                  : t('funnel.locked')
                        }
                        width={100}
                        locked={!reachAvailable}
                      />
                      <FunnelBar label={t('funnel.plays')} value={fmtInt(totals?.views)} width={100} />
                      <FunnelBar label={t('funnel.watched')} value={fmtPct(totals?.avg_percentage)} width={totals?.avg_percentage || 0} />
                      <FunnelBar
                        label={t('funnel.engaged')}
                        value={fmtPct(totals?.engagement_rate)}
                        width={Math.min(100, (totals?.engagement_rate || 0) * 4)}
                      />
                    </div>
                    <p className="mt-3 border-t border-line-soft pt-2.5 text-[10.5px] leading-5 text-ink-faint">
                      {reachAvailable ? t('funnel.noteReady') : reachPending ? t('funnel.notePending') : t('funnel.note')}
                    </p>
                  </section>

                  <section className="flex min-h-[230px] flex-col rounded-xl border border-line bg-app-surface p-4">
                    <div className="mb-2 flex shrink-0 items-center justify-between gap-2">
                      <h2 className="text-[12.5px] font-semibold text-ink">{t('trend.title')}</h2>
                      <div className="flex items-center gap-0.5 rounded-md bg-app-surface-2 p-0.5">
                        {(['views', 'ctr', 'eng'] as const).map((metric) => {
                          const disabled = metric === 'eng' || (metric === 'ctr' && !reachAvailable)
                          const active = metric === 'views' ? trendMetric === 'views' : metric === 'ctr' && trendMetric === 'ctr'
                          return (
                            <button
                              key={metric}
                              type="button"
                              disabled={disabled}
                              title={disabled ? (metric === 'ctr' && reachPending ? t('trend.metricPending') : t('trend.metricLocked')) : undefined}
                              onClick={() => setTrendMetric(metric === 'ctr' ? 'ctr' : 'views')}
                              className={cn(
                                'h-5 rounded px-1.5 text-[10.5px] transition-colors',
                                active ? 'bg-app-surface font-semibold text-ink shadow-sm' : 'text-ink-muted hover:text-ink',
                                disabled && 'cursor-not-allowed opacity-45 hover:text-ink-muted',
                              )}
                            >
                              {t(metric === 'views' ? 'trend.metricViews' : metric === 'ctr' ? 'trend.metricCtr' : 'trend.metricEng')}
                            </button>
                          )
                        })}
                      </div>
                    </div>
                    <div className="relative min-h-24 flex-1">
                      <MiniLine
                        points={data.series}
                        accessor={(point) => (trendMetric === 'ctr' ? point.ctr : point.views)}
                        color={trendMetric === 'ctr' ? '#8b5cf6' : '#5b5bd6'}
                        label={trendMetric === 'ctr' ? t('trend.ctr') : t('trend.views')}
                        formatValue={trendMetric === 'ctr' ? (value) => fmtPct(value, 2) : fmtInt}
                      />
                    </div>
                    <div className="mt-2 flex shrink-0 justify-between text-[10px] text-ink-faint">
                      <span>{data.series[0]?.day || data.range.start}</span>
                      <span>{data.series[data.series.length - 1]?.day || data.range.end}</span>
                    </div>
                  </section>
                </div>

                <section className="rounded-xl border border-line bg-app-surface p-3.5">
                  <div className="flex items-start gap-3">
                    <span className="flex h-8 w-8 flex-none items-center justify-center rounded-lg bg-amber-500/10 text-amber-600 dark:text-amber-400">
                      <AlertTriangle className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2 text-[13px] font-semibold text-ink">
                        {t('bottleneck.title')}
                        {bottleneck && bottleneck.key !== 'insufficient' && (
                          <span className="rounded-[5px] bg-amber-500/10 px-1.5 py-px text-[10px] font-semibold text-amber-700 dark:text-amber-400">
                            {bottleneck.key === 'retention' ? t('bottleneck.tagRetention') : t('bottleneck.tagCtr')}
                          </span>
                        )}
                      </div>
                      <p className="mt-1.5 max-w-[720px] text-[11.5px] leading-6 text-ink-secondary">
                        {bottleneck?.key === 'insufficient'
                          ? t('bottleneck.insufficient')
                          : t(`bottleneck.${bottleneck?.key || 'ctr'}`, {
                              value: fmtPct(bottleneck?.value),
                              baseline: fmtPct(bottleneck?.baseline),
                            })}
                      </p>
                      {bottleneck && bottleneck.key !== 'insufficient' && (
                        <div className="mt-2 flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={showEvidence}
                            className="inline-flex h-7 items-center rounded-md bg-violet-500/10 px-2.5 text-[11.5px] font-semibold text-violet-700 transition-colors hover:bg-violet-500/15 dark:text-violet-300"
                          >
                            {t('bottleneck.evidence')}
                          </button>
                          <button
                            type="button"
                            onClick={() => onGoHighlights?.()}
                            className="inline-flex h-7 items-center gap-1 rounded-md border border-line bg-app-surface px-2.5 text-[11.5px] text-ink-secondary transition-colors hover:bg-app-surface-2 hover:text-ink"
                          >
                            <Zap className="h-3 w-3" /> {t('bottleneck.highlights')}
                          </button>
                        </div>
                      )}
                    </div>
                    {bottleneck && bottleneck.key !== 'insufficient' && (
                      <div className="flex flex-none gap-5 pl-2">
                        <div>
                          <div className="font-mono text-[17px] font-semibold leading-none text-ink">{fmtPct(bottleneck.value)}</div>
                          <div className="mt-1 text-[10px] text-ink-faint">
                            {bottleneck.key === 'retention' ? t('bottleneck.medianRetention') : t('bottleneck.medianCtr')}
                          </div>
                        </div>
                        <div>
                          <div className="font-mono text-[17px] font-semibold leading-none text-ink">{fmtPct(bottleneck.baseline)}</div>
                          <div className="mt-1 text-[10px] text-ink-faint">{t('bottleneck.quartile')}</div>
                        </div>
                      </div>
                    )}
                  </div>
                </section>

                <section ref={worksRef} className="rounded-xl border border-line bg-app-surface">
                  <div className="flex flex-wrap items-center gap-2 px-4 pb-2.5 pt-3">
                    <span className="text-[12.5px] font-semibold text-ink">{t('videos.title')}</span>
                    <span className="text-[10.5px] text-ink-faint">
                      {t('videos.meta', {
                        metric: t(sortKey === 'ctr' ? 'list.sortCtr' : sortKey === 'retention' ? 'list.sortRetention' : 'list.sortViews'),
                        count: visibleVideos.length,
                      })}
                    </span>
                    <div className="ml-auto flex flex-wrap items-center gap-2">
                      <label className="flex h-7 items-center gap-1.5 rounded-md border border-line bg-app-surface px-2">
                        <Search className="h-3.5 w-3.5 text-ink-faint" />
                        <input
                          value={query}
                          onChange={(event) => setQuery(event.target.value)}
                          placeholder={t('list.search')}
                          className="w-32 bg-transparent text-[11.5px] text-ink outline-none placeholder:text-ink-faint"
                        />
                      </label>
                      <div className="inline-flex overflow-hidden rounded-md bg-app-surface-2 p-0.5">
                        <button
                          type="button"
                          onClick={() => setWeakOnly(false)}
                          className={cn(
                            'h-6 rounded px-2 text-[10.5px] transition-colors',
                            !weakOnly ? 'bg-app-surface font-semibold text-ink shadow-sm' : 'text-ink-muted hover:text-ink',
                          )}
                        >
                          {t('list.all')}
                        </button>
                        <button
                          type="button"
                          onClick={() => setWeakOnly(true)}
                          className={cn(
                            'h-6 rounded px-2 text-[10.5px] transition-colors',
                            weakOnly ? 'bg-app-surface font-semibold text-ink shadow-sm' : 'text-ink-muted hover:text-ink',
                          )}
                        >
                          {t('list.weak')}
                        </button>
                      </div>
                    </div>
                  </div>
                  <div className="grid grid-cols-[minmax(0,1fr)_64px_56px_56px_56px_72px_20px] gap-2 border-t border-line bg-app-surface-2 px-2.5 py-1.5 text-[9.5px] font-medium text-ink-faint">
                    <span>{t('videos.video')}</span>
                    {([
                      ['views', 'videos.views'],
                      ['ctr', 'videos.ctr'],
                      ['retention', 'videos.retention'],
                    ] as const).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        onClick={() => setSortKey(key)}
                        className={cn(
                          'text-right transition-colors hover:text-ink-secondary',
                          sortKey === key && 'font-semibold text-ink',
                        )}
                      >
                        {t(label)}
                        {sortKey === key ? ' ↓' : ''}
                      </button>
                    ))}
                    <span className="text-right">{t('videos.engagement')}</span>
                    <span className="text-right">{t('videos.verdict')}</span>
                    <span />
                  </div>
                  {visibleVideos.length === 0 ? (
                    <div className="px-4 py-10 text-center text-[11px] text-ink-faint">
                      {videos.length === 0 ? t('videos.empty') : weakOnly ? t('list.weakEmpty') : t('list.filteredEmpty')}
                    </div>
                  ) : (
                    visibleVideos.map((video) => (
                      <Fragment key={video.video_id}>
                        <VideoRow
                          video={video}
                          active={selectedId === video.video_id}
                          onSelect={() =>
                            setSelectedId((current) => (current === video.video_id ? null : video.video_id))
                          }
                          t={t}
                          reachAvailable={reachAvailable}
                        />
                        {selectedId === video.video_id && (
                          <VideoCheckup
                            video={video}
                            retention={retention}
                            t={t}
                            reachAvailable={reachAvailable}
                          />
                        )}
                      </Fragment>
                    ))
                  )}
                </section>

                <div className="grid gap-3 lg:grid-cols-2">
                  <section className="rounded-xl border border-line bg-app-surface p-4">
                    <h2 className="mb-2 text-[12px] font-semibold text-ink">{t('patterns.title')}</h2>
                    <PatternGrid patterns={data.patterns} t={t} reachAvailable={reachAvailable} />
                  </section>
                  <section className="rounded-xl border border-line bg-app-surface p-4">
                    <h2 className="mb-2 text-[12px] font-semibold text-ink">{t('traffic.title')}</h2>
                    {data.traffic.length === 0 ? (
                      <p className="text-[11px] text-ink-faint">{t('traffic.empty')}</p>
                    ) : (
                      <div className="grid grid-cols-1 gap-x-5 gap-y-2.5 sm:grid-cols-2">
                        {data.traffic.slice(0, 10).map((item, index) => {
                          const source = item.source || ''
                          const label = source
                            ? t(`traffic.source.${source}`, { defaultValue: source })
                            : t('traffic.unknown')
                          const share = trafficTotal ? (item.views / trafficTotal) * 100 : 0
                          return (
                            <div key={`${source}-${index}`}>
                              <div className="flex items-baseline justify-between gap-3 text-[10.5px]">
                                <span className="min-w-0 truncate text-ink-secondary" title={label}>{label}</span>
                                <span className="shrink-0 font-mono text-ink">
                                  {fmtInt(item.views)}
                                  <span className="ml-1.5 font-sans text-[9.5px] text-ink-faint">{share.toFixed(1)}%</span>
                                </span>
                              </div>
                              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
                                <div className="h-full rounded-full bg-sky-500/70" style={{ width: `${Math.max(3, (item.views / trafficMax) * 100)}%` }} />
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </section>
                </div>

                <section className="rounded-xl border border-line bg-app-surface p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h2 className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-ink">
                        <Sparkles className="h-3.5 w-3.5 text-violet-500" /> {t('report.title')}
                      </h2>
                      <p className="mt-0.5 text-[10px] text-ink-faint">{t('report.hint')}</p>
                    </div>
                    <Button type="button" size="sm" className="h-[28px] gap-1 px-2 text-[11.5px]" onClick={handleReport} disabled={report.isPending}>
                      {report.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                      {report.isPending ? t('report.generating') : reportData ? t('report.regenerate') : t('report.generate')}
                    </Button>
                  </div>

                  {report.isPending && (
                    <div className="mt-4 flex items-center gap-2 rounded-lg bg-app-surface-2 px-3 py-3 text-[11px] text-ink-muted">
                      <Loader2 className="h-3.5 w-3.5 animate-spin" /> {t('report.wait')}
                    </div>
                  )}
                  {reportData && (
                    <div className="mt-4 space-y-4">
                      <p className="rounded-lg bg-app-surface-2 px-3 py-2.5 text-[11.5px] leading-5 text-ink">{reportData.summary}</p>
                      <div className="grid gap-3 md:grid-cols-2">
                        <div>
                          <h3 className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-wide text-emerald-600 dark:text-emerald-400">{t('report.wins')}</h3>
                          <ul className="space-y-1.5">
                            {reportData.wins.map((item) => (
                              <li key={item} className="flex gap-1.5 text-[11px] leading-5 text-ink-muted">
                                <Check className="mt-1 h-3 w-3 shrink-0 text-emerald-500" /> {item}
                              </li>
                            ))}
                          </ul>
                        </div>
                        <div>
                          <h3 className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-wide text-rose-600 dark:text-rose-400">{t('report.leaks')}</h3>
                          <ul className="space-y-1.5">
                            {reportData.leaks.map((item) => (
                              <li key={item} className="flex gap-1.5 text-[11px] leading-5 text-ink-muted">
                                <AlertTriangle className="mt-1 h-3 w-3 shrink-0 text-rose-500" /> {item}
                              </li>
                            ))}
                          </ul>
                        </div>
                      </div>
                      <div>
                        <h3 className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-wide text-ink-secondary">{t('report.actions')}</h3>
                        <div className="grid gap-2 md:grid-cols-3">
                          {reportData.actions.map((action, index) => (
                            <div key={`${action.title}-${index}`} className="rounded-lg border border-line bg-app-surface-2 p-2.5">
                              <div className="text-[11.5px] font-medium text-ink">{index + 1}. {action.title}</div>
                              <div className="mt-1 text-[10.5px] leading-4 text-ink-muted">{action.why}</div>
                              <div className="mt-1 text-[10.5px] leading-4 text-ink-faint">{action.how}</div>
                            </div>
                          ))}
                        </div>
                      </div>
                      <div>
                        <h3 className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-wide text-ink-secondary">{t('report.titleIdeas')}</h3>
                        <div className="space-y-1.5">
                          {reportData.title_ideas.map((idea) => (
                            <div key={idea.title} className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
                              <div className="min-w-0">
                                <div className="truncate text-[11.5px] font-medium text-ink">{idea.title}</div>
                                <div className="mt-0.5 truncate text-[10px] text-ink-faint">
                                  {idea.based_on ? `${t('report.basedOn')}: ${idea.based_on}` : ''}{idea.why ? ` · ${idea.why}` : ''}
                                </div>
                              </div>
                              <button
                                type="button"
                                onClick={() => void copyTitle(idea.title)}
                                className="inline-flex h-6 shrink-0 items-center gap-1 rounded border border-line px-1.5 text-[10px] text-ink-muted hover:bg-app-surface-3 hover:text-ink"
                              >
                                {copied === idea.title ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                                {t('report.copy')}
                              </button>
                            </div>
                          ))}
                        </div>
                      </div>
                      <p className="text-[10px] text-ink-faint">
                        {reportData.used_ai ? t('report.aiNote') : t('report.localNote')} · {fmtSync(reportData.generated_at)}
                      </p>
                    </div>
                  )}
                </section>
              </>
            )}
          </div>
        )}
          </>
        )}
        <p className="px-5 pb-6 pt-3 text-[10px] leading-6 text-ink-faint lg:px-7">{t('page.footerNote')}</p>
      </div>
      <CapabilityDialog open={capabilityOpen} onOpenChange={setCapabilityOpen} />
    </div>
  )
}
