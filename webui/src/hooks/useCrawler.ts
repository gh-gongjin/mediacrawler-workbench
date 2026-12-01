import { useEffect, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { crawlerApi, configApi, dataApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { normalizeStartConfig } from '@/lib/startConfig'
import { useCrawlerStore, selectAnyCrawlRunning, selectRunStateSignature } from '@/store/crawlerStore'
import type {
  CommentRecord,
  CrawlerConfig,
  NoteRecord,
  RecordKind,
  RecordListResponse,
  RecordSort,
} from '@/types/crawler'

/** 启动时取各平台保存的运行选项，灌进 store（本会话已编辑过的平台会被跳过） */
export function usePlatformRunOptions() {
  return useQuery({
    queryKey: ['platformRunOptions'],
    queryFn: async () => {
      const { data } = await configApi.getPlatformRunOptions()
      useCrawlerStore.getState().hydratePlatformOptions(data.options ?? {})
      return data.options ?? {}
    },
    staleTime: Infinity,
  })
}

export function useCrawlerStatus() {  return useQuery({
    queryKey: ['crawlerStatus'],
    queryFn: async () => {
      const { data } = await crawlerApi.getStatus()
      const { applyRunState, setStatus, setRunningInfo, setProgress, runs } =
        useCrawlerStore.getState()
      if (data.platforms) {
        // 聚合状态：每个平台各存一份，后端已消失的平台回落 idle
        for (const [plat, run] of Object.entries(data.platforms)) {
          applyRunState(plat, {
            status: run.status,
            crawlerType: run.crawler_type ?? null,
            startedAt: run.started_at ?? null,
            progress: run.progress ?? null,
          })
        }
        for (const plat of Object.keys(runs)) {
          if (!(plat in data.platforms)) {
            applyRunState(plat, {
              status: 'idle',
              crawlerType: null,
              startedAt: null,
              progress: null,
            })
          }
        }
        return data
      }
      setStatus(data.status)
      setRunningInfo(data.platform, data.crawler_type, data.started_at)
      setProgress(data.progress ?? null)
      return data
    },
    // 首屏取一次快照；后续由状态 WebSocket 推送，断线时由该 hook 自行回退轮询
    refetchInterval: false,
  })
}

export function useStartCrawler() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('common')
  const setStatus = useCrawlerStore((state) => state.setStatus)
  const setProgress = useCrawlerStore((state) => state.setProgress)
  const setStartError = useCrawlerStore((state) => state.setStartError)
  const clearLogs = useCrawlerStore((state) => state.clearLogs)

  return useMutation({
    mutationFn: async (config: CrawlerConfig) => {
      const normalized = normalizeStartConfig(config)
      return crawlerApi.start(normalized)
    },
    onMutate: () => {
      clearLogs()
      setProgress(null)
      setStartError(null)
      setStatus('running')
    },
    onSuccess: () => {
      setStartError(null)
      const { config, updateConfig } = useCrawlerStore.getState()
      if (config.creator_resume && config.creator_resume !== 'none') {
        updateConfig({ creator_resume: 'none', creator_boundary: 0, creator_boundary_id: '' })
      }
      // 就地反馈已足够：按钮态 + 「本次运行」面板 + 顶栏「采集中」徽标
      queryClient.invalidateQueries({ queryKey: ['crawlerStatus'] })
      queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
    },
    onError: (error: Error) => {
      const message = getApiErrorMessage(error)
      setStatus('idle')
      setStartError(message)
      toast.error(t('toast.startFailed', { message }))
    },
  })
}

export function useStopCrawler() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('common')
  const setStatus = useCrawlerStore((state) => state.setStatus)

  return useMutation({
    // 不带 platform 就停掉所有在跑的平台；带 platform 只停该平台
    mutationFn: (platform?: string) => crawlerApi.stop(platform),
    onMutate: () => {
      setStatus('stopping')
    },
    onSuccess: () => {
      // 就地反馈：运行面板回到 idle、任务中心状态变化
      setStatus('idle')
      queryClient.invalidateQueries({ queryKey: ['crawlerStatus'] })
      queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
    },
    onError: (error: Error) => {
      toast.error(t('toast.stopFailed', { message: error.message }))
    },
  })
}

export function useCrawlRuns(limit = 500) {
  const queryClient = useQueryClient()
  // 运行态（开始/结束/重试/换平台）一变就重取；运行中只按低频兜底，
  // 不再让任务列表每 4 秒打一遍全量记录索引。
  const signature = useCrawlerStore(selectRunStateSignature)
  const busy = useCrawlerStore(selectAnyCrawlRunning)
  useEffect(() => {
    queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
    queryClient.invalidateQueries({ queryKey: ['dataSummary'] })
  }, [signature, queryClient])

  return useQuery({
    queryKey: ['crawlRuns', limit],
    queryFn: async () => {
      const { data } = await crawlerApi.getRuns(limit)
      return data.runs
    },
    refetchInterval: busy ? 20000 : false,
  })
}

