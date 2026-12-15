import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  AlertCircle,
  Bell,
  BellPlus,
  Check,
  ChevronDown,
  CircleDashed,
  Download,
  Film,
  Globe,
  Loader2,
  LogIn,
  Pause,
  Play,
  RefreshCw,
  RotateCw,
  Search,
  Trash2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Badge } from '@/components/ui/badge'
import { Pagination } from '@/components/ui/pagination'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { RemoteImage } from '@/components/download/RemoteImage'
import { downloadApi, videoSiteApi } from '@/lib/api'
import { formatBytes } from '@/lib/format'
import { platformColor } from '@/lib/platforms'
import { cn } from '@/lib/utils'
import { useVideoSiteStore } from '@/store/videoSiteStore'
import {
  LINK_RESOLVE_PLATFORMS,
  VIDEO_SITE_PLATFORMS,
  type VideoSiteDownloadItem,
  type VideoSiteDownloadTask,
  type VideoSiteItem,
  type VideoSiteItemStatus,
  type VideoSitePlatformId,
  type VideoSiteQualityId,
  type VideoSiteSearchAllResult,
} from '@/types/videoSite'

const PLATFORMS: VideoSitePlatformId[] = VIDEO_SITE_PLATFORMS

// 下载任务一多面板就拉得很长，一页放一些，翻页看历史
const TASK_PAGE_SIZE = 5

// 会员内容要登录后才拿得到完整版，登录窗口用链接下载页那套嗅探浏览器。
// 红果短剧是匿名协议直连 App 接口，不需要浏览器登录，站点留空即隐藏登录入口。
const PLATFORM_SITES: Record<VideoSitePlatformId, string> = {
  qq: 'https://v.qq.com/',
  youku: 'https://www.youku.com/',
  iqiyi: 'https://www.iqiyi.com/',
  mgtv: 'https://www.mgtv.com/',
  migu: 'https://www.miguvideo.com/',
  sohu: 'https://tv.sohu.com/',
  bili: 'https://www.bilibili.com/',
  hongguo: '',
}

