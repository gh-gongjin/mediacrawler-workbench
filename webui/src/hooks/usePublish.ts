import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { publishApi } from '@/lib/api'
import type { PublishTaskCreate, PublishWorksParams } from '@/types/publish'
import type { PublishWorkFilter } from '@/store/publishStore'

/** 一页多少条作品：后端只探测这一页，滚到底再取下一页（素材上千条时这是关键） */
export const PUBLISH_PAGE_SIZE = 60

export function usePublishPlatforms() {
  return useQuery({
    queryKey: ['publish', 'platforms'],
    queryFn: async () => (await publishApi.platforms()).data,
    staleTime: 15000,
  })
}

export function usePublishWorks(filter: PublishWorkFilter, keyword: string) {
  const params: PublishWorksParams = {
    ratio: filter.ratio,
    duration: filter.duration,
    subtitled: filter.subtitled,
    includePublished: filter.includePublished,
  }
  return useInfiniteQuery({
    // 筛选条件进 key：切画幅 / 时长 / 显示已发布都会重新取第一页
    queryKey: ['publish', 'works', params, keyword],
    queryFn: async ({ pageParam }) =>
      (await publishApi.works(params, keyword || undefined, PUBLISH_PAGE_SIZE, pageParam)).data,
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => {
      // 后端没给 has_more（旧版本）就当作已经到底，避免无限翻页
      if (!lastPage.has_more) return undefined
      return pages.reduce((loaded, page) => loaded + page.items.length, 0)
    },
    staleTime: 15000,
  })
}

/** 发布记录：有活跃任务时 2 秒轮询，全部终态后停止，不空转。 */
export function usePublishTasks(status: string) {
  return useQuery({
    queryKey: ['publish', 'tasks', status],
    queryFn: async () => (await publishApi.tasks(status)).data,
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? []
      const active = items.some((task) =>
        ['queued', 'preparing', 'uploading', 'verifying'].includes(task.status),
      )
      return active ? 2000 : false
    },
    staleTime: 1000,
  })
}

export function useCreatePublishTasks() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: PublishTaskCreate) =>
      (await publishApi.createTasks(body)).data,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['publish', 'tasks'] })
      void client.invalidateQueries({ queryKey: ['publish', 'works'] })
      void client.invalidateQueries({ queryKey: ['publish', 'platforms'] })
    },
  })
}

export function usePublishTaskAction() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, action }: { id: string; action: 'retry' | 'cancel' }) =>
      action === 'retry'
        ? (await publishApi.retryTask(id)).data
        : (await publishApi.cancelTask(id)).data,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['publish', 'tasks'] })
    },
  })
}

export function useDeletePublishTask() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => (await publishApi.deleteTask(id)).data,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['publish', 'tasks'] })
      // 删掉成功记录后成品会回到「待发布」，「已发 N 次」也要跟着重算
      void client.invalidateQueries({ queryKey: ['publish', 'works'] })
    },
  })
}

export function usePublishAuthStatus() {
  return useQuery({
    queryKey: ['publish', 'auth'],
    queryFn: async () => (await publishApi.authStatus()).data,
    staleTime: 10000,
  })
}
