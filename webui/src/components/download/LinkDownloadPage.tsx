import { useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  AlertCircle,
  ArrowDownToLine,
  Check,
  Download,
  FileVideo,
  FolderOpen,
  Globe,
  Images,
  Link2,
  Loader2,
  Pause,
  Play,
  RotateCw,
  Trash2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { downloadApi } from '@/lib/api'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import { isActiveJob, useLinkDownloads } from '@/hooks/useDownloads'
import { useDownloadParseStore } from '@/store/downloadStore'
import { useNavTabsStore, type WebLibraryView } from '@/store/navTabsStore'
import type {
  LinkDownloadJob,
  LinkDownloadStatus,
  LinkOption,
  LinkParseResult,
  SniffedMedia,
} from '@/types/download'
import { DownloadedLibrary } from './DownloadedLibrary'
import { RemoteImage } from './RemoteImage'
import { SavedArticles } from './SavedArticles'
import { formatClock, formatWhen } from './format'

function apiMessage(error: unknown, fallback: string, unreachable?: string): string {
  if (!isAxiosError(error)) return fallback
  // 服务没起来时 dev 代理只会回一段非 JSON 的 5xx，拿不到 detail，别当成站点解析失败
  if (!error.response) return unreachable ?? fallback
  const detail = error.response.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    const payload = detail as { message?: string; detail?: string }
    return payload.detail?.trim() || payload.message?.trim() || fallback
  }
  if (error.response.status >= 500) return unreachable ?? fallback
  return fallback
}

function formatOf(option: LinkOption): string {
  return [option.format, option.codec].filter(Boolean).join(' · ') || '—'
}

function sizeOf(bytes: number | null): string {
  return bytes ? formatBytes(bytes) : ''
}

const recentColumns =
  'grid grid-cols-[minmax(0,1fr)_78px_96px_76px] items-center gap-x-3 min-[880px]:grid-cols-[minmax(0,1fr)_78px_108px_96px_76px]'

interface LinkDownloadPageProps {
  mode: 'parse' | 'library'
  entry: 'web' | 'video'
  onGoParse: () => void
  onGoPublish?: () => void
  /** 挂进采集结果聚合页时为 true：不再渲染页头，滚动与内边距交给外层 */
  embedded?: boolean
}

