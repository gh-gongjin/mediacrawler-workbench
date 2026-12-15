import { useEffect, useMemo, useRef, useState } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FolderOpen, History, Loader2, Play, RefreshCw, Search, Trash2, Wand2, Download } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { highlightsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import { useComposeHandoffStore } from '@/store/composeHandoffStore'
import { useHighlightsHandoffStore } from '@/store/highlightsHandoffStore'
import { usePublishStore } from '@/store/publishStore'
import type {
  HighlightAutoFile,
  HighlightAutoJob,
  HighlightOutput,
  HighlightPlatform,
  HighlightPreset,
  HighlightSourceItem,
  HighlightSubStyle,
} from '@/types/highlights'
import { AutoJobCard, type ApplyPick } from './AutoJobCard'
import {
  SourcePicker,
  seasonSourcesKey,
  type SeasonSourcesEntry,
  type SourceFilter,
  type SourceView,
} from './SourcePicker'
import { clock, fileSize } from './utils'

const PER_OPTIONS = [1, 2, 3, 4, 5, 6]
const LIMIT_OPTIONS = [0, 30, 60, 90, 120]
// 与视频生成（ComposePage）同一页长：首屏只探 60 条，滚动到底再拉下一页
const SOURCE_PAGE_SIZE = 60

interface Props {
  onGoLibrary?: () => void
  onGoPublish?: () => void
  onGoCompose?: () => void
}

export function HighlightsPage({ onGoLibrary, onGoPublish, onGoCompose }: Props) {
  const { t } = useTranslation('highlights')
  const queryClient = useQueryClient()

  const [search, setSearch] = useState('')
  const [only, setOnly] = useState<SourceFilter>('all')
  const [view, setView] = useState<SourceView>('flat')
  const [activeId, setActiveId] = useState('')
  const [batchMode, setBatchMode] = useState(false)
  const [checkedIds, setCheckedIds] = useState<Set<string>>(new Set())
  const [codes, setCodes] = useState<string[]>(['douyin'])
  const [per, setPer] = useState(3)
  const [limit, setLimit] = useState(60)
  const [kind, setKind] = useState<'clips' | 'comp'>('clips')
  const [hookFirst, setHookFirst] = useState(false)
  const [preset, setPreset] = useState<HighlightPreset>('general')
  const [subs, setSubs] = useState(true)
  const [subStyle, setSubStyle] = useState<HighlightSubStyle>('classic')
  const [bundle, setBundle] = useState(true)
  const [mix, setMix] = useState<'skip' | 'blur' | 'black'>('skip')
  const [legacyOpen, setLegacyOpen] = useState(false)
  const [allRecordsOpen, setAllRecordsOpen] = useState(false)
  const [recordSearch, setRecordSearch] = useState('')
  const [recordStatusFilter, setRecordStatusFilter] = useState<'all' | 'active' | 'completed' | 'failed'>('all')
  const [legacyScope, setLegacyScope] = useState<'source' | 'all'>('source')
  const [legacyPreview, setLegacyPreview] = useState<{
    output: HighlightOutput
    index: number
    name: string
  } | null>(null)
  const [sourcePreview, setSourcePreview] = useState<HighlightSourceItem | null>(null)
  const statusRef = useRef<Record<string, string>>({})
  const primedJobs = useRef(false)

  const sourcesQuery = useInfiniteQuery({
    queryKey: ['highlights', 'sources', search, only],
    queryFn: async ({ pageParam }) =>
      (await highlightsApi.sources(search, only, SOURCE_PAGE_SIZE, pageParam)).data,
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => {
      if (!lastPage.has_more) return undefined
      return pages.reduce((loaded, page) => loaded + page.items.length, 0)
    },
    staleTime: 5000,
  })
  // 与视频生成一致：后端只探当前这一页，滚动到底再拉下一页
  const sourceRows = useMemo(
    () => sourcesQuery.data?.pages.flatMap((page) => page.items) ?? [],
    [sourcesQuery.data],
  )
  const sourcesMeta = sourcesQuery.data?.pages[0]

  // 「按剧分组」目录只在切到那一档时拉；展开某一季再拉逐集明细
  const seriesQuery = useQuery({
    queryKey: ['highlights', 'source-series'],
    queryFn: async () => (await highlightsApi.sourceSeries()).data,
    staleTime: 15000,
    enabled: view === 'series',
  })
  const seasonRef = useRef<Record<string, SeasonSourcesEntry>>({})
  const [seasonEntries, setSeasonEntries] = useState<Record<string, SeasonSourcesEntry>>({})

  const setSeasonEntry = (key: string, entry: SeasonSourcesEntry) => {
    seasonRef.current = { ...seasonRef.current, [key]: entry }
    setSeasonEntries(seasonRef.current)
  }
  const loadSeason = (seriesKey: string, season: number) => {
    const key = seasonSourcesKey(seriesKey, season)
    const current = seasonRef.current[key]
    // 已拉到或正在拉都不重复请求；上次失败的再点一次算重试
    if (current && !current.failed) return
    setSeasonEntry(key, { loading: true, failed: false, items: [] })
    highlightsApi
      .sources('', 'all', 0, 0, seriesKey, season)
      .then((response) =>
        setSeasonEntry(key, { loading: false, failed: false, items: response.data.items }),
      )
      .catch(() => setSeasonEntry(key, { loading: false, failed: true, items: [] }))
  }

  const platformsQuery = useQuery({
    queryKey: ['highlights', 'platforms'],
    queryFn: async () => (await highlightsApi.platforms()).data.items,
    staleTime: 600000,
  })
  const platforms: HighlightPlatform[] = platformsQuery.data ?? []

  const pendingHandoffId = useHighlightsHandoffStore((s) => s.pendingMaterialId)
  const consumeHandoff = useHighlightsHandoffStore((s) => s.consume)

  useEffect(() => {
    if (!pendingHandoffId) return
    setOnly('all')
    setView('flat')
    setActiveId(pendingHandoffId)
    consumeHandoff()
  }, [pendingHandoffId, consumeHandoff])

  // 默认选一条：优先已分析，其次第一条有本地文件的视频
  useEffect(() => {
    if (activeId) return
    const rows = sourceRows
    if (!rows.length) return
    const preferred = rows.find((item) => item.analyzed) ?? rows[0]
    setActiveId(preferred.material_id)
  }, [activeId, sourceRows])

  const codeKey = codes.join(',')
  const previewQuery = useQuery({
    queryKey: ['highlights', 'auto', 'preview', activeId, codeKey, per, limit, kind, hookFirst, preset],
    queryFn: async () =>
      (
        await highlightsApi.autoPreview({
          material_id: activeId,
          platforms: codes,
          per,
          limit,
          kind,
          hook_first: hookFirst,
          preset,
        })
      ).data,
    enabled: Boolean(activeId) && codes.length > 0,
    staleTime: 5000,
    retry: false,
  })
  const preview = previewQuery.data

  const jobsQuery = useQuery({
    queryKey: ['highlights', 'auto', 'jobs'],
    queryFn: async () => (await highlightsApi.autoJobs()).data.items,
    staleTime: 800,
    refetchInterval: (query) => {
      const rows = query.state.data ?? []
      return rows.some((job) => job.status === 'queued' || job.status === 'processing')
        ? 1500
        : false
    },
  })
  const jobs: HighlightAutoJob[] = jobsQuery.data ?? []
  const runningJob = jobs.find(
    (job) => job.status === 'queued' || job.status === 'processing',
  )

  const outputsQuery = useQuery({
    queryKey: ['highlights', 'outputs'],
    queryFn: async () => (await highlightsApi.outputs()).data,
    staleTime: 5000,
  })

  // 记录状态迁移时只报一次：进页面先记基线，否则历史记录会被再报一遍
  useEffect(() => {
    if (!jobsQuery.data) return
    if (!primedJobs.current) {
      primedJobs.current = true
      for (const job of jobsQuery.data) statusRef.current[job.id] = job.status
      return
    }
    for (const job of jobsQuery.data) {
      const previous = statusRef.current[job.id]
      statusRef.current[job.id] = job.status
      if (!previous || previous === job.status) continue
      if (previous !== 'queued' && previous !== 'processing') continue
      if (job.status === 'completed') {
        toast.success(t('auto.done', { count: job.files.length }))
        void queryClient.invalidateQueries({ queryKey: ['publish', 'works'] })
        // 一键出片会先分析再出片：分析记录已落盘，素材栏的「N 段」、
        // 已分析计数和「还没分析过这条素材」提示都要跟着变
        void queryClient.invalidateQueries({ queryKey: ['highlights', 'sources'] })
        void queryClient.invalidateQueries({ queryKey: ['highlights', 'source-series'] })
        void queryClient.invalidateQueries({ queryKey: ['highlights', 'record'] })
        void queryClient.invalidateQueries({ queryKey: ['highlights', 'auto', 'preview'] })
      } else if (job.status === 'failed') {
        toast.error(job.error || t('auto.failed'))
      } else if (job.status === 'canceled') {
        toast.message(t('auto.canceled'))
      }
    }
  }, [jobsQuery.data, queryClient, t])

  const refreshJobs = () => {
    void queryClient.invalidateQueries({ queryKey: ['highlights', 'auto', 'jobs'] })
  }

  const startMutation = useMutation({
    mutationFn: async () => {
      if (batchMode && checkedIds.size > 0) {
        const res = await highlightsApi.startAutoBatch({
          material_ids: Array.from(checkedIds),
          platforms: codes,
          per,
          limit,
          kind,
          hook_first: hookFirst,
          preset,
          subs,
          sub_style: subStyle,
          bundle,
          mix,
        })
        return { batch: true as const, jobs: res.data.items }
      }
      const res = await highlightsApi.startAuto({
        material_id: activeId,
        platforms: codes,
        per,
        limit,
        kind,
        hook_first: hookFirst,
        preset,
        subs,
        sub_style: subStyle,
        bundle,
        mix,
      })
      return { batch: false as const, job: res.data }
    },
    onSuccess: (result) => {
      if (result.batch) {
        for (const job of result.jobs) statusRef.current[job.id] = job.status
        toast.success(t('auto.batchStarted', { count: result.jobs.length }))
        setCheckedIds(new Set())
        setBatchMode(false)
      } else {
        statusRef.current[result.job.id] = result.job.status
        toast.success(t('auto.started'))
      }
      refreshJobs()
    },
    onError: (error) =>
      toast.error(t('auto.startFailed'), { description: getApiErrorMessage(error) }),
  })

  const cancelMutation = useMutation({
    mutationFn: async (jobId: string) => (await highlightsApi.cancelAuto(jobId)).data,
    onSuccess: () => refreshJobs(),
    onError: (error) =>
      toast.error(t('auto.cancelFailed'), { description: getApiErrorMessage(error) }),
  })

  const applyMutation = useMutation({
    mutationFn: async (payload: { jobId: string; picks: ApplyPick[]; platforms: string[] }) =>
      (
        await highlightsApi.applyAuto(payload.jobId, {
          picks: payload.picks,
          platforms: payload.platforms,
        })
      ).data,
    onSuccess: (job) => {
      statusRef.current[job.id] = job.status
      toast.success(t('auto.applied'))
      refreshJobs()
    },
    onError: (error) =>
      toast.error(t('auto.applyFailed'), { description: getApiErrorMessage(error) }),
  })

  const deleteMutation = useMutation({
    mutationFn: async (jobId: string) => (await highlightsApi.deleteAuto(jobId)).data,
    onSuccess: () => {
      toast.success(t('auto.deleted'))
      refreshJobs()
      void queryClient.invalidateQueries({ queryKey: ['publish', 'works'] })
    },
    onError: (error) =>
      toast.error(t('auto.deleteFailed'), { description: getApiErrorMessage(error) }),
  })

  const deleteLegacy = useMutation({
    mutationFn: async (outputId: string) => (await highlightsApi.deleteOutput(outputId)).data,
    onSuccess: () => {
      toast.success(t('toast.outputDeleted'))
      void queryClient.invalidateQueries({ queryKey: ['highlights', 'outputs'] })
    },
    onError: (error) =>
      toast.error(t('toast.outputDeleteFailed'), { description: getApiErrorMessage(error) }),
  })

  const openOutputsFolder = useMutation({
    mutationFn: async () => (await highlightsApi.openOutputs()).data,
    onError: (error) =>
      toast.error(t('toast.openFailed'), { description: getApiErrorMessage(error) }),
  })

  const activeSource = sourceRows.find((item) => item.material_id === activeId)
  const batchCount = batchMode ? checkedIds.size : 0
  const startDisabled =
    (batchMode ? batchCount === 0 : !activeId) ||
    codes.length === 0 ||
    startMutation.isPending

  const toggleChecked = (materialId: string) => {
    setCheckedIds((previous) => {
      const next = new Set(previous)
      if (next.has(materialId)) next.delete(materialId)
      else next.add(materialId)
      return next
    })
  }

  const toggleCheckedSeason = (ids: string[]) => {
    setCheckedIds((previous) => {
      const next = new Set(previous)
      const allIn = ids.length > 0 && ids.every((id) => next.has(id))
      for (const id of ids) {
        if (allIn) next.delete(id)
        else next.add(id)
      }
      return next
    })
  }

  const toggleCode = (code: string) => {
    setCodes((previous) =>
      previous.includes(code)
        ? previous.filter((item) => item !== code)
        : platforms
            .filter((item) => item.code === code || previous.includes(item.code))
            .map((item) => item.code),
    )
  }

  const sourceJobs = useMemo(
    () => (activeId ? jobs.filter((job) => job.material_id === activeId) : []),
    [jobs, activeId],
  )
  const runningCount = useMemo(
    () => jobs.filter((job) => job.status === 'queued' || job.status === 'processing').length,
    [jobs],
  )
  const filteredAllJobs = useMemo(() => {
    const q = recordSearch.trim().toLowerCase()
    return jobs.filter((job) => {
      if (recordStatusFilter === 'active' && job.status !== 'queued' && job.status !== 'processing') {
        return false
      }
      if (recordStatusFilter === 'completed' && job.status !== 'completed') return false
      if (recordStatusFilter === 'failed' && job.status !== 'failed' && job.status !== 'canceled') {
        return false
      }
      if (q) {
        const hay = `${job.title || ''} ${job.material_id}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [jobs, recordSearch, recordStatusFilter])

  // 一键出片产生的成品在记录里已经能看到，历史成品区只留候选片段那一版出的
  const autoOutputIds = useMemo(() => {
    const ids = new Set<string>()
    for (const job of jobs) {
      for (const file of job.files) {
        if (file.output_id) ids.add(file.output_id)
      }
    }
    return ids
  }, [jobs])
  const legacyAll = (outputsQuery.data?.items ?? []).filter(
    (item) => !autoOutputIds.has(item.id),
  )
  // 历史成品按所选素材归属：一个成品可能由多条素材合成，命中任一条即算相关
  const legacyOutputs = activeId
    ? legacyAll.filter((item) => item.material_ids.includes(activeId))
    : legacyAll
  const legacyScoped = legacyScope === 'all' ? legacyAll : legacyOutputs

  const handlePublish = (job: HighlightAutoJob, file: HighlightAutoFile) => {
    const meta = job.bundle_meta
    // 一条成品只讲它自己那一段：标题与简介按段号取，取不到才退回整批文案
    const clip = meta?.items?.find((item) => item.i === file.segment)
    const title = clip?.title || meta?.titles?.[0] || file.name.replace(/\.mp4$/i, '')
    const topics = (meta?.tags ?? []).map((tag) => `#${tag}`).join(' ')
    usePublishStore.getState().handoffTo({
      workId: file.work_id,
      title,
      desc: clip?.desc ?? meta?.desc ?? '',
      topics,
      platform: file.platform,
    })
    onGoPublish?.()
  }

  const handleSendToCompose = (clips: { materialId: string; start: number; end: number }[]) => {
    if (!clips.length) return
    useComposeHandoffStore.getState().handoff(clips)
    onGoCompose?.()
  }

  return (
    <div className="flex h-full min-h-0 flex-col px-5 py-5 lg:px-7 lg:py-6">
      <header className="flex flex-none flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('title')}</h1>
          <p className="mt-1 text-[12px] text-ink-muted">{t('auto.subtitle')}</p>
        </div>
        <div className="flex flex-none items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            onClick={() => setAllRecordsOpen(true)}
          >
            <History className="h-3.5 w-3.5" />
            {t('auto.allRecords')}
            {jobs.length > 0 && (
              <span className="rounded bg-app-surface-2 px-1 font-mono text-[10.5px] text-ink-muted">
                {jobs.length}
              </span>
            )}
            {runningCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full bg-info/10 px-1.5 py-[1px] text-[10px] text-info">
                <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-info" />
                {t('auto.allRecordsActive', { count: runningCount })}
              </span>
            )}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            onClick={() => {
              void sourcesQuery.refetch()
              void jobsQuery.refetch()
              void outputsQuery.refetch()
              void previewQuery.refetch()
            }}
            disabled={sourcesQuery.isFetching}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', sourcesQuery.isFetching && 'animate-spin')} />
            {t('refresh')}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            onClick={() => openOutputsFolder.mutate()}
          >
            <FolderOpen className="h-3.5 w-3.5" />
            {t('openOutput')}
          </Button>
        </div>
      </header>

      <div className="mt-3 grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto xl:grid-cols-[262px_minmax(0,1fr)] xl:overflow-hidden">
        <SourcePicker
          items={sourceRows}
          loading={sourcesQuery.isLoading}
          error={sourcesQuery.error}
          onRetry={() => void sourcesQuery.refetch()}
          hasMore={Boolean(sourcesQuery.hasNextPage)}
          loadingMore={sourcesQuery.isFetchingNextPage}
          onLoadMore={() => {
            if (sourcesQuery.hasNextPage && !sourcesQuery.isFetchingNextPage) {
              void sourcesQuery.fetchNextPage()
            }
          }}
          activeId={activeId}
          checked={checkedIds}
          multiEnabled={batchMode}
          allowUnanalyzedCheck
          onToggleMulti={() => setBatchMode((value) => !value)}
          onCheckSeason={toggleCheckedSeason}
          search={search}
          only={only}
          analyzedCount={sourcesMeta?.analyzed_count ?? 0}
          total={sourcesMeta?.total ?? 0}
          onSearch={setSearch}
          onOnly={setOnly}
          onSelect={setActiveId}
          onCheck={toggleChecked}
          onGoLibrary={onGoLibrary}
          onPreview={setSourcePreview}
          view={view}
          onView={setView}
          series={seriesQuery.data?.series ?? []}
          seriesLoose={seriesQuery.data?.loose ?? 0}
          seriesLoading={seriesQuery.isLoading}
          seriesError={seriesQuery.error}
          onRetrySeries={() => void seriesQuery.refetch()}
          seasonEntries={seasonEntries}
          onToggleSeason={loadSeason}
        />

        <div className="flex min-h-0 flex-col gap-3 xl:overflow-y-auto xl:pr-1">
          <section className="flex-none overflow-hidden rounded-xl border border-line bg-app-surface shadow-card">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3.5 py-2.5">
              <h2 className="text-[13px] font-semibold text-ink">{t('auto.title')}</h2>
              <span className="min-w-0 truncate text-[11px] text-ink-muted">
                {activeSource ? (
                  <>
                    <span
                      className="text-[12.5px] font-semibold text-ink"
                      title={activeSource.title}
                    >
                      {activeSource.title}
                    </span>
                    {activeSource.duration ? (
                      <span className="text-ink-muted"> · {clock(activeSource.duration)}</span>
                    ) : null}
                  </>
                ) : (
                  t('auto.pickSource')
                )}
              </span>
            </div>

            <div className="space-y-2.5 px-3.5 py-3">
              <div>
                <div className="mb-1 flex items-baseline justify-between">
                  <span className="text-[11.5px] font-medium text-ink-secondary">
                    {t('auto.platforms')}
                  </span>
                  <span className="text-[10.5px] text-ink-faint">{t('auto.platformHint')}</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {platforms.map((item) => {
                    const on = codes.includes(item.code)
                    return (
                      <button
                        key={item.code}
                        type="button"
                        data-platform={item.code}
                        aria-pressed={on}
                        onClick={() => toggleCode(item.code)}
                        className={cn(
                          'flex items-baseline gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11.5px] transition-colors',
                          on
                            ? 'border-ink bg-ink text-app-surface'
                            : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong',
                        )}
                      >
                        <b className="font-semibold">{item.label}</b>
                        <span
                          className={cn(
                            'text-[10px]',
                            on ? 'text-app-surface/70' : 'text-ink-faint',
                          )}
                        >
                          {item.short} · ≤{item.max_duration}s
                        </span>
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="flex flex-wrap items-end gap-3">
                <label className="flex flex-col gap-1">
                  <span className="text-[10.5px] text-ink-faint">{t('settings.kind')}</span>
                  <Select
                    value={kind}
                    onValueChange={(value) => setKind(value as 'clips' | 'comp')}
                  >
                    <SelectTrigger className="h-7 w-[92px] text-[11.5px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="clips">{t('settings.clips')}</SelectItem>
                      <SelectItem value="comp">{t('settings.comp')}</SelectItem>
                    </SelectContent>
                  </Select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[10.5px] text-ink-faint">{t('auto.preset')}</span>
                  <Select
                    value={preset}
                    onValueChange={(value) => setPreset(value as HighlightPreset)}
                  >
                    <SelectTrigger className="h-7 w-[104px] text-[11.5px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="general">{t('auto.presetGeneral')}</SelectItem>
                      <SelectItem value="talk">{t('auto.presetTalk')}</SelectItem>
                      <SelectItem value="drama">{t('auto.presetDrama')}</SelectItem>
                      <SelectItem value="action">{t('auto.presetAction')}</SelectItem>
                    </SelectContent>
                  </Select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[10.5px] text-ink-faint">{t('auto.per')}</span>
                  <Select value={String(per)} onValueChange={(value) => setPer(Number(value))}>
                    <SelectTrigger className="h-7 w-[74px] text-[11.5px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {PER_OPTIONS.map((value) => (
                        <SelectItem key={value} value={String(value)}>
                          {value}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[10.5px] text-ink-faint">{t('auto.limit')}</span>
                  <Select
                    value={String(limit)}
                    onValueChange={(value) => setLimit(Number(value))}
                  >
                    <SelectTrigger className="h-7 w-[96px] text-[11.5px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {LIMIT_OPTIONS.map((value) => (
                        <SelectItem key={value} value={String(value)}>
                          {value === 0 ? t('auto.noLimit') : `≤ ${value}s`}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[10.5px] text-ink-faint">{t('auto.fill')}</span>
                  <Select
                    value={mix}
                    onValueChange={(value) =>
                      setMix(value as 'skip' | 'blur' | 'black')
                    }
                  >
                    <SelectTrigger className="h-7 w-[142px] text-[11.5px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="skip">{t('auto.fillSkip')}</SelectItem>
                      <SelectItem value="blur">{t('auto.fillBlur')}</SelectItem>
                      <SelectItem value="black">{t('auto.fillBlack')}</SelectItem>
                    </SelectContent>
                  </Select>
                </label>
                {kind === 'comp' && (
                  <label className="flex items-center gap-1.5 pb-0.5 text-[11.5px] text-ink-secondary">
                    <Switch
                      checked={hookFirst}
                      onCheckedChange={setHookFirst}
                      aria-label={t('settings.hookFirst')}
                    />
                    {t('settings.hookFirst')}
                  </label>
                )}
                <label className="flex items-center gap-1.5 pb-0.5 text-[11.5px] text-ink-secondary">
                  <Switch checked={subs} onCheckedChange={setSubs} aria-label={t('auto.subs')} />
                  {t('auto.subs')}
                </label>
                {subs && (
                  <label className="flex flex-col gap-1">
                    <span className="text-[10.5px] text-ink-faint">{t('auto.subStyle')}</span>
                    <Select
                      value={subStyle}
                      onValueChange={(value) => setSubStyle(value as HighlightSubStyle)}
                    >
                      <SelectTrigger className="h-7 w-[112px] text-[11.5px]">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="classic">{t('auto.subStyleClassic')}</SelectItem>
                        <SelectItem value="bold_yellow">{t('auto.subStyleBoldYellow')}</SelectItem>
                        <SelectItem value="boxed">{t('auto.subStyleBoxed')}</SelectItem>
                        <SelectItem value="safe_top">{t('auto.subStyleSafeTop')}</SelectItem>
                      </SelectContent>
                    </Select>
                  </label>
                )}
                <label className="flex items-center gap-1.5 pb-0.5 text-[11.5px] text-ink-secondary">
                  <Switch checked={bundle} onCheckedChange={setBundle} aria-label={t('auto.bundleTitle')} />
                  {t('auto.bundleTitle')}
                </label>
                <div className="ml-auto">
                  <Button
                    size="sm"
                    className="h-8 gap-1.5 px-3"
                    disabled={startDisabled}
                    onClick={() => startMutation.mutate()}
                  >
                    {startMutation.isPending ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Wand2 className="h-3.5 w-3.5" />
                    )}
                    {batchMode
                      ? t('auto.startBatch', { count: batchCount })
                      : runningJob
                        ? t('auto.enqueue')
                        : t('auto.start')}
                  </Button>
                </div>
              </div>

              <div className="rounded-lg bg-app-surface-2 px-2.5 py-1.5 text-[11px] leading-[1.5] text-ink-muted">
                {previewQuery.isLoading ? (
                  <span className="inline-flex items-center gap-1.5">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    {t('auto.estimating')}
                  </span>
                ) : previewQuery.isError ? (
                  <span className="text-bad">{t('auto.previewFailed')}</span>
                ) : preview ? (
                  preview.analyzed ? (
                    <>
                      {t('auto.estimate', {
                        files: preview.files,
                        dur: clock(preview.output_seconds),
                        size: fileSize(preview.bytes),
                        sec: preview.seconds,
                      })}
                      {preview.note ? <span className="text-ink-faint"> · {preview.note}</span> : null}
                    </>
                  ) : (
                    t('auto.estimateAnalysis', { sec: preview.seconds })
                  )
                ) : (
                  t('auto.estimateUnknown')
                )}
              </div>
              {preview && preview.warnings.length > 0 && (
                <ul className="space-y-0.5 text-[10.5px] text-warn">
                  {preview.warnings.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          <section className="flex flex-col gap-2">
            <div className="flex items-baseline justify-between px-0.5">
              <h2 className="text-[13px] font-semibold text-ink">{t('auto.records')}</h2>
              <span className="text-[10.5px] text-ink-faint">
                {sourceJobs.length ? t('auto.recordCount', { count: sourceJobs.length }) : ''}
              </span>
            </div>
            {jobsQuery.isLoading ? (
              <div className="flex items-center justify-center gap-2 rounded-xl border border-line bg-app-surface py-8 text-[11.5px] text-ink-muted">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {t('auto.loading')}
              </div>
            ) : !activeId ? (
              <div className="rounded-xl border border-dashed border-line bg-app-surface px-4 py-8 text-center text-[11.5px] text-ink-muted">
                {t('auto.recordsEmpty')}
              </div>
            ) : sourceJobs.length === 0 ? (
              <div className="rounded-xl border border-dashed border-line bg-app-surface px-4 py-6 text-center text-[11.5px] text-ink-muted">
                {t('auto.recordsEmptyForSource')}
              </div>
            ) : (
              sourceJobs.map((job, index) => (
                <AutoJobCard
                  key={job.id}
                  job={job}
                  platforms={platforms}
                  defaultOpen={index === 0}
                  applying={
                    applyMutation.isPending && applyMutation.variables?.jobId === job.id
                  }
                  deleting={
                    deleteMutation.isPending && deleteMutation.variables === job.id
                  }
                  onCancel={() => cancelMutation.mutate(job.id)}
                  onDelete={() => deleteMutation.mutate(job.id)}
                  onApply={(jobId, picks, targets) =>
                    applyMutation.mutate({ jobId, picks, platforms: targets })
                  }
                  onPublish={handlePublish}
                  onSendToCompose={onGoCompose ? handleSendToCompose : undefined}
                />
              ))
            )}
          </section>

          {legacyAll.length > 0 && (
            <section className="flex-none rounded-xl border border-line bg-app-surface shadow-card">
              <button
                type="button"
                onClick={() => setLegacyOpen((value) => !value)}
                className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left"
              >
                <span className="flex min-w-0 items-baseline gap-2">
                  <b className="text-[12.5px] text-ink">{t('auto.legacy.title')}</b>
                  <span className="truncate text-[10.5px] text-ink-faint">
                    {legacyScope === 'all'
                      ? t('auto.legacy.countAll', { count: legacyAll.length })
                      : legacyOutputs.length > 0
                        ? t('auto.legacy.count', { count: legacyOutputs.length })
                        : t('auto.legacy.noneForSource')}
                  </span>
                </span>
                <span className="flex-none text-[10.5px] text-info">
                  {legacyOpen ? t('auto.legacy.hide') : t('auto.legacy.show')}
                </span>
              </button>
              {legacyOpen && (
                <div className="space-y-1 border-t border-line px-3.5 py-2">
                  <p className="text-[10.5px] text-ink-faint">
                    {legacyScope === 'all' ? t('auto.legacy.hintAll') : t('auto.legacy.hint')}
                  </p>
                  {legacyScope === 'source' && legacyOutputs.length === 0 && (
                    <div
                      data-legacy-empty
                      className="space-y-1.5 rounded-lg border border-dashed border-line px-2 py-3 text-center"
                    >
                      <p className="text-[11px] text-ink-muted">
                        {t('auto.legacy.emptyForSource')}
                      </p>
                      {legacyAll.length > 0 && (
                        <button
                          type="button"
                          data-legacy-view-all
                          onClick={() => setLegacyScope('all')}
                          className="text-[10.5px] text-info hover:underline"
                        >
                          {t('auto.legacy.viewAll', { count: legacyAll.length })}
                        </button>
                      )}
                    </div>
                  )}
                  {legacyScoped.map((output) => (
                    <div
                      key={output.id}
                      data-legacy={output.id}
                      className="flex items-center gap-2 rounded-lg border border-line bg-app-surface-2 px-2 py-1.5"
                    >
                      <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">
                        {output.title || output.id}
                      </span>
                      <span className="flex-none font-mono text-[10.5px] text-ink-muted">
                        {output.files.length} · {fileSize(output.size)} · {output.created_at}
                      </span>
                      {output.files[0] && (
                        <button
                          type="button"
                          onClick={() =>
                            setLegacyPreview({
                              output,
                              index: 0,
                              name: output.files[0].name,
                            })
                          }
                          className="flex-none text-ink-faint hover:text-ink"
                          title={t('auto.job.play')}
                        >
                          <Play className="h-3.5 w-3.5" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          void highlightsApi.revealOutput(output.id, 0).catch(() => {
                            toast.error(t('toast.revealFailed'))
                          })
                        }}
                        className="flex-none text-ink-faint hover:text-ink"
                        title={t('auto.job.reveal')}
                      >
                        <FolderOpen className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => deleteLegacy.mutate(output.id)}
                        className="flex-none text-ink-faint hover:text-bad"
                        title={t('auto.legacy.delete')}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                  {legacyScope === 'all' && (
                    <button
                      type="button"
                      data-legacy-scope-source
                      onClick={() => setLegacyScope('source')}
                      className="pt-1 text-[10.5px] text-info hover:underline"
                    >
                      {t('auto.legacy.backToSource')}
                    </button>
                  )}
                </div>
              )}
            </section>
          )}
        </div>
      </div>

      <Dialog
        open={Boolean(legacyPreview)}
        onOpenChange={(open) => !open && setLegacyPreview(null)}
      >
        <DialogContent className="max-w-[720px]">
          <DialogHeader>
            <DialogTitle className="truncate text-[13px]">{legacyPreview?.name}</DialogTitle>
          </DialogHeader>
          {legacyPreview && (
            <video
              key={`${legacyPreview.output.id}-${legacyPreview.index}`}
              src={highlightsApi.outputUrl(legacyPreview.output.id, legacyPreview.index)}
              controls
              autoPlay
              className="max-h-[70vh] w-full rounded-lg bg-black"
            />
          )}
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(sourcePreview)}
        onOpenChange={(open) => !open && setSourcePreview(null)}
      >
        <DialogContent className="max-w-[720px]">
          <DialogHeader>
            <DialogTitle className="truncate text-[13px]">
              {sourcePreview?.title || sourcePreview?.material_id}
            </DialogTitle>
          </DialogHeader>
          {sourcePreview && (
            <video
              key={sourcePreview.material_id}
              src={highlightsApi.sourceUrl(sourcePreview.material_id)}
              controls
              autoPlay
              className="max-h-[70vh] w-full rounded-lg bg-black"
            />
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={allRecordsOpen} onOpenChange={setAllRecordsOpen}>
        <DialogContent className="flex max-h-[82vh] max-w-[820px] flex-col">
          <DialogHeader>
            <DialogTitle className="flex items-center justify-between gap-2 text-[14px]">
              <span>
                {t('auto.allRecordsTitle')}
                <span className="ml-2 text-[11.5px] font-normal text-ink-faint">
                  {t('auto.recordCount', { count: jobs.length })}
                </span>
              </span>
            </DialogTitle>
          </DialogHeader>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[200px] flex-1">
              <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-ink-faint" />
              <input
                value={recordSearch}
                onChange={(event) => setRecordSearch(event.target.value)}
                placeholder={t('auto.allRecordsSearch')}
                className="h-8 w-full rounded-lg border border-line bg-app-surface-2 pl-7 pr-2.5 text-[12px] text-ink outline-none focus:border-line-strong focus:bg-app-surface"
              />
            </div>
            <div className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5 text-[11px]">
              {(
                [
                  { key: 'all', label: t('auto.allRecordsFilterAll') },
                  { key: 'active', label: t('auto.allRecordsFilterActive') },
                  { key: 'completed', label: t('auto.allRecordsFilterCompleted') },
                  { key: 'failed', label: t('auto.allRecordsFilterFailed') },
                ] as const
              ).map((chip) => (
                <button
                  key={chip.key}
                  type="button"
                  onClick={() => setRecordStatusFilter(chip.key)}
                  className={cn(
                    'rounded-md px-2.5 py-1 transition-colors',
                    recordStatusFilter === chip.key
                      ? 'bg-app-surface font-medium text-ink shadow-card'
                      : 'text-ink-muted hover:text-ink',
                  )}
                >
                  {chip.label}
                </button>
              ))}
            </div>
          </div>

          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
            {filteredAllJobs.length === 0 ? (
              <div className="rounded-xl border border-dashed border-line py-10 text-center text-[11.5px] text-ink-muted">
                {jobs.length === 0 ? t('auto.recordsEmpty') : t('auto.allRecordsEmptyFiltered')}
              </div>
            ) : (
              filteredAllJobs.map((job) => {
                const running = job.status === 'queued' || job.status === 'processing'
                const platformNames = job.platforms
                  .map((code) => platforms.find((item) => item.code === code)?.label ?? code)
                  .join(' · ')
                return (
                  <div
                    key={job.id}
                    className="rounded-xl border border-line bg-app-surface-2 p-3"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={cn(
                          'h-2 w-2 flex-none rounded-full',
                          job.status === 'completed' && 'bg-good',
                          running && 'animate-pulse bg-info',
                          job.status === 'failed' && 'bg-bad',
                          job.status === 'canceled' && 'bg-ink-faint',
                        )}
                      />
                      <b className="min-w-0 flex-1 truncate text-[12.5px] text-ink">
                        {job.title || job.material_id}
                      </b>
                      <span className="rounded bg-app-surface px-1.5 py-[1px] text-[10.5px] text-ink-secondary">
                        {t(`auto.status.${job.status}`)}
                      </span>
                      <span className="text-[10.5px] text-ink-muted">
                        {job.kind === 'comp' ? t('settings.comp') : t('settings.clips')} ·{' '}
                        {platformNames}
                      </span>
                    </div>

                    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-ink-faint">
                      <span>
                        {t('auto.job.files', { count: job.files.length })}
                        {job.size > 0 ? ` · ${fileSize(job.size)}` : ''}
                      </span>
                      {job.created_at && (
                        <span>· {job.created_at.replace('T', ' ').slice(0, 16)}</span>
                      )}
                      <div className="ml-auto flex items-center gap-1.5">
                        {running && (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-6 px-2 text-[11px] text-ink-muted hover:text-bad"
                            onClick={() => cancelMutation.mutate(job.id)}
                          >
                            {t('auto.cancel')}
                          </Button>
                        )}
                        {(job.bundle_meta || job.bundle) && job.files.length > 0 && (
                          <Button
                            variant="outline"
                            size="sm"
                            className="h-6 gap-1 px-2 text-[11px]"
                            onClick={() => {
                              const anchor = document.createElement('a')
                              anchor.href = highlightsApi.autoBundleUrl(job.id)
                              anchor.download = ''
                              anchor.click()
                            }}
                          >
                            <Download className="h-3 w-3" />
                            {t('auto.job.bundle')}
                          </Button>
                        )}
                        <Button
                          variant="outline"
                          size="sm"
                          className="h-6 px-2.5 text-[11px]"
                          onClick={() => {
                            setActiveId(job.material_id)
                            setAllRecordsOpen(false)
                          }}
                        >
                          {t('auto.allRecordsLocate')}
                        </Button>
                        <button
                          type="button"
                          title={t('auto.job.delete')}
                          aria-label={t('auto.job.delete')}
                          disabled={
                            deleteMutation.isPending && deleteMutation.variables === job.id
                          }
                          onClick={() => deleteMutation.mutate(job.id)}
                          className="grid h-6 w-6 place-items-center rounded text-ink-faint hover:bg-app-surface hover:text-bad disabled:opacity-40"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {running && (
                      <div className="mt-2 space-y-1">
                        <div className="flex items-center justify-between text-[10.5px] text-ink-muted">
                          <span>{job.stage}</span>
                          <span className="font-mono">{job.progress}%</span>
                        </div>
                        <div className="h-1 overflow-hidden rounded-full bg-app-surface-3">
                          <i
                            className="block h-full rounded-full bg-ink transition-[width] duration-500"
                            style={{ width: `${job.progress}%` }}
                          />
                        </div>
                      </div>
                    )}

                    {job.status === 'failed' && job.error && (
                      <p className="mt-1.5 rounded bg-bad-soft px-2 py-1 text-[11px] text-bad">
                        {job.error}
                      </p>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
