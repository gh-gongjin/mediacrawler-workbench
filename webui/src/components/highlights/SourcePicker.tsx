import { useState } from 'react'
import { Check, ChevronDown, ChevronRight, Layers, Loader2, Play, Search } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { HighlightSourceItem, HighlightSourceSeries } from '@/types/highlights'
import { clock } from './utils'

export type SourceFilter = 'all' | 'analyzed' | 'pending'
export type SourceView = 'flat' | 'series'

/** 展开某一季时的懒加载结果，键为 ``seasonSourcesKey(剧键, 季号)`` */
export interface SeasonSourcesEntry {
  loading: boolean
  failed: boolean
  items: HighlightSourceItem[]
}

export function seasonSourcesKey(seriesKey: string, season: number) {
  return `${seriesKey}|${season}`
}

interface Props {
  items: HighlightSourceItem[]
  loading: boolean
  /** 拉列表失败时把错误原样带进来，别和「加载中」「空列表」混成一个文案 */
  error?: unknown
  onRetry?: () => void
  /** 分页：与视频生成一致，只探当前页，滚到底再拉下一页 */
  hasMore?: boolean
  loadingMore?: boolean
  onLoadMore?: () => void
  activeId: string
  /** 已勾进候选池的素材（合集可跨素材，切片恒为当前这一条） */
  checked: Set<string>
  /** 只有合集才允许跨素材；切片点行就是切素材 */
  multiEnabled: boolean
  /** 批量一键排队模式下，未分析过的素材也允许勾选 */
  allowUnanalyzedCheck?: boolean
  onToggleMulti?: () => void
  onCheckSeason?: (ids: string[]) => void
  search: string
  only: SourceFilter
  analyzedCount: number
  total: number
  onSearch: (value: string) => void
  onOnly: (value: SourceFilter) => void
  onSelect: (materialId: string) => void
  onCheck: (materialId: string) => void
  onGoLibrary?: () => void
  /** 点封面播放按钮：预览这条源素材本体，不切换选中 */
  onPreview?: (item: HighlightSourceItem) => void
  /** 与视频生成同款两档：全部素材 / 按剧分组 */
  view: SourceView
  onView: (view: SourceView) => void
  series: HighlightSourceSeries[]
  seriesLoose: number
  seriesLoading: boolean
  seriesError?: unknown
  onRetrySeries?: () => void
  /** 展开某季后才拉逐集明细，键见 seasonSourcesKey */
  seasonEntries: Record<string, SeasonSourcesEntry>
  onToggleSeason: (seriesKey: string, season: number) => void
}

interface RowProps {
  item: HighlightSourceItem
  active: boolean
  on: boolean
  multiEnabled: boolean
  allowUnanalyzedCheck?: boolean
  onSelect: (materialId: string) => void
  onCheck: (materialId: string) => void
  onPreview?: (item: HighlightSourceItem) => void
}

