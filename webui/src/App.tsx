import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast, Toaster } from 'sonner'
import { Loader2 } from 'lucide-react'
import { BrandBar } from '@/components/layout/BrandBar'
import { CommandPalette } from '@/components/layout/CommandPalette'
import { NavRail } from '@/components/layout/NavRail'
import { AppFooter } from '@/components/layout/AppFooter'
import { MusicPlayerHost } from '@/components/music/MusicPlayerHost'
import { GlobalEbookAudioBar } from '@/components/ebooks/GlobalEbookAudioBar'
import { EnvironmentCheck, isEnvChecked } from '@/components/env/EnvironmentCheck'
import { LicenseDisclaimer } from '@/components/license/LicenseDisclaimer'
import { NotificationToasts } from '@/components/notifications/NotificationToasts'
import { useEventBus } from '@/hooks/useEventBus'

// 页面按需加载：首屏只解析当前页代码，素材库不再等其它页面的 chunk
const CrawlPage = lazy(() =>
  import('@/components/crawler/CrawlPage').then((m) => ({ default: m.CrawlPage })),
)
const DiscoverPage = lazy(() =>
  import('@/components/discover/DiscoverPage').then((m) => ({ default: m.DiscoverPage })),
)
const BriefingPage = lazy(() =>
  import('@/components/briefing/BriefingPage').then((m) => ({ default: m.BriefingPage })),
)
const LibraryPage = lazy(() =>
  import('@/components/library/LibraryPage').then((m) => ({ default: m.LibraryPage })),
)
const VideoSitePage = lazy(() =>
  import('@/components/videosite/VideoSitePage').then((m) => ({ default: m.VideoSitePage })),
)
const WebCrawlPage = lazy(() =>
  import('@/components/download/WebCrawlPage').then((m) => ({ default: m.WebCrawlPage })),
)
const MusicPage = lazy(() =>
  import('@/components/music/MusicPage').then((m) => ({ default: m.MusicPage })),
)
const LivePage = lazy(() =>
  import('@/components/live/LivePage').then((m) => ({ default: m.LivePage })),
)
const ObsOverlayPage = lazy(() =>
  import('@/components/live/ObsOverlayPage').then((m) => ({ default: m.ObsOverlayPage })),
)
const LiveSettingsPage = lazy(() =>
  import('@/components/live/LiveSettingsPage').then((m) => ({
    default: m.LiveSettingsPage,
  })),
)
const PanContentPage = lazy(() =>
  import('@/components/download/PanContentPage').then((m) => ({ default: m.PanContentPage })),
)
const DownloadsPage = lazy(() =>
  import('@/components/download/DownloadsPage').then((m) => ({ default: m.DownloadsPage })),
)
const TasksPage = lazy(() =>
  import('@/components/tasks/TasksPage').then((m) => ({ default: m.TasksPage })),
)
const WorkflowPage = lazy(() =>
  import('@/components/workflows/WorkflowPage').then((m) => ({ default: m.WorkflowPage })),
)
const FavoritesPage = lazy(() =>
  import('@/components/favorites/FavoritesPage').then((m) => ({ default: m.FavoritesPage })),
)
const KnowledgePage = lazy(() =>
  import('@/components/knowledge/KnowledgePage').then((m) => ({ default: m.KnowledgePage })),
)
const EbooksPage = lazy(() =>
  import('@/components/ebooks/EbooksPage').then((m) => ({ default: m.EbooksPage })),
)
const PrivateContentPage = lazy(() =>
  import('@/components/private/PrivateContentPage').then((m) => ({
    default: m.PrivateContentPage,
  })),
)
const YoutubeInsightsPage = lazy(() =>
  import('@/components/youtubeinsights/YoutubeInsightsPage').then((m) => ({
    default: m.YoutubeInsightsPage,
  })),
)
const VoicesPage = lazy(() =>
  import('@/components/voices/VoicesPage').then((m) => ({ default: m.VoicesPage })),
)
const ComposePage = lazy(() =>
  import('@/components/compose/ComposePage').then((m) => ({ default: m.ComposePage })),
)
const HighlightsPage = lazy(() =>
  import('@/components/highlights/HighlightsPage').then((m) => ({ default: m.HighlightsPage })),
)
const ImageMakerPage = lazy(() =>
  import('@/components/imagemaker/ImageMakerPage').then((m) => ({ default: m.ImageMakerPage })),
)
const PublishPage = lazy(() =>
  import('@/components/publish/PublishPage').then((m) => ({ default: m.PublishPage })),
)
const PublishSettingsPage = lazy(() =>
  import('@/components/publish/PublishSettingsPage').then((m) => ({
    default: m.PublishSettingsPage,
  })),
)
const LogsPage = lazy(() =>
  import('@/components/logs/LogsPage').then((m) => ({ default: m.LogsPage })),
)
const PlatformConfigPage = lazy(() =>
  import('@/components/platform/PlatformConfigPage').then((m) => ({
    default: m.PlatformConfigPage,
  })),
)
const SettingsPage = lazy(() =>
  import('@/components/settings/SettingsPage').then((m) => ({ default: m.SettingsPage })),
)
const ModelSettingsPage = lazy(() =>
  import('@/components/settings/ModelSettingsPage').then((m) => ({
    default: m.ModelSettingsPage,
  })),
)
import { useCrawlerLogs, useCrawlerStatus, usePlatformRunOptions } from '@/hooks/useCrawler'
import { useLogWebSocket, useStatusWebSocket } from '@/hooks/useWebSocket'
import { useNotificationStream } from '@/hooks/useNotificationStream'
import { downloadApi } from '@/lib/api'
import { readTabFromHash, tabHash, type AppTab } from '@/lib/nav'
import { platformAuthApi } from '@/lib/api'
import { useThemeStore } from '@/store/themeStore'
import { usePlatformConfigStore } from '@/store/platformConfigStore'
import { useNavTabsStore } from '@/store/navTabsStore'
import type { AppNotification } from '@/types/notification'

