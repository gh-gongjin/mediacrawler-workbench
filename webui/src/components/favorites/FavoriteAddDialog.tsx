import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import { Check, CloudDownload, Heart, ListVideo, Loader2, Search, Star } from 'lucide-react'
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
import { Switch } from '@/components/ui/switch'
import { contentFavoriteApi, crawlerApi, creatorApi, dataApi } from '@/lib/api'
import { creatorIdOf } from '@/lib/creatorAliases'
import { formatCompactNumber, formatNumber } from '@/lib/format'
import { PLATFORM_CODES } from '@/lib/platforms'
import { extractSpecifiedEntries } from '@/lib/startConfig'
import { parseLimit } from '@/lib/textValues'
import {
  canResolveCreator,
  creatorProfileUrl,
  isAccountId,
  isCreatorResolved,
  parseUrl,
  toCreatorFavoriteId,
} from '@/lib/urlParser'
import { cn } from '@/lib/utils'
import { useCrawlerStore } from '@/store/crawlerStore'
import type {
  CreatorCandidate,
  CreatorFavorite,
  DataRun,
  NoteRecord,
} from '@/types/crawler'

const PLATFORMS = PLATFORM_CODES

function pickExactCandidates(
  candidates: CreatorCandidate[],
  query: string,
): CreatorCandidate[] {
  const needle = query.trim().toLowerCase()
  return candidates.filter((item) =>
    [item.nickname, item.unique_id, item.short_id].some(
      (value) => (value || '').trim().toLowerCase() === needle,
    ),
  )
}

function errorDetail(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (typeof detail === 'string') return detail
  }
  return ''
}

