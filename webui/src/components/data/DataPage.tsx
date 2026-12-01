import { useEffect, useMemo, useRef, useState, type ComponentType, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Clock,
  Download,
  ExternalLink,
  Eye,
  FileJson,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  Layers,
  Loader2,
  MessageSquare,
  Search,
  Star,
  Trash2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  useDataFiles,
  useDataRuns,
  useDataSummary,
  useDebouncedValue,
  useRecords,
} from '@/hooks/useCrawler'
import { dataApi, contentFavoriteApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes, formatFileTimestamp, formatNumber, formatRecordDate } from '@/lib/format'
import { tableHeadClass } from '@/lib/styles'
import { cn } from '@/lib/utils'
import type { DataFile, DataRun, NoteRecord, RecordSort } from '@/types/crawler'
import { NoteDetailDialog } from './RecordDetailDialog'
import { FilePreviewDialog } from './FilePreviewDialog'
import { DeleteNoteDialog } from './DeleteNoteDialog'
import { DeleteBatchDialog } from './DeleteBatchDialog'

type Tab = 'notes' | 'files'

const PAGE_SIZE = 20
const TABS: Tab[] = ['notes', 'files']

interface DataPageProps {
  onGoToCrawl: () => void
  initialRunId?: string | null
  /** 挂进采集结果聚合页时为 true：不再渲染页头，滚动与内边距交给外层 */
  embedded?: boolean
}

function shortId(value: string): string {
  if (!value) return '—'
  return value.length > 18 ? `${value.slice(0, 8)}…${value.slice(-6)}` : value
}

function safeUrl(value: string): string | null {
  return /^https?:\/\//i.test(value) ? value : null
}

function FileIcon({ type, className }: { type: string; className?: string }) {
  if (type === 'json' || type === 'jsonl') return <FileJson className={className} />
  if (type === 'csv' || type === 'xlsx' || type === 'xls') return <FileSpreadsheet className={className} />
  return <FileText className={className} />
}

function shortQuery(value: string, max = 24): string {
  return value.length > max ? `${value.slice(0, max)}…` : value
}

function batchQueryLabel(run: DataRun, untitled: string, separator: string): string {
  if (run.queries.length === 0) return untitled
  const shown = run.queries.slice(0, 2).map((q) => shortQuery(q)).join(separator)
  return run.queries.length > 2 ? `${shown} +${run.queries.length - 2}` : shown
}

function batchDate(run: DataRun): Date | null {
  if (!run.started_at) return null
  const date = new Date(run.started_at)
  return Number.isNaN(date.getTime()) ? null : date
}

