import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import type { InfiniteData, UseInfiniteQueryResult } from '@tanstack/react-query'
import { Grid2X2, List, Loader2, Search } from 'lucide-react'
import { formatCompactNumber, formatRecordDate } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { KBWork, KBWorkList } from '@/types/knowledge'

export type KBWorkFilter = { kind: 'all' | 'video' | 'image'; hot: boolean; q: string }
export type KBLayout = 'list' | 'grid'

interface WorksPanelProps {
  query: UseInfiniteQueryResult<InfiniteData<KBWorkList>, Error>
  filter: KBWorkFilter
  searchInput: string
  onFilterChange: (filter: KBWorkFilter) => void
  onSearchInput: (value: string) => void
  layout: KBLayout
  onLayoutChange: (layout: KBLayout) => void
  selectedId: string | null
  onSelect: (work: KBWork) => void
  hotDisabled: boolean
}

function multipleText(vs: number): string {
  return `×${Number(vs.toFixed(1))}`
}

function kindText(kind: KBWork['kind'], t: (key: string) => string): string {
  const map: Record<string, string> = {
    video: t('kind.video'),
    image: t('kind.image'),
    answer: t('kind.answer'),
    article: t('kind.article'),
  }
  return map[kind] ?? t('kind.other')
}

function WorkBadges({ work }: { work: KBWork }) {
  const { t } = useTranslation('knowledge')
  if (work.kind !== 'video') return null
  if (work.text_status === 'failed') {
    return (
      <em className="whitespace-nowrap rounded border border-bad/25 bg-bad-soft px-1 py-px text-[9.5px] not-italic text-bad">
        {t('works.transcriptFailed')}
      </em>
    )
  }
  if (work.text_status === 'skipped') {
    return (
      <em className="whitespace-nowrap rounded border border-line bg-app-surface-3 px-1 py-px text-[9.5px] not-italic text-ink-muted">
        {t('works.platformTextOnly')}
      </em>
    )
  }
  return null
}

