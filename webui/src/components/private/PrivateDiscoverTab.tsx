import { useEffect, useMemo, useState } from 'react'
import {
  BookOpen,
  Download,
  Filter,
  ImagePlus,
  Loader2,
  RefreshCw,
  RotateCcw,
  Search,
  Star,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  proxySourceImageUrl,
  type SourcePluginInfo,
} from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'
import type { DetailTarget } from './PrivateDetailDialog'
import {
  getPluginKindLabel,
  normalizePluginKind,
  PLUGIN_KIND_OPTIONS,
  type SearchResultItem,
} from './types'

interface PrivateDiscoverTabProps {
  queryText: string
  onQueryTextChange: (value: string) => void
  kindFilter: string
  onKindFilterChange: (value: string) => void
  sourceFilter: string
  onSourceFilterChange: (value: string) => void
  activeFeedKey: string
  onQuickBrowseSite: (sourceId: string) => void
  onSelectFeedKey: (feedKey: string) => void
  validPlugins: SourcePluginInfo[]
  pluginsLoadFailed?: boolean
  searching: boolean
  filteredCount: number
  visibleResults: SearchResultItem[]
  lastQuery: string | null
  currentPage: number
  hasMore?: boolean
  blurCovers: boolean
  favoriteKeys: Set<string>
  downloadingKey: string | null
  onOpenReverseSearch: () => void
  onRefreshFeed: () => void
  onSearch: () => void
  onLoadNextPage: () => void
  onOpenDetail: (target: DetailTarget) => void
  onDownloadOffline: (item: SearchResultItem) => void
  onToggleFavorite: (item: SearchResultItem) => void
}

