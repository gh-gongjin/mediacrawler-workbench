import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Loader2, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { crawlerApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { normalizeStartConfig } from '@/lib/startConfig'
import { cn } from '@/lib/utils'
import { useHotList } from '@/hooks/useDiscover'
import { useNavTabsStore } from '@/store/navTabsStore'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CrawlerConfig } from '@/types/crawler'
import type { DiscoverScope, HotItem } from '@/types/discover'
import { FeedPanel } from './FeedPanel'
import { HotPanel } from './HotPanel'
import { FEED_PLATFORM_CODES, HOT_PLATFORM_CODES } from './platforms'

const SCOPES: DiscoverScope[] = ['domestic', 'foreign']
// 热榜本身按分钟级更新，60s 轮询只会多打上游，最低档位定在 5 分钟。
const REFRESH_OPTIONS = [5, 10, 15, 30] as const

function formatClock(ts: number | null | undefined): string {
  if (!ts) return '--:--'
  const date = new Date(ts * 1000)
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

function formatCountdown(seconds: number): string {
  const safe = Math.max(0, seconds)
  return `${Math.floor(safe / 60)}:${String(safe % 60).padStart(2, '0')}`
}

/** 用当前采集设置 + 目标平台保存的运行选项，拼一张「代平台发起」的完整配置。 */
function buildBaseConfig(platform: string): CrawlerConfig {
  const { config, platformInputs } = useCrawlerStore.getState()
  const saved = platformInputs[platform]
  return {
    ...config,
    platform,
    account_id: saved?.account_id ?? '',
    login_type: saved?.login_type ?? config.login_type,
    headless: 'auto',
    start_page: saved?.start_page ?? 1,
    save_option: saved?.save_option ?? config.save_option,
    cookies: saved?.cookies ?? '',
    creator_ids: '',
    creator_scope: 'latest',
    creator_resume: 'none',
    creator_boundary: 0,
    creator_boundary_id: '',
    creator_totals: {},
    creator_skip_collected: false,
    max_comments_count: null,
  }
}

function keywordOf(item: HotItem): string {
  // 榜单标题里的逗号会被后端当成关键词分隔符，替换成空格保住整句。
  return item.title.replace(/[,，\r\n]+/g, ' ').trim()
}

interface DiscoverPageProps {
  onGoPlatformConfig: (platform?: string) => void
  onGoLibrary: () => void
}

export function DiscoverPage({ onGoPlatformConfig, onGoLibrary }: DiscoverPageProps) {
  const { t } = useTranslation('discover')
  const queryClient = useQueryClient()

  const scope = useNavTabsStore((state) => state.discoverScope)
  const setScopeInStore = useNavTabsStore((state) => state.setDiscoverScope)
  const hotPlatform = useNavTabsStore((state) => state.discoverHotPlatform)
  const setHotPlatform = useNavTabsStore((state) => state.setDiscoverHotPlatform)
  const feedPlatform = useNavTabsStore((state) => state.discoverFeedPlatform)
  const setFeedPlatform = useNavTabsStore((state) => state.setDiscoverFeedPlatform)
  const refreshMinutes = useNavTabsStore((state) => state.discoverRefreshMinutes)
  const setRefreshMinutes = useNavTabsStore((state) => state.setDiscoverRefreshMinutes)
  const refreshSeconds = refreshMinutes * 60

  const [autoRefresh, setAutoRefresh] = useState(true)
  const [countdown, setCountdown] = useState(refreshSeconds)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [adding, setAdding] = useState(false)

  const { data, isFetching, isError, refetch } = useHotList(hotPlatform, 50)

  const updatedAt =
    data?.sources.find((entry) => entry.platform === hotPlatform)?.fetched_at ??
    data?.items.find((item) => item.platform === hotPlatform)?.fetched_at ??
    null

  const items = useMemo(
    () => (data?.items ?? []).filter((item) => item.platform === hotPlatform),
    [data, hotPlatform],
  )

  // 刷新后仍存在的条目保持勾选；已经掉榜的从勾选集里清掉。
  useEffect(() => {
    if (!data) return
    const alive = new Set(items.map((item) => item.id))
    setSelected((previous) => {
      let changed = false
      const next = new Set<string>()
      previous.forEach((id) => {
        if (!id.startsWith(`${hotPlatform}:`)) {
          next.add(id)
          return
        }
        if (alive.has(id)) next.add(id)
        else changed = true
      })
      return changed ? next : previous
    })
  }, [data, items, hotPlatform])

  useEffect(() => {
    setCountdown(refreshSeconds)
  }, [refreshSeconds])

  useEffect(() => {
    if (!autoRefresh) return
    const timer = window.setInterval(() => {
      setCountdown((value) => (value > 0 ? value - 1 : 0))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [autoRefresh])

  useEffect(() => {
    if (!autoRefresh || countdown > 0) return
    setCountdown(refreshSeconds)
    void refetch()
  }, [autoRefresh, countdown, refetch, refreshSeconds])

  const handleRefresh = () => {
    setCountdown(refreshSeconds)
    void refetch()
  }

  const handleScopeChange = (next: DiscoverScope) => {
    setScopeInStore(next)
    if (!HOT_PLATFORM_CODES[next].includes(hotPlatform)) {
      setHotPlatform(HOT_PLATFORM_CODES[next][0])
    }
    if (!FEED_PLATFORM_CODES[next].includes(feedPlatform)) {
      setFeedPlatform(FEED_PLATFORM_CODES[next][0])
    }
    setSelected(new Set())
    setCountdown(refreshSeconds)
  }

  const handleAdd = async () => {
    const picked = items.filter((item) => selected.has(item.id))
    const contents = picked.filter((item) => item.kind === 'content' && item.content_id)
    const keywords = picked.filter((item) => item.kind === 'keyword')
    if (contents.length === 0 && keywords.length === 0) {
      toast.warning(t('hot.nothingAdded'))
      return
    }

    setAdding(true)
    try {
      const base = buildBaseConfig(hotPlatform)
      if (contents.length > 0) {
        await crawlerApi.enqueue(
          normalizeStartConfig({
            ...base,
            crawler_type: 'detail',
            keywords: '',
            specified_ids: contents.map((item) => item.content_id as string).join('\n'),
          }),
        )
      }
      if (keywords.length > 0) {
        await crawlerApi.enqueue(
          normalizeStartConfig({
            ...base,
            crawler_type: 'search',
            keywords: keywords.map(keywordOf).filter(Boolean).join(','),
          }),
        )
      }
      toast.success(
        t('hot.added', { content: contents.length, keyword: keywords.length }),
      )
      setSelected((previous) => {
        const next = new Set(previous)
        picked.forEach((item) => next.delete(item.id))
        return next
      })
      void queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
      void queryClient.invalidateQueries({ queryKey: ['crawlerStatus'] })
    } catch (error) {
      toast.error(t('hot.addFailed', { message: getApiErrorMessage(error) }))
    } finally {
      setAdding(false)
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-none flex-wrap items-start justify-between gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <div>
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('title')}</h1>
          <p className="mt-1 text-[12px] text-ink-muted">{t('subtitle')}</p>
        </div>
        <div className="flex items-center gap-3 text-[11.5px] text-ink-muted">
          <span>{t('updatedAt', { time: formatClock(updatedAt) })}</span>
          <Select
            value={String(refreshMinutes)}
            onValueChange={(value) => setRefreshMinutes(Number(value))}
            disabled={!autoRefresh}
          >
            <SelectTrigger
              className="h-8 w-[106px] text-[11.5px]"
              aria-label={t('refreshEvery', { minutes: refreshMinutes })}
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {REFRESH_OPTIONS.map((minutes) => (
                <SelectItem key={minutes} value={String(minutes)} className="text-[12px]">
                  {t('refreshEvery', { minutes })}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <label className="inline-flex cursor-pointer items-center gap-2">
            <Switch
              checked={autoRefresh}
              onCheckedChange={(next) => {
                setAutoRefresh(next)
                setCountdown(refreshSeconds)
              }}
              aria-label={t('autoRefresh', { time: formatCountdown(countdown) })}
            />
            <span className="tabular-nums">
              {autoRefresh
                ? t('autoRefresh', { time: formatCountdown(countdown) })
                : t('autoRefreshOff')}
            </span>
          </label>
          <Button
            variant="outline"
            size="sm"
            disabled={isFetching}
            onClick={handleRefresh}
            className="h-8 gap-1.5 px-2.5 text-[12px]"
          >
            {isFetching ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            {isFetching ? t('refreshing') : t('refresh')}
          </Button>
        </div>
      </header>

      <div className="flex flex-wrap items-center gap-3 px-5 pt-3 lg:px-7">
        <div
          className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5"
          role="tablist"
          aria-label={t('scopeNote')}
        >
          {SCOPES.map((value) => {
            const active = scope === value
            return (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => handleScopeChange(value)}
                className={cn(
                  'rounded-[6px] px-3 py-1.5 text-[12.5px] transition-colors',
                  active
                    ? 'bg-app-surface-3 font-medium text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t(`scope.${value}`)}
              </button>
            )
          })}
        </div>
        <span className="text-[11.5px] text-ink-muted">{t('scopeNote')}</span>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-y-auto px-5 pb-6 pt-3.5 lg:px-7 xl:grid-cols-[minmax(0,6fr)_minmax(0,5fr)] xl:overflow-hidden">
        <HotPanel
          scope={scope}
          platform={hotPlatform}
          data={data}
          isLoading={isFetching}
          isError={isError}
          updatedAt={updatedAt}
          selected={selected}
          onPlatformChange={setHotPlatform}
          onSelectedChange={setSelected}
          onRetry={handleRefresh}
          onGoPlatformConfig={onGoPlatformConfig}
          onAdd={handleAdd}
          adding={adding}
        />
        <FeedPanel
          scope={scope}
          platform={feedPlatform}
          onPlatformChange={setFeedPlatform}
          onGoPlatformConfig={onGoPlatformConfig}
          onGoLibrary={onGoLibrary}
        />
      </div>
    </div>
  )
}
