import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { getApiErrorMessage } from '@/lib/apiError'
import { isPrivateAccessError } from '@/lib/privateAccess'
import { galleryApi, type OfflineGalleryItem } from '@/lib/workbenchExtensionsApi'

export function usePrivateOfflineTasks(locked: boolean) {
  const queryClient = useQueryClient()
  const [exportingKey, setExportingKey] = useState<string | null>(null)
  const [deletingOfflineId, setDeletingOfflineId] = useState<string | null>(null)
  const [importingCbz, setImportingCbz] = useState(false)
  const completedTranslateJobIdsRef = useRef<Set<string>>(new Set())
  const lastCompletedTaskCountRef = useRef(0)

  const {
    data: translateJobs = [],
    isError: translateJobsError,
    error: translateJobsQueryError,
  } = useQuery({
    queryKey: ['comicTranslateJobs'],
    queryFn: galleryApi.listTranslateJobs,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (query) => {
      if (query.state.status === 'error') {
        return isPrivateAccessError(query.state.error) ? false : 3000
      }
      const jobs = query.state.data ?? []
      return jobs.some((j) => j.status === 'running') ? 2000 : false
    },
  })

  useEffect(() => {
    for (const job of translateJobs) {
      if (job.status === 'completed' && !completedTranslateJobIdsRef.current.has(job.id)) {
        completedTranslateJobIdsRef.current.add(job.id)
        toast.success(
          `《${job.title}》全本 AI 汉化完成（共 ${job.translated_regions} 处气泡），已保存到本地书库`,
        )
        void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
      } else if (job.status === 'failed' && !completedTranslateJobIdsRef.current.has(job.id)) {
        completedTranslateJobIdsRef.current.add(job.id)
        toast.error(`《${job.title}》AI 汉化失败：${job.error || '未知错误'}`)
      }
    }
  }, [translateJobs, queryClient])

  const {
    data: offlineItems = [],
    isSuccess: offlineLoaded,
    isError: offlineError,
    error: offlineQueryError,
  } = useQuery({
    queryKey: ['privateOffline'],
    queryFn: galleryApi.listOffline,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchOnMount: 'always',
    refetchInterval: (query) =>
      query.state.status === 'error' && !isPrivateAccessError(query.state.error) ? 3000 : false,
  })

  const { data: progressMap = {} } = useQuery({
    queryKey: ['privateProgressMap'],
    queryFn: galleryApi.listAllProgress,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnMount: 'always',
  })

  const {
    data: offlineTasksData,
    isSuccess: tasksLoaded,
    isError: tasksError,
    error: tasksQueryError,
  } = useQuery({
    queryKey: ['privateOfflineTasks'],
    queryFn: galleryApi.listTasks,
    enabled: !locked,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchOnMount: 'always',
    refetchInterval: (query) => {
      if (query.state.status === 'error') {
        return isPrivateAccessError(query.state.error) ? false : 3000
      }
      return (query.state.data?.active_count ?? 0) > 0 ? 1000 : false
    },
  })

  const offlineTasks = offlineTasksData?.tasks ?? []
  const activeOfflineTaskCount = offlineTasksData?.active_count ?? 0

  useEffect(() => {
    const completed = offlineTasksData?.completed_count ?? 0
    if (completed > lastCompletedTaskCountRef.current) {
      void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
    }
    lastCompletedTaskCountRef.current = completed
  }, [offlineTasksData?.completed_count, queryClient])

  const handleTranslateOfflineBook = async (item: OfflineGalleryItem) => {
    try {
      await galleryApi.translateBook({ offline_item_id: item.id })
      toast.success(`已启动《${item.title}》全本 AI 汉化任务（共 ${item.page_count} 页）`)
      void queryClient.invalidateQueries({ queryKey: ['comicTranslateJobs'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleExportOffline = async (item: OfflineGalleryItem, format: 'cbz' | 'pdf') => {
    setExportingKey(`${item.id}:${format}`)
    try {
      const blob = await galleryApi.exportArchive({
        title: item.title,
        image_paths: item.image_paths,
        format,
      })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${item.title}.${format}`
      a.click()
      URL.revokeObjectURL(url)
      toast.success(`已导出 ${format.toUpperCase()}`)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setExportingKey(null)
    }
  }

  const handleDeleteOffline = async (item: OfflineGalleryItem) => {
    setDeletingOfflineId(item.id)
    try {
      await galleryApi.deleteOffline(item.id)
      toast.success(`已删除离线内容：${item.title}`)
      void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setDeletingOfflineId(null)
    }
  }

  const handleImportCbz = async (file: File) => {
    setImportingCbz(true)
    try {
      const title = file.name.replace(/\.cbz$/i, '').replace(/\.zip$/i, '') || '导入图集'
      await galleryApi.importCbz(title, file)
      toast.success(`已导入 CBZ：${title}`)
      void queryClient.invalidateQueries({ queryKey: ['privateOffline'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setImportingCbz(false)
    }
  }

  const handleRetryTask = (taskId: string) =>
    galleryApi
      .retryTask(taskId)
      .then(() => {
        toast.success('已重新加入离线缓存队列')
        void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
      })
      .catch((err) => {
        toast.error(getApiErrorMessage(err))
      })

  const handleCancelTask = (taskId: string) => {
    void galleryApi
      .cancelTask(taskId)
      .then(() => {
        toast.info('已取消缓存任务')
        void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
      })
      .catch((err) => toast.error(getApiErrorMessage(err)))
  }

  const handleDeleteTask = (taskId: string) => {
    void galleryApi
      .deleteTask(taskId)
      .then(() => queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] }))
      .catch((err) => toast.error(getApiErrorMessage(err)))
  }

  const handleClearFinishedTasks = () => {
    void galleryApi
      .clearFinishedTasks()
      .then((removed) => {
        toast.success(`已清理 ${removed} 条已结束任务`)
        void queryClient.invalidateQueries({ queryKey: ['privateOfflineTasks'] })
      })
      .catch((err) => toast.error(getApiErrorMessage(err)))
  }

  return {
    translateJobs,
    translateJobsError,
    translateJobsQueryError,
    offlineItems,
    offlineLoaded,
    offlineError,
    offlineQueryError,
    progressMap,
    offlineTasksData,
    offlineTasks,
    activeOfflineTaskCount,
    tasksLoaded,
    tasksError,
    tasksQueryError,
    exportingKey,
    deletingOfflineId,
    importingCbz,
    handleTranslateOfflineBook,
    handleExportOffline,
    handleDeleteOffline,
    handleImportCbz,
    handleRetryTask,
    handleCancelTask,
    handleDeleteTask,
    handleClearFinishedTasks,
  }
}
