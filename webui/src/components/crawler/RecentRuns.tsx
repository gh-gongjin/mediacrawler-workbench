import { useTranslation } from 'react-i18next'
import { ArrowUpRight, RotateCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useDataRuns, useRetryCrawlRun } from '@/hooks/useCrawler'
import { formatNumber } from '@/lib/format'
import { modeLabelKey } from '@/lib/platforms'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CrawlerProgress, DataRun } from '@/types/crawler'

interface RecentRunsProps {
  running: boolean
  live: CrawlerProgress | null
  onLoad: (run: DataRun) => void
  onShowData: (runId?: string) => void
  onShowLogs: () => void
}

export function RecentRuns({ running, live, onLoad, onShowData, onShowLogs }: RecentRunsProps) {
  const { t, i18n } = useTranslation('config')
  const { t: tc } = useTranslation()
  const { data } = useDataRuns()
  const retryRun = useRetryCrawlRun()
  const retryingId = retryRun.isPending ? retryRun.variables : null
  const runningPlatform = useCrawlerStore((state) => state.platform)
  const runningMode = useCrawlerStore((state) => state.crawlerType)
  const runningConfig = useCrawlerStore((state) => state.config)
  const locale = i18n.language
  const localeZh = locale.startsWith('zh')

  const runs = (data ?? [])
    .filter((run) => run.kind === 'run')
    .sort((a, b) => (b.started_at ?? '').localeCompare(a.started_at ?? ''))
    .slice(0, 5)

  const querySummary = (
    run: Pick<DataRun, 'queries' | 'crawler_type' | 'targets' | 'platform'>,
  ): string => {
    if (run.crawler_type === 'detail') {
      return t('recent.itemsCount', {
        count: run.targets?.units ?? run.queries.length,
      })
    }
    if (run.queries.length === 0) return ''
    const separator = localeZh ? '、' : ', '
    const shown = run.queries
      .slice(0, 2)
      .map((query) =>
        run.crawler_type === 'creator'
          ? creatorLabel(query, run.platform)
          : shortQuery(query),
      )
      .join(separator)
    return run.queries.length > 2
      ? `${shown} ${t('recent.more', { count: run.queries.length - 2 })}`
      : shown
  }

  const modeLabel = (mode: string, platform: string) =>
    t(modeLabelKey(platform, mode), { defaultValue: mode })

  const timeLabel = (value: string | null): string => {
    if (!value) return ''
    const date = new Date(value)
    if (Number.isNaN(date.getTime())) return ''
    const time = date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
    const now = new Date()
    const startOfDay = (item: Date) =>
      new Date(item.getFullYear(), item.getMonth(), item.getDate()).getTime()
    const dayDiff = Math.round((startOfDay(now) - startOfDay(date)) / 86400000)
    if (dayDiff === 0) return t('recent.today', { time })
    if (dayDiff === 1) return t('recent.yesterday', { time })
    return `${date.toLocaleDateString(locale, { month: '2-digit', day: '2-digit' })} ${time}`
  }

  const liveMode = live?.crawler_type ?? runningMode ?? runningConfig.crawler_type
  const liveQueries =
    live?.queries && live.queries.length > 0 ? live.queries : runningQueries()
  const hasRows = runs.length > 0 || running

  function runningQueries(): string[] {
    if (runningConfig.crawler_type === 'search') return splitValues(runningConfig.keywords)
    if (runningConfig.crawler_type === 'detail') return splitValues(runningConfig.specified_ids)
    return splitValues(runningConfig.creator_ids)
  }

  return (
    <section className="panel overflow-hidden">
      <header className="flex items-center justify-between gap-3 px-4 py-3">
        <h2 className="text-[13px] font-semibold text-ink">{t('recent.title')}</h2>
        <button
          type="button"
          onClick={() => onShowData()}
          className="inline-flex items-center gap-0.5 text-[11px] text-ink-muted transition-colors hover:text-ink"
        >
          {t('recent.all')}
          <ArrowUpRight className="h-3 w-3" />
        </button>
      </header>

      {!hasRows ? (
        <p className="border-t border-line px-4 py-5 text-[11.5px] text-ink-muted">
          {t('recent.empty')}
        </p>
      ) : (
        <ul className="border-t border-line">
          {running && (
            <li className="flex items-center gap-3 bg-app-surface-2 px-4 py-2.5">
              <span className="h-1.5 w-1.5 flex-shrink-0 rounded-full bg-good animate-pulse-soft" />
              <div className="min-w-0 flex-1">
                <div className="truncate text-[12px] text-ink">
                  <span className="font-medium">
                    {tc(`platform.${live?.platform ?? runningPlatform ?? ''}`, {
                      defaultValue: live?.platform ?? runningPlatform ?? '',
                    })}
                  </span>
                  <span className="text-ink-secondary">
                    {' · '}
                    {modeLabel(liveMode, live?.platform ?? runningPlatform ?? '')}
                  </span>
                  {liveQueries.length > 0 && (
                    <span className="ml-1.5 text-ink-secondary">
                      {querySummary({
                        queries: liveQueries,
                        crawler_type: liveMode,
                        targets: live?.targets ?? undefined,
                        platform: live?.platform ?? runningPlatform ?? '',
                      })}
                    </span>
                  )}
                </div>
                <div className="num mt-0.5 text-[10.5px] text-ink-muted">
                  {t('recent.running', {
                    contents: formatNumber(live?.counts.contents ?? 0, locale),
                    comments: formatNumber(live?.counts.comments ?? 0, locale),
                  })}
                </div>
              </div>
              <button
                type="button"
                onClick={onShowLogs}
                className="flex-shrink-0 text-[11px] text-ink-muted transition-colors hover:text-ink"
              >
                {t('recent.logs')} ↗
              </button>
            </li>
          )}

          {runs.map((run) => {
            const summary = querySummary(run)
            const canLoad = Boolean(run.targets) && run.queries.length > 0
            return (
              <li
                key={run.id}
                className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 border-t border-line px-4 py-2.5 first:border-t-0"
              >
                <div className="flex min-w-[160px] flex-1 items-center gap-2.5">
                  <span className="h-1.5 w-1.5 flex-shrink-0 rounded-full bg-ink-faint" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[12px] text-ink">
                      <span className="font-medium">
                        {tc(`platform.${run.platform}`, { defaultValue: run.platform })}
                      </span>
                      <span className="text-ink-secondary">
                        {' · '}
                        {modeLabel(run.crawler_type, run.platform)}
                      </span>
                      {summary && <span className="ml-1.5 text-ink-secondary">{summary}</span>}
                    </div>
                    <div className="num mt-0.5 text-[10.5px] text-ink-muted">
                      {timeLabel(run.started_at)}
                      {' · '}
                      {t('recent.counts', {
                        contents: formatNumber(run.notes, locale),
                        comments: formatNumber(run.comments, locale),
                      })}
                    </div>
                  </div>
                </div>
                <div className="flex flex-shrink-0 items-center gap-1.5 pl-4 sm:pl-0">
                  {canLoad && !running && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => onLoad(run)}
                      className="h-7 px-2.5 text-[11px]"
                    >
                      {t('recent.load')}
                    </Button>
                  )}
                  <button
                    type="button"
                    disabled={running || retryRun.isPending}
                    onClick={() => retryRun.mutate(run.id)}
                    className="inline-flex items-center gap-0.5 text-[11px] text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:text-ink-muted"
                  >
                    <RotateCw
                      className={`h-3 w-3 ${retryingId === run.id ? 'animate-spin' : ''}`}
                    />
                    {retryingId === run.id ? t('recent.retrying') : t('recent.retry')}
                  </button>
                  <button
                    type="button"
                    onClick={() => onShowData(run.id)}
                    className="inline-flex items-center gap-0.5 text-[11px] text-ink-muted transition-colors hover:text-ink"
                  >
                    {t('recent.data')}
                    <ArrowUpRight className="h-3 w-3" />
                  </button>
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function splitValues(value: string): string[] {
  return value
    .split(/[,\n，]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function shortQuery(value: string, max = 24): string {
  return value.length > max ? `${value.slice(0, max)}…` : value
}

function creatorLabel(value: string, platform?: string): string {
  // 订阅源的身份就是地址本身，主机名也是身份的一部分，不能只留路径
  if (platform === 'feed') {
    return shortQuery(value.replace(/^https?:\/\//i, ''), 24)
  }
  if (!/^https?:\/\//i.test(value)) return shortQuery(value, 18)
  return shortQuery(
    value.replace(/^https?:\/\/[^/]+\/(?:user\/profile\/|user\/)?/, '').split('?')[0],
    18,
  )
}
