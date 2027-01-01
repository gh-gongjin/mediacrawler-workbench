import { useEffect, useState, type ComponentType, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  AudioLines,
  BookOpen,
  Clapperboard,
  FileText,
  Film,
  Flame,
  HardDrive,
  Images,
  ImagePlus,
  KeyRound,
  LibraryBig,
  LineChart,
  Link2,
  ListChecks,
  Lock,
  Music,
  Newspaper,
  Radio,
  Search,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Star,
  Upload,
  Workflow,
  X,
  Zap,
} from 'lucide-react'
import { isActiveJob, useDownloadQueue, useDownloadSettings, useLinkDownloads } from '@/hooks/useDownloads'
import { useCrawlRuns, usePlatforms } from '@/hooks/useCrawler'
import { usePlatformAuthList } from '@/hooks/usePlatformAuth'
import { contentApi, creatorApi, knowledgeApi, libraryApi, musicApi, ttsApi, videoComposeApi } from '@/lib/api'
import { FEED_PLATFORM_CODES, FOREIGN_PLATFORM_CODES, PLATFORM_CODES } from '@/lib/platforms'
import { cn } from '@/lib/utils'
import { isPrivateMenuVisible } from '@/lib/privatePrefs'
import { VIDEO_SITE_PLATFORMS } from '@/types/videoSite'
import { MUSIC_PLATFORM_IDS } from '@/types/music'
import type { AppTab } from '@/lib/nav'

interface NavRailProps {
  tab: AppTab
  onTabChange: (tab: AppTab) => void
  mobileOpen?: boolean
  onCloseMobile?: () => void
}

interface NavEntry {
  tab: AppTab
  label: string
  icon: ComponentType<{ className?: string }>
  badge?: ReactNode
  muted?: boolean
}

function Badge({ value, muted }: { value: string; muted?: boolean }) {
  return (
    <em className={cn('ml-auto font-mono text-[11px] not-italic', muted ? 'text-ink-faint/60' : 'text-ink-faint')}>
      {value}
    </em>
  )
}

const SEEN_FEATURES_KEY = 'mw.nav.seenFeatures.v1'
const NEW_FEATURE_TABS: Partial<Record<AppTab, string>> = {
  briefing: 'briefing_v1',
  live: 'live_v2',
  workflows: 'workflows_v2',
}

function loadSeenFeatures(): Set<string> {
  try {
    const raw = window.localStorage.getItem(SEEN_FEATURES_KEY)
    if (!raw) return new Set()
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? new Set(parsed.map(String)) : new Set()
  } catch {
    return new Set()
  }
}

function saveSeenFeatures(seen: Set<string>): void {
  try {
    window.localStorage.setItem(SEEN_FEATURES_KEY, JSON.stringify(Array.from(seen)))
  } catch {
    // 忽略无痕模式或存储受限
  }
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="pb-1.5">
      <div className="px-4 pb-1 pt-2.5 text-[12px] font-semibold tracking-[0.01em] text-ink-secondary">
        {title}
      </div>
      {children}
    </div>
  )
}

