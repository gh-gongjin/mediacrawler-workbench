import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  AlertCircle,
  Check,
  CheckSquare,
  FileText,
  FolderOpen,
  Loader2,
  Music2,
  Pause,
  Play,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { musicApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { MusicLibraryResult, MusicLibraryTrack } from '@/types/music'
import {
  formatDuration,
  formatSize,
  musicMediaUrl,
  qualityLabel,
  toPlayerTrack,
} from '@/components/music/musicUtils'
import { useMusicPlayerStore } from '@/store/musicPlayerStore'
import { formatWhen } from './format'
import { LibrarySearch, matchesQuery } from './LibrarySearch'
import { MusicCollections } from './MusicCollections'

function TrackThumb({
  track,
  className = 'h-9 w-9 rounded-md',
}: {
  track: MusicLibraryTrack
  className?: string
}) {
  const [broken, setBroken] = useState(false)
  const src = track.cover_path
    ? musicMediaUrl(track.cover_path)
    : track.cover
      ? musicApi.coverUrl(track.cover)
      : ''

  useEffect(() => {
    setBroken(false)
  }, [src])

  if (src && !broken) {
    return (
      <img
        src={src}
        alt=""
        loading="lazy"
        onError={() => setBroken(true)}
        className={cn('shrink-0 border border-line object-cover', className)}
      />
    )
  }
  return (
    <span
      className={cn(
        'flex shrink-0 items-center justify-center border border-line bg-app-surface-3 text-ink-faint',
        className,
      )}
    >
      <Music2 className="h-4 w-4" />
    </span>
  )
}

interface GroupView {
  key: string
  label: string
  path: string
  count: number
  size: number
  tracks: MusicLibraryTrack[]
}

/** 选择模式下的勾选标记：不用 input，曲目行与左侧栏都能安全嵌套。 */
function PickMark({ checked }: { checked: boolean }) {
  return (
    <span
      className={cn(
        'flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border transition-colors',
        checked ? 'border-ink bg-ink' : 'border-line-strong bg-app-surface',
      )}
      aria-hidden="true"
    >
      <Check
        className={cn(
          'h-3 w-3 text-app-surface transition-opacity',
          checked ? 'opacity-100' : 'opacity-0',
        )}
      />
    </span>
  )
}

interface DeleteRequest {
  tracks: MusicLibraryTrack[]
  title: string
}

function artistGroupsOf(result: MusicLibraryResult | undefined): GroupView[] {
  return (result?.groups ?? []).map((group) => ({
    key: group.artist,
    label: group.artist,
    path: group.path,
    count: group.count,
    size: group.size,
    tracks: group.tracks,
  }))
}

function platformGroupsOf(result: MusicLibraryResult | undefined): GroupView[] {
  const listed = result?.platform_groups ?? []
  if (listed.length > 0) {
    return listed.map((group) => ({
      key: group.platform_label || group.platform,
      label: group.platform_label || group.platform,
      path: group.path,
      count: group.count,
      size: group.size,
      tracks: group.tracks,
    }))
  }
  // 旧服务没有平台分组时按曲目的平台标签现场归并，避免切到按平台后一片空白
  const merged = new Map<string, GroupView>()
  for (const group of result?.groups ?? []) {
    for (const track of group.tracks) {
      const label = track.platform_label || track.platform
      let target = merged.get(label)
      if (!target) {
        target = { key: label, label, path: '', count: 0, size: 0, tracks: [] }
        merged.set(label, target)
      }
      target.count += 1
      target.size += track.size
      target.tracks.push(track)
    }
  }
  return [...merged.values()]
}

function filterGroups(groups: GroupView[], query: string): GroupView[] {
  if (!query.trim()) return groups
  return groups
    .map((group) => {
      if (matchesQuery(query, group.label)) return group
      const tracks = group.tracks.filter((track) =>
        matchesQuery(query, track.title, track.artist, track.album, track.platform_label),
      )
      return {
        ...group,
        count: tracks.length,
        size: tracks.reduce((sum, track) => sum + track.size, 0),
        tracks,
      }
    })
    .filter((group) => group.tracks.length > 0)
}

interface MusicLibraryProps {
  onGoMusic: () => void
}

export function MusicLibrary({ onGoMusic }: MusicLibraryProps) {
  const { t, i18n } = useTranslation('download')
  const queryClient = useQueryClient()
  const [query, setQuery] = useState('')
  const [view, setView] = useState<'list' | 'group' | 'collection'>('group')
  const [groupBy, setGroupBy] = useState<'platform' | 'artist'>('platform')
  const [selectedGroup, setSelectedGroup] = useState('')
  const [selectedTrackId, setSelectedTrackId] = useState('')
  const [selecting, setSelecting] = useState(false)
  const [pickedIds, setPickedIds] = useState<string[]>([])
  const [deleteRequest, setDeleteRequest] = useState<DeleteRequest | null>(null)
  const currentTrackId = useMusicPlayerStore((state) => state.queue[state.index]?.id ?? '')
  const playerPlaying = useMusicPlayerStore((state) => state.playing)
  const playTracks = useMusicPlayerStore((state) => state.play)
  const togglePlayback = useMusicPlayerStore((state) => state.toggle)
  const closePlayer = useMusicPlayerStore((state) => state.close)

  const libraryQuery = useQuery({
    queryKey: ['musicLibrary'],
    queryFn: async () => {
      const { data } = await musicApi.library()
      return data
    },
    staleTime: 10000,
    refetchInterval: 20000,
  })

  useEffect(() => {
    if (!currentTrackId || !libraryQuery.data) return
    const exists = libraryQuery.data.groups.some((group) =>
      group.tracks.some((track) => track.id === currentTrackId),
    )
    if (!exists) closePlayer()
  }, [libraryQuery.data, currentTrackId, closePlayer])

  const artistGroups = useMemo(
    () => artistGroupsOf(libraryQuery.data),
    [libraryQuery.data],
  )
  const platformGroups = useMemo(
    () => platformGroupsOf(libraryQuery.data),
    [libraryQuery.data],
  )
  const groups = useMemo(
    () => filterGroups(groupBy === 'platform' ? platformGroups : artistGroups, query),
    [artistGroups, groupBy, platformGroups, query],
  )
  const flatTracks = useMemo(() => groups.flatMap((group) => group.tracks), [groups])
  const activeGroup = useMemo(
    () => groups.find((group) => group.key === selectedGroup) ?? null,
    [groups, selectedGroup],
  )
  // 分组视图右侧平铺当前歌手；没选或选中的歌手被搜索过滤掉时回落到全部
  const gridTracks = activeGroup ? activeGroup.tracks : flatTracks
  const gridSize = activeGroup
    ? activeGroup.size
    : groups.reduce((sum, group) => sum + group.size, 0)
  const selectedTrack =
    flatTracks.find((track) => track.id === selectedTrackId) ?? flatTracks[0] ?? null

  const pickedSet = useMemo(() => new Set(pickedIds), [pickedIds])
  const pickedTracks = useMemo(
    () => flatTracks.filter((track) => pickedSet.has(track.id)),
    [flatTracks, pickedSet],
  )
  const allGridPicked =
    gridTracks.length > 0 && gridTracks.every((track) => pickedSet.has(track.id))

  // 切分组 / 视图 / 搜索词时退出选择：隐藏的勾选项不能被一起删掉
  useEffect(() => {
    setSelecting(false)
    setPickedIds((previous) => (previous.length ? [] : previous))
  }, [view, groupBy, selectedGroup, query])

  // 曲库刷新后摘掉已经不存在的勾选，避免工具栏上挂着幽灵计数
  useEffect(() => {
    if (!selecting) return
    const alive = new Set(flatTracks.map((track) => track.id))
    setPickedIds((previous) =>
      previous.every((id) => alive.has(id))
        ? previous
        : previous.filter((id) => alive.has(id)),
    )
  }, [flatTracks, selecting])

  const embedMutation = useMutation({
    mutationFn: async (tracks: MusicLibraryTrack[]) =>
      (await musicApi.embedTracks(tracks.map((t) => t.path))).data,
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['musicLibrary'] })
      toast.success(`元数据补嵌完成：更新 ${res.updated} 首，跳过 ${res.skipped} 首`)
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const transcodeMutation = useMutation({
    mutationFn: async (tracks: MusicLibraryTrack[]) =>
      (await musicApi.transcodeTracks(tracks.map((t) => t.path), 'mp3', '320k')).data,
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['musicLibrary'] })
      toast.success(`转码完成：生成 ${res.converted} 首，跳过 ${res.skipped} 首`)
    },
    onError: (err) => toast.error(getApiErrorMessage(err)),
  })

  const deleteMutation = useMutation({
    mutationFn: async (tracks: MusicLibraryTrack[]) => {
      // 正在播放的成品被 <audio> 占着，Windows 会拒绝删除：先停播，稍等句柄释放
      const paths = new Set(tracks.map((track) => track.path))
      const player = useMusicPlayerStore.getState()
      if (player.queue.some((track) => paths.has(track.path))) {
        player.close()
        await new Promise((resolve) => setTimeout(resolve, 180))
      }
      return (await musicApi.deleteTracks([...paths])).data
    },
    onSuccess: (result, tracks) => {
      const failedPaths = new Set(result.failed.map((item) => item.path))
      const deleted = tracks.filter((track) => !failedPaths.has(track.path))
      const deletedIds = new Set(deleted.map((track) => track.id))
      setDeleteRequest(null)
      setSelectedTrackId((previous) => (deletedIds.has(previous) ? '' : previous))
      setSelecting(result.failed.length > 0)
      setPickedIds((previous) => previous.filter((id) => !deletedIds.has(id)))
      void Promise.all([
        queryClient.invalidateQueries({ queryKey: ['musicLibrary'] }),
        queryClient.invalidateQueries({ queryKey: ['musicCollections'] }),
        queryClient.invalidateQueries({ queryKey: ['libraryTotal'] }),
        queryClient.invalidateQueries({ queryKey: ['libraryItems'] }),
      ])
      if (result.failed.length > 0) {
        toast.warning(t('music.deleted', { count: result.deleted }), {
          description: t('music.deletePartial', {
            count: result.failed.length,
            message: result.failed[0]?.reason ?? '',
          }),
        })
      } else {
        toast.success(t('music.deleted', { count: result.deleted }))
      }
    },
    onError: (error) => {
      toast.error(t('music.deleteFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const togglePick = (trackId: string) => {
    setPickedIds((previous) =>
      previous.includes(trackId)
        ? previous.filter((id) => id !== trackId)
        : [...previous, trackId],
    )
  }

  const togglePickAll = () => {
    setPickedIds(
      allGridPicked ? [] : gridTracks.map((track) => track.id),
    )
  }

  const leaveSelect = () => {
    setSelecting(false)
    setPickedIds([])
  }

  const askDeleteTrack = (track: MusicLibraryTrack) => {
    setDeleteRequest({
      tracks: [track],
      title: t('music.deleteTitle', { title: track.title }),
    })
  }

  const askDeletePicked = () => {
    if (pickedTracks.length === 0) return
    setDeleteRequest({
      tracks: pickedTracks,
      title: t('music.deleteTitleBatch', { count: pickedTracks.length }),
    })
  }

  const askDeleteGroup = () => {
    if (!activeGroup || gridTracks.length === 0) return
    setDeleteRequest({
      tracks: gridTracks,
      title: t('music.deleteTitleGroup', {
        name: activeGroup.label,
        count: gridTracks.length,
      }),
    })
  }

  const deleteSize = deleteRequest
    ? deleteRequest.tracks.reduce((sum, track) => sum + track.size, 0)
    : 0

  const openFolder = async (path: string) => {
    try {
      await musicApi.openFolder(path)
    } catch (error) {
      toast.error(t('music.revealFailed', { message: getApiErrorMessage(error) }))
    }
  }

  const togglePlay = (track: MusicLibraryTrack) => {
    if (currentTrackId === track.id) {
      togglePlayback()
      return
    }
    if (!track.media_path) {
      toast.error(t('music.playFailed'))
      return
    }
    playTracks(gridTracks.map(toPlayerTrack), track.id)
  }

  const trackQualityLabel = (track: MusicLibraryTrack) =>
    qualityLabel(track.quality, track.ext, track.bitrate, t('music.unknownQuality'))

  const when = (iso: string) =>
    iso ? formatWhen(iso, i18n.language, t('music.today'), t('music.yesterday')) : ''

  /** 三个视图共用页签；窄面板下不换行、横向可滚，避免拆字。 */
  const renderTabs = () => (
    <div
      className="inline-flex max-w-full overflow-x-auto rounded-lg border border-line bg-app-surface-2 p-0.5"
      role="tablist"
      aria-label={t('group.viewLabel')}
    >
      {(['group', 'list', 'collection'] as const).map((value) => {
        const active = view === value
        const label =
          value === 'group'
            ? t('group.viewLabel')
            : value === 'list'
              ? t('group.listLabel')
              : t('collections.tabLabel')
        return (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={active}
            data-music-view={value}
            onClick={() => setView(value)}
            className={cn(
              'shrink-0 whitespace-nowrap rounded-[6px] px-1.5 py-1 text-[11px] transition-colors sm:px-2.5 sm:text-[12px]',
              active
                ? 'bg-app-surface-3 font-medium text-ink'
                : 'text-ink-muted hover:text-ink',
            )}
          >
            {label}
          </button>
        )
      })}
    </div>
  )

  if (libraryQuery.isLoading) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-[12.5px] text-ink-muted">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t('music.loading')}
      </div>
    )
  }

  if (libraryQuery.isError) {
    return (
      <section className="panel flex min-h-0 flex-1 flex-col items-center justify-center gap-2 px-6 py-16 text-center">
        <AlertCircle className="h-5 w-5 text-ink-muted" />
        <p className="text-[12.5px] font-medium text-ink">{t('music.loadFailed')}</p>
        <p className="text-[11.5px] text-ink-muted">
          {getApiErrorMessage(libraryQuery.error)}
        </p>
        <Button
          variant="outline"
          size="sm"
          className="mt-1"
          onClick={() => void libraryQuery.refetch()}
        >
          <RefreshCw className="h-3.5 w-3.5" />
          {t('music.retry')}
        </Button>
      </section>
    )
  }

  if ((libraryQuery.data?.total ?? 0) === 0) {
    // 曲库空了也保留歌单入口：成品被删的歌单仍要能查看 / 换源恢复。
    return (
      <div className="flex min-h-0 flex-1 flex-col gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2">{renderTabs()}</div>
        {view === 'collection' ? (
          <MusicCollections library={libraryQuery.data} />
        ) : (
          <section className="panel flex min-h-0 flex-1 flex-col items-center justify-center px-6 py-16 text-center">
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
              <Music2 className="h-4 w-4" />
            </span>
            <p className="mt-2.5 text-[12.5px] font-medium text-ink">{t('music.empty')}</p>
            <p className="mt-1 text-[11.5px] text-ink-muted">{t('music.emptyHint')}</p>
            <Button variant="outline" size="sm" className="mt-3" onClick={onGoMusic}>
              {t('music.goMusic')}
            </Button>
          </section>
        )}
      </div>
    )
  }

  const renderTrackRow = (track: MusicLibraryTrack) => {
    const playing = playerPlaying && currentTrackId === track.id
    const picked = pickedSet.has(track.id)
    return (
      <div
        key={track.id}
        role={selecting ? 'checkbox' : undefined}
        aria-checked={selecting ? picked : undefined}
        aria-label={selecting ? track.title : undefined}
        onClick={selecting ? () => togglePick(track.id) : undefined}
        className={cn(
          'flex items-center gap-3 px-3 py-2 transition-colors',
          selecting ? 'cursor-pointer' : 'hover:bg-app-surface-2',
          selecting && picked && 'bg-app-surface-2',
        )}
      >
        {selecting ? (
          <span className="flex h-7 w-7 shrink-0 items-center justify-center">
            <PickMark checked={picked} />
          </span>
        ) : (
          <button
            type="button"
            onClick={() => togglePlay(track)}
            aria-label={playing ? t('music.pause') : t('music.play')}
            title={playing ? t('music.pause') : t('music.play')}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-line text-ink-muted transition-colors hover:border-line-strong hover:text-ink"
          >
            {playing ? (
              <Pause className="h-3 w-3" />
            ) : (
              <Play className="ml-0.5 h-3 w-3" />
            )}
          </button>
        )}
        <TrackThumb track={track} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-[12.5px] font-medium text-ink">{track.title}</div>
          <div className="mt-0.5 flex min-w-0 items-center gap-2 text-[11px] text-ink-faint">
            {track.album && (
              <span className="truncate" title={track.album}>
                {track.album}
              </span>
            )}
            <span className="shrink-0">
              {track.platform_label || track.platform}
            </span>
            <span className="shrink-0">{when(track.collected_at)}</span>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2 text-[11px] text-ink-faint">
          {track.has_lyrics && (
            <span className="flex items-center gap-0.5" title={t('music.lyrics')}>
              <FileText className="h-3 w-3" />
              LRC
            </span>
          )}
          <span className="num w-14 text-right">{formatDuration(track.duration)}</span>
          <span className="num w-16 text-right">{formatSize(track.size)}</span>
          <span className="rounded border border-line bg-app-surface-3 px-1.5 py-0.5 font-medium text-ink-secondary">
            {trackQualityLabel(track)}
          </span>
        </div>
        {!selecting && (
          <>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-7 w-7 shrink-0 text-ink-faint hover:bg-bad-soft hover:text-bad"
              aria-label={t('music.delete')}
              title={t('music.delete')}
              onClick={(event) => {
                event.stopPropagation()
                askDeleteTrack(track)
              }}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-7 w-7 shrink-0"
              aria-label={t('music.reveal')}
              title={t('music.reveal')}
              onClick={(event) => {
                event.stopPropagation()
                void openFolder(track.path)
              }}
            >
              <FolderOpen className="h-3.5 w-3.5" />
            </Button>
          </>
        )}
      </div>
    )
  }

  const renderRailRow = (track: MusicLibraryTrack) => {
    const active = selectedTrack?.id === track.id
    const picked = pickedSet.has(track.id)
    return (
      <button
        key={track.id}
        type="button"
        onClick={() => (selecting ? togglePick(track.id) : setSelectedTrackId(track.id))}
        aria-pressed={selecting ? picked : undefined}
        className={cn(
          'flex items-center gap-2 rounded-md px-1.5 py-1.5 text-left transition-colors',
          selecting && picked
            ? 'bg-app-surface-3'
            : active && !selecting
              ? 'bg-app-surface-3'
              : 'hover:bg-app-surface-2',
        )}
      >
        {selecting && <PickMark checked={picked} />}
        <TrackThumb track={track} className="h-8 w-8 rounded-md" />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[12px] font-medium text-ink">
            {track.title}
          </span>
          <span className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-ink-faint">
            <span className="truncate">{track.artist}</span>
            <span className="num shrink-0">{formatDuration(track.duration)}</span>
          </span>
        </span>
      </button>
    )
  }

  const renderGroupRow = (key: string, label: string, path: string, count: number, size: number) => {
    const isAll = key === ''
    const active = isAll ? !activeGroup : activeGroup?.key === key
    return (
      <div
        key={isAll ? '__all__' : key}
        className={cn(
          'flex items-center gap-1 rounded-md px-1 py-1.5 transition-colors',
          active && 'bg-app-surface-3',
        )}
      >
        <button
          type="button"
          onClick={() => setSelectedGroup(key)}
          className="min-w-0 flex-1 truncate rounded px-1 text-left text-[12px] font-medium text-ink transition-colors hover:text-ink"
          title={label}
        >
          {label}
        </button>
        <span className="num text-[10.5px] text-ink-faint">{count}</span>
        {size > 0 && (
          <span className="num text-[10.5px] text-ink-faint">{formatSize(size)}</span>
        )}
        <button
          type="button"
          aria-label={t('music.openFolder')}
          title={t('music.openFolder')}
          onClick={() => void openFolder(path)}
          className="ml-auto rounded p-0.5 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
        >
          <FolderOpen className="h-3.5 w-3.5" />
        </button>
      </div>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex flex-none flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {renderTabs()}
          {view === 'group' && (
            <div
              className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5"
              role="tablist"
              aria-label={t('music.groupBy')}
            >
              {(['platform', 'artist'] as const).map((value) => {
                const active = groupBy === value
                return (
                  <button
                    key={value}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    data-music-group-by={value}
                    onClick={() => {
                      setGroupBy(value)
                      setSelectedGroup('')
                    }}
                    className={cn(
                      'rounded-[6px] px-2.5 py-1 text-[12px] transition-colors',
                      active
                        ? 'bg-app-surface-3 font-medium text-ink'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {t(value === 'platform' ? 'music.groupByPlatform' : 'music.groupByArtist')}
                  </button>
                )
              })}
            </div>
          )}
        </div>
        <div className="flex flex-none flex-wrap items-center justify-end gap-2">
          {view !== 'collection' && query.trim() && (
            <span className="num text-[11px] text-ink-faint">
              {t('search.resultCount', { count: flatTracks.length })}
            </span>
          )}
          {view !== 'collection' && (
            <LibrarySearch
              value={query}
              onChange={setQuery}
              placeholder={t('music.search')}
            />
          )}
          {view !== 'collection' && selecting ? (
            <>
              <button
                type="button"
                onClick={togglePickAll}
                disabled={gridTracks.length === 0 || deleteMutation.isPending}
                className="rounded px-1.5 py-1 text-[11.5px] font-medium text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:opacity-50"
              >
                {allGridPicked ? t('music.selectNone') : t('music.selectAll')}
              </button>
              <span className="num text-[11px] text-ink-faint">
                {t('music.selected', { count: pickedTracks.length })}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2.5 text-[11.5px]"
                disabled={pickedTracks.length === 0 || embedMutation.isPending}
                onClick={() => embedMutation.mutate(pickedTracks)}
              >
                {embedMutation.isPending ? '补嵌中…' : '补嵌元数据'}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2.5 text-[11.5px]"
                disabled={pickedTracks.length === 0 || transcodeMutation.isPending}
                onClick={() => transcodeMutation.mutate(pickedTracks)}
              >
                {transcodeMutation.isPending ? '转码中…' : '转为 MP3'}
              </Button>
              <Button
                type="button"
                variant="destructive"
                size="sm"
                className="h-7 gap-1 px-2.5 text-[11.5px]"
                disabled={pickedTracks.length === 0 || deleteMutation.isPending}
                onClick={askDeletePicked}
              >
                <Trash2 className="h-3.5 w-3.5" />
                {deleteMutation.isPending ? t('music.deleting') : t('music.deleteSelected')}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-[11.5px]"
                disabled={deleteMutation.isPending}
                onClick={leaveSelect}
              >
                {t('music.cancelSelect')}
              </Button>
            </>
          ) : (
            <>
              {view !== 'collection' && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2.5 text-[11.5px]"
                  onClick={() => setSelecting(true)}
                >
                  <CheckSquare className="h-3.5 w-3.5" />
                  {t('music.select')}
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2.5 text-[11.5px]"
                onClick={() => void openFolder('')}
              >
                <FolderOpen className="h-3.5 w-3.5" />
                {t('music.openRoot')}
              </Button>
            </>
          )}
        </div>
      </div>

      {view === 'collection' ? (
        <MusicCollections library={libraryQuery.data} />
      ) : groups.length === 0 ? (
        <section className="panel flex min-h-0 flex-1 flex-col items-center justify-center gap-1.5 px-6 py-16 text-center">
          <p className="text-[12.5px] font-medium text-ink">{t('music.noMatch')}</p>
          <p className="text-[11.5px] leading-5 text-ink-muted">{t('music.noMatchHint')}</p>
          <button
            type="button"
            onClick={() => setQuery('')}
            className="mt-1 text-[11.5px] font-medium text-ink-muted underline underline-offset-2 hover:text-ink"
          >
            {t('search.clear')}
          </button>
        </section>
      ) : (
        <div className="grid min-h-0 flex-1 items-start gap-3.5 overflow-y-auto lg:grid-cols-[280px_minmax(0,1fr)] lg:items-stretch lg:overflow-hidden">
          <aside
            className="panel overflow-hidden p-1.5 lg:min-h-0 lg:overflow-y-auto"
            aria-label={t('music.title')}
          >
            {view === 'group' ? (
              <div className="flex flex-col gap-0.5">
                {renderGroupRow(
                  '',
                  t('music.allTracks'),
                  '',
                  groups.reduce((sum, group) => sum + group.count, 0),
                  groups.reduce((sum, group) => sum + group.size, 0),
                )}
                {groups.map((group) =>
                  renderGroupRow(group.key, group.label, group.path, group.count, group.size),
                )}
              </div>
            ) : (
              <div className="flex flex-col gap-0.5">{flatTracks.map(renderRailRow)}</div>
            )}
          </aside>

          {view === 'group' ? (
            <section className="panel overflow-hidden lg:flex lg:min-h-0 lg:flex-col">
              <div className="flex flex-none flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
                <div className="flex min-w-0 items-baseline gap-2">
                  <h2 className="min-w-0 truncate text-[13px] font-semibold tracking-tight text-ink">
                    {activeGroup ? activeGroup.label : t('music.allTracks')}
                  </h2>
                  <span className="num flex-none text-[11px] text-ink-faint">
                    {t('music.count', { count: gridTracks.length })}
                  </span>
                  {gridSize > 0 && (
                    <span className="num flex-none text-[11px] text-ink-faint">
                      {formatSize(gridSize)}
                    </span>
                  )}
                </div>
                <div className="flex flex-none items-center gap-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 shrink-0 gap-1 px-2 text-[11px]"
                    title={t('music.openFolder')}
                    onClick={() => void openFolder(activeGroup ? activeGroup.path : '')}
                  >
                    <FolderOpen className="h-3.5 w-3.5" />
                    {t('music.openFolder')}
                  </Button>
                  {activeGroup && !selecting && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 shrink-0 gap-1 px-2 text-[11px] text-bad hover:bg-bad-soft hover:text-bad"
                      title={t('music.deleteGroup')}
                      onClick={askDeleteGroup}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      {t('music.deleteGroup')}
                    </Button>
                  )}
                </div>
              </div>
              {gridTracks.length === 0 ? (
                <div className="flex flex-col items-center justify-center gap-2.5 px-6 py-16 text-center">
                  <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                    <Music2 className="h-4 w-4" />
                  </span>
                  <p className="text-[12.5px] font-medium text-ink">{t('music.noMatch')}</p>
                  <p className="text-[11.5px] text-ink-muted">{t('music.noMatchHint')}</p>
                </div>
              ) : (
                <div className="divide-y divide-line lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
                  {gridTracks.map(renderTrackRow)}
                </div>
              )}
            </section>
          ) : selectedTrack ? (
            <section className="panel lg:min-h-0 lg:overflow-y-auto">
              <div className="flex items-start gap-4 p-5">
                <TrackThumb track={selectedTrack} className="h-24 w-24 rounded-lg" />
                <div className="min-w-0 flex-1">
                  <h2 className="truncate text-[15px] font-semibold tracking-tight text-ink">
                    {selectedTrack.title}
                  </h2>
                  <p className="mt-1 truncate text-[12px] text-ink-muted">
                    {selectedTrack.artist}
                  </p>
                  {selectedTrack.album && (
                    <p className="mt-0.5 truncate text-[11.5px] text-ink-faint">
                      {selectedTrack.album}
                    </p>
                  )}
                  <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-faint">
                    <span>{selectedTrack.platform_label || selectedTrack.platform}</span>
                    <span className="rounded border border-line bg-app-surface-3 px-1.5 py-0.5 font-medium text-ink-secondary">
                      {trackQualityLabel(selectedTrack)}
                    </span>
                    <span className="num">{formatDuration(selectedTrack.duration)}</span>
                    <span className="num">{formatSize(selectedTrack.size)}</span>
                    <span>{when(selectedTrack.collected_at)}</span>
                    {selectedTrack.has_lyrics && (
                      <span className="flex items-center gap-0.5">
                        <FileText className="h-3 w-3" />
                        LRC
                      </span>
                    )}
                  </div>
                  <div className="mt-4 flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      className="h-7 gap-1 px-2.5 text-[11.5px]"
                      onClick={() => togglePlay(selectedTrack)}
                    >
                      {playerPlaying && currentTrackId === selectedTrack.id ? (
                        <>
                          <Pause className="h-3.5 w-3.5" />
                          {t('music.pause')}
                        </>
                      ) : (
                        <>
                          <Play className="h-3.5 w-3.5" />
                          {t('music.play')}
                        </>
                      )}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2.5 text-[11.5px]"
                      onClick={() => void openFolder(selectedTrack.path)}
                    >
                      <FolderOpen className="h-3.5 w-3.5" />
                      {t('music.openFolder')}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2.5 text-[11.5px] text-bad hover:border-bad/30 hover:bg-bad-soft"
                      onClick={() => askDeleteTrack(selectedTrack)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      {t('music.delete')}
                    </Button>
                  </div>
                </div>
              </div>
            </section>
          ) : (
            <section className="panel flex min-h-0 flex-1 flex-col items-center justify-center gap-1.5 px-6 py-16 text-center">
              <p className="text-[12.5px] font-medium text-ink">{t('music.noMatch')}</p>
              <p className="text-[11.5px] text-ink-muted">{t('music.noMatchHint')}</p>
            </section>
          )}
        </div>
      )}

      <Dialog
        open={deleteRequest !== null}
        onOpenChange={(open) => {
          if (!open && !deleteMutation.isPending) setDeleteRequest(null)
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{deleteRequest?.title ?? ''}</DialogTitle>
            <DialogDescription>
              {deleteRequest && deleteRequest.tracks.length > 1
                ? t('music.deleteDescriptionBatch', {
                    count: deleteRequest.tracks.length,
                    size: formatSize(deleteSize),
                  })
                : t('music.deleteDescription')}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5 rounded-lg border border-line bg-app-surface-2 px-3.5 py-3 text-[12px] leading-[1.6] text-ink-secondary">
            <p>{t('music.deleteNote')}</p>
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={deleteMutation.isPending}
              onClick={() => setDeleteRequest(null)}
            >
              {t('music.cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={deleteMutation.isPending || !deleteRequest}
              onClick={() => {
                if (deleteRequest) deleteMutation.mutate(deleteRequest.tracks)
              }}
            >
              {deleteMutation.isPending ? t('music.deleting') : t('music.confirmDelete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