function SourceRow({
  item,
  active,
  on,
  multiEnabled,
  allowUnanalyzedCheck,
  onSelect,
  onCheck,
  onPreview,
}: RowProps) {
  const { t } = useTranslation('highlights')
  // 未分析的素材没有候选段，勾进合集只会得到一个 404，但批量一键排队允许未分析素材
  const canCheck = Boolean(allowUnanalyzedCheck) || item.analyzed
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onSelect(item.material_id)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onSelect(item.material_id)
        }
      }}
      aria-pressed={active}
      data-source={item.material_id}
      data-checked={on ? '1' : '0'}
      data-analyzed={canCheck ? '1' : '0'}
      className={cn(
        'flex w-full cursor-pointer items-center gap-2.5 rounded-[9px] border p-1.5 text-left transition-colors',
        active || on
          ? 'border-line-strong bg-app-surface-2'
          : 'border-transparent hover:border-line hover:bg-app-surface-2',
      )}
    >
      {multiEnabled && (
        <button
          type="button"
          disabled={!canCheck}
          onClick={(event) => {
            event.stopPropagation()
            onCheck(item.material_id)
          }}
          aria-pressed={on}
          aria-label={item.title}
          title={canCheck ? undefined : t('sources.needAnalyze')}
          className={cn(
            'flex h-[15px] w-[15px] flex-none items-center justify-center rounded-[4px] border-[1.5px] transition-colors',
            on
              ? 'border-ink bg-ink text-app-surface'
              : 'border-line-strong bg-app-surface text-transparent',
            !canCheck && 'cursor-not-allowed opacity-35',
          )}
        >
          <Check className="h-2.5 w-2.5" />
        </button>
      )}

      <div className="relative h-[38px] w-16 flex-none overflow-hidden rounded-md bg-app-surface-3">
        {item.cover ? (
          <img src={item.cover} alt="" className="h-full w-full object-cover" loading="lazy" />
        ) : (
          <span className="flex h-full w-full items-center justify-center bg-gradient-to-br from-app-surface-3 to-app-surface-2 text-ink-faint">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-4 w-4">
              <rect x="2" y="5" width="14" height="14" rx="2" />
              <path d="m18 9 4-2v10l-4-2z" />
            </svg>
          </span>
        )}
        <button
          type="button"
          aria-label={t('sources.play')}
          title={t('sources.play')}
          onClick={(event) => {
            event.stopPropagation()
            onPreview?.(item)
          }}
          className="absolute inset-0 m-auto flex h-6 w-6 items-center justify-center rounded-full bg-black/55 text-white transition-colors hover:bg-black/75"
        >
          <Play className="h-3 w-3" />
        </button>
        {item.duration > 0 && (
          <em className="absolute bottom-0.5 right-0.5 rounded-sm bg-black/55 px-1 py-px font-mono text-[9.5px] not-italic text-white">
            {clock(item.duration)}
          </em>
        )}
      </div>

      <div className="min-w-0 flex-1 space-y-0.5">
        <div
          className="truncate text-[12.5px] font-medium text-ink"
          title={item.title || item.material_id}
        >
          {item.title || item.material_id}
        </div>
        <div className="truncate text-[11px] text-ink-muted">
          {[item.author, item.platform, item.width ? `${item.width}×${item.height}` : '']
            .filter(Boolean)
            .join(' · ')}
        </div>
      </div>

      <span
        className={cn(
          'flex-none self-start rounded border px-1.5 py-px text-[10px] font-semibold',
          item.analyzed
            ? 'border-good/25 bg-good-soft text-good'
            : 'border-line bg-app-surface-3 text-ink-faint',
        )}
      >
        {item.analyzed
          ? t('sources.doneTag', { count: item.segment_count })
          : t('sources.todoTag')}
      </span>
    </div>
  )
}

