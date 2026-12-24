import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Eye,
  EyeClosed,
  EyeOff,
  Loader2,
  Lock,
  RefreshCw,
  ShieldBan,
  ShieldCheck,
  Smartphone,
  Unlock,
  Upload,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import type {
  ComicChapterOption,
  ComicPageItem,
  ComicReaderState,
} from './PrivateComicReaderDialog'
import type { DetailTarget, NovelChapterOption } from './PrivateDetailDialog'
import { PrivateDiscoverTab } from './PrivateDiscoverTab'
import { PrivateFavoritesTab } from './PrivateFavoritesTab'
import { getSavedNovelProgress } from './novelProgress'
import type { NovelReaderState } from './PrivateNovelReaderDialog'
import { PrivateHistoryTab } from './PrivateHistoryTab'
import type { MediaEpisodeOption, MediaStreamOption } from './PrivateMediaPlayerDialog'
import { PrivateOfflineTab } from './PrivateOfflineTab'
import { PrivatePluginsTab } from './PrivatePluginsTab'
import { PrivateTasksTab } from './PrivateTasksTab'

const BackupArchiveDialog = lazy(() =>
  import('@/components/favorites/BackupArchiveDialog').then((m) => ({
    default: m.BackupArchiveDialog,
  })),
)
const TagFilterDialog = lazy(() =>
  import('@/components/favorites/TagFilterDialog').then((m) => ({
    default: m.TagFilterDialog,
  })),
)
const PrivateComicReaderDialog = lazy(() =>
  import('./PrivateComicReaderDialog').then((m) => ({
    default: m.PrivateComicReaderDialog,
  })),
)
const PrivateDetailDialog = lazy(() =>
  import('./PrivateDetailDialog').then((m) => ({
    default: m.PrivateDetailDialog,
  })),
)
const PrivateGameDialog = lazy(() =>
  import('./PrivateGameDialog').then((m) => ({
    default: m.PrivateGameDialog,
  })),
)
const PrivateMobileAccessDialog = lazy(() =>
  import('./PrivateMobileAccessDialog').then((m) => ({
    default: m.PrivateMobileAccessDialog,
  })),
)
const PrivateNovelReaderDialog = lazy(() =>
  import('./PrivateNovelReaderDialog').then((m) => ({
    default: m.PrivateNovelReaderDialog,
  })),
)
const PrivateMediaPlayerDialog = lazy(() =>
  import('./PrivateMediaPlayerDialog').then((m) => ({
    default: m.PrivateMediaPlayerDialog,
  })),
)
import { usePrivateContentStore } from './privateContentStore'
import {
  getPluginKindLabel,
  normalizePluginKind,
  type SearchResultItem,
} from './types'
import { getApiErrorMessage } from '@/lib/apiError'
import { isPrivateAccessError } from '@/lib/privateAccess'
import { hashPin, verifyPin } from '@/lib/privatePrefs'
import {
  galleryApi,
  getPluginSiteUrl,
  sourcePluginsApi,
  tagFilterApi,
  type OfflineGalleryItem,
  type SourcePluginInfo,
} from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'

const PIN_STORAGE_KEY = 'mwb_private_pin'
const BLUR_STORAGE_KEY = 'mwb_private_blur'
const TAB_COUNTS_STORAGE_KEY = 'mwb_private_tab_counts_v1'

type PrivateTabCounts = {
  offline: number
  tasks: number
  favorites: number
  history: number
  plugins: number
  activeTasks: number
}

function loadPrivateTabCounts(): Partial<PrivateTabCounts> {
  try {
    const raw = window.localStorage.getItem(TAB_COUNTS_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as Record<string, unknown>
    const next: Partial<PrivateTabCounts> = {}
    for (const key of ['offline', 'tasks', 'favorites', 'history', 'plugins', 'activeTasks']) {
      const value = parsed?.[key]
      if (typeof value === 'number' && Number.isFinite(value) && value >= 0) {
        next[key as keyof PrivateTabCounts] = Math.floor(value)
      }
    }
    return next
  } catch {
    return {}
  }
}

function persistPrivateTabCounts(counts: Partial<PrivateTabCounts>) {
  try {
    window.localStorage.setItem(TAB_COUNTS_STORAGE_KEY, JSON.stringify(counts))
  } catch {
    // 隐私模式下 localStorage 可能不可用，忽略即可，仅失去首屏计数加速
  }
}

async function fileToBase64(file: File): Promise<string> {
  const buf = await file.arrayBuffer()
  const bytes = new Uint8Array(buf)
  let binary = ''
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i])
  }
  return btoa(binary)
}

function interleaveBuckets(buckets: SearchResultItem[][]): SearchResultItem[] {
  const ordered = [...buckets].sort((a, b) => {
    const aHasCover = a.some((x) => Boolean(x.cover)) ? 1 : 0
    const bHasCover = b.some((x) => Boolean(x.cover)) ? 1 : 0
    return bHasCover - aHasCover
  })
  const total = ordered.reduce((acc, b) => acc + b.length, 0)
  const out: SearchResultItem[] = []
  let round = 0
  while (out.length < total) {
    let added = false
    for (const bucket of ordered) {
      if (round < bucket.length) {
        out.push(bucket[round])
        added = true
      }
    }
    if (!added) break
    round++
  }
  return out
}

function interleaveBySource(
  items: SearchResultItem[],
  scoreBySource?: Map<string, number>,
): SearchResultItem[] {
  const buckets = new Map<string, SearchResultItem[]>()
  for (const item of items) {
    const list = buckets.get(item.sourceId)
    if (list) list.push(item)
    else buckets.set(item.sourceId, [item])
  }
  const directEntries: Array<{ sid: string; bucket: SearchResultItem[] }> = []
  const catalogEntries: Array<{ sid: string; bucket: SearchResultItem[] }> = []
  for (const [sid, bucket] of buckets.entries()) {
    if (bucket.some((x) => x.metadataOnly)) catalogEntries.push({ sid, bucket })
    else directEntries.push({ sid, bucket })
  }
  const sortByPopularity = (a: { sid: string }, b: { sid: string }) =>
    (scoreBySource?.get(b.sid) ?? 0) - (scoreBySource?.get(a.sid) ?? 0)
  directEntries.sort(sortByPopularity)
  catalogEntries.sort(sortByPopularity)
  // Directly readable/playable popular/pinned/frequent sources always come first
  return [
    ...interleaveBuckets(directEntries.map((x) => x.bucket)),
    ...interleaveBuckets(catalogEntries.map((x) => x.bucket)),
  ]
}