export function WorksPanel({
  query,
  filter,
  searchInput,
  onFilterChange,
  onSearchInput,
  layout,
  onLayoutChange,
  selectedId,
  onSelect,
  hotDisabled,
}: WorksPanelProps) {
  const { t, i18n } = useTranslation('knowledge')
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const works = (query.data?.pages ?? []).flatMap((page) => page.items)
  const total = query.data?.pages?.[0]?.total ?? 0

  const handleScroll = () => {
    const node = scrollRef.current
    if (!node) return
    if (node.scrollHeight - node.scrollTop - node.clientHeight > 360) return
    if (query.hasNextPage && !query.isFetchingNextPage) void query.fetchNextPage()
  }

  useEffect(() => {
    // 换博主 / 换筛选后回到顶部，避免停在上一批的滚动位置
    scrollRef.current?.scrollTo({ top: 0 })
  }, [filter.kind, filter.hot, filter.q, query.data?.pages?.[0]?.creator?.creator_id])

  const chips: { key: string; label: string; active: boolean; disabled?: boolean }[] = [
    {
      key: 'all',
      label: t('works.filterAll'),
      active: filter.kind === 'all' && !filter.hot,
    },
    {
      key: 'video',
      label: t('works.filterVideo'),
      active: filter.kind === 'video' && !filter.hot,
    },
    {
      key: 'image',
      label: t('works.filterImage'),
      active: filter.kind === 'image' && !filter.hot,
    },
    {
      key: 'hot',
      label: t('works.filterHot'),
      active: filter.hot,
      disabled: hotDisabled,
    },
  ]

  const selectChip = (key: string) => {
    if (key === 'hot') {
      if (hotDisabled) return
      onFilterChange({ ...filter, kind: 'all', hot: !filter.hot })
      return
    }
    onFilterChange({ ...filter, kind: key as KBWorkFilter['kind'], hot: false })
  }

  return (
    <section className="flex min-w-[240px] flex-1 flex-col border-r border-line">
      <div className="flex flex-none flex-wrap items-center gap-1.5 border-b border-line px-3 py-2">
        <div className="flex flex-shrink-0 items-center gap-1">
          {chips.map((chip) => (
            <button
              key={chip.key}
              type="button"
              onClick={() => selectChip(chip.key)}
              disabled={chip.disabled}
              title={chip.disabled ? t('works.hotDisabled') : undefined}
              className={cn(
                'whitespace-nowrap rounded border px-2 py-1 text-[11.5px] transition-colors',
                chip.active
                  ? 'border-ink/20 bg-ink/[0.08] font-medium text-ink'
                  : 'border-transparent text-ink-muted hover:bg-ink/[0.05] hover:text-ink',
                chip.disabled && 'cursor-not-allowed text-ink-faint/60 hover:bg-transparent',
              )}
            >
              {chip.label}
            </button>
          ))}
        </div>
        <div className="ml-auto flex min-w-0 items-center gap-1.5">
          <div className="flex w-full min-w-[96px] max-w-[176px] items-center gap-1.5 rounded-md border border-line bg-app-surface px-2 py-1">
            <Search className="h-3.5 w-3.5 flex-shrink-0 text-ink-faint" />
            <input
              value={searchInput}
              onChange={(event) => onSearchInput(event.target.value)}
              placeholder={t('works.searchPlaceholder')}
              aria-label={t('works.searchPlaceholder')}
              className="min-w-0 flex-1 bg-transparent text-[12px] text-ink outline-none placeholder:text-ink-faint"
            />
          </div>
          <div
            className="inline-flex rounded-md border border-line bg-app-surface-2 p-0.5"
            role="group"
            aria-label={t('works.layout')}
          >
            <button
              type="button"
              title={t('works.layoutList')}
              aria-label={t('works.layoutList')}
              aria-pressed={layout === 'list'}
              onClick={() => onLayoutChange('list')}
              className={cn(
                'rounded px-1.5 py-0.5',
                layout === 'list'
                  ? 'bg-app-surface-3 text-ink'
                  : 'text-ink-faint hover:text-ink',
              )}
            >
              <List className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              title={t('works.layoutGrid')}
              aria-label={t('works.layoutGrid')}
              aria-pressed={layout === 'grid'}
              onClick={() => onLayoutChange('grid')}
              className={cn(
                'rounded px-1.5 py-0.5',
                layout === 'grid'
                  ? 'bg-app-surface-3 text-ink'
                  : 'text-ink-faint hover:text-ink',
              )}
            >
              <Grid2X2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="min-h-0 flex-1 overflow-y-auto"
      >
        {query.isPending ? (
          <div className="flex h-40 items-center justify-center text-ink-faint">
            <Loader2 className="h-4 w-4 animate-spin" />
          </div>
        ) : works.length === 0 ? (
          <div className="flex h-48 flex-col items-center justify-center gap-1.5 text-[12px] text-ink-faint">
            <Search className="h-5 w-5" />
            <span>{t('works.empty')}</span>
          </div>
        ) : layout === 'grid' ? (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-2.5 p-3">
            {works.map((work) => {
              const active = work.content_id === selectedId
              return (
                <button
                  key={work.content_id}
                  type="button"
                  onClick={() => onSelect(work)}
                  className={cn(
                    'group overflow-hidden rounded-lg border bg-app-surface text-left transition-colors',
                    active ? 'border-ink/40' : 'border-line hover:border-line-strong',
                  )}
                >
                  <span className="relative block aspect-video bg-app-surface-3">
                    {work.cover ? (
                      <img
                        src={work.cover}
                        alt=""
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <span className="flex h-full items-center justify-center text-[10.5px] text-ink-faint">
                        {kindText(work.kind, t)}
                      </span>
                    )}
                    {(work.vs ?? 0) >= 2 && (
                      <span className="absolute left-1 top-1 rounded bg-ink px-1 py-px text-[9.5px] font-semibold text-app-surface">
                        {multipleText(work.vs ?? 0)}
                      </span>
                    )}
                  </span>
                  <span className="block px-2 py-1.5">
                    <span className="line-clamp-2 min-h-[2.5em] text-[12px] font-medium leading-[1.28] text-ink">
                      {work.title || work.desc || work.content_id}
                    </span>
                    <span className="mt-1 flex items-center justify-between text-[10px] text-ink-faint">
                      <span>{formatRecordDate(work.published_at, i18n.language)}</span>
                      <span>{formatCompactNumber(work.likes, i18n.language)}</span>
                    </span>
                  </span>
                </button>
              )
            })}
          </div>
        ) : (
          <div>
            {works.map((work) => {
              const active = work.content_id === selectedId
              return (
                <button
                  key={work.content_id}
                  type="button"
                  onClick={() => onSelect(work)}
                  className={cn(
                    'relative flex w-full items-start gap-2.5 border-b border-line/70 px-3 py-2 text-left transition-colors',
                    active ? 'bg-ink/[0.06]' : 'hover:bg-ink/[0.035]',
                  )}
                >
                  <span
                    aria-hidden="true"
                    className={cn(
                      'absolute bottom-0 left-0 top-0 w-[2px]',
                      active ? 'bg-ink' : 'bg-transparent',
                    )}
                  />
                  <span className="relative block h-[46px] w-[80px] flex-shrink-0 overflow-hidden rounded bg-app-surface-3">
                    {work.cover ? (
                      <img
                        src={work.cover}
                        alt=""
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <span className="flex h-full items-center justify-center text-[9.5px] text-ink-faint">
                        {kindText(work.kind, t)}
                      </span>
                    )}
                    {(work.vs ?? 0) >= 2 && (
                      <span className="absolute left-0.5 top-0.5 rounded bg-ink px-1 py-px text-[9px] font-semibold text-app-surface">
                        {multipleText(work.vs ?? 0)}
                      </span>
                    )}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex min-w-0 items-center gap-1.5">
                      <span className="min-w-0 truncate text-[12.5px] font-medium text-ink">
                        {work.title || work.desc || work.content_id}
                      </span>
                      <span className="flex-shrink-0">
                        <WorkBadges work={work} />
                      </span>
                    </span>
                    <span className="mt-0.5 line-clamp-1 text-[11px] text-ink-muted">
                      {work.hook ? `「${work.hook}」` : work.desc || '—'}
                    </span>
                    <span className="mt-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 whitespace-nowrap text-[10.5px] text-ink-faint">
                      <span className="flex-shrink-0">{kindText(work.kind, t)}</span>
                      <span className="flex-shrink-0">
                        {formatRecordDate(work.published_at, i18n.language)}
                      </span>
                      {work.series && (
                        <span className="min-w-0 truncate rounded border border-line px-1">
                          {work.series}
                        </span>
                      )}
                      <span className="ml-auto inline-flex flex-shrink-0 items-center gap-2">
                        <span>♥ {formatCompactNumber(work.likes, i18n.language)}</span>
                        <span>★ {formatCompactNumber(work.collects, i18n.language)}</span>
                        <span className="text-ink-secondary">{(work.rate ?? 0).toFixed(1)}%</span>
                      </span>
                    </span>
                  </span>
                </button>
              )
            })}
          </div>
        )}
        {query.isFetchingNextPage && (
          <div className="flex items-center justify-center py-3 text-ink-faint">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          </div>
        )}
        {!query.hasNextPage && works.length > 0 && (
          <div className="py-3 text-center text-[10.5px] text-ink-faint">
            {t('works.end', { count: total })}
          </div>
        )}
      </div>
    </section>
  )
}