export function SourcePicker({
  items,
  loading,
  error,
  onRetry,
  hasMore,
  loadingMore,
  onLoadMore,
  activeId,
  checked,
  multiEnabled,
  allowUnanalyzedCheck,
  onToggleMulti,
  onCheckSeason,
  search,
  only,
  analyzedCount,
  total,
  onSearch,
  onOnly,
  onSelect,
  onCheck,
  onGoLibrary,
  onPreview,
  view,
  onView,
  series,
  seriesLoose,
  seriesLoading,
  seriesError,
  onRetrySeries,
  seasonEntries,
  onToggleSeason,
}: Props) {
  const { t } = useTranslation('highlights')
  const [openSeries, setOpenSeries] = useState<Set<string>>(new Set())
  const [openSeasons, setOpenSeasons] = useState<Set<string>>(new Set())
  const chips: { key: SourceFilter; label: string }[] = [
    { key: 'all', label: t('sources.all') },
    { key: 'analyzed', label: t('sources.analyzed') },
    { key: 'pending', label: t('sources.pending') },
  ]

  const toggleSeries = (key: string) =>
    setOpenSeries((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  const toggleSeason = (key: string, season: number) => {
    const target = seasonSourcesKey(key, season)
    setOpenSeasons((prev) => {
      const next = new Set(prev)
      if (next.has(target)) next.delete(target)
      else next.add(target)
      return next
    })
    onToggleSeason(key, season)
  }

  const renderSeasonClips = (key: string, season: number) => {
    const entry = seasonEntries[seasonSourcesKey(key, season)]
    if (!entry || entry.loading) {
      return (
        <div className="flex items-center gap-2 py-2 pl-2 text-[11px] text-ink-muted">
          <Loader2 className="h-3 w-3 animate-spin" />
          {t('sources.seasonLoading')}
        </div>
      )
    }
    if (entry.failed) {
      return (
        <button
          type="button"
          onClick={() => onToggleSeason(key, season)}
          className="w-full py-2 pl-2 text-left text-[11px] text-bad hover:underline"
        >
          {t('sources.seasonFailed')}
        </button>
      )
    }
    if (entry.items.length === 0) {
      return <p className="py-2 pl-2 text-[11px] text-ink-faint">{t('sources.seasonEmpty')}</p>
    }
    const seasonIds = entry.items.map((item) => item.material_id)
    const allChecked =
      seasonIds.length > 0 && seasonIds.every((id) => checked.has(id))
    return (
      <div className="flex flex-col gap-0.5">
        {multiEnabled && onCheckSeason && seasonIds.length > 0 && (
          <div className="mb-0.5 flex items-center justify-end pr-1">
            <button
              type="button"
              onClick={() => onCheckSeason(seasonIds)}
              className="rounded border border-line bg-app-surface px-1.5 py-[1px] text-[10.5px] text-ink-secondary hover:border-line-strong"
            >
              {allChecked ? t('sources.uncheckSeason') : t('sources.checkSeason', { count: seasonIds.length })}
            </button>
          </div>
        )}
        {entry.items.map((item) => (
          <SourceRow
            key={item.material_id}
            item={item}
            active={item.material_id === activeId}
            on={multiEnabled && checked.has(item.material_id)}
            multiEnabled={multiEnabled}
            allowUnanalyzedCheck={allowUnanalyzedCheck}
            onSelect={onSelect}
            onCheck={onCheck}
            onPreview={onPreview}
          />
        ))}
      </div>
    )
  }

  const seasonLabel = (season: number) =>
    season > 0 ? t('sources.seasonLabel', { season }) : t('sources.seasonNone')

  return (
    <section className="flex min-h-[360px] flex-col overflow-hidden rounded-xl border border-line bg-app-surface shadow-card xl:min-h-0">
      <div className="flex flex-none items-center justify-between gap-2 border-b border-line px-3.5 py-3">
        <h2 className="text-[13px] font-semibold text-ink">{t('sources.title')}</h2>
        <div className="flex items-center gap-2">
          {onToggleMulti && (
            <button
              type="button"
              onClick={onToggleMulti}
              aria-pressed={multiEnabled}
              className={cn(
                'rounded-md border px-2 py-0.5 text-[11px] transition-colors',
                multiEnabled
                  ? 'border-ink bg-ink text-app-surface'
                  : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
              )}
            >
              {multiEnabled ? t('sources.batchDone') : t('sources.batchSelect')}
            </button>
          )}
          {onGoLibrary && (
            <button
              type="button"
              onClick={onGoLibrary}
              className="text-[11.5px] text-info hover:underline"
            >
              {t('sources.toLibrary')}
            </button>
          )}
        </div>
      </div>

      <div className="flex-none px-3 pt-2.5">
        <div className="grid grid-cols-2 gap-0.5 rounded-lg border border-line bg-app-surface-2 p-0.5">
          {(['flat', 'series'] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => onView(key)}
              aria-pressed={view === key}
              data-source-view={key}
              className={cn(
                'rounded-md px-2 py-1 text-[11.5px] transition-colors',
                view === key
                  ? 'bg-app-surface font-medium text-ink shadow-card'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              {key === 'series' ? t('sources.viewGroup') : t('sources.viewFlat')}
            </button>
          ))}
        </div>
      </div>

      {view === 'flat' && (
        <>
          <div className="relative mx-3 mb-2 mt-2.5">
            <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-ink-faint" />
            <input
              value={search}
              onChange={(event) => onSearch(event.target.value)}
              placeholder={t('sources.search')}
              className="h-8 w-full rounded-lg border border-line bg-app-surface-2 pl-7 pr-2.5 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-line-strong focus:bg-app-surface"
            />
          </div>

          <div className="flex flex-wrap gap-1.5 px-3 pb-2.5">
            {chips.map((chip) => (
              <button
                key={chip.key}
                type="button"
                onClick={() => onOnly(chip.key)}
                className={cn(
                  'rounded-full border px-2.5 py-[3px] text-[11.5px] transition-colors',
                  only === chip.key
                    ? 'border-ink bg-ink text-app-surface'
                    : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                )}
              >
                {chip.label}
              </button>
            ))}
          </div>

          <p className="px-3 pb-2 text-[11px] leading-[1.5] text-ink-faint">
            {multiEnabled ? t('sources.hintMulti') : t('sources.hint')}
          </p>
        </>
      )}

      <div
        className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2.5 pb-2.5"
        onScroll={(event) => {
          if (view !== 'flat') return
          const el = event.currentTarget
          if (!hasMore || loadingMore || !onLoadMore) return
          // 距底部不足 80px 就预取下一页，滚动时不会看到断档
          if (el.scrollTop + el.clientHeight >= el.scrollHeight - 80) onLoadMore()
        }}
      >
        {view === 'series' ? (
          seriesLoading ? (
            <div className="flex items-center justify-center gap-2 py-10 text-[12px] text-ink-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t('sources.seriesLoading')}
            </div>
          ) : seriesError ? (
            <div className="flex flex-col items-center gap-1.5 px-2 py-8 text-center">
              <p className="text-[11.5px] font-medium text-bad">{t('sources.seriesFailed')}</p>
              <p className="max-w-[230px] break-words text-[11px] leading-[1.5] text-ink-faint">
                {getApiErrorMessage(seriesError)}
              </p>
              {onRetrySeries && (
                <button
                  type="button"
                  onClick={onRetrySeries}
                  className="mt-0.5 rounded-md border border-line-strong px-2.5 py-1 text-[11.5px] text-ink-secondary transition-colors hover:bg-app-surface-2"
                >
                  {t('sources.retry')}
                </button>
              )}
            </div>
          ) : series.length === 0 ? (
            <div className="flex flex-col items-center gap-1.5 px-3 py-10 text-center">
              <Layers className="h-6 w-6 text-ink-faint" />
              <b className="text-[12.5px] font-medium text-ink-secondary">{t('sources.seriesEmpty')}</b>
              <p className="text-[11.5px] leading-5 text-ink-faint">{t('sources.seriesEmptyHint')}</p>
              <button
                type="button"
                onClick={() => onView('flat')}
                className="mt-1 rounded-md border border-line-strong px-2.5 py-1 text-[11.5px] text-ink-secondary transition-colors hover:bg-app-surface-2"
              >
                {t('sources.viewFlatAction')}
              </button>
            </div>
          ) : (
            <div className="flex flex-col gap-1">
              {series.map((item) => {
                const open = openSeries.has(item.key)
                return (
                  <div
                    key={item.key}
                    className="rounded-lg border border-transparent hover:border-line"
                  >
                    <button
                      type="button"
                      onClick={() => toggleSeries(item.key)}
                      aria-expanded={open}
                      data-series={item.key}
                      className="flex w-full items-center gap-1.5 rounded-lg px-2 py-2 text-left hover:bg-app-surface-2"
                    >
                      {open ? (
                        <ChevronDown className="h-3.5 w-3.5 flex-none text-ink-faint" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 flex-none text-ink-faint" />
                      )}
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12.5px] font-medium text-ink">
                          {item.name}
                        </span>
                        <span className="mt-0.5 block truncate text-[10.5px] text-ink-faint">
                          {t('sources.seriesMeta', {
                            count: item.count,
                            analyzed: item.analyzed,
                          })}
                          {item.platform_label && item.platform_label !== item.name
                            ? ` · ${item.platform_label}`
                            : ''}
                        </span>
                      </span>
                    </button>
                    {open && (
                      <div className="flex flex-col gap-0.5 pb-1.5 pl-4 pr-2">
                        {item.seasons.map((season) => {
                          const key = seasonSourcesKey(item.key, season.season)
                          const seasonOpen = openSeasons.has(key)
                          return (
                            <div key={key}>
                              <button
                                type="button"
                                onClick={() => toggleSeason(item.key, season.season)}
                                aria-expanded={seasonOpen}
                                data-season={key}
                                className="flex w-full items-center gap-1.5 rounded-md px-1.5 py-1 text-left hover:bg-app-surface-2"
                              >
                                {seasonOpen ? (
                                  <ChevronDown className="h-3 w-3 flex-none text-ink-faint" />
                                ) : (
                                  <ChevronRight className="h-3 w-3 flex-none text-ink-faint" />
                                )}
                                <span className="flex-none text-[12px] text-ink">
                                  {seasonLabel(season.season)}
                                </span>
                                <span className="flex-none text-[10.5px] text-ink-faint">
                                  {t('sources.seasonMeta', {
                                    count: season.count,
                                    analyzed: season.analyzed,
                                  })}
                                </span>
                                {season.episode_min > 0 && (
                                  <span className="min-w-0 truncate font-mono text-[10.5px] text-ink-faint">
                                    {t('sources.seasonRange', {
                                      min: season.episode_min,
                                      max: season.episode_max,
                                    })}
                                  </span>
                                )}
                                {season.missing.length > 0 && (
                                  <em
                                    title={t('sources.seasonMissingTitle', {
                                      list: season.missing.join('、'),
                                    })}
                                    className="flex-none rounded bg-warn-soft px-1 py-[1px] font-sans text-[9.5px] not-italic text-warn"
                                  >
                                    {t('sources.seasonMissing', { count: season.missing.length })}
                                  </em>
                                )}
                              </button>
                              {seasonOpen && (
                                <div className="mt-0.5 pl-3">
                                  {renderSeasonClips(item.key, season.season)}
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                )
              })}
              {seriesLoose > 0 && (
                <p className="px-2 pb-1 pt-2 text-[10.5px] leading-4 text-ink-faint">
                  {t('sources.looseHint', { count: seriesLoose })}
                </p>
              )}
            </div>
          )
        ) : error ? (
          <div className="flex flex-col items-center gap-1.5 px-2 py-6 text-center">
            <p className="text-[11.5px] font-medium text-bad">{t('sources.loadFailed')}</p>
            <p className="max-w-[230px] break-words text-[11px] leading-[1.5] text-ink-faint">
              {getApiErrorMessage(error)}
            </p>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="mt-0.5 rounded-md border border-line-strong px-2.5 py-1 text-[11.5px] text-ink-secondary transition-colors hover:bg-app-surface-2"
              >
                {t('sources.retry')}
              </button>
            )}
          </div>
        ) : loading ? (
          <div className="flex items-center justify-center gap-2 px-2 py-6 text-[11.5px] text-ink-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            {t('sources.loading')}
          </div>
        ) : items.length === 0 ? (
          <p className="px-2 py-6 text-center text-[11.5px] text-ink-muted">{t('sources.empty')}</p>
        ) : null}
        {view === 'flat' &&
          items.map((item) => (
            <SourceRow
              key={item.material_id}
              item={item}
              active={item.material_id === activeId}
              on={multiEnabled && checked.has(item.material_id)}
              multiEnabled={multiEnabled}
              allowUnanalyzedCheck={allowUnanalyzedCheck}
              onSelect={onSelect}
              onCheck={onCheck}
              onPreview={onPreview}
            />
          ))}
        {view === 'flat' && loadingMore && (
          <div className="flex items-center justify-center gap-2 py-2 text-[11px] text-ink-muted">
            <Loader2 className="h-3 w-3 animate-spin" />
            {t('sources.loadingMore')}
          </div>
        )}
      </div>

      <div className="flex flex-none items-center justify-between border-t border-line px-3 py-2 text-[11.5px] text-ink-muted">
        <span>
          {multiEnabled ? (
            <>
              {t('sources.pickedIn')}{' '}
              <b className="font-semibold text-ink">{checked.size}</b> {t('sources.unit')}
            </>
          ) : (
            <>
              {t('sources.analyzedCount')}{' '}
              <b className="font-semibold text-ink">{analyzedCount}</b> {t('sources.unit')}
            </>
          )}
        </span>
        <span>
          {total} {t('sources.unit')}
        </span>
      </div>
    </section>
  )
}
