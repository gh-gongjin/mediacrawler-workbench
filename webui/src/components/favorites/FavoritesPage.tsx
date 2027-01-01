import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  Clock,
  Download,
  ExternalLink,
  Filter,
  GripVertical,
  Heart,
  Link2,
  ListVideo,
  Loader2,
  MessageSquare,
  Play,
  Plus,
  RefreshCw,
  RotateCw,
  ShieldBan,
  ShieldCheck,
  Star,
  Trash2,
  UserCheck,
  UserPlus,
  Users,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { PageTabs } from '@/components/ui/page-tabs'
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
import { DeleteNoteDialog } from '@/components/data/DeleteNoteDialog'
import { DeleteCollectedDownloadDialog } from './DeleteCollectedDownloadDialog'
import { RebindCreatorDialog } from './RebindCreatorDialog'
import { SummaryEntry } from '@/components/summary/SummaryAction'
import { WatermarkDrawer } from '@/components/download/WatermarkDrawer'
import { NoteDetailDialog } from '@/components/data/RecordDetailDialog'
import { Pagination } from '@/components/ui/pagination'
import { contentFavoriteApi, crawlerApi, creatorApi, dataApi, libraryApi } from '@/lib/api'
import { formatBytes, formatCompactNumber, formatNumber } from '@/lib/format'
import { PLATFORM_CODES, TRACKING_PLATFORM_CODES } from '@/lib/platforms'
import { handoffToPublish, publishWorkPath } from '@/lib/publishHandoff'
import { readLocal, removeLocal, writeLocal } from '@/lib/storage'
import { parseLimit } from '@/lib/textValues'
import { cn } from '@/lib/utils'
import { getApiErrorMessage } from '@/lib/apiError'
import { useConfigOptions, useStartCrawler } from '@/hooks/useCrawler'
import { summaryItemOf, useSummaryLookup } from '@/hooks/useSummary'
import { usePlatformAuthList } from '@/hooks/usePlatformAuth'
import {
  platformTrackingSettings,
  trackingKey,
  useAutoTracking,
  useToggleTrackedCreator,
} from '@/hooks/useTracking'
import { useCrawlerStore, getPlatformRunOptions } from '@/store/crawlerStore'
import { AutoTrackingDialog } from './AutoTrackingDialog'
import { ContentAddDialog, CreatorAddDialog } from './FavoriteAddDialog'
import { ContentCreatorDialog } from './ContentCreatorDialog'
import { TagFilterDialog } from './TagFilterDialog'
import { BackupArchiveDialog } from './BackupArchiveDialog'
import type {
  AutoTrackingPauseReason,
  CollectedCreatorPost,
  ContentFavorite,
  CrawlerConfig,
  CreatorFavorite,
  CreatorPost,
  NoteRecord,
} from '@/types/crawler'
import type { WatermarkTarget } from '@/types/download'

const PAGE_SIZE = 9

function mergeCreatorPosts(
  pages: Array<{ posts: CreatorPost[] }> | undefined,
): CreatorPost[] {
  const seen = new Set<string>()
  const merged: CreatorPost[] = []
  for (const page of pages ?? []) {
    for (const post of page.posts) {
      if (seen.has(post.id)) continue
      seen.add(post.id)
      merged.push(post)
    }
  }
  return merged
}

const SECTION_STORAGE_KEY = 'favorites_section'
const PLATFORM_STORAGE_KEY = 'favorites_platform'
const SELECTED_CREATOR_STORAGE_KEY = 'favorites_selected_creator'
const ALL_PLATFORMS = 'all'

type PaneView = 'posts' | 'collected'
type CollectAction = 'latest' | 'newer' | 'older' | 'all'
type FavoriteSection = 'creators' | 'contents'

function initialSection(): FavoriteSection {
  const stored = readLocal(SECTION_STORAGE_KEY)
  return stored === 'creators' || stored === 'contents' ? stored : 'contents'
}

function initialPlatform(): string {
  const stored = readLocal(PLATFORM_STORAGE_KEY)
  return stored && PLATFORM_CODES.includes(stored) ? stored : ALL_PLATFORMS
}

function initialSelectedCreator(): string | null {
  const stored = readLocal(SELECTED_CREATOR_STORAGE_KEY)
  return stored && stored.includes(':') ? stored : null
}

interface FavoritesPageProps {
  onGoToCrawl: () => void
  onGoToData?: () => void
  onGoToTasks?: () => void
  onGoPlatformConfig?: (platform?: string) => void
  onGoPublish?: () => void
}

function favoriteKey(favorite: CreatorFavorite): string {
  return `${favorite.platform}:${favorite.creator_id}`
}

/** 记录里的 local_media.path 相对 data 目录（dy/media/…），
 * 而 /api/library/reveal 按数据根目录解析，得补上 data/ 前缀；
 * 素材库那一套 local_path 本来就带前缀，别重复加。 */
function revealPathOf(path: string): string {
  const normalized = (path || '').replace(/\\/g, '/')
  if (!normalized) return ''
  return normalized.startsWith('data/') ? normalized : `data/${normalized}`
}

function contentKey(favorite: ContentFavorite): string {
  return `${favorite.platform}:${favorite.note_id}`
}

/** Reorder the visible rows inside the full list, keeping hidden rows in place. */
function mergeOrder(
  full: CreatorFavorite[],
  visible: CreatorFavorite[],
): CreatorFavorite[] {
  const visibleKeys = new Set(visible.map(favoriteKey))
  const byKey = new Map(full.map((item) => [favoriteKey(item), item]))
  let cursor = 0
  return full.map((item) => {
    if (!visibleKeys.has(favoriteKey(item))) return item
    const next = visible[cursor]
    cursor += 1
    return next ? byKey.get(favoriteKey(next)) ?? item : item
  })
}

function creatorName(favorite: CreatorFavorite): string {
  return favorite.nickname || favorite.creator_id
}

function profileUrl(favorite: CreatorFavorite): string {
  return /^https?:\/\//i.test(favorite.source) ? favorite.source : ''
}

function postDate(timestamp: number, language: string): string {
  return new Date(timestamp * 1000).toLocaleDateString(
    language.startsWith('zh') ? 'zh-CN' : 'en-US',
    { year: 'numeric', month: '2-digit', day: '2-digit' },
  )
}

function nextRunText(timestamp: number, language: string): string {
  const date = new Date(timestamp * 1000)
  const sameDay = date.toDateString() === new Date().toDateString()
  return date.toLocaleString(language.startsWith('zh') ? 'zh-CN' : 'en-US', {
    ...(sameDay ? {} : { month: '2-digit', day: '2-digit' }),
    hour: '2-digit',
    minute: '2-digit',
  })
}

function collectedNote(item: CollectedCreatorPost, platform: string): NoteRecord {
  return {
    id: item.id,
    platform,
    title: item.title,
    desc: '',
    author: '',
    likes: item.likes,
    collected: 0,
    comments: item.comments,
    shares: 0,
    keyword: '',
    url: item.url,
    published_at: item.published_at,
    media: [],
    tags: [],
    source_file: item.source_file,
    raw: {},
  }
}

function CollectedCover({ cover }: { cover: string }) {
  const [failed, setFailed] = useState(false)
  useEffect(() => setFailed(false), [cover])
  if (!cover || failed) {
    return (
      <span className="flex h-full items-center justify-center text-ink-faint">
        <ListVideo className="h-5 w-5" />
      </span>
    )
  }
  return (
    <img
      src={cover}
      alt=""
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className="h-full w-full object-cover"
    />
  )
}

