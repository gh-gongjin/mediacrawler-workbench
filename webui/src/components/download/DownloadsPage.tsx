import { useIsFetching, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useDataSummary } from '@/hooks/useCrawler'
import { useLinkDownloads } from '@/hooks/useDownloads'
import { useNavTabsStore, type DownloadsTab } from '@/store/navTabsStore'
import { libraryApi, contentApi, musicApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import { LinkDownloadPage } from './LinkDownloadPage'
import { MusicLibrary } from './MusicLibrary'
import { SocialLibrary } from './SocialLibrary'

const DOWNLOAD_TABS: { id: DownloadsTab; labelKey: string }[] = [
  { id: 'social', labelKey: 'tabs.social' },
  { id: 'video', labelKey: 'tabs.video' },
  { id: 'web', labelKey: 'tabs.web' },
  { id: 'music', labelKey: 'tabs.music' },
]

const REFRESH_KEYS = [
  'dataSummary',
  'socialLibrary',
  'socialLibraryCount',
  'libraryTotal',
  'contentFavorites',
  'contentSavedTotal',
  'contentSavedList',
  'linkDownloads',
  'linkDownloadGroups',
  'musicLibrary',
]

interface DownloadsPageProps {
  dataRunId: string | null
  onGoToCrawl: () => void
  onGoParse: () => void
  onGoMusic: () => void
  onGoPublish?: () => void
}

export function DownloadsPage({
  dataRunId,
  onGoToCrawl,
  onGoParse,
  onGoMusic,
  onGoPublish,
}: DownloadsPageProps) {
  const { t, i18n } = useTranslation('download')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()
  const tab = useNavTabsStore((state) => state.downloadsTab)
  const setDownloadsTab = useNavTabsStore((state) => state.setDownloadsTab)

  const { data: summary } = useDataSummary()
  const { data: videoDownloads } = useLinkDownloads('video')
  const { data: webDownloads } = useLinkDownloads('web')
  // 网页页签的角标 = 已下载媒体 + 已保存文章（limit=1 只为拿 total）
  const { data: savedTotal } = useQuery({
    queryKey: ['contentSavedTotal'],
    queryFn: async () => {
      const { data } = await contentApi.recent(1)
      return data.total
    },
    staleTime: 30000,
  })
  // 素材库把 RSS 订阅归到网页，社交页签的角标要跟它对齐，不能用笔记总数
  const { data: socialCount } = useQuery({
    queryKey: ['socialLibraryCount'],
    queryFn: async () => {
      const { data } = await libraryApi.getItems({ page: 1, page_size: 1 })
      return data.summary.sources.social
    },
    staleTime: 30000,
  })
  const { data: musicLibrary } = useQuery({
    queryKey: ['musicLibrary'],
    queryFn: async () => {
      const { data } = await musicApi.library()
      return data
    },
    staleTime: 10000,
  })
  const completedVideo = (videoDownloads?.jobs ?? []).filter(
    (job) => job.status === 'completed',
  ).length
  const completedWeb = (webDownloads?.jobs ?? []).filter(
    (job) => job.status === 'completed' && job.catalog !== 'social',
  ).length

  const counts: Record<DownloadsTab, number> = {
    social: socialCount ?? summary?.notes ?? 0,
    video: completedVideo,
    web: completedWeb + (savedTotal ?? 0),
    music: musicLibrary?.total ?? 0,
  }

  const refreshing = useIsFetching({
    predicate: (query) => REFRESH_KEYS.includes(String(query.queryKey[0])),
  })

  const refreshAll = () => {
    for (const key of REFRESH_KEYS) {
      void queryClient.invalidateQueries({ queryKey: [key] })
    }
  }

  // 三个页签共用同一套双栏骨架：页头与页签不动，内容自己滚
  const fitViewport = true

  return (
    <div className={cn(fitViewport ? 'flex h-full min-h-0 flex-col' : 'h-full overflow-y-auto')}>
      <div
        className={cn(
          'w-full px-5 py-6 lg:px-7 lg:py-7',
          fitViewport && 'flex min-h-0 flex-1 flex-col',
        )}
      >
        <header className="mb-4 flex flex-none flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('nav.downloads', { ns: 'common' })}
            </h1>
          </div>
          <Button variant="outline" size="sm" onClick={refreshAll} disabled={refreshing > 0}>
            <RefreshCw className={cn('h-3.5 w-3.5', refreshing > 0 && 'animate-spin')} />
            {tc('action.refresh')}
          </Button>
        </header>

        <div
          className="mb-4 inline-flex flex-none items-center gap-0.5 rounded-lg bg-app-surface-3 p-0.5"
          role="tablist"
          aria-label={t('tabs.label')}
        >
          {DOWNLOAD_TABS.map(({ id, labelKey }) => {
            const active = tab === id
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setDownloadsTab(id)}
                className={cn(
                  'flex items-center gap-1.5 rounded-[7px] px-3 py-1.5 text-[12.5px] transition-colors',
                  active
                    ? 'bg-app-surface font-medium text-ink shadow-sm'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t(labelKey)}
                <span className="num text-[11px] text-ink-faint">{counts[id]}</span>
              </button>
            )
          })}
        </div>

        {tab === 'social' && (
          <SocialLibrary
            locale={i18n.language}
            initialBatchId={dataRunId}
            onGoParse={onGoToCrawl}
            onGoPublish={onGoPublish}
          />
        )}
        {tab === 'video' && (
          <LinkDownloadPage mode="library" entry="video" onGoParse={onGoParse} onGoPublish={onGoPublish} embedded />
        )}
        {tab === 'web' && (
          <LinkDownloadPage mode="library" entry="web" onGoParse={onGoParse} onGoPublish={onGoPublish} embedded />
        )}
        {tab === 'music' && <MusicLibrary onGoMusic={onGoMusic} />}
      </div>
    </div>
  )
}
