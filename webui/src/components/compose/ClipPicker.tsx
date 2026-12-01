import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { useState, type UIEvent } from 'react'
import {
  ChevronDown,
  ChevronRight,
  Clapperboard,
  FolderInput,
  Layers,
  Loader2,
  Plus,
  Search,
  Trash2,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { VideoComposeClipItem, VideoComposeSeriesItem } from '@/types/videoCompose'
import { formatClipSpec, formatDuration, resolveMediaUrl, retryThumbOnce } from './utils'
import { videoComposeApi } from '@/lib/api'

export type PickerSource = 'all' | 'video' | 'social' | 'web' | 'local' | 'compose'

/** 展开某一季时加载到的片段（按「剧键|季号」缓存） */
export interface SeasonClipsEntry {
  loading: boolean
  failed: boolean
  items: VideoComposeClipItem[]
}

export function seasonKey(seriesKey: string, season: number) {
  return `${seriesKey}|${season}`
}

interface ClipPickerProps {
  items: VideoComposeClipItem[]
  counts: Record<string, number>
  loading: boolean
  failed: boolean
  /** 正在取下一页（分页加载中） */
  loadingMore: boolean
  /** 后端还有没返回的素材 */
  hasMore: boolean
  source: PickerSource
  keyword: string
  addedKeys: Set<string>
  addedCount: number
  /** 按剧分组的目录（剧 → 季） */
  series: VideoComposeSeriesItem[]
  /** 没有归入任何剧的片段数 */
  seriesLoose: number
  seriesLoading: boolean
  seriesFailed: boolean
  seasonClips: Record<string, SeasonClipsEntry>
  onSourceChange: (source: PickerSource) => void
  onKeywordChange: (keyword: string) => void
  onToggle: (item: VideoComposeClipItem) => void
  onImport: () => void
  onGoLibrary: () => void
  onLoadMore: () => void
  onRetry: () => void
  onRetrySeries: () => void
  /** 展开/收起某一季：展开时由上层拉这一季的片段 */
  onToggleSeason: (seriesKey: string, season: number) => void
  /** 把某一季的片段全部加入（不足部分由上层按集补齐） */
  onAddSeason: (seriesKey: string, season: number) => void
}

const SOURCES: PickerSource[] = ['all', 'video', 'social', 'web', 'local', 'compose']

function ClipRow({
  item,
  added,
  onToggle,
  t,
}: {
  item: VideoComposeClipItem
  added: boolean
  onToggle: (item: VideoComposeClipItem) => void
  t: TFunction<'compose'>
}) {
  return (
    <button
      type="button"
      onClick={() => onToggle(item)}
      title={item.title}
      aria-label={added ? t('picker.remove') : t('picker.add')}
      className={cn(
        'group flex items-start gap-2.5 rounded-lg border px-2 py-2 text-left transition-colors',
        added
          ? 'border-info/40 bg-info-soft/60'
          : 'border-transparent hover:border-line hover:bg-app-surface-2',
      )}
    >
      <span className="relative h-[42px] w-[72px] flex-none overflow-hidden rounded-md bg-app-surface-3">
        <img
          src={resolveMediaUrl(item.thumb_url, videoComposeApi.clipThumbUrl(item.kind, item.id))}
          alt=""
          loading="lazy"
          className="h-full w-full object-cover"
          onError={(event) =>
            retryThumbOnce(event, videoComposeApi.clipThumbUrl(item.kind, item.id))
          }
        />
        <em className="absolute bottom-0.5 right-0.5 rounded bg-black/55 px-1 font-mono text-[9.5px] not-italic text-white">
          {formatDuration(item.duration)}
        </em>
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="truncate text-[12.5px] font-medium text-ink" title={item.title}>
            {item.title}
          </span>
          {added && (
            <em className="flex-none rounded bg-info/15 px-1 py-[1px] font-sans text-[9.5px] font-medium not-italic text-info">
              {t('picker.addedShort')}
            </em>
          )}
        </span>
        <span className="mt-1 flex items-center gap-1.5 text-[10.5px] text-ink-faint">
          {item.author && (
            <>
              <span className="max-w-[42%] truncate">{item.author}</span>
              <span>·</span>
            </>
          )}
          <span className="truncate">{item.platform_label || t('picker.local')}</span>
          <span>·</span>
          <span className="flex-none font-mono">{formatClipSpec(item)}</span>
        </span>
      </span>
      <span
        className={cn(
          'mt-1 flex h-5 w-5 flex-none items-center justify-center rounded-full border transition-colors',
          added
            ? 'border-info bg-info text-white'
            : 'border-line text-ink-faint group-hover:border-line-strong group-hover:text-ink-secondary',
        )}
      >
        {added ? <Trash2 className="h-3 w-3" /> : <Plus className="h-3 w-3" />}
      </span>
    </button>
  )
}

export function ClipPicker({
  items,
  counts,
  loading,
  failed,
  loadingMore,
  hasMore,
  source,
  keyword,
  addedKeys,
  addedCount,
  series,
  seriesLoose,
  seriesLoading,
  seriesFailed,
  seasonClips,
  onSourceChange,
  onKeywordChange,
  onToggle,
  onImport,
  onGoLibrary,
  onLoadMore,
  onRetry,
  onRetrySeries,
  onToggleSeason,
  onAddSeason,
}: ClipPickerProps) {
  const { t } = useTranslation('compose')
  const [mode, setMode] = useState<'series' | 'flat'>('flat')
  const [openSeries, setOpenSeries] = useState<Set<string>>(() => new Set())
  const [openSeasons, setOpenSeasons] = useState<Set<string>>(() => new Set())

  // 滚到接近底部就取下一页：素材上千条时不必一次全拉
  const handleScroll = (event: UIEvent<HTMLDivElement>) => {
    if (mode !== 'flat') return
    const target = event.currentTarget
    if (!hasMore || loadingMore) return
    if (target.scrollHeight - target.scrollTop - target.clientHeight < 160) {
      onLoadMore()
    }
  }

  const toggleSeries = (key: string) => {
    setOpenSeries((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const toggleSeason = (key: string, season: number) => {
    const target = seasonKey(key, season)
    setOpenSeasons((current) => {
      const next = new Set(current)
      if (next.has(target)) next.delete(target)
      else next.add(target)
      return next
    })
    if (!openSeasons.has(target)) onToggleSeason(key, season)
  }

  const seasonLabel = (season: number) =>
    season > 0 ? t('picker.seasonLabel', { season }) : t('picker.seasonNone')

  const renderSeasonClips = (key: string, season: number) => {
    const entry = seasonClips[seasonKey(key, season)]
    if (!entry || entry.loading) {
      return (
        <div className="flex items-center gap-1.5 py-2 pl-2 text-[11px] text-ink-muted">
          <Loader2 className="h-3 w-3 animate-spin" />
          {t('picker.seasonLoading')}
        </div>
      )
    }
    if (entry.failed) {
      return (
        <button
          type="button"
          onClick={() => onToggleSeason(key, season)}
          className="py-2 pl-2 text-left text-[11px] text-bad hover:underline"
        >
          {t('picker.seasonFailed')}
        </button>
      )
    }
    if (entry.items.length === 0) {
      return <p className="py-2 pl-2 text-[11px] text-ink-faint">{t('picker.seasonEmpty')}</p>
    }
    return (
      <div className="flex flex-col gap-1">
        {entry.items.map((item) => (
          <ClipRow
            key={`${item.kind}:${item.id}`}
            item={item}
            added={addedKeys.has(`${item.kind}:${item.id}`)}
            onToggle={onToggle}
            t={t}
          />
        ))}
      </div>
    )
  }

  return (
    <section className="flex min-h-0 flex-1 flex-col rounded-xl border border-line bg-app-surface">
      <div className="flex flex-none items-center justify-between gap-2 border-b border-line px-3.5 py-2.5">
        <h2 className="text-[13px] font-semibold text-ink">{t('picker.title')}</h2>
        <Button variant="outline" size="sm" className="h-7 gap-1 px-2 text-[11.5px]" onClick={onImport}>
          <FolderInput className="h-3.5 w-3.5" />
          {t('picker.import')}
        </Button>
      </div>

      <div className="flex-none px-3.5 pt-2.5">
        <div className="grid grid-cols-2 gap-0.5 rounded-lg border border-line bg-app-surface-2 p-0.5">
          {(['flat', 'series'] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setMode(key)}
              aria-pressed={mode === key}
              className={cn(
                'rounded-md px-2 py-1 text-[11.5px] transition-colors',
                mode === key
                  ? 'bg-app-surface font-medium text-ink shadow-card'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              {key === 'series' ? t('picker.viewGroup') : t('picker.viewFlat')}
            </button>
          ))}
        </div>

        {mode === 'flat' && (
          <>
            <div className="relative mt-2.5">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
              <input
                value={keyword}
                onChange={(event) => onKeywordChange(event.target.value)}
                placeholder={t('picker.search')}
                autoComplete="off"
                className="h-8 w-full rounded-lg border border-line bg-app-surface-2 pl-8 pr-2.5 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
              />
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {SOURCES.map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => onSourceChange(key)}
                  className={cn(
                    'rounded-full border px-2.5 py-[3px] text-[11.5px] transition-colors',
                    source === key
                      ? 'border-ink bg-ink text-app-surface'
                      : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong hover:text-ink',
                  )}
                >
                  {t(`picker.${key}`)}
                  <span className="ml-1 font-mono text-[10px] opacity-70">{counts[key] ?? 0}</span>
                </button>
              ))}
            </div>
            <p className="mt-2 text-[11px] leading-4 text-ink-faint">{t('picker.hint')}</p>
          </>
        )}
      </div>

      <div
        className="min-h-0 flex-1 overflow-y-auto px-2 pb-2 pt-2"
        onScroll={handleScroll}
      >
        {mode === 'series' ? (
          seriesLoading ? (
            <div className="flex items-center justify-center gap-2 py-10 text-[12px] text-ink-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t('picker.seriesLoading')}
            </div>
          ) : seriesFailed ? (
            <div className="flex flex-col items-center gap-2 py-10 text-[12px] text-ink-muted">
              <span>{t('picker.seriesFailed')}</span>
              <Button variant="outline" size="sm" className="h-7" onClick={onRetrySeries}>
                {t('picker.retry')}
              </Button>
            </div>
          ) : series.length === 0 ? (
            <div className="flex flex-col items-center gap-1.5 px-4 py-10 text-center">
              <Layers className="h-6 w-6 text-ink-faint" />
              <b className="text-[12.5px] font-medium text-ink-secondary">{t('picker.seriesEmpty')}</b>
              <p className="text-[11.5px] leading-5 text-ink-faint">{t('picker.seriesEmptyHint')}</p>
              <Button
                variant="outline"
                size="sm"
                className="mt-1 h-7"
                onClick={() => setMode('flat')}
              >
                {t('picker.viewFlatAction')}
              </Button>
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
                      title={item.name}
                      className="flex w-full items-center gap-1.5 rounded-lg px-2 py-2 text-left hover:bg-app-surface-2"
                    >
                      {open ? (
                        <ChevronDown className="h-3.5 w-3.5 flex-none text-ink-faint" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 flex-none text-ink-faint" />
                      )}
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12.5px] font-medium text-ink" title={item.name}>
                          {item.name}
                        </span>
                        <span className="mt-0.5 block truncate text-[10.5px] text-ink-faint">
                          {t('picker.seriesMeta', {
                            count: item.count,
                            seasons: item.seasons.length,
                          })}
                          {item.platform_label ? ` · ${item.platform_label}` : ''}
                        </span>
                      </span>
                    </button>
                    {open && (
                      <div className="flex flex-col gap-0.5 pb-1.5 pl-4 pr-2">
                        {item.seasons.map((season) => {
                          const key = seasonKey(item.key, season.season)
                          const seasonOpen = openSeasons.has(key)
                          return (
                            <div key={key}>
                              <div className="flex items-center gap-1.5 rounded-md px-1.5 py-1 hover:bg-app-surface-2">
                                <button
                                  type="button"
                                  onClick={() => toggleSeason(item.key, season.season)}
                                  aria-expanded={seasonOpen}
                                  className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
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
                                    {t('picker.seasonMeta', { count: season.count })}
                                  </span>
                                  {season.episode_min > 0 && (
                                    <span className="min-w-0 truncate font-mono text-[10.5px] text-ink-faint">
                                      {t('picker.seasonRange', {
                                        min: season.episode_min,
                                        max: season.episode_max,
                                      })}
                                    </span>
                                  )}
                                  {season.missing.length > 0 && (
                                    <em
                                      title={t('picker.seasonMissingTitle', {
                                        list: season.missing.join('、'),
                                      })}
                                      className="flex-none rounded bg-warn-soft px-1 py-[1px] font-sans text-[9.5px] not-italic text-warn"
                                    >
                                      {t('picker.seasonMissing', { count: season.missing.length })}
                                    </em>
                                  )}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => onAddSeason(item.key, season.season)}
                                  title={t('picker.addSeason')}
                                  className="flex flex-none items-center gap-0.5 rounded border border-line px-1.5 py-[2px] text-[10.5px] text-ink-muted hover:border-line-strong hover:text-ink"
                                >
                                  <Layers className="h-3 w-3" />
                                  {t('picker.addSeason')}
                                </button>
                              </div>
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
                  {t('picker.looseHint', { count: seriesLoose })}
                </p>
              )}
            </div>
          )
        ) : loading && items.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-10 text-[12px] text-ink-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            {t('picker.loading')}
          </div>
        ) : failed ? (
          <div className="flex flex-col items-center gap-2 py-10 text-[12px] text-ink-muted">
            <span>{t('picker.failed')}</span>
            <Button variant="outline" size="sm" className="h-7" onClick={onRetry}>
              {t('picker.retry')}
            </Button>
          </div>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center gap-1.5 px-4 py-10 text-center">
            <Clapperboard className="h-6 w-6 text-ink-faint" />
            <b className="text-[12.5px] font-medium text-ink-secondary">{t('picker.empty')}</b>
            <p className="text-[11.5px] leading-5 text-ink-faint">{t('picker.emptyHint')}</p>
          </div>
        ) : (
          <div className="flex flex-col gap-1">
            {items.map((item) => (
              <ClipRow
                key={`${item.kind}:${item.id}`}
                item={item}
                added={addedKeys.has(`${item.kind}:${item.id}`)}
                onToggle={onToggle}
                t={t}
              />
            ))}
          </div>
        )}
        {mode === 'flat' && !loading && !failed && items.length > 0 && (
          <div className="flex items-center justify-center gap-1.5 py-3 text-[11px] text-ink-faint">
            {loadingMore ? (
              <>
                <Loader2 className="h-3 w-3 animate-spin" />
                {t('picker.loadingMore')}
              </>
            ) : hasMore ? (
              <button type="button" className="text-info hover:underline" onClick={onLoadMore}>
                {t('picker.loadMore')}
              </button>
            ) : (
              <span>{t('picker.allLoaded', { count: items.length })}</span>
            )}
          </div>
        )}
      </div>

      <div className="flex flex-none items-center justify-between gap-2 border-t border-line px-3.5 py-2 text-[11.5px] text-ink-muted">
        <span>{t('picker.added', { count: addedCount })}</span>
        <button type="button" className="text-info hover:underline" onClick={onGoLibrary}>
          {t('picker.goLibrary')}
        </button>
      </div>
    </section>
  )
}