export function LinkDownloadPage({
  mode,
  entry,
  onGoParse,
  onGoPublish,
  embedded = false,
}: LinkDownloadPageProps) {
  const { t, i18n } = useTranslation('download')
  const queryClient = useQueryClient()
  const libraryView = useNavTabsStore((state) => state.webLibraryView)
  const url = useDownloadParseStore((state) => state.url)
  const parseResult = useDownloadParseStore((state) => state.parseResult)
  const selectedId = useDownloadParseStore((state) => state.selectedId)
  const parseError = useDownloadParseStore((state) => state.parseError)
  const parsing = useDownloadParseStore((state) => state.parsing)
  const setUrl = useDownloadParseStore((state) => state.setUrl)
  const setParseResult = useDownloadParseStore((state) => state.setParseResult)
  const setSelectedId = useDownloadParseStore((state) => state.setSelectedId)
  const setParseError = useDownloadParseStore((state) => state.setParseError)
  const setParsing = useDownloadParseStore((state) => state.setParsing)
  const [deleteTarget, setDeleteTarget] = useState<{
    job: LinkDownloadJob
    deleteFile: boolean
  } | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [pendingStartId, setPendingStartId] = useState<string | null>(null)
  const [bulkStarting, setBulkStarting] = useState(false)
  const [openingBrowser, setOpeningBrowser] = useState(false)

  // 本页只看自己入口的记录，视频站的任务不该混进网页地址采集
  const jobsQuery = useLinkDownloads(entry)

  const jobs = useMemo(() => jobsQuery.data?.jobs ?? [], [jobsQuery.data])
  const completedJobs = useMemo(
    () =>
      jobs
        .filter((job) => job.status === 'completed')
        // 手机分享的自媒体作品已归到「自媒体」页签，网页里不再重复出现
        .filter((job) => !(mode === 'library' && entry === 'web' && job.catalog === 'social'))
        .sort(
          (a, b) =>
            Date.parse(b.finished_at || b.created_at) -
            Date.parse(a.finished_at || a.created_at),
        ),
    [jobs, mode, entry],
  )
  const saveDir = parseResult?.save_dir ?? jobsQuery.data?.save_dir ?? ''
  // 「最近下载」只展示最新的 10 条，全部记录在「已下载」里看
  const recentJobs = useMemo(() => jobs.slice(0, 10), [jobs])

  const startMutation = useMutation({
    mutationFn: async (payload: { parseId: string; optionId: string }) => {
      const { data } = await downloadApi.start(payload.parseId, payload.optionId)
      return data
    },
    onSuccess: () => {
      toast.success(t('result.started'))
      void queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
    },
    onError: (error) => {
      toast.error(t('result.startFailed', { message: apiMessage(error, t('errors.title')) }))
    },
    onSettled: () => setPendingStartId(null),
  })

  const handleParse = async () => {
    const target = url.trim()
    if (!target) {
      setParseError(t('errors.empty'))
      return
    }
    if (parsing) return
    setParseResult(null)
    setSelectedId(null)
    setParseError(null)
    setParsing(true)
    try {
      const { data } = await downloadApi.parse(target)
      setParseResult(data)
      setSelectedId(data.options[0]?.id ?? data.sniffed[0]?.id ?? null)
      setParseError(null)
    } catch (error) {
      setParseResult(null)
      setSelectedId(null)
      setParseError(apiMessage(error, t('errors.title'), t('errors.unreachable')))
    } finally {
      setParsing(false)
    }
  }

  const handleClear = () => {
    setUrl('')
    setParseResult(null)
    setSelectedId(null)
    setParseError(null)
  }

  const handleReparse = (job: LinkDownloadJob) => {
    setUrl(job.url)
    setParseResult(null)
    setSelectedId(null)
    setParseError(null)
  }

  const handleStartOption = (optionId: string) => {
    if (!parseResult || startMutation.isPending || bulkStarting) return
    setPendingStartId(optionId)
    startMutation.mutate({ parseId: parseResult.parse_id, optionId })
  }

  // 批量入队：逐条走一遍「扣配额 + 建任务」，返回真正创建成功的选集 id
  const handleBulkStart = async (optionIds: string[]): Promise<string[]> => {
    if (!parseResult || bulkStarting || optionIds.length === 0) return []
    setBulkStarting(true)
    const parseId = parseResult.parse_id
    const started: string[] = []
    let failure: unknown = null
    for (const optionId of optionIds) {
      try {
        await downloadApi.start(parseId, optionId)
        started.push(optionId)
      } catch (error) {
        failure = error
        break
      }
    }
    if (started.length > 0) {
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
    }
    setBulkStarting(false)
    if (failure) {
      const message = apiMessage(failure, t('errors.title'))
      if (started.length > 0) {
        toast.error(t('result.bulkPartial', { count: started.length, message }))
      } else {
        toast.error(t('result.startFailed', { message }))
      }
    } else {
      toast.success(t('result.bulkStarted', { count: started.length }))
    }
    return started
  }

  const handleOpenBrowser = async () => {
    if (openingBrowser) return
    setOpeningBrowser(true)
    try {
      await downloadApi.openBrowser(url.trim() || parseResult?.url || '')
      toast.success(t('composer.browserOpened'))
    } catch (error) {
      toast.error(
        t('composer.browserFailed', { message: apiMessage(error, t('errors.title')) }),
      )
    } finally {
      setOpeningBrowser(false)
    }
  }

  const handleOpenFolder = async () => {
    try {
      await downloadApi.reveal()
    } catch (error) {
      toast.error(
        t('recent.openFolderFailed', { message: apiMessage(error, t('errors.title')) }),
      )
    }
  }

  const handleReveal = async (job: LinkDownloadJob) => {
    try {
      await downloadApi.revealJob(job.id)
    } catch (error) {
      toast.error(
        t('recent.revealFailed', { message: apiMessage(error, t('errors.title')) }),
      )
    }
  }

  const handleCancel = async (job: LinkDownloadJob) => {
    if (busyId) return
    setBusyId(job.id)
    try {
      await downloadApi.cancel(job.id)
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
    } catch (error) {
      toast.error(t('recent.cancelFailed', { message: apiMessage(error, t('errors.title')) }))
    } finally {
      setBusyId(null)
    }
  }

  const handlePause = async (job: LinkDownloadJob) => {
    if (busyId) return
    setBusyId(job.id)
    try {
      await downloadApi.pause(job.id)
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
    } catch (error) {
      toast.error(t('recent.pauseFailed', { message: apiMessage(error, t('errors.title')) }))
    } finally {
      setBusyId(null)
    }
  }

  const handleResume = async (job: LinkDownloadJob) => {
    if (busyId) return
    setBusyId(job.id)
    try {
      await downloadApi.resume(job.id)
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
    } catch (error) {
      toast.error(t('recent.resumeFailed', { message: apiMessage(error, t('errors.title')) }))
    } finally {
      setBusyId(null)
    }
  }

  const handleRetry = async (job: LinkDownloadJob) => {
    if (busyId) return
    setBusyId(job.id)
    try {
      await downloadApi.retry(job.id)
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
    } catch (error) {
      toast.error(t('recent.retryFailed', { message: apiMessage(error, t('errors.title')) }))
    } finally {
      setBusyId(null)
    }
  }

  const openDelete = (job: LinkDownloadJob, deleteFile: boolean) => {
    if (isActiveJob(job)) return
    setDeleteError(null)
    setDeleteTarget({ job, deleteFile })
  }

  const handleDelete = async () => {
    if (!deleteTarget || busyId) return
    setBusyId(deleteTarget.job.id)
    setDeleteError(null)
    try {
      await downloadApi.remove(deleteTarget.job.id, deleteTarget.deleteFile)
      // 删掉的就是当前选中的那条：清掉选中，别让详情/预览自动落到剩下的第一条
      if (useDownloadParseStore.getState().librarySelectedId === deleteTarget.job.id) {
        useDownloadParseStore.getState().setLibrarySelectedId(null)
      }
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
      // 删掉组里最后一条记录时后端会顺手清掉自动建的剧集分组，分组树也要重拉
      await queryClient.invalidateQueries({ queryKey: ['linkDownloadGroups'] })
      setDeleteTarget(null)
    } catch (error) {
      setDeleteError(
        t('recent.deleteFailed', { message: apiMessage(error, t('errors.title')) }),
      )
    } finally {
      setBusyId(null)
    }
  }

  const selectedOption = parseResult?.options.find((option) => option.id === selectedId) ?? null

  return (
    <div
      className={cn(
        !embedded && 'h-full overflow-y-auto',
        // 挂在「下载管理」里时填满父级高度，滚动交给库内的两栏
        embedded && mode === 'library' && 'flex min-h-0 flex-1 flex-col',
      )}
    >
      <div
        className={cn(
          'w-full',
          !embedded && 'px-5 py-6 lg:px-7 lg:py-7',
          embedded && mode === 'library' && 'flex min-h-0 flex-1 flex-col',
        )}
      >
        {!embedded && (
          <header className="mb-4">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {mode === 'library'
                ? t('nav.downloads', { ns: 'common' })
                : t('nav.webCrawl', { ns: 'common' })}
            </h1>
          </header>
        )}

        {mode === 'library' ? (
          <div className="flex min-h-0 flex-1 flex-col gap-3">
            {/* 网页页签内部分「媒体下载 / 内容提取」两个子视图，互不挤压 */}
            {entry === 'web' && <WebLibrarySwitch />}
            {entry === 'web' && libraryView === 'content' ? (
              <SavedArticles />
            ) : (
              <DownloadedLibrary
                jobs={completedJobs}
                locale={i18n.language}
                entry={entry}
                busyId={busyId}
                onReveal={(job) => void handleReveal(job)}
                onDelete={(job) => openDelete(job, true)}
                onReparse={(job) => {
                  handleReparse(job)
                  onGoParse()
                }}
                onGoParse={onGoParse}
                onGoPublish={onGoPublish}
              />
            )}
          </div>
        ) : (
        <div className="space-y-4">
          <section className="panel">
            <form
              className="flex items-center gap-2.5 px-4 py-3"
              onSubmit={(event) => {
                event.preventDefault()
                void handleParse()
              }}
            >
              <Link2 className="h-4 w-4 flex-shrink-0 text-ink-faint" />
              <input
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder={t('composer.placeholder')}
                aria-label={t('composer.placeholder')}
                spellCheck={false}
                className="h-8 min-w-0 flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-faint"
              />
              {url.trim().length > 0 && (
                <button
                  type="button"
                  aria-label={t('composer.clear')}
                  title={t('composer.clear')}
                  onClick={handleClear}
                  className="rounded-md p-1.5 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink-secondary"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
              <Button type="submit" size="sm" className="h-8" disabled={parsing}>
                {parsing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {parsing ? t('composer.parsing') : t('composer.parse')}
              </Button>
            </form>

            <div className="flex items-center justify-end border-t border-line px-4 py-2">
              <button
                type="button"
                onClick={() => void handleOpenBrowser()}
                disabled={openingBrowser}
                className="flex items-center gap-1 text-[11px] text-ink-secondary underline decoration-line-strong underline-offset-2 transition-colors hover:text-ink disabled:opacity-50"
              >
                {t('composer.openBrowser')}
              </button>
            </div>

            {parseError && (
              <div className="mx-4 mb-3 flex flex-wrap items-start gap-x-3 gap-y-2 rounded-lg border border-bad/20 bg-bad-soft px-3.5 py-2.5">
                <AlertCircle className="mt-0.5 h-4 w-4 flex-shrink-0 text-bad" />
                <div className="min-w-0 flex-1">
                  <p className="text-[12.5px] font-medium text-bad">{t('errors.title')}</p>
                  <p className="mt-0.5 break-words text-[11.5px] leading-[1.6] text-bad/80">
                    {parseError}
                  </p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
                  onClick={() => void handleParse()}
                >
                  <RotateCw />
                  {t('errors.retry')}
                </Button>
              </div>
            )}
          </section>

          {parsing ? (
            <ParseSkeleton hint={t('parsing.hint')} />
          ) : parseResult ? (
            <ParseResultCard
              result={parseResult}
              selectedId={selectedId}
              selectedOption={selectedOption}
              onSelect={setSelectedId}
              onStart={handleStartOption}
              onBulkStart={handleBulkStart}
              starting={startMutation.isPending}
              bulkStarting={bulkStarting}
              pendingStartId={pendingStartId}
              saveDir={saveDir}
              jobs={jobs}
            />
          ) : null}

          <section className="panel overflow-hidden">
            <div className="panel-header">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                  {t('recent.title')}
                </h2>
                {jobs.length > 0 && (
                  <span className="num text-[11px] text-ink-faint">
                    {t('recent.titleCount', { count: jobs.length })}
                  </span>
                )}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
                onClick={() => void handleOpenFolder()}
              >
                <FolderOpen />
                {t('recent.openFolder')}
              </Button>
            </div>

            {jobsQuery.isLoading ? (
              <div className="flex h-[132px] items-center justify-center gap-2 text-[12px] text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                {t('recent.loading')}
              </div>
            ) : jobsQuery.isError ? (
              <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
                <p className="text-[12.5px] font-medium text-ink">{t('recent.loadFailed')}</p>
                <Button
                  variant="outline"
                  size="sm"
                  className="mt-3"
                  disabled={jobsQuery.isFetching}
                  onClick={() => void jobsQuery.refetch()}
                >
                  <RotateCw className={cn(jobsQuery.isFetching && 'animate-spin')} />
                  {t('errors.retry')}
                </Button>
              </div>
            ) : jobs.length === 0 ? (
              <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                  <ArrowDownToLine className="h-4 w-4" />
                </span>
                <p className="mt-2.5 text-[12.5px] font-medium text-ink">{t('recent.empty')}</p>
                <p className="mt-1 text-[11.5px] text-ink-muted">{t('recent.emptyHint')}</p>
              </div>
            ) : (
              <>
                <div
                  className={cn(
                    recentColumns,
                    'border-b border-line px-4 py-2 text-[11px] text-ink-muted',
                  )}
                >
                  <span>{t('recent.file')}</span>
                  <span className="text-right">{t('recent.size')}</span>
                  <span className="hidden min-[880px]:block">{t('recent.time')}</span>
                  <span>{t('recent.status')}</span>
                  <span className="text-right">{t('recent.actions')}</span>
                </div>
                <div className="divide-y divide-line">
                  {recentJobs.map((job) => (
                    <RecentRow
                      key={job.id}
                      job={job}
                      locale={i18n.language}
                      busy={busyId === job.id}
                      onReveal={() => void handleReveal(job)}
                      onCancel={() => void handleCancel(job)}
                      onPause={() => void handlePause(job)}
                      onResume={() => void handleResume(job)}
                      onRetry={() => void handleRetry(job)}
                      onDelete={() => openDelete(job, false)}
                      labels={{
                        reveal: t('recent.reveal'),
                        cancel: t('recent.cancel'),
                        pause: t('recent.pause'),
                        resume: t('recent.resume'),
                        retry: t('recent.retry'),
                        remove: t('recent.removeRecord'),
                        removeDisabled: t('recent.removeDisabled'),
                        today: t('recent.today'),
                        yesterday: t('recent.yesterday'),
                        statusDownloading: t('recent.statusDownloading'),
                        statusMerging: t('recent.statusMerging'),
                        statusPaused: t('recent.statusPaused'),
                        statusCompleted: t('recent.statusCompleted'),
                        statusFailed: t('recent.statusFailed'),
                        statusCanceled: t('recent.statusCanceled'),
                      }}
                    />
                  ))}
                </div>
                {jobs.length > recentJobs.length && (
                  <p className="border-t border-line px-4 py-2 text-[11px] text-ink-faint">
                    {t('recent.more', { count: jobs.length - recentJobs.length })}
                  </p>
                )}
              </>
            )}
          </section>
        </div>
        )}
      </div>

      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !busyId) {
            setDeleteTarget(null)
            setDeleteError(null)
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('recent.deleteTitle')}</DialogTitle>
            <DialogDescription>
              {t('recent.deleteDescription', {
                name: deleteTarget?.job.filename ?? '',
              })}
            </DialogDescription>
          </DialogHeader>
          <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-3 text-[12px] leading-[1.6] text-ink-secondary">
            {deleteTarget?.job.status === 'completed' && deleteTarget.job.size ? (
              deleteTarget.deleteFile ? (
                t('recent.deleteFileNote', { size: formatBytes(deleteTarget.job.size) })
              ) : (
                <p>
                  {t('recent.deleteKeepFileNote', {
                    size: formatBytes(deleteTarget.job.size),
                    dir: saveDir,
                  })}
                  <br />
                  {t('recent.deleteKeepFileHint')}
                </p>
              )
            ) : (
              t('recent.deleteRecordNote')
            )}
          </div>
          {deleteError && <p className="text-[12px] leading-[1.6] text-bad">{deleteError}</p>}
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => {
                setDeleteTarget(null)
                setDeleteError(null)
              }}
              disabled={busyId !== null}
            >
              {t('recent.cancelDelete')}
            </Button>
            <Button
              variant="destructive"
              onClick={() => void handleDelete()}
              disabled={busyId !== null}
            >
              {busyId !== null && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {busyId !== null ? t('recent.deleting') : t('recent.confirmDelete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function ParseSkeleton({ hint }: { hint: string }) {
  return (
    <section className="panel overflow-hidden" aria-busy="true">
      <div className="flex items-center gap-4 px-5 py-4">
        <div className="h-16 w-[104px] flex-shrink-0 animate-pulse rounded-lg bg-app-surface-3" />
        <div className="min-w-0 flex-1">
          <div className="h-3 w-52 max-w-full animate-pulse rounded bg-app-surface-3" />
          <div className="mt-2 flex items-center gap-1.5 text-[11.5px] text-ink-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            {hint}
          </div>
        </div>
      </div>
      <div className="border-t border-line">
        {[0, 1, 2, 3].map((row) => (
          <div
            key={row}
            className="grid grid-cols-[18px_64px_minmax(0,1fr)_84px] items-center gap-x-3 border-b border-line px-4 py-3 last:border-b-0"
          >
            <span className="h-3.5 w-3.5 animate-pulse rounded-full bg-app-surface-3" />
            <span className="h-3 w-10 animate-pulse rounded bg-app-surface-3" />
            <span className="h-3 w-2/3 animate-pulse rounded bg-app-surface-3" />
            <span className="h-3 w-9 justify-self-end animate-pulse rounded bg-app-surface-3" />
          </div>
        ))}
      </div>
    </section>
  )
}

function ParseResultCard({
  result,
  selectedId,
  selectedOption,
  onSelect,
  onStart,
  onBulkStart,
  starting,
  bulkStarting,
  pendingStartId,
  saveDir,
  jobs,
}: {
  result: LinkParseResult
  selectedId: string | null
  selectedOption: LinkOption | null
  onSelect: (id: string) => void
  onStart: (optionId: string) => void
  onBulkStart: (optionIds: string[]) => Promise<string[]>
  starting: boolean
  bulkStarting: boolean
  pendingStartId: string | null
  saveDir: string
  jobs: LinkDownloadJob[]
}) {
  const { t } = useTranslation('download')
  const sniffed = result.source === 'sniff'
  const isGallery = result.source === 'gallery'
  const listMode = sniffed || isGallery
  const sourceLabel = isGallery
    ? t('result.sourceGallery')
    : sniffed
      ? t('result.sourceSniff')
      : t('result.sourceDirect')
  const meta = result.duration
    ? t('result.meta', {
        site: result.site,
        duration: formatClock(result.duration),
        source: sourceLabel,
        elapsed: result.elapsed.toFixed(1),
      })
    : t('result.metaNoDuration', {
        site: result.site,
        source: sourceLabel,
        elapsed: result.elapsed.toFixed(1),
      })

  return (
    <section className="panel overflow-hidden" data-source={result.source}>
      <div className="flex items-start gap-3 px-4 py-4 sm:gap-4 sm:px-5">
        <div className="flex h-16 w-[104px] flex-shrink-0 items-center justify-center overflow-hidden rounded-lg border border-line bg-app-surface-3 text-ink-faint">
          {result.thumbnail ? (
            <RemoteImage
              src={result.thumbnail}
              alt={t('result.thumbnailAlt')}
              className="h-full w-full object-cover"
            />
          ) : listMode ? (
            isGallery ? (
              <Images className="h-5 w-5" />
            ) : (
              <Globe className="h-5 w-5" />
            )
          ) : (
            <Play className="h-5 w-5" />
          )}
        </div>
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-[14px] font-semibold tracking-tight text-ink">
            {result.title}
          </h2>
          <p className="mt-1 text-[11.5px] leading-[1.6] text-ink-muted">{meta}</p>
          {result.notice && !listMode && (
            <p className="mt-0.5 text-[11px] leading-[1.55] text-ink-faint">{result.notice}</p>
          )}
        </div>
        <span
          className={cn(
            'flex-shrink-0 rounded border px-1.5 py-0.5 text-[10.5px] font-medium',
            listMode
              ? 'border-info/20 bg-info-soft text-info'
              : 'border-good/20 bg-good-soft text-good',
          )}
        >
          {isGallery
            ? t('result.galleryBadge')
            : sniffed
              ? t('result.fallbackBadge')
              : t('result.badge')}
        </span>
      </div>

      {listMode ? (
        <SniffedList
          key={result.parse_id}
          items={result.sniffed}
          jobs={jobs}
          saveDir={saveDir}
          onStart={onStart}
          onBulkStart={onBulkStart}
          starting={starting}
          bulkStarting={bulkStarting}
          pendingStartId={pendingStartId}
          title={isGallery ? t('result.galleryTitle') : t('result.sniffTitle')}
          note={isGallery ? t('result.galleryNote') : t('result.sniffNote')}
        />
      ) : (
        <OptionTable
          options={result.options}
          selectedId={selectedId}
          onSelect={onSelect}
        />
      )}

      {!listMode && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-3">
          <SaveDir dir={saveDir} />
          <Button
            type="button"
            size="sm"
            className="min-w-[128px]"
            disabled={!selectedOption || starting}
            onClick={() => selectedOption && onStart(selectedOption.id)}
          >
            {starting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Download className="h-3.5 w-3.5" />
            )}
            {starting
              ? t('result.starting')
              : t('result.download', {
                  label: selectedOption ? optionLabel(selectedOption, t) : '',
                })}
          </Button>
        </div>
      )}
    </section>
  )
}

function OptionTable({
  options,
  selectedId,
  onSelect,
}: {
  options: LinkOption[]
  selectedId: string | null
  onSelect: (id: string) => void
}) {
  const { t } = useTranslation('download')
  if (options.length === 0) return null

  return (
    <div className="border-t border-line">
      <div className="grid grid-cols-[18px_64px_minmax(0,1fr)_84px] items-center gap-x-3 px-4 py-2 text-[11px] text-ink-muted">
        <span aria-hidden="true" />
        <span>{t('result.quality')}</span>
        <span>{t('result.format')}</span>
        <span className="text-right">{t('result.size')}</span>
      </div>
      <div role="radiogroup" aria-label={t('result.quality')}>
        {options.map((option) => {
          const selected = option.id === selectedId
          return (
            <button
              key={option.id}
              type="button"
              role="radio"
              aria-checked={selected}
              data-option-id={option.id}
              onClick={() => onSelect(option.id)}
              className={cn(
                'grid w-full grid-cols-[18px_64px_minmax(0,1fr)_84px] items-center gap-x-3 border-t border-line px-4 py-2.5 text-left transition-colors',
                selected ? 'bg-app-surface-2' : 'hover:bg-app-surface-2',
              )}
            >
              <span
                className={cn(
                  'flex h-3.5 w-3.5 items-center justify-center rounded-full border',
                  selected ? 'border-ink' : 'border-line-strong',
                )}
              >
                {selected && <span className="h-1.5 w-1.5 rounded-full bg-ink" />}
              </span>
              <span
                className={cn(
                  'truncate text-[12.5px]',
                  selected ? 'font-semibold text-ink' : 'text-ink-secondary',
                )}
              >
                {optionLabel(option, t)}
              </span>
              <span className="truncate text-[12px] text-ink-secondary">{formatOf(option)}</span>
              <span className="num text-right text-[12px] text-ink-secondary">
                {sizeOf(option.size) || t('result.sizeUnknown')}
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

// 重新解析后 m3u8 会换一套签名，整条地址对不上；按「主机 + 路径」认同一条流
function mediaKey(url: string): string {
  try {
    const parsed = new URL(url)
    return parsed.host + parsed.pathname
  } catch {
    return url.split('?')[0]
  }
}

function jobFor(item: SniffedMedia, jobs: LinkDownloadJob[]) {
  return jobs.find(
    (entry) => entry.media_url && mediaKey(entry.media_url) === mediaKey(item.url),
  )
}

const ROW_ACTIVE_STATUSES: LinkDownloadStatus[] = [
  'queued',
  'downloading',
  'merging',
  'paused',
]

function SniffedList({
  items,
  jobs,
  saveDir,
  onStart,
  onBulkStart,
  starting,
  bulkStarting,
  pendingStartId,
  title,
  note,
}: {
  items: SniffedMedia[]
  jobs: LinkDownloadJob[]
  saveDir: string
  onStart: (optionId: string) => void
  onBulkStart: (optionIds: string[]) => Promise<string[]>
  starting: boolean
  bulkStarting: boolean
  pendingStartId: string | null
  title: string
  note: string
}) {
  const { t } = useTranslation('download')
  const [picked, setPicked] = useState<Set<string>>(() => new Set())

  const rows = useMemo(
    () => items.map((item) => ({ item, job: jobFor(item, jobs) })),
    [items, jobs],
  )
  // 已在队列/已完成或正在加入的选集不参与勾选，避免批量重复下载
  const lockedIds = new Set(
    rows
      .filter(({ job }) => {
        if (!job) return false
        return ROW_ACTIVE_STATUSES.includes(job.status) || job.status === 'completed'
      })
      .map(({ item }) => item.id),
  )
  const selectableIds = rows
    .filter(({ item }) => !lockedIds.has(item.id) && !(bulkStarting && picked.has(item.id)))
    .map(({ item }) => item.id)
  const pickedIds = items
    .filter((item) => picked.has(item.id) && !lockedIds.has(item.id))
    .map((item) => item.id)
  const allPicked = selectableIds.length > 0 && selectableIds.every((id) => picked.has(id))

  const togglePick = (id: string) => {
    setPicked((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleAll = () => {
    setPicked((current) => {
      const next = new Set(current)
      if (allPicked) selectableIds.forEach((id) => next.delete(id))
      else selectableIds.forEach((id) => next.add(id))
      return next
    })
  }

  const handleBulk = async () => {
    if (bulkStarting || pickedIds.length === 0) return
    const started = await onBulkStart(pickedIds)
    if (started.length > 0) {
      setPicked((current) => {
        const next = new Set(current)
        started.forEach((id) => next.delete(id))
        return next
      })
    }
  }

  return (
    <>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-t border-line px-4 py-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="flex items-center gap-1.5 text-[11.5px] text-ink-secondary">
            <Checkbox
              checked={allPicked}
              disabled={selectableIds.length === 0 || bulkStarting}
              onCheckedChange={toggleAll}
              aria-label={t('batch.selectAll')}
            />
            {allPicked ? t('result.unselectAll') : t('batch.selectAll')}
          </span>
          <span className="num text-[11px] text-ink-muted">
            {t('batch.picked', { count: pickedIds.length })}
          </span>
          {pickedIds.length > 0 && (
            <button
              type="button"
              disabled={bulkStarting}
              onClick={() => setPicked(new Set())}
              className="text-[11px] text-ink-secondary underline decoration-line-strong underline-offset-2 transition-colors hover:text-ink disabled:opacity-50"
            >
              {t('batch.clearPicked')}
            </button>
          )}
        </div>
        <Button
          type="button"
          size="sm"
          className="h-7 gap-1 px-2.5 text-[11px] [&_svg]:size-3.5"
          disabled={pickedIds.length === 0 || starting || bulkStarting}
          onClick={() => void handleBulk()}
        >
          {bulkStarting ? <Loader2 className="animate-spin" /> : <Download />}
          {bulkStarting
            ? t('result.bulkStarting')
            : t('result.bulkStart', { count: pickedIds.length })}
        </Button>
      </div>
      <ul aria-label={title} className="border-t border-line">
        {rows.map(({ item, job }) => (
          <SniffedRow
            key={item.id}
            item={item}
            job={job}
            picked={picked.has(item.id)}
            selectable={selectableIds.includes(item.id)}
            onTogglePick={() => togglePick(item.id)}
            onStart={(optionId) => {
              // 单条下载后这条就退出批量选择，免得再被批量重复入队
              setPicked((current) => {
                const next = new Set(current)
                next.delete(item.id)
                return next
              })
              onStart(optionId)
            }}
            starting={starting || bulkStarting}
            pending={pendingStartId === item.id || (bulkStarting && picked.has(item.id))}
          />
        ))}
      </ul>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-3">
        <SaveDir dir={saveDir} />
        <span className="text-[11px] text-ink-muted">{note}</span>
      </div>
    </>
  )
}

function SniffedRow({
  item,
  job,
  picked,
  selectable,
  onTogglePick,
  onStart,
  starting,
  pending,
}: {
  item: SniffedMedia
  job?: LinkDownloadJob
  picked: boolean
  selectable: boolean
  onTogglePick: () => void
  onStart: (optionId: string) => void
  starting: boolean
  pending: boolean
}) {
  const { t } = useTranslation('download')
  const label = item.kind === 'stream' ? streamLabel(item.label, t) : sizeOf(item.size) || item.label
  const active = job ? ROW_ACTIVE_STATUSES.includes(job.status) : false
  const completed = job?.status === 'completed'
  const failed = job?.status === 'failed' || job?.status === 'rejected'
  const statusText = !job
    ? ''
    : job.status === 'queued'
      ? t('result.statusQueued')
      : job.status === 'downloading'
        ? t('result.statusDownloading', { progress: job.progress ?? 0 })
        : job.status === 'merging'
          ? t('result.statusMerging')
          : job.status === 'paused'
            ? t('result.statusPaused')
            : job.status === 'completed'
              ? t('result.statusCompleted')
              : job.status === 'canceled'
                ? t('result.statusCanceled')
                : failed
                  ? t('result.statusFailed')
                  : ''

  return (
    <li
      data-media-id={item.id}
      className="flex items-center gap-3 border-b border-line px-4 py-2.5 last:border-b-0"
    >
      <span className="flex flex-shrink-0 items-center">
        <Checkbox
          checked={picked}
          disabled={!selectable}
          onCheckedChange={onTogglePick}
          aria-label={t('batch.pickOne')}
        />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="truncate text-[12.5px] font-medium text-ink">{item.name}</span>
          {item.format && (
            <span className="rounded border border-line bg-app-surface-2 px-1 py-0.5 text-[9.5px] text-ink-muted">
              {item.format}
            </span>
          )}
          {item.merge && (
            <span className="rounded border border-line bg-app-surface-2 px-1 py-0.5 text-[9.5px] text-ink-muted">
              {t('result.mergeBadge')}
            </span>
          )}
          {statusText && (
            <span
              className={cn(
                'rounded border px-1 py-0.5 text-[9.5px] font-medium',
                completed
                  ? 'border-good/20 bg-good-soft text-good'
                  : failed
                    ? 'border-bad/20 bg-bad-soft text-bad'
                    : active
                      ? 'border-info/20 bg-info-soft text-info'
                      : 'border-line bg-app-surface-2 text-ink-muted',
              )}
            >
              {statusText}
            </span>
          )}
        </div>
        <p className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint">{item.url}</p>
      </div>
      <span className="hidden flex-shrink-0 text-[11px] text-ink-muted sm:block">{label}</span>
      <Button
        type="button"
        variant={item.merge ? 'default' : 'outline'}
        size="sm"
        className="h-7 flex-shrink-0 gap-1 px-2 text-[11px] [&_svg]:size-3"
        disabled={starting || active}
        onClick={() => onStart(item.id)}
      >
        {pending || active ? (
          <Loader2 className="animate-spin" />
        ) : completed ? (
          <Check />
        ) : (
          <Download />
        )}
        {active
          ? statusText
          : completed
            ? t('result.downloadAgain')
            : item.merge
              ? t('result.sniffMerge')
              : t('result.sniffDownload')}
      </Button>
    </li>
  )
}

function streamLabel(label: string, t: (key: string) => string): string {
  return label ? label.replace('分片流', t('result.streamSuffix')) : t('result.streamSuffix')
}

function SaveDir({ dir }: { dir: string }) {
  const { t } = useTranslation('download')
  // gallery/sniff 逐条下载时后端还没定目录，占位符没有信息量，直接不显示
  if (!dir) return null
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-[11.5px] text-ink-muted">
      <FolderOpen className="h-3.5 w-3.5 flex-shrink-0" />
      <span className="truncate">{t('result.saveTo', { dir })}</span>
    </span>
  )
}

function optionLabel(option: LinkOption, t: (key: string) => string): string {
  if (option.id === 'audio') return t('result.audio')
  if (option.id === 'best') return t('result.best')
  return option.label
}

type RecentLabels = {
  reveal: string
  cancel: string
  pause: string
  resume: string
  retry: string
  remove: string
  removeDisabled: string
  today: string
  yesterday: string
  statusDownloading: string
  statusMerging: string
  statusPaused: string
  statusCompleted: string
  statusFailed: string
  statusCanceled: string
}

function RecentRow({
  job,
  locale,
  busy,
  onReveal,
  onCancel,
  onPause,
  onResume,
  onRetry,
  onDelete,
  labels,
}: {
  job: LinkDownloadJob
  locale: string
  busy: boolean
  onReveal: () => void
  onCancel: () => void
  onPause: () => void
  onResume: () => void
  onRetry: () => void
  onDelete: () => void
  labels: RecentLabels
}) {
  const active = isActiveJob(job)
  const failed = job.status === 'failed'
  const canceled = job.status === 'canceled'
  const paused = job.status === 'paused'
  const host = (() => {
    if (job.platform) return job.platform
    try {
      return new URL(job.url).hostname.replace(/^www\./, '')
    } catch {
      return ''
    }
  })()
  const ext = job.filename.includes('.') ? job.filename.split('.').pop()?.toUpperCase() : ''
  const status = statusMeta(job, labels)
  const StatusIcon = status.icon
  const percent = job.progress !== null ? Math.min(100, Math.max(0, job.progress)) : null

  return (
    <div data-job-id={job.id} className={cn(recentColumns, 'px-4 py-2.5')}>
      <div className="flex min-w-0 items-center gap-2.5">
        <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-md border border-line bg-app-surface-2 text-ink-faint">
          <FileVideo className="h-3.5 w-3.5" />
        </span>
        <span className="min-w-0">
          <span className="flex items-center gap-1.5">
            <span className="truncate text-[12px] text-ink" title={job.filename}>
              {job.filename}
            </span>
            {ext && (
              <span className="hidden flex-shrink-0 rounded border border-line px-1 text-[9px] text-ink-faint min-[720px]:inline-block">
                {ext}
              </span>
            )}
          </span>
          <span className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[10.5px] text-ink-faint">
            {host && <span className="truncate">{host}</span>}
            {job.quality && (
              <span className="flex-shrink-0">
                {host ? '· ' : ''}
                {job.quality}
              </span>
            )}
            {(failed || canceled) && job.error && (
              <span className="truncate text-bad" title={job.error}>
                · {job.error}
              </span>
            )}
          </span>
        </span>
      </div>

      <span className="num text-right text-[11.5px] text-ink-secondary">
        {job.size ? formatBytes(job.size) : active || paused ? formatBytes(job.downloaded) : '—'}
      </span>

      <span className="hidden text-[11.5px] text-ink-muted min-[880px]:block">
        {formatWhen(job.created_at, locale, labels.today, labels.yesterday)}
      </span>

      <div className="min-w-0">
        <span className={cn('flex items-center gap-1 text-[11.5px]', status.className)}>
          <StatusIcon className={cn('h-3 w-3 flex-shrink-0', status.spin && 'animate-spin')} />
          <span className="truncate">
            {status.label}
            {(job.status === 'downloading' || paused) && percent !== null ? ` ${percent}%` : ''}
          </span>
        </span>
        {job.status === 'downloading' && (
          <span className="mt-1 block h-[3px] w-full max-w-[96px] overflow-hidden rounded-full bg-app-surface-3">
            <span
              className="block h-full bg-info transition-[width] duration-500"
              style={{ width: `${percent ?? 0}%` }}
            />
          </span>
        )}
        {paused && (
          <span className="mt-1 block h-[3px] w-full max-w-[96px] overflow-hidden rounded-full bg-app-surface-3">
            <span
              className="block h-full bg-warn transition-[width] duration-500"
              style={{ width: `${percent ?? 0}%` }}
            />
          </span>
        )}
      </div>

      <div className="flex items-center justify-end gap-0.5">
        {active ? (
          <>
            <RowAction
              label={labels.pause}
              onClick={onPause}
              disabled={busy}
              icon={busy ? Loader2 : Pause}
              spin={busy}
            />
            <RowAction
              label={labels.cancel}
              onClick={onCancel}
              disabled={busy}
              icon={busy ? Loader2 : X}
              spin={busy}
            />
          </>
        ) : paused ? (
          <>
            <RowAction
              label={labels.resume}
              onClick={onResume}
              disabled={busy}
              icon={busy ? Loader2 : Play}
              spin={busy}
            />
            <RowAction
              label={labels.cancel}
              onClick={onCancel}
              disabled={busy}
              icon={busy ? Loader2 : X}
              spin={busy}
            />
          </>
        ) : failed || canceled ? (
          <RowAction
            label={labels.retry}
            onClick={onRetry}
            disabled={busy}
            icon={busy ? Loader2 : RotateCw}
            spin={busy}
          />
        ) : (
          <RowAction label={labels.reveal} onClick={onReveal} icon={FolderOpen} />
        )}
        <RowAction
          label={active ? labels.removeDisabled : labels.remove}
          onClick={onDelete}
          disabled={active}
          icon={Trash2}
          danger
        />
      </div>
    </div>
  )
}

function statusMeta(
  job: LinkDownloadJob,
  labels: RecentLabels,
): {
  icon: typeof Check
  className: string
  label: string
  spin?: boolean
} {
  if (job.status === 'downloading') {
    return {
      icon: ArrowDownToLine,
      className: 'text-info',
      label: labels.statusDownloading,
    }
  }
  if (job.status === 'merging') {
    return {
      icon: Loader2,
      className: 'text-info',
      label: labels.statusMerging,
      spin: true,
    }
  }
  if (job.status === 'paused') {
    return { icon: Pause, className: 'text-warn', label: labels.statusPaused }
  }
  if (job.status === 'completed') {
    return { icon: Check, className: 'text-good', label: labels.statusCompleted }
  }
  if (job.status === 'failed') {
    return { icon: AlertCircle, className: 'text-bad', label: labels.statusFailed }
  }
  if (job.status === 'canceled') {
    return { icon: X, className: 'text-ink-muted', label: labels.statusCanceled }
  }
  return { icon: Check, className: 'text-ink-muted', label: '' }
}

function RowAction({
  label,
  onClick,
  icon: Icon,
  disabled,
  danger,
  spin,
}: {
  label: string
  onClick: () => void
  icon: typeof Check
  disabled?: boolean
  danger?: boolean
  spin?: boolean
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        'inline-flex h-6 w-6 items-center justify-center rounded text-ink-faint transition-colors',
        disabled
          ? 'cursor-not-allowed opacity-40'
          : danger
            ? 'hover:bg-bad-soft hover:text-bad'
            : 'hover:bg-app-surface-3 hover:text-ink-secondary',
      )}
    >
      <Icon className={cn('h-3.5 w-3.5', spin && 'animate-spin')} />
    </button>
  )
}

/** 网页页签的子视图切换：媒体下载记录 / 已保存文章，样式对齐主导航页签 */
function WebLibrarySwitch() {
  const { t } = useTranslation('download')
  const view = useNavTabsStore((state) => state.webLibraryView)
  const setView = useNavTabsStore((state) => state.setWebLibraryView)
  const options: { id: WebLibraryView; labelKey: string }[] = [
    { id: 'media', labelKey: 'webTab.media' },
    { id: 'content', labelKey: 'webTab.content' },
  ]

  return (
    <div
      className="inline-flex flex-none items-center gap-0.5 self-start rounded-lg bg-app-surface-3 p-0.5"
      role="tablist"
      aria-label={t('webTab.label')}
    >
      {options.map(({ id, labelKey }) => {
        const active = view === id
        return (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={active}
            data-web-view={id}
            onClick={() => setView(id)}
            className={cn(
              'rounded-[7px] px-3 py-1.5 text-[12.5px] transition-colors',
              active
                ? 'bg-app-surface font-medium text-ink shadow-sm'
                : 'text-ink-muted hover:text-ink',
            )}
          >
            {t(labelKey)}
          </button>
        )
      })}
    </div>
  )
}