function PageFallback() {
  const { t } = useTranslation()
  return (
    <div className="flex h-full min-h-[240px] items-center justify-center gap-2 text-[12.5px] text-ink-muted">
      <Loader2 className="h-3.5 w-3.5 animate-spin" />
      {t('boot.loadingPage')}
    </div>
  )
}

function Workbench() {
  const [envChecked, setEnvChecked] = useState(() => isEnvChecked())
  const [showDisclaimer, setShowDisclaimer] = useState(false)
  const [tab, setTab] = useState<AppTab>(() => readTabFromHash(window.location.hash))
  const [dataRunId, setDataRunId] = useState<string | null>(null)
  const [composeFocusTask, setComposeFocusTask] = useState<string | null>(null)
  // 从发布页点未登录平台进来时，发布设置页直接选中该平台；侧边栏正常进入时为空
  const [publishSettingsPlatform, setPublishSettingsPlatform] = useState('')
  // 合成台的片段、裁切与输出设置都在组件内，切走就卸载会全丢；首次进入后保持挂载
  const [composeVisited, setComposeVisited] = useState(() => tab === 'compose')
  const setPlatformConfigPlatform = usePlatformConfigStore((state) => state.setPlatform)
  const setDownloadsTab = useNavTabsStore((state) => state.setDownloadsTab)
  const crawlScope = useNavTabsStore((state) => state.crawlScope)
  const queryClient = useQueryClient()
  const notifiedExpiredAuthRef = useRef<Set<string>>(new Set())

  useCrawlerStatus()
  useCrawlerLogs()
  useEventBus()
  usePlatformRunOptions()
  useLogWebSocket()
  useStatusWebSocket()
  useNotificationStream()

  useEffect(() => {
    const onHashChange = () => setTab(readTabFromHash(window.location.hash))
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  useEffect(() => {
    if (tab === 'compose') setComposeVisited(true)
  }, [tab])

  const goto = (next: AppTab) => {
    setTab(next)
    if (window.location.hash !== tabHash(next)) {
      window.location.hash = tabHash(next)
    }
  }

  const handleTabChange = (next: AppTab) => {
    setDataRunId(null)
    // 发布设置页的定位只在「从发布页跳过来」时有意义，侧边栏进入要回到默认选中
    if (next === 'publish-settings') setPublishSettingsPlatform('')
    goto(next)
  }

  const goPublishSettings = (platform?: string) => {
    handleTabChange('publish-settings')
    setPublishSettingsPlatform(platform ?? '')
  }

  const handleShowData = (runId?: string) => {
    setDataRunId(runId ?? null)
    setDownloadsTab('social')
    goto('library')
  }

  // 登录态失效时，从采集页或收藏页跳到平台配置的对应平台
  const handleGoPlatformConfig = (platform?: string) => {
    if (platform) setPlatformConfigPlatform(platform)
    handleTabChange('platform-config')
  }

  useEffect(() => {
    const sniffPlatformTokens = async () => {
      try {
        const res = await platformAuthApi.sniff()
        const platforms = res.data?.platforms || []
        void queryClient.invalidateQueries({ queryKey: ['platformAuth'] })
        const newlyExpired = platforms.filter((item) => {
          if (!item.configured) return false
          if (item.state !== 'expired' && item.state !== 'incomplete') return false
          const dedupKey = `${item.platform}:${item.updated_at || 'none'}`
          return !notifiedExpiredAuthRef.current.has(dedupKey)
        })
        if (newlyExpired.length > 0) {
          for (const item of newlyExpired) {
            notifiedExpiredAuthRef.current.add(`${item.platform}:${item.updated_at || 'none'}`)
          }
          const platformLabelMap: Record<string, string> = {
            xhs: '小红书',
            dy: '抖音',
            ks: '快手',
            bili: 'B站',
            wb: '微博',
            tieba: '百度贴吧',
            zhihu: '知乎',
            tt: '今日头条',
            ytb: 'YouTube',
            iqiyi: '爱奇艺',
            youku: '优酷',
            qq: '腾讯视频',
            mgtv: '芒果TV',
            pan_quark: '夸克网盘',
            pan_uc: 'UC 网盘',
          }
          const names = newlyExpired.map(
            (item) => platformLabelMap[item.platform] || item.platform,
          )
          const firstPlatform = newlyExpired[0].platform
          toast.warning('⚠️ 平台登录凭证已失效', {
            description: `检测到「${names.join('、')}」登录凭证已失效，如需使用相关平台请到平台账号登录管理更新凭证。`,
            duration: 10000,
            closeButton: true,
            action: {
              label: '前往更新凭证',
              onClick: () => handleGoPlatformConfig(firstPlatform),
            },
          })
        }
      } catch {
        // ignore transient sniff errors
      }
    }
    const initialTimer = window.setTimeout(() => {
      void sniffPlatformTokens()
    }, 5000)
    const intervalTimer = window.setInterval(
      () => {
        void sniffPlatformTokens()
      },
      30 * 60 * 1000,
    )
    return () => {
      window.clearTimeout(initialTimer)
      window.clearInterval(intervalTimer)
    }
  }, [queryClient])

  const handleNotificationAction = (notification: AppNotification) => {
    const action = notification.action
    switch (action?.kind) {
      case 'crawl_run':
        handleTabChange('tasks')
        break
      case 'download_job':
        setDownloadsTab('web')
        handleTabChange('downloads')
        if (action.ref && notification.type === 'download.completed') {
          void downloadApi.revealJob(action.ref).catch(() => undefined)
        } else if (action.ref && notification.type === 'download.failed') {
          void downloadApi.retry(action.ref).catch(() => undefined)
        }
        break
      case 'watermark_task':
        setDownloadsTab('web')
        handleTabChange('downloads')
        break
      case 'library':
        handleTabChange('library')
        break
      case 'video_task':
        handleTabChange('video')
        break
      case 'video_compose':
        setComposeFocusTask(action.ref ?? null)
        handleTabChange('compose')
        break
      case 'publish':
        handleTabChange('publish')
        break
      case 'platform_login':
        handleGoPlatformConfig(action.ref)
        break
      default:
        handleTabChange('tasks')
    }
  }

  const handleLicenseAccept = () => {
    setShowDisclaimer(false)
  }
  const [commandOpen, setCommandOpen] = useState(false)
  const [commandMode, setCommandMode] = useState<'search' | 'ai'>('search')
  const [mobileNavOpen, setMobileNavOpen] = useState(false)

  return (
    <div className="flex h-[100dvh] flex-col overflow-hidden bg-app-bg">
      {showDisclaimer && <LicenseDisclaimer onAccept={handleLicenseAccept} />}

      {!showDisclaimer && !envChecked && (
        <EnvironmentCheck onCheckComplete={() => setEnvChecked(true)} />
      )}

      <BrandBar
        onNotificationAction={handleNotificationAction}
        onOpenSearch={() => {
          setCommandMode('search')
          setCommandOpen(true)
        }}
        onOpenAiCommander={() => {
          setCommandMode('ai')
          setCommandOpen(true)
        }}
        onToggleMobileMenu={() => setMobileNavOpen((v) => !v)}
      />

      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        initialMode={commandMode}
        onNavigate={(targetTab, hit) => {
          if (hit.kind === 'material') {
            setDataRunId(hit.id)
          }
          handleTabChange(targetTab)
        }}
      />

      <div className="flex min-h-0 flex-1">
        <NavRail
          tab={tab}
          onTabChange={handleTabChange}
          mobileOpen={mobileNavOpen}
          onCloseMobile={() => setMobileNavOpen(false)}
        />

        <main className="min-h-0 min-w-0 flex-1 overflow-hidden">
          <Suspense fallback={<PageFallback />}>
            {tab === 'library' && (
            <LibraryPage
              focusTarget={dataRunId}
              onConsumeFocusTarget={() => setDataRunId(null)}
              onGoPublish={() => handleTabChange('publish')}
              onGoVoices={() => handleTabChange('voices')}
            />
          )}
          {tab === 'discover' && (
            <DiscoverPage
              onGoPlatformConfig={handleGoPlatformConfig}
              onGoLibrary={() => handleTabChange('library')}
            />
          )}
          {tab === 'briefing' && (
            <BriefingPage
              onGoModelSettings={() => handleTabChange('models')}
              onGoKnowledge={() => handleTabChange('knowledge')}
              onGoCrawl={() => handleTabChange('crawl')}
              onGoPublish={() => handleTabChange('publish')}
            />
          )}
          {tab === 'crawl' && (
            <CrawlPage
              scope={crawlScope === 'foreign' ? 'foreign' : 'domestic'}
              onShowLogs={() => handleTabChange('logs')}
              onShowData={handleShowData}
              onGoPlatformConfig={handleGoPlatformConfig}
            />
          )}
          {tab === 'video' && <VideoSitePage />}
          {tab === 'web' && (
            <WebCrawlPage onGoLibrary={() => handleTabChange('library')} />
          )}
          {tab === 'pan' && <PanContentPage />}
          {tab === 'music' && <MusicPage />}
          {tab === 'live' && (
            <LivePage
              onGoLiveSettings={() => handleTabChange('live-settings')}
              onGoHighlights={() => handleTabChange('highlights')}
            />
          )}
          {tab === 'live-settings' && (
            <LiveSettingsPage onGoLive={() => handleTabChange('live')} />
          )}
          {tab === 'tasks' && (
            <TasksPage
              onGoToCrawl={() => handleTabChange('crawl')}
              onGoToSettings={() => handleTabChange('settings')}
              onGoPlatformConfig={handleGoPlatformConfig}
              onShowLogs={() => handleTabChange('logs')}
              onShowData={handleShowData}
            />
          )}
          {tab === 'workflows' && <WorkflowPage />}
          {tab === 'downloads' && (
            <DownloadsPage
              dataRunId={dataRunId}
              onGoToCrawl={() => handleTabChange('crawl')}
              onGoParse={() => handleTabChange('web')}
              onGoMusic={() => handleTabChange('music')}
              onGoPublish={() => handleTabChange('publish')}
            />
          )}
          {tab === 'favorites' && (
            <FavoritesPage
              onGoToCrawl={() => handleTabChange('crawl')}
              onGoToData={() => handleShowData()}
              onGoToTasks={() => handleTabChange('tasks')}
              onGoPlatformConfig={handleGoPlatformConfig}
              onGoPublish={() => handleTabChange('publish')}
            />
          )}
          {tab === 'knowledge' && (
            <KnowledgePage onGoVoices={() => handleTabChange('voices')} />
          )}
          {tab === 'ebooks' && <EbooksPage onGoVoices={() => handleTabChange('voices')} />}
          {tab === 'private-content' && <PrivateContentPage />}
          {tab === 'yt-insights' && (
            <YoutubeInsightsPage
              onGoSettings={goPublishSettings}
              onGoHighlights={() => handleTabChange('highlights')}
            />
          )}
          {tab === 'voices' && <VoicesPage />}
          {composeVisited && (
            <div className={tab === 'compose' ? 'h-full' : 'hidden'}>
              <ComposePage
                focusTaskId={composeFocusTask}
                onConsumeFocus={() => setComposeFocusTask(null)}
                onGoLibrary={() => handleTabChange('library')}
                onGoPublish={() => handleTabChange('publish')}
                active={tab === 'compose'}
              />
            </div>
          )}
          {tab === 'highlights' && (
            <HighlightsPage
              onGoLibrary={() => handleTabChange('library')}
              onGoPublish={() => handleTabChange('publish')}
              onGoCompose={() => handleTabChange('compose')}
            />
          )}
          {tab === 'image-maker' && <ImageMakerPage />}
          {tab === 'publish' && (
            <PublishPage
              onGoSettings={goPublishSettings}
              onGoLibrary={() => handleTabChange('library')}
            />
          )}
          {tab === 'logs' && <LogsPage />}
          {tab === 'platform-config' && <PlatformConfigPage />}
          {tab === 'publish-settings' && (
            <PublishSettingsPage
              onGoPlatformConfig={handleGoPlatformConfig}
              focusPlatform={publishSettingsPlatform}
            />
          )}
          {tab === 'models' && <ModelSettingsPage />}
          {tab === 'settings' && (
            <SettingsPage onGoQueue={() => handleTabChange('tasks')} />
          )}
          </Suspense>
        </main>
      </div>

      <MusicPlayerHost />
      <GlobalEbookAudioBar />

      <AppFooter onShowDisclaimer={() => setShowDisclaimer(true)} />

      <NotificationToasts onAction={handleNotificationAction} />
    </div>
  )
}

function isOverlayRoute(): boolean {
  if (typeof window === 'undefined') return false
  return window.location.hash.startsWith('#/overlay/')
}

function App() {
  const [overlayMode, setOverlayMode] = useState(() => isOverlayRoute())
  const resolvedTheme = useThemeStore((state) => state.resolvedTheme)
  useEffect(() => {
    const onHashChange = () => setOverlayMode(isOverlayRoute())
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  if (overlayMode) {
    return (
      <Suspense fallback={null}>
        <ObsOverlayPage />
      </Suspense>
    )
  }

  return (
    <div className="flex h-[100dvh] flex-col overflow-hidden bg-app-bg">
      <Workbench />

      <Toaster
        position="top-right"
        theme={resolvedTheme}
        toastOptions={{
          className: 'font-sans text-[13px]',
          style: {
            borderRadius: '10px',
            border: '1px solid rgb(var(--app-line))',
            background: 'rgb(var(--app-surface))',
            color: 'rgb(var(--app-ink))',
            boxShadow: '0 12px 32px -8px rgb(20 20 18 / 0.18)',
          },
        }}
      />
    </div>
  )
}

export default App