function PlatformField({
  id,
  value,
  onChange,
}: {
  id: string
  value: string
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger id={id} className="mt-1.5 h-8 text-[12px]">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {PLATFORMS.map((platform) => (
          <SelectItem key={platform} value={platform} className="text-[12px]">
            {t(`platform.${platform}`)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

interface CreatorAddDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onSaved: (favorite: CreatorFavorite) => void
}

export function CreatorAddDialog({ open, onOpenChange, onSaved }: CreatorAddDialogProps) {
  const { t, i18n } = useTranslation('favorites')
  const [platform, setPlatform] = useState('dy')
  const [value, setValue] = useState('')
  const [saving, setSaving] = useState(false)
  const [candidates, setCandidates] = useState<CreatorCandidate[]>([])
  const [error, setError] = useState('')

  const favoritesQuery = useQuery({
    queryKey: ['creatorFavorites', 'all'],
    queryFn: async () => {
      const { data } = await creatorApi.listFavorites()
      return data.favorites
    },
    enabled: open,
    staleTime: 15000,
  })

  const savedIds = useMemo(
    () =>
      new Set(
        (favoritesQuery.data ?? [])
          .filter((item) => item.platform === platform)
          .map((item) => item.creator_id),
      ),
    [favoritesQuery.data, platform],
  )

  // A row that still carries a plain name was saved before the account id was
  // known; picking a candidate with that name updates that row instead of
  // adding a second one.
  const savedPendingIds = useMemo(
    () =>
      (favoritesQuery.data ?? [])
        .filter(
          (item) =>
            item.platform === platform && !isAccountId(platform, item.creator_id),
        )
        .map((item) => (item.creator_id || '').trim().toLowerCase())
        .filter(Boolean),
    [favoritesQuery.data, platform],
  )

  const savedAccountNames = useMemo(
    () =>
      new Set(
        (favoritesQuery.data ?? [])
          .filter(
            (item) =>
              item.platform === platform && isAccountId(platform, item.creator_id),
          )
          .flatMap((item) => [
            (item.nickname || '').trim(),
            (item.unique_id || '').trim(),
          ])
          .filter(Boolean)
          .map((value) => value.toLowerCase()),
      ),
    [favoritesQuery.data, platform],
  )

  const reset = () => {
    setPlatform('dy')
    setValue('')
    setSaving(false)
    setCandidates([])
    setError('')
  }

  const handleOpenChange = (next: boolean) => {
    if (!next) reset()
    onOpenChange(next)
  }

  const persistCandidate = async (candidate: CreatorCandidate) => {
    const creatorId = creatorIdOf(candidate)
    const existed = savedIds.has(creatorId)
    const { data } = await creatorApi.saveFavorite({
      platform,
      creator_id: creatorId,
      nickname: candidate.nickname,
      unique_id: candidate.unique_id,
      avatar: candidate.avatar,
      source: creatorProfileUrl(platform, creatorId),
    })
    // A different id back means the row was merged into a known account.
    const merged = data.creator_id !== creatorId
    toast.success(
      existed || merged
        ? t('add.creatorUpdated', { name: data.nickname || data.creator_id })
        : t('add.creatorSaved', { name: data.nickname || data.creator_id }),
    )
    onSaved(data)
    handleOpenChange(false)
  }

  const handlePick = async (candidate: CreatorCandidate) => {
    if (saving) return
    setSaving(true)
    setError('')
    try {
      await persistCandidate(candidate)
    } catch (err) {
      setError(errorDetail(err) || t('add.creatorSaveFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleSubmit = async () => {
    const raw = value.trim()
    if (!raw || saving) return
    setSaving(true)
    setCandidates([])
    setError('')
    try {
      if (canResolveCreator(platform) && !isCreatorResolved(platform, raw)) {
        const parsed = parseUrl(raw, platform)
        if (parsed.isValid && parsed.type === 'video') {
          setError(t('add.creatorNeedProfile'))
          return
        }
        const { data } = await crawlerApi.resolveCreators([raw], platform)
        const result = data.results[0]
        const list = result?.candidates ?? []
        const exact = pickExactCandidates(list, raw)
        if (list.length === 1) {
          await persistCandidate(list[0])
          return
        }
        // Several accounts can share the nickname, so only an unambiguous
        // match is saved straight away; the rest go to the candidate list.
        if (exact.length === 1) {
          await persistCandidate(exact[0])
          return
        }
        if (list.length > 1) {
          setCandidates(list)
          return
        }
        setError(result?.error || t('add.creatorNotFound'))
        return
      }

      const isUrl = /^https?:\/\//i.test(raw)
      const parsed = parseUrl(raw, platform)
      if (isUrl && parsed.type === 'video') {
        setError(t('add.creatorNeedProfile'))
        return
      }
      if ((isUrl && !parsed.isValid) || (!isUrl && !/^[A-Za-z0-9_.-]+$/.test(raw))) {
        setError(t('add.creatorInputInvalid'))
        return
      }
      const creatorId = toCreatorFavoriteId(platform, raw)
      if (!creatorId) {
        setError(t('add.creatorInputInvalid'))
        return
      }
      const isSecUid = platform === 'dy' && creatorId.startsWith('MS4wLjABAAAA')
      const existed = savedIds.has(creatorId)
      const { data } = await creatorApi.saveFavorite({
        platform,
        creator_id: creatorId,
        source: isSecUid
          ? creatorProfileUrl(platform, creatorId)
          : parsed.type === 'creator'
            ? isUrl
              ? raw
              : `https://${raw}`
            : '',
      })
      // A different id back means the row was merged into a known account.
      const merged = data.creator_id !== creatorId
      toast.success(
        existed || merged
          ? t('add.creatorUpdated', { name: data.nickname || data.creator_id })
          : t('add.creatorSaved', { name: data.nickname || data.creator_id }),
      )
      onSaved(data)
      handleOpenChange(false)
    } catch (err) {
      setError(errorDetail(err) || t('add.creatorSaveFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-w-[480px]">
        <DialogHeader>
          <DialogTitle>{t('add.creatorTitle')}</DialogTitle>
          <DialogDescription>{t('add.creatorDescription')}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div>
            <label
              htmlFor="favorite-add-creator-platform"
              className="text-[12px] font-medium text-ink"
            >
              {t('add.platform')}
            </label>
            <PlatformField
              id="favorite-add-creator-platform"
              value={platform}
              onChange={(next) => {
                setPlatform(next)
                setCandidates([])
                setError('')
              }}
            />
          </div>

          <div>
            <label
              htmlFor="favorite-add-creator-value"
              className="text-[12px] font-medium text-ink"
            >
              {t('add.creatorLabel')}
            </label>
            <Input
              id="favorite-add-creator-value"
              value={value}
              autoFocus
              onChange={(event) => {
                setValue(event.target.value)
                setCandidates([])
                setError('')
              }}
              onKeyDown={(event) => {
                if (event.key === 'Enter') void handleSubmit()
              }}
              placeholder={t('add.creatorPlaceholder')}
              className="mt-1.5 h-9"
            />
            <p
              className={cn(
                'mt-1.5 text-[10.5px] leading-[1.55]',
                error ? 'text-bad' : 'text-ink-muted',
              )}
            >
              {error ||
                (platform === 'dy'
                  ? t('add.creatorHintDy')
                  : canResolveCreator(platform)
                    ? t('add.creatorHintResolvable')
                    : t('add.creatorHint'))}
            </p>
          </div>

          {candidates.length > 0 && (
            <div>
              <div className="text-[12px] font-medium text-ink">{t('add.creatorCandidates')}</div>
              <div className="mt-1.5 max-h-[220px] space-y-1.5 overflow-y-auto pr-0.5">
                {candidates.map((candidate) => {
                  const candidateId = creatorIdOf(candidate)
                  const candidateNames = [
                    candidate.nickname,
                    candidate.unique_id,
                  ]
                    .map((value) => (value || '').trim().toLowerCase())
                    .filter(Boolean)
                  const isSaved =
                    savedIds.has(candidateId) ||
                    candidateNames.some((name) =>
                      savedPendingIds.some(
                        (pending) =>
                          pending === name ||
                          (pending.length >= 2 && name.startsWith(pending)),
                      ),
                    )
                  const sameName =
                    !isSaved &&
                    candidateNames.some((name) => savedAccountNames.has(name))
                  return (
                    <button
                      key={candidateId}
                      type="button"
                      disabled={saving}
                      onClick={() => void handlePick(candidate)}
                      className="flex w-full items-center gap-2.5 rounded-lg border border-line bg-app-surface px-2.5 py-2 text-left transition-colors hover:border-line-strong disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      {candidate.avatar ? (
                        <img
                          src={candidate.avatar}
                          alt=""
                          referrerPolicy="no-referrer"
                          className="h-8 w-8 flex-shrink-0 rounded-full border border-line object-cover"
                        />
                      ) : (
                        <span className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full border border-line bg-app-surface-3 text-[12px] font-medium text-ink-muted">
                          {(candidate.nickname || '?').slice(0, 1)}
                        </span>
                      )}
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12px] font-medium text-ink">
                          {candidate.nickname || candidateId}
                        </span>
                        <span className="mt-0.5 block truncate text-[10.5px] text-ink-faint">
                          {candidate.unique_id || candidate.short_id || candidateId}
                          {' · '}
                          {t('add.followers', {
                            value: formatNumber(candidate.follower_count, i18n.language),
                          })}
                        </span>
                      </span>
                      {isSaved ? (
                        <span className="inline-flex flex-shrink-0 items-center gap-0.5 rounded border border-line bg-app-surface-2 px-1 py-0.5 text-[9.5px] font-medium text-ink-secondary">
                          <Check className="h-2.5 w-2.5" />
                          {t('add.creatorSavedBadge')}
                        </span>
                      ) : sameName ? (
                        <span className="flex-shrink-0 rounded border border-line bg-app-surface-2 px-1 py-0.5 text-[9.5px] font-medium text-warn">
                          {t('add.creatorSameNameBadge')}
                        </span>
                      ) : (
                        <Star className="h-3.5 w-3.5 flex-shrink-0 text-ink-faint" />
                      )}
                    </button>
                  )
                })}
              </div>
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => handleOpenChange(false)}>
            {t('add.cancel')}
          </Button>
          <Button onClick={() => void handleSubmit()} disabled={!value.trim() || saving}>
            {saving ? <Loader2 className="animate-spin" /> : <Star />}
            {saving ? t('add.saving') : t('add.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

interface ContentAddDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

// A single pasted post link or Douyin id is eligible for online collection;
// keywords and creator links keep searching the local records only.
function onlinePostTarget(value: string, platform: string): string {
  const entry = extractSpecifiedEntries(value)[0]
  if (!entry) return ''
  if (/^\d{15,25}$/.test(entry)) return entry
  const parsed = parseUrl(entry, platform)
  return parsed.isValid && parsed.type === 'video' ? entry : ''
}

export function ContentAddDialog({ open, onOpenChange }: ContentAddDialogProps) {
  const { t, i18n } = useTranslation('favorites')
  const queryClient = useQueryClient()
  const [platform, setPlatform] = useState('dy')
  const [term, setTerm] = useState('')
  const [query, setQuery] = useState('')
  const [runId, setRunId] = useState('all')
  const [savingId, setSavingId] = useState<string | null>(null)
  const [onlineBusy, setOnlineBusy] = useState(false)
  const [onlineError, setOnlineError] = useState('')
  const [enableComments, setEnableComments] = useState(true)
  const [enableSubComments, setEnableSubComments] = useState(false)
  const [maxComments, setMaxComments] = useState<number | null>(10)

  // Mirror the crawl page's comment settings each time the dialog opens, so the
  // two entry points share defaults without editing the crawl config from here.
  useEffect(() => {
    if (!open) return
    const current = useCrawlerStore.getState().config
    setEnableComments(current.enable_comments)
    setEnableSubComments(current.enable_sub_comments)
    setMaxComments(current.max_comments_count ?? 10)
  }, [open])

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(term.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [term])

  const runsQuery = useQuery({
    queryKey: ['dataRuns'],
    queryFn: async () => {
      const { data } = await dataApi.getRuns()
      return data.runs
    },
    enabled: open,
    staleTime: 15000,
  })
  const runs = useMemo(
    () => (runsQuery.data ?? []).filter((run) => run.platform === platform),
    [runsQuery.data, platform],
  )
  useEffect(() => {
    if (runId !== 'all' && !runs.some((run) => run.id === runId)) setRunId('all')
  }, [runId, runs])

  const batchLabel = (run: DataRun) => {
    const queries = run.queries.map((value) => {
      const text = value.trim()
      return text.length > 24 ? `${text.slice(0, 24)}…` : text
    })
    const queryLabel = queries.length
      ? queries.slice(0, 2).join(i18n.language.startsWith('zh') ? '、' : ', ') +
        (queries.length > 2 ? ` +${queries.length - 2}` : '')
      : run.kind === 'legacy'
        ? t('add.batchLegacy')
        : t('add.batchUntitled')
    const started = run.started_at ? new Date(run.started_at) : null
    const stamp =
      started && !Number.isNaN(started.getTime())
        ? started.toLocaleString(i18n.language, {
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
          })
        : ''
    return [queryLabel, stamp, t('add.batchNotes', { value: run.notes })]
      .filter(Boolean)
      .join(' · ')
  }

  const target = useMemo(() => {
    const entry = extractSpecifiedEntries(query)[0]
    if (!entry) return { noteId: '', text: query }
    if (/^\d{15,25}$/.test(entry)) return { noteId: entry, text: '' }
    const parsed = parseUrl(entry, platform)
    if (parsed.isValid && parsed.type === 'video') {
      return { noteId: parsed.id, text: '' }
    }
    return { noteId: '', text: query }
  }, [platform, query])

  const onlineTarget = useMemo(
    () => onlinePostTarget(term, platform),
    [platform, term],
  )

  const favoritesQuery = useQuery({
    queryKey: ['contentFavorites'],
    queryFn: async () => {
      const { data } = await contentFavoriteApi.list()
      return data.favorites
    },
    enabled: open,
    staleTime: 15000,
  })

  const notesQuery = useQuery({
    queryKey: ['favoriteContentSearch', platform, runId, target.noteId, target.text],
    queryFn: async () => {
      const { data } = await dataApi.getRecords({
        kind: 'note',
        platform,
        run: runId,
        page: 1,
        page_size: 24,
        ...(target.noteId ? { note_id: target.noteId } : target.text ? { q: target.text } : {}),
      })
      return data.items as NoteRecord[]
    },
    enabled: open,
    staleTime: 5000,
  })

  const savedKeys = useMemo(
    () =>
      new Set(
        (favoritesQuery.data ?? []).map(
          (favorite) => `${favorite.platform}:${favorite.note_id}`,
        ),
      ),
    [favoritesQuery.data],
  )
  const notes = notesQuery.data ?? []

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      setPlatform('dy')
      setTerm('')
      setQuery('')
      setRunId('all')
      setSavingId(null)
      setOnlineBusy(false)
      setOnlineError('')
    }
    onOpenChange(next)
  }

  const handleSave = async (note: NoteRecord) => {
    const key = `${platform}:${note.id}`
    if (savingId !== null || savedKeys.has(key)) return
    setSavingId(note.id)
    try {
      await contentFavoriteApi.save(platform, note.id)
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
      toast.success(t('add.contentSaved'))
    } catch (err) {
      toast.error(errorDetail(err) || t('add.contentSaveFailed'))
    } finally {
      setSavingId(null)
    }
  }

  const handleCollectOnline = async () => {
    if (!onlineTarget || onlineBusy) return
    setOnlineBusy(true)
    setOnlineError('')
    try {
      const { data } = await contentFavoriteApi.collectOnline(platform, onlineTarget, {
        enableComments,
        enableSubComments: enableComments && enableSubComments,
        maxComments: enableComments ? maxComments : null,
      })
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
      await queryClient.invalidateQueries({ queryKey: ['dataRuns'] })
      toast.success(t('add.onlineSaved', { name: data.title || data.note_id }))
      setRunId('all')
      setTerm(data.note_id)
      setQuery(data.note_id)
    } catch (err) {
      setOnlineError(errorDetail(err) || t('add.onlineFailed'))
    } finally {
      setOnlineBusy(false)
    }
  }

  const onlineSaved = Boolean(
    target.noteId && savedKeys.has(`${platform}:${target.noteId}`),
  )

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-w-[560px]">
        <DialogHeader>
          <DialogTitle>{t('add.contentTitle')}</DialogTitle>
          <DialogDescription>{t('add.contentDescription')}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-[150px_minmax(0,1fr)]">
            <div>
              <label
                htmlFor="favorite-add-content-platform"
                className="text-[12px] font-medium text-ink"
              >
                {t('add.platform')}
              </label>
              <PlatformField
                id="favorite-add-content-platform"
                value={platform}
                onChange={(next) => {
                  setPlatform(next)
                  setRunId('all')
                  setSavingId(null)
                  setOnlineError('')
                }}
              />
            </div>
            <div>
              <label
                htmlFor="favorite-add-content-batch"
                className="text-[12px] font-medium text-ink"
              >
                {t('add.contentBatch')}
              </label>
              <Select
                value={runId}
                onValueChange={(next) => {
                  setRunId(next)
                  setSavingId(null)
                }}
              >
                <SelectTrigger
                  id="favorite-add-content-batch"
                  className="mt-1.5 h-8 text-[12px]"
                  aria-label={t('add.contentBatch')}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="w-[var(--radix-select-trigger-width)]">
                  <SelectItem value="all" className="text-[12px]">
                    {t('add.batchAll')}
                  </SelectItem>
                  {runs.map((run) => (
                    <SelectItem
                      key={run.id}
                      value={run.id}
                      title={run.queries.join('、')}
                      className="text-[12px]"
                    >
                      <span className="block w-full truncate">{batchLabel(run)}</span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <div>
            <label
              htmlFor="favorite-add-content-search"
              className="text-[12px] font-medium text-ink"
            >
              {t('add.contentSearch')}
            </label>
            <div className="relative mt-1.5">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
              <Input
                id="favorite-add-content-search"
                value={term}
                autoFocus
                onChange={(event) => {
                  setTerm(event.target.value)
                  setOnlineError('')
                }}
                placeholder={t('add.contentSearchPlaceholder')}
                className="h-8 pl-8 pr-8 text-[12px]"
              />
              {notesQuery.isFetching && (
                <Loader2 className="absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 animate-spin text-ink-faint" />
              )}
            </div>
          </div>

          {platform === 'dy' && !onlineSaved && (
            <div className="rounded-lg border border-dashed border-line bg-app-surface-2 px-2.5 py-1.5">
              <div className="flex items-center gap-2">
                <span
                  className={cn(
                    'min-w-0 flex-1 text-[10.5px] leading-[1.5]',
                    onlineError ? 'text-bad' : 'text-ink-faint',
                  )}
                >
                  {onlineError || t('add.onlineHint')}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={!onlineTarget || onlineBusy}
                  onClick={() => void handleCollectOnline()}
                  className="h-7 flex-shrink-0 gap-1 px-2 text-[11px] [&_svg]:size-3"
                >
                  {onlineBusy ? (
                    <Loader2 className="animate-spin" />
                  ) : (
                    <CloudDownload />
                  )}
                  {onlineBusy ? t('add.onlineCollecting') : t('add.onlineAction')}
                </Button>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-line pt-1.5 text-[10.5px] text-ink-muted">
                <span className="inline-flex items-center gap-1.5">
                  <Switch
                    checked={enableComments}
                    onCheckedChange={setEnableComments}
                    aria-label={t('field.comments', { ns: 'config' })}
                  />
                  {t('field.comments', { ns: 'config' })}
                </span>
                <span className="inline-flex items-center gap-1">
                  <Input
                    type="number"
                    min={1}
                    value={maxComments ?? ''}
                    disabled={!enableComments}
                    onChange={(event) => setMaxComments(parseLimit(event.target.value))}
                    aria-label={t('field.maxCommentsPerContent', { ns: 'config' })}
                    title={t('field.maxCommentsPerContentHint', { ns: 'config' })}
                    className="h-6 w-14 px-1.5 text-[11px]"
                  />
                  {t('quantity.perContent', { ns: 'config' })}
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <Switch
                    checked={enableSubComments}
                    onCheckedChange={setEnableSubComments}
                    disabled={!enableComments}
                    aria-label={t('field.subComments', { ns: 'config' })}
                  />
                  {t('field.subComments', { ns: 'config' })}
                </span>
              </div>
            </div>
          )}

          {notesQuery.isLoading ? (
            <div className="flex h-[200px] items-center justify-center gap-2 text-[12px] text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t('add.contentLoading')}
            </div>
          ) : notesQuery.isError ? (
            <div className="flex h-[200px] flex-col items-center justify-center gap-3 text-center">
              <p className="text-[12px] text-ink-muted">{t('add.contentSearchFailed')}</p>
              <Button
                variant="outline"
                size="sm"
                disabled={notesQuery.isFetching}
                onClick={() => void notesQuery.refetch()}
              >
                {t('add.retry')}
              </Button>
            </div>
          ) : notes.length === 0 ? (
            <div className="flex h-[200px] flex-col items-center justify-center px-6 text-center">
              <p className="text-[12.5px] font-medium text-ink">
                {target.noteId
                  ? t('add.contentNotFound')
                  : runId !== 'all'
                    ? t('add.contentBatchEmpty')
                    : t('add.contentNoLocal')}
              </p>
              {!target.noteId && (
                <p className="mt-1 max-w-sm text-[11px] leading-[1.6] text-ink-muted">
                  {runId !== 'all'
                    ? t('add.batchEmptyHint')
                    : t(platform === 'dy' ? 'add.noLocalHintDy' : 'add.noLocalHint')}
                </p>
              )}
            </div>
          ) : (
            <div className="max-h-[320px] overflow-y-auto pr-0.5">
              {notes.map((note) => {
                const key = `${note.platform}:${note.id}`
                const saved = savedKeys.has(key)
                const saving = savingId === note.id
                const cover = note.local_media?.cover?.url || note.media?.[0] || ''
                return (
                  <div
                    key={key}
                    className="flex items-center gap-2.5 border-b border-line py-2 last:border-b-0"
                  >
                    <span className="relative block h-10 w-16 flex-shrink-0 overflow-hidden rounded border border-line bg-app-surface-3">
                      {cover ? (
                        <img
                          src={cover}
                          alt=""
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <span className="flex h-full items-center justify-center text-ink-faint">
                          <ListVideo className="h-4 w-4" />
                        </span>
                      )}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[12px] text-ink">
                        {note.title || note.id}
                      </span>
                      <span className="mt-0.5 flex items-center gap-2 text-[10.5px] text-ink-faint">
                        <span className="truncate">{note.author || '—'}</span>
                        <span className="inline-flex flex-shrink-0 items-center gap-0.5">
                          <Heart className="h-3 w-3" />
                          {formatCompactNumber(note.likes, i18n.language)}
                        </span>
                      </span>
                    </span>
                    <Button
                      type="button"
                      variant={saved ? 'ghost' : 'outline'}
                      size="sm"
                      disabled={saved || savingId !== null}
                      onClick={() => void handleSave(note)}
                      className="h-7 flex-shrink-0 gap-1 px-2 text-[11px] [&_svg]:size-3"
                    >
                      {saved ? (
                        <Check />
                      ) : saving ? (
                        <Loader2 className="animate-spin" />
                      ) : (
                        <Star />
                      )}
                      {saved ? t('add.saved') : t('add.save')}
                    </Button>
                  </div>
                )
              })}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => handleOpenChange(false)}>
            {t('add.close')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
