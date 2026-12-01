import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowUpRight, Loader2, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { cn } from '@/lib/utils'
import { platformColor } from '@/lib/platforms'
import { usePlatformAuthList } from '@/hooks/usePlatformAuth'
import type { DiscoverScope, HotItem, HotListResponse } from '@/types/discover'
import { HOT_LOGIN_PLATFORM_CODES, HOT_PLATFORM_CODES, HOT_UNSUPPORTED_CODES } from './platforms'

interface HotPanelProps {
  scope: DiscoverScope
  platform: string
  data: HotListResponse | undefined
  isLoading: boolean
  isError: boolean
  updatedAt: number | null
  selected: Set<string>
  onPlatformChange: (platform: string) => void
  onSelectedChange: (next: Set<string>) => void
  onRetry: () => void
  onGoPlatformConfig: (platform?: string) => void
  onAdd: () => void
  adding: boolean
}

function formatClock(ts: number | null): string {
  if (!ts) return '--:--'
  const date = new Date(ts * 1000)
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

export function HotPanel({
  scope,
  platform,
  data,
  isLoading,
  isError,
  updatedAt,
  selected,
  onPlatformChange,
  onSelectedChange,
  onRetry,
  onGoPlatformConfig,
  onAdd,
  adding,
}: HotPanelProps) {
  const { t } = useTranslation('discover')
  const { t: tc } = useTranslation('common')
  const { data: platformAuth } = usePlatformAuthList()

  // placeholderData 会短暂带着上一个平台的快照，按平台过滤避免串台。
  const items = (data?.items ?? []).filter((item) => item.platform === platform)
  const source = data?.sources.find((entry) => entry.platform === platform)
  const selectedItems = useMemo(
    () => items.filter((item) => selected.has(item.id)),
    [items, selected],
  )
  const contentCount = selectedItems.filter((item) => item.kind === 'content').length
  const keywordCount = selectedItems.length - contentCount
  const allSelected = items.length > 0 && selectedItems.length === items.length

  const configuredPlatforms = useMemo(
    () => new Set((platformAuth ?? []).filter((entry) => entry.configured).map((entry) => entry.platform)),
    [platformAuth],
  )

  const toggleItem = (item: HotItem) => {
    const next = new Set(selected)
    if (next.has(item.id)) next.delete(item.id)
    else next.add(item.id)
    onSelectedChange(next)
  }

  const toggleAll = () => {
    const next = new Set(selected)
    if (allSelected) items.forEach((item) => next.delete(item.id))
    else items.forEach((item) => next.add(item.id))
    onSelectedChange(next)
  }

  const authMissing = source?.status === 'login_required'
  const sourceError = isError || source?.status === 'error'

  return (
    <section className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-line bg-app-surface shadow-sm max-xl:min-h-[460px]">
      <div className="flex items-start justify-between gap-2.5 px-3.5 pb-2.5 pt-3">
        <div className="flex min-w-0 flex-wrap items-baseline gap-2">
          <h2 className="text-[13.5px] font-semibold text-ink">{t('hot.title')}</h2>
          <span className="text-[11.5px] text-ink-muted">{t('hot.subtitle')}</span>
        </div>
        <span className="shrink-0 text-[11px] text-ink-faint">
          {t('updatedAt', { time: formatClock(updatedAt) })}
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-1.5 px-3.5 pb-2.5">
        {HOT_PLATFORM_CODES[scope].map((code) => {
          const unsupported = HOT_UNSUPPORTED_CODES.has(code)
          const needsLogin = HOT_LOGIN_PLATFORM_CODES.has(code) && !configuredPlatforms.has(code)
          return (
            <button
              key={code}
              type="button"
              disabled={unsupported}
              aria-pressed={code === platform}
              onClick={() => onPlatformChange(code)}
              title={unsupported ? t('hot.unsupported') : undefined}
              className={cn(
                'inline-flex h-[26px] items-center gap-1.5 rounded-full border px-2.5 text-[12px] transition-colors',
                code === platform
                  ? 'border-line-strong bg-app-surface-2 font-medium text-ink'
                  : 'border-transparent text-ink-secondary hover:bg-ink/[0.04] hover:text-ink',
                unsupported && 'cursor-not-allowed opacity-45 hover:bg-transparent hover:text-ink-secondary',
              )}
            >
              <span
                className="h-1.5 w-1.5 shrink-0 rounded-full"
                style={{ background: platformColor(code) }}
              />
              {tc(`platform.${code}`)}
              {unsupported ? (
                <span className="rounded bg-app-surface-3 px-1 text-[10px] font-medium text-ink-muted">
                  {t('hot.noInterface')}
                </span>
              ) : needsLogin ? (
                <span className="rounded bg-warn-soft px-1 text-[10px] font-medium text-warn">
                  {t('hot.loginTag')}
                </span>
              ) : null}
            </button>
          )
        })}
      </div>

      {(authMissing || sourceError) && (
        <div className="mx-3.5 mb-2.5 flex items-center justify-between gap-2 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11.5px] text-warn">
          <span className="min-w-0">
            {authMissing
              ? t('hot.loginRequired')
              : (source?.error || t('hot.loadFailed')) +
                (items.length > 0 ? `（${t('hot.staleNote')}）` : '')}
          </span>
          <button
            type="button"
            className="shrink-0 font-semibold underline underline-offset-2"
            onClick={() => (authMissing ? onGoPlatformConfig(platform) : onRetry())}
          >
            {authMissing ? t('hot.goLogin') : t('hot.retry')}
          </button>
        </div>
      )}

      <div className="grid h-[26px] grid-cols-[20px_26px_minmax(0,1fr)_82px_38px_18px] items-center gap-2 border-y border-line bg-app-surface-2 px-3.5 text-[10.5px] text-ink-faint">
        <span onClick={(event) => event.stopPropagation()}>
          <Checkbox
            checked={allSelected}
            disabled={items.length === 0}
            aria-label={t('hot.selectAll')}
            onCheckedChange={toggleAll}
          />
        </span>
        <span>{t('hot.rank')}</span>
        <span>{t('hot.itemTitle')}</span>
        <span className="text-right">{t('hot.heat')}</span>
        <span className="text-center">{t('hot.kind')}</span>
        <span />
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {isLoading && items.length === 0 ? (
          <div className="flex h-full min-h-[160px] flex-col items-center justify-center gap-2 text-[12px] text-ink-faint">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('hot.loading')}
          </div>
        ) : items.length === 0 ? (
          <div className="flex h-full min-h-[160px] items-center justify-center px-6 text-center text-[12px] text-ink-faint">
            {source?.status === 'unsupported'
              ? source.error || t('hot.unsupported')
              : t('hot.empty')}
          </div>
        ) : (
          items.map((item) => {
            const isSelected = selected.has(item.id)
            const isContent = item.kind === 'content'
            return (
              <div
                key={item.id}
                role="checkbox"
                aria-checked={isSelected}
                tabIndex={0}
                onClick={() => toggleItem(item)}
                onKeyDown={(event) => {
                  if (event.key === ' ' || event.key === 'Enter') {
                    event.preventDefault()
                    toggleItem(item)
                  }
                }}
                className={cn(
                  'group grid min-h-[48px] cursor-pointer grid-cols-[20px_26px_minmax(0,1fr)_82px_38px_18px] items-center gap-2 border-b border-line px-3.5 transition-colors hover:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/15',
                  isSelected && 'bg-info-soft hover:bg-info-soft',
                )}
              >
                <span onClick={(event) => event.stopPropagation()}>
                  <Checkbox
                    checked={isSelected}
                    aria-label={item.title}
                    onCheckedChange={() => toggleItem(item)}
                  />
                </span>
                <span
                  className={cn(
                    'text-center font-mono text-[12px] text-ink-faint',
                    item.rank <= 3 && 'font-semibold text-ink',
                  )}
                >
                  {item.rank}
                  <span
                    className={cn(
                      'mt-0.5 block text-[9.5px] leading-none',
                      item.trend === 'up' && 'text-bad',
                      item.trend === 'down' && 'text-good',
                      item.trend === 'new' && 'font-semibold text-info',
                      item.trend === 'flat' && 'text-ink-faint',
                    )}
                  >
                    {item.trend === 'up'
                      ? t('hot.trendUp', { delta: item.trend_delta ?? 1 })
                      : item.trend === 'down'
                        ? t('hot.trendDown', { delta: item.trend_delta ?? 1 })
                        : item.trend === 'new'
                          ? t('hot.trendNew')
                          : t('hot.trendFlat')}
                  </span>
                </span>
                <div className="flex min-w-0 items-center gap-2">
                  {item.cover ? (
                    <img
                      src={item.cover}
                      alt=""
                      referrerPolicy="no-referrer"
                      className="h-7 w-7 shrink-0 rounded-md object-cover"
                    />
                  ) : (
                    <span
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[10px] font-semibold text-white/90"
                      style={{ background: isContent ? platformColor(platform) : 'rgb(var(--app-surface-3))' }}
                    >
                      {isContent ? '' : '#'}
                    </span>
                  )}
                  <div className="min-w-0">
                    <span className="block truncate text-[12.5px] leading-[1.35] text-ink">
                      {item.title}
                    </span>
                    <span className="block truncate text-[10.5px] leading-[1.35] text-ink-faint">
                      {item.author || tc(`platform.${platform}`)}
                    </span>
                  </div>
                </div>
                <span className="whitespace-nowrap text-right text-[11.5px] tabular-nums text-ink-muted">
                  {item.heat_label || '—'}
                </span>
                <span
                  className={cn(
                    'rounded py-px text-center text-[10px]',
                    isContent ? 'bg-info-soft text-info' : 'bg-app-surface-3 text-ink-muted',
                  )}
                >
                  {isContent ? t('hot.kindContent') : t('hot.kindKeyword')}
                </span>
                {item.url ? (
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noreferrer"
                    title={t('hot.open')}
                    onClick={(event) => event.stopPropagation()}
                    className="flex h-[18px] w-[18px] items-center justify-center rounded text-ink-faint opacity-0 transition-opacity hover:bg-ink/[0.06] hover:text-ink group-hover:opacity-100"
                  >
                    <ArrowUpRight className="h-[11px] w-[11px]" />
                  </a>
                ) : (
                  <span />
                )}
              </div>
            )
          })
        )}
      </div>

      <div className="flex items-center justify-between gap-2.5 border-t border-line bg-app-surface-2 px-3.5 py-2">
        <div className="min-w-0 text-[11.5px] text-ink-muted">
          {t('hot.selected', { count: selectedItems.length })}
          <span className="ml-1.5 text-ink-faint">
            {selectedItems.length === 0
              ? t('hot.hint')
              : t('hot.hintBreakdown', { content: contentCount, keyword: keywordCount })}
          </span>
        </div>
        <Button
          size="sm"
          className="shrink-0"
          disabled={selectedItems.length === 0 || adding}
          onClick={onAdd}
        >
          {adding && <RefreshCw className="h-3.5 w-3.5 animate-spin" />}
          {selectedItems.length === 0
            ? t('hot.add')
            : t('hot.addCount', { count: selectedItems.length })}
        </Button>
      </div>
    </section>
  )
}