export function PrivateDiscoverTab({
  queryText,
  onQueryTextChange,
  kindFilter,
  onKindFilterChange,
  sourceFilter,
  onSourceFilterChange,
  activeFeedKey,
  onQuickBrowseSite,
  onSelectFeedKey,
  validPlugins,
  pluginsLoadFailed = false,
  searching,
  filteredCount,
  visibleResults,
  lastQuery,
  currentPage,
  hasMore = true,
  blurCovers,
  favoriteKeys,
  downloadingKey,
  onOpenReverseSearch,
  onRefreshFeed,
  onSearch,
  onLoadNextPage,
  onOpenDetail,
  onDownloadOffline,
  onToggleFavorite,
}: PrivateDiscoverTabProps) {
  const availableSources = useMemo(
    () =>
      validPlugins
        .filter(
          (p) =>
            p.enabled !== false &&
            p.health?.status !== 'fail' &&
            !p.manifest.hasReverseSearch &&
            (kindFilter === 'all' || normalizePluginKind(p.manifest.kind) === kindFilter),
        )
        .sort((a, b) => (b.popularity_score ?? 0) - (a.popularity_score ?? 0)),
    [validPlugins, kindFilter],
  )
  const quickSites = availableSources
  useEffect(() => {
    if (
      sourceFilter !== 'all' &&
      !availableSources.some((p) => p.id === sourceFilter)
    ) {
      onSourceFilterChange('all')
    }
  }, [sourceFilter, availableSources, onSourceFilterChange])
  const selectedPlugin =
    sourceFilter !== 'all' ? validPlugins.find((p) => p.id === sourceFilter) : undefined
  const selectedFeeds = selectedPlugin?.manifest.feeds ?? []
  const resolvedActiveFeed =
    activeFeedKey || selectedPlugin?.manifest.defaultFeed || selectedFeeds[0]?.key || ''

  // Local secondary filters for already-fetched search/feed results
  const [localKeyword, setLocalKeyword] = useState('')
  const [localSource, setLocalSource] = useState('all')
  const [localLang, setLocalLang] = useState<'all' | 'zh' | 'non_zh'>('all')
  const [localTag, setLocalTag] = useState('')
  const [localSort, setLocalSort] = useState<'default' | 'title' | 'source'>('default')
  const [hideMetadataOnly, setHideMetadataOnly] = useState(false)
  const [onlyWithCover, setOnlyWithCover] = useState(false)

  const resultSources = useMemo(() => {
    const counts = new Map<string, { id: string; name: string; count: number }>()
    for (const item of visibleResults) {
      const existing = counts.get(item.sourceId)
      if (existing) {
        existing.count += 1
      } else {
        counts.set(item.sourceId, {
          id: item.sourceId,
          name: item.sourceName || item.sourceId,
          count: 1,
        })
      }
    }
    return Array.from(counts.values()).sort((a, b) => b.count - a.count)
  }, [visibleResults])

  const hotTags = useMemo(() => {
    const counts = new Map<string, number>()
    for (const item of visibleResults) {
      for (const raw of item.tags ?? []) {
        const tag = String(raw || '').trim()
        if (!tag) continue
        counts.set(tag, (counts.get(tag) ?? 0) + 1)
      }
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .slice(0, 14)
  }, [visibleResults])

  const hasMetadataItems = useMemo(
    () => visibleResults.some((it) => it.metadataOnly),
    [visibleResults],
  )
  const hasCoverMix = useMemo(() => {
    let withCover = 0
    let withoutCover = 0
    for (const it of visibleResults) {
      if (it.cover) withCover += 1
      else withoutCover += 1
    }
    return withCover > 0 && withoutCover > 0
  }, [visibleResults])

  const hasActiveLocalFilter = Boolean(
    localKeyword.trim() ||
      localSource !== 'all' ||
      localLang !== 'all' ||
      localTag ||
      localSort !== 'default' ||
      hideMetadataOnly ||
      onlyWithCover,
  )

  const resetLocalFilters = () => {
    setLocalKeyword('')
    setLocalSource('all')
    setLocalLang('all')
    setLocalTag('')
    setLocalSort('default')
    setHideMetadataOnly(false)
    setOnlyWithCover(false)
  }

  const displayedResults = useMemo(() => {
    const kw = localKeyword.trim().toLowerCase()
    const cjkRe = /[\u4e00-\u9fff]/
    let list = visibleResults.filter((item) => {
      if (localSource !== 'all' && item.sourceId !== localSource) return false
      if (hideMetadataOnly && item.metadataOnly) return false
      if (onlyWithCover && !item.cover) return false
      if (localTag && !(item.tags ?? []).includes(localTag)) return false
      if (localLang !== 'all') {
        const sample = `${item.title || ''} ${(item.tags ?? []).join(' ')}`
        const hasZh = cjkRe.test(sample)
        if (localLang === 'zh' && !hasZh) return false
        if (localLang === 'non_zh' && hasZh) return false
      }
      if (kw) {
        const hay = `${item.title || ''} ${item.author || ''} ${item.sourceName || ''} ${(item.tags ?? []).join(' ')}`.toLowerCase()
        if (!hay.includes(kw)) return false
      }
      return true
    })

    if (localSort === 'title') {
      list = [...list].sort((a, b) => (a.title || '').localeCompare(b.title || '', 'zh-CN'))
    } else if (localSort === 'source') {
      list = [...list].sort((a, b) =>
        (a.sourceName || a.sourceId).localeCompare(b.sourceName || b.sourceId, 'zh-CN'),
      )
    }
    return list
  }, [
    visibleResults,
    localKeyword,
    localSource,
    localLang,
    localTag,
    localSort,
    hideMetadataOnly,
    onlyWithCover,
  ])

  return (
    <div className="space-y-4">
      <div className="space-y-2.5 rounded-lg border border-line bg-app-surface p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Input
            value={queryText}
            onChange={(e) => onQueryTextChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') onSearch()
            }}
            placeholder="输入作品名、标签、番号（如 SSIS-001 / RJ123456）或粘贴作品链接直达..."
            className="h-8 w-full bg-app-surface-2 text-[12.5px] sm:min-w-[220px] sm:flex-1"
          />
        <Select value={kindFilter} onValueChange={onKindFilterChange}>
          <SelectTrigger className="h-8 flex-1 text-[12px] sm:w-[124px] sm:flex-none">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all" className="text-[12px]">
              全部类型
            </SelectItem>
            {PLUGIN_KIND_OPTIONS.map((opt) => (
              <SelectItem key={opt.value} value={opt.value} className="text-[12px]">
                {opt.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={sourceFilter} onValueChange={onSourceFilterChange}>
          <SelectTrigger className="h-8 flex-1 text-[12px] sm:w-[170px] sm:flex-none">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all" className="text-[12px]">
              {kindFilter === 'all'
                ? `全部外部源 (${availableSources.length})`
                : `全部${getPluginKindLabel(kindFilter)}源 (${availableSources.length})`}
            </SelectItem>
            {availableSources.map((p) => (
              <SelectItem key={p.id} value={p.id} className="text-[12px]">
                {p.pinned ? '★ ' : ''}
                {p.manifest.name || p.id}
                {p.is_popular ? ' [热]' : p.is_frequent ? ' [常]' : ''} ·{' '}
                {p.category_label || getPluginKindLabel(p.manifest.kind)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button variant="outline" size="sm" onClick={onOpenReverseSearch}>
          <ImagePlus className="mr-1.5 h-3.5 w-3.5" />
          以图反搜
        </Button>
        <Button variant="outline" size="sm" disabled={searching} onClick={onRefreshFeed}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
          刷新榜单
        </Button>
        <Button
          size="sm"
          disabled={searching}
          onClick={onSearch}
          className="bg-ink text-app-surface hover:bg-ink/90"
        >
          {searching ? (
            <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
          ) : (
            <Search className="mr-1.5 h-3.5 w-3.5" />
          )}
          聚合搜索
        </Button>
        </div>

        {quickSites.length > 0 && (
          <div className="flex flex-nowrap items-center gap-1.5 overflow-x-auto border-t border-line pt-2.5 pb-0.5 sm:flex-wrap sm:overflow-visible sm:pb-0">
            <span className="mr-0.5 shrink-0 whitespace-nowrap text-[11px] font-medium text-ink-muted">站点直达：</span>
            <button
              type="button"
              disabled={searching}
              onClick={() => onQuickBrowseSite('all')}
              className={cn(
                'h-6 shrink-0 whitespace-nowrap rounded-md px-2 text-[11.5px] transition-colors',
                sourceFilter === 'all'
                  ? 'bg-ink font-medium text-app-surface'
                  : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
              )}
            >
              全部 ({quickSites.length})
            </button>
            {quickSites.slice(0, 18).map((p) => {
              const desc = p.description || p.manifest.description || ''
              const cat = p.category_label || getPluginKindLabel(p.manifest.kind)
              const tip = desc
                ? `${p.manifest.name || p.id}（${cat}）：${desc}`
                : `${p.manifest.name || p.id}（${cat}）`
              return (
                <button
                  key={p.id}
                  type="button"
                  disabled={searching}
                  title={tip}
                  onClick={() => onQuickBrowseSite(p.id)}
                  className={cn(
                    'inline-flex h-6 shrink-0 items-center gap-1 whitespace-nowrap rounded-md px-2 text-[11.5px] transition-colors',
                    sourceFilter === p.id
                      ? 'bg-ink font-medium text-app-surface'
                      : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                  )}
                >
                  {p.pinned && <span className="text-[10px]">★</span>}
                  <span>{p.manifest.name || p.id}</span>
                  {!p.pinned && (p.is_popular || p.is_frequent) && (
                    <span
                      className={cn(
                        'rounded px-1 text-[9.5px] font-medium leading-[14px]',
                        sourceFilter === p.id
                          ? 'bg-app-surface/20 text-app-surface'
                          : p.is_popular
                            ? 'bg-warn-soft text-warn'
                            : 'bg-good-soft text-good',
                      )}
                    >
                      {p.is_popular ? '热' : '常'}
                    </span>
                  )}
                </button>
              )
            })}
            {quickSites.length > 18 && (
              <span className="text-[11px] text-ink-muted">
                +{quickSites.length - 18} 个站点可从上方下拉选择
              </span>
            )}
          </div>
        )}

        {selectedFeeds.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5 border-t border-line pt-2">
            <span className="mr-0.5 text-[11px] font-medium text-ink-muted">
              {selectedPlugin?.manifest.name || selectedPlugin?.id} 榜单：
            </span>
            {selectedFeeds.map((f) => (
              <button
                key={f.key}
                type="button"
                disabled={searching}
                onClick={() => onSelectFeedKey(f.key)}
                className={cn(
                  'h-6 rounded-md px-2.5 text-[11.5px] transition-colors',
                  resolvedActiveFeed === f.key
                    ? 'bg-ink font-medium text-app-surface'
                    : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                )}
              >
                {f.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {filteredCount > 0 && (
        <div className="text-[11.5px] text-ink-muted">
          已由标签屏蔽规则自动隐藏 {filteredCount} 条匹配内容。
        </div>
      )}

      {visibleResults.length > 0 && (
        <div className="space-y-2 rounded-lg border border-line bg-app-surface p-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 text-[11.5px] font-medium text-ink-secondary">
              <Filter className="h-3.5 w-3.5 text-ink-muted" />
              结果筛选
            </span>
            <Input
              value={localKeyword}
              onChange={(e) => setLocalKeyword(e.target.value)}
              placeholder={`在当前 ${visibleResults.length} 条结果中筛选标题 / 作者 / 标签...`}
              className="h-7 w-full bg-app-surface-2 text-[12px] sm:min-w-[200px] sm:flex-1"
            />
            {resultSources.length > 1 && (
              <Select value={localSource} onValueChange={setLocalSource}>
                <SelectTrigger className="h-7 w-[155px] bg-app-surface-2 text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all" className="text-[12px]">
                    全部来源 ({resultSources.length})
                  </SelectItem>
                  {resultSources.map((src) => (
                    <SelectItem key={src.id} value={src.id} className="text-[12px]">
                      {src.name} ({src.count})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            <Select
              value={localLang}
              onValueChange={(v) => setLocalLang(v as 'all' | 'zh' | 'non_zh')}
            >
              <SelectTrigger className="h-7 w-[108px] bg-app-surface-2 text-[11.5px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all" className="text-[12px]">
                  全部语言
                </SelectItem>
                <SelectItem value="zh" className="text-[12px]">
                  仅看中文
                </SelectItem>
                <SelectItem value="non_zh" className="text-[12px]">
                  仅看外文
                </SelectItem>
              </SelectContent>
            </Select>
            <Select
              value={localSort}
              onValueChange={(v) => setLocalSort(v as 'default' | 'title' | 'source')}
            >
              <SelectTrigger className="h-7 w-[112px] bg-app-surface-2 text-[11.5px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="default" className="text-[12px]">
                  默认排序
                </SelectItem>
                <SelectItem value="title" className="text-[12px]">
                  按标题排序
                </SelectItem>
                <SelectItem value="source" className="text-[12px]">
                  按来源分组
                </SelectItem>
              </SelectContent>
            </Select>
            {hasMetadataItems && (
              <button
                type="button"
                onClick={() => setHideMetadataOnly((v) => !v)}
                className={cn(
                  'h-7 rounded-md px-2 text-[11.5px] transition-colors',
                  hideMetadataOnly
                    ? 'bg-ink font-medium text-app-surface'
                    : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                )}
              >
                仅看可直看
              </button>
            )}
            {hasCoverMix && (
              <button
                type="button"
                onClick={() => setOnlyWithCover((v) => !v)}
                className={cn(
                  'h-7 rounded-md px-2 text-[11.5px] transition-colors',
                  onlyWithCover
                    ? 'bg-ink font-medium text-app-surface'
                    : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                )}
              >
                仅看有封面
              </button>
            )}
            <span className="ml-auto text-[11.5px] text-ink-muted">
              显示 {displayedResults.length} / {visibleResults.length} 条
            </span>
            {hasActiveLocalFilter && (
              <Button
                variant="outline"
                size="sm"
                onClick={resetLocalFilters}
                className="h-7 px-2 text-[11.5px]"
              >
                <RotateCcw className="mr-1 h-3 w-3" />
                重置
              </Button>
            )}
          </div>

          {hotTags.length > 0 && (
            <div className="flex flex-nowrap items-center gap-1.5 overflow-x-auto border-t border-line pt-2 pb-0.5 sm:flex-wrap sm:overflow-visible sm:pb-0">
              <span className="shrink-0 whitespace-nowrap text-[11px] text-ink-muted">标签筛选：</span>
              <button
                type="button"
                onClick={() => setLocalTag('')}
                className={cn(
                  'h-5.5 shrink-0 whitespace-nowrap rounded px-2 py-0.5 text-[11px] transition-colors',
                  !localTag
                    ? 'bg-ink font-medium text-app-surface'
                    : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                )}
              >
                全部
              </button>
              {hotTags.map(([tag, cnt]) => (
                <button
                  key={tag}
                  type="button"
                  onClick={() => setLocalTag((prev) => (prev === tag ? '' : tag))}
                  className={cn(
                    'h-5.5 shrink-0 whitespace-nowrap rounded px-2 py-0.5 text-[11px] transition-colors',
                    localTag === tag
                      ? 'bg-ink font-medium text-app-surface'
                      : 'border border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
                  )}
                >
                  {tag} ({cnt})
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {visibleResults.length === 0 ? (
        <div className="rounded-lg border border-line bg-app-surface p-8 text-center text-[12.5px] text-ink-muted">
          {pluginsLoadFailed
            ? '外部插件源加载失败（后端可能正在重启），已开启自动重连，请稍候或点击上方「重新加载」。'
            : validPlugins.length === 0
              ? '尚未导入外部 JS 插件源，请先切换到「外部 JS 插件源」导入插件。'
              : '输入关键词并点击「聚合搜索」（或先选中如 Danbooru / Chub AI 等单个源）开始检索。'}
        </div>
      ) : displayedResults.length === 0 ? (
        <div className="space-y-2 rounded-lg border border-line bg-app-surface p-8 text-center text-[12.5px] text-ink-muted">
          <div>当前筛选条件下没有匹配的结果（原始结果共 {visibleResults.length} 条）。</div>
          <Button variant="outline" size="sm" onClick={resetLocalFilters}>
            <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
            重置结果筛选
          </Button>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {displayedResults.map((item) => {
            const key = `${item.sourceId}:${item.id}`
            const isFav = favoriteKeys.has(key)
            const isDl = downloadingKey === key
            const detailPayload: DetailTarget = {
              sourceId: item.sourceId,
              sourceName: item.sourceName,
              itemId: item.id,
              title: item.title,
              cover: item.cover,
              author: item.author,
              kind: item.kind,
              tags: item.tags,
              pages: item.pages,
            }
            return (
              <div
                key={key}
                className="flex flex-col overflow-hidden rounded-lg border border-line bg-app-surface"
              >
                <div className="relative flex h-40 items-center justify-center overflow-hidden bg-app-surface-2">
                  {item.cover ? (
                    <img
                      src={proxySourceImageUrl(item.sourceId, item.cover)}
                      alt={item.title}
                      referrerPolicy="no-referrer"
                      className={cn(
                        'h-full w-full object-cover transition-all duration-200',
                        blurCovers && 'scale-105 blur-lg brightness-75',
                      )}
                    />
                  ) : normalizePluginKind(item.kind) === 'novel' ? (
                    <div
                      className={cn(
                        'flex h-full w-full flex-col items-center justify-center gap-1.5 bg-app-surface-2 px-6 text-center',
                        blurCovers && 'blur-md',
                      )}
                    >
                      <div className="flex h-24 w-20 flex-col items-center justify-center gap-1 rounded-sm border border-line border-l-4 bg-app-surface px-2 shadow-sm">
                        <BookOpen className="h-4 w-4 text-ink-muted" />
                        <span className="line-clamp-3 text-[10px] leading-tight font-medium text-ink-secondary">
                          {item.title}
                        </span>
                      </div>
                    </div>
                  ) : (
                    <span className="text-[11.5px] text-ink-faint">无封面预览</span>
                  )}
                  <div className="absolute left-2 top-2 flex items-center gap-1">
                    <span className="rounded bg-black/65 px-1.5 py-0.5 text-[10.5px] text-white">
                      {getPluginKindLabel(item.kind || 'gallery')}
                    </span>
                    {item.metadataOnly && (
                      <span className="rounded bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-medium text-warn">
                        资料库
                      </span>
                    )}
                  </div>
                  <span className="absolute bottom-2 right-2 rounded bg-app-surface/90 px-1.5 py-0.5 text-[10.5px] font-medium text-ink">
                    {item.sourceName}
                  </span>
                </div>
                <div className="flex flex-1 flex-col gap-2 p-3">
                  <div
                    onClick={() => onOpenDetail(detailPayload)}
                    className="line-clamp-2 cursor-pointer text-[13px] font-semibold text-ink hover:underline"
                  >
                    {item.title}
                  </div>
                  {item.author && (
                    <div className="text-[11.5px] text-ink-muted">作者：{item.author}</div>
                  )}
                  {item.tags && item.tags.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {item.tags.slice(0, 5).map((tag) => (
                        <button
                          key={tag}
                          type="button"
                          onClick={() => setLocalTag((prev) => (prev === tag ? '' : tag))}
                          title="点击按此标签筛选当前结果"
                          className={cn(
                            'rounded px-1.5 py-0.5 text-[10.5px] transition-colors',
                            localTag === tag
                              ? 'bg-ink text-app-surface'
                              : 'bg-app-surface-2 text-ink-secondary hover:bg-app-surface-3 hover:text-ink',
                          )}
                        >
                          {tag}
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="mt-auto flex items-center gap-1.5 pt-2">
                    <Button
                      size="sm"
                      onClick={() => onOpenDetail(detailPayload)}
                      className="flex-1 bg-ink text-app-surface hover:bg-ink/90"
                    >
                      <BookOpen className="mr-1 h-3.5 w-3.5" />
                      详情 / 阅读
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={isDl}
                      title="离线缓存到本地"
                      onClick={() => onDownloadOffline(item)}
                    >
                      {isDl ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Download className="h-3.5 w-3.5" />
                      )}
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      title={isFav ? '移出私密收藏' : '加入私密收藏'}
                      onClick={() => onToggleFavorite(item)}
                      className={cn(isFav && 'border-warn/40 bg-warn-soft text-warn')}
                    >
                      <Star className={cn('h-3.5 w-3.5', isFav && 'fill-current')} />
                    </Button>
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {visibleResults.length > 0 && lastQuery !== null && (
        <div className="flex justify-center pt-2">
          {hasMore ? (
            <Button variant="outline" size="sm" disabled={searching} onClick={onLoadNextPage}>
              {searching && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              加载下一页（第 {currentPage + 1} 页）
            </Button>
          ) : (
            <span className="text-[12px] text-ink-faint">
              已加载全部内容（共 {visibleResults.length} 条）
            </span>
          )}
        </div>
      )}
    </div>
  )
}