export function PrivateContentPage() {
  const queryClient = useQueryClient()
  const {
    activeTab,
    setActiveTab,
    incognito,
    setIncognito,
    sessionUnlocked,
    setSessionUnlocked,
    queryText,
    setQueryText,
    kindFilter,
    setKindFilter,
    sourceFilter,
    setSourceFilter,
    results,
    setResults,
    filteredCount,
    setFilteredCount,
    currentPage,
    setCurrentPage,
    lastQuery,
    setLastQuery,
    pluginQuery,
    setPluginQuery,
    pluginStatusFilter,
    setPluginStatusFilter,
    favoriteGroupFilter,
    setFavoriteGroupFilter,
    clearSensitiveResults,
  } = usePrivateContentStore()

  const [blurCovers, setBlurCovers] = useState<boolean>(() => {
    try {
      return localStorage.getItem(BLUR_STORAGE_KEY) === '1'
    } catch {
      return false
    }
  })
  const [storedPin, setStoredPin] = useState<string>(() => {
    try {
      return localStorage.getItem(PIN_STORAGE_KEY) || ''
    } catch {
      return ''
    }
  })
  const locked = Boolean(storedPin) && !sessionUnlocked
  const [pinInput, setPinInput] = useState('')
  const [pinSetupOpen, setPinSetupOpen] = useState(false)
  const [newPin, setNewPin] = useState('')

  const [pluginKindFilter, setPluginKindFilter] = useState('all')
  const [novelReader, setNovelReader] = useState<NovelReaderState | null>(null)
  const [tagFilterOpen, setTagFilterOpen] = useState(false)
  const [backupOpen, setBackupOpen] = useState(false)
  const [mobileAccessOpen, setMobileAccessOpen] = useState(false)
  const [detailTarget, setDetailTarget] = useState<DetailTarget | null>(null)

  // Per-plugin Cookie & proxy config dialog
  const [pluginCfgTarget, setPluginCfgTarget] = useState<SourcePluginInfo | null>(null)
  const [pluginCookie, setPluginCookie] = useState('')
  const [pluginProxy, setPluginProxy] = useState('')
  const [savingPluginCfg, setSavingPluginCfg] = useState(false)
  const [browserLoggingIn, setBrowserLoggingIn] = useState(false)

  // Video / Audio player & Web Game dialog state
  const [mediaPlayer, setMediaPlayer] = useState<{
    title: string
    cover?: string
    mode: 'video' | 'audio'
    streams: MediaStreamOption[]
    episodes: MediaEpisodeOption[]
    sourceId?: string
    itemId?: string
    localMediaPath?: string
  } | null>(null)
  const [gamePlayer, setGamePlayer] = useState<{
    title: string
    url: string
    kind?: string
    player?: string
  } | null>(null)
  const [checkingUpdates, setCheckingUpdates] = useState(false)

  // Search state (results/filters live in usePrivateContentStore so switching sidebar menus keeps them)
  const [searching, setSearching] = useState(false)
  const [activeFeedKey, setActiveFeedKey] = useState('')

  // Global default proxy & health check state
  const [globalProxyInput, setGlobalProxyInput] = useState('')
  const [detectedSystemProxy, setDetectedSystemProxy] = useState('')
  const [detectingProxy, setDetectingProxy] = useState(false)
  const [savingGlobalProxy, setSavingGlobalProxy] = useState(false)
  const [testingProxy, setTestingProxy] = useState(false)
  const [healthIntervalSec, setHealthIntervalSec] = useState('1800')
  const [checkingAllHealth, setCheckingAllHealth] = useState(false)
  const [testingPluginId, setTestingPluginId] = useState<string | null>(null)
  const wasHealthCheckingRef = useRef(false)
  const lastHealthCompletedRef = useRef(-1)

  // Reverse image search state
  const [reverseOpen, setReverseOpen] = useState(false)
  const [reversePluginId, setReversePluginId] = useState('')
  const [reverseFile, setReverseFile] = useState<File | null>(null)
  const [reverseSearching, setReverseSearching] = useState(false)
  const [reverseResults, setReverseResults] = useState<Array<Record<string, unknown>>>([])
  const reverseFileRef = useRef<HTMLInputElement>(null)

  // Offline / CBZ state
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null)
  const [exportingKey, setExportingKey] = useState<string | null>(null)
  const [deletingOfflineId, setDeletingOfflineId] = useState<string | null>(null)
  const [importingCbz, setImportingCbz] = useState(false)
  const completedTranslateJobIdsRef = useRef<Set<string>>(new Set())

  const {
    data: translateJobs = [],
    isError: translateJobsError,
    error: translateJobsQueryError,
  } = useQuery({
    queryKey: ['comicTranslateJobs'],
    queryFn: galleryApi.listTranslateJobs,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (query) => {
      if (query.state.status === 'error') {
        return isPrivateAccessError(query.state.error) ? false : 3000
      }
      const jobs = query.state.data ?? []
      return jobs.some((j) => j.status === 'running') ? 2000 : false
    },
  })

  useEffect(() => {
    for (const job of translateJobs) {
      if (job.status === 'completed' && !completedTranslateJobIdsRef.current.has(job.id)) {
        completedTranslateJobIdsRef.current.add(job.id)
        toast.success(`《${job.title}》全本 AI 汉化完成（共 ${job.translated_regions} 处气泡），已保存到本地书库`)
        void queryClient.invalidateQueries({ queryKey: ['offlineGalleries'] })
      } else if (job.status === 'failed' && !completedTranslateJobIdsRef.current.has(job.id)) {
        completedTranslateJobIdsRef.current.add(job.id)
        toast.error(`《${job.title}》AI 汉化失败：${job.error || '未知错误'}`)
      }
    }
  }, [translateJobs, queryClient])

  const handleTranslateOfflineBook = async (item: OfflineGalleryItem) => {
    try {
      await galleryApi.translateBook({ offline_item_id: item.id })
      toast.success(`已启动《${item.title}》全本 AI 汉化任务（共 ${item.page_count} 页）`)
      void queryClient.invalidateQueries({ queryKey: ['comicTranslateJobs'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  // Immersive comic / gallery reader state
  const [comicReader, setComicReader] = useState<ComicReaderState | null>(null)

  // Plugin install dialog
  const [installOpen, setInstallOpen] = useState(false)
  const [pluginIdInput, setPluginIdInput] = useState('')
  const [pluginCodeInput, setPluginCodeInput] = useState('')
  const [pluginFileName, setPluginFileName] = useState('')
  const [installing, setInstalling] = useState(false)
  const pluginFileRef = useRef<HTMLInputElement>(null)
  const [manifestOpen, setManifestOpen] = useState(false)
  const [manifestUrl, setManifestUrl] = useState(
    'https://raw.githubusercontent.com/twobirdsfly/Hentai-Park/HEAD/assets/sources/index.json',
  )
  const [importingManifest, setImportingManifest] = useState(false)

  const {
    data: plugins = [],
    isSuccess: pluginsLoaded,
    isLoading: pluginsLoading,
    isError: pluginsError,
    error: pluginsQueryError,
  } = useQuery({
    queryKey: ['sourcePlugins'],
    queryFn: sourcePluginsApi.list,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchOnMount: 'always',
    refetchInterval: (query) =>
      query.state.status === 'error' && !isPrivateAccessError(query.state.error) ? 3000 : false,
  })
  const { data: healthStatus } = useQuery({
    queryKey: ['sourceHealthStatus'],
    queryFn: sourcePluginsApi.getHealthStatus,
    enabled: !locked,
    refetchInterval: (query) => (checkingAllHealth || query.state.data?.checking_now ? 1200 : false),
  })

  useEffect(() => {
    if (!healthStatus) return
    if (healthStatus.checking_now) {
      wasHealthCheckingRef.current = true
      if (!checkingAllHealth) {
        setCheckingAllHealth(true)
      }
      if (healthStatus.completed !== lastHealthCompletedRef.current) {
        lastHealthCompletedRef.current = healthStatus.completed
        void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
      }
    } else if (wasHealthCheckingRef.current) {
      wasHealthCheckingRef.current = false
      lastHealthCompletedRef.current = -1
      setCheckingAllHealth(false)
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
      toast.success(
        `检测完成：连通 ${healthStatus.ok_count} 个，不通 ${healthStatus.fail_count} 个（已自动跳过）`,
      )
    }
  }, [healthStatus, checkingAllHealth, queryClient])
  const {
    data: offlineItems = [],
    isSuccess: offlineLoaded,
    isError: offlineError,
    error: offlineQueryError,
  } = useQuery({
    queryKey: ['privateOffline'],
    queryFn: galleryApi.listOffline,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchOnMount: 'always',
    refetchInterval: (query) =>
      query.state.status === 'error' && !isPrivateAccessError(query.state.error) ? 3000 : false,
  })
  const {
    data: offlineTasksData,
    isSuccess: tasksLoaded,
    isError: tasksError,
    error: tasksQueryError,
  } = useQuery({
    queryKey: ['privateOfflineTasks'],
    queryFn: galleryApi.listTasks,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchOnMount: 'always',
    refetchInterval: (query) => {
      if (query.state.status === 'error') {
        return isPrivateAccessError(query.state.error) ? false : 3000
      }
      return (query.state.data?.active_count ?? 0) > 0 ? 1000 : false
    },
  })
  const offlineTasks = offlineTasksData?.tasks ?? []
  const activeOfflineTaskCount = offlineTasksData?.active_count ?? 0
  const lastCompletedTaskCountRef = useRef(0)
  const searchSeqRef = useRef(0)

  useEffect(() => {
    const completed = offlineTasksData?.completed_count ?? 0
    if (completed > lastCompletedTaskCountRef.current) {
      void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
    }
    lastCompletedTaskCountRef.current = completed
  }, [offlineTasksData?.completed_count, queryClient])
  const {
    data: privateFavorites = [],
    isSuccess: favoritesLoaded,
    isError: favoritesError,
    error: favoritesQueryError,
  } = useQuery({
    queryKey: ['privateFavorites'],
    queryFn: galleryApi.listFavorites,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchOnMount: 'always',
    refetchInterval: (query) =>
      query.state.status === 'error' && !isPrivateAccessError(query.state.error) ? 3000 : false,
  })
  const {
    data: historyItems = [],
    isSuccess: historyLoaded,
    isError: historyError,
    error: historyQueryError,
  } = useQuery({
    queryKey: ['privateHistory'],
    queryFn: galleryApi.listHistory,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchOnMount: 'always',
    refetchInterval: (query) =>
      query.state.status === 'error' && !isPrivateAccessError(query.state.error) ? 3000 : false,
  })
  // 顶部 tab 计数先用上次成功结果首屏渲染，后台请求完成后再校正，避免刷新时长时间显示 0。
  const [cachedTabCounts, setCachedTabCounts] = useState<Partial<PrivateTabCounts>>(
    loadPrivateTabCounts,
  )
  useEffect(() => {
    if (
      !pluginsLoaded &&
      !offlineLoaded &&
      !tasksLoaded &&
      !favoritesLoaded &&
      !historyLoaded
    ) {
      return
    }
    setCachedTabCounts((prev) => {
      const next = { ...prev }
      if (pluginsLoaded) next.plugins = plugins.length
      if (offlineLoaded) next.offline = offlineItems.length
      if (tasksLoaded) {
        next.tasks = offlineTasksData?.tasks?.length ?? 0
        next.activeTasks = offlineTasksData?.active_count ?? 0
      }
      if (favoritesLoaded) next.favorites = privateFavorites.length
      if (historyLoaded) next.history = historyItems.length
      const changed = (Object.keys(next) as Array<keyof PrivateTabCounts>).some(
        (key) => next[key] !== prev[key],
      )
      if (!changed) return prev
      persistPrivateTabCounts(next)
      return next
    })
  }, [
    pluginsLoaded,
    plugins.length,
    offlineLoaded,
    offlineItems.length,
    tasksLoaded,
    offlineTasksData?.tasks?.length,
    offlineTasksData?.active_count,
    favoritesLoaded,
    privateFavorites.length,
    historyLoaded,
    historyItems.length,
  ])
  const offlineTabCount = offlineLoaded ? offlineItems.length : (cachedTabCounts.offline ?? 0)
  const tasksTabCount = tasksLoaded
    ? (offlineTasksData?.tasks?.length ?? 0)
    : (cachedTabCounts.tasks ?? 0)
  const activeTasksTabCount = tasksLoaded
    ? activeOfflineTaskCount
    : (cachedTabCounts.activeTasks ?? 0)
  const favoritesTabCount = favoritesLoaded
    ? privateFavorites.length
    : (cachedTabCounts.favorites ?? 0)
  const historyTabCount = historyLoaded ? historyItems.length : (cachedTabCounts.history ?? 0)
  const pluginsTabCount = pluginsLoaded ? plugins.length : (cachedTabCounts.plugins ?? 0)
  const privateAccessDenied = [
    translateJobsQueryError,
    pluginsQueryError,
    offlineQueryError,
    tasksQueryError,
    favoritesQueryError,
    historyQueryError,
  ].some(isPrivateAccessError)
  const hasPrivateDataError =
    pluginsError || offlineError || tasksError || favoritesError || historyError || translateJobsError
  const retryPrivateData = () => {
    void Promise.all([
      queryClient.refetchQueries({ queryKey: ['sourcePlugins'] }),
      queryClient.refetchQueries({ queryKey: ['sourceHealthStatus'] }),
      queryClient.refetchQueries({ queryKey: ['privateOffline'] }),
      queryClient.refetchQueries({ queryKey: ['privateOfflineTasks'] }),
      queryClient.refetchQueries({ queryKey: ['privateFavorites'] }),
      queryClient.refetchQueries({ queryKey: ['privateHistory'] }),
    ])
  }

  useEffect(() => {
    if (locked) return
    sourcePluginsApi
      .getGlobalConfig()
      .then((cfg) => {
        setGlobalProxyInput(cfg.default_proxy_url || '')
        setDetectedSystemProxy(cfg.detected_system_proxy || '')
        setHealthIntervalSec(String(cfg.health_interval_sec ?? 1800))
      })
      .catch(() => {})
  }, [locked])

  const favoriteGroups = useMemo(() => {
    const base = ['默认', '待看', '精选']
    const set = new Set<string>(base)
    privateFavorites.forEach((f) => {
      if (f.group) set.add(f.group)
    })
    return Array.from(set)
  }, [privateFavorites])

  const filteredFavorites = useMemo(() => {
    if (favoriteGroupFilter === 'all') return privateFavorites
    return privateFavorites.filter((f) => (f.group || '默认') === favoriteGroupFilter)
  }, [privateFavorites, favoriteGroupFilter])

  const validPlugins = useMemo(() => plugins.filter((p) => p.valid), [plugins])
  const sourceNameMap = useMemo(() => {
    const map: Record<string, string> = {}
    for (const p of plugins) {
      map[p.id] = String(p.manifest?.name || p.id)
    }
    return map
  }, [plugins])
  const pluginKindCounts = useMemo(() => {
    const counts: Record<string, number> = { all: plugins.length }
    for (const p of plugins) {
      const k = normalizePluginKind(p.manifest.kind)
      counts[k] = (counts[k] ?? 0) + 1
    }
    return counts
  }, [plugins])
  const pluginStatusCounts = useMemo(
    () => ({
      all: plugins.length,
      ok: plugins.filter((p) => p.health?.status === 'ok').length,
      fail: plugins.filter((p) => p.health?.status === 'fail').length,
      enabled: plugins.filter((p) => p.enabled !== false).length,
      valid: validPlugins.length,
    }),
    [plugins, validPlugins],
  )
  const filteredPlugins = useMemo(() => {
    const q = pluginQuery.trim().toLowerCase()
    return plugins.filter((p) => {
      if (pluginKindFilter !== 'all' && normalizePluginKind(p.manifest.kind) !== pluginKindFilter) {
        return false
      }
      if (pluginStatusFilter === 'enabled' && p.enabled === false) return false
      if (pluginStatusFilter === 'valid' && !p.valid) return false
      if (pluginStatusFilter === 'ok' && p.health?.status !== 'ok') return false
      if (pluginStatusFilter === 'fail' && p.health?.status !== 'fail') return false
      if (q) {
        const hay = `${p.id} ${p.manifest.name || ''} ${p.manifest.kind || ''} ${getPluginKindLabel(p.manifest.kind)} ${p.category_label || ''} ${p.description || p.manifest.description || ''}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [plugins, pluginQuery, pluginKindFilter, pluginStatusFilter])
  const reversePlugins = useMemo(
    () => validPlugins.filter((p) => p.manifest.hasReverseSearch),
    [validPlugins],
  )
  const favoriteKeys = useMemo(
    () => new Set(privateFavorites.map((f) => `${f.source_id}:${f.item_id}`)),
    [privateFavorites],
  )
  const totalUnreadUpdates = useMemo(
    () => privateFavorites.reduce((acc, f) => acc + (f.unread_updates || 0), 0),
    [privateFavorites],
  )

  const toggleBlur = () => {
    const next = !blurCovers
    setBlurCovers(next)
    try {
      localStorage.setItem(BLUR_STORAGE_KEY, next ? '1' : '0')
    } catch {
      // ignore
    }
  }

  const handleLockClick = () => {
    if (!storedPin) {
      setPinSetupOpen(true)
      return
    }
    clearSensitiveResults()
    setReverseResults([])
    setDetailTarget(null)
    setMediaPlayer(null)
    setGamePlayer(null)
    setNovelReader(null)
    setComicReader(null)
  }

  const handleSavePin = async () => {
    const trimmed = newPin.trim()
    try {
      if (trimmed) {
        const hashed = await hashPin(trimmed)
        localStorage.setItem(PIN_STORAGE_KEY, hashed)
        setStoredPin(hashed)
        setSessionUnlocked(true)
        toast.success('隐私 PIN 码已更新')
      } else {
        localStorage.removeItem(PIN_STORAGE_KEY)
        setStoredPin('')
        setSessionUnlocked(false)
        toast.success('已取消隐私 PIN 码')
      }
      setNewPin('')
      setPinSetupOpen(false)
    } catch {
      toast.error('保存 PIN 码失败')
    }
  }

  const handleUnlock = async () => {
    if (await verifyPin(pinInput, storedPin)) {
      setSessionUnlocked(true)
      setPinInput('')
    } else {
      toast.error('PIN 码不正确')
    }
  }

  const runBatchQuery = async (
    query: string,
    page = 1,
    append = false,
    opts?: { feedKey?: string; overrideKind?: string; overrideSource?: string },
  ) => {
    const seq = ++searchSeqRef.current
    const isStale = () => searchSeqRef.current !== seq
    const effSource = opts?.overrideSource ?? sourceFilter
    const effKind = opts?.overrideKind ?? kindFilter
    const effFeedKey = opts?.feedKey !== undefined ? opts.feedKey : activeFeedKey
    const targets =
      effSource === 'all'
        ? validPlugins.filter(
            (p) =>
              p.enabled !== false &&
              p.health?.status !== 'fail' &&
              !p.manifest.hasReverseSearch &&
              (effKind === 'all' || normalizePluginKind(p.manifest.kind) === effKind),
          )
        : validPlugins.filter((p) => p.id === effSource)
    if (!targets.length) {
      setSearching(false)
      toast.info(
        effKind === 'all'
          ? '暂无可用的连通插件源（已自动跳过标记为不通的源），请先检测或启用插件'
          : `暂无可用的「${getPluginKindLabel(effKind)}」连通插件源（已自动跳过停用或不通的源）`,
      )
      return
    }
    setSearching(true)
    setLastQuery(query)
    setCurrentPage(page)
    if (!append) {
      setResults([])
      setFilteredCount(0)
    }
    try {
      const queue = [...targets].sort(
        (a, b) => (b.popularity_score ?? 0) - (a.popularity_score ?? 0),
      )
      const scoreBySource = new Map(
        validPlugins.map((p) => [p.id, p.popularity_score ?? 0]),
      )
      const workerCount = Math.min(6, queue.length)
      const workers = Array.from({ length: workerCount }, async () => {
        while (queue.length > 0) {
          if (isStale()) break
          const plugin = queue.shift()
          if (!plugin) break
          try {
            const res = (await sourcePluginsApi.invoke(plugin.id, 'search', {
              query,
              page,
              ...(!query && effFeedKey ? { feedKey: effFeedKey } : {}),
            })) as { items?: Array<Record<string, unknown>> } | null
            if (isStale()) break
            const list = Array.isArray(res?.items) ? res.items : []
            if (!list.length) continue
            const normalized: SearchResultItem[] = list.map((raw) => ({
              id: String(raw.id || ''),
              title: String(raw.title || '未命名条目'),
              author: raw.author ? String(raw.author) : undefined,
              cover: raw.cover ? String(raw.cover) : undefined,
              kind: raw.kind ? String(raw.kind) : plugin.manifest.kind || 'gallery',
              tags: Array.isArray(raw.tags) ? raw.tags.map(String) : [],
              pages: Array.isArray(raw.pages) ? raw.pages.map(String) : undefined,
              sourceId: plugin.id,
              sourceName: plugin.manifest.name || plugin.id,
              metadataOnly: Boolean(plugin.manifest.metadataOnly),
            }))
            const filteredRes = await tagFilterApi.testFilter(
              normalized as unknown as Array<Record<string, unknown>>,
            )
            if (isStale()) break
            const kept = filteredRes.items as unknown as SearchResultItem[]
            if (filteredRes.filtered_count > 0) {
              setFilteredCount((c) => c + filteredRes.filtered_count)
            }
            if (kept.length > 0) {
              setResults((prev) => {
                const seen = new Set(prev.map((x) => `${x.sourceId}:${x.id}`))
                const fresh = kept.filter((x) => {
                  const k = `${x.sourceId}:${x.id}`
                  if (seen.has(k)) return false
                  seen.add(k)
                  return true
                })
                if (!fresh.length) return prev
                const merged = [...prev, ...fresh]
                return effSource === 'all' && !append
                  ? interleaveBySource(merged, scoreBySource)
                  : merged
              })
            }
          } catch {
            // Skip failed plugin in batch aggregate search
          }
        }
      })
      await Promise.all(workers)
    } catch (err) {
      if (!isStale()) toast.error(getApiErrorMessage(err))
    } finally {
      if (!isStale()) setSearching(false)
    }
  }

  const handleSearch = async () => {
    const trimmedQuery = queryText.trim()
    if (!trimmedQuery) {
      toast.info('请输入搜索关键词、标签、番号或链接，或点击「刷新榜单」/下方站点直接浏览')
      return
    }
    const looksLikeLinkOrCode =
      /^https?:\/\//i.test(trimmedQuery) ||
      /^(?:RJ|VJ|BJ)\d{5,10}$/i.test(trimmedQuery) ||
      /^FC2[-_\s]?(?:PPV[-_\s]?)?\d{5,8}$/i.test(trimmedQuery) ||
      /^(?:\d{2,3})?[A-Z]{2,6}-\d{2,5}[A-Z]?$/i.test(trimmedQuery)

    if (looksLikeLinkOrCode) {
      const resolveSeq = ++searchSeqRef.current
      setSearching(true)
      try {
        const resolved = await sourcePluginsApi.resolveLink(trimmedQuery)
        if (searchSeqRef.current !== resolveSeq) return
        if (resolved.matched && resolved.plugin_id && resolved.item_id) {
          setDetailTarget({
            sourceId: resolved.plugin_id,
            sourceName: resolved.plugin_name || resolved.plugin_id,
            itemId: resolved.item_id,
          })
          return
        }
        if (resolved.matched && resolved.match_type === 'code' && resolved.code) {
          const nextKind = resolved.preferred_kind || 'video'
          setKindFilter(nextKind)
          setSourceFilter('all')
          setActiveFeedKey('')
          setQueryText(resolved.code)
          toast.info(`识别到番号 ${resolved.code}，已自动匹配「${getPluginKindLabel(nextKind)}」源检索`)
          await runBatchQuery(resolved.code, 1, false, {
            overrideKind: nextKind,
            overrideSource: 'all',
            feedKey: '',
          })
          return
        }
      } catch {
        // fallback to normal search
      } finally {
        if (searchSeqRef.current === resolveSeq) setSearching(false)
      }
    }
    await runBatchQuery(trimmedQuery)
  }

  const handleRefreshFeed = async () => {
    await runBatchQuery('', 1, false, { feedKey: activeFeedKey })
  }

  const visibleResults = useMemo(() => {
    if (kindFilter === 'all') return results
    return results.filter((it) => (it.kind || 'gallery') === kindFilter)
  }, [kindFilter, results])

  const resolveComicChapterForItem = async (item: SearchResultItem): Promise<{
    pageItems: ComicPageItem[]
    hasResolveImage: boolean
    chapterId?: string
    chapters?: ComicChapterOption[]
    chapterIndex?: number
  }> => {
    try {
      const detail = (await sourcePluginsApi.invoke(item.sourceId, 'detail', {
        id: item.id,
      })) as {
        pages?: string[]
        hasChapter?: boolean
        hasResolveImage?: boolean
        singleChapterId?: string
        chapters?: Array<{ id?: string; chapterId?: string; title?: string; name?: string }>
      } | null

      const chapters: ComicChapterOption[] = Array.isArray(detail?.chapters)
        ? detail.chapters
            .map((ch, idx) => ({
              id: String(ch?.id ?? ch?.chapterId ?? ''),
              title: String(ch?.title || ch?.name || `第 ${idx + 1} 话`),
            }))
            .filter((ch) => Boolean(ch.id))
        : []
      const firstChapterId = chapters[0]?.id || detail?.singleChapterId

      if (detail?.hasChapter) {
        let startIdx = 0
        if (!incognito && chapters.length > 1) {
          try {
            const prog = await galleryApi.getProgress(`${item.sourceId}:${item.id}`)
            if (
              typeof prog.chapter_index === 'number' &&
              prog.chapter_index > 0 &&
              prog.chapter_index < chapters.length
            ) {
              startIdx = prog.chapter_index
            }
          } catch {
            // default first chapter
          }
        }
        const startChapterId = chapters[startIdx]?.id || firstChapterId
        const chRes = (await sourcePluginsApi.invoke(item.sourceId, 'chapter', {
          id: item.id,
          ...(startChapterId ? { chapterId: startChapterId } : {}),
        })) as {
          pages?: string[]
          pageItems?: ComicPageItem[]
          hasResolveImage?: boolean
        } | null

        const pageItems: ComicPageItem[] =
          Array.isArray(chRes?.pageItems) && chRes.pageItems.length > 0
            ? chRes.pageItems
            : Array.isArray(chRes?.pages) && chRes.pages.length > 0
              ? chRes.pages.map((url, index) => ({ index, url: String(url) }))
              : []

        if (pageItems.length > 0) {
          return {
            pageItems,
            hasResolveImage: Boolean(chRes?.hasResolveImage ?? detail?.hasResolveImage),
            chapterId: startChapterId,
            chapters: chapters.length > 0 ? chapters : undefined,
            chapterIndex: chapters.length > 0 ? startIdx : undefined,
          }
        }
      }

      const detailPages = Array.isArray(detail?.pages) ? detail.pages.map(String).filter(Boolean) : []
      if (detailPages.length > 0) {
        return {
          pageItems: detailPages.map((url, index) => ({ index, url })),
          hasResolveImage: Boolean(detail?.hasResolveImage),
        }
      }
    } catch {
      // fallback to item pages / cover
    }

    const fallback = item.pages && item.pages.length > 0 ? item.pages : item.cover ? [item.cover] : []
    return {
      pageItems: fallback.map((url, index) => ({ index, url })),
      hasResolveImage: false,
    }
  }

  const openComicReader = async (payload: {
    itemKey: string
    title: string
    sourceId?: string
    itemId?: string
    chapterId?: string
    chapters?: ComicChapterOption[]
    chapterIndex?: number
    pageItems: ComicPageItem[]
    hasResolveImage?: boolean
  }) => {
    let initialPage = 0
    let initialMode: 'single' | 'double' | 'webtoon' | undefined
    if (!incognito && payload.itemKey) {
      try {
        const prog = await galleryApi.getProgress(payload.itemKey)
        if (prog.page > 0 && prog.page < payload.pageItems.length) {
          initialPage = prog.page
        }
        if (prog.mode === 'single' || prog.mode === 'double' || prog.mode === 'webtoon') {
          initialMode = prog.mode
        }
      } catch {
        // default to page 0
      }
    }
    setComicReader({
      itemKey: payload.itemKey,
      title: payload.title,
      sourceId: payload.sourceId,
      itemId: payload.itemId,
      chapterId: payload.chapterId,
      chapters: payload.chapters,
      chapterIndex: payload.chapterIndex,
      pageItems: payload.pageItems,
      hasResolveImage: payload.hasResolveImage,
      initialPage,
      initialMode,
    })
  }

  const switchComicChapter = async (nextIdx: number) => {
    if (!comicReader?.sourceId || !comicReader?.itemId || !comicReader.chapters) return
    const ch = comicReader.chapters[nextIdx]
    if (!ch) return
    setComicReader((prev) => (prev ? { ...prev, loading: true } : prev))
    try {
      const res = (await sourcePluginsApi.invoke(comicReader.sourceId, 'chapter', {
        id: comicReader.itemId,
        chapterId: ch.id,
      })) as {
        pages?: string[]
        pageItems?: ComicPageItem[]
        hasResolveImage?: boolean
      } | null
      const resolvedItems: ComicPageItem[] =
        Array.isArray(res?.pageItems) && res.pageItems.length > 0
          ? res.pageItems
          : Array.isArray(res?.pages) && res.pages.length > 0
            ? res.pages.map((url, index) => ({ index, url: String(url) }))
            : []
      if (!resolvedItems.length) {
        toast.info('该章节暂未解析到图片页')
        setComicReader((prev) => (prev ? { ...prev, loading: false } : prev))
        return
      }
      setComicReader((prev) =>
        prev
          ? {
              ...prev,
              itemKey: `${prev.sourceId}:${prev.itemId}:${ch.id}`,
              chapterId: ch.id,
              chapterIndex: nextIdx,
              pageItems: resolvedItems,
              hasResolveImage: Boolean(res?.hasResolveImage ?? prev.hasResolveImage),
              initialPage: 0,
              loading: false,
            }
          : prev,
      )
    } catch (err) {
      toast.error(getApiErrorMessage(err))
      setComicReader((prev) => (prev ? { ...prev, loading: false } : prev))
    }
  }

  const openReader = async (
    itemKey: string,
    title: string,
    pages: string[],
    sourceId = '',
  ) => {
    await openComicReader({
      itemKey,
      title,
      sourceId: sourceId || undefined,
      pageItems: pages.map((url, index) => ({ index, url })),
      hasResolveImage: false,
    })
  }

  const openDetailForTarget = (target: DetailTarget) => {
    if (!incognito) {
      void galleryApi
        .recordHistory({
          source_id: target.sourceId,
          source_name: target.sourceName,
          item_id: target.itemId,
          title: target.title || target.itemId,
          author: target.author || '',
          cover: target.cover || '',
          kind: target.kind || 'gallery',
          tags: target.tags || [],
          pages: target.pages || [],
        })
        .then(() => queryClient.invalidateQueries({ queryKey: ['privateHistory'] }))
        .catch(() => {})
    }
    setDetailTarget(target)
  }

  const handleOpenItem = async (item: SearchResultItem) => {
    try {
      const resolved = await resolveComicChapterForItem(item)
      if (resolved.pageItems.length > 0) {
        const key = resolved.chapterId
          ? `${item.sourceId}:${item.id}:${resolved.chapterId}`
          : `${item.sourceId}:${item.id}`
        await openComicReader({
          itemKey: key,
          title: item.title,
          sourceId: item.sourceId,
          itemId: item.id,
          chapterId: resolved.chapterId,
          chapters: resolved.chapters,
          chapterIndex: resolved.chapterIndex,
          pageItems: resolved.pageItems,
          hasResolveImage: resolved.hasResolveImage,
        })
      } else {
        toast.info('该条目暂无可预览的图片页')
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleDownloadOffline = async (item: SearchResultItem) => {
    const key = `${item.sourceId}:${item.id}`
    setDownloadingKey(key)
    try {
      const normalizedKind = normalizePluginKind(item.kind)
      const taskKind: 'gallery' | 'novel' | 'video' | 'audio' =
        normalizedKind === 'novel'
          ? 'novel'
          : normalizedKind === 'video'
            ? 'video'
            : normalizedKind === 'audio' || normalizedKind === 'voice' || normalizedKind === 'asmr'
              ? 'audio'
              : 'gallery'
      await galleryApi.enqueueTask({
        kind: taskKind,
        item_key: key,
        source_id: item.sourceId,
        source_name: item.sourceName,
        item_id: item.id,
        title: item.title,
        max_pages: 80,
      })
      void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
      toast.success(`已加入离线缓存队列：${item.title}`, {
        action: {
          label: '查看进度',
          onClick: () => setActiveTab('tasks'),
        },
      })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setDownloadingKey(null)
    }
  }

  const handleReadOfflineNovel = async (item: OfflineGalleryItem) => {
    if (!item.media_url) {
      toast.error('未找到本地小说文件地址')
      return
    }
    const progressKey = `offline:${item.id}`
    setNovelReader({ progressKey, title: item.title, content: '', mediaUrl: item.media_url, loading: true })
    try {
      const resp = await fetch(item.media_url)
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
      const text = await resp.text()
      setNovelReader({ progressKey, title: item.title, content: text, mediaUrl: item.media_url, loading: false })
    } catch (err) {
      setNovelReader(null)
      toast.error(`读取本地小说失败：${getApiErrorMessage(err)}`)
    }
  }

  const loadOnlineNovelChapter = async (payload: {
    sourceId: string
    itemId: string
    title: string
    chapters: NovelChapterOption[]
    singleChapterId?: string
    chapterIndex: number
  }) => {
    const { sourceId, itemId, title, chapters, singleChapterId, chapterIndex } = payload
    const activeChapter = chapters[chapterIndex]
    const chapterId = activeChapter?.id || singleChapterId || itemId
    const progressKey = `online:${sourceId}:${itemId}`
    setNovelReader({
      progressKey,
      title,
      chapterTitle: activeChapter?.title,
      content: '',
      sourceId,
      itemId,
      chapters,
      chapterIndex,
      singleChapterId,
      loading: true,
    })
    try {
      const res = (await sourcePluginsApi.invoke(sourceId, 'textChapter', {
        id: itemId,
        chapterId,
      })) as { title?: string; paragraphs?: string[]; text?: string } | null
      const text =
        (res?.text && String(res.text).trim()) ||
        (Array.isArray(res?.paragraphs)
          ? res.paragraphs.map((p) => String(p || '').trim()).filter(Boolean).join('\n\n')
          : '')
      if (!text) {
        toast.info('未能获取到该章节的正文内容')
      }
      setNovelReader({
        progressKey,
        title,
        chapterTitle: activeChapter?.title || (res?.title ? String(res.title) : undefined),
        content: text || '暂无正文内容',
        sourceId,
        itemId,
        chapters,
        chapterIndex,
        singleChapterId,
        loading: false,
      })
    } catch (err) {
      setNovelReader((prev) =>
        prev ? { ...prev, content: `加载失败：${getApiErrorMessage(err)}`, loading: false } : null,
      )
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleToggleFavorite = async (item: SearchResultItem) => {
    const key = `${item.sourceId}:${item.id}`
    try {
      if (favoriteKeys.has(key)) {
        await galleryApi.removeFavorite(item.sourceId, item.id)
        toast.success('已移出私密收藏')
      } else {
        await galleryApi.addFavorite({
          source_id: item.sourceId,
          source_name: item.sourceName,
          item_id: item.id,
          title: item.title,
          author: item.author || '',
          cover: item.cover || '',
          kind: item.kind || 'gallery',
          tags: item.tags || [],
          pages: item.pages || [],
        })
        toast.success('已加入私密收藏')
      }
      void queryClient.invalidateQueries({ queryKey: ['privateFavorites'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleExportOffline = async (item: OfflineGalleryItem, format: 'cbz' | 'pdf') => {
    setExportingKey(`${item.id}:${format}`)
    try {
      const blob = await galleryApi.exportArchive({
        title: item.title,
        image_paths: item.image_paths,
        format,
      })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${item.title}.${format}`
      a.click()
      URL.revokeObjectURL(url)
      toast.success(`已导出 ${format.toUpperCase()}`)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setExportingKey(null)
    }
  }

  const handleDeleteOffline = async (item: OfflineGalleryItem) => {
    setDeletingOfflineId(item.id)
    try {
      await galleryApi.deleteOffline(item.id)
      toast.success(`已删除离线内容：${item.title}`)
      void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setDeletingOfflineId(null)
    }
  }

  const handleImportCbz = async (file: File) => {
    setImportingCbz(true)
    try {
      const title = file.name.replace(/\.cbz$/i, '').replace(/\.zip$/i, '') || '导入图集'
      await galleryApi.importCbz(title, file)
      toast.success(`已导入 CBZ：${title}`)
      void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setImportingCbz(false)
    }
  }

  const handleReverseSearch = async () => {
    const pid = reversePluginId || reversePlugins[0]?.id || ''
    if (!pid) {
      toast.error('请先导入支持以图反搜的插件（如 trace_moe / anime_trace / iqdb）')
      return
    }
    if (!reverseFile) {
      toast.error('请先选择要反搜的图片')
      return
    }
    setReverseSearching(true)
    setReverseResults([])
    try {
      const base64 = await fileToBase64(reverseFile)
      const res = (await sourcePluginsApi.invoke(pid, 'reverseSearch', {
        base64,
        mimeType: reverseFile.type || 'image/jpeg',
        fileName: reverseFile.name,
      })) as { items?: Array<Record<string, unknown>> } | null
      const items = Array.isArray(res?.items) ? res.items : []
      setReverseResults(items)
      if (!items.length) toast.info('未匹配到相关作品线索')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setReverseSearching(false)
    }
  }

  const handleInstallPlugin = async () => {
    const pid = pluginIdInput.trim()
    const code = pluginCodeInput.trim()
    if (!pid || !code) {
      toast.error('请填写插件 ID 和 JS 代码')
      return
    }
    setInstalling(true)
    try {
      await sourcePluginsApi.install(pid, code)
      toast.success(`插件 ${pid} 已安装`)
      setInstallOpen(false)
      setPluginIdInput('')
      setPluginCodeInput('')
      setPluginFileName('')
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setInstalling(false)
    }
  }

  const handleDeletePlugin = async (plugin: SourcePluginInfo) => {
    try {
      await sourcePluginsApi.remove(plugin.id)
      toast.success(`已卸载插件 ${plugin.id}`)
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleTestPlugin = async (plugin: SourcePluginInfo) => {
    setTestingPluginId(plugin.id)
    try {
      const health = await sourcePluginsApi.checkOneHealth(plugin.id)
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
      if (health.status === 'ok') {
        toast.success(`插件 ${plugin.manifest.name || plugin.id} 连通正常 (${health.latency_ms}ms)`)
      } else {
        toast.error(`插件 ${plugin.manifest.name || plugin.id} 不通：${health.error || '请求失败'}`)
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setTestingPluginId(null)
    }
  }

  const handleCheckAllHealth = async () => {
    setCheckingAllHealth(true)
    lastHealthCompletedRef.current = -1
    try {
      const res = await sourcePluginsApi.checkAllHealth(true, true)
      wasHealthCheckingRef.current = true
      if (res.busy) {
        toast.info('后台正在巡检中，已接入实时进度')
      } else {
        toast.info('已开始后台批量检测，进度将实时更新')
      }
      void queryClient.invalidateQueries({ queryKey: ['sourceHealthStatus'] })
    } catch (err) {
      setCheckingAllHealth(false)
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleImportManifest = async () => {
    const url = manifestUrl.trim()
    if (!url) {
      toast.error('请输入清单 URL')
      return
    }
    setImportingManifest(true)
    try {
      const res = await sourcePluginsApi.importManifest(url)
      toast.success(`清单导入完成：成功 ${res.imported_count} / 共 ${res.total} 个插件`)
      setManifestOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setImportingManifest(false)
    }
  }

  const openPluginConfig = async (plugin: SourcePluginInfo) => {
    setPluginCfgTarget(plugin)
    setPluginCookie('')
    setPluginProxy('')
    try {
      const cfg = await sourcePluginsApi.getPluginConfig(plugin.id)
      setPluginCookie(cfg.cookie || '')
      setPluginProxy(cfg.proxy_url || '')
    } catch {
      // keep empty
    }
  }

  const handleCheckUpdates = async () => {
    setCheckingUpdates(true)
    try {
      const res = await galleryApi.checkFavoriteUpdates()
      toast.success(`已检查 ${res.checked} 项收藏，发现 ${res.updated_count} 项更新`)
      void queryClient.invalidateQueries({ queryKey: ['privateFavorites'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setCheckingUpdates(false)
    }
  }

  const handleSaveGlobalProxy = async () => {
    setSavingGlobalProxy(true)
    try {
      await sourcePluginsApi.saveGlobalConfig({
        default_proxy_url: globalProxyInput,
        health_interval_sec: Number(healthIntervalSec),
      })
      toast.success('全局代理与巡检配置已保存')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setSavingGlobalProxy(false)
    }
  }

  const handleDetectSystemProxy = async () => {
    setDetectingProxy(true)
    try {
      const res = await sourcePluginsApi.detectSystemProxy()
      setDetectedSystemProxy(res.proxy_url || '')
      if (res.proxy_url) {
        setGlobalProxyInput(res.proxy_url)
        toast.success(`已读取系统代理：${res.proxy_url}`)
      } else {
        toast.info('未检测到系统代理，请确认代理软件已开启系统代理或手动填写')
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setDetectingProxy(false)
    }
  }

  const handleTestProxy = async () => {
    setTestingProxy(true)
    try {
      const res = await sourcePluginsApi.testProxy(globalProxyInput)
      if (res.ok) {
        toast.success(`代理连通正常 (${res.latency_ms}ms, HTTP ${res.status})`)
      } else {
        toast.error(`代理不通：${res.error || `HTTP ${res.status}`}`)
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setTestingProxy(false)
    }
  }

  const handleHealthIntervalChange = async (val: string) => {
    setHealthIntervalSec(val)
    try {
      await sourcePluginsApi.saveGlobalConfig({ health_interval_sec: Number(val) })
      toast.success(val === '0' ? '已关闭后台自动巡检' : `巡检周期已更新为每 ${Number(val) / 60} 分钟`)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleTogglePluginEnabled = async (plugin: SourcePluginInfo, enabled: boolean) => {
    try {
      await sourcePluginsApi.savePluginConfig(plugin.id, { enabled })
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleTogglePluginPinned = async (plugin: SourcePluginInfo, pinned: boolean) => {
    try {
      await sourcePluginsApi.savePluginConfig(plugin.id, { pinned })
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
      toast.success(
        pinned
          ? `已置顶「${plugin.manifest.name || plugin.id}」，搜索将优先排在最前`
          : `已取消置顶「${plugin.manifest.name || plugin.id}」`,
      )
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleBrowserLoginPlugin = async () => {
    if (!pluginCfgTarget) return
    setBrowserLoggingIn(true)
    toast.info('已弹出登录浏览器，请登录站点后直接关闭浏览器窗口即可自动提取 Cookie')
    try {
      const res = await sourcePluginsApi.browserLogin(pluginCfgTarget.id)
      if (res.ok && res.cookie) {
        setPluginCookie(res.cookie)
        toast.success(`已自动捕获并保存 ${res.cookie_count} 条 Cookie`)
      } else {
        toast.info('未捕获到该站点的 Cookie，请确认已完成登录后再关闭浏览器')
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setBrowserLoggingIn(false)
    }
  }

  const handleSavePluginConfig = async () => {
    if (!pluginCfgTarget) return
    setSavingPluginCfg(true)
    try {
      await sourcePluginsApi.savePluginConfig(pluginCfgTarget.id, {
        cookie: pluginCookie,
        proxy_url: pluginProxy,
      })
      toast.success(`已保存 ${pluginCfgTarget.manifest.name || pluginCfgTarget.id} 的网络配置`)
      setPluginCfgTarget(null)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setSavingPluginCfg(false)
    }
  }

  return (
    <div className="relative flex h-full min-h-0 w-full flex-col">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2 px-3 pt-3 sm:mb-4 sm:gap-3 sm:px-5 sm:pt-6 lg:px-7 lg:pt-7">
        <div>
          <h1 className="text-[16px] font-semibold tracking-tight text-ink sm:text-[17px]">私密内容</h1>
          <p className="mt-1 hidden text-[12px] text-ink-muted sm:block">
            外部 JS 沙箱源聚合检索、多模式图集阅读、离线 CBZ/PDF 归档与隐私隔离工作台。
          </p>
        </div>
        <div className="flex w-full flex-nowrap items-center gap-1.5 overflow-x-auto pb-0.5 sm:w-auto sm:flex-wrap sm:gap-2 sm:overflow-visible sm:pb-0">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              const next = !incognito
              setIncognito(next)
              toast.info(next ? '已开启无痕模式（不保存阅读进度）' : '已关闭无痕模式')
            }}
            className={cn('shrink-0', incognito && 'border-warn/40 bg-warn-soft text-warn')}
          >
            <EyeClosed className="mr-1.5 h-3.5 w-3.5" />
            {incognito ? '无痕：开' : '无痕：关'}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={toggleBlur}
            className={cn('shrink-0', blurCovers && 'border-warn/40 bg-warn-soft text-warn')}
          >
            {blurCovers ? (
              <EyeOff className="mr-1.5 h-3.5 w-3.5" />
            ) : (
              <Eye className="mr-1.5 h-3.5 w-3.5" />
            )}
            {blurCovers ? '封面模糊：开' : '封面模糊：关'}
          </Button>
          <Button variant="outline" size="sm" onClick={handleLockClick} className="shrink-0">
            <Lock className="mr-1.5 h-3.5 w-3.5" />
            {storedPin ? '一键锁屏' : '设置 PIN 锁'}
          </Button>
          {storedPin && (
            <Button variant="outline" size="sm" onClick={() => setPinSetupOpen(true)} className="shrink-0">
              修改 PIN
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => setTagFilterOpen(true)} className="shrink-0">
            <ShieldBan className="mr-1.5 h-3.5 w-3.5" />
            标签屏蔽
          </Button>
          <Button variant="outline" size="sm" onClick={() => setBackupOpen(true)} className="shrink-0">
            <ShieldCheck className="mr-1.5 h-3.5 w-3.5" />
            加密备份
          </Button>
          <Button variant="outline" size="sm" onClick={() => setMobileAccessOpen(true)} className="shrink-0">
            <Smartphone className="mr-1.5 h-3.5 w-3.5" />
            手机看
          </Button>
        </div>
      </div>

      {hasPrivateDataError && (
        <div className="mx-3 mb-3 flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-bad-soft px-3 py-2 text-[12px] text-bad sm:mx-5 lg:mx-7">
          <span>
            {privateAccessDenied
              ? '私密模块接口返回 401：当前设备缺少私密访问令牌。本地免登录只跳过账号登录，不会绕过私密访问门禁；请在电脑端打开「私密内容 → 手机看」，用手机重新扫码或打开带令牌的链接。'
              : '私密模块数据加载失败（后端可能正在重启），已开启自动重连，也可以手动重试。'}
          </span>
          <Button variant="outline" size="sm" onClick={retryPrivateData} className="h-7 px-2 text-[11.5px]">
            <RefreshCw className="mr-1 h-3 w-3" />
            重新加载
          </Button>
        </div>
      )}

      <div className="mb-3 flex flex-nowrap items-center gap-1.5 overflow-x-auto px-3 pb-1 sm:mb-4 sm:flex-wrap sm:gap-2 sm:overflow-visible sm:px-5 sm:pb-0 lg:px-7">
        <button
          type="button"
          onClick={() => setActiveTab('discover')}
          className={cn(
            'h-8 shrink-0 whitespace-nowrap rounded-md px-3 text-[12.5px] font-medium transition-colors',
            activeTab === 'discover'
              ? 'bg-ink text-app-surface'
              : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
          )}
        >
          聚合检索与榜单
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('offline')}
          className={cn(
            'h-8 shrink-0 whitespace-nowrap rounded-md px-3 text-[12.5px] font-medium transition-colors',
            activeTab === 'offline'
              ? 'bg-ink text-app-surface'
              : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
          )}
        >
          本地书库与阅读 ({offlineTabCount})
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('tasks')}
          className={cn(
            'flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-3 text-[12.5px] font-medium transition-colors',
            activeTab === 'tasks'
              ? 'bg-ink text-app-surface'
              : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
          )}
        >
          {activeTasksTabCount > 0 && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          <span>缓存任务 ({tasksTabCount})</span>
          {activeTasksTabCount > 0 && (
            <span
              className={cn(
                'rounded px-1.5 py-0.5 text-[10px] font-semibold',
                activeTab === 'tasks'
                  ? 'bg-app-surface/20 text-app-surface'
                  : 'bg-warn-soft text-warn',
              )}
            >
              {activeTasksTabCount} 进行中
            </span>
          )}
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('favorites')}
          className={cn(
            'flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-3 text-[12.5px] font-medium transition-colors',
            activeTab === 'favorites'
              ? 'bg-ink text-app-surface'
              : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
          )}
        >
          <span>私密收藏 ({favoritesTabCount})</span>
          {totalUnreadUpdates > 0 && (
            <span className="rounded bg-warn-soft px-1.5 py-0.5 text-[10px] font-semibold text-warn">
              +{totalUnreadUpdates}
            </span>
          )}
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('history')}
          className={cn(
            'h-8 shrink-0 whitespace-nowrap rounded-md px-3 text-[12.5px] font-medium transition-colors',
            activeTab === 'history'
              ? 'bg-ink text-app-surface'
              : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
          )}
        >
          浏览历史 ({historyTabCount})
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('plugins')}
          className={cn(
            'h-8 shrink-0 whitespace-nowrap rounded-md px-3 text-[12.5px] font-medium transition-colors',
            activeTab === 'plugins'
              ? 'bg-ink text-app-surface'
              : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
          )}
        >
          外部 JS 插件源 ({pluginsTabCount})
        </button>
      </div>

      {!locked && (
        <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-6 sm:px-5 lg:px-7 lg:pb-7">
          {activeTab === 'discover' ? (
            <PrivateDiscoverTab
              queryText={queryText}
              onQueryTextChange={setQueryText}
              kindFilter={kindFilter}
              onKindFilterChange={(nextKind) => {
                setKindFilter(nextKind)
                if (sourceFilter !== 'all' && nextKind !== 'all') {
                  const currentPlugin = validPlugins.find((p) => p.id === sourceFilter)
                  if (!currentPlugin || normalizePluginKind(currentPlugin.manifest.kind) !== nextKind) {
                    setSourceFilter('all')
                    setActiveFeedKey('')
                  }
                }
              }}
              sourceFilter={sourceFilter}
              onSourceFilterChange={(nextSource) => {
                setSourceFilter(nextSource)
                setActiveFeedKey('')
              }}
              activeFeedKey={activeFeedKey}
              onQuickBrowseSite={(nextSource) => {
                setSourceFilter(nextSource)
                const plugin = validPlugins.find((p) => p.id === nextSource)
                const nextFeed = plugin?.manifest.defaultFeed || plugin?.manifest.feeds?.[0]?.key || ''
                setActiveFeedKey(nextFeed)
                void runBatchQuery('', 1, false, { overrideSource: nextSource, feedKey: nextFeed })
              }}
              onSelectFeedKey={(nextFeedKey) => {
                setActiveFeedKey(nextFeedKey)
                void runBatchQuery('', 1, false, { feedKey: nextFeedKey })
              }}
              validPlugins={validPlugins}
              pluginsLoadFailed={pluginsError}
              searching={searching}
              filteredCount={filteredCount}
              visibleResults={visibleResults}
              lastQuery={lastQuery}
              currentPage={currentPage}
              blurCovers={blurCovers}
              favoriteKeys={favoriteKeys}
              downloadingKey={downloadingKey}
              onOpenReverseSearch={() => setReverseOpen(true)}
              onRefreshFeed={() => void handleRefreshFeed()}
              onSearch={() => void handleSearch()}
              onLoadNextPage={() => {
                if (lastQuery !== null) {
                  void runBatchQuery(lastQuery, currentPage + 1, true, { feedKey: activeFeedKey })
                }
              }}
              onOpenDetail={openDetailForTarget}
              onDownloadOffline={(item) => void handleDownloadOffline(item)}
              onToggleFavorite={(item) => void handleToggleFavorite(item)}
            />
          ) : activeTab === 'offline' ? (
            <PrivateOfflineTab
              offlineItems={offlineItems}
              sourceNameMap={sourceNameMap}
              importingCbz={importingCbz}
              exportingKey={exportingKey}
              deletingOfflineId={deletingOfflineId}
              translateJobs={translateJobs}
              onImportCbz={(file) => void handleImportCbz(file)}
              onPlayLocalMedia={(item) =>
                setMediaPlayer({
                  title: item.title,
                  mode: item.media_kind === 'audio' ? 'audio' : 'video',
                  streams: [{ label: '本地缓存', url: item.media_url || '' }],
                  episodes: [],
                  localMediaPath: item.media_path,
                })
              }
              onGenerateSubtitle={(mediaPath) => {
                void galleryApi
                  .generateSubtitleForPath(mediaPath)
                  .then(() => toast.success('已提交本地 Whisper 中文字幕任务'))
                  .catch((err) => toast.error(getApiErrorMessage(err)))
              }}
              onReadOfflineNovel={(item) => void handleReadOfflineNovel(item)}
              onReadOfflineGallery={(item) =>
                void openReader(`offline:${item.id}`, item.title, item.preview_urls)
              }
              onTranslateOfflineBook={(item) => void handleTranslateOfflineBook(item)}
              onExportOffline={(item, fmt) => void handleExportOffline(item, fmt)}
              onDeleteOffline={(item) => void handleDeleteOffline(item)}
            />
          ) : activeTab === 'tasks' ? (
            <PrivateTasksTab
              tasks={offlineTasks}
              runningCount={offlineTasksData?.running_count ?? 0}
              queuedCount={offlineTasksData?.queued_count ?? 0}
              completedCount={offlineTasksData?.completed_count ?? 0}
              failedCount={offlineTasksData?.failed_count ?? 0}
              onRetryTask={(taskId) =>
                galleryApi
                  .retryTask(taskId)
                  .then(() => {
                    toast.success('已重新加入离线缓存队列')
                    void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
                  })
                  .catch((err) => {
                    toast.error(getApiErrorMessage(err))
                  })
              }
              onCancelTask={(taskId) => {
                void galleryApi
                  .cancelTask(taskId)
                  .then(() => {
                    toast.info('已取消缓存任务')
                    void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
                  })
                  .catch((err) => toast.error(getApiErrorMessage(err)))
              }}
              onDeleteTask={(taskId) => {
                void galleryApi
                  .deleteTask(taskId)
                  .then(() => queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] }))
                  .catch((err) => toast.error(getApiErrorMessage(err)))
              }}
              onClearFinished={() => {
                void galleryApi
                  .clearFinishedTasks()
                  .then((removed) => {
                    toast.success(`已清理 ${removed} 条已结束任务`)
                    void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
                  })
                  .catch((err) => toast.error(getApiErrorMessage(err)))
              }}
              onGoToOfflineLibrary={() => setActiveTab('offline')}
            />
          ) : activeTab === 'favorites' ? (
            <PrivateFavoritesTab
              totalCount={privateFavorites.length}
              filteredFavorites={filteredFavorites}
              favoriteGroups={favoriteGroups}
              favoriteGroupFilter={favoriteGroupFilter}
              onFavoriteGroupFilterChange={setFavoriteGroupFilter}
              checkingUpdates={checkingUpdates}
              blurCovers={blurCovers}
              onCheckUpdates={() => void handleCheckUpdates()}
              onUpdateGroup={(fav, grp) => {
                void galleryApi
                  .updateFavoriteGroup(fav.source_id, fav.item_id, grp)
                  .then(() => {
                    toast.success(`已移动至「${grp}」`)
                    void queryClient.invalidateQueries({ queryKey: ['privateFavorites'] })
                  })
                  .catch((err) => toast.error(getApiErrorMessage(err)))
              }}
              onReadFavorite={(fav) => {
                if ((fav.unread_updates ?? 0) > 0) {
                  void galleryApi
                    .markFavoriteRead(fav.source_id, fav.item_id)
                    .then(() => queryClient.invalidateQueries({ queryKey: ['privateFavorites'] }))
                }
                void handleOpenItem({
                  id: fav.item_id,
                  title: fav.title,
                  author: fav.author,
                  cover: fav.cover,
                  kind: fav.kind,
                  tags: fav.tags,
                  pages: fav.pages,
                  sourceId: fav.source_id,
                  sourceName: fav.source_name,
                })
              }}
              onRemoveFavorite={(fav) =>
                void galleryApi.removeFavorite(fav.source_id, fav.item_id).then(() => {
                  toast.success('已移出私密收藏')
                  void queryClient.invalidateQueries({ queryKey: ['privateFavorites'] })
                })
              }
            />
          ) : activeTab === 'history' ? (
            <PrivateHistoryTab
              historyItems={historyItems}
              blurCovers={blurCovers}
              onClearHistory={() => {
                void galleryApi.clearHistory().then(() => {
                  toast.success('已清空浏览历史')
                  void queryClient.invalidateQueries({ queryKey: ['privateHistory'] })
                })
              }}
              onOpenDetail={openDetailForTarget}
            />
          ) : (
            <PrivatePluginsTab
              plugins={plugins}
              filteredPlugins={filteredPlugins}
              pluginsLoading={pluginsLoading}
              pluginQuery={pluginQuery}
              onPluginQueryChange={setPluginQuery}
              pluginKindFilter={pluginKindFilter}
              onPluginKindFilterChange={setPluginKindFilter}
              pluginKindCounts={pluginKindCounts}
              pluginStatusFilter={pluginStatusFilter}
              onPluginStatusFilterChange={setPluginStatusFilter}
              pluginStatusCounts={pluginStatusCounts}
              globalProxyInput={globalProxyInput}
              onGlobalProxyInputChange={setGlobalProxyInput}
              detectedSystemProxy={detectedSystemProxy}
              detectingProxy={detectingProxy}
              savingGlobalProxy={savingGlobalProxy}
              testingProxy={testingProxy}
              healthIntervalSec={healthIntervalSec}
              checkingAllHealth={checkingAllHealth}
              healthStatus={healthStatus}
              testingPluginId={testingPluginId}
              onCheckAllHealth={() => void handleCheckAllHealth()}
              onOpenManifestImport={() => setManifestOpen(true)}
              onOpenInstallPlugin={() => setInstallOpen(true)}
              onDetectSystemProxy={() => void handleDetectSystemProxy()}
              onSaveGlobalProxy={() => void handleSaveGlobalProxy()}
              onTestProxy={() => void handleTestProxy()}
              onHealthIntervalChange={(v) => void handleHealthIntervalChange(v)}
              onTogglePluginEnabled={(plugin, enabled) => void handleTogglePluginEnabled(plugin, enabled)}
              onTogglePluginPinned={(plugin, pinned) => void handleTogglePluginPinned(plugin, pinned)}
              onOpenPluginConfig={(plugin) => void openPluginConfig(plugin)}
              onTestPlugin={(plugin) => void handleTestPlugin(plugin)}
              onDeletePlugin={(plugin) => void handleDeletePlugin(plugin)}
            />
          )}
        </div>
      )}

      {/* PIN 锁屏遮罩 */}
      {locked && (
        <div className="absolute inset-0 z-20 flex items-center justify-center bg-app-bg/95 backdrop-blur-md">
          <div className="w-[340px] rounded-xl border border-line bg-app-surface p-6 text-center shadow-lg">
            <Lock className="mx-auto mb-3 h-7 w-7 text-ink-muted" />
            <div className="text-[15px] font-semibold text-ink">私密内容已锁定</div>
            <p className="mt-1 text-[12px] text-ink-muted">请输入隐私 PIN 码解锁查看</p>
            <Input
              type="password"
              value={pinInput}
              onChange={(e) => setPinInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') handleUnlock()
              }}
              placeholder="输入 PIN 码"
              className="mt-4 h-9 bg-app-surface-2 text-center text-[13px]"
            />
            <Button
              size="sm"
              onClick={handleUnlock}
              className="mt-3 w-full bg-ink text-app-surface hover:bg-ink/90"
            >
              <Unlock className="mr-1.5 h-3.5 w-3.5" />
              解锁进入
            </Button>
          </div>
        </div>
      )}

      {/* 设置 PIN 弹窗 */}
      <Dialog open={pinSetupOpen} onOpenChange={setPinSetupOpen}>
        <DialogContent className="max-w-sm border-line bg-app-surface text-ink">
          <DialogHeader>
            <DialogTitle className="text-[15px]">设置隐私 PIN 码</DialogTitle>
            <DialogDescription className="text-[12px] text-ink-muted">
              设置后进入「私密内容」或点击「一键锁屏」时需验证该 PIN 码；留空保存可关闭 PIN 锁。
            </DialogDescription>
          </DialogHeader>
          <Input
            type="password"
            value={newPin}
            onChange={(e) => setNewPin(e.target.value)}
            placeholder="输入新 PIN 码（留空则关闭）"
            className="h-8 bg-app-surface-2 text-[12.5px]"
          />
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setPinSetupOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleSavePin} className="bg-ink text-app-surface">
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 以图反搜弹窗 */}
      <Dialog open={reverseOpen} onOpenChange={setReverseOpen}>
        <DialogContent className="max-w-lg border-line bg-app-surface text-ink">
          <DialogHeader>
            <DialogTitle className="text-[15px]">以图反搜（外部反搜源）</DialogTitle>
            <DialogDescription className="text-[12px] text-ink-muted">
              上传图片并通过已导入的反搜插件（如 trace_moe、anime_trace、iqdb）检索作品线索。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-[12px]">
            <Select
              value={reversePluginId || reversePlugins[0]?.id || 'none'}
              onValueChange={setReversePluginId}
            >
              <SelectTrigger className="h-8 w-full text-[12px]">
                <SelectValue placeholder="选择反搜源" />
              </SelectTrigger>
              <SelectContent>
                {reversePlugins.length === 0 ? (
                  <SelectItem value="none" className="text-[12px]">
                    暂无可用反搜插件
                  </SelectItem>
                ) : (
                  reversePlugins.map((p) => (
                    <SelectItem key={p.id} value={p.id} className="text-[12px]">
                      {p.manifest.name || p.id}
                    </SelectItem>
                  ))
                )}
              </SelectContent>
            </Select>
            <input
              ref={reverseFileRef}
              type="file"
              accept="image/*"
              className="hidden"
              onChange={(e) => setReverseFile(e.target.files?.[0] ?? null)}
            />
            <div className="flex items-center gap-2 rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 shrink-0 bg-app-surface text-[12px]"
                onClick={() => reverseFileRef.current?.click()}
              >
                <Upload className="mr-1.5 h-3.5 w-3.5" />
                选择图片
              </Button>
              <span className="min-w-0 flex-1 truncate text-[12px] text-ink-muted">
                {reverseFile ? reverseFile.name : '支持 PNG / JPG / WebP'}
              </span>
            </div>
            {reverseResults.length > 0 && (
              <div className="max-h-56 space-y-2 overflow-y-auto rounded-md border border-line bg-app-surface-2 p-2.5">
                {reverseResults.map((row, idx) => (
                  <div
                    key={idx}
                    className="rounded border border-line bg-app-surface px-2.5 py-2 text-[11.5px]"
                  >
                    <div className="font-medium text-ink">
                      {String(row.title || row.name || row.filename || `匹配结果 #${idx + 1}`)}
                    </div>
                    {Boolean(row.similarity || row.subtitle || row.url) && (
                      <div className="mt-0.5 truncate text-ink-muted">
                        {[row.similarity, row.subtitle, row.url].filter(Boolean).map(String).join(' · ')}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setReverseOpen(false)}>
              关闭
            </Button>
            <Button
              size="sm"
              disabled={reverseSearching || !reverseFile}
              onClick={handleReverseSearch}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {reverseSearching && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              开始反搜
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 导入 JS 插件弹窗 */}
      <Dialog open={installOpen} onOpenChange={setInstallOpen}>
        <DialogContent className="max-w-lg border-line bg-app-surface text-ink">
          <DialogHeader>
            <DialogTitle className="text-[15px]">导入外部 JS 插件</DialogTitle>
            <DialogDescription className="text-[12px] text-ink-muted">
              插件需通过 `module.exports` 导出 `manifest` 与 `search` / `detail` 方法。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-[12px]">
            <Input
              value={pluginIdInput}
              onChange={(e) => setPluginIdInput(e.target.value)}
              placeholder="插件 ID（仅字母/数字/下划线/短横线，如 demo_gallery）"
              className="h-8 bg-app-surface-2 text-[12.5px]"
            />
            <input
              ref={pluginFileRef}
              type="file"
              accept=".js"
              className="hidden"
              onChange={async (e) => {
                const file = e.target.files?.[0]
                if (!file) return
                setPluginFileName(file.name)
                if (!pluginIdInput.trim()) {
                  setPluginIdInput(file.name.replace(/\.js$/i, ''))
                }
                setPluginCodeInput(await file.text())
              }}
            />
            <div className="flex items-center gap-2 rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 shrink-0 bg-app-surface text-[12px]"
                onClick={() => pluginFileRef.current?.click()}
              >
                <Upload className="mr-1.5 h-3.5 w-3.5" />
                选择 .js 文件
              </Button>
              <span className="min-w-0 flex-1 truncate text-[12px] text-ink-muted">
                {pluginFileName || '未选择文件（也可直接在下方粘贴源码）'}
              </span>
            </div>
            <textarea
              rows={8}
              value={pluginCodeInput}
              onChange={(e) => setPluginCodeInput(e.target.value)}
              placeholder="在此粘贴或通过上方选择 .js 插件源码..."
              className="w-full rounded-md border border-line bg-app-surface-2 p-2.5 font-mono text-[11.5px] text-ink focus:outline-none focus:ring-1 focus:ring-ink"
            />
          </div>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setInstallOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              disabled={installing}
              onClick={handleInstallPlugin}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {installing && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              安装并校验
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Suspense fallback={null}>
        {tagFilterOpen && (
          <TagFilterDialog open={tagFilterOpen} onOpenChange={setTagFilterOpen} />
        )}
        {mobileAccessOpen && (
          <PrivateMobileAccessDialog
            open={mobileAccessOpen}
            onOpenChange={setMobileAccessOpen}
            hasPin={Boolean(storedPin)}
          />
        )}
        {backupOpen && (
          <BackupArchiveDialog
            open={backupOpen}
            onOpenChange={setBackupOpen}
            onRestored={() => {
              void queryClient.invalidateQueries({ queryKey: ['privateFavorites'] })
              void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
            }}
          />
        )}
      </Suspense>
      <Dialog open={manifestOpen} onOpenChange={setManifestOpen}>
        <DialogContent className="max-w-lg border-line bg-app-surface text-ink">
          <DialogHeader>
            <DialogTitle className="text-[15px]">从远程清单 URL 批量导入插件</DialogTitle>
            <DialogDescription className="text-[12px] text-ink-muted">
              输入包含 `sources` 数组的 `index.json` 清单地址，将自动拉取并安装到运行时插件目录。
            </DialogDescription>
          </DialogHeader>
          <Input
            value={manifestUrl}
            onChange={(e) => setManifestUrl(e.target.value)}
            placeholder="https://.../index.json"
            className="h-8 bg-app-surface-2 text-[12px]"
          />
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setManifestOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              disabled={importingManifest}
              onClick={handleImportManifest}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {importingManifest && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              开始批量导入
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Suspense fallback={null}>
      {detailTarget && (
      <PrivateDetailDialog
        target={detailTarget}
        blurCovers={blurCovers}
        isFavorite={
          detailTarget
            ? favoriteKeys.has(`${detailTarget.sourceId}:${detailTarget.itemId}`)
            : false
        }
        onClose={() => setDetailTarget(null)}
        onReadPages={(title, pages) => {
          const sid = detailTarget?.sourceId || ''
          const key = detailTarget ? `${detailTarget.sourceId}:${detailTarget.itemId}` : ''
          setDetailTarget(null)
          void openReader(key, title, pages, sid)
        }}
        onReadComic={(payload) => {
          setDetailTarget(null)
          const key = payload.chapterId
            ? `${payload.sourceId}:${payload.itemId}:${payload.chapterId}`
            : `${payload.sourceId}:${payload.itemId}`
          void openComicReader({
            itemKey: key,
            title: payload.title,
            sourceId: payload.sourceId,
            itemId: payload.itemId,
            chapterId: payload.chapterId,
            chapters: payload.chapters,
            chapterIndex: payload.chapterIndex,
            pageItems: payload.pageItems,
            hasResolveImage: payload.hasResolveImage,
          })
        }}
        onReadNovel={(payload) => {
          setDetailTarget(null)
          const runOpen = async () => {
            let targetIdx = payload.startIndex ?? 0
            if (payload.startIndex === undefined && !incognito) {
              const pKey = `online:${payload.sourceId}:${payload.itemId}`
              const localSaved = getSavedNovelProgress(pKey)
              try {
                const remote = await galleryApi.getProgress(pKey)
                const remoteTs = remote?.updated_at ? Date.parse(remote.updated_at) || 0 : 0
                const remoteCh = remote?.chapter_index ?? remote?.page ?? 0
                if (
                  remoteTs > 0 &&
                  (!localSaved || remoteTs >= localSaved.updatedAt) &&
                  remoteCh >= 0 &&
                  remoteCh < payload.chapters.length
                ) {
                  targetIdx = remoteCh
                } else if (
                  localSaved &&
                  localSaved.chapterIndex >= 0 &&
                  localSaved.chapterIndex < payload.chapters.length
                ) {
                  targetIdx = localSaved.chapterIndex
                }
              } catch {
                if (
                  localSaved &&
                  localSaved.chapterIndex >= 0 &&
                  localSaved.chapterIndex < payload.chapters.length
                ) {
                  targetIdx = localSaved.chapterIndex
                }
              }
            }
            void loadOnlineNovelChapter({
              sourceId: payload.sourceId,
              itemId: payload.itemId,
              title: payload.title,
              chapters: payload.chapters,
              singleChapterId: payload.singleChapterId,
              chapterIndex: targetIdx,
            })
          }
          void runOpen()
        }}
        onDownloadOffline={(title, pages) => {
          if (!detailTarget) return
          void handleDownloadOffline({
            id: detailTarget.itemId,
            title,
            kind: detailTarget.kind,
            pages,
            sourceId: detailTarget.sourceId,
            sourceName: detailTarget.sourceName,
          })
        }}
        onToggleFavorite={(d) =>
          void handleToggleFavorite({
            id: d.itemId,
            title: d.title || d.itemId,
            author: d.author,
            cover: d.cover,
            kind: d.kind,
            tags: d.tags,
            pages: d.pages,
            sourceId: d.sourceId,
            sourceName: d.sourceName,
          })
        }
        onPlayMedia={(payload) => {
          const sid = detailTarget?.sourceId
          const iid = detailTarget?.itemId
          setDetailTarget(null)
          setMediaPlayer({ ...payload, sourceId: sid, itemId: iid })
        }}
        onPlayGame={(payload) => {
          setDetailTarget(null)
          setGamePlayer(payload)
        }}
        onCrossSearch={(keyword, preferredKind) => {
          const nextKind = preferredKind || 'all'
          setDetailTarget(null)
          setActiveTab('discover')
          setKindFilter(nextKind)
          setSourceFilter('all')
          setQueryText(keyword)
          void runBatchQuery(keyword, 1, false)
        }}
        siteUrl={
          detailTarget
            ? getPluginSiteUrl(plugins.find((p) => p.id === detailTarget.sourceId)?.manifest)
            : ''
        }
        onOpenPluginConfig={(sourceId) => {
          const targetPlugin = plugins.find((p) => p.id === sourceId)
          setDetailTarget(null)
          if (targetPlugin) {
            void openPluginConfig(targetPlugin)
          } else {
            setActiveTab('plugins')
          }
        }}
      />
      )}
      {mediaPlayer && (
        <PrivateMediaPlayerDialog
          open={Boolean(mediaPlayer)}
          onOpenChange={(open) => !open && setMediaPlayer(null)}
          title={mediaPlayer.title}
          cover={mediaPlayer.cover}
          mode={mediaPlayer.mode}
          streams={mediaPlayer.streams}
          episodes={mediaPlayer.episodes}
          sourceId={mediaPlayer.sourceId}
          itemId={mediaPlayer.itemId}
          localMediaPath={mediaPlayer.localMediaPath}
          incognito={incognito}
          onOfflineSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
            void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
          }}
        />
      )}
      {gamePlayer && (
        <PrivateGameDialog
          open={Boolean(gamePlayer)}
          onOpenChange={(open) => !open && setGamePlayer(null)}
          title={gamePlayer.title}
          gameUrl={gamePlayer.url}
          gameKind={gamePlayer.kind}
          playerScriptUrl={gamePlayer.player}
        />
      )}
      {novelReader && (
      <PrivateNovelReaderDialog
        reader={novelReader}
        incognito={incognito}
        downloading={
          Boolean(
            novelReader?.sourceId &&
              novelReader?.itemId &&
              downloadingKey === `${novelReader.sourceId}:${novelReader.itemId}`,
          )
        }
        onClose={() => setNovelReader(null)}
        onSwitchChapter={(nextIdx) => {
          if (!novelReader?.sourceId || !novelReader?.itemId || !novelReader.chapters) return
          void loadOnlineNovelChapter({
            sourceId: novelReader.sourceId,
            itemId: novelReader.itemId,
            title: novelReader.title,
            chapters: novelReader.chapters,
            singleChapterId: novelReader.singleChapterId,
            chapterIndex: nextIdx,
          })
        }}
        onDownloadOffline={
          novelReader?.sourceId && novelReader?.itemId
            ? () =>
                void handleDownloadOffline({
                  id: novelReader.itemId!,
                  title: novelReader.title,
                  kind: 'novel',
                  sourceId: novelReader.sourceId!,
                  sourceName: novelReader.sourceId!,
                })
            : undefined
        }
      />
      )}
      {comicReader && (
      <PrivateComicReaderDialog
        state={comicReader}
        incognito={incognito}
        onClose={() => setComicReader(null)}
        onSelectChapter={(nextIdx) => void switchComicChapter(nextIdx)}
      />
      )}
      </Suspense>
      <Dialog open={Boolean(pluginCfgTarget)} onOpenChange={(open) => !open && setPluginCfgTarget(null)}>
        <DialogContent className="max-w-md border-line bg-app-surface text-ink">
          <DialogHeader>
            <DialogTitle className="text-[15px]">
              站点配置 · {pluginCfgTarget?.manifest.name || pluginCfgTarget?.id}
            </DialogTitle>
            <DialogDescription className="text-[12px] text-ink-muted">
              为该插件单独注入 Cookie（如需要登录的站点）与 HTTP/SOCKS 代理地址。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-[12px]">
            <div>
              <div className="mb-1 flex items-center justify-between gap-2">
                <span className="font-medium text-ink">Cookie（可选）</span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={browserLoggingIn}
                  onClick={() => void handleBrowserLoginPlugin()}
                  className="h-7 px-2 text-[11px]"
                >
                  {browserLoggingIn && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                  {browserLoggingIn ? '等待登录完成...' : '浏览器登录自动提取'}
                </Button>
              </div>
              <Input
                value={pluginCookie}
                onChange={(e) => setPluginCookie(e.target.value)}
                placeholder="例如 sessionid=xxx; csrftoken=yyy"
                className="h-8 bg-app-surface-2 text-[12px]"
              />
            </div>
            <div>
              <div className="mb-1 font-medium text-ink">独立代理 URL（可选）</div>
              <Input
                value={pluginProxy}
                onChange={(e) => setPluginProxy(e.target.value)}
                placeholder="例如 http://127.0.0.1:7890"
                className="h-8 bg-app-surface-2 text-[12px]"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setPluginCfgTarget(null)}>
              取消
            </Button>
            <Button
              size="sm"
              disabled={savingPluginCfg}
              onClick={handleSavePluginConfig}
              className="bg-ink text-app-surface hover:bg-ink/90"
            >
              {savingPluginCfg && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              保存配置
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