function apiMessage(error: unknown, fallback: string): string {
  if (!isAxiosError(error)) return fallback
  const detail = error.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    const payload = detail as { message?: string; detail?: string }
    return payload.detail?.trim() || payload.message?.trim() || fallback
  }
  return fallback
}

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return ''
  const total = Math.round(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = total % 60
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, '0')}:${String(rest).padStart(2, '0')}`
  }
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

// 后端给的是本地时间字符串（YYYY-MM-DD HH:MM:SS）：当天的只显示时分，
// 隔天的带上月日，跨天任务也看得懂
function formatClock(value: string): string {
  const [datePart, timePart = ''] = value.split(' ')
  if (!datePart || !timePart) return ''
  const now = new Date()
  const pad = (part: number) => String(part).padStart(2, '0')
  const today = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
  const clock = timePart.slice(0, 5)
  return datePart === today ? clock : `${datePart.slice(5)} ${clock}`
}

function formatPercent(value: number | null): string | null {
  if (value === null || !Number.isFinite(value)) return null
  const clamped = Math.min(100, Math.max(0, value))
  // 分片流前期不到 1%，取整会一直显示 0%，这里给一位小数
  if (clamped > 0 && clamped < 10) return `${clamped.toFixed(1)}%`
  return `${Math.round(clamped)}%`
}

function livePercent(item: {
  size: number
  downloaded: number
  progress: number | null
}): number | null {
  if (item.size > 0) return (item.downloaded / item.size) * 100
  return item.progress
}

export function VideoSitePage() {
  const { t } = useTranslation('videoSite')
  const queryClient = useQueryClient()
  const platform = useVideoSiteStore((state) => state.platform)
  const linkSupported = LINK_RESOLVE_PLATFORMS.includes(platform)
  const keyword = useVideoSiteStore((state) => state.keyword)
  const items = useVideoSiteStore((state) => state.items)
  const searchedKeyword = useVideoSiteStore((state) => state.searchedKeyword)
  const notice = useVideoSiteStore((state) => state.notice)
  const page = useVideoSiteStore((state) => state.page)
  const hasMore = useVideoSiteStore((state) => state.hasMore)
  const searching = useVideoSiteStore((state) => state.searching)
  const searchError = useVideoSiteStore((state) => state.searchError)
  const activeItemId = useVideoSiteStore((state) => state.activeItemId)
  const episodes = useVideoSiteStore((state) => state.episodes)
  const episodesTitle = useVideoSiteStore((state) => state.episodesTitle)
  const episodesNotice = useVideoSiteStore((state) => state.episodesNotice)
  const loadingEpisodes = useVideoSiteStore((state) => state.loadingEpisodes)
  const episodesError = useVideoSiteStore((state) => state.episodesError)
  const episodesLoaded = useVideoSiteStore((state) => state.episodesLoaded)
  const selectedIndexes = useVideoSiteStore((state) => state.selectedIndexes)
  const setPlatform = useVideoSiteStore((state) => state.setPlatform)
  const setKeyword = useVideoSiteStore((state) => state.setKeyword)
  const setSearchResult = useVideoSiteStore((state) => state.setSearchResult)
  const appendSearchResult = useVideoSiteStore((state) => state.appendSearchResult)
  const setSearching = useVideoSiteStore((state) => state.setSearching)
  const setSearchError = useVideoSiteStore((state) => state.setSearchError)
  const setActiveItem = useVideoSiteStore((state) => state.setActiveItem)
  const setEpisodes = useVideoSiteStore((state) => state.setEpisodes)
  const setItemEpisodeTotal = useVideoSiteStore((state) => state.setItemEpisodeTotal)
  const setLoadingEpisodes = useVideoSiteStore((state) => state.setLoadingEpisodes)
  const setEpisodesError = useVideoSiteStore((state) => state.setEpisodesError)
  const toggleIndex = useVideoSiteStore((state) => state.toggleIndex)
  const setSelectedIndexes = useVideoSiteStore((state) => state.setSelectedIndexes)
  const removeSearchItem = useVideoSiteStore((state) => state.removeSearchItem)
  const clearSearchResults = useVideoSiteStore((state) => state.clearSearchResults)

  const [input, setInput] = useState(keyword)
  const [openingLogin, setOpeningLogin] = useState(false)
  const [quality, setQuality] = useState<VideoSiteQualityId>('720p')
  const [concurrency, setConcurrency] = useState<number>(1)
  const [rangeText, setRangeText] = useState('')
  const [downloadedIndexes, setDownloadedIndexes] = useState<number[]>([])
  const [aggregateResult, setAggregateResult] = useState<VideoSiteSearchAllResult | null>(null)
  const [showWatchlist, setShowWatchlist] = useState(false)

  useEffect(() => {
    setInput(keyword)
  }, [keyword])

  const openItem = async (
    itemId: string,
    targetPlatform: VideoSitePlatformId = platform,
  ) => {
    setActiveItem(itemId, targetPlatform)
    if (targetPlatform !== platform) return
    setLoadingEpisodes(true)
    setEpisodesError(null, targetPlatform)
    try {
      await episodesMutation.mutateAsync({ itemId, platform: targetPlatform })
    } catch {
      // 错误信息由 onError 处理
    }
  }

  const tasksQuery = useQuery({
    queryKey: ['videoSiteDownloads'],
    queryFn: async () => {
      const { data } = await videoSiteApi.downloads()
      return data
    },
    refetchInterval: (query) =>
      (query.state.data?.tasks ?? []).some((task) => task.status === 'running')
        ? 1500
        : false,
    refetchOnWindowFocus: false,
  })
  const tasks = useMemo(() => tasksQuery.data?.tasks ?? [], [tasksQuery.data])
  const [taskPage, setTaskPage] = useState(1)
  const taskPageCount = Math.max(1, Math.ceil(tasks.length / TASK_PAGE_SIZE))
  const pagedTasks = useMemo(
    () => tasks.slice((taskPage - 1) * TASK_PAGE_SIZE, taskPage * TASK_PAGE_SIZE),
    [tasks, taskPage],
  )
  useEffect(() => {
    if (taskPage > taskPageCount) setTaskPage(taskPageCount)
  }, [taskPage, taskPageCount])

  // 当前作品每一集的下载状态：同一集可能被多次下载，取最靠后的结果（运行中优先）
  const episodeStatus = useMemo(() => {
    const rank: Record<VideoSiteItemStatus, number> = {
      canceled: 1,
      pending: 1,
      failed: 2,
      completed: 3,
      merging: 4,
      running: 4,
      paused: 4,
    }
    const map = new Map<
      number,
      {
        status: VideoSiteItemStatus
        progress: number | null
        size: number
        downloaded: number
        parsing: boolean
      }
    >()
    if (!activeItemId) return map
    for (const task of tasks) {
      if (task.item_id !== activeItemId) continue
      for (const entry of task.items) {
        const current = map.get(entry.index)
        if (!current || rank[entry.status] > rank[current.status]) {
          map.set(entry.index, {
            status: entry.status,
            progress: entry.progress,
            size: entry.size,
            downloaded: entry.downloaded,
            parsing: entry.status === 'running' && !entry.job_id,
          })
        }
      }
    }
    return map
  }, [tasks, activeItemId])

  // 红果一页 10 条，后端没探完时还会给下一批；其他平台一次就回全，不给「加载更多」
  const SEARCH_PAGE_ITEMS = 10
  const pagesMore = (
    count: number,
    text: string,
    target: VideoSitePlatformId,
  ): boolean => target === 'hongguo' && count >= SEARCH_PAGE_ITEMS && !text

  const searchMutation = useMutation({
    mutationFn: async (vars: { target: string; platform: VideoSitePlatformId }) => {
      const { data } = await videoSiteApi.search(vars.platform, vars.target)
      return { ...data, platform: vars.platform }
    },
    onSuccess: (data) => {
      setSearchResult(
        data.items,
        data.keyword,
        data.notice,
        data.platform,
        pagesMore(data.items.length, data.notice, data.platform),
      )
      if (data.items.length > 0) {
        const first = data.items[0]
        if (data.platform === platform) {
          void openItem(first.id)
        } else {
          // 搜索期间切走了平台：只把选中的作品记在那个平台的槽里，切回去时自动展开
          setActiveItem(first.id, data.platform)
        }
      } else {
        setActiveItem(null, data.platform)
      }
    },
    onError: (error, variables) => {
      setSearchError(apiMessage(error, t('search.failed')), variables.platform)
    },
    onSettled: (_data, _error, variables) => {
      if (variables.platform === platform) setSearching(false)
    },
  })

  const loadMoreMutation = useMutation({
    mutationFn: async (vars: {
      target: string
      platform: VideoSitePlatformId
      page: number
    }) => {
      const { data } = await videoSiteApi.search(vars.platform, vars.target, vars.page)
      return { ...data, platform: vars.platform, page: vars.page }
    },
    onSuccess: (data) => {
      appendSearchResult(
        data.items,
        data.notice,
        data.platform,
        pagesMore(data.items.length, data.notice, data.platform),
      )
    },
    onError: (error) => {
      toast.error(apiMessage(error, t('search.loadMoreFailed')))
    },
  })

  const resolveMutation = useMutation({
    mutationFn: async (vars: { url: string }) => {
      const { data } = await videoSiteApi.resolveLink(vars.url)
      return { item: data.item, url: vars.url }
    },
    onSuccess: ({ item, url }) => {
      const targetPlatform = item.platform as VideoSitePlatformId
      setSearchResult([item], url, '', targetPlatform)
      if (targetPlatform === platform) {
        void openItem(item.id, targetPlatform)
      } else {
        // 链接是别家平台的：结果落进那个平台的槽，切过去后自动展开选集
        setPlatform(targetPlatform)
        setActiveItem(item.id, targetPlatform)
      }
    },
    onError: (error) => {
      setSearchError(apiMessage(error, t('search.linkFailed')))
    },
    onSettled: () => {
      setSearching(false)
    },
  })

  const episodesMutation = useMutation({
    mutationFn: async (vars: { itemId: string; platform: VideoSitePlatformId }) => {
      const { data } = await videoSiteApi.episodes(vars.platform, vars.itemId)
      return { ...data, platform: vars.platform }
    },
    onSuccess: (data, variables) => {
      setEpisodes(data.episodes, data.title, data.notice, data.platform)
      setDownloadedIndexes(data.downloaded_indexes ?? [])
      // 角标写成实际列出来的集数，跟右边的选集面板对得上
      setItemEpisodeTotal(variables.itemId, data.episodes.length, data.platform)
    },
    onError: (error, variables) => {
      setEpisodesError(
        apiMessage(error, t('episodes.failed')),
        variables.platform,
      )
    },
    onSettled: (_data, _error, variables) => {
      if (variables.platform === platform) setLoadingEpisodes(false)
    },
  })

  // 切回某个平台时，那边记下了选中的作品但选集还没拉过，这里补上
  useEffect(() => {
    if (!activeItemId || episodesLoaded || loadingEpisodes) return
    void episodesMutation
      .mutateAsync({ itemId: activeItemId, platform })
      .catch(() => {
        // 错误信息由 onError 处理
      })
  }, [activeItemId, episodesLoaded, loadingEpisodes, platform, episodesMutation])

  const downloadMutation = useMutation({
    mutationFn: async (payload: { itemId: string; indexes: number[] }) => {
      const { data } = await videoSiteApi.download(
        platform,
        payload.itemId,
        payload.indexes,
        { quality, concurrency },
      )
      return data
    },
    onSuccess: () => {
      // 新任务要立刻出现在进度面板里，否则用户只看到一句「已加入队列」
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
      // 新任务排在最前，翻页时回到第一页才看得见
      setTaskPage(1)
      toast.success(t('episodes.queued'))
    },
    onError: (error) => {
      toast.error(
        t('episodes.queueFailed', { message: apiMessage(error, t('search.failed')) }),
      )
    },
  })

  const cancelTaskMutation = useMutation({
    mutationFn: async (taskId: string) => {
      const { data } = await videoSiteApi.cancelDownload(taskId)
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
      toast.success(t('task.cancelRequested'))
    },
    onError: (error) => {
      toast.error(
        t('task.cancelFailed', { message: apiMessage(error, t('search.failed')) }),
      )
    },
  })

  const pauseTaskMutation = useMutation({
    mutationFn: async (taskId: string) => {
      const { data } = await videoSiteApi.pauseDownload(taskId)
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
      toast.success(t('task.pauseRequested'))
    },
    onError: (error) => {
      toast.error(
        t('task.pauseFailed', { message: apiMessage(error, t('search.failed')) }),
      )
    },
  })

  const resumeTaskMutation = useMutation({
    mutationFn: async (taskId: string) => {
      const { data } = await videoSiteApi.resumeDownload(taskId)
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
      toast.success(t('task.resumeRequested'))
    },
    onError: (error) => {
      toast.error(
        t('task.resumeFailed', { message: apiMessage(error, t('search.failed')) }),
      )
    },
  })

  const deleteTaskMutation = useMutation({
    mutationFn: async (taskId: string) => {
      await videoSiteApi.deleteDownload(taskId)
      return taskId
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
    },
    onError: (error) => {
      toast.error(
        t('task.deleteFailed', { message: apiMessage(error, t('search.failed')) }),
      )
    },
  })

  const retryFailedMutation = useMutation({
    mutationFn: async (taskId: string) => {
      const { data } = await videoSiteApi.retryFailedDownload(taskId)
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
      toast.success('已重新排队失败剧集')
    },
    onError: (error) => {
      toast.error(apiMessage(error, '重试失败'))
    },
  })

  const searchAllMutation = useMutation({
    mutationFn: async (target: string) => {
      const { data } = await videoSiteApi.searchAll(target)
      return data
    },
    onSuccess: (data) => {
      setAggregateResult(data)
    },
    onError: (error) => {
      toast.error(apiMessage(error, '全网聚合搜索失败'))
    },
  })

  const watchlistQuery = useQuery({
    queryKey: ['videoSiteWatchlist'],
    queryFn: async () => (await videoSiteApi.watchlist()).data,
    staleTime: 30_000,
  })

  const addWatchlistMutation = useMutation({
    mutationFn: async (payload: {
      platform: VideoSitePlatformId
      item_id: string
      title: string
      cover: string
    }) => {
      const { data } = await videoSiteApi.addWatchlist({
        ...payload,
        quality,
        auto_download: true,
      })
      return data
    },
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteWatchlist'] })
      toast.success(`已加入追更：${data.title}`)
    },
    onError: (error) => {
      toast.error(apiMessage(error, '加入追更失败'))
    },
  })

  const removeWatchlistMutation = useMutation({
    mutationFn: async (entryId: string) => {
      await videoSiteApi.removeWatchlist(entryId)
      return entryId
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteWatchlist'] })
      toast.success('已取消追更')
    },
    onError: (error) => {
      toast.error(apiMessage(error, '取消追更失败'))
    },
  })

  const checkWatchlistMutation = useMutation({
    mutationFn: async () => (await videoSiteApi.checkWatchlist()).data,
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteWatchlist'] })
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
      toast.success(
        data.updated > 0
          ? `检查 ${data.checked} 部作品：发现 ${data.updated} 部更新，已自动入队 ${data.enqueued_tasks.length} 个任务`
          : `已检查 ${data.checked} 部追更作品，暂无新集`,
      )
    },
    onError: (error) => {
      toast.error(apiMessage(error, '检查追更失败'))
    },
  })

  // 粘贴的是播放页链接就走 resolve-link（按域名认平台），普通词按当前平台搜索
  const PLAY_LINK_RE = /^(https?:\/\/|www\.)/i

  const runQuery = (target: string) => {
    setKeyword(target)
    setSearching(true)
    if (PLAY_LINK_RE.test(target)) {
      resolveMutation.mutate({ url: target })
    } else {
      searchMutation.mutate({ target, platform })
    }
  }

  const handleSearch = (event: React.FormEvent) => {
    event.preventDefault()
    const target = input.trim()
    if (!target || searching) return
    runQuery(target)
  }

  const handleLoadMore = () => {
    if (!hasMore || !searchedKeyword || loadMoreMutation.isPending) return
    loadMoreMutation.mutate({ target: searchedKeyword, platform, page: page + 1 })
  }

  const handleOpenLogin = async () => {
    if (openingLogin) return
    setOpeningLogin(true)
    try {
      await downloadApi.openBrowser(PLATFORM_SITES[platform])
      toast.success(t('search.loginOpened'))
    } catch (error) {
      toast.error(
        t('search.loginFailed', { message: apiMessage(error, t('search.failed')) }),
      )
    } finally {
      setOpeningLogin(false)
    }
  }

  const handleSelectAll = () => {
    setSelectedIndexes(episodes.map((episode) => episode.index))
  }

  const handleSkipDownloaded = () => {
    const doneSet = new Set(downloadedIndexes)
    const remaining = episodes
      .filter((ep) => {
        if (doneSet.has(ep.index)) return false
        const st = episodeStatus.get(ep.index)?.status
        return st !== 'completed'
      })
      .map((ep) => ep.index)
    setSelectedIndexes(remaining)
  }

  const handleApplyRange = () => {
    const trimmed = rangeText.trim()
    if (!trimmed) return
    const picked = new Set<number>()
    for (const part of trimmed.split(/[,，\s]+/)) {
      const m = part.match(/^(\d+)\s*[-~～]\s*(\d+)$/)
      if (m) {
        const a = Math.min(Number(m[1]), Number(m[2]))
        const b = Math.max(Number(m[1]), Number(m[2]))
        for (const ep of episodes) {
          if (ep.index >= a && ep.index <= b) picked.add(ep.index)
        }
      } else if (/^\d+$/.test(part)) {
        const idx = Number(part)
        if (episodes.some((ep) => ep.index === idx)) picked.add(idx)
      }
    }
    if (picked.size > 0) {
      setSelectedIndexes(Array.from(picked).sort((a, b) => a - b))
    }
  }

  const handleDownload = (indexes: number[]) => {
    if (!activeItemId || indexes.length === 0 || downloadMutation.isPending) return
    downloadMutation.mutate({ itemId: activeItemId, indexes })
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-5 py-6 lg:px-7 lg:py-7">
        <header className="mb-2">
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">
            {t('nav.videoSites', { ns: 'common' })}
          </h1>
        </header>

        <nav
          aria-label={t('page.title')}
          className="mb-4 flex w-fit max-w-full flex-wrap rounded-lg border border-line bg-app-surface-2 p-0.5"
          role="tablist"
        >
          {PLATFORMS.map((value) => {
            const active = platform === value
            return (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setPlatform(value)}
                className={cn(
                  'flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[6px] px-3 py-1.5 text-[12.5px] transition-colors',
                  active
                    ? 'bg-app-surface-3 font-medium text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ backgroundColor: platformColor(value) }}
                />
                {t(`platform.${value}`)}
              </button>
            )
          })}
        </nav>

        <section className="panel mb-4">
          <form
            className="flex items-center gap-2.5 px-4 py-3"
            onSubmit={handleSearch}
          >
            <Search className="h-4 w-4 flex-shrink-0 text-ink-faint" />
            <input
              value={input}
              onChange={(event) => setInput(event.target.value)}
              placeholder={t(
                platform === 'bili'
                  ? 'search.placeholderBili'
                  : linkSupported
                    ? 'search.placeholder'
                    : 'search.placeholderNoLink',
              )}
              aria-label={t('search.label')}
              spellCheck={false}
              className="h-8 min-w-0 flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-faint"
            />
            {input.trim().length > 0 && (
              <button
                type="button"
                aria-label={t('search.clear')}
                title={t('search.clear')}
                onClick={() => {
                  setInput('')
                  setKeyword('')
                }}
                className="rounded-md p-1.5 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink-secondary"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8"
              disabled={!input.trim() || PLAY_LINK_RE.test(input.trim()) || searchAllMutation.isPending}
              onClick={() => searchAllMutation.mutate(input.trim())}
            >
              {searchAllMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Globe className="h-3.5 w-3.5" />
              )}
              全网聚合
            </Button>
            <Button type="submit" size="sm" className="h-8" disabled={searching}>
              {searching && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {searching
                ? resolveMutation.isPending
                  ? t('search.resolving')
                  : t('search.searching')
                : t('search.submit')}
            </Button>
          </form>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-4 py-2">
            <div className="flex flex-wrap items-center gap-3 text-[11.5px] text-ink-muted">
              <div className="flex items-center gap-1.5">
                <span>画质</span>
                <Select
                  value={quality}
                  onValueChange={(value) => setQuality(value as VideoSiteQualityId)}
                >
                  <SelectTrigger className="h-7 w-[110px] border-line bg-app-surface text-[11.5px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="best">最高画质</SelectItem>
                    <SelectItem value="1080p">1080P</SelectItem>
                    <SelectItem value="720p">720P 默认</SelectItem>
                    <SelectItem value="480p">480P</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="flex items-center gap-1.5">
                <span>多集并发</span>
                <Select
                  value={String(concurrency)}
                  onValueChange={(value) => setConcurrency(Number(value))}
                >
                  <SelectTrigger className="h-7 w-[92px] border-line bg-app-surface text-[11.5px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="1">1 集串行</SelectItem>
                    <SelectItem value="2">2 集并行</SelectItem>
                    <SelectItem value="3">3 集并行</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <button
                type="button"
                onClick={() => setShowWatchlist((prev) => !prev)}
                className="inline-flex items-center gap-1 rounded border border-line bg-app-surface px-2 py-0.5 text-[11.5px] text-ink-secondary transition-colors hover:bg-app-surface-3 hover:text-ink"
              >
                <Bell className="h-3 w-3" />
                追更订阅 ({watchlistQuery.data?.items.length ?? 0})
              </button>
            </div>
            {PLATFORM_SITES[platform] && (
              <button
                type="button"
                onClick={() => void handleOpenLogin()}
                disabled={openingLogin}
                className="flex items-center gap-1 text-[11px] text-ink-secondary underline decoration-line-strong underline-offset-2 transition-colors hover:text-ink disabled:opacity-50"
              >
                {openingLogin ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <LogIn className="h-3 w-3" />
                )}
                {t('search.login')}
              </button>
            )}
          </div>
        </section>

        {showWatchlist && (
          <section className="panel mb-4 overflow-hidden">
            <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
              <div className="flex items-center gap-2">
                <Bell className="h-3.5 w-3.5 text-ink-muted" />
                <h2 className="text-[13px] font-semibold text-ink">追更订阅列表</h2>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7 text-[11.5px]"
                  disabled={checkWatchlistMutation.isPending}
                  onClick={() => checkWatchlistMutation.mutate()}
                >
                  {checkWatchlistMutation.isPending ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3 w-3" />
                  )}
                  检查新集并自动入队
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-7 px-2"
                  onClick={() => setShowWatchlist(false)}
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
            {(watchlistQuery.data?.items.length ?? 0) === 0 ? (
              <p className="px-4 py-4 text-[12px] text-ink-muted">
                暂无追更作品，可在下方选集面板右上角点击「加入追更」。
              </p>
            ) : (
              <ul className="divide-y divide-line">
                {watchlistQuery.data!.items.map((wl) => (
                  <li key={wl.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[12.5px] font-medium text-ink">
                          {wl.title}
                        </span>
                        <span className="rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                          {wl.platform_name || wl.platform}
                        </span>
                        <span className="num text-[11px] text-ink-faint">
                          已追至第 {wl.last_episode_index} 集 / 共 {wl.last_episode_total} 集 · {wl.quality}
                        </span>
                      </div>
                    </div>
                    <div className="flex flex-none items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[11.5px]"
                        onClick={() => {
                          setPlatform(wl.platform as VideoSitePlatformId)
                          void openItem(wl.item_id, wl.platform as VideoSitePlatformId)
                        }}
                      >
                        查看选集
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2 text-bad hover:bg-bad-soft hover:text-bad"
                        onClick={() => removeWatchlistMutation.mutate(wl.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {aggregateResult && (
          <section className="panel mb-4 overflow-hidden">
            <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
              <h2 className="text-[13px] font-semibold text-ink">
                全网聚合搜索：「{aggregateResult.keyword}」
              </h2>
              <Button
                size="sm"
                variant="ghost"
                className="h-7 px-2"
                onClick={() => setAggregateResult(null)}
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </div>
            <div className="grid gap-3 p-4 md:grid-cols-2 xl:grid-cols-4">
              {aggregateResult.results.map((group) => (
                <div
                  key={group.platform}
                  className="flex flex-col rounded-lg border border-line bg-app-surface-2 p-3"
                >
                  <div className="mb-2 flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-[12px] font-semibold text-ink">
                      <span
                        className="h-1.5 w-1.5 rounded-full"
                        style={{ backgroundColor: platformColor(group.platform) }}
                      />
                      {group.platform_name}
                    </span>
                    <span className="num text-[11px] text-ink-faint">
                      {group.error ? '不可用' : `${group.items.length} 条`}
                    </span>
                  </div>
                  {group.error ? (
                    <p className="text-[11px] text-bad">{group.error}</p>
                  ) : group.items.length === 0 ? (
                    <p className="text-[11px] text-ink-faint">无匹配结果</p>
                  ) : (
                    <ul className="space-y-1.5">
                      {group.items.slice(0, 4).map((it) => (
                        <li key={it.id}>
                          <button
                            type="button"
                            onClick={() => {
                              const p = group.platform as VideoSitePlatformId
                              setPlatform(p)
                              setSearchResult(group.items, aggregateResult.keyword, group.notice, p)
                              void openItem(it.id, p)
                              setAggregateResult(null)
                            }}
                            className="w-full rounded px-2 py-1 text-left transition-colors hover:bg-app-surface-3"
                          >
                            <p className="truncate text-[12px] font-medium text-ink">{it.title}</p>
                            {it.subtitle && (
                              <p className="truncate text-[10.5px] text-ink-muted">{it.subtitle}</p>
                            )}
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          </section>
        )}

        {searchError && (
          <div className="mb-4 flex flex-wrap items-start gap-x-3 gap-y-2 rounded-lg border border-bad/20 bg-bad-soft px-3.5 py-2.5">
            <AlertCircle className="mt-0.5 h-4 w-4 flex-shrink-0 text-bad" />
            <div className="min-w-0 flex-1">
              <p className="text-[12.5px] font-medium text-bad">{t('search.failed')}</p>
              <p className="mt-0.5 break-words text-[11.5px] leading-[1.6] text-bad/80">
                {searchError}
              </p>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              onClick={() => {
                runQuery(searchedKeyword || input.trim())
              }}
            >
              <RotateCw />
              {t('search.retry')}
            </Button>
          </div>
        )}

        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_380px]">
          <section className="panel overflow-hidden">
            <div className="panel-header">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                  {t('search.results')}
                </h2>
                {items.length > 0 && (
                  <span className="num text-[11px] text-ink-faint">
                    {t('search.resultCount', { count: items.length })}
                  </span>
                )}
              </div>
              {items.length > 0 && (
                <button
                  type="button"
                  onClick={() => clearSearchResults()}
                  className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] text-ink-secondary transition-colors hover:bg-bad-soft hover:text-bad"
                >
                  <Trash2 className="h-3 w-3" />
                  <span>{t('search.clearResults')}</span>
                </button>
              )}
            </div>

            {searching ? (
              <div className="flex h-[132px] items-center justify-center gap-2 text-[12px] text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                {t('search.searching')}
              </div>
            ) : items.length === 0 ? (
              <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                  <Film className="h-4 w-4" />
                </span>
                <p className="mt-2.5 text-[12.5px] font-medium text-ink">
                  {t('search.empty')}
                </p>
                <p className="mt-1 text-[11.5px] text-ink-muted">
                  {t(
                    platform === 'bili'
                      ? 'search.emptyHintBili'
                      : linkSupported
                        ? 'search.emptyHint'
                        : 'search.emptyHintNoLink',
                  )}
                </p>
              </div>
            ) : (
              <ul className="divide-y divide-line">
                {items.map((item) => (
                  <ResultRow
                    key={item.id}
                    item={item}
                    active={item.id === activeItemId}
                    onSelect={() => void openItem(item.id)}
                    onDelete={() => removeSearchItem(item.id)}
                  />
                ))}
              </ul>
            )}

            {hasMore && !searching && items.length > 0 && (
              <div className="border-t border-line px-4 py-2.5">
                <button
                  type="button"
                  onClick={handleLoadMore}
                  disabled={loadMoreMutation.isPending}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-md py-1.5 text-[12px] text-ink-secondary transition-colors hover:bg-app-surface-2 hover:text-ink disabled:opacity-60"
                >
                  {loadMoreMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                  <span>
                    {loadMoreMutation.isPending
                      ? t('search.loadingMore')
                      : t('search.loadMore')}
                  </span>
                </button>
              </div>
            )}

            {notice && (
              <div className="flex items-start gap-2 border-t border-line px-4 py-2.5 text-[11.5px] leading-[1.6] text-info">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
                <span>{notice}</span>
              </div>
            )}
          </section>

          <section className="panel flex max-h-[620px] flex-col overflow-hidden">
            <div className="panel-header">
              <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                  {t('episodes.title')}
                </h2>
                {episodesTitle && (
                  <span className="truncate text-[12px] text-ink-secondary">
                    {episodesTitle}
                  </span>
                )}
                {episodes.length > 0 && (
                  <span className="num text-[11px] text-ink-faint">
                    {t('episodes.total', { count: episodes.length })}
                  </span>
                )}
              </div>
              {episodes.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <div className="flex items-center gap-1">
                    <input
                      value={rangeText}
                      onChange={(e) => setRangeText(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault()
                          handleApplyRange()
                        }
                      }}
                      placeholder="1-10"
                      className="h-6 w-16 rounded border border-line bg-app-surface-2 px-1.5 text-[11px] text-ink outline-none placeholder:text-ink-faint"
                    />
                    <button
                      type="button"
                      onClick={handleApplyRange}
                      className="text-[11px] text-ink-secondary underline decoration-line-strong underline-offset-2 transition-colors hover:text-ink"
                    >
                      选区间
                    </button>
                  </div>
                  <button
                    type="button"
                    onClick={handleSkipDownloaded}
                    className="text-[11px] text-ink-secondary underline decoration-line-strong underline-offset-2 transition-colors hover:text-ink"
                  >
                    跳过已下
                  </button>
                  <button
                    type="button"
                    onClick={handleSelectAll}
                    className="text-[11px] text-ink-secondary underline decoration-line-strong underline-offset-2 transition-colors hover:text-ink"
                  >
                    {t('episodes.selectAll')}
                  </button>
                  <button
                    type="button"
                    onClick={() => setSelectedIndexes([])}
                    className="text-[11px] text-ink-secondary underline decoration-line-strong underline-offset-2 transition-colors hover:text-ink"
                  >
                    {t('episodes.clearAll')}
                  </button>
                  {activeItemId && (
                    <button
                      type="button"
                      onClick={() => {
                        const activeItem = items.find((it) => it.id === activeItemId)
                        addWatchlistMutation.mutate({
                          platform,
                          item_id: activeItemId,
                          title: episodesTitle || activeItem?.title || activeItemId,
                          cover: activeItem?.cover || '',
                        })
                      }}
                      className="inline-flex items-center gap-1 rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[11px] text-ink-secondary transition-colors hover:bg-app-surface-3 hover:text-ink"
                    >
                      <BellPlus className="h-3 w-3" />
                      追更
                    </button>
                  )}
                </div>
              )}
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {loadingEpisodes ? (
                <div className="flex h-[132px] items-center justify-center gap-2 text-[12px] text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {t('episodes.loading')}
                </div>
              ) : episodesError ? (
                <div className="px-4 py-3">
                  <div className="flex items-start gap-2 rounded-lg border border-bad/20 bg-bad-soft px-3 py-2 text-[11.5px] leading-[1.6] text-bad">
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
                    <span>{episodesError}</span>
                  </div>
                </div>
              ) : episodes.length === 0 ? (
                <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
                  <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                    <Film className="h-4 w-4" />
                  </span>
                  <p className="mt-2.5 text-[12.5px] font-medium text-ink">
                    {t('episodes.empty')}
                  </p>
                  <p className="mt-1 text-[11.5px] text-ink-muted">
                    {t('episodes.emptyHint')}
                  </p>
                </div>
              ) : (
                <ul>
                  {episodes.map((episode) => {
                    const checked = selectedIndexes.includes(episode.index)
                    const downloadState = episodeStatus.get(episode.index)
                    return (
                      <li
                        key={episode.index}
                        data-episode-index={episode.index}
                        className="relative flex items-center gap-2.5 border-b border-line px-4 py-2 last:border-b-0"
                      >
                        <Checkbox
                          checked={checked}
                          onCheckedChange={() => toggleIndex(episode.index)}
                          aria-label={[episode.label, episode.title].filter(Boolean).join(' ')}
                        />
                        <span className="num w-12 flex-shrink-0 text-[11.5px] text-ink-faint">
                          {episode.label || episode.name || episode.index}
                        </span>
                        <span className="min-w-0 flex-1 truncate text-[12.5px] text-ink">
                          {episode.title}
                        </span>
                        {episode.member && (
                          <Badge
                            variant="default"
                            className="flex-shrink-0 px-1.5 py-0 text-[10.5px] leading-4"
                            title={t('episodes.memberHint')}
                          >
                            {t('episodes.member')}
                          </Badge>
                        )}
                        {downloadState && <EpisodeStatus state={downloadState} />}
                        {episode.duration > 0 && (
                          <span className="num flex-shrink-0 text-[11px] text-ink-muted">
                            {formatDuration(episode.duration)}
                          </span>
                        )}
                        <button
                          type="button"
                          title={t('episodes.downloadOne')}
                          aria-label={t('episodes.downloadOne')}
                          onClick={() => handleDownload([episode.index])}
                          disabled={
                            downloadMutation.isPending ||
                            downloadState?.status === 'running' ||
                            downloadState?.status === 'merging' ||
                            downloadState?.status === 'pending'
                          }
                          className="flex h-6 w-6 flex-shrink-0 items-center justify-center rounded text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink disabled:opacity-40"
                        >
                          <Download className="h-3.5 w-3.5" />
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>

            {episodesNotice && (
              <div className="flex items-start gap-2 border-t border-line px-4 py-2 text-[11px] leading-[1.6] text-ink-muted">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
                <span>{episodesNotice}</span>
              </div>
            )}

            {episodes.length > 0 && (
              <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-3">
                <span className="text-[11.5px] text-ink-muted">
                  {t('episodes.selectedCount', { count: selectedIndexes.length })}
                </span>
                <Button
                  type="button"
                  size="sm"
                  disabled={selectedIndexes.length === 0 || downloadMutation.isPending}
                  onClick={() => handleDownload(selectedIndexes)}
                >
                  {downloadMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Download className="h-3.5 w-3.5" />
                  )}
                  {t('episodes.download', { count: selectedIndexes.length })}
                </Button>
              </div>
            )}
          </section>
        </div>

        <section className="panel mt-4 overflow-hidden">
          <div className="panel-header">
            <h2 className="text-[13px] font-semibold tracking-tight text-ink">
              {t('task.title')}
            </h2>
          </div>
          {tasks.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
              <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                <Download className="h-4 w-4" />
              </span>
              <p className="mt-2.5 text-[12.5px] font-medium text-ink">
                {t('task.empty')}
              </p>
              <p className="mt-1 text-[11.5px] text-ink-muted">{t('task.emptyHint')}</p>
            </div>
          ) : (
            <>
              <div className="divide-y divide-line">
                {pagedTasks.map((task) => (
                  <TaskRow
                    key={task.id}
                    task={task}
                    canceling={
                      cancelTaskMutation.isPending &&
                      cancelTaskMutation.variables === task.id
                    }
                    deleting={
                      deleteTaskMutation.isPending &&
                      deleteTaskMutation.variables === task.id
                    }
                    pausing={
                      pauseTaskMutation.isPending &&
                      pauseTaskMutation.variables === task.id
                    }
                    resuming={
                      resumeTaskMutation.isPending &&
                      resumeTaskMutation.variables === task.id
                    }
                    onCancel={() => cancelTaskMutation.mutate(task.id)}
                    onPause={() => pauseTaskMutation.mutate(task.id)}
                    onResume={() => resumeTaskMutation.mutate(task.id)}
                    onRetryFailed={() => retryFailedMutation.mutate(task.id)}
                    retryingFailed={
                      retryFailedMutation.isPending &&
                      retryFailedMutation.variables === task.id
                    }
                    onDelete={() => deleteTaskMutation.mutate(task.id)}
                  />
                ))}
              </div>
              {taskPageCount > 1 && (
                <div className="flex items-center justify-end border-t border-line px-4 py-2">
                  <Pagination
                    page={taskPage}
                    pageCount={taskPageCount}
                    onPageChange={setTaskPage}
                  />
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  )
}

function EpisodeStatus({
  state,
}: {
  state: {
    status: VideoSiteItemStatus
    progress: number | null
    size: number
    downloaded: number
    parsing: boolean
  }
}) {
  const { t } = useTranslation('videoSite')
  if (state.status === 'merging') {
    return (
      <span className="flex flex-shrink-0 items-center gap-1 text-[11px] text-info">
        <Loader2 className="h-3 w-3 animate-spin" />
        {t('task.statusMerging')}
      </span>
    )
  }
  if (state.status === 'running') {
    const percent = formatPercent(livePercent(state))
    return (
      <span className="flex flex-shrink-0 items-center gap-1 text-[11px] text-info">
        <Loader2 className="h-3 w-3 animate-spin" />
        {state.parsing
          ? t('task.parsing')
          : percent !== null
            ? `${t('task.statusRunning')} ${percent}`
            : t('task.statusRunning')}
      </span>
    )
  }
  if (state.status === 'completed') {
    return (
      <span className="flex flex-shrink-0 items-center gap-1 text-[11px] text-good">
        <Check className="h-3 w-3" />
        {t('task.statusCompleted')}
      </span>
    )
  }
  if (state.status === 'failed') {
    return (
      <span className="flex flex-shrink-0 items-center gap-1 text-[11px] text-bad">
        <AlertCircle className="h-3 w-3" />
        {t('task.statusFailed')}
      </span>
    )
  }
  if (state.status === 'canceled') {
    return (
      <span className="flex flex-shrink-0 items-center gap-1 text-[11px] text-ink-faint">
        <X className="h-3 w-3" />
        {t('task.statusCanceled')}
      </span>
    )
  }
  return (
    <span className="flex flex-shrink-0 items-center gap-1 text-[11px] text-ink-faint">
      <CircleDashed className="h-3 w-3" />
      {t('task.statusPending')}
    </span>
  )
}

function ResultRow({
  item,
  active,
  onSelect,
  onDelete,
}: {
  item: VideoSiteItem
  active: boolean
  onSelect: () => void
  onDelete: () => void
}) {
  const { t } = useTranslation('videoSite')
  return (
    <li
      className={cn(
        'group flex w-full items-center gap-2 pr-3 transition-colors',
        active ? 'bg-app-surface-2' : 'hover:bg-app-surface-2',
      )}
    >
      <button
        type="button"
        data-item-id={item.id}
        onClick={onSelect}
        aria-current={active ? 'true' : undefined}
        className="flex min-w-0 flex-1 items-center gap-3 py-3 pl-4 pr-1 text-left"
      >
        <span className="relative flex h-14 w-[88px] flex-shrink-0 items-center justify-center overflow-hidden rounded-lg border border-line bg-app-surface-3 text-ink-faint">
          <Film className="h-4 w-4" />
          {item.cover && (
            <span className="absolute inset-0">
              <RemoteImage
                src={item.cover}
                alt={item.title}
                className="h-full w-full object-cover"
              />
            </span>
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2">
            <span className="truncate text-[13px] font-medium text-ink">{item.title}</span>
            {item.episode_total > 0 && (
              <span className="flex-shrink-0 rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                {t('item.episodes', { count: item.episode_total })}
              </span>
            )}
          </span>
          {item.subtitle && (
            <span className="mt-1 block truncate text-[11.5px] text-ink-muted">
              {item.subtitle}
            </span>
          )}
        </span>
        <span
          className={cn(
            'flex-shrink-0 text-[11.5px]',
            active ? 'text-ink' : 'text-ink-faint',
          )}
        >
          {active ? t('item.selected') : t('item.select')}
        </span>
      </button>
      <button
        type="button"
        aria-label={t('item.delete')}
        title={t('item.delete')}
        onClick={(event) => {
          event.stopPropagation()
          onDelete()
        }}
        className="inline-flex h-7 flex-shrink-0 items-center gap-1 rounded-md border border-transparent px-2 text-[11.5px] text-ink-faint transition-colors hover:border-bad/25 hover:bg-bad-soft hover:text-bad"
      >
        <Trash2 className="h-3.5 w-3.5" />
        <span>{t('item.delete')}</span>
      </button>
    </li>
  )
}

function RowAction({
  label,
  onClick,
  icon: Icon,
  disabled,
  danger,
  spin,
}: {
  label: string
  onClick: () => void
  icon: typeof Check
  disabled?: boolean
  danger?: boolean
  spin?: boolean
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        'inline-flex h-6 w-6 items-center justify-center rounded text-ink-faint transition-colors',
        disabled
          ? 'cursor-not-allowed opacity-40'
          : danger
            ? 'hover:bg-bad-soft hover:text-bad'
            : 'hover:bg-app-surface-3 hover:text-ink-secondary',
      )}
    >
      <Icon className={cn('h-3.5 w-3.5', spin && 'animate-spin')} />
    </button>
  )
}

function TaskRow({
  task,
  canceling,
  deleting,
  pausing,
  resuming,
  retryingFailed,
  onCancel,
  onPause,
  onResume,
  onRetryFailed,
  onDelete,
}: {
  task: VideoSiteDownloadTask
  canceling: boolean
  deleting: boolean
  pausing: boolean
  resuming: boolean
  retryingFailed: boolean
  onCancel: () => void
  onPause: () => void
  onResume: () => void
  onRetryFailed: () => void
  onDelete: () => void
}) {
  const { t } = useTranslation('videoSite')
  const running = task.status === 'running'
  const paused = task.status === 'paused'
  const status = (() => {
    if (task.status === 'completed')
      return { label: t('task.completed'), className: 'text-good', icon: Check }
    if (task.status === 'failed')
      return { label: t('task.failed'), className: 'text-bad', icon: AlertCircle }
    if (task.status === 'canceled')
      return { label: t('task.statusCanceled'), className: 'text-ink-faint', icon: CircleDashed }
    if (paused)
      return { label: t('task.statusPaused'), className: 'text-warn', icon: Pause }
    return { label: t('task.running'), className: 'text-info', icon: Loader2 }
  })()
  const StatusIcon = status.icon
  return (
    <div className="px-4 py-3" data-task-id={task.id}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="truncate text-[12.5px] font-medium text-ink">{task.title}</span>
        {task.platform && (
          <span className="flex-shrink-0 rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
            {t(`platform.${task.platform}`)}
          </span>
        )}
        <span
          className={cn('flex flex-shrink-0 items-center gap-1 text-[11.5px]', status.className)}
        >
          <StatusIcon className={cn('h-3.5 w-3.5', running && 'animate-spin')} />
          {status.label}
        </span>
        <span className="num text-[11.5px] text-ink-muted">
          {t('task.progress', { finished: task.finished, total: task.total })}
        </span>
        {task.started_at && (
          <span className="num text-[11.5px] text-ink-faint">
            {t('task.startedAt', { time: formatClock(task.started_at) })}
          </span>
        )}
        {task.elapsed > 0 && (
          <span className="num text-[11.5px] text-ink-faint">
            {t('task.elapsed', { time: formatDuration(task.elapsed) })}
          </span>
        )}
        {task.failed > 0 && (
          <span className="num text-[11.5px] text-bad">
            {t('task.failedCount', { count: task.failed })}
          </span>
        )}
        <span className="ml-auto flex flex-shrink-0 items-center gap-0.5">
          {running && (
            <>
              <RowAction
                label={t('task.pause')}
                onClick={onPause}
                disabled={pausing}
                icon={pausing ? Loader2 : Pause}
                spin={pausing}
              />
              <RowAction
                label={t('task.cancel')}
                onClick={onCancel}
                disabled={canceling}
                icon={canceling ? Loader2 : X}
                spin={canceling}
              />
            </>
          )}
          {paused && (
            <>
              <RowAction
                label={t('task.resume')}
                onClick={onResume}
                disabled={resuming}
                icon={resuming ? Loader2 : Play}
                spin={resuming}
              />
              <RowAction
                label={t('task.cancel')}
                onClick={onCancel}
                disabled={canceling}
                icon={canceling ? Loader2 : X}
                spin={canceling}
              />
            </>
          )}
          {!running && task.items.some((e) => e.status === 'failed' || e.status === 'canceled') && (
            <RowAction
              label="重试失败集"
              onClick={onRetryFailed}
              disabled={retryingFailed}
              icon={retryingFailed ? Loader2 : RotateCw}
              spin={retryingFailed}
            />
          )}
          <RowAction
            label={running ? t('task.deleteDisabled') : t('task.delete')}
            onClick={onDelete}
            disabled={running || deleting}
            icon={deleting ? Loader2 : Trash2}
            spin={deleting}
            danger
          />
        </span>
      </div>
      <ul className="mt-2 space-y-1.5">
        {task.items.map((item) => (
          <TaskItemRow key={`${task.id}-${item.index}`} item={item} />
        ))}
      </ul>
    </div>
  )
}

function TaskItemRow({ item }: { item: VideoSiteDownloadItem }) {
  const { t } = useTranslation('videoSite')
  const rawPercent = livePercent(item)
  const percent = formatPercent(rawPercent)
  const barWidth = rawPercent !== null ? Math.min(100, Math.max(0, rawPercent)) : 0
  // 分片流刚开始时 size/downloaded 都可能还是 0，占位显示，别让整行看起来没在跑
  const sizeText =
    item.size > 0
      ? `${formatBytes(item.downloaded)} / ${formatBytes(item.size)}`
      : `${formatBytes(item.downloaded)} / ${t('task.sizePending')}`
  if (item.status === 'merging') {
    return (
      <li data-episode-index={item.index}>
        <div className="flex items-center gap-2 text-[11.5px]">
          <Loader2 className="h-3.5 w-3.5 flex-shrink-0 animate-spin text-info" />
          <span className="truncate text-ink-secondary">{item.title}</span>
          {item.quality && (
            <span className="num flex-shrink-0 text-ink-faint">{item.quality}</span>
          )}
          <span className="num ml-auto flex flex-shrink-0 items-center gap-2 text-[11px] text-ink-muted">
            {item.elapsed > 0 && <span>{formatDuration(item.elapsed)}</span>}
            <span>{t('task.statusMerging')}</span>
          </span>
        </div>
        <span className="mt-1 block h-[3px] w-full overflow-hidden rounded-full bg-app-surface-3">
          <span
            className="block h-full bg-info transition-[width] duration-500"
            style={{ width: '100%' }}
          />
        </span>
      </li>
    )
  }
  if (item.status === 'running') {
    return (
      <li data-episode-index={item.index}>
        <div className="flex items-center gap-2 text-[11.5px]">
          <Loader2 className="h-3.5 w-3.5 flex-shrink-0 animate-spin text-info" />
          <span className="truncate text-ink-secondary">{item.title}</span>
          {item.quality && (
            <span className="num flex-shrink-0 text-ink-faint">{item.quality}</span>
          )}
          <span className="num ml-auto flex flex-shrink-0 items-center gap-2 text-[11px] text-ink-muted">
            <span>{sizeText}</span>
            <span>{formatBytes(item.speed)}/s</span>
            {item.elapsed > 0 && <span>{formatDuration(item.elapsed)}</span>}
            <span className="text-info">{percent ?? t('task.parsing')}</span>
          </span>
        </div>
        {percent !== null && (
          <span className="mt-1 block h-[3px] w-full overflow-hidden rounded-full bg-app-surface-3">
            <span
              className="block h-full bg-info transition-[width] duration-500"
              style={{ width: `${barWidth}%` }}
            />
          </span>
        )}
      </li>
    )
  }
  if (item.status === 'paused') {
    return (
      <li data-episode-index={item.index}>
        <div className="flex items-center gap-2 text-[11.5px]">
          <Pause className="h-3.5 w-3.5 flex-shrink-0 text-warn" />
          <span className="truncate text-ink-secondary">{item.title}</span>
          {item.quality && (
            <span className="num flex-shrink-0 text-ink-faint">{item.quality}</span>
          )}
          <span className="num ml-auto flex flex-shrink-0 items-center gap-2 text-[11px] text-ink-muted">
            {item.elapsed > 0 && <span>{formatDuration(item.elapsed)}</span>}
            <span className="text-warn">{t('task.statusPaused')}</span>
          </span>
        </div>
        {percent !== null && (
          <span className="mt-1 block h-[3px] w-full overflow-hidden rounded-full bg-app-surface-3">
            <span
              className="block h-full bg-warn transition-[width] duration-500"
              style={{ width: `${barWidth}%` }}
            />
          </span>
        )}
      </li>
    )
  }
  if (item.status === 'completed') {
    return (
      <li className="flex items-center gap-2 text-[11.5px] text-ink-secondary">
        <Check className="h-3.5 w-3.5 flex-shrink-0 text-good" />
        <span className="truncate">{item.title}</span>
        {item.quality && (
          <span className="num flex-shrink-0 text-ink-faint">{item.quality}</span>
        )}
        <span className="num ml-auto flex flex-shrink-0 items-center gap-2 text-[11px] text-ink-faint">
          {item.elapsed > 0 && (
            <span>{t('task.itemElapsed', { time: formatDuration(item.elapsed) })}</span>
          )}
          {item.size > 0 && <span>{formatBytes(item.size)}</span>}
        </span>
      </li>
    )
  }
  if (item.status === 'failed') {
    return (
      <li className="flex items-center gap-2 text-[11.5px] text-bad">
        <AlertCircle className="h-3.5 w-3.5 flex-shrink-0" />
        <span className="truncate">{item.title}</span>
        {item.error && (
          <span className="truncate text-bad/80" title={item.error}>
            · {item.error}
          </span>
        )}
      </li>
    )
  }
  if (item.status === 'canceled') {
    return (
      <li className="flex items-center gap-2 text-[11.5px] text-ink-faint">
        <X className="h-3.5 w-3.5 flex-shrink-0" />
        <span className="truncate">{item.title}</span>
        {(item.size > 0 || item.downloaded > 0) && (
          <span className="num ml-auto flex-shrink-0 text-[11px]">{sizeText}</span>
        )}
        <span className="flex-shrink-0">{t('task.statusCanceled')}</span>
      </li>
    )
  }
  return (
    <li className="flex items-center gap-2 text-[11.5px] text-ink-muted">
      <CircleDashed className="h-3.5 w-3.5 flex-shrink-0" />
      <span className="truncate">{item.title}</span>
      <span className="ml-auto flex-shrink-0">{t('task.statusPending')}</span>
    </li>
  )
}
