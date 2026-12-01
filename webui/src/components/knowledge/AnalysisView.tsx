import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Layers, Lightbulb, Loader2, Target } from 'lucide-react'
import { useKnowledgeAnalysis } from '@/hooks/useKnowledge'
import { cn } from '@/lib/utils'
import type { KBAnalysis, KBIdeaRef, KBPlatform } from '@/types/knowledge'

interface AnalysisViewProps {
  platform?: KBPlatform
  creatorId?: string
  enabled: boolean
  onIdea: (payload: {
    title: string
    hook?: string
    refs: KBIdeaRef[]
    score?: number
  }) => void
}

type AnaTab = 'radar' | 'attrib' | 'series' | 'ideas'

function Card({
  title,
  desc,
  children,
  className,
}: {
  title: string
  desc?: string
  children: ReactNode
  className?: string
}) {
  return (
    <div
      className={cn(
        'min-w-0 rounded-xl border border-line bg-app-surface p-3.5 shadow-card',
        className,
      )}
    >
      <h3 className="text-[13px] font-semibold text-ink">{title}</h3>
      {desc && <p className="mb-2.5 mt-0.5 text-[11px] text-ink-faint">{desc}</p>}
      {children}
    </div>
  )
}

function BarRow({
  label,
  width,
  value,
  hot,
}: {
  label: string
  width: number
  value: string
  hot?: boolean
}) {
  return (
    <div className="flex items-center gap-2 py-0.5">
      <span className="w-[86px] flex-shrink-0 truncate text-[11px] text-ink-secondary">
        {label}
      </span>
      <span className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-app-surface-3">
        <span
          className={cn('block h-full rounded-full', hot ? 'bg-ink' : 'bg-ink/35')}
          style={{ width: `${Math.max(2, Math.min(100, width))}%` }}
        />
      </span>
      <span className="w-[42px] flex-shrink-0 text-right font-mono text-[10.5px] text-ink-secondary">
        {value}
      </span>
    </div>
  )
}

function GroupList({
  tone,
  title,
  rows,
  unit,
  valueOf,
  empty,
  autoLabel,
}: {
  tone: 'lo' | 'hi'
  title: string
  rows: { name: string; count: number; avg_rate: number; auto?: boolean }[]
  unit: string
  valueOf: (row: { avg_rate: number }) => string
  empty: string
  autoLabel: string
}) {
  return (
    <div className="mt-2">
      <div className="mb-1 flex items-center gap-1.5 text-[11px] text-ink-secondary">
        <span
          className={cn(
            'h-1.5 w-1.5 rounded-full',
            tone === 'hi' ? 'bg-good' : 'bg-ink-faint',
          )}
        />
        {title}
      </div>
      {rows.length === 0 ? (
        <p className="rounded-lg bg-app-surface-2 px-2.5 py-2 text-[11px] leading-5 text-ink-muted">
          {empty}
        </p>
      ) : (
        rows.map((row) => (
          <div
            key={row.name}
            className="flex items-center gap-2 border-b border-line/60 py-1 last:border-0"
          >
            <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">
              {row.name}
            </span>
            {row.auto && (
              <em className="flex-shrink-0 rounded border border-line px-1 text-[9.5px] not-italic text-ink-faint">
                {autoLabel}
              </em>
            )}
            <span className="flex-shrink-0 font-mono text-[10.5px] text-ink-faint">
              {row.count} {unit}
            </span>
            <span
              className={cn(
                'w-[46px] flex-shrink-0 text-right font-mono text-[11px]',
                tone === 'hi' ? 'text-good' : 'text-ink-muted',
              )}
            >
              {valueOf(row)}
            </span>
          </div>
        ))
      )}
    </div>
  )
}

