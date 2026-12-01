import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery } from '@tanstack/react-query'
import {
  ChevronDown,
  ChevronRight,
  ChevronUp,
  ListMusic,
  Loader2,
  RefreshCw,
} from 'lucide-react'
import { musicApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import { useMusicStore } from '@/store/musicStore'
import type { MusicBrowseEntry, MusicViewId } from '@/types/music'

// 与 MusicPage 的 resolve 结果头保持同一套 kind 口径
const RESOLVE_KINDS = ['song', 'playlist', 'album', 'toplist', 'singer', 'artist']

type BrowseMode = 'toplist' | 'category'

interface BrowseNote {
  tone: 'info' | 'ok' | 'error'
  text: string
  detail?: string
}

/**
 * M2-a 榜单 / 分类歌单入口。三个只读接口只给链接，点开一律复用
 * 既有 /music/resolve，结果落回当前平台视图（必要时先切页签）。
 * 所有反馈都在面板内：计数、行内说明条、卡片 loading；不新增顶部提示条。
 */
export function MusicBrowse({ platform }: { platform: MusicViewId }) {
  const { t } = useTranslation('music')
  const [expanded, setExpanded] = useState(true)
  const [mode, setMode] = useState<BrowseMode>('category')
  const [category, setCategory] = useState('hot')
  const [busyId, setBusyId] = useState<string | null>(null)
  const [note, setNote] = useState<BrowseNote | null>(null)

  const switchPlatform = useMusicStore((state) => state.switchPlatform)
  const beginSearch = useMusicStore((state) => state.beginSearch)
  const applyResults = useMusicStore((state) => state.applyResults)
  const failSearch = useMusicStore((state) => state.failSearch)

  // 聚合页签下两个平台的入口一起展示；汽水由后端返回空 + note
  const browsePlatform = platform === 'all' ? 'all' : platform

  const toplists = useQuery({
    queryKey: ['musicToplists', browsePlatform],
    queryFn: async () => (await musicApi.toplists(browsePlatform)).data,
    enabled: expanded && mode === 'toplist',
    staleTime: 10 * 60 * 1000,
  })
  const categories = useQuery({
    queryKey: ['musicBrowseCategories', browsePlatform],
    queryFn: async () => (await musicApi.playlistCategories(browsePlatform)).data,
    enabled: expanded && mode === 'category',
    staleTime: 10 * 60 * 1000,
  })
  const playlists = useQuery({
    queryKey: ['musicCategoryPlaylists', browsePlatform, category],
    queryFn: async () => (await musicApi.categoryPlaylists(browsePlatform, category, 24)).data,
    enabled: expanded && mode === 'category',
    staleTime: 10 * 60 * 1000,
  })

  const active = mode === 'toplist' ? toplists : playlists
  const items: MusicBrowseEntry[] = active.data?.items ?? []
  const count = active.data?.total ?? 0
  const unsupported = platform === 'soda'

  const openEntry = async (entry: MusicBrowseEntry) => {
    if (busyId) return
    setBusyId(entry.entry_id)
    setNote({ tone: 'info', text: t('browse.opening', { name: entry.name }) })
    // 聚合视图下点任何入口都留在「全部平台」：结果行自带平台徽标，入队也按
    // track.platform 分组，没必要把用户甩到单平台页签。只有当前已是某个具体
    // 平台、却点了别家入口时才切过去，避免页签写着 QQ 却是网易云的整单。
    // zustand 的 set 是同步的，切完平台后 beginSearch 记下的就是目标视图。
    if (platform !== 'all' && platform !== entry.platform) {
      switchPlatform(entry.platform)
    }
    const token = beginSearch()
    try {
      const { data } = await musicApi.resolve(entry.platform, entry.url)
      const title = data.title || entry.name
      const applied = applyResults(token, {
        searched: '',
        resolved: {
          kind: RESOLVE_KINDS.includes(data.kind) ? data.kind : 'link',
          title,
          total: data.total || data.tracks.length,
        },
        results: data.tracks,
      })
      if (applied) {
        setNote({
          tone: 'ok',
          text: t('browse.opened', { name: title, count: data.tracks.length }),
        })
      }
    } catch (error) {
      if (failSearch(token)) {
        setNote({
          tone: 'error',
          text: t('browse.openFailed'),
          detail: getApiErrorMessage(error),
        })
      }
    } finally {
      setBusyId(null)
    }
  }

  const categoryLabel = (id: string, fallback: string) =>
    t(`browse.category.${id}`, { defaultValue: fallback })

  return (
    <section className="panel" data-browse-panel="">
      <div className="flex min-w-0 flex-wrap items-center gap-2 px-3 py-2 sm:px-4 sm:py-2.5">
        <ListMusic className="h-4 w-4 shrink-0 text-ink-faint" />
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5 sm:gap-2">
            <span className="block min-w-0 truncate text-[12px] font-medium text-ink sm:text-[12.5px]">
              {t('browse.title')}
            </span>
            <span
              data-browse-count=""
              className="shrink-0 rounded border border-line bg-app-surface-3 px-1.5 py-0.5 text-[10px] font-medium text-ink-secondary"
            >
              <span className="sm:hidden">{count}</span>
              <span className="hidden sm:inline">
                {t('browse.entryCount', { count })}
              </span>
            </span>
          </div>
          {/* 430px 下 main 只有约 214px，副标题会挤成四行，窄屏收敛掉 */}
          <p className="mt-0.5 hidden text-[11px] text-ink-faint sm:block">
            {t('browse.subtitle')}
          </p>
        </div>
        <button
          type="button"
          data-browse-toggle=""
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
          className="flex shrink-0 items-center gap-1 rounded-md border border-line bg-app-surface px-2 py-1 text-[11px] text-ink-secondary transition-colors hover:text-ink"
        >
          {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          <span className="hidden sm:inline">
            {expanded ? t('browse.collapse') : t('browse.expand')}
          </span>
        </button>
      </div>

      {expanded && (
        <div className="border-t border-line px-3 py-2.5 sm:px-4 sm:py-3">
          <div
            className="inline-flex max-w-full flex-wrap gap-1 rounded-lg border border-line bg-app-surface-2 p-0.5"
            aria-label={t('browse.title')}
          >
            {(['toplist', 'category'] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={mode === value}
                data-browse-mode={value}
                onClick={() => {
                  setMode(value)
                  setNote(null)
                }}
                className={cn(
                  'rounded-[6px] px-2.5 py-1 text-[11.5px] transition-colors',
                  mode === value
                    ? 'bg-app-surface-3 font-medium text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {value === 'toplist' ? t('browse.modeToplist') : t('browse.modeCategory')}
              </button>
            ))}
          </div>

          {mode === 'category' && categories.data?.categories.length ? (
            <div className="mt-2 flex flex-wrap gap-1.5" data-browse-categories="">
              <button
                type="button"
                data-browse-category=""
                onClick={() => setCategory('')}
                className={cn(
                  'rounded-full border px-2 py-0.5 text-[11px] transition-colors',
                  category === ''
                    ? 'border-line-strong bg-app-surface-3 font-medium text-ink'
                    : 'border-line bg-app-surface text-ink-secondary hover:text-ink',
                )}
              >
                {t('browse.all')}
              </button>
              {categories.data.categories.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  data-browse-category={item.id}
                  onClick={() => setCategory(item.id)}
                  className={cn(
                    'rounded-full border px-2 py-0.5 text-[11px] transition-colors',
                    category === item.id
                      ? 'border-line-strong bg-app-surface-3 font-medium text-ink'
                      : 'border-line bg-app-surface text-ink-secondary hover:text-ink',
                  )}
                >
                  {categoryLabel(item.id, item.name)} · {item.count}
                </button>
              ))}
            </div>
          ) : null}

          {note ? (
            <div
              data-browse-note=""
              data-tone={note.tone}
              className={cn(
                'mt-2 rounded-md border px-2.5 py-2 text-[11.5px]',
                note.tone === 'error'
                  ? 'border-red-500/30 bg-red-500/5 text-red-700'
                  : note.tone === 'ok'
                    ? 'border-good/30 bg-good/5 text-good'
                    : 'border-line bg-app-surface-2 text-ink-secondary',
              )}
            >
              <div>{note.text}</div>
              {note.detail ? (
                <div className="mt-0.5 text-[10.5px] text-ink-faint">{note.detail}</div>
              ) : null}
            </div>
          ) : null}

          {active.isLoading ? (
            <div className="mt-2 flex items-center gap-1.5 text-[11px] text-ink-faint">
              <Loader2 className="h-3 w-3 animate-spin" />
              {t('browse.loading')}
            </div>
          ) : active.isError ? (
            <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-ink-secondary">
              <span>{t('browse.loadFailed')}</span>
              <button
                type="button"
                onClick={() => void active.refetch()}
                className="flex items-center gap-1 rounded border border-line px-1.5 py-0.5 hover:text-ink"
              >
                <RefreshCw className="h-3 w-3" />
                {t('browse.retry')}
              </button>
            </div>
          ) : items.length === 0 ? (
            <div className="mt-2 text-[11px] text-ink-faint" data-browse-empty="">
              {unsupported ? t('browse.unsupported') : t('browse.empty')}
            </div>
          ) : (
            <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2 sm:gap-2 xl:grid-cols-3">
              {items.map((entry) => (
                <button
                  key={entry.entry_id}
                  type="button"
                  data-browse-entry=""
                  data-entry-id={entry.entry_id}
                  data-platform={entry.platform}
                  data-kind={entry.kind}
                  disabled={busyId !== null}
                  onClick={() => void openEntry(entry)}
                  className="flex min-w-0 items-center gap-2 rounded-md border border-line bg-app-surface px-2.5 py-2 text-left transition-colors hover:border-line-strong hover:bg-app-surface-2 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[12px] text-ink" title={entry.name}>
                      {entry.name}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1 text-[10px] text-ink-faint">
                      <span className="shrink-0">{t(`tab.${entry.platform}`)}</span>
                      <span>·</span>
                      <span className="shrink-0">
                        {entry.kind === 'toplist'
                          ? t('browse.kindToplist')
                          : t('browse.kindPlaylist')}
                      </span>
                    </div>
                  </div>
                  {busyId === entry.entry_id ? (
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-ink-muted" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
                  )}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