export function NavRail({ tab, onTabChange, mobileOpen = false, onCloseMobile }: NavRailProps) {
  const { t } = useTranslation()
  const [showPrivateMenu, setShowPrivateMenu] = useState<boolean>(() => isPrivateMenuVisible())
  const [seenFeatures, setSeenFeatures] = useState<Set<string>>(() => loadSeenFeatures())

  useEffect(() => {
    const onChanged = () => setShowPrivateMenu(isPrivateMenuVisible())
    window.addEventListener('mwb:private-menu-changed', onChanged)
    return () => window.removeEventListener('mwb:private-menu-changed', onChanged)
  }, [])

  // 点过一次（或通过链接直达）即记为已读，NEW 标签自动消失
  useEffect(() => {
    const featureKey = NEW_FEATURE_TABS[tab]
    if (!featureKey) return
    setSeenFeatures((prev) => {
      if (prev.has(featureKey)) return prev
      const next = new Set(prev)
      next.add(featureKey)
      saveSeenFeatures(next)
      return next
    })
  }, [tab])

  const renderNewBadge = (entryTab: AppTab) => {
    const featureKey = NEW_FEATURE_TABS[entryTab]
    if (!featureKey || seenFeatures.has(featureKey) || tab === entryTab) return undefined
    return (
      <em className="ml-auto rounded border border-good/20 bg-good-soft px-1.5 py-0.5 font-sans text-[10.5px] font-medium not-italic text-good">
        NEW
      </em>
    )
  }

  const { data: platforms } = usePlatforms()
  const values = platforms?.length ? platforms.map((item) => item.value) : PLATFORM_CODES
  const socialCount = values.filter(
    (value) =>
      !FOREIGN_PLATFORM_CODES.includes(value) && !FEED_PLATFORM_CODES.includes(value),
  ).length + values.filter((value) => FOREIGN_PLATFORM_CODES.includes(value)).length
  const { data: settings } = useDownloadSettings()
  const { data: runs } = useCrawlRuns(settings?.history_limit ?? 500)
  // 「内容结果」角标与页签同口径，queryKey / queryFn 和 DownloadsPage 保持一致，
  // 两处共享缓存，点进去每个页签的数字加起来就是角标数
  const { data: socialTotal } = useQuery({
    queryKey: ['socialLibraryCount'],
    queryFn: async () => {
      const { data } = await libraryApi.getItems({ page: 1, page_size: 1 })
      return data.summary.sources.social
    },
    staleTime: 30000,
  })
  const { data: savedTotal } = useQuery({
    queryKey: ['contentSavedTotal'],
    queryFn: async () => {
      const { data } = await contentApi.recent(1)
      return data.total
    },
    staleTime: 30000,
  })
  const { data: musicLibrary } = useQuery({
    queryKey: ['musicLibrary'],
    queryFn: async () => (await musicApi.library()).data,
    staleTime: 10000,
  })
  const { data: favorites } = useQuery({
    queryKey: ['creatorFavorites', 'all'],
    queryFn: async () => {
      const { data } = await creatorApi.listFavorites()
      return data.favorites
    },
    staleTime: 15000,
  })
  const { data: voices } = useQuery({
    queryKey: ['tts', 'voices'],
    queryFn: async () => (await ttsApi.voices()).data.voices,
    staleTime: 30000,
  })
  const { data: knowledge } = useQuery({
    queryKey: ['kb', 'creators'],
    queryFn: async () => (await knowledgeApi.creators()).data,
    staleTime: 30000,
  })
  const { data: videoDownloads } = useLinkDownloads('video')
  const { data: webDownloads } = useLinkDownloads('web')
  const { data: panDownloads } = useLinkDownloads('pan')
  const { data: queue } = useDownloadQueue()
  const { data: composeTasks } = useQuery({
    queryKey: ['videoCompose', 'tasks'],
    queryFn: async () => (await videoComposeApi.tasks()).data.tasks,
    staleTime: 15000,
  })
  const composeDone = (composeTasks ?? []).filter((task) => task.status === 'completed').length
  const { data: libraryTotal } = useQuery({
    queryKey: ['libraryTotal'],
    queryFn: async () => {
      const { data } = await libraryApi.getItems({ page: 1, page_size: 1 })
      return data.summary.total
    },
    staleTime: 30000,
  })

  const completedVideo = (videoDownloads?.jobs ?? []).filter((job) => job.status === 'completed').length
  const webJobs = webDownloads?.jobs ?? []
  // 手机端分享的社交作品在下载记录里也是 entry=web，素材库/页签都归自媒体，
  // 角标必须用同一过滤，否则同一条下载会被网页和自媒体各数一次
  const completedWeb = webJobs.filter(
    (job) => job.status === 'completed' && job.catalog !== 'social',
  ).length
  const activeWeb = webJobs.filter(isActiveJob).length
  const activePan = (panDownloads?.jobs ?? []).filter(isActiveJob).length
  const downloadsTotal =
    socialTotal === undefined ||
    savedTotal === undefined ||
    musicLibrary === undefined ||
    videoDownloads === undefined ||
    webDownloads === undefined
      ? undefined
      : socialTotal + completedVideo + completedWeb + savedTotal + (musicLibrary.total ?? 0)

  // 任务中心角标优先反映下载队列状态，队列空闲时回落为采集任务数
  const queuedCount = queue?.stats.queued ?? 0
  const queueFull = Boolean(queue && queue.stats.capacity > 0 && queuedCount >= queue.stats.capacity)
  const tasksBadge = queue?.paused ? (
    <Badge value={t('nav.queuePaused')} />
  ) : queueFull ? (
    <Badge value={t('nav.queueFull')} />
  ) : queuedCount > 0 ? (
    <Badge value={t('nav.queuedCount', { count: queuedCount })} />
  ) : runs ? (
    <Badge value={String(runs.length)} />
  ) : undefined

  const primary: NavEntry[] = [
    {
      tab: 'library',
      label: t('nav.library'),
      icon: Images,
      badge: libraryTotal !== undefined ? <Badge value={String(libraryTotal)} /> : undefined,
    },
  ]

  const crawlGroup: NavEntry[] = [
    {
      tab: 'discover',
      label: t('nav.discover'),
      icon: Flame,
    },
    {
      tab: 'briefing',
      label: 'AI 简报',
      icon: Newspaper,
      badge: renderNewBadge('briefing'),
    },
    {
      tab: 'crawl',
      label: t('nav.crawl'),
      icon: Search,
      badge: <Badge value={t('nav.platforms', { count: socialCount })} />,
    },
    {
      tab: 'video',
      label: t('nav.videoSites'),
      icon: Film,
      badge: <Badge value={t('nav.sites', { count: VIDEO_SITE_PLATFORMS.length })} />,
    },
    {
      tab: 'web',
      label: t('nav.webCrawl'),
      icon: Link2,
      badge: <Badge value={String(activeWeb)} muted={activeWeb === 0} />,
      muted: activeWeb === 0,
    },
    {
      tab: 'pan',
      label: t('nav.pan'),
      icon: HardDrive,
      badge: <Badge value={String(activePan)} muted={activePan === 0} />,
      muted: activePan === 0,
    },
    {
      tab: 'music',
      label: t('nav.music'),
      icon: Music,
      badge: <Badge value={t('nav.platforms', { count: MUSIC_PLATFORM_IDS.length })} />,
    },
    {
      tab: 'ebooks',
      label: t('nav.ebooks'),
      icon: BookOpen,
    },
    ...(showPrivateMenu
      ? [
          {
            tab: 'private-content' as AppTab,
            label: '私密内容',
            icon: Lock,
            badge: (
              <em className="ml-auto rounded border border-warn/20 bg-warn-soft px-1.5 py-0.5 font-sans text-[10.5px] font-medium not-italic text-warn">
                18+
              </em>
            ),
          },
        ]
      : []),
    {
      tab: 'live',
      label: t('nav.live'),
      icon: Radio,
      badge: renderNewBadge('live'),
    },
    {
      tab: 'workflows',
      label: '自动工坊',
      icon: Workflow,
      badge: renderNewBadge('workflows'),
    },
    {
      tab: 'tasks',
      label: t('nav.tasks'),
      icon: ListChecks,
      badge: tasksBadge,
    },
  ]

  const contentGroup: NavEntry[] = [
    {
      tab: 'downloads',
      label: t('nav.downloads'),
      icon: FileText,
      badge: downloadsTotal !== undefined ? <Badge value={String(downloadsTotal)} /> : undefined,
    },
    {
      tab: 'favorites',
      label: t('nav.favorites'),
      icon: Star,
      badge: favorites ? <Badge value={String(favorites.length)} /> : undefined,
    },
    {
      tab: 'knowledge',
      label: t('nav.knowledge'),
      icon: LibraryBig,
      badge: knowledge ? <Badge value={String(knowledge.storage.works)} /> : undefined,
    },
    {
      tab: 'yt-insights',
      label: t('nav.ytInsights'),
      icon: LineChart,
    },
    {
      tab: 'voices',
      label: t('nav.voices'),
      icon: AudioLines,
      badge: voices ? <Badge value={String(voices.length)} /> : undefined,
    },
    {
      tab: 'compose',
      label: t('nav.compose'),
      icon: Clapperboard,
      badge: composeDone > 0 ? <Badge value={String(composeDone)} /> : undefined,
    },
    {
      tab: 'highlights',
      label: t('nav.highlights'),
      icon: Zap,
    },
    {
      tab: 'image-maker',
      label: t('nav.imageMaker'),
      icon: ImagePlus,
    },
    {
      tab: 'publish',
      label: t('nav.publish'),
      icon: Upload,
    },
  ]

  const { data: platformAuth } = usePlatformAuthList()
  // 网盘账号在「网盘内容」页登录，不计进平台配置的已配置数
  const configuredPlatforms = (platformAuth ?? []).filter(
    (item) => item.configured && item.group !== 'pan',
  ).length

  const system: NavEntry[] = [
    { tab: 'settings', label: t('nav.settings'), icon: SlidersHorizontal },
    { tab: 'models', label: t('nav.models'), icon: Sparkles },
    {
      tab: 'platform-config',
      label: t('nav.platformConfig'),
      icon: Settings,
      badge: (
        <Badge
          value={String(configuredPlatforms)}
          muted={configuredPlatforms === 0}
        />
      ),
      muted: configuredPlatforms === 0,
    },
    {
      tab: 'live-settings',
      label: t('nav.liveSettings'),
      icon: Radio,
    },
    { tab: 'publish-settings', label: t('nav.publishSettings'), icon: KeyRound },
  ]

  const renderEntry = ({ tab: entryTab, label, icon: Icon, badge, muted }: NavEntry) => {
    const active = entryTab === tab
    return (
      <button
        key={entryTab}
        type="button"
        onClick={() => {
          onTabChange(entryTab)
          onCloseMobile?.()
        }}
        aria-current={active ? 'page' : undefined}
        className={cn(
          'relative flex w-full items-center gap-2 py-[6px] pl-4 pr-3.5 text-left text-[13px] transition-colors md:py-[5px]',
          active
            ? 'bg-ink/[0.07] font-semibold text-ink'
            : muted
              ? 'text-ink-muted hover:bg-ink/[0.04] hover:text-ink-secondary'
              : 'text-ink-secondary hover:bg-ink/[0.04] hover:text-ink',
        )}
      >
        <span
          aria-hidden="true"
          className={cn(
            'absolute bottom-0 top-0',
            active ? 'left-[6px] w-[2px] bg-ink' : 'left-[7px] w-px bg-line',
          )}
        />
        <Icon className={cn('h-3.5 w-3.5 shrink-0', active ? 'text-info' : 'text-ink-muted')} />
        <span className="truncate">{label}</span>
        {badge}
      </button>
    )
  }

  const navBody = (
    <div className="min-h-0 flex-1 overflow-y-auto pb-4">
      <div className="border-b border-line pb-1.5 pt-1">
        {primary.map(renderEntry)}
      </div>
      <Group title={t('nav.groupCrawl')}>{crawlGroup.map(renderEntry)}</Group>
      <Group title={t('nav.groupContent')}>{contentGroup.map(renderEntry)}</Group>
      <Group title={t('nav.groupSystem')}>{system.map(renderEntry)}</Group>
    </div>
  )

  return (
    <>
      <nav
        aria-label={t('nav.aria')}
        className="hidden w-[216px] flex-shrink-0 flex-col border-r border-line bg-app-surface-3 pt-2 md:flex"
      >
        {navBody}
      </nav>
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <button
            type="button"
            aria-label="关闭导航菜单"
            onClick={onCloseMobile}
            className="fixed inset-0 bg-black/45 backdrop-blur-[1px]"
          />
          <nav
            aria-label={t('nav.aria')}
            className="relative z-10 flex h-full w-[256px] max-w-[82vw] flex-col border-r border-line bg-app-surface-3 shadow-2xl"
          >
            <div className="flex h-[52px] items-center justify-between border-b border-line px-4">
              <span className="text-[13.5px] font-semibold text-ink">{t('app.name')}</span>
              <button
                type="button"
                onClick={onCloseMobile}
                aria-label="关闭导航菜单"
                className="inline-flex h-8 w-8 items-center justify-center rounded-md text-ink-muted hover:bg-app-surface-2 hover:text-ink"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {navBody}
          </nav>
        </div>
      )}
    </>
  )
}