export function AnalysisView({ platform, creatorId, enabled, onIdea }: AnalysisViewProps) {
  const { t } = useTranslation('knowledge')
  const [tab, setTab] = useState<AnaTab>('radar')
  const { data, isPending, isError } = useKnowledgeAnalysis(platform, creatorId, enabled)

  if (!enabled || !creatorId) {
    return (
      <div className="flex flex-1 items-center justify-center text-[12px] text-ink-faint">
        {t('analysis.selectCreator')}
      </div>
    )
  }
  if (isPending) {
    return (
      <div className="flex flex-1 items-center justify-center text-ink-faint">
        <Loader2 className="h-4 w-4 animate-spin" />
      </div>
    )
  }
  if (isError || !data) {
    return (
      <div className="flex flex-1 items-center justify-center text-[12px] text-ink-faint">
        {t('analysis.loadFailed')}
      </div>
    )
  }

  const tabs: { key: AnaTab; label: string }[] = [
    { key: 'radar', label: t('analysis.tabRadar') },
    { key: 'attrib', label: t('analysis.tabAttrib') },
    { key: 'series', label: t('analysis.tabSeries') },
    { key: 'ideas', label: t('analysis.tabIdeas') },
  ]

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-5 pt-3">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div
          className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5"
          role="tablist"
          aria-label={t('analysis.tabs')}
        >
          {tabs.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              onClick={() => setTab(item.key)}
              className={cn(
                'rounded-[6px] px-3 py-1.5 text-[12px] transition-colors',
                tab === item.key
                  ? 'bg-app-surface-3 font-medium text-ink'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
        <span className="text-[10.5px] text-ink-faint">{t('analysis.scope')}</span>
      </div>

      {data.sample.insufficient && (
        <div className="mb-3 rounded-lg border border-warn/25 bg-warn-soft px-3 py-2 text-[11.5px] leading-5 text-warn">
          {t('analysis.insufficient', {
            total: data.sample.total,
            threshold: data.sample.threshold,
          })}
        </div>
      )}

      {tab === 'radar' && <RadarTab data={data} disabled={data.sample.insufficient} />}
      {tab === 'attrib' && <AttribTab data={data} disabled={data.sample.insufficient} />}
      {tab === 'series' && <SeriesTab data={data} onIdea={onIdea} />}
      {tab === 'ideas' && <IdeasTab data={data} onIdea={onIdea} />}
    </div>
  )
}

function RadarTab({ data, disabled }: { data: KBAnalysis; disabled: boolean }) {
  const { t } = useTranslation('knowledge')
  const { radar } = data
  if (disabled) {
    return <DisabledHint />
  }
  const maxPct = Math.max(1, ...radar.profile.types.map((item) => item.pct))
  return (
    <div className="grid items-start gap-3 xl:grid-cols-2">
      <Card title={t('analysis.distribution')} desc={t('analysis.distributionDesc')}>
        <GroupList
          tone="lo"
          title={t('analysis.saturated')}
          rows={radar.sat}
          unit={t('analysis.unitWorks')}
          valueOf={(row) => `${row.avg_rate}%`}
          empty={t('analysis.emptySat')}
          autoLabel={t('analysis.autoTag')}
        />
        <GroupList
          tone="hi"
          title={t('analysis.followable')}
          rows={radar.go}
          unit={t('analysis.unitWorks')}
          valueOf={(row) => `${row.avg_rate}%`}
          empty={t('analysis.emptyGo')}
          autoLabel={t('analysis.autoTag')}
        />
        <p className="mt-2.5 rounded-lg bg-app-surface-2 px-2.5 py-2 text-[11px] leading-5 text-ink-muted">
          {t('analysis.distributionNote')}
        </p>
      </Card>
      <div className="flex min-w-0 flex-col gap-3">
        <Card title={t('analysis.gap')} desc={t('analysis.gapDesc')}>
          {radar.gap.available ? null : (
            <div className="rounded-lg bg-info/5 px-2.5 py-2 text-[11px] leading-5 text-info">
              {radar.gap.reason || t('analysis.gapUnavailable')}
            </div>
          )}
        </Card>
        <Card title={t('analysis.profile')} desc={t('analysis.profileDesc')}>
          {radar.profile.types.length === 0 ? (
            <p className="text-[11px] text-ink-faint">{t('analysis.noProfile')}</p>
          ) : (
            <div>
              {radar.profile.types.map((item) => (
                <BarRow
                  key={item.key}
                  label={t(item.key, { defaultValue: item.label })}
                  width={(item.pct / maxPct) * 100}
                  value={`${item.pct}%`}
                />
              ))}
            </div>
          )}
          <div className="mt-2 space-y-1 border-t border-line pt-2 text-[11px] leading-4 text-ink-muted">
            <div className="flex gap-2">
              <span className="w-[32px] flex-shrink-0 text-ink-faint">{t('analysis.kvUpdate')}</span>
              <span>{radar.profile.freq || '—'}</span>
            </div>
            <div className="flex gap-2">
              <span className="w-[32px] flex-shrink-0 text-ink-faint">{t('analysis.kvScale')}</span>
              <span>{radar.profile.dur || '—'}</span>
            </div>
            <div className="flex gap-2">
              <span className="w-[32px] flex-shrink-0 text-ink-faint">{t('analysis.kvNote')}</span>
              <span>{radar.profile.note || '—'}</span>
            </div>
          </div>
        </Card>
      </div>
    </div>
  )
}

function heatClass(value: number, max: number): string {
  if (value <= 0) return 'bg-app-surface-3'
  const ratio = value / Math.max(1, max)
  if (ratio > 0.8) return 'bg-bad'
  if (ratio > 0.6) return 'bg-bad/70'
  if (ratio > 0.4) return 'bg-bad/50'
  if (ratio > 0.2) return 'bg-bad/30'
  return 'bg-bad/15'
}

function AttribTab({ data, disabled }: { data: KBAnalysis; disabled: boolean }) {
  const { t } = useTranslation('knowledge')
  const { attrib } = data
  if (disabled) {
    return <DisabledHint />
  }
  const maxHour = Math.max(1, ...attrib.hours)
  const maxDur = Math.max(1, ...attrib.dur.map((item) => item.multiple))
  const maxHook = Math.max(1, ...attrib.hooks.map((item) => item.multiple))
  return (
    <div className="grid gap-3 xl:grid-cols-2">
      <Card title={t('analysis.publishHours')} desc={t('analysis.publishHoursDesc')}>
        <div className="grid grid-cols-[repeat(24,minmax(0,1fr))] gap-[2px]">
          {attrib.hours.map((count, hour) => (
            <span
              key={hour}
              title={t('analysis.hourCell', { hour, count })}
              className={cn('aspect-square rounded-[2px]', heatClass(count, maxHour))}
            />
          ))}
        </div>
        <div className="mt-1 flex justify-between font-mono text-[9px] text-ink-faint">
          <span>0</span>
          <span>6</span>
          <span>12</span>
          <span>18</span>
          <span>23</span>
        </div>
        <p className="mt-2 text-[11px] leading-5 text-ink-muted">
          {attrib.peak.lift >= 0
            ? t('analysis.peak', {
                start: String(attrib.peak.start).padStart(2, '0'),
                end: String(attrib.peak.end).padStart(2, '0'),
                count: attrib.peak.count,
                lift: attrib.peak.lift,
              })
            : t('analysis.peakDown', {
                start: String(attrib.peak.start).padStart(2, '0'),
                end: String(attrib.peak.end).padStart(2, '0'),
                count: attrib.peak.count,
                lift: Math.abs(attrib.peak.lift),
              })}
        </p>
      </Card>
      <Card title={t('analysis.durationHook')} desc={t('analysis.durationHookDesc')}>
        <div className="text-[10.5px] text-ink-faint">{t('analysis.duration')}</div>
        {attrib.dur.map((item) => (
          <BarRow
            key={item.label}
            label={item.label}
            width={(item.multiple / maxDur) * 100}
            value={`${item.multiple}x`}
            hot={item.hot}
          />
        ))}
        <div className="mb-1 mt-2.5 text-[10.5px] text-ink-faint">{t('analysis.hook')}</div>
        {attrib.hooks.length === 0 ? (
          <p className="text-[11px] text-ink-faint">{t('analysis.noHooks')}</p>
        ) : (
          attrib.hooks.map((item) => (
            <BarRow
              key={item.key}
              label={t(item.key, { defaultValue: item.label })}
              width={(item.multiple / maxHook) * 100}
              value={`${item.multiple}x`}
              hot={item.hot}
            />
          ))
        )}
      </Card>
    </div>
  )
}

function SeriesTab({
  data,
  onIdea,
}: {
  data: KBAnalysis
  onIdea: AnalysisViewProps['onIdea']
}) {
  const { t } = useTranslation('knowledge')
  return (
    <div className="space-y-3">
      <Card title={t('analysis.seriesTitle')} desc={t('analysis.seriesDesc')}>
        {data.series.length === 0 ? (
          <p className="text-[11px] text-ink-faint">{t('analysis.noSeries')}</p>
        ) : (
          data.series.map((item) => (
            <div
              key={`${item.auto ? 'auto' : 'real'}-${item.name}`}
              className="flex items-center gap-2.5 border-b border-line/60 py-1.5 last:border-0"
            >
              <span className="flex h-6 w-6 flex-shrink-0 items-center justify-center rounded bg-app-surface-3 text-ink-muted">
                <Layers className="h-3.5 w-3.5" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-1.5">
                  <span className="truncate text-[12px] font-medium text-ink">{item.name}</span>
                  {item.auto && (
                    <em className="flex-shrink-0 rounded border border-line px-1 text-[9.5px] not-italic text-ink-faint">
                      {t('analysis.autoTag')}
                    </em>
                  )}
                </span>
                <span className="mt-0.5 block text-[10.5px] text-ink-faint">
                  {t('analysis.episodes', { count: item.count })} · {item.hint || ''}
                </span>
              </span>
              <span className="flex-shrink-0 text-right text-[10px] text-ink-faint">
                {t('analysis.avgRate')}
                <b className="ml-1 font-mono text-[11.5px] text-ink">{item.avg_rate}%</b>
              </span>
              <button
                type="button"
                onClick={() =>
                  onIdea({
                    title: t('analysis.extraEpisode', { name: item.name, count: item.count + 1 }),
                    refs: [],
                  })
                }
                className="flex-shrink-0 rounded border border-line px-1.5 py-0.5 text-[10.5px] text-ink-muted hover:bg-ink/[0.05] hover:text-ink"
              >
                {t('analysis.planNext')}
              </button>
            </div>
          ))
        )}
      </Card>
      <Card title={t('analysis.singles')} desc={t('analysis.singlesDesc')}>
        {data.singles.length === 0 ? (
          <p className="text-[11px] text-ink-faint">{t('analysis.noSingles')}</p>
        ) : (
          data.singles.map((item) => (
            <div
              key={item.content_id}
              className="flex items-center gap-2 border-b border-line/60 py-1.5 last:border-0"
            >
              <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">{item.title}</span>
              <span className="flex-shrink-0 font-mono text-[10.5px] text-ink-faint">
                {item.vs}x
              </span>
              <span className="flex-shrink-0 text-[10px] text-good">
                {t('analysis.worthContinue')}
              </span>
            </div>
          ))
        )}
      </Card>
    </div>
  )
}

function IdeasTab({
  data,
  onIdea,
}: {
  data: KBAnalysis
  onIdea: AnalysisViewProps['onIdea']
}) {
  const { t } = useTranslation('knowledge')
  return (
    <Card title={t('analysis.ideasTitle')} desc={t('analysis.ideasDesc')}>
      {data.ideas.length === 0 ? (
        <p className="text-[11px] text-ink-faint">{t('analysis.noIdeas')}</p>
      ) : (
        data.ideas.map((idea, index) => (
          <div
            key={`${index}-${idea.title.slice(0, 16)}`}
            className="flex items-start gap-2.5 border-b border-line/60 py-2.5 last:border-0"
          >
            <span className="mt-0.5 flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-ink text-[10px] font-semibold text-app-surface">
              {index + 1}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[12.5px] font-medium leading-5 text-ink">
                {idea.title}
              </span>
              <span className="mt-0.5 block text-[11px] leading-4 text-ink-muted">
                {idea.why}
              </span>
              <span className="mt-1 flex flex-wrap gap-1">
                {idea.refs.length === 0 ? (
                  <span className="rounded border border-dashed border-line px-1.5 py-px text-[10px] text-ink-faint">
                    {t('analysis.noRefs')}
                  </span>
                ) : (
                  idea.refs.map((ref) => (
                    <span
                      key={ref.content_id}
                      className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] text-ink-secondary"
                    >
                      {t('analysis.ref', { title: ref.title || ref.content_id })}
                    </span>
                  ))
                )}
              </span>
            </span>
            <span className="flex flex-shrink-0 flex-col items-end gap-1">
              <span className="rounded bg-app-surface-3 px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
                {t('analysis.score', { score: idea.score })}
              </span>
              <button
                type="button"
                onClick={() =>
                  onIdea({
                    title: idea.title,
                    refs: idea.refs,
                    score: idea.score,
                  })
                }
                className="inline-flex items-center gap-0.5 rounded bg-ink px-2 py-1 text-[10.5px] text-app-surface hover:bg-ink/85"
              >
                <Lightbulb className="h-3 w-3" />
                {t('analysis.toCreate')}
              </button>
            </span>
          </div>
        ))
      )}
    </Card>
  )
}

function DisabledHint() {
  const { t } = useTranslation('knowledge')
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-line py-14 text-center">
      <Target className="h-5 w-5 text-ink-faint" />
      <span className="text-[12px] text-ink-muted">{t('analysis.disabled')}</span>
    </div>
  )
}