function batchStamp(run: DataRun, locale: string): string {
  const date = batchDate(run)
  if (!date) return '—'
  return date.toLocaleString(locale, {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

interface SummaryItemProps {
  icon: ComponentType<{ className?: string }>
  label: string
  value: ReactNode
  sub?: string
  small?: boolean
}

function SummaryItem({ icon: Icon, label, value, sub, small }: SummaryItemProps) {
  return (
    <div className="bg-app-surface px-4 py-3.5">
      <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
        <Icon className="h-3.5 w-3.5" />
        {label}
      </div>
      <div
        className={cn(
          'num mt-1.5 font-semibold tracking-tight text-ink',
          small ? 'text-[13px] leading-6' : 'text-[20px] leading-6',
        )}
      >
        {value}
      </div>
      {sub && <div className="mt-0.5 text-[10.5px] text-ink-faint">{sub}</div>}
    </div>
  )
}

interface EmptyStateProps {
  icon: ComponentType<{ className?: string }>
  title: string
  description: string
  action?: string
  onAction?: () => void
}

function EmptyState({ icon: Icon, title, description, action, onAction }: EmptyStateProps) {
  return (
    <div className="flex min-h-[300px] flex-col items-center justify-center px-6 py-12 text-center">
      <div className="flex h-10 w-10 items-center justify-center rounded-full border border-line bg-app-surface-2 text-ink-muted">
        <Icon className="h-4 w-4" />
      </div>
      <h3 className="mt-3 text-[13.5px] font-medium text-ink">{title}</h3>
      <p className="mt-1 max-w-sm text-[12px] leading-5 text-ink-muted">{description}</p>
      {action && onAction && (
        <Button variant="outline" size="sm" className="mt-4" onClick={onAction}>
          {action}
        </Button>
      )}
    </div>
  )
}

function LoadingState({ label }: { label: string }) {
  return (
    <div className="flex h-[300px] items-center justify-center gap-2 text-[12.5px] text-ink-muted">
      <Loader2 className="h-4 w-4 animate-spin" />
      {label}
    </div>
  )
}

function ErrorState({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation('data')
  return (
    <div className="flex h-[300px] flex-col items-center justify-center gap-2 px-6 text-center">
      <AlertCircle className="h-5 w-5 text-ink-faint" />
      <p className="text-[12.5px] text-ink-muted">{t('error.title')}</p>
      <Button variant="outline" size="sm" className="mt-1" onClick={onRetry}>
        {t('error.retry')}
      </Button>
    </div>
  )
}

export function DataPage({ onGoToCrawl, initialRunId, embedded = false }: DataPageProps) {
  const { t, i18n } = useTranslation('data')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()
  const locale = i18n.language

  const [tab, setTab] = useState<Tab>('notes')
  const [platform, setPlatform] = useState('all')
  const [runId, setRunId] = useState(initialRunId ?? 'all')
  const [search, setSearch] = useState('')
  const debouncedSearch = useDebouncedValue(search, 300)
  const [sort, setSort] = useState<RecordSort>('time')
  const [page, setPage] = useState(1)

  const [noteDetail, setNoteDetail] = useState<NoteRecord | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<NoteRecord | null>(null)
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  const [previewFile, setPreviewFile] = useState<DataFile | null>(null)

  const panelRef = useRef<HTMLElement | null>(null)
  const scrollToPanel = () => {
    requestAnimationFrame(() => panelRef.current?.scrollIntoView({ block: 'start' }))
  }

  const runsQuery = useDataRuns()
  const runs = runsQuery.data ?? []
  const runTotals = runs.reduce(
    (totals, run) => ({
      notes: totals.notes + run.notes,
      comments: totals.comments + run.comments,
    }),
    { notes: 0, comments: 0 },
  )
  const selectedRun = runs.find((item) => item.id === runId) ?? null
  const selectionInitialized = useRef(false)

  useEffect(() => {
    if (initialRunId) {
      void queryClient.invalidateQueries({ queryKey: ['dataRuns'] })
    }
  }, [initialRunId, queryClient])

  useEffect(() => {
    if (selectionInitialized.current || runs.length === 0) return
    selectionInitialized.current = true
    if (initialRunId) return
    setRunId(runs[0].id)
  }, [runs, initialRunId])

  useEffect(() => {
    if (!selectionInitialized.current || runId === 'all' || runs.length === 0) return
    if (initialRunId && runId === initialRunId) return
    if (!runs.some((item) => item.id === runId)) setRunId(runs[0].id)
  }, [runId, runs, initialRunId])

  const summaryQuery = useDataSummary()
  const summary = summaryQuery.data
  const filesQuery = useDataFiles()
  const activePlatform = selectedRun?.platform ?? platform

  const batchOptionLabel = (run: DataRun) => {
    const queryLabel = batchQueryLabel(
      run,
      t('runs.untitled'),
      locale.startsWith('zh') ? '、' : ', ',
    )
    const segments = [
      tc(`platform.${run.platform}`, { defaultValue: run.platform }),
      queryLabel,
      batchStamp(run, locale),
      t('runs.notesCount', { value: formatNumber(run.notes, locale) }),
      t('runs.commentsCount', { value: formatNumber(run.comments, locale) }),
    ]
    if (run.kind === 'legacy') segments.push(t('runs.legacy'))
    return segments.join(' · ')
  }

  const batchName = (run: DataRun) => {
    const platformLabel = tc(`platform.${run.platform}`, { defaultValue: run.platform })
    const queryLabel = run.queries.length
      ? batchQueryLabel(run, t('runs.untitled'), locale.startsWith('zh') ? '、' : ', ')
      : run.kind === 'legacy'
        ? t('runs.legacy')
        : t('runs.untitled')
    return `${platformLabel} · ${queryLabel}`
  }

  const selectBatch = (next: string) => {
    setRunId(next)
    scrollToPanel()
  }

  const notesQuery = useRecords<NoteRecord>({
    kind: 'note',
    platform: selectedRun ? undefined : platform,
    run: runId,
    q: debouncedSearch,
    sort,
    page,
    pageSize: PAGE_SIZE,
    enabled: tab === 'notes',
  })
  const records = notesQuery.data?.items ?? []
  const total = notesQuery.data?.total ?? 0
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const recordsLoading = notesQuery.isLoading
  const recordsError = notesQuery.isError

  const contentFavoritesQuery = useQuery({
    queryKey: ['contentFavorites'],
    queryFn: async () => {
      const { data } = await contentFavoriteApi.list()
      return data.favorites
    },
    staleTime: 15000,
  })
  const favoriteKeys = useMemo(
    () =>
      new Set(
        (contentFavoritesQuery.data ?? []).map((item) => `${item.platform}:${item.note_id}`),
      ),
    [contentFavoritesQuery.data],
  )
  const [favoriteBusy, setFavoriteBusy] = useState<string | null>(null)

  const toggleContentFavorite = async (note: NoteRecord) => {
    const key = `${note.platform}:${note.id}`
    if (favoriteBusy !== null) return
    setFavoriteBusy(key)
    try {
      if (favoriteKeys.has(key)) {
        await contentFavoriteApi.remove(note.platform, note.id)
        toast.success(t('favorite.removed'))
      } else {
        await contentFavoriteApi.save(note.platform, note.id)
        toast.success(t('favorite.added'))
      }
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error) || t('favorite.failed'))
    } finally {
      setFavoriteBusy(null)
    }
  }

  const files = useMemo(
    () =>
      (filesQuery.data ?? []).filter(
        (file) => activePlatform === 'all' || file.platform === activePlatform,
      ),
    [activePlatform, filesQuery.data],
  )

  useEffect(() => {
    setPage(1)
  }, [debouncedSearch, platform, runId])

  useEffect(() => {
    if (page > totalPages) setPage(totalPages)
  }, [page, totalPages])

  const platformOptions = (summary?.platforms ?? []).filter(
    (item) => item.notes > 0 || item.comments > 0 || item.files > 0,
  )
  const hasAnyData = summaryQuery.isSuccess
    ? (summary?.notes ?? 0) + (summary?.comments ?? 0) + (summary?.files ?? 0) > 0
    : true
  const hasFilters =
    (runId === 'all' && platform !== 'all') || (tab !== 'files' && debouncedSearch.trim() !== '')

  const refreshAll = () => {
    void queryClient.invalidateQueries({ queryKey: ['dataSummary'] })
    void queryClient.invalidateQueries({ queryKey: ['dataRuns'] })
    void queryClient.invalidateQueries({ queryKey: ['records'] })
    void queryClient.invalidateQueries({ queryKey: ['dataFiles'] })
    void queryClient.invalidateQueries({ queryKey: ['filePreview'] })
    void queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
  }

  const clearFilters = () => {
    setPlatform('all')
    setSearch('')
    setPage(1)
  }

  const changeTab = (next: Tab) => {
    setTab(next)
    setPage(1)
    setSearch('')
    scrollToPanel()
  }

  const changeSort = (next: RecordSort) => {
    setSort(next)
    setPage(1)
    scrollToPanel()
  }

  const goToPage = (next: number) => {
    setPage(Math.min(totalPages, Math.max(1, next)))
    scrollToPanel()
  }

  const retryActive = () => {
    void notesQuery.refetch()
  }

  const renderEmpty = () => {
    if (!hasAnyData) {
      return (
        <EmptyState
          icon={FolderOpen}
          title={t('empty.title')}
          description={t('empty.description')}
          action={t('empty.go')}
          onAction={onGoToCrawl}
        />
      )
    }
    if (hasFilters) {
      return (
        <EmptyState
          icon={Search}
          title={t('empty.filtered')}
          description={t('empty.filteredHint')}
          action={t('filter.clear')}
          onAction={clearFilters}
        />
      )
    }
    return (
      <EmptyState
        icon={tab === 'files' ? FolderOpen : FileText}
        title={t(`empty.kind.${tab}`)}
        description={t(`empty.kindHint.${tab}`)}
        action={tab === 'files' ? undefined : t('empty.go')}
        onAction={tab === 'files' ? undefined : onGoToCrawl}
      />
    )
  }

  const renderHeaderCells = () => (
    <tr className="border-b border-line bg-app-surface-2">
      <th className={cn(tableHeadClass, 'px-4 py-2.5')}>{t('table.note')}</th>
      <th className={cn(tableHeadClass, 'px-3 py-2.5')}>{t('table.author')}</th>
      <th className={cn(tableHeadClass, 'px-3 py-2.5')}>{t('table.platform')}</th>
      <th className={cn(tableHeadClass, 'px-3 py-2.5 text-right')}>{t('table.likes')}</th>
      <th className={cn(tableHeadClass, 'px-3 py-2.5 text-right')}>{t('table.comments')}</th>
      <th className={cn(tableHeadClass, 'px-3 py-2.5 text-right')}>{t('table.collected')}</th>
      <th className={cn(tableHeadClass, 'px-3 py-2.5')}>{t('table.keyword')}</th>
      <th className={cn(tableHeadClass, 'px-3 py-2.5')}>{t('table.time')}</th>
      <th className={cn(tableHeadClass, 'px-4 py-2.5 text-right')}>{t('table.actions')}</th>
    </tr>
  )

  return (
    <div className={cn(!embedded && 'h-full overflow-y-auto')}>
      <div className={cn('w-full', !embedded && 'px-5 py-6 lg:px-7 lg:py-7')}>
        <div className="mb-5 grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-line bg-line shadow-card sm:grid-cols-4">
          <SummaryItem
            icon={FileText}
            label={t('summary.notes')}
            value={summary ? formatNumber(summary.notes, locale) : '—'}
          />
          <SummaryItem
            icon={MessageSquare}
            label={t('summary.comments')}
            value={summary ? formatNumber(summary.comments, locale) : '—'}
          />
          <SummaryItem
            icon={FolderOpen}
            label={t('summary.files')}
            value={summary ? formatNumber(summary.files, locale) : '—'}
            sub={summary ? formatBytes(summary.total_size) : undefined}
          />
          <SummaryItem
            icon={Clock}
            label={t('summary.latest')}
            value={
              summary?.latest_modified_at
                ? formatFileTimestamp(summary.latest_modified_at, locale)
                : t('summary.never')
            }
            small
          />
        </div>

        <section ref={panelRef} className="panel overflow-hidden">
          {runs.length > 0 && (
            <div className="flex items-center gap-2.5 border-b border-line px-4 py-2.5 sm:px-5">
              <div className="flex flex-shrink-0 items-center gap-1.5 text-[11.5px] font-medium text-ink-secondary">
                <Layers className="h-3.5 w-3.5" />
                {t('runs.title')}
              </div>

              <Select value={runId} onValueChange={selectBatch}>
                <SelectTrigger
                  className="h-8 min-w-0 flex-1 text-[11.5px]"
                  aria-label={t('runs.title')}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {runs.length > 1 && (
                    <SelectItem value="all">
                      {[
                        t('runs.all'),
                        t('runs.notesCount', { value: formatNumber(runTotals.notes, locale) }),
                        t('runs.commentsCount', {
                          value: formatNumber(runTotals.comments, locale),
                        }),
                      ].join(' · ')}
                    </SelectItem>
                  )}
                  {runs.map((run) => (
                    <SelectItem key={run.id} value={run.id} title={run.queries.join('、')}>
                      {batchOptionLabel(run)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              <span className="num hidden flex-shrink-0 text-[10.5px] text-ink-faint md:inline">
                {t('runs.count', { value: formatNumber(runs.length, locale) })}
              </span>

              {selectedRun && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="flex-shrink-0 text-bad hover:bg-bad-soft hover:text-bad"
                  onClick={() => setBatchDeleteOpen(true)}
                  title={t('batchDelete.action')}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  {t('batchDelete.action')}
                </Button>
              )}
            </div>
          )}

          <div className="flex flex-wrap items-end justify-between gap-3 border-b border-line px-4 pt-3 sm:px-5">
            <div className="flex items-center gap-1" role="tablist" aria-label={t('page.title')}>
              {TABS.map((value) => {
                const active = tab === value
                const count = value === 'notes' ? summary?.notes : summary?.files
                return (
                  <button
                    key={value}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => changeTab(value)}
                    className={cn(
                      '-mb-px border-b-2 px-2.5 pb-2.5 pt-2 text-[13px] transition-colors',
                      active
                        ? 'border-ink font-medium text-ink'
                        : 'border-transparent text-ink-muted hover:text-ink',
                    )}
                  >
                    {t(`tab.${value}`)}
                    {count !== undefined && (
                      <span className="num ml-1.5 text-[11px] font-normal text-ink-faint">{count}</span>
                    )}
                  </button>
                )
              })}
            </div>

            <div className="flex flex-wrap items-center gap-2 pb-2.5">
              {runId === 'all' && (
                <Select value={platform} onValueChange={setPlatform}>
                  <SelectTrigger className="w-[132px]" aria-label={t('table.platform')}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">{t('filter.allPlatforms')}</SelectItem>
                    {platformOptions.map((item) => (
                      <SelectItem key={item.value} value={item.value}>
                        {tc(`platform.${item.value}`, { defaultValue: item.value })}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}

              {tab !== 'files' && (
                <>
                  <div className="relative w-[220px] sm:w-[260px]">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
                    <Input
                      value={search}
                      onChange={(event) => setSearch(event.target.value)}
                      placeholder={t('filter.searchNotes')}
                      className="pl-8 pr-8"
                    />
                    {search && (
                      <button
                        type="button"
                        onClick={() => setSearch('')}
                        aria-label={tc('action.clear')}
                        className="absolute right-2 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    )}
                  </div>

                  <Select value={sort} onValueChange={(value) => changeSort(value as RecordSort)}>
                    <SelectTrigger className="w-[124px]" aria-label={t('filter.sort')}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="time">{t('filter.sortTime')}</SelectItem>
                      <SelectItem value="likes">{t('filter.sortLikes')}</SelectItem>
                    </SelectContent>
                  </Select>

                  {hasFilters && (
                    <Button variant="ghost" size="sm" onClick={clearFilters}>
                      <X className="h-3.5 w-3.5" />
                      {t('filter.clear')}
                    </Button>
                  )}
                </>
              )}
            </div>
          </div>

          {tab === 'files' ? (
            filesQuery.isLoading ? (
              <LoadingState label={t('loading')} />
            ) : filesQuery.isError ? (
              <ErrorState onRetry={() => void filesQuery.refetch()} />
            ) : files.length === 0 ? (
              renderEmpty()
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[860px] border-collapse text-left">
                  <thead>
                    <tr className="border-b border-line bg-app-surface-2">
                      <th className={cn(tableHeadClass, 'px-4 py-2.5')}>{t('table.file')}</th>
                      <th className={cn(tableHeadClass, 'px-3 py-2.5')}>{t('table.platform')}</th>
                      <th className={cn(tableHeadClass, 'px-3 py-2.5')}>{t('table.format')}</th>
                      <th className={cn(tableHeadClass, 'px-3 py-2.5 text-right')}>{t('table.records')}</th>
                      <th className={cn(tableHeadClass, 'px-3 py-2.5 text-right')}>{t('table.size')}</th>
                      <th className={cn(tableHeadClass, 'px-3 py-2.5')}>{t('table.modified')}</th>
                      <th className={cn(tableHeadClass, 'px-4 py-2.5 text-right')}>{t('table.actions')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {files.map((file) => (
                      <tr
                        key={file.path}
                        className="border-b border-line last:border-0 hover:bg-app-surface-2"
                      >
                        <td className="max-w-[320px] px-4 py-3">
                          <div className="flex items-start gap-2.5">
                            <FileIcon type={file.type} className="mt-0.5 h-4 w-4 flex-shrink-0 text-ink-muted" />
                            <div className="min-w-0">
                              <div className="truncate text-[12.5px] font-medium text-ink">{file.name}</div>
                              <div className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint">
                                data/{file.path}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <Badge variant="secondary">
                            {tc(`platform.${file.platform}`, { defaultValue: file.platform })}
                          </Badge>
                        </td>
                        <td className="px-3 py-3">
                          <Badge variant="outline">{file.type.toUpperCase()}</Badge>
                        </td>
                        <td className="num px-3 py-3 text-right text-[12px] text-ink-secondary">
                          {file.record_count !== null ? formatNumber(file.record_count, locale) : '—'}
                        </td>
                        <td className="num px-3 py-3 text-right text-[12px] text-ink-secondary">
                          {formatBytes(file.size)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-[11.5px] text-ink-muted">
                          {formatFileTimestamp(file.modified_at, locale)}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex items-center justify-end gap-1">
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setPreviewFile(file)}
                            >
                              <Eye className="h-3.5 w-3.5" />
                              {t('file.preview')}
                            </Button>
                            <Button asChild variant="ghost" size="sm">
                              <a href={dataApi.getDownloadUrl(file.path)} download={file.name}>
                                <Download className="h-3.5 w-3.5" />
                                {t('file.download')}
                              </a>
                            </Button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          ) : recordsLoading ? (
            <LoadingState label={t('loading')} />
          ) : recordsError ? (
            <ErrorState onRetry={retryActive} />
          ) : total === 0 ? (
            renderEmpty()
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[980px] border-collapse text-left">
                <thead>{renderHeaderCells()}</thead>
                <tbody>
                  {records.map((note) => (
                        <tr
                          key={note.id}
                          className="group border-b border-line last:border-0 hover:bg-app-surface-2"
                        >
                          <td className="max-w-[360px] px-4 py-3">
                            <button
                              type="button"
                              onClick={() => setNoteDetail(note)}
                              className="block max-w-full text-left"
                            >
                              <span className="line-clamp-2 text-[12.5px] font-medium leading-5 text-ink group-hover:underline">
                                {note.title || t('detail.noContent')}
                              </span>
                              <span className="mt-0.5 block font-mono text-[10.5px] text-ink-faint">
                                {shortId(note.id)}
                              </span>
                            </button>
                          </td>
                          <td className="max-w-[140px] truncate px-3 py-3 text-[12px] text-ink-secondary">
                            {note.author || '—'}
                          </td>
                          <td className="px-3 py-3">
                            <Badge variant="secondary">
                              {tc(`platform.${note.platform}`, { defaultValue: note.platform })}
                            </Badge>
                          </td>
                          <td className="num px-3 py-3 text-right text-[12px] text-ink-secondary">
                            {formatNumber(note.likes, locale)}
                          </td>
                          <td className="num px-3 py-3 text-right text-[12px] text-ink-secondary">
                            {formatNumber(note.comments, locale)}
                          </td>
                          <td className="num px-3 py-3 text-right text-[12px] text-ink-secondary">
                            {formatNumber(note.collected, locale)}
                          </td>
                          <td className="max-w-[130px] truncate px-3 py-3 text-[11.5px] text-ink-muted">
                            {note.keyword || '—'}
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 text-[11.5px] text-ink-muted">
                            {formatRecordDate(note.published_at, locale)}
                          </td>
                          <td className="px-4 py-3">
                            <div className="flex items-center justify-end gap-0.5">
                              {(() => {
                                const key = `${note.platform}:${note.id}`
                                const favorited = favoriteKeys.has(key)
                                const busy = favoriteBusy === key
                                return (
                                  <button
                                    type="button"
                                    onClick={() => void toggleContentFavorite(note)}
                                    disabled={favoriteBusy !== null}
                                    aria-pressed={favorited}
                                    title={favorited ? t('favorite.remove') : t('favorite.add')}
                                    aria-label={favorited ? t('favorite.remove') : t('favorite.add')}
                                    className={cn(
                                      'inline-flex h-7 w-7 items-center justify-center rounded-md transition-colors hover:bg-app-surface-3 disabled:cursor-not-allowed disabled:opacity-60',
                                      favorited ? 'text-ink' : 'text-ink-muted hover:text-ink',
                                    )}
                                  >
                                    {busy ? (
                                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                    ) : (
                                      <Star
                                        className={cn('h-3.5 w-3.5', favorited && 'fill-current')}
                                      />
                                    )}
                                  </button>
                                )
                              })()}
                              {safeUrl(note.url) && (
                                <a
                                  href={safeUrl(note.url)!}
                                  target="_blank"
                                  rel="noreferrer noopener"
                                  title={t('table.open')}
                                  aria-label={t('table.open')}
                                  className="inline-flex h-7 w-7 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                                >
                                  <ExternalLink className="h-3.5 w-3.5" />
                                </a>
                              )}
                              <button
                                type="button"
                                onClick={() => setNoteDetail(note)}
                                title={t('table.view')}
                                aria-label={t('table.view')}
                                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                              >
                                <Eye className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => setDeleteTarget(note)}
                                title={t('table.delete')}
                                aria-label={t('table.delete')}
                                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-bad-soft hover:text-bad"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </td>
                        </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5">
            <span className="text-[11.5px] text-ink-muted">
              {tab === 'files'
                ? `${formatNumber(files.length, locale)} ${tc('unit.files')}`
                : t('pagination.total', { count: total })}
              {tab === 'files' && selectedRun && (
                <span className="ml-2 text-ink-faint">{t('runs.filesHint')}</span>
              )}
            </span>
            {tab !== 'files' && total > 0 && (
              <div className="flex items-center gap-1.5">
                <span className="mr-1 text-[11.5px] text-ink-muted">
                  {t('pagination.page', { page, pages: totalPages })}
                </span>
                <Button
                  variant="outline"
                  size="icon"
                  className="h-7 w-7"
                  onClick={() => goToPage(page - 1)}
                  disabled={page <= 1}
                  aria-label={t('pagination.prev')}
                  title={t('pagination.prev')}
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                </Button>
                <Button
                  variant="outline"
                  size="icon"
                  className="h-7 w-7"
                  onClick={() => goToPage(page + 1)}
                  disabled={page >= totalPages}
                  aria-label={t('pagination.next')}
                  title={t('pagination.next')}
                >
                  <ArrowRight className="h-3.5 w-3.5" />
                </Button>
              </div>
            )}
          </div>
        </section>
      </div>

      <NoteDetailDialog
        note={noteDetail}
        onClose={() => setNoteDetail(null)}
        favorite={
          noteDetail
            ? {
                active: favoriteKeys.has(`${noteDetail.platform}:${noteDetail.id}`),
                busy: favoriteBusy === `${noteDetail.platform}:${noteDetail.id}`,
                onToggle: toggleContentFavorite,
              }
            : undefined
        }
      />
      <DeleteNoteDialog
        key={deleteTarget ? `${deleteTarget.platform}:${deleteTarget.id}` : 'none'}
        note={deleteTarget}
        onClose={() => setDeleteTarget(null)}
        onDeleted={refreshAll}
      />
      <DeleteBatchDialog
        key={selectedRun?.id ?? 'batch:none'}
        run={batchDeleteOpen ? selectedRun : null}
        label={selectedRun ? batchName(selectedRun) : ''}
        onClose={() => setBatchDeleteOpen(false)}
        onDeleted={refreshAll}
      />
      <FilePreviewDialog file={previewFile} onClose={() => setPreviewFile(null)} />
    </div>
  )
}
