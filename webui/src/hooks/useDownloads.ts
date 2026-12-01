import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { downloadApi, videoSiteApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import type {
  DownloadSettings,
  LinkDownloadJob,
  LinkDownloadStatus,
} from '@/types/download'

const ACTIVE_STATUSES: LinkDownloadStatus[] = ['queued', 'downloading', 'merging']

export function isActiveJob(job: LinkDownloadJob): boolean {
  return ACTIVE_STATUSES.includes(job.status)
}

export function useLinkDownloads(entry?: 'web' | 'video' | 'pan') {
  return useQuery({
    queryKey: ['linkDownloads', entry ?? 'all'],
    queryFn: async () => {
      const { data } = await downloadApi.jobs(entry)
      return data
    },
    refetchInterval: (query) =>
      (query.state.data?.jobs ?? []).some(isActiveJob) ? 1000 : false,
    refetchOnWindowFocus: false,
  })
}

export function useDownloadSettings() {
  return useQuery({
    queryKey: ['downloadSettings'],
    queryFn: async () => {
      const { data } = await downloadApi.getSettings()
      return data
    },
    staleTime: 30000,
    refetchOnWindowFocus: false,
  })
}

export function useSaveDownloadSettings() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('settings')
  return useMutation({
    mutationFn: async (payload: DownloadSettings) => {
      const { data } = await downloadApi.saveSettings(payload)
      return data
    },
    onSuccess: (data) => {
      queryClient.setQueryData(['downloadSettings'], data)
      void queryClient.invalidateQueries({ queryKey: ['downloadQueue'] })
      toast.success(t('page.saved'))
    },
    onError: (error: Error) => {
      toast.error(t('page.saveFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useDownloadQueue() {
  return useQuery({
    queryKey: ['downloadQueue'],
    queryFn: async () => {
      const { data } = await downloadApi.queue()
      return data
    },
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return 8000
      if (!data.paused && (data.stats.running > 0 || data.stats.queued > 0)) return 1500
      return 15000
    },
    refetchOnWindowFocus: false,
  })
}

function useQueueAction<TArgs>(
  action: (args: TArgs) => Promise<unknown>,
  successKey: string | ((result: unknown, args: TArgs) => string),
  options: { withCount?: boolean } = {},
) {
  const queryClient = useQueryClient()
  const { t } = useTranslation('tasks')
  return useMutation({
    mutationFn: action,
    onSuccess: (result, args) => {
      void queryClient.invalidateQueries({ queryKey: ['downloadQueue'] })
      void queryClient.invalidateQueries({ queryKey: ['downloadSettings'] })
      void queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
      if (options.withCount) {
        const count =
          result && typeof result === 'object' && 'canceled' in result
            ? Number((result as { canceled: number }).canceled)
            : 0
        toast.success(t('queue.clearDone', { count }))
      } else {
        toast.success(
          t(typeof successKey === 'function' ? successKey(result, args) : successKey),
        )
      }
    },
    onError: (error: Error) => {
      toast.error(t('queue.actionFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function usePauseDownloadQueue() {
  return useQueueAction(
    async (paused: boolean) => (await downloadApi.pauseQueue(paused)).data,
    (_result, paused) => (paused ? 'queue.paused' : 'queue.resumed'),
  )
}

export function useClearDownloadQueue() {
  return useQueueAction<void>(
    async () => (await downloadApi.clearQueue()).data,
    'queue.clearDone',
    { withCount: true },
  )
}

export function useRequeueDownloadJob() {
  return useQueueAction(
    async (jobId: string) => (await downloadApi.requeue(jobId)).data,
    'queue.requeueDone',
  )
}

export function useFrontDownloadJob() {
  return useQueueAction(
    async (jobId: string) => (await downloadApi.moveToFront(jobId)).data,
    'queue.topDone',
  )
}

export function useCancelDownloadJob() {
  return useQueueAction(
    async (jobId: string) => (await downloadApi.cancel(jobId)).data,
    'queue.cancelDone',
  )
}

export function usePauseDownloadJob() {
  return useQueueAction(
    async (jobId: string) => (await downloadApi.pause(jobId)).data,
    'queue.pauseDownloadDone',
  )
}

export function useResumeDownloadJob() {
  return useQueueAction(
    async (jobId: string) => (await downloadApi.resume(jobId)).data,
    'queue.resumeDownloadDone',
  )
}

export function useRetryDownloadJob() {
  return useQueueAction(
    async (jobId: string) => (await downloadApi.retry(jobId)).data,
    'queue.retryDone',
  )
}

export function useRemoveDownloadJob() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('tasks')
  return useMutation({
    mutationFn: async (jobId: string) => {
      await downloadApi.remove(jobId, false)
      return jobId
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['downloadQueue'] })
      void queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
      toast.success(t('queue.removeDone'))
    },
    onError: (error: Error) => {
      toast.error(t('queue.actionFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useVideoSiteTasks() {
  return useQuery({
    queryKey: ['videoSiteDownloads'],
    queryFn: async () => {
      const { data } = await videoSiteApi.downloads()
      return data
    },
    refetchInterval: (query) =>
      (query.state.data?.tasks ?? []).some((task) => task.status === 'running')
        ? 2000
        : 15000,
    refetchOnWindowFocus: false,
  })
}

function useVideoTaskAction<TArgs>(
  action: (args: TArgs) => Promise<unknown>,
  successKey: string,
) {
  const queryClient = useQueryClient()
  const { t } = useTranslation('tasks')
  return useMutation({
    mutationFn: action,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] })
      void queryClient.invalidateQueries({ queryKey: ['downloadQueue'] })
      toast.success(t(successKey))
    },
    onError: (error: Error) => {
      toast.error(t('video.actionFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function usePauseVideoTask() {
  return useVideoTaskAction(
    async (taskId: string) => (await videoSiteApi.pauseDownload(taskId)).data,
    'video.pauseRequested',
  )
}

export function useResumeVideoTask() {
  return useVideoTaskAction(
    async (taskId: string) => (await videoSiteApi.resumeDownload(taskId)).data,
    'video.resumeRequested',
  )
}

export function useCancelVideoTask() {
  return useVideoTaskAction(
    async (taskId: string) => (await videoSiteApi.cancelDownload(taskId)).data,
    'video.cancelRequested',
  )
}

export function useDeleteVideoTask() {
  return useVideoTaskAction(
    async (taskId: string) => (await videoSiteApi.deleteDownload(taskId)).data,
    'video.removed',
  )
}
