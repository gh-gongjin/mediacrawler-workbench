import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  AlertCircle,
  Check,
  Download,
  FolderOpen,
  ListMusic,
  Loader2,
  Music2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { musicApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type {
  MusicCollection,
  MusicCollectionTrack,
  MusicLibraryResult,
  MusicLibraryTrack,
} from '@/types/music'
import {
  formatDuration,
  formatSize,
  musicMediaUrl,
  qualityLabel,
  toPlayerTrack,
} from '@/components/music/musicUtils'
import { useMusicPlayerStore } from '@/store/musicPlayerStore'
import { LibrarySearch, matchesQuery } from './LibrarySearch'

/** 曲库的 Windows 反斜杠路径 → 歌单用的相对 posix 路径。 */
function pathKey(raw: string): string {
  return raw
    .replace(/\\/g, '/')
    .replace(/\/+/g, '/')
    .replace(/^\.\//, '')
}

function CollectionThumb({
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

interface MusicCollectionsProps {
  library: MusicLibraryResult | undefined
}

export function MusicCollections({ library }: MusicCollectionsProps) {
  const { t } = useTranslation('download')
  const [selectedId, setSelectedId] = useState('')
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [renaming, setRenaming] = useState(false)
  const [renameValue, setRenameValue] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [addOpen, setAddOpen] = useState(false)
  const [addQuery, setAddQuery] = useState('')
  const [recoveryOpen, setRecoveryOpen] = useState('')
  const [inlineError, setInlineError] = useState('')
  const [busy, setBusy] = useState(false)

  const currentTrackId = useMusicPlayerStore((state) => state.queue[state.index]?.id ?? '')
  const playerPlaying = useMusicPlayerStore((state) => state.playing)
  const playTracks = useMusicPlayerStore((state) => state.play)
  const togglePlayback = useMusicPlayerStore((state) => state.toggle)

  const collectionsQuery = useQuery({
    queryKey: ['musicCollections'],
    queryFn: async () => (await musicApi.collections()).data,
    staleTime: 5000,
  })

  const collections = collectionsQuery.data?.collections ?? []
  const active: MusicCollection | null =
    collections.find((item) => item.collection_id === selectedId) ??
    collections[0] ??
    null

  const libraryTracks = useMemo(() => {
    const map = new Map<string, MusicLibraryTrack>()
    for (const group of library?.groups ?? []) {
      for (const track of group.tracks) map.set(pathKey(track.path), track)
    }
    return [...map.values()]
  }, [library])

  const inCollection = useMemo(
    () => new Set((active?.tracks ?? []).map((track) => pathKey(track.path))),
    [active],
  )

  const addCandidates = useMemo(() => {
    const rows = libraryTracks.filter(
      (track) =>
        !inCollection.has(pathKey(track.path)) &&
        matchesQuery(addQuery, track.title, track.artist, track.album, track.platform_label),
    )
    return rows.slice(0, 60)
  }, [addQuery, inCollection, libraryTracks])

  /** 所有反馈都落在页面内：计数变化、行内说明、行内确认条；不新增顶部提示条。 */
  const apply = async (action: () => Promise<unknown>) => {
    if (busy) return
    setBusy(true)
    setInlineError('')
    try {
      await action()
      await collectionsQuery.refetch()
    } catch (error) {
      setInlineError(
        t('collections.saveFailed', { message: getApiErrorMessage(error) }),
      )
    } finally {
      setBusy(false)
    }
  }

  const resetPanelState = () => {
    setAddOpen(false)
    setAddQuery('')
    setRecoveryOpen('')
    setConfirmDelete(false)
    setRenaming(false)
    setInlineError('')
  }

  const createCollection = () => {
    const name = newName.trim()
    if (!name) {
      setInlineError(t('collections.nameEmpty'))
      return
    }
    if ([...name].length > 40) {
      setInlineError(t('collections.nameTooLong'))
      return
    }
    void apply(async () => {
      const { data } = await musicApi.createCollection(name)
      setCreating(false)
      setNewName('')
      setSelectedId(data.collection.collection_id)
      resetPanelState()
    })
  }

  const renameCollection = () => {
    if (!active) return
    const name = renameValue.trim()
    if (!name) {
      setInlineError(t('collections.nameEmpty'))
      return
    }
    void apply(async () => {
      await musicApi.updateCollection(active.collection_id, { name })
      setRenaming(false)
    })
  }

  const deleteCollection = () => {
    if (!active) return
    void apply(async () => {
      await musicApi.deleteCollection(active.collection_id)
      setSelectedId('')
      resetPanelState()
    })
  }

  const togglePlay = (track: MusicCollectionTrack) => {
    if (currentTrackId === track.id) {
      togglePlayback()
      return
    }
    if (!track.media_path) {
      setInlineError(t('music.playFailed'))
      return
    }
    const playable = (active?.tracks ?? []).filter(
      (entry) => !entry.missing && entry.media_path,
    )
    playTracks(playable.map(toPlayerTrack), track.id)
  }

  const qualityOf = (track: MusicCollectionTrack) =>
    qualityLabel(track.quality, track.ext, track.bitrate, t('music.unknownQuality'))

  if (collectionsQuery.isLoading) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-[12.5px] text-ink-muted">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t('music.loading')}
      </div>
    )
  }

  if (collectionsQuery.isError) {
    return (
      <section className="panel flex min-h-0 flex-1 flex-col items-center justify-center gap-2 px-6 py-16 text-center">
        <AlertCircle className="h-5 w-5 text-ink-muted" />
        <p className="text-[12.5px] font-medium text-ink">{t('collections.loadFailed')}</p>
        <p className="text-[11.5px] text-ink-muted">
          {getApiErrorMessage(collectionsQuery.error)}
        </p>
        <Button
          variant="outline"
          size="sm"
          className="mt-1"
          onClick={() => void collectionsQuery.refetch()}
        >
          <RefreshCw className="h-3.5 w-3.5" />
          {t('collections.retry')}
        </Button>
      </section>
    )
  }

  const renderCollectionRow = (track: MusicCollectionTrack) => {
    const playing = playerPlaying && currentTrackId === track.id
    const expanded = recoveryOpen === track.path
    return (
      <div
        key={track.path}
        data-collection-row=""
        data-missing={track.missing ? 'true' : 'false'}
      >
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 px-3 py-2 transition-colors hover:bg-app-surface-2">
          <button
            type="button"
            disabled={track.missing}
            onClick={() => togglePlay(track)}
            aria-label={playing ? t('music.pause') : t('music.play')}
            title={track.missing ? t('collections.missing') : t('music.play')}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-line text-ink-muted transition-colors hover:border-line-strong hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
          >
            {playing ? <Pause className="h-3 w-3" /> : <Play className="ml-0.5 h-3 w-3" />}
          </button>
          <div className="hidden shrink-0 sm:block">
            <CollectionThumb track={track} />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 items-center gap-1.5">
              <span className="truncate text-[12.5px] font-medium text-ink">
                {track.title}
              </span>
              {track.missing && (
                <span
                  data-missing-badge=""
                  className="shrink-0 rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-medium text-amber-700"
                >
                  {t('collections.missing')}
                </span>
              )}
            </div>
            <div className="mt-0.5 flex min-w-0 items-center gap-2 text-[11px] text-ink-faint">
              <span className="truncate">{track.artist || '--'}</span>
              {track.platform_label && (
                <span className="shrink-0">{track.platform_label}</span>
              )}
              <span className="shrink-0">{formatDuration(track.duration)}</span>
            </div>
          </div>
          <div className="hidden shrink-0 items-center gap-2 text-[11px] text-ink-faint sm:flex">
            <span className="num w-14 text-right">{formatSize(track.size)}</span>
            <span className="rounded border border-line bg-app-surface-3 px-1.5 py-0.5 font-medium text-ink-secondary">
              {qualityOf(track)}
            </span>
          </div>
          {/* 窄面板主区只有约 214px：动作整行下沉，标题不会被挤没，行级入口也不会被裁 */}
          <div className="flex w-full shrink-0 items-center justify-end gap-1 sm:w-auto">
            {track.missing ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                data-collection-action="recover"
                className="h-7 shrink-0 gap-1 px-2 text-[11px]"
                onClick={() => setRecoveryOpen(expanded ? '' : track.path)}
              >
                <RotateCcw className="h-3 w-3" />
                {expanded ? t('collections.close') : t('collections.recovery')}
              </Button>
            ) : (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-7 w-7 shrink-0"
                aria-label={t('music.reveal')}
                title={t('music.reveal')}
                onClick={() => void musicApi.openFolder(track.path)}
              >
                <FolderOpen className="h-3.5 w-3.5" />
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              size="icon"
              data-collection-action="remove"
              className="h-7 w-7 shrink-0"
              aria-label={t('collections.remove')}
              title={t('collections.remove')}
              disabled={busy}
              onClick={() =>
                void apply(() =>
                  musicApi.updateCollection(active!.collection_id, {
                    remove_paths: [track.path],
                  }),
                )
              }
            >
              <X className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
        {expanded && (
          <div
            data-recovery-panel=""
            className="border-t border-line bg-app-surface-2 px-3 py-2.5"
          >
            <p className="text-[11.5px] font-medium text-ink">
              {t('collections.recoveryTitle', { count: track.recovery.length })}
            </p>
            <p className="mt-0.5 text-[11px] text-ink-muted">
              {t('collections.recoveryHint')}
            </p>
            {track.recovery.length === 0 ? (
              <p className="mt-2 text-[11px] text-ink-faint">
                {t('collections.recoveryEmpty')}
              </p>
            ) : (
              <div className="mt-2 flex flex-col gap-1.5">
                {track.recovery.map((candidate) => (
                  <div
                    key={candidate.path}
                    className="flex items-center gap-2 rounded-md border border-line bg-app-surface px-2 py-1.5"
                  >
                    <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">
                      {candidate.title}
                    </span>
                    <span className="shrink-0 text-[10.5px] text-ink-faint">
                      {candidate.platform_label || candidate.platform}
                    </span>
                    <span className="num shrink-0 text-[10.5px] text-ink-faint">
                      {formatSize(candidate.size)}
                    </span>
                    <Button
                      type="button"
                      size="sm"
                      data-collection-action="use-this"
                      className="h-6 shrink-0 gap-1 px-2 text-[10.5px]"
                      disabled={busy}
                      onClick={() =>
                        void apply(async () => {
                          await musicApi.updateCollection(active!.collection_id, {
                            replace: { from: track.path, to: candidate.path },
                          })
                          setRecoveryOpen('')
                        })
                      }
                    >
                      <Check className="h-3 w-3" />
                      {t('collections.useThis')}
                    </Button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    )
  }

  return (
    <div className="grid min-h-0 flex-1 items-start gap-3.5 overflow-y-auto lg:grid-cols-[280px_minmax(0,1fr)] lg:items-stretch lg:overflow-hidden">
      <aside
        className="panel overflow-hidden p-1.5 lg:min-h-0 lg:overflow-y-auto"
        aria-label={t('collections.title')}
      >
        <div className="flex items-center justify-between px-1.5 py-1">
          <span className="text-[11.5px] font-medium text-ink-muted">
            {t('collections.title')}
          </span>
          <button
            type="button"
            data-collection-action="new"
            aria-label={t('collections.new')}
            title={t('collections.new')}
            onClick={() => {
              setCreating(true)
              setInlineError('')
            }}
            className="rounded p-1 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>
        {creating && (
          <div className="flex items-center gap-1 px-1.5 py-1" data-collection-create="">
            <input
              type="text"
              autoFocus
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') createCollection()
                if (event.key === 'Escape') {
                  setCreating(false)
                  setNewName('')
                }
              }}
              placeholder={t('collections.newPlaceholder')}
              aria-label={t('collections.newPlaceholder')}
              className="h-7 min-w-0 flex-1 rounded-md border border-line bg-app-surface-2 px-2 text-[11.5px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none"
            />
            <Button
              type="button"
              size="sm"
              data-collection-action="create"
              className="h-7 shrink-0 px-2 text-[11px]"
              disabled={busy}
              onClick={createCollection}
            >
              {t('collections.create')}
            </Button>
            <button
              type="button"
              aria-label={t('collections.cancel')}
              onClick={() => {
                setCreating(false)
                setNewName('')
              }}
              className="shrink-0 rounded p-1 text-ink-faint hover:text-ink"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
        {collections.length === 0 ? (
          <div className="px-2 py-8 text-center">
            <p className="text-[12px] font-medium text-ink">{t('collections.empty')}</p>
            <p className="mt-1 text-[11px] leading-5 text-ink-muted">
              {t('collections.emptyHint')}
            </p>
          </div>
        ) : (
          <div className="mt-1 flex flex-col gap-0.5">
            {collections.map((item) => {
              const selected = active?.collection_id === item.collection_id
              return (
                <button
                  key={item.collection_id}
                  type="button"
                  data-collection-item={item.collection_id}
                  onClick={() => {
                    setSelectedId(item.collection_id)
                    resetPanelState()
                  }}
                  className={cn(
                    'flex items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors',
                    selected ? 'bg-app-surface-3' : 'hover:bg-app-surface-2',
                  )}
                >
                  <ListMusic className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
                  <span className="min-w-0 flex-1 truncate text-[12px] font-medium text-ink">
                    {item.name}
                  </span>
                  {item.missing_count > 0 && (
                    <span className="num shrink-0 rounded bg-amber-500/15 px-1 text-[10px] text-amber-700">
                      {item.missing_count}
                    </span>
                  )}
                  <span className="num shrink-0 text-[10.5px] text-ink-faint">
                    {item.count}
                  </span>
                </button>
              )
            })}
          </div>
        )}
      </aside>

      <section className="panel overflow-hidden lg:flex lg:min-h-0 lg:flex-col">
        {!active ? (
          <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
            <ListMusic className="h-5 w-5 text-ink-muted" />
            <p className="text-[12.5px] font-medium text-ink">{t('collections.empty')}</p>
            <p className="text-[11.5px] text-ink-muted">{t('collections.emptyHint')}</p>
          </div>
        ) : (
          <>
            <div className="flex flex-none flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
              <div className="flex min-w-0 flex-wrap items-baseline gap-2">
                {renaming ? (
                  <div className="flex items-center gap-1" data-collection-rename="">
                    <input
                      type="text"
                      autoFocus
                      value={renameValue}
                      onChange={(event) => setRenameValue(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') renameCollection()
                        if (event.key === 'Escape') setRenaming(false)
                      }}
                      className="h-7 w-40 rounded-md border border-line bg-app-surface-2 px-2 text-[12px] text-ink focus:border-line-strong focus:outline-none"
                    />
                    <Button
                      type="button"
                      size="sm"
                      className="h-7 px-2 text-[11px]"
                      disabled={busy}
                      onClick={renameCollection}
                    >
                      {t('collections.save')}
                    </Button>
                    <button
                      type="button"
                      onClick={() => setRenaming(false)}
                      className="rounded p-1 text-ink-faint hover:text-ink"
                      aria-label={t('collections.cancel')}
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ) : (
                  <h2 className="min-w-0 truncate text-[13px] font-semibold tracking-tight text-ink">
                    {active.name}
                  </h2>
                )}
                <span className="num flex-none text-[11px] text-ink-faint">
                  {t('collections.count', { count: active.count })}
                </span>
                {active.missing_count > 0 && (
                  <span
                    data-missing-count=""
                    className="flex-none rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10.5px] font-medium text-amber-700"
                  >
                    {t('collections.missingCount', { count: active.missing_count })}
                  </span>
                )}
              </div>
              {/* 窄面板（430px 下主区仅 ~214px）要能收缩换行，避免按钮被裁掉 */}
              <div className="flex min-w-0 flex-wrap items-center gap-1">
                <Button
                  type="button"
                  variant={addOpen ? 'default' : 'outline'}
                  size="sm"
                  data-collection-action="add-tracks"
                  className="h-7 gap-1 px-2 text-[11px]"
                  onClick={() => setAddOpen((value) => !value)}
                >
                  <Plus className="h-3 w-3" />
                  {addOpen ? t('collections.addClose') : t('collections.addTracks')}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-collection-action="export-m3u8"
                  className="h-7 gap-1 px-2 text-[11px]"
                  onClick={() => {
                    window.open(musicApi.exportCollectionUrl(active.collection_id, 'm3u8'), '_blank')
                  }}
                >
                  <Download className="h-3 w-3" />
                  M3U8
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-collection-action="export-zip"
                  className="h-7 gap-1 px-2 text-[11px]"
                  onClick={() => {
                    window.open(musicApi.exportCollectionUrl(active.collection_id, 'zip'), '_blank')
                  }}
                >
                  <Download className="h-3 w-3" />
                  ZIP
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-collection-action="rename"
                  className="h-7 gap-1 px-2 text-[11px]"
                  onClick={() => {
                    setRenameValue(active.name)
                    setRenaming(true)
                    setInlineError('')
                  }}
                >
                  {t('collections.rename')}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-collection-action="delete"
                  className="h-7 gap-1 px-2 text-[11px]"
                  onClick={() => {
                    setConfirmDelete(true)
                    setInlineError('')
                  }}
                >
                  <Trash2 className="h-3 w-3" />
                  {t('collections.delete')}
                </Button>
              </div>
            </div>

            {inlineError && (
              <div
                data-inline-note=""
                className="flex items-start gap-2 border-b border-line bg-app-surface-2 px-4 py-2 text-[11.5px] text-ink"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" />
                <span className="min-w-0 flex-1">{inlineError}</span>
                <button
                  type="button"
                  onClick={() => setInlineError('')}
                  className="shrink-0 text-ink-faint hover:text-ink"
                  aria-label={t('collections.close')}
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {confirmDelete && (
              <div
                data-collection-confirm=""
                className="flex flex-wrap items-center gap-2 border-b border-line bg-app-surface-2 px-4 py-2.5"
              >
                <span className="min-w-0 flex-1 text-[11.5px] text-ink">
                  <span className="font-medium">
                    {t('collections.deleteTitle', { name: active.name })}
                  </span>
                  <span className="ml-1.5 text-ink-muted">
                    {t('collections.deleteHint')}
                  </span>
                </span>
                <Button
                  type="button"
                  size="sm"
                  data-collection-action="confirm-delete"
                  className="h-7 shrink-0 px-2 text-[11px]"
                  disabled={busy}
                  onClick={deleteCollection}
                >
                  {t('collections.confirmDelete')}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 shrink-0 px-2 text-[11px]"
                  onClick={() => setConfirmDelete(false)}
                >
                  {t('collections.cancel')}
                </Button>
              </div>
            )}

            {addOpen && (
              <div
                data-collection-add=""
                className="flex flex-none flex-col gap-2 border-b border-line bg-app-surface-2 px-4 py-2.5"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <LibrarySearch
                    value={addQuery}
                    onChange={setAddQuery}
                    placeholder={t('collections.addSearch')}
                    className="min-w-[120px] flex-1 [&_input]:max-w-full"
                  />
                  <span className="num text-[11px] text-ink-faint">
                    {t('collections.addAll', { count: addCandidates.length })}
                  </span>
                </div>
                <div className="max-h-[220px] overflow-y-auto rounded-md border border-line bg-app-surface">
                  {addCandidates.length === 0 ? (
                    <p className="px-3 py-4 text-center text-[11.5px] text-ink-muted">
                      {t('collections.addEmpty')}
                    </p>
                  ) : (
                    addCandidates.map((track) => (
                      <div
                        key={track.path}
                        className="flex items-center gap-2 border-b border-line px-2.5 py-1.5 last:border-b-0"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-[11.5px] font-medium text-ink">
                            {track.title}
                          </div>
                          <div className="truncate text-[10.5px] text-ink-faint">
                            {track.artist}
                            {track.platform_label ? ` · ${track.platform_label}` : ''}
                          </div>
                        </div>
                        <span className="num hidden shrink-0 text-[10.5px] text-ink-faint sm:inline">
                          {formatDuration(track.duration)}
                        </span>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          data-collection-action="add"
                          className="h-6 shrink-0 gap-1 px-2 text-[10.5px]"
                          disabled={busy}
                          onClick={() =>
                            void apply(() =>
                              musicApi.updateCollection(active.collection_id, {
                                add_paths: [track.path],
                              }),
                            )
                          }
                        >
                          <Plus className="h-3 w-3" />
                          {t('collections.add')}
                        </Button>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {active.count === 0 ? (
              <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                  <Music2 className="h-4 w-4" />
                </span>
                <p className="text-[12.5px] font-medium text-ink">
                  {t('collections.emptyTracks')}
                </p>
                <p className="text-[11.5px] text-ink-muted">
                  {t('collections.emptyTracksHint')}
                </p>
              </div>
            ) : (
              <div className="divide-y divide-line lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
                {active.tracks.map(renderCollectionRow)}
              </div>
            )}
          </>
        )}
      </section>
    </div>
  )
}