export function useDeleteCrawlRun() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('common')

  return useMutation({
    mutationFn: (runId: string) => crawlerApi.deleteRun(runId),
    onSuccess: () => {
      toast.success(t('toast.runRemoved'))
      queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
    },
    onError: (error: Error) => {
      toast.error(t('toast.runRemoveFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

/**
 * 重试一条已结束的任务。
 *
 * `silent` 给「弹窗内自带落点」的调用方用（比如登录失效续采框：结果直接体现在
 * 采集面板切到运行态上），这类场景不许再弹顶部提示条。任务列表页仍走默认带提示。
 */
export function useRetryCrawlRun(options: { silent?: boolean } = {}) {
  const silent = options.silent === true
  const queryClient = useQueryClient()
  const { t } = useTranslation('common')
  const setStatus = useCrawlerStore((state) => state.setStatus)
  const setProgress = useCrawlerStore((state) => state.setProgress)
  const clearLogs = useCrawlerStore((state) => state.clearLogs)

  return useMutation({
    mutationFn: (runId: string) => crawlerApi.retryRun(runId),
    onMutate: () => {
      // Mirror a fresh start so the new run's logs are not filtered by the old run's ids.
      clearLogs()
      setProgress(null)
      setStatus('running')
    },
    onSuccess: () => {
      if (!silent) toast.success(t('toast.runRetried'))
      queryClient.invalidateQueries({ queryKey: ['crawlerStatus'] })
      queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
      queryClient.invalidateQueries({ queryKey: ['dataRuns'] })
    },
    onError: (error: Error) => {
      setStatus('idle')
      if (!silent) toast.error(t('toast.runRetryFailed', { message: getApiErrorMessage(error) }))
      queryClient.invalidateQueries({ queryKey: ['crawlerStatus'] })
    },
  })
}

export function useCrawlerLogs() {
  const setLogs = useCrawlerStore((state) => state.setLogs)

  return useQuery({
    queryKey: ['crawlerLogs'],
    queryFn: async () => {
      const { data } = await crawlerApi.getLogs(500)
      setLogs(data.logs)
      return data.logs
    },
    refetchInterval: false,
  })
}

export function usePlatforms() {
  return useQuery({
    queryKey: ['platforms'],
    queryFn: async () => {
      const { data } = await configApi.getPlatforms()
      return data.platforms
    },
    staleTime: Infinity,
  })
}

export function useConfigOptions() {
  return useQuery({
    queryKey: ['configOptions'],
    queryFn: async () => {
      const { data } = await configApi.getOptions()
      return data
    },
    staleTime: Infinity,
  })
}

export function useDataRuns() {
  return useQuery({
    queryKey: ['dataRuns'],
    queryFn: async () => {
      const { data } = await dataApi.getRuns()
      return data.runs
    },
    refetchInterval: 30000,
    staleTime: 15000,
  })
}

export function useDataSummary() {
  const queryClient = useQueryClient()
  const signature = useCrawlerStore(selectRunStateSignature)
  const busy = useCrawlerStore(selectAnyCrawlRunning)
  // 汇总只在采集收尾（写入落库）后需要刷新；运行中低频兜底，空闲不轮询。
  useEffect(() => {
    queryClient.invalidateQueries({ queryKey: ['dataSummary'] })
  }, [signature, queryClient])

  return useQuery({
    queryKey: ['dataSummary'],
    queryFn: async () => {
      const { data } = await dataApi.getSummary()
      return data
    },
    refetchInterval: busy ? 60000 : false,
    staleTime: 15000,
  })
}

interface RecordsOptions {
  kind: RecordKind
  platform?: string
  q?: string
  run?: string
  noteId?: string
  sort?: RecordSort
  page?: number
  pageSize?: number
  enabled?: boolean
}

export function useRecords<T extends NoteRecord | CommentRecord>({
  kind,
  platform,
  q,
  run,
  noteId,
  sort = 'time',
  page = 1,
  pageSize = 20,
  enabled = true,
}: RecordsOptions) {
  return useQuery<RecordListResponse<T>>({
    queryKey: [
      'records',
      kind,
      platform ?? 'all',
      run ?? 'all',
      noteId ?? '',
      q ?? '',
      sort,
      page,
      pageSize,
    ],
    queryFn: async () => {
      const { data } = await dataApi.getRecords({
        kind,
        platform: platform && platform !== 'all' ? platform : undefined,
        run: run && run !== 'all' ? run : undefined,
        note_id: noteId,
        q: q || undefined,
        sort,
        page,
        page_size: pageSize,
      })
      return data as RecordListResponse<T>
    },
    placeholderData: (previousData, previousQuery) =>
      previousQuery?.queryKey[1] === kind &&
      previousQuery?.queryKey[4] === (noteId ?? '')
        ? previousData
        : undefined,
    staleTime: 30000,
    enabled,
  })
}

export function useDataFiles() {
  return useQuery({
    queryKey: ['dataFiles'],
    queryFn: async () => {
      const { data } = await dataApi.getFiles()
      return data.files
    },
    staleTime: 30000,
  })
}

export function useDebouncedValue<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])

  return debounced
}

export function useNow(active: boolean, interval = 1000) {
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    if (!active) return
    const timer = setInterval(() => setNow(Date.now()), interval)
    return () => clearInterval(timer)
  }, [active, interval])

  return now
}