export function FavoritesPage({
  onGoToCrawl,
  onGoToData,
  onGoToTasks,
  onGoPlatformConfig,
  onGoPublish,
}: FavoritesPageProps) {
  const { t, i18n } = useTranslation('favorites')
  const { t: tc } = useTranslation()
  const queryClient = useQueryClient()
  const [section, setSection] = useState<FavoriteSection>(initialSection)
  const [selectedKey, setSelectedKey] = useState<string | null>(initialSelectedCreator)
  const [refreshing, setRefreshing] = useState(false)
  const [creatorAddOpen, setCreatorAddOpen] = useState(false)
  const [contentAddOpen, setContentAddOpen] = useState(false)
  const [trackingOpen, setTrackingOpen] = useState(false)
  const [platform, setPlatform] = useState<string>(initialPlatform)
  const [dragKey, setDragKey] = useState<string | null>(null)
  const [dropKey, setDropKey] = useState<string | null>(null)
  const rowRefs = useRef(new Map<string, HTMLDivElement>())
  const { data: tracking } = useAutoTracking()
  const toggleTracked = useToggleTrackedCreator()
  // 行级快捷追更：只锁住被点的那一行，失败信息也落在该行内，不弹顶部提示条
  const [pendingTrackKey, setPendingTrackKey] = useState<string | null>(null)
  const [trackError, setTrackError] = useState<{ key: string; message: string } | null>(null)

  const favoritesQuery = useQuery({
    queryKey: ['creatorFavorites', 'all'],
    queryFn: async () => {
      const { data } = await creatorApi.listFavorites()
      return data.favorites
    },
    staleTime: 15000,
  })

  const contentFavoritesQuery = useQuery({
    queryKey: ['contentFavorites'],
    queryFn: async () => {
      const { data } = await contentFavoriteApi.list()
      return data.favorites
    },
    staleTime: 15000,
  })

  const favorites = favoritesQuery.data ?? []
  const contentFavorites = contentFavoritesQuery.data ?? []

  const visibleFavorites = useMemo(
    () =>
      platform === ALL_PLATFORMS
        ? favorites
        : favorites.filter((item) => item.platform === platform),
    [favorites, platform],
  )

  const visibleContentFavorites = useMemo(
    () =>
      platform === ALL_PLATFORMS
        ? contentFavorites
        : contentFavorites.filter((item) => item.platform === platform),
    [contentFavorites, platform],
  )

  const creatorHashes = useMemo(
    () =>
      new Set(
        favorites
          .map((item) => item.creator_hash)
          .filter((value): value is string => Boolean(value)),
      ),
    [favorites],
  )

  const trackableFavorites = useMemo(
    () =>
      favorites.filter((item) => TRACKING_PLATFORM_CODES.includes(item.platform)),
    [favorites],
  )
  const trackedKeys = useMemo(
    () => new Set((tracking?.creators ?? []).map(trackingKey)),
    [tracking],
  )
  const failures = tracking?.runtime.failures ?? {}
  const trackingEnabled = Boolean(tracking?.settings.enabled)
  const pausedMap = tracking?.runtime.platform_paused ?? {}
  const pausedPlatforms = TRACKING_PLATFORM_CODES.filter((code) =>
    Boolean(pausedMap[code]),
  )
  // 旧版后端只有全局 login_paused，按早期语义视为抖音暂停
  const legacyPaused = Boolean(tracking?.runtime.login_paused) && pausedPlatforms.length === 0
  const loginPausedPlatforms = pausedPlatforms.filter(
    (code) => pausedMap[code]?.reason === 'login_required',
  )
  const riskPausedPlatforms = pausedPlatforms.filter(
    (code) => pausedMap[code]?.reason === 'risk_control',
  )
  const trackingPaused = pausedPlatforms.length > 0 || legacyPaused
  const trackingCurrent = tracking?.runtime.current ?? null
  const trackedCreators = tracking?.creators ?? []
  const pauseSeparator = i18n.language.startsWith('zh') ? '、' : ', '
  const pausedNames = trackedCreators
    .filter(
      (item) =>
        failures[trackingKey(item)]?.reason === 'login_required' &&
        (legacyPaused ? item.platform === 'dy' : loginPausedPlatforms.includes(item.platform)),
    )
    .map((item) => item.nickname || item.creator_id)
  const pausedPlatformText = (legacyPaused ? ['dy'] : loginPausedPlatforms)
    .map((code) => tc(`platform.${code}`))
    .join(pauseSeparator)
  const riskPlatformText = riskPausedPlatforms
    .map((code) => tc(`platform.${code}`))
    .join(pauseSeparator)
  const riskUntil = riskPausedPlatforms.reduce(
    (latest, code) => Math.max(latest, pausedMap[code]?.until ?? 0),
    0,
  )
  const trackingEntryState = trackingPaused
    ? t('tracking.entry.paused')
    : trackingEnabled
      ? t('tracking.entry.statePlatforms', {
          selected: trackedCreators.length,
          platforms: new Set(trackedCreators.map((item) => item.platform)).size,
        })
      : t('tracking.entry.off')
  const hasLoginPause = legacyPaused || loginPausedPlatforms.length > 0
  const pauseJumpPlatform = legacyPaused ? 'dy' : loginPausedPlatforms[0]
  const pauseBannerVisible = hasLoginPause || riskPausedPlatforms.length > 0
  const cycleTotal = tracking?.runtime.cycle_total ?? 0
  const cycleDone = tracking?.runtime.cycle_done ?? 0
  const cyclePercent =
    cycleTotal > 0 ? Math.min(100, Math.round((cycleDone / cycleTotal) * 100)) : 0
  const currentName = trackingCurrent
    ? trackingCurrent.nickname || trackingCurrent.creator_id
    : ''

  const runSignature = `${tracking?.runtime.last_run_at ?? 0}|${tracking?.runtime.cycle_done ?? 0}|${tracking?.runtime.current?.run_id ?? ''}`
  const lastRunSignature = useRef<string | null>(null)
  useEffect(() => {
    if (lastRunSignature.current === null) {
      lastRunSignature.current = runSignature
      return
    }
    if (lastRunSignature.current === runSignature) return
    lastRunSignature.current = runSignature
    void queryClient.invalidateQueries({ queryKey: ['creatorCollected'] })
    void queryClient.invalidateQueries({ queryKey: ['creatorPosts'] })
    void queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    void queryClient.invalidateQueries({ queryKey: ['records'] })
    void queryClient.invalidateQueries({ queryKey: ['dataSummary'] })
    void queryClient.invalidateQueries({ queryKey: ['dataRuns'] })
    void queryClient.invalidateQueries({ queryKey: ['dataFiles'] })
    void queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
  }, [runSignature, queryClient])

  const selected =
    visibleFavorites.find((item) => favoriteKey(item) === selectedKey) ??
    visibleFavorites[0] ??
    null
  const selectedPause = selected ? pausedMap[selected.platform] : undefined

  const selectCreator = (key: string | null) => {
    setSelectedKey(key)
    if (key) writeLocal(SELECTED_CREATOR_STORAGE_KEY, key)
    else removeLocal(SELECTED_CREATOR_STORAGE_KEY)
  }

  // 点开就算已读：角标先清零，再看接口结果；失败就重新拉一遍把角标还原。
  const handleSelectCreator = (favorite: CreatorFavorite) => {
    const key = favoriteKey(favorite)
    selectCreator(key)
    if (!favorite.unread_count) return
    queryClient.setQueryData<CreatorFavorite[]>(['creatorFavorites', 'all'], (previous) =>
      previous?.map((item) =>
        favoriteKey(item) === key ? { ...item, unread_count: 0, latest_unread_at: 0 } : item,
      ),
    )
    void creatorApi.markRead(favorite.platform, favorite.creator_id).catch(() => {
      void queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
    })
  }

  const handlePlatformChange = (value: string) => {
    setPlatform(value)
    if (value === ALL_PLATFORMS) {
      removeLocal(PLATFORM_STORAGE_KEY)
    } else {
      writeLocal(PLATFORM_STORAGE_KEY, value)
    }
  }
  const [tagFilterOpen, setTagFilterOpen] = useState(false)
  const [backupOpen, setBackupOpen] = useState(false)

  const handleRefresh = async () => {
    setRefreshing(true)
    try {
      if (section === 'contents') {
        await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
      } else {
        await queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
        if (selected) {
          await queryClient.invalidateQueries({
            queryKey: ['creatorPosts', selected.platform, selected.creator_id],
          })
          await queryClient.invalidateQueries({ queryKey: ['creatorCollected'] })
        }
      }
    } finally {
      setRefreshing(false)
    }
  }

  const handleRemove = async (favorite: CreatorFavorite) => {
    try {
      await creatorApi.deleteFavorite(favorite.platform, favorite.creator_id)
      if (selectedKey === favoriteKey(favorite)) selectCreator(null)
      await queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
      await queryClient.invalidateQueries({ queryKey: ['tracking'] })
      toast.success(t('list.removed', { name: creatorName(favorite) }))
    } catch {
      toast.error(t('list.removeFailed'))
    }
  }

  const handleToggleTrack = (favorite: CreatorFavorite) => {
    const key = favoriteKey(favorite)
    setPendingTrackKey(key)
    setTrackError(null)
    toggleTracked.mutate(
      {
        platform: favorite.platform,
        creator_id: favorite.creator_id,
        name: creatorName(favorite),
      },
      {
        onSuccess: () => setTrackError(null),
        onSettled: () => setPendingTrackKey(null),
        onError: (error: Error) =>
          setTrackError({ key, message: getApiErrorMessage(error) }),
      },
    )
  }

  const applyOrder = async (nextVisible: CreatorFavorite[]) => {
    const current =
      queryClient.getQueryData<CreatorFavorite[]>(['creatorFavorites', 'all']) ??
      []
    const merged = mergeOrder(current, nextVisible)
    queryClient.setQueryData(['creatorFavorites', 'all'], merged)
    try {
      const { data } = await creatorApi.reorderFavorites(
        merged.map((item) => ({
          platform: item.platform,
          creator_id: item.creator_id,
        })),
      )
      queryClient.setQueryData(['creatorFavorites', 'all'], data.favorites)
    } catch {
      await queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
      toast.error(t('reorder.failed'))
    }
  }

  const moveFavorite = async (sourceKey: string, targetKey: string) => {
    const current =
      queryClient.getQueryData<CreatorFavorite[]>(['creatorFavorites', 'all']) ??
      []
    const visible =
      platform === ALL_PLATFORMS
        ? current
        : current.filter((item) => item.platform === platform)
    const sourceIndex = visible.findIndex((item) => favoriteKey(item) === sourceKey)
    const targetIndex = visible.findIndex((item) => favoriteKey(item) === targetKey)
    if (sourceIndex < 0 || targetIndex < 0 || sourceIndex === targetIndex) return
    const next = [...visible]
    const [moved] = next.splice(sourceIndex, 1)
    next.splice(targetIndex, 0, moved)
    await applyOrder(next)
  }

  const moveFavoriteByOffset = async (sourceKey: string, offset: number) => {
    const current =
      queryClient.getQueryData<CreatorFavorite[]>(['creatorFavorites', 'all']) ??
      []
    const visible =
      platform === ALL_PLATFORMS
        ? current
        : current.filter((item) => item.platform === platform)
    const index = visible.findIndex((item) => favoriteKey(item) === sourceKey)
    const target = visible[index + offset]
    if (index < 0 || !target) return
    await moveFavorite(sourceKey, favoriteKey(target))
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-5 py-6 lg:px-7 lg:py-7">
        <header className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('nav.favorites', { ns: 'common' })}
            </h1>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5">
              <Filter className="pointer-events-none h-3.5 w-3.5 shrink-0 text-ink-faint" />
              <Select value={platform} onValueChange={handlePlatformChange}>
                <SelectTrigger
                  className="h-8 w-[112px] text-[12px]"
                  aria-label={t('filter.label')}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_PLATFORMS} className="text-[12px]">
                    {t('filter.all')}
                  </SelectItem>
                  {PLATFORM_CODES.map((code) => (
                    <SelectItem key={code} value={code} className="text-[12px]">
                      {tc(`platform.${code}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <button
              type="button"
              aria-haspopup="dialog"
              title={t('tracking.entry.openHint')}
              onClick={() => setTrackingOpen(true)}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-app-surface px-2.5 text-[11.5px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
            >
              <Clock className="h-3.5 w-3.5" />
              <span className="font-medium text-ink">{t('tracking.entry.label')}</span>
              <span
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  trackingPaused
                    ? 'bg-warn'
                    : trackingEnabled
                      ? 'bg-good'
                      : 'bg-ink-faint',
                  trackingCurrent && 'animate-pulse-soft',
                )}
                aria-hidden="true"
              />
              <span className={cn('num', trackingPaused && 'text-warn')}>
                {trackingEntryState}
              </span>
            </button>
            <button
              type="button"
              aria-haspopup="dialog"
              onClick={() => setTagFilterOpen(true)}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-app-surface px-2.5 text-[11.5px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
            >
              <ShieldBan className="h-3.5 w-3.5" />
              <span>标签屏蔽</span>
            </button>
            <button
              type="button"
              aria-haspopup="dialog"
              onClick={() => setBackupOpen(true)}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-app-surface px-2.5 text-[11.5px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>加密备份</span>
            </button>
            <Button
              size="sm"
              onClick={() =>
                section === 'creators' ? setCreatorAddOpen(true) : setContentAddOpen(true)
              }
            >
              <Plus className="h-3.5 w-3.5" />
              {section === 'creators' ? t('add.creatorButton') : t('add.contentButton')}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={handleRefresh}
              disabled={refreshing || favoritesQuery.isFetching || contentFavoritesQuery.isFetching}
            >
              <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
              {tc('action.refresh')}
            </Button>
          </div>
        </header>

        {/* 顶部统一双页签切换栏：默认选中「收藏的内容」，与「收藏的创作者」并列展示 */}
        <PageTabs
          className="mb-5"
          ariaLabel={t('section.label')}
          value={section}
          onChange={(option) => {
            setSection(option)
            writeLocal(SECTION_STORAGE_KEY, option)
          }}
          items={[
            {
              id: 'contents',
              label: '收藏的内容',
              icon: Star,
              count: contentFavoritesQuery.data?.length ?? 0,
            },
            {
              id: 'creators',
              label: '收藏的创作者',
              icon: Users,
              count: favoritesQuery.data?.length ?? 0,
            },
          ]}
        />

        {trackingCurrent && (
          <div
            role="status"
            aria-live="polite"
            className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-info/20 bg-info-soft px-3 py-2 text-[11.5px] text-info"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-info animate-pulse-soft" />
            <b className="font-medium">{t('tracking.running.title')}</b>
            <span className="text-ink-secondary">
              {cycleTotal > 0
                ? t('tracking.running.positionPlatform', {
                    platform: tc(`platform.${trackingCurrent.platform}`),
                    name: currentName,
                    done: Math.min(cycleDone + 1, cycleTotal),
                    total: cycleTotal,
                  })
                : t('tracking.running.currentPlatform', {
                    platform: tc(`platform.${trackingCurrent.platform}`),
                    name: currentName,
                  })}
            </span>
            {cycleTotal > 0 && (
              <>
                <div className="h-1 w-[120px] overflow-hidden rounded-full bg-info/20">
                  <i
                    className="block h-full rounded-full bg-info transition-[width] duration-500"
                    style={{ width: `${cyclePercent}%` }}
                  />
                </div>
                <span className="num text-[10.5px]">{cyclePercent}%</span>
              </>
            )}
            <button
              type="button"
              disabled={!onGoToTasks}
              onClick={onGoToTasks}
              className="ml-auto text-[11px] underline-offset-2 hover:underline disabled:hidden"
            >
              {t('tracking.running.viewTasks')}
            </button>
          </div>
        )}

        {pauseBannerVisible && (
          <div
            role="alert"
            className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-warn/25 bg-warn-soft px-3 py-2 text-[11.5px] leading-5 text-warn"
          >
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span className="min-w-0">
              <b className="font-medium">{t('tracking.paused.title')}</b>
              {i18n.language.startsWith('zh') ? '：' : ': '}
              {hasLoginPause
                ? pausedNames.length > 0
                  ? t('tracking.paused.detailPlatforms', {
                      platforms: pausedPlatformText,
                      names: pausedNames.join(pauseSeparator),
                    })
                  : t('tracking.paused.detailPlatformsNoNames', {
                      platforms: pausedPlatformText,
                    })
                : t('tracking.paused.riskDetail', {
                    platforms: riskPlatformText,
                    time: nextRunText(riskUntil, i18n.language),
                  })}
            </span>
            {hasLoginPause && (
              <button
                type="button"
                onClick={() => {
                  if (onGoPlatformConfig) onGoPlatformConfig(pauseJumpPlatform)
                  else onGoToCrawl()
                }}
                className="ml-auto shrink-0 underline-offset-2 hover:underline"
              >
                {t('tracking.paused.action')}
              </button>
            )}
          </div>
        )}

        {section === 'contents' ? (
          <ContentFavoritesPanel
            favorites={visibleContentFavorites}
            creatorHashes={creatorHashes}
            totalCount={contentFavorites.length}
            isLoading={contentFavoritesQuery.isLoading}
            isError={contentFavoritesQuery.isError}
            isFetching={contentFavoritesQuery.isFetching}
            onRetry={() => void contentFavoritesQuery.refetch()}
            onGoToData={onGoToData ?? onGoToCrawl}
            onClearFilter={() => handlePlatformChange(ALL_PLATFORMS)}
            onGoPublish={onGoPublish}
          />
        ) : favoritesQuery.isLoading ? (
          <div className="panel flex h-[240px] items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('loading')}
          </div>
        ) : favoritesQuery.isError ? (
          <div className="panel flex flex-col items-center justify-center px-6 py-14 text-center">
            <p className="text-[12.5px] font-medium text-ink">{t('error.title')}</p>
            <Button
              variant="outline"
              size="sm"
              className="mt-3"
              disabled={favoritesQuery.isFetching}
              onClick={() => favoritesQuery.refetch()}
            >
              <RotateCw className={cn(favoritesQuery.isFetching && 'animate-spin')} />
              {t('error.retry')}
            </Button>
          </div>
        ) : favorites.length === 0 ? (
          <div className="panel flex flex-col items-center justify-center px-6 py-16 text-center">
            <span className="flex h-11 w-11 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
              <Star className="h-5 w-5" />
            </span>
            <p className="mt-3 text-[13px] font-medium text-ink">{t('list.empty')}</p>
            <p className="mt-1 max-w-sm text-[12px] leading-[1.6] text-ink-muted">
              {t('list.emptyHint')}
            </p>
            <Button size="sm" className="mt-4" onClick={onGoToCrawl}>
              {t('list.goCrawl')}
            </Button>
          </div>
        ) : visibleFavorites.length === 0 ? (
          <div className="panel flex flex-col items-center justify-center px-6 py-16 text-center">
            <span className="flex h-11 w-11 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
              <Filter className="h-5 w-5" />
            </span>
            <p className="mt-3 text-[13px] font-medium text-ink">
              {t('filter.creatorsEmpty')}
            </p>
            <p className="mt-1 max-w-sm text-[12px] leading-[1.6] text-ink-muted">
              {t('filter.emptyHint')}
            </p>
            <Button
              variant="outline"
              size="sm"
              className="mt-4"
              onClick={() => handlePlatformChange(ALL_PLATFORMS)}
            >
              {t('filter.clear')}
            </Button>
          </div>
        ) : (
          <div className="grid items-start gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
            <aside className="panel overflow-hidden lg:sticky lg:top-4">
              <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
                <span className="flex items-center gap-1.5 text-[11.5px] font-medium text-ink-secondary">
                  <Users className="h-3.5 w-3.5" />
                  {t('list.title')}
                </span>
                <span className="num text-[10.5px] text-ink-faint">
                  {t('list.count', { count: visibleFavorites.length })}
                </span>
              </div>
              <div className="max-h-[calc(100vh-220px)] overflow-y-auto py-1">
                {visibleFavorites.map((favorite) => {
                  const key = favoriteKey(favorite)
                  const active = selected ? favoriteKey(selected) === key : false
                  const dragging = dragKey === key
                  const dropTarget = dropKey === key && dragKey !== key
                  const tracked = trackedKeys.has(key)
                  const needsLogin = failures[key]?.reason === 'login_required'
                  const unread = favorite.unread_count ?? 0
                  return (
                    <div
                      key={key}
                      ref={(node) => {
                        if (node) rowRefs.current.set(key, node)
                        else rowRefs.current.delete(key)
                      }}
                      onDragOver={(event) => {
                        if (!dragKey || dragKey === key) return
                        event.preventDefault()
                        event.dataTransfer.dropEffect = 'move'
                        setDropKey(key)
                      }}
                      onDragLeave={() => {
                        if (dropKey === key) setDropKey(null)
                      }}
                      onDrop={(event) => {
                        event.preventDefault()
                        const source = dragKey ?? event.dataTransfer.getData('text/plain')
                        setDragKey(null)
                        setDropKey(null)
                        if (source && source !== key) void moveFavorite(source, key)
                      }}
                      className={cn(
                        'group flex items-center pr-1.5 transition-colors',
                        active ? 'bg-app-surface-3' : 'hover:bg-app-surface-2',
                        dragging && 'opacity-45',
                        dropTarget && 'shadow-[inset_0_2px_0_0_rgb(var(--app-ink))]',
                      )}
                    >
                      <button
                        type="button"
                        draggable
                        aria-label={t('reorder.handle')}
                        title={t('reorder.handleHint')}
                        onDragStart={(event) => {
                          event.dataTransfer.effectAllowed = 'move'
                          event.dataTransfer.setData('text/plain', key)
                          const row = rowRefs.current.get(key)
                          if (row) event.dataTransfer.setDragImage(row, 12, 12)
                          setDragKey(key)
                        }}
                        onDragEnd={() => {
                          setDragKey(null)
                          setDropKey(null)
                        }}
                        onKeyDown={(event) => {
                          if (event.key === 'ArrowUp') {
                            event.preventDefault()
                            void moveFavoriteByOffset(key, -1)
                          } else if (event.key === 'ArrowDown') {
                            event.preventDefault()
                            void moveFavoriteByOffset(key, 1)
                          }
                        }}
                        className="flex cursor-grab items-center pl-2 text-ink-faint transition-colors hover:text-ink-secondary active:cursor-grabbing"
                      >
                        <GripVertical className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-pressed={active}
                        onClick={() => handleSelectCreator(favorite)}
                        className="flex min-w-0 flex-1 items-center gap-2.5 py-2 pl-1 text-left"
                      >
                        <span className="flex-shrink-0">
                          {favorite.avatar ? (
                            <img
                              src={favorite.avatar}
                              alt=""
                              referrerPolicy="no-referrer"
                              className="h-8 w-8 rounded-full border border-line object-cover"
                            />
                          ) : (
                            <span className="flex h-8 w-8 items-center justify-center rounded-full border border-line bg-app-surface-3 text-[12px] font-medium text-ink-muted">
                              {(creatorName(favorite) || '?').slice(0, 1)}
                            </span>
                          )}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex min-w-0 items-center gap-1.5">
                            <span
                              className={cn(
                                'truncate text-[12.5px]',
                                active ? 'font-medium text-ink' : 'text-ink-secondary',
                              )}
                            >
                              {creatorName(favorite)}
                            </span>
                            {unread > 0 && (
                              <span
                                title={t('list.unread', { count: unread })}
                                className="inline-flex shrink-0 items-center rounded border border-unread-line bg-unread-soft px-[3px] text-[9.5px] leading-[1.35] text-unread tabular-nums"
                              >
                                {unread > 99 ? '99+' : unread}
                              </span>
                            )}
                            {favorite.account_status === 'deactivated' && (
                              <span className="inline-flex shrink-0 items-center rounded bg-bad-soft px-1 text-[9.5px] font-medium leading-[1.4] text-bad">
                                已注销
                              </span>
                            )}
                            {favorite.account_status === 'private' && (
                              <span className="inline-flex shrink-0 items-center rounded bg-warn-soft px-1 text-[9.5px] font-medium leading-[1.4] text-warn">
                                私密
                              </span>
                            )}
                          </span>
                          <span className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[10.5px] text-ink-faint">
                            <span className="shrink-0">{tc(`platform.${favorite.platform}`)}</span>
                            {tracked && (
                              <span className="inline-flex shrink-0 items-center gap-0.5 rounded border border-line bg-app-surface-2 px-1 text-[9.5px] text-ink-muted">
                                <Clock className="h-2.5 w-2.5" />
                                {t('tracking.row.auto')}
                              </span>
                            )}
                            {needsLogin && (
                              <span className="text-warn">{t('tracking.row.login')}</span>
                            )}
                            {trackError?.key === key && (
                              <span className="truncate text-bad" title={trackError.message}>
                                {t('tracking.row.followError', {
                                  message: trackError.message,
                                })}
                              </span>
                            )}
                          </span>
                        </span>
                      </button>
                      <button
                        type="button"
                        aria-pressed={tracked}
                        aria-label={
                          tracked ? t('tracking.row.unfollow') : t('tracking.row.follow')
                        }
                        title={
                          tracked ? t('tracking.row.unfollow') : t('tracking.row.follow')
                        }
                        disabled={pendingTrackKey !== null}
                        onClick={() => handleToggleTrack(favorite)}
                        className={cn(
                          'rounded-md p-1 transition-colors disabled:opacity-40',
                          tracked
                            ? 'text-sky-500 hover:bg-bad-soft hover:text-bad'
                            : 'text-ink-faint hover:bg-app-surface-3 hover:text-ink',
                        )}
                      >
                        {pendingTrackKey === key ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Clock className="h-3.5 w-3.5" />
                        )}
                      </button>
                      <button
                        type="button"
                        aria-label={t('list.remove')}
                        title={t('list.remove')}
                        onClick={() => handleRemove(favorite)}
                        className="rounded-md p-1 text-ink-faint transition-colors hover:bg-bad-soft hover:text-bad focus-visible:opacity-100"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )
                })}
              </div>
            </aside>

            {selected && (
              <CreatorPostsPane
                key={favoriteKey(selected)}
                favorite={selected}
                trackingEnabled={trackingEnabled}
                trackingPaused={
                  Boolean(selectedPause) ||
                  (legacyPaused && selected.platform === 'dy')
                }
                trackingPausedReason={
                  selectedPause?.reason ??
                  (legacyPaused && selected.platform === 'dy' ? 'login_required' : null)
                }
                tracked={trackedKeys.has(favoriteKey(selected))}
                intervalHours={platformTrackingSettings(tracking, selected.platform).interval_hours}
                nextRunAt={
                  tracking?.runtime.next_run_at_by_platform?.[selected.platform] ??
                  (selected.platform === 'dy' ? tracking?.runtime.next_run_at ?? 0 : 0)
                }
                cycleActive={Boolean(tracking?.runtime.cycle_active)}
                trackingBusy={toggleTracked.isPending}
                onToggleTrack={() => handleToggleTrack(selected)}
                onUnfollow={() => void handleRemove(selected)}
                onRebound={(updated) => {
                  selectCreator(favoriteKey(updated))
                  void queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
                  void queryClient.invalidateQueries({ queryKey: ['creatorCollected'] })
                  void queryClient.invalidateQueries({ queryKey: ['creatorPosts'] })
                  void queryClient.invalidateQueries({ queryKey: ['autoTracking'] })
                }}
                onGoPublish={onGoPublish}
              />
            )}
          </div>
        )}
      </div>

      <CreatorAddDialog
        open={creatorAddOpen}
        onOpenChange={setCreatorAddOpen}
        onSaved={(favorite) => {
          selectCreator(favoriteKey(favorite))
          void queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
        }}
      />
      <ContentAddDialog open={contentAddOpen} onOpenChange={setContentAddOpen} />
      <AutoTrackingDialog
        open={trackingOpen}
        onOpenChange={setTrackingOpen}
        creators={trackableFavorites}
        state={tracking}
        onGoToCrawl={onGoToCrawl}
        onGoPlatformConfig={onGoPlatformConfig}
      />
      <TagFilterDialog open={tagFilterOpen} onOpenChange={setTagFilterOpen} />
      <BackupArchiveDialog
        open={backupOpen}
        onOpenChange={setBackupOpen}
        onRestored={() => {
          void queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
          void queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
        }}
      />
    </div>
  )
}

function CreatorPostsPane({
  favorite,
  trackingEnabled,
  trackingPaused,
  trackingPausedReason,
  tracked,
  intervalHours,
  nextRunAt,
  cycleActive,
  trackingBusy,
  onToggleTrack,
  onUnfollow,
  onRebound,
  onGoPublish,
}: {
  favorite: CreatorFavorite
  trackingEnabled: boolean
  trackingPaused: boolean
  trackingPausedReason: AutoTrackingPauseReason | null
  tracked: boolean
  intervalHours: number
  nextRunAt: number
  cycleActive: boolean
  trackingBusy: boolean
  onToggleTrack: () => void
  /** 详情里的「已关注」按钮：在收藏页它就是「取消关注这个创作者」 */
  onUnfollow: () => void
  onRebound?: (updated: CreatorFavorite) => void
  onGoPublish?: () => void
}) {
  const { t, i18n } = useTranslation('favorites')
  const { t: tc } = useTranslation()
  const queryClient = useQueryClient()
  const config = useCrawlerStore((state) => state.config)
  const platformInputs = useCrawlerStore((state) => state.platformInputs)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)
  const switchPlatform = useCrawlerStore((state) => state.switchPlatform)
  // 收藏页发起的采集固定走抖音，忙闲判定只看抖音这一路的运行状态
  const dyRun = useCrawlerStore((state) => state.runs['dy'])
  const crawlerStatus = dyRun?.status ?? 'idle'
  const progress = dyRun?.progress ?? null
  const { data: options } = useConfigOptions()
  const { data: authList } = usePlatformAuthList()
  const { mutate: startCrawler, isPending: starting } = useStartCrawler()
  const [pageIndex, setPageIndex] = useState(0)
  // 进页面先看本地「已采集」，作品列表要真读抖音，点开页签才发请求
  const [view, setView] = useState<PaneView>('collected')
  const [collectedPage, setCollectedPage] = useState(0)
  const [detail, setDetail] = useState<NoteRecord | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<NoteRecord | null>(null)
  // 链接下载的成品挂在下载任务上，删除走下载任务而不是整理记录
  const [deleteDownload, setDeleteDownload] = useState<CollectedCreatorPost | null>(null)
  // 详情底部操作栏：水印抽屉与会话内的失败原因（不用提示条）
  const [watermarkTarget, setWatermarkTarget] = useState<WatermarkTarget | null>(null)
  const [watermarkOpen, setWatermarkOpen] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [refreshingCover, setRefreshingCover] = useState(false)
  const [openingId, setOpeningId] = useState<string | null>(null)
  const [collecting, setCollecting] = useState<CollectAction | null>(null)
  const [selectMode, setSelectMode] = useState(false)
  const [selectedPosts, setSelectedPosts] = useState<Set<string>>(new Set())
  const [collectOpen, setCollectOpen] = useState(false)
  const [collectMode, setCollectMode] = useState<CollectAction>('latest')
  const [collectNotes, setCollectNotes] = useState<number | null>(null)
  const [collectComments, setCollectComments] = useState<number | null>(null)
  const [rebindOpen, setRebindOpen] = useState(false)
  const supported = favorite.platform === 'dy'

  const {
    data: postsData,
    isLoading,
    isError,
    isFetching,
    error,
    refetch,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useInfiniteQuery({
    queryKey: ['creatorPosts', favorite.platform, favorite.creator_id],
    queryFn: async ({ pageParam }) => {
      const { data } = await crawlerApi.getCreatorPosts(
        favorite.platform,
        favorite.creator_id,
        pageParam,
      )
      return data
    },
    initialPageParam: '',
    getNextPageParam: (lastPage) =>
      lastPage.has_more && lastPage.cursor ? lastPage.cursor : undefined,
    // 作品列表是一次真实的平台读取，默认停在「已采集」时不碰它
    enabled: supported && view === 'posts',
    retry: false,
    staleTime: 60000,
    refetchOnWindowFocus: false,
  })

  const posts = useMemo(() => mergeCreatorPosts(postsData?.pages), [postsData])

  const creatorHash =
    favorite.creator_hash || (postsData?.pages[0]?.creator_hash ?? '')
  // Only the first batch carries it; 0 means the profile call was refused.
  const awemeCount = postsData?.pages[0]?.aweme_count ?? 0
  const fetchedAccountStatus = postsData?.pages[0]?.account_status ?? ''
  const effectiveAccountStatus = fetchedAccountStatus || favorite.account_status || ''

  useEffect(() => {
    if (
      (fetchedAccountStatus === 'deactivated' || fetchedAccountStatus === 'private') &&
      fetchedAccountStatus !== favorite.account_status
    ) {
      void queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
    }
  }, [fetchedAccountStatus, favorite.account_status, queryClient])
  const {
    data: collectedData,
    isLoading: collectedLoading,
    isError: collectedIsError,
    error: collectedError,
    isFetching: collectedFetching,
    refetch: refetchCollected,
  } = useQuery({
    // 按页取：作品多的创作者有 200–300 条，不再一次性把全部作品和封面扫完再传回来。
    queryKey: [
      'creatorCollected',
      favorite.platform,
      favorite.creator_id,
      creatorHash,
      collectedPage,
    ],
    queryFn: async () => {
      const { data } = await creatorApi.collectedPosts(
        favorite.platform,
        favorite.creator_id,
        creatorHash,
        collectedPage + 1,
        PAGE_SIZE,
      )
      return data
    },
    enabled: supported,
    retry: false,
    // 已采集列表按创作者 + 页缓存：切回来先用缓存，30 秒过期或数据变更
    // （追更、采集、删除后的 invalidate）再重新拉。
    staleTime: 30000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
  })

  const collectedItems = useMemo(() => collectedData?.items ?? [], [collectedData])
  const collectedUnavailable =
    isAxiosError(collectedError) && collectedError.response?.status === 409
  const collectedIds = useMemo(
    () => new Set(collectedData?.ids ?? collectedItems.map((item) => item.id)),
    [collectedData, collectedItems],
  )
  const collectedTotal = collectedData?.total ?? 0

  const loadedPageCount = Math.max(1, Math.ceil(posts.length / PAGE_SIZE))
  // The platform reports the public total before every page is loaded; show
  // those pages in the pager so the last one is one click away.
  const publicPageCount = awemeCount > 0 ? Math.ceil(awemeCount / PAGE_SIZE) : 0
  const totalPages = hasNextPage
    ? Math.max(loadedPageCount, publicPageCount)
    : loadedPageCount
  const viewedPage = Math.min(pageIndex, totalPages - 1)
  const pagePosts = posts.slice(viewedPage * PAGE_SIZE, (viewedPage + 1) * PAGE_SIZE)
  const pageSelectableIds = pagePosts
    .filter((post) => !collectedIds.has(post.id))
    .map((post) => post.id)
  const pageAllSelected =
    pageSelectableIds.length > 0 &&
    pageSelectableIds.every((id) => selectedPosts.has(id))
  const errorInfo = isError && posts.length === 0 ? postsError(error, t) : null
  const homepage = profileUrl(favorite)

  const collectedPageCount = Math.max(1, Math.ceil(collectedTotal / PAGE_SIZE))
  const safeCollectedPage = Math.min(collectedPage, collectedPageCount - 1)
  // 服务端已按页返回，前端不再从全量列表里切片。
  const collectedPageItems = collectedItems

  useEffect(() => {
    // 删除 / 重新采集后总数变少时，把停在已不存在页的页码收回来。
    // 请求切页期间 collectedData 为空，此时不能把页码重置。
    if (!collectedData) return
    const pageCount = Math.max(1, Math.ceil((collectedData.total ?? 0) / PAGE_SIZE))
    if (collectedPage > pageCount - 1) setCollectedPage(pageCount - 1)
  }, [collectedData, collectedPage])

  useEffect(() => {
    setSelectMode(false)
    setSelectedPosts(new Set())
    // 换创作者时回到第一页，避免把上一位的页码带过去先请求一个不存在的页。
    setCollectedPage(0)
  }, [favorite.platform, favorite.creator_id])

  useEffect(() => {
    if (view !== 'posts') setSelectMode(false)
  }, [view])

  useEffect(() => {
    setSelectedPosts((prev) => {
      if (prev.size === 0) return prev
      const next = new Set([...prev].filter((id) => !collectedIds.has(id)))
      return next.size === prev.size ? prev : next
    })
  }, [collectedIds])

  const togglePostSelection = (id: string) => {
    setSelectedPosts((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const togglePageSelection = () => {
    setSelectedPosts((prev) => {
      const next = new Set(prev)
      for (const id of pageSelectableIds) {
        if (pageAllSelected) next.delete(id)
        else next.add(id)
      }
      return next
    })
  }

  const handleOpenLocalNote = async (id: string) => {
    if (openingId !== null) return
    setOpeningId(id)
    try {
      const { data } = await dataApi.getRecords({
        kind: 'note',
        platform: favorite.platform,
        note_id: id,
        page: 1,
        page_size: 1,
      })
      const note = data.items[0] as NoteRecord | undefined
      if (!note) {
        // 链接下载的成品没有整理记录，详情直接用本地文件撑起来
        const item = collectedItems.find((entry) => entry.id === id)
        if (item?.local_video && item.source_file.startsWith('download:')) {
          setDetail({
            ...collectedNote(item, favorite.platform),
            local_media: {
              video: {
                path: item.local_path || '',
                url: item.local_video,
                download_url: item.local_download,
                size: item.video_bytes,
                mime: 'video/mp4',
              },
              cover: item.cover ? { path: '', url: item.cover } : undefined,
            },
          })
          return
        }
        toast.error(t('collected.openFailed'))
        return
      }
      setDetail(note)
    } catch {
      toast.error(t('collected.openFailed'))
    } finally {
      setOpeningId(null)
    }
  }
  // 详情里能打开的本地文件：视频优先，其次图文第一张，最后封面
  const detailVideoPath = detail?.local_media?.video?.path || ''
  const detailLocalPath =
    detail?.local_media?.video?.path ||
    detail?.local_media?.images?.[0]?.path ||
    detail?.local_media?.cover?.path ||
    ''

  const handleRevealDetail = async () => {
    if (!detailLocalPath) return
    setDetailError(null)
    try {
      await libraryApi.reveal(revealPathOf(detailLocalPath))
    } catch (error) {
      // 就地反馈：原因贴在底部按钮组下面
      setDetailError(getApiErrorMessage(error) || t('collected.openFailed'))
    }
  }

  const handleWatermarkDetail = () => {
    if (!detailLocalPath) return
    setDetailError(null)
    setWatermarkTarget({ source_kind: 'material', source_ref: detailLocalPath })
    setWatermarkOpen(true)
  }

  // 只重采这一条作品的封面；视频和已产出的字幕/音频都不动
  const handleRefreshDetailCover = async () => {
    if (!detail || refreshingCover) return
    setDetailError(null)
    setRefreshingCover(true)
    try {
      await libraryApi.refreshCover({ platform: detail.platform, note_id: detail.id })
      toast.success(t('collected.coverRefreshed', { defaultValue: '封面已重新采集' }))
      void queryClient.invalidateQueries({
        queryKey: ['creatorCollected', favorite.platform, favorite.creator_id],
      })
      void queryClient.invalidateQueries({
        queryKey: ['creatorPosts', favorite.platform, favorite.creator_id],
      })
      void queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    } catch (error) {
      setDetailError(getApiErrorMessage(error) || t('collected.coverRefreshFailed'))
    } finally {
      setRefreshingCover(false)
    }
  }

  const handleCollectedDeleted = () => {
    if (detail && deleteTarget && detail.id === deleteTarget.id) setDetail(null)
    void queryClient.invalidateQueries({
      queryKey: ['creatorCollected', favorite.platform, favorite.creator_id],
    })
    void queryClient.invalidateQueries({ queryKey: ['dataSummary'] })
    void queryClient.invalidateQueries({ queryKey: ['dataRuns'] })
    void queryClient.invalidateQueries({ queryKey: ['records'] })
    void queryClient.invalidateQueries({ queryKey: ['dataFiles'] })
    void queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
  }
  const notesLimit = config.max_notes_count ?? options?.limits.max_notes_count ?? 15
  const commentsLimit = config.max_comments_count ?? options?.limits.max_comments_count ?? 10
  const crawlerBusy = crawlerStatus === 'running' || crawlerStatus === 'stopping'
  // Detail runs carry their target ids, so the in-progress badge survives
  // leaving and re-entering this pane (or reloading) while the crawl runs.
  const collectingIds = useMemo(() => {
    if (!crawlerBusy) return new Set<string>()
    const runPlatform = progress?.platform ?? config.platform
    const runType = progress?.crawler_type ?? config.crawler_type
    if (runPlatform !== favorite.platform || runType !== 'detail') {
      return new Set<string>()
    }
    const ids = progress?.queries?.length
      ? progress.queries
      : config.specified_ids.split(/[,，\n]+/)
    return new Set(ids.map((id) => id.trim()).filter(Boolean))
  }, [
    crawlerBusy,
    progress,
    config.platform,
    config.crawler_type,
    config.specified_ids,
    favorite.platform,
  ])
  const collectBusy = crawlerBusy || starting
  // 分页后当前页不再包含全部作品，边界必须用接口返回的全量最早/最晚时间。
  const newestBoundary = collectedData?.newest_published_at ?? 0
  const oldestBoundary = collectedData?.oldest_published_at ?? 0
  const collectModes: CollectAction[] = []
  if (newestBoundary > 0) collectModes.push('newer')
  if (oldestBoundary > 0) collectModes.push('older')
  if (collectModes.length === 0) collectModes.push('latest')
  collectModes.push('all')
  const activeCollectMode = collectModes.includes(collectMode)
    ? collectMode
    : collectModes[0]
  const allWorks = activeCollectMode === 'all'
  const collectNotesInvalid = !allWorks && (collectNotes === null || collectNotes < 1)
  const collectCommentsInvalid = collectComments === null || collectComments < 0
  const commentsEnabled = (collectComments ?? 0) > 0
  const collectModeBoundary =
    activeCollectMode === 'newer'
      ? newestBoundary
      : activeCollectMode === 'older'
        ? oldestBoundary
        : activeCollectMode === 'latest'
          ? 1
          : 0
  const collectCanStart =
    !collectNotesInvalid &&
    !collectCommentsInvalid &&
    (allWorks || collectModeBoundary > 0) &&
    !collectBusy
  const noBoundaryReason =
    collectedTotal === 0 ? t('collect.noLocal') : t('collect.noBoundary')

  const dyLogin = () => {
    const dyCookies =
      config.platform === 'dy' ? config.cookies : platformInputs.dy?.cookies ?? ''
    const hasDyCookies = dyCookies.trim().length > 0
    // 平台配置里存过抖音 Cookie 就复用；用户为抖音明确选了扫码则不替换
    const dyAuthConfigured = Boolean(
      authList?.find((item) => item.platform === 'dy')?.configured,
    )
    const explicitDyLogin =
      config.platform === 'dy' ? config.login_type : platformInputs.dy?.login_type
    const loginType = hasDyCookies
      ? 'cookie'
      : explicitDyLogin === 'qrcode'
        ? 'qrcode'
        : dyAuthConfigured
          ? 'cookie'
          : 'qrcode'
    return { dyCookies, loginType }
  }

  const openCollect = () => {
    setCollectMode(newestBoundary > 0 ? 'newer' : 'latest')
    setCollectNotes(notesLimit)
    setCollectComments(config.enable_comments ? commentsLimit : 0)
    setCollectOpen(true)
  }

  const handleCollect = () => {
    if (!collectCanStart) return
    const boundary =
      activeCollectMode === 'newer'
        ? newestBoundary
        : activeCollectMode === 'older'
          ? oldestBoundary
          : 0
    const boundaryId =
      activeCollectMode === 'newer'
        ? collectedData?.newest_published_id ?? ''
        : activeCollectMode === 'older'
          ? collectedData?.oldest_published_id ?? ''
          : ''

    // 登录与运行选项按抖音平台取：登录方式/Cookie 走 dyLogin，窗口与保存格式取平台设置里存的值
    const { dyCookies, loginType } = dyLogin()
    const dyOptions = getPlatformRunOptions('dy')
    const runConfig: CrawlerConfig = {
      ...config,
      platform: 'dy',
      login_type: loginType,
      headless: dyOptions.headless,
      save_option: dyOptions.save_option,
      crawler_type: 'creator',
      keywords: '',
      specified_ids: '',
      creator_ids: favorite.creator_id,
      creator_scope: allWorks ? 'all' : 'latest',
      creator_since_date: '',
      creator_resume:
        activeCollectMode === 'newer' || activeCollectMode === 'older'
          ? activeCollectMode
          : 'none',
      creator_boundary: boundary,
      creator_boundary_id: boundaryId,
      creator_totals:
        allWorks && awemeCount > 0 ? { [favorite.creator_id]: awemeCount } : {},
      creator_skip_collected: allWorks,
      start_page: 1,
      cookies: dyCookies,
      enable_comments: commentsEnabled,
      enable_sub_comments: commentsEnabled ? config.enable_sub_comments : false,
      max_notes_count: collectNotes ?? notesLimit,
      max_comments_count:
        collectComments && collectComments > 0 ? collectComments : commentsLimit,
    }

    // Mirror the selection on the crawl page so its run panel validates and
    // reports this exact run. The skip flag stays local to this run: picking
    // "all" on the crawl page itself keeps its re-collect-everything meaning.
    switchPlatform('dy')
    updateConfig({ ...runConfig, creator_skip_collected: false })
    setCollecting(activeCollectMode)
    setCollectOpen(false)
    // 就地反馈：按钮态 + 完成后自动刷新已采集数据，不再跳去采集页
    startCrawler(runConfig, { onSettled: () => setCollecting(null) })
  }

  const startDetailCollect = (ids: string[]) => {
    const { dyCookies, loginType } = dyLogin()
    const dyOptions = getPlatformRunOptions('dy')
    const runConfig: CrawlerConfig = {
      ...config,
      platform: 'dy',
      login_type: loginType,
      headless: dyOptions.headless,
      save_option: dyOptions.save_option,
      crawler_type: 'detail',
      keywords: '',
      specified_ids: ids.join(','),
      creator_ids: '',
      creator_scope: 'latest',
      creator_since_date: '',
      creator_resume: 'none',
      creator_boundary: 0,
      creator_boundary_id: '',
      creator_totals: {},
      creator_skip_collected: false,
      start_page: 1,
      cookies: dyCookies,
      max_notes_count: notesLimit,
      max_comments_count: commentsLimit,
    }
    switchPlatform('dy')
    updateConfig(runConfig)
    startCrawler(runConfig)
  }

  const handleCollectPost = (post: CreatorPost) => {
    if (collectBusy) return
    startDetailCollect([post.id])
  }

  const handleCollectSelected = () => {
    if (collectBusy || selectedPosts.size === 0) return
    startDetailCollect([...selectedPosts])
  }

  const previousStatus = useRef(crawlerStatus)
  useEffect(() => {
    if (previousStatus.current !== 'idle' && crawlerStatus === 'idle') {
      void queryClient.invalidateQueries({
        queryKey: ['creatorCollected', favorite.platform, favorite.creator_id],
      })
    }
    previousStatus.current = crawlerStatus
  }, [crawlerStatus, queryClient, favorite.platform, favorite.creator_id])

  const handleSelectPage = async (target: number) => {
    if (isFetchingNextPage) return
    if (target <= loadedPageCount) {
      setPageIndex(target - 1)
      return
    }
    try {
      let data = postsData
      let more = hasNextPage
      while (
        more &&
        Math.ceil(mergeCreatorPosts(data?.pages).length / PAGE_SIZE) < target
      ) {
        const before = data?.pages.length ?? 0
        const result = await fetchNextPage()
        if (!result.data || result.data.pages.length === before) break
        data = result.data
        more = result.hasNextPage
      }
      const available = Math.max(
        1,
        Math.ceil(mergeCreatorPosts(data?.pages).length / PAGE_SIZE),
      )
      setPageIndex(Math.min(target - 1, available - 1))
    } catch {
      toast.error(t('posts.error'))
    }
  }

  return (
    <section className="panel overflow-hidden">
      <header className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3 sm:px-5">
        {favorite.avatar ? (
          <img
            src={favorite.avatar}
            alt=""
            referrerPolicy="no-referrer"
            className="h-9 w-9 flex-shrink-0 rounded-full border border-line object-cover"
          />
        ) : (
          <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full border border-line bg-app-surface-3 text-[13px] font-medium text-ink-muted">
            {(creatorName(favorite) || '?').slice(0, 1)}
          </span>
        )}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-[14px] font-semibold tracking-tight text-ink">
              {creatorName(favorite)}
            </h2>
            <span className="flex-shrink-0 rounded border border-line bg-app-surface-2 px-1.5 py-0.5 text-[10px] text-ink-muted">
              {tc(`platform.${favorite.platform}`)}
            </span>
            {effectiveAccountStatus === 'deactivated' && (
              <span className="flex-shrink-0 rounded bg-bad-soft px-1.5 py-0.5 text-[10px] font-medium text-bad">
                已注销
              </span>
            )}
            {effectiveAccountStatus === 'private' && (
              <span className="flex-shrink-0 rounded bg-warn-soft px-1.5 py-0.5 text-[10px] font-medium text-warn">
                私密
              </span>
            )}
            {awemeCount > 0 ? (
              <span
                className="ml-1 flex-shrink-0 text-[11px] text-ink-faint"
                title={t('posts.totalHint')}
              >
                {t('posts.platformTotal', { total: formatNumber(awemeCount, i18n.language) })}
              </span>
            ) : null}
          </div>
          <p className="mt-0.5 flex items-center gap-1.5 truncate font-mono text-[10.5px] text-ink-faint">
            <span className="truncate">{favorite.creator_id}</span>
            {(favorite.legacy_creator_ids?.length ?? 0) > 0 && (
              <span className="flex-shrink-0 rounded bg-app-surface-2 px-1.5 py-px font-sans text-[10px] text-ink-muted">
                已关联 {favorite.legacy_creator_ids?.length} 个旧号
              </span>
            )}
          </p>
        </div>
        <div
          role="group"
          aria-label={t('view.label')}
          className="flex flex-shrink-0 items-center gap-0.5 rounded-lg bg-app-surface-3 p-0.5"
        >
          {(['posts', 'collected'] as PaneView[]).map((option) => {
            const active = view === option
            const label =
              option === 'posts'
                ? t('view.posts')
                : collectedData
                  ? t('view.collectedCount', { count: collectedTotal })
                  : t('view.collected')
            return (
              <button
                key={option}
                type="button"
                aria-pressed={active}
                onClick={() => setView(option)}
                className={cn(
                  'h-6 rounded-md px-2.5 text-[11px] transition-colors',
                  active
                    ? 'bg-app-surface font-medium text-ink shadow-card'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {label}
              </button>
            )
          })}
        </div>
        <div className="flex flex-shrink-0 items-center gap-1.5">
          {supported && view === 'posts' && posts.length > 0 && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-pressed={selectMode}
              className={cn(
                'h-7 gap-1 px-2 text-[11px] [&_svg]:size-3',
                selectMode && 'border-ink text-ink',
              )}
              onClick={() => {
                setSelectMode((on) => !on)
                setSelectedPosts(new Set())
              }}
            >
              <Check />
              {selectMode ? t('posts.selectCancel') : t('posts.select')}
            </Button>
          )}
          {supported && !selectMode && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              disabled={collectBusy}
              title={crawlerBusy ? t('collect.running') : t('collect.openHint')}
              onClick={openCollect}
            >
              {collecting !== null ? <Loader2 className="animate-spin" /> : <Download />}
              {t('collect.button')}
            </Button>
          )}
          {supported && !selectMode && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
              onClick={() => setRebindOpen(true)}
            >
              <Link2 />
              衔接新号
            </Button>
          )}
          {homepage && (
            <a
              href={homepage}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex flex-shrink-0 items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
            >
              {t('posts.openProfile')}
              <ArrowUpRight className="h-3 w-3" />
            </a>
          )}
        </div>
      </header>

      {trackingEnabled && (
        <div className="flex flex-wrap items-center gap-2 border-b border-line bg-app-surface-2 px-4 py-1.5 text-[10.5px] text-ink-faint sm:px-5">
          <span
            className={cn(
              'h-1.5 w-1.5 rounded-full',
              trackingPaused ? 'bg-warn' : tracked ? 'bg-good' : 'bg-ink-faint',
            )}
          />
          {tracked ? (
            <>
              <b className="font-medium text-ink-secondary">
                {trackingPaused
                  ? t('tracking.detail.paused')
                  : t('tracking.detail.tracked')}
              </b>
              <span>{t('tracking.detail.interval', { hours: intervalHours })}</span>
              <span>·</span>
              <span>
                {trackingPaused
                  ? trackingPausedReason === 'risk_control'
                    ? t('tracking.detail.pausedRiskHint')
                    : t('tracking.detail.pausedHint')
                  : cycleActive
                    ? t('tracking.detail.inCycle')
                    : nextRunAt > 0
                      ? t('tracking.detail.next', {
                          time: nextRunText(nextRunAt, i18n.language),
                        })
                      : '—'}
              </span>
              <button
                type="button"
                disabled={trackingBusy}
                onClick={onToggleTrack}
                className="ml-auto text-[10.5px] text-ink-muted underline-offset-2 transition-colors hover:text-bad hover:underline disabled:opacity-40"
              >
                {trackingBusy ? t('tracking.detail.busy') : t('tracking.detail.stop')}
              </button>
            </>
          ) : (
            <>
              <b className="font-medium text-ink-secondary">
                {t('tracking.detail.untracked')}
              </b>
              <span>{t('tracking.detail.untrackedHint')}</span>
              <button
                type="button"
                disabled={trackingBusy}
                onClick={onToggleTrack}
                className="ml-auto text-[10.5px] text-ink-muted underline-offset-2 transition-colors hover:text-ink hover:underline disabled:opacity-40"
              >
                {trackingBusy ? t('tracking.detail.busy') : t('tracking.detail.add')}
              </button>
            </>
          )}
        </div>
      )}

      {effectiveAccountStatus === 'deactivated' && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-bad/20 bg-bad-soft px-4 py-2 text-[11.5px] text-bad sm:px-5">
          <span>检测到该账号已在抖音注销或清空作品，本地已采集作品已安全保留。</span>
          <button
            type="button"
            onClick={() => setRebindOpen(true)}
            className="shrink-0 font-semibold underline underline-offset-2"
          >
            立即衔接新号
          </button>
        </div>
      )}
      {!supported ? (
        <div className="flex h-[220px] items-center justify-center px-4 text-center text-[12px] text-ink-muted">
          {t('posts.unsupported')}
        </div>
      ) : view === 'posts' ? (
        isLoading || (!postsData && !isError) ? (
          <div className="flex h-[280px] items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('posts.loading')}
          </div>
        ) : errorInfo ? (
          <div className="px-4 py-8 text-center sm:px-5">
            <p className="text-[12.5px] font-medium text-ink">{errorInfo.title}</p>
            {errorInfo.detail && (
              <p className="mx-auto mt-1 max-w-lg break-words text-[11px] leading-[1.6] text-ink-muted">
                {errorInfo.detail}
              </p>
            )}
            <Button
              variant="outline"
              size="sm"
              className="mt-3"
              disabled={isFetching}
              onClick={() => refetch()}
            >
              <RotateCw className={cn(isFetching && 'animate-spin')} />
              {t('posts.retry')}
            </Button>
          </div>
        ) : posts.length === 0 ? (
          <div className="flex h-[220px] flex-col items-center justify-center gap-2.5 px-4 text-center text-[12px] text-ink-muted">
            <span>{t('posts.empty')}</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 gap-1.5 px-2.5 text-[11.5px] [&_svg]:size-3.5"
              onClick={() => setRebindOpen(true)}
            >
              <Link2 />
              账号已换号或注销？衔接新账号
            </Button>
          </div>
        ) : (
          <>
            {crawlerBusy && collectingIds.size === 0 && (
              <div className="flex items-center gap-1.5 border-b border-line bg-app-surface-2 px-4 py-2 text-[11.5px] text-ink-muted sm:px-5">
                <span className="h-1.5 w-1.5 flex-shrink-0 rounded-full bg-good animate-pulse-soft" />
                {t('posts.busyNotice')}
              </div>
            )}
            {selectMode && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-line bg-app-surface-2 px-4 py-2 sm:px-5">
                <button
                  type="button"
                  disabled={pageSelectableIds.length === 0}
                  onClick={togglePageSelection}
                  className="text-[11.5px] text-ink-secondary transition-colors hover:text-ink disabled:cursor-not-allowed disabled:text-ink-faint"
                >
                  {pageAllSelected
                    ? t('posts.selectNonePage')
                    : t('posts.selectAllPage')}
                </button>
                <span className="text-[11px] text-ink-faint">
                  {t('posts.selectedCount', { count: selectedPosts.size })}
                </span>
                <Button
                  type="button"
                  size="sm"
                  className="ml-auto h-7 px-2.5 text-[11px]"
                  disabled={selectedPosts.size === 0 || collectBusy}
                  title={collectBusy ? t('collect.running') : undefined}
                  onClick={handleCollectSelected}
                >
                  {starting ? <Loader2 className="animate-spin" /> : <Download />}
                  {t('posts.collectSelected', { count: selectedPosts.size })}
                </Button>
              </div>
            )}
            <div className="grid grid-cols-2 gap-2.5 p-4 sm:grid-cols-3 sm:p-5">
              {pagePosts.map((post) => {
                const isCollected = collectedIds.has(post.id)
                const isCollecting = collectingIds.has(post.id)
                const isSelected = selectMode && selectedPosts.has(post.id)
                const card = (
                  <>
                    <span className="relative block aspect-video bg-app-surface-3">
                      {post.cover ? (
                        <img
                          src={post.cover}
                          alt=""
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <span className="flex h-full items-center justify-center text-ink-faint">
                          <ListVideo className="h-5 w-5" />
                        </span>
                      )}
                      {isCollecting ? (
                        <span className="absolute right-1.5 top-1.5 inline-flex items-center gap-0.5 rounded border border-line bg-app-surface/90 px-1 py-0.5 text-[9.5px] font-medium text-ink-secondary">
                          <Loader2 className="h-2.5 w-2.5 animate-spin" />
                          {t('posts.collecting')}
                        </span>
                      ) : isCollected ? (
                        <span className="absolute right-1.5 top-1.5 inline-flex items-center gap-0.5 rounded border border-line bg-app-surface/90 px-1 py-0.5 text-[9.5px] font-medium text-ink-secondary">
                          <Check className="h-2.5 w-2.5" />
                          {t('posts.collectedBadge')}
                        </span>
                      ) : selectMode ? null : (
                        <span className="absolute right-1.5 top-1.5 inline-flex items-center gap-0.5 rounded border border-line bg-app-surface/90 px-1 py-0.5 text-[9.5px] font-medium text-ink-muted">
                          <Download className="h-2.5 w-2.5" />
                          {t('posts.collectBadge')}
                        </span>
                      )}
                      {selectMode && !isCollected && (
                        <span
                          className={cn(
                            'absolute left-1.5 top-1.5 flex h-4 w-4 items-center justify-center rounded-[5px] border transition-colors',
                            isSelected
                              ? 'border-ink bg-ink text-app-surface'
                              : 'border-white/80 bg-black/25 text-transparent',
                          )}
                        >
                          <Check className="h-3 w-3" />
                        </span>
                      )}
                    </span>
                    <span className="block px-2.5 py-2">
                      <span className="line-clamp-2 min-h-[2.6em] whitespace-normal break-words text-[12px] font-medium leading-[1.3] text-ink">
                        {post.title}
                      </span>
                      <span className="mt-1 flex items-center gap-2 pr-6 text-[10.5px] text-ink-faint">
                        <span className="inline-flex items-center gap-0.5">
                          <Heart className="h-3 w-3" />
                          {formatCompactNumber(post.likes, i18n.language)}
                        </span>
                        {post.published_at > 0 && (
                          <span>{postDate(post.published_at, i18n.language)}</span>
                        )}
                      </span>
                    </span>
                  </>
                )

                if (isCollected) {
                  return (
                    <div
                      key={post.id}
                      className="relative overflow-hidden rounded-lg border border-line bg-app-surface transition-colors hover:border-line-strong"
                    >
                      <button
                        type="button"
                        onClick={() => void handleOpenLocalNote(post.id)}
                        disabled={openingId !== null}
                        title={t('collected.open')}
                        aria-label={`${t('collected.open')}：${post.title || post.id}`}
                        className="block w-full text-left disabled:cursor-not-allowed"
                      >
                        {card}
                      </button>
                      {post.url && (
                        <a
                          href={post.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          title={t('posts.openPost')}
                          aria-label={t('posts.openPost')}
                          className="absolute bottom-1.5 right-2 inline-flex h-5 w-5 items-center justify-center rounded bg-app-surface/90 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                        >
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>
                  )
                }

                return (
                  <div
                    key={post.id}
                    className={cn(
                      'relative overflow-hidden rounded-lg border bg-app-surface transition-colors',
                      isSelected
                        ? 'border-ink'
                        : 'border-line hover:border-line-strong',
                    )}
                  >
                    <button
                      type="button"
                      disabled={!selectMode && collectBusy}
                      aria-pressed={selectMode ? isSelected : undefined}
                      onClick={() =>
                        selectMode ? togglePostSelection(post.id) : handleCollectPost(post)
                      }
                      title={
                        selectMode
                          ? t('posts.selectHint')
                          : collectBusy
                            ? t('collect.running')
                            : t('posts.collectHint')
                      }
                      aria-label={`${selectMode ? t('posts.select') : t('posts.collectBadge')}：${post.title || post.id}`}
                      className="block w-full cursor-pointer text-left disabled:cursor-not-allowed"
                    >
                      {card}
                    </button>
                    {post.url && (
                      <a
                        href={post.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        title={t('posts.openPost')}
                        aria-label={t('posts.openPost')}
                        className="absolute bottom-1.5 right-2 inline-flex h-5 w-5 items-center justify-center rounded bg-app-surface/90 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                      >
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>
                )
              })}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5 sm:px-5">
              <span className="text-[11px] text-ink-faint">
                {isFetchingNextPage ? (
                  <span className="inline-flex items-center gap-1">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    {t('posts.loading')}
                  </span>
                ) : (
                  t('posts.loaded', { count: posts.length })
                )}
              </span>
              <Pagination
                page={viewedPage + 1}
                pageCount={totalPages}
                onPageChange={(next) => void handleSelectPage(next)}
                disabled={isFetchingNextPage}
              />
            </div>
          </>
        )
      ) : collectedLoading ? (
        <div className="flex h-[280px] items-center justify-center gap-2 text-[12px] text-ink-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t('collected.loading')}
        </div>
      ) : collectedIsError ? (
        <div className="px-4 py-8 text-center sm:px-5">
          <p className="text-[12.5px] font-medium text-ink">
            {collectedUnavailable ? t('collected.unavailable') : t('collected.error')}
          </p>
          {collectedUnavailable && (
            <p className="mx-auto mt-1 max-w-md text-[11px] leading-[1.6] text-ink-muted">
              {t('collected.unavailableHint')}
            </p>
          )}
          <div className="mt-3 flex items-center justify-center gap-2">
            {collectedUnavailable ? (
              <Button size="sm" onClick={() => setView('posts')}>
                <ListVideo />
                {t('collected.loadPosts')}
              </Button>
            ) : (
              <Button
                variant="outline"
                size="sm"
                disabled={collectedFetching}
                onClick={() => refetchCollected()}
              >
                <RotateCw className={cn(collectedFetching && 'animate-spin')} />
                {t('collected.retry')}
              </Button>
            )}
          </div>
        </div>
      ) : collectedTotal === 0 ? (
        <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
          <p className="text-[12.5px] font-medium text-ink">{t('collected.empty')}</p>
          <p className="mt-1 max-w-sm text-[11px] leading-[1.6] text-ink-muted">
            {t('collected.emptyHint')}
          </p>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2.5 p-4 sm:grid-cols-3 sm:p-5">
            {collectedPageItems.map((item) => {
              const playable = !!item.local_video
              return (
                <div
                  key={item.id}
                  className="relative overflow-hidden rounded-lg border border-line bg-app-surface transition-colors hover:border-line-strong"
                >
                  <button
                    type="button"
                    onClick={() => void handleOpenLocalNote(item.id)}
                    disabled={openingId !== null}
                    title={t('collected.open')}
                    aria-label={`${t('collected.open')}：${item.title || item.id}`}
                    className="block w-full text-left disabled:cursor-not-allowed"
                  >
                    <span className="relative block aspect-video bg-app-surface-3">
                      <CollectedCover cover={item.cover} />
                      {playable && (
                        <span
                          className="pointer-events-none absolute left-1.5 top-1.5 inline-flex items-center gap-0.5 rounded border border-line bg-app-surface/90 px-1 py-0.5 text-[9.5px] font-medium text-ink-secondary"
                          title={formatBytes(item.video_bytes)}
                        >
                          <Play className="h-2.5 w-2.5" />
                          {t('collected.localVideo')}
                        </span>
                      )}
                      {openingId === item.id && (
                        <span className="absolute inset-0 flex items-center justify-center bg-app-surface/60">
                          <Loader2 className="h-4 w-4 animate-spin text-ink-muted" />
                        </span>
                      )}
                    </span>
                    <span className="block px-2.5 py-2">
                      <span className="line-clamp-2 min-h-[2.6em] whitespace-normal break-words text-[12px] font-medium leading-[1.3] text-ink">
                        {item.title}
                      </span>
                      <span className="mt-1 flex items-center gap-2 text-[10.5px] text-ink-faint">
                        <span className="inline-flex items-center gap-0.5">
                          <Heart className="h-3 w-3" />
                          {formatCompactNumber(item.likes, i18n.language)}
                        </span>
                        {(item.published_at ?? 0) > 0 && (
                          <span>{postDate(item.published_at ?? 0, i18n.language)}</span>
                        )}
                      </span>
                    </span>
                  </button>
                  {item.source_file.startsWith('download:') ? (
                    // 链接下载的成品没有整理记录，删除要落到下载任务上（连本地文件一起删）
                    <button
                      type="button"
                      onClick={() => setDeleteDownload(item)}
                      title={t('collected.deleteDownloaded')}
                      aria-label={`${t('collected.deleteDownloaded')}：${item.title || item.id}`}
                      className="absolute right-1.5 top-1.5 inline-flex h-6 w-6 items-center justify-center rounded border border-line bg-app-surface/90 text-ink-faint transition-colors hover:bg-bad-soft hover:text-bad"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={crawlerBusy}
                      onClick={() => setDeleteTarget(collectedNote(item, favorite.platform))}
                      title={crawlerBusy ? t('collected.deleteBusy') : t('collected.delete')}
                      aria-label={`${t('collected.delete')}：${item.title || item.id}`}
                      className="absolute right-1.5 top-1.5 inline-flex h-6 w-6 items-center justify-center rounded border border-line bg-app-surface/90 text-ink-faint transition-colors hover:bg-bad-soft hover:text-bad disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              )
            })}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5 sm:px-5">
            <span className="text-[11px] text-ink-faint">
              {t('collected.loaded', { count: collectedTotal })}
            </span>
            <Pagination
              page={safeCollectedPage + 1}
              pageCount={collectedPageCount}
              onPageChange={(next) => setCollectedPage(next - 1)}
            />
          </div>
        </>
      )}

      <Dialog open={collectOpen} onOpenChange={(open) => !open && setCollectOpen(false)}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>
              {t('collect.dialogTitle', { name: creatorName(favorite) })}
            </DialogTitle>
            <DialogDescription>
              {allWorks
                ? t('collect.dialogDescriptionAll')
                : t('collect.dialogDescription')}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            <div>
              <div className="text-[12px] font-medium text-ink">
                {t('collect.direction')}
              </div>
              <div
                className="mt-2 inline-flex w-full rounded-lg bg-app-surface-3 p-0.5"
                role="radiogroup"
                aria-label={t('collect.direction')}
              >
                {collectModes.map((mode) => {
                  const selected = activeCollectMode === mode
                  return (
                    <button
                      key={mode}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => setCollectMode(mode)}
                      className={cn(
                        'h-8 flex-1 rounded-md px-1 text-[11.5px] transition-colors',
                        selected
                          ? 'bg-app-surface font-medium text-ink shadow-card'
                          : 'text-ink-muted hover:text-ink',
                      )}
                    >
                      {t(`collect.${mode}`)}
                    </button>
                  )
                })}
              </div>
              <p className="mt-1.5 text-[11px] leading-[1.6] text-ink-muted">
                {activeCollectMode === 'latest'
                  ? t('collect.latestHint')
                  : activeCollectMode === 'newer'
                    ? newestBoundary > 0
                      ? t('collect.newerHint', {
                          date: postDate(newestBoundary, i18n.language),
                        })
                      : noBoundaryReason
                    : activeCollectMode === 'older'
                      ? oldestBoundary > 0
                        ? t('collect.olderHint', {
                            date: postDate(oldestBoundary, i18n.language),
                          })
                        : noBoundaryReason
                      : t('collect.allHint')}
              </p>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor={allWorks ? undefined : 'favorites-collect-notes'}
                  className="text-[12px] font-medium text-ink"
                >
                  {t('collect.notes')}
                </label>
                <div className="mt-1.5 flex items-center gap-2">
                  {allWorks ? (
                    <span
                      id="favorites-collect-notes"
                      className="inline-flex h-9 items-center rounded-lg border border-dashed border-line-strong bg-app-surface-2 px-3 text-[13px] text-ink-muted"
                    >
                      {t('collect.unlimited')}
                    </span>
                  ) : (
                    <>
                      <Input
                        id="favorites-collect-notes"
                        type="number"
                        min={1}
                        step={1}
                        value={collectNotes ?? ''}
                        onChange={(event) => setCollectNotes(parseLimit(event.target.value))}
                        className="w-20"
                      />
                      <span className="text-[11.5px] text-ink-muted">{t('collect.unit')}</span>
                    </>
                  )}
                </div>
                <p
                  className={cn(
                    'mt-1 text-[10.5px] leading-[1.55]',
                    collectNotesInvalid ? 'text-bad' : 'text-ink-muted',
                  )}
                >
                  {allWorks
                    ? t('collect.notesAllHint')
                    : collectNotesInvalid
                      ? t('collect.invalid')
                      : t('collect.notesHint')}
                </p>
              </div>

              <div>
                <label
                  htmlFor="favorites-collect-comments"
                  className="text-[12px] font-medium text-ink"
                >
                  {t('collect.comments')}
                </label>
                <div className="mt-1.5 flex items-center gap-2">
                  <Input
                    id="favorites-collect-comments"
                    type="number"
                    min={0}
                    step={1}
                    value={collectComments ?? ''}
                    onChange={(event) => setCollectComments(parseLimit(event.target.value))}
                    className="w-20"
                  />
                  <span className="text-[11.5px] text-ink-muted">{t('collect.unit')}</span>
                </div>
                <p
                  className={cn(
                    'mt-1 text-[10.5px] leading-[1.55]',
                    collectCommentsInvalid ? 'text-bad' : 'text-ink-muted',
                  )}
                >
                  {collectCommentsInvalid
                    ? t('collect.invalid')
                    : collectComments === 0
                      ? t('collect.commentsNone')
                      : t('collect.commentsHint')}
                </p>
              </div>
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => setCollectOpen(false)}>
              {t('collect.cancel')}
            </Button>
            <Button onClick={handleCollect} disabled={!collectCanStart}>
              {t('collect.start')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <NoteDetailDialog
        note={detail}
        onClose={() => {
          setDetail(null)
          setDetailError(null)
        }}
        actions={{
          creator: {
            followed: true,
            onShowPosts: () => {
              setDetail(null)
              setDetailError(null)
              setView('posts')
            },
            onToggleFollow: () => {
              setDetail(null)
              onUnfollow()
            },
          },
          error: detailError ?? undefined,
          onReveal: detailLocalPath ? () => void handleRevealDetail() : undefined,
          onWatermark: detailLocalPath ? handleWatermarkDetail : undefined,
          onRefreshCover:
            detail?.platform === 'dy' && detailLocalPath
              ? () => void handleRefreshDetailCover()
              : undefined,
          refreshingCover,
          onPublish:
            onGoPublish && detailVideoPath
              ? () => {
                  const title = detail?.title || ''
                  setDetail(null)
                  setDetailError(null)
                  handoffToPublish(
                    {
                      workPath: publishWorkPath(detailVideoPath),
                      title,
                      includePublished: true,
                    },
                    onGoPublish,
                  )
                }
              : undefined,
        }}
      />
      {watermarkTarget && (
        <WatermarkDrawer
          target={watermarkTarget}
          open={watermarkOpen}
          onOpenChange={setWatermarkOpen}
          onFinished={() => {
            void queryClient.invalidateQueries({
              queryKey: ['creatorCollected', favorite.platform, favorite.creator_id],
            })
            void queryClient.invalidateQueries({ queryKey: ['creatorPosts'] })
          }}
        />
      )}
      <DeleteNoteDialog
        key={deleteTarget ? `${deleteTarget.platform}:${deleteTarget.id}` : 'none'}
        note={deleteTarget}
        title={t('collected.delete')}
        onClose={() => setDeleteTarget(null)}
        onDeleted={handleCollectedDeleted}
      />
      <DeleteCollectedDownloadDialog
        key={deleteDownload ? deleteDownload.id : 'none'}
        item={deleteDownload}
        onClose={() => setDeleteDownload(null)}
        onDeleted={handleCollectedDeleted}
      />
      <RebindCreatorDialog
        open={rebindOpen}
        onOpenChange={setRebindOpen}
        favorite={favorite}
        onRebound={(updated) => onRebound?.(updated)}
      />
    </section>
  )
}

function ContentFavoritesPanel({
  favorites,
  creatorHashes,
  totalCount,
  isLoading,
  isError,
  isFetching,
  onRetry,
  onGoToData,
  onClearFilter,
  onGoPublish,
}: {
  favorites: ContentFavorite[]
  creatorHashes: Set<string>
  totalCount: number
  isLoading: boolean
  isError: boolean
  isFetching: boolean
  onRetry: () => void
  onGoToData: () => void
  onClearFilter: () => void
  onGoPublish?: () => void
}) {
  const { t, i18n } = useTranslation('favorites')
  const { t: tc } = useTranslation()
  const queryClient = useQueryClient()
  const [detail, setDetail] = useState<NoteRecord | null>(null)
  const [openingKey, setOpeningKey] = useState<string | null>(null)
  const [removingKey, setRemovingKey] = useState<string | null>(null)
  const [creatorTarget, setCreatorTarget] = useState<ContentFavorite | null>(null)
  // 详情底部操作栏：这条收藏作品自己的本地文件
  const [watermarkTarget, setWatermarkTarget] = useState<WatermarkTarget | null>(null)
  const [watermarkOpen, setWatermarkOpen] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [refreshingCover, setRefreshingCover] = useState(false)

  const summaryRefs = useMemo(
    () =>
      favorites
        .map((favorite) => favorite.local_media?.video?.path ?? '')
        .filter(Boolean),
    [favorites],
  )
  const summaryLookup = useSummaryLookup(summaryRefs)

  const handleOpen = async (favorite: ContentFavorite) => {
    if (!favorite.available || openingKey !== null) return
    const key = contentKey(favorite)
    setOpeningKey(key)
    try {
      const { data } = await dataApi.getRecords({
        kind: 'note',
        platform: favorite.platform,
        note_id: favorite.note_id,
        page: 1,
        page_size: 1,
      })
      const note = data.items[0] as NoteRecord | undefined
      if (!note) {
        if (favorite.local_media || favorite.source_file?.startsWith('download:')) {
          setDetail({
            id: favorite.note_id,
            platform: favorite.platform,
            title: favorite.title,
            desc: favorite.desc,
            author: favorite.author,
            likes: favorite.likes,
            collected: favorite.collected,
            comments: favorite.comments,
            shares: favorite.shares,
            keyword: favorite.keyword,
            url: favorite.url,
            published_at: favorite.published_at ?? null,
            media: favorite.media,
            tags: favorite.tags,
            source_file: favorite.source_file,
            local_media: favorite.local_media ?? null,
            raw: {},
          })
          return
        }
        toast.error(t('content.gone'))
        await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
        return
      }
      setDetail(note)
    } catch {
      toast.error(t('content.openFailed'))
    } finally {
      setOpeningKey(null)
    }
  }

  const handleRemove = async (favorite: ContentFavorite) => {
    if (removingKey !== null) return
    const key = contentKey(favorite)
    setRemovingKey(key)
    try {
      await contentFavoriteApi.remove(favorite.platform, favorite.note_id)
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
      toast.success(t('content.removed'))
    } catch {
      toast.error(t('content.removeFailed'))
    } finally {
      setRemovingKey(null)
    }
  }

  // 详情底部操作栏：这条收藏作品自己的本地文件（视频 > 图文首图 > 封面）
  const contentVideoPath = detail?.local_media?.video?.path || ''
  const contentDetailPath =
    detail?.local_media?.video?.path ||
    detail?.local_media?.images?.[0]?.path ||
    detail?.local_media?.cover?.path ||
    ''

  const handleRevealContentDetail = async () => {
    if (!contentDetailPath) return
    setDetailError(null)
    try {
      await libraryApi.reveal(revealPathOf(contentDetailPath))
    } catch (error) {
      // 就地反馈：原因贴在底部按钮组下面，不飘提示条
      setDetailError(getApiErrorMessage(error) || t('content.revealFailed'))
    }
  }

  const handleWatermarkContentDetail = () => {
    if (!contentDetailPath) return
    setDetailError(null)
    setWatermarkTarget({ source_kind: 'material', source_ref: contentDetailPath })
    setWatermarkOpen(true)
  }

  // 只重采这一条收藏作品的封面；视频和已产出的字幕/音频都不动
  const handleRefreshContentCover = async () => {
    if (!detail || refreshingCover) return
    setDetailError(null)
    setRefreshingCover(true)
    try {
      await libraryApi.refreshCover({ platform: detail.platform, note_id: detail.id })
      toast.success(t('content.coverRefreshed', { defaultValue: '封面已重新采集' }))
      void queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    } catch (error) {
      setDetailError(getApiErrorMessage(error) || t('content.coverRefreshFailed'))
    } finally {
      setRefreshingCover(false)
    }
  }

  if (isLoading) {
    return (
      <div className="panel flex h-[240px] items-center justify-center gap-2 text-[12px] text-ink-muted">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t('content.loading')}
      </div>
    )
  }

  if (isError) {
    return (
      <div className="panel flex flex-col items-center justify-center px-6 py-14 text-center">
        <p className="text-[12.5px] font-medium text-ink">{t('content.error')}</p>
        <Button
          variant="outline"
          size="sm"
          className="mt-3"
          disabled={isFetching}
          onClick={onRetry}
        >
          <RotateCw className={cn(isFetching && 'animate-spin')} />
          {t('error.retry')}
        </Button>
      </div>
    )
  }

  if (favorites.length === 0) {
    if (totalCount > 0) {
      return (
        <div className="panel flex flex-col items-center justify-center px-6 py-16 text-center">
          <span className="flex h-11 w-11 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
            <Filter className="h-5 w-5" />
          </span>
          <p className="mt-3 text-[13px] font-medium text-ink">
            {t('filter.contentsEmpty')}
          </p>
          <p className="mt-1 max-w-sm text-[12px] leading-[1.6] text-ink-muted">
            {t('filter.emptyHint')}
          </p>
          <Button variant="outline" size="sm" className="mt-4" onClick={onClearFilter}>
            {t('filter.clear')}
          </Button>
        </div>
      )
    }
    return (
      <div className="panel flex flex-col items-center justify-center px-6 py-16 text-center">
        <span className="flex h-11 w-11 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
          <Star className="h-5 w-5" />
        </span>
        <p className="mt-3 text-[13px] font-medium text-ink">{t('content.empty')}</p>
        <p className="mt-1 max-w-sm text-[12px] leading-[1.6] text-ink-muted">
          {t('content.emptyHint')}
        </p>
        <Button size="sm" className="mt-4" onClick={onGoToData}>
          {t('content.goData')}
        </Button>
      </div>
    )
  }

  return (
    <>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
        {favorites.map((favorite) => {
          const key = contentKey(favorite)
          const opening = openingKey === key
          const removing = removingKey === key
          const openLabel = favorite.available ? t('content.open') : t('content.gone')
          const creatorUnsupported = favorite.platform !== 'dy'
          const creatorSaved =
            favorite.creator_favorited ||
            Boolean(favorite.creator_hash && creatorHashes.has(favorite.creator_hash))
          const creatorTitle = creatorUnsupported
            ? t('creatorFind.unsupported')
            : creatorSaved
              ? t('creatorFind.favorited')
              : t('creatorFind.actionHint')
          return (
            <div
              key={key}
              className="group relative overflow-hidden rounded-lg border border-line bg-app-surface transition-colors hover:border-line-strong"
            >
              <button
                type="button"
                disabled={!favorite.available || openingKey !== null}
                onClick={() => void handleOpen(favorite)}
                title={openLabel}
                aria-label={`${openLabel}：${favorite.title || favorite.note_id}`}
                className="block w-full text-left disabled:cursor-not-allowed"
              >
                <span className="relative block aspect-video bg-app-surface-3">
                  {favorite.cover ? (
                    <img
                      src={favorite.cover}
                      alt=""
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <span className="flex h-full items-center justify-center text-ink-faint">
                      <ListVideo className="h-5 w-5" />
                    </span>
                  )}
                  <span className="absolute left-1.5 top-1.5 rounded border border-line bg-app-surface/90 px-1 py-0.5 text-[9.5px] font-medium text-ink-secondary">
                    {tc(`platform.${favorite.platform}`, { defaultValue: favorite.platform })}
                  </span>
                  {!favorite.available && (
                    <span className="absolute inset-0 flex items-center justify-center bg-app-surface/75 px-2 text-center text-[10.5px] text-ink-muted">
                      {t('content.goneBadge')}
                    </span>
                  )}
                  {opening && (
                    <span className="absolute inset-0 flex items-center justify-center bg-app-surface/60">
                      <Loader2 className="h-4 w-4 animate-spin text-ink-muted" />
                    </span>
                  )}
                </span>
                <span className="block px-2.5 py-2">
                  <span className="line-clamp-2 min-h-[2.6em] whitespace-normal break-words text-[12px] font-medium leading-[1.3] text-ink">
                    {favorite.title || favorite.note_id}
                  </span>
                  <span className="mt-1 block truncate text-[10.5px] text-ink-muted">
                    {favorite.author || '—'}
                  </span>
                  <span className="mt-1 flex items-center gap-2.5 text-[10.5px] text-ink-faint">
                    <span className="inline-flex items-center gap-0.5">
                      <Heart className="h-3 w-3" />
                      {formatCompactNumber(favorite.likes, i18n.language)}
                    </span>
                    <span className="inline-flex items-center gap-0.5">
                      <MessageSquare className="h-3 w-3" />
                      {formatCompactNumber(favorite.comments, i18n.language)}
                    </span>
                  </span>
                </span>
              </button>
              <button
                type="button"
                disabled={creatorUnsupported}
                onClick={() => setCreatorTarget(favorite)}
                title={creatorTitle}
                aria-label={
                  creatorUnsupported
                    ? creatorTitle
                    : `${
                        creatorSaved
                          ? t('creatorFind.favorited')
                          : t('creatorFind.action')
                      }：${favorite.author || favorite.note_id}`
                }
                className={cn(
                  'absolute right-9 top-1.5 inline-flex h-6 w-6 items-center justify-center rounded border border-line bg-app-surface/90 transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-50',
                  creatorSaved ? 'text-ink' : 'text-ink-faint',
                )}
              >
                {creatorSaved ? (
                  <UserCheck className="h-3.5 w-3.5" />
                ) : (
                  <UserPlus className="h-3.5 w-3.5" />
                )}
              </button>
              <button
                type="button"
                disabled={removingKey !== null}
                onClick={() => void handleRemove(favorite)}
                title={t('list.remove')}
                aria-label={t('list.remove')}
                className="absolute right-1.5 top-1.5 inline-flex h-6 w-6 items-center justify-center rounded border border-line bg-app-surface/90 text-ink-faint transition-colors hover:bg-bad-soft hover:text-bad disabled:cursor-not-allowed"
              >
                {removing ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <X className="h-3.5 w-3.5" />
                )}
              </button>
              {favorite.local_media?.video?.path && (
                <span className="absolute left-1.5 top-9 z-10">
                  <SummaryEntry
                    path={favorite.local_media.video.path}
                    title={favorite.title || favorite.note_id}
                    item={summaryItemOf(summaryLookup.data, favorite.local_media.video.path)}
                    variant="overlay"
                  />
                </span>
              )}
            </div>
          )
        })}
      </div>

      <NoteDetailDialog
        note={detail}
        onClose={() => {
          setDetail(null)
          setDetailError(null)
        }}
        actions={{
          error: detailError ?? undefined,
          onReveal: contentDetailPath ? () => void handleRevealContentDetail() : undefined,
          onWatermark: contentDetailPath ? handleWatermarkContentDetail : undefined,
          onRefreshCover:
            detail?.platform === 'dy' && contentDetailPath
              ? () => void handleRefreshContentCover()
              : undefined,
          refreshingCover,
          onPublish:
            onGoPublish && contentVideoPath
              ? () => {
                  const title = detail?.title || ''
                  setDetail(null)
                  setDetailError(null)
                  handoffToPublish(
                    {
                      workPath: publishWorkPath(contentVideoPath),
                      title,
                      includePublished: true,
                    },
                    onGoPublish,
                  )
                }
              : undefined,
        }}
      />
      {watermarkTarget && (
        <WatermarkDrawer
          target={watermarkTarget}
          open={watermarkOpen}
          onOpenChange={setWatermarkOpen}
          onFinished={() => {
            void queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
          }}
        />
      )}
      <ContentCreatorDialog
        favorite={creatorTarget}
        open={creatorTarget !== null}
        onOpenChange={(next) => {
          if (!next) setCreatorTarget(null)
        }}
      />
    </>
  )
}

function postsError(
  error: unknown,
  t: (key: string) => string,
): { title: string; detail?: string } {
  if (isAxiosError(error)) {
    const status = error.response?.status
    const detail =
      typeof error.response?.data?.detail === 'string'
        ? error.response.data.detail
        : undefined
    if (status === 409) return { title: t('posts.busy') }
    if (status === 503) return { title: t('posts.unavailable'), detail }
    if (!error.response) return { title: t('posts.network') }
    return { title: t('posts.error'), detail }
  }
  return { title: t('posts.error') }
}
