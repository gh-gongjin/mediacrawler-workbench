import { useCallback, useEffect, useMemo, useState } from 'react'
import { Eye, Flame, Loader2, Play, Plus, RefreshCw, Search } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { liveApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import type { LiveCategoryItem, LivePlatformItem, LiveRecommendItem, LiveRoom } from '@/types/live'

interface LiveDiscoverPanelProps {
  platforms: LivePlatformItem[]
  rooms: LiveRoom[]
  addingRoom: boolean
  onFollow: (item: LiveRecommendItem) => void
  onWatchNow: (item: LiveRecommendItem) => void
}

const PREFERRED_ORDER = ['douyin', 'bilibili', 'douyu', 'huya', 'acfun', 'cc']
const FALLBACK_LABELS: Record<string, string> = {
  douyin: '抖音',
  bilibili: '哔哩哔哩',
  douyu: '斗鱼',
  huya: '虎牙',
  acfun: 'AcFun',
  cc: '网易 CC',
}
const MAX_COLLAPSED_CATEGORIES = 12

function formatOnline(value: number): string {
  if (!value || value <= 0) return ''
  if (value >= 10000) return `${(value / 10000).toFixed(1).replace(/\.0$/, '')}万`
  return String(value)
}

export function LiveDiscoverPanel({
  platforms,
  rooms,
  addingRoom,
  onFollow,
  onWatchNow,
}: LiveDiscoverPanelProps) {
  const availablePlatforms = useMemo(() => {
    const withRecommend = platforms.filter((p) => p.capabilities?.includes('recommend'))
    if (withRecommend.length > 0) {
      return [...withRecommend]
        .sort((a, b) => {
          const ia = PREFERRED_ORDER.indexOf(a.id)
          const ib = PREFERRED_ORDER.indexOf(b.id)
          const ra = ia === -1 ? 999 : ia
          const rb = ib === -1 ? 999 : ib
          return ra - rb
        })
        .map((p) => ({ id: p.id, label: p.name || FALLBACK_LABELS[p.id] || p.id }))
    }
    return PREFERRED_ORDER.map((id) => ({ id, label: FALLBACK_LABELS[id] || id }))
  }, [platforms])

  const [platform, setPlatform] = useState<string>(() => availablePlatforms[0]?.id || 'douyin')
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<LiveRecommendItem[]>([])
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState('')
  const [keyword, setKeyword] = useState('')
  const [serverCategories, setServerCategories] = useState<LiveCategoryItem[]>([])
  const [loadingCategories, setLoadingCategories] = useState(false)
  const [selectedCategory, setSelectedCategory] = useState<string>('')
  const [showAllAreas, setShowAllAreas] = useState(false)
  const [brokenCovers, setBrokenCovers] = useState<Record<string, boolean>>({})

  useEffect(() => {
    if (availablePlatforms.length > 0 && !availablePlatforms.some((p) => p.id === platform)) {
      setPlatform(availablePlatforms[0].id)
    }
  }, [availablePlatforms, platform])

  const loadPage = useCallback(
    async (targetPlatform: string, targetPage: number, append: boolean, targetCategory: string) => {
      if (append) {
        setLoadingMore(true)
      } else {
        setLoading(true)
        setError('')
      }
      try {
        const res = await liveApi.getRecommend(targetPlatform, targetPage, targetCategory)
        const incoming = res.data.items ?? []
        setPage(targetPage)
        setHasMore(Boolean(res.data.has_more ?? incoming.length > 0))
        if (append) {
          setItems((prev) => {
            const seen = new Set(prev.map((x) => `${x.platform}:${x.room_id}`))
            const merged = [...prev]
            for (const it of incoming) {
              const key = `${it.platform}:${it.room_id}`
              if (!seen.has(key)) {
                seen.add(key)
                merged.push(it)
              }
            }
            return merged
          })
        } else {
          setItems(incoming)
          setBrokenCovers({})
        }
      } catch (err) {
        setError(getApiErrorMessage(err) || '加载热门直播失败')
        if (!append) setItems([])
      } finally {
        if (append) setLoadingMore(false)
        else setLoading(false)
      }
    },
    [],
  )

  useEffect(() => {
    let cancelled = false
    setSelectedCategory('')
    setShowAllAreas(false)
    setServerCategories([])
    setLoadingCategories(true)
    liveApi
      .getCategories(platform)
      .then((res) => {
        if (!cancelled) setServerCategories(res.data.items ?? [])
      })
      .catch(() => {
        if (!cancelled) setServerCategories([])
      })
      .finally(() => {
        if (!cancelled) setLoadingCategories(false)
      })
    void loadPage(platform, 1, false, '')
    return () => {
      cancelled = true
    }
  }, [platform, loadPage])

  const fallbackCategories = useMemo(() => {
    const counts = new Map<string, number>()
    for (const it of items) {
      const area = (it.area || '').trim()
      if (!area) continue
      counts.set(area, (counts.get(area) ?? 0) + 1)
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .map(([name]) => ({ id: name, name }))
  }, [items])

  const isServerCategoryMode = serverCategories.length > 0
  const categories = isServerCategoryMode ? serverCategories : fallbackCategories

  const visibleCategories = showAllAreas
    ? categories
    : categories.slice(0, MAX_COLLAPSED_CATEGORIES)

  const handleSelectCategory = useCallback(
    (categoryId: string) => {
      setSelectedCategory(categoryId)
      if (isServerCategoryMode) {
        void loadPage(platform, 1, false, categoryId)
      }
    },
    [isServerCategoryMode, loadPage, platform],
  )

  const filteredItems = useMemo(() => {
    const q = keyword.trim().toLowerCase()
    return items.filter((it) => {
      if (!isServerCategoryMode && selectedCategory && (it.area || '').trim() !== selectedCategory) {
        return false
      }
      if (!q) return true
      return (
        it.title?.toLowerCase().includes(q) ||
        it.anchor_name?.toLowerCase().includes(q) ||
        it.area?.toLowerCase().includes(q) ||
        it.room_id?.toLowerCase().includes(q)
      )
    })
  }, [items, keyword, isServerCategoryMode, selectedCategory])

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pb-6 lg:px-7 lg:pb-7">
      {/* 平台切换 + 搜索 + 刷新 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {availablePlatforms.map((plat) => {
            const active = platform === plat.id
            return (
              <button
                key={plat.id}
                type="button"
                onClick={() => setPlatform(plat.id)}
                className={
                  'rounded-lg border px-3 py-1.5 text-[12px] font-medium transition-colors ' +
                  (active
                    ? 'border-ink bg-ink text-app-surface'
                    : 'border-line bg-app-surface text-ink-muted hover:bg-app-surface-2 hover:text-ink')
                }
              >
                {plat.label}
              </button>
            )
          })}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!loading && items.length > 0 && (
            <span className="font-mono text-[11.5px] text-ink-muted">
              {filteredItems.length}/{items.length} · 第 {page} 页
            </span>
          )}
          <div className="relative w-[220px]">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-ink-faint" />
            <Input
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="筛选标题、主播或分区…"
              className="h-8 bg-app-surface pl-8 text-[12px]"
            />
          </div>
          <Button
            variant="outline"
            size="sm"
            disabled={loading}
            onClick={() => void loadPage(platform, 1, false, isServerCategoryMode ? selectedCategory : '')}
            className="h-8 gap-1.5 bg-app-surface"
          >
            <RefreshCw className={loading ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'} />
            刷新
          </Button>
        </div>
      </div>

      {/* 分类查询栏（优先调用平台真实分区 API，失败时降级为当前结果分区筛选） */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mr-0.5 text-[11.5px] text-ink-faint">分类：</span>
        <button
          type="button"
          onClick={() => handleSelectCategory('')}
          className={
            'rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors ' +
            (selectedCategory === ''
              ? 'bg-app-surface-3 text-ink'
              : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink')
          }
        >
          全部
        </button>
        {loadingCategories && categories.length === 0 && (
          <span className="inline-flex items-center gap-1 px-1 text-[11.5px] text-ink-faint">
            <Loader2 className="h-3 w-3 animate-spin" />
            加载分类中…
          </span>
        )}
        {visibleCategories.map((cat) => {
          const active = selectedCategory === cat.id
          return (
            <button
              key={cat.id}
              type="button"
              onClick={() => handleSelectCategory(cat.id)}
              className={
                'rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors ' +
                (active
                  ? 'bg-app-surface-3 text-ink'
                  : 'text-ink-muted hover:bg-app-surface-2 hover:text-ink')
              }
            >
              {cat.name}
            </button>
          )
        })}
        {categories.length > MAX_COLLAPSED_CATEGORIES && (
          <button
            type="button"
            onClick={() => setShowAllAreas((v) => !v)}
            className="rounded-md px-2.5 py-1 text-[11.5px] text-ink-faint transition-colors hover:bg-app-surface-2 hover:text-ink"
          >
            {showAllAreas ? '收起' : `展开更多 (+${categories.length - MAX_COLLAPSED_CATEGORIES})`}
          </button>
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-bad/20 bg-bad-soft px-4 py-3 text-[12.5px] text-bad">
          {error}
        </div>
      )}

      {loading ? (
        <div className="flex h-64 items-center justify-center gap-2 rounded-xl border border-line bg-app-surface text-[13px] text-ink-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          正在加载 {FALLBACK_LABELS[platform] || platform} 热门直播间…
        </div>
      ) : filteredItems.length === 0 ? (
        <div className="flex h-56 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-line bg-app-surface text-[13px] text-ink-muted">
          <span>
            {items.length > 0 ? '没有匹配当前筛选条件的直播间' : '暂未拉取到该平台的热门直播间'}
          </span>
          {items.length === 0 ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => void loadPage(platform, 1, false, isServerCategoryMode ? selectedCategory : '')}
            >
              重新加载
            </Button>
          ) : (
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                handleSelectCategory('')
                setKeyword('')
              }}
            >
              清除筛选
            </Button>
          )}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {filteredItems.map((item) => {
              const key = `${item.platform}:${item.room_id}`
              const exists = rooms.some(
                (r) => r.platform === item.platform && r.room_id === item.room_id,
              )
              const onlineText = formatOnline(item.online)
              const showImg = Boolean(item.cover) && !brokenCovers[key]
              return (
                <div
                  key={key}
                  className="group flex flex-col overflow-hidden rounded-xl border border-line bg-app-surface transition-colors hover:border-line-strong"
                >
                  <div className="relative aspect-video w-full overflow-hidden bg-app-surface-2">
                    {showImg ? (
                      <img
                        src={item.cover}
                        alt={item.title || item.anchor_name || item.room_id}
                        referrerPolicy="no-referrer"
                        loading="lazy"
                        onError={() => setBrokenCovers((prev) => ({ ...prev, [key]: true }))}
                        className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                      />
                    ) : (
                      <div className="flex h-full w-full items-center justify-center text-[12px] text-ink-faint">
                        <Flame className="mr-1.5 h-4 w-4" />
                        {FALLBACK_LABELS[item.platform] || item.platform}
                      </div>
                    )}
                    {item.area && (
                      <span className="absolute left-2 top-2 rounded-md bg-black/65 px-2 py-0.5 text-[10.5px] font-medium text-white backdrop-blur-sm">
                        {item.area}
                      </span>
                    )}
                    {onlineText && (
                      <span className="absolute bottom-2 right-2 inline-flex items-center gap-1 rounded-md bg-black/65 px-2 py-0.5 font-mono text-[10.5px] text-white backdrop-blur-sm">
                        <Eye className="h-3 w-3" />
                        {onlineText}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-1 flex-col justify-between gap-3 p-3.5">
                    <div className="min-w-0">
                      <div className="line-clamp-2 text-[13px] font-semibold leading-snug text-ink">
                        {item.title || item.anchor_name || item.room_id}
                      </div>
                      <div className="mt-1 truncate text-[11.5px] text-ink-muted">
                        {item.anchor_name || `房间 ${item.room_id}`}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        disabled={addingRoom}
                        onClick={() => onWatchNow(item)}
                        className="h-8 flex-1 gap-1.5 bg-ink text-[12px] text-app-surface hover:bg-ink/90"
                      >
                        <Play className="h-3 w-3" />
                        立即观看
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={exists || addingRoom}
                        onClick={() => onFollow(item)}
                        className={
                          'h-8 gap-1 px-2.5 text-[12px] ' +
                          (exists ? 'bg-app-surface-2 text-ink-faint' : 'bg-app-surface text-ink')
                        }
                      >
                        {!exists && <Plus className="h-3 w-3" />}
                        {exists ? '已关注' : '关注'}
                      </Button>
                    </div>
                  </div>
                </div>
              )
            })}
          </div>

          {hasMore && (
            <div className="flex justify-center pt-2">
              <Button
                variant="outline"
                disabled={loadingMore}
                onClick={() => void loadPage(platform, page + 1, true, isServerCategoryMode ? selectedCategory : '')}
                className="min-w-[160px] gap-1.5 bg-app-surface"
              >
                {loadingMore && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {loadingMore ? '加载中…' : `加载更多（第 ${page + 1} 页）`}
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  )
}
