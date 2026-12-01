import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { knowledgeApi } from '@/lib/api'
import type { KBAddCreatorPayload, KBPlatform, KBScope, PoolStatus } from '@/types/knowledge'

export const KB_WORK_PAGE_SIZE = 60

export function useKnowledgeOverview() {
  return useQuery({
    queryKey: ['kb', 'creators'],
    queryFn: async () => (await knowledgeApi.creators()).data,
    // 有博主在同步时 2 秒刷新一次进度，空闲时不轮询
    refetchInterval: (query) => {
      const creators = query.state.data?.creators ?? []
      return creators.some((item) => item.syncing) ? 2000 : false
    },
    staleTime: 5000,
  })
}

export function useKnowledgeWorks(
  platform: KBPlatform | undefined,
  creatorId: string | undefined,
  filter: { kind: string; hot: boolean; q: string },
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: ['kb', 'works', platform, creatorId, filter.kind, filter.hot, filter.q],
    queryFn: async ({ pageParam }) =>
      (
        await knowledgeApi.works(platform as KBPlatform, creatorId as string, {
          kind: filter.kind as 'all' | 'video' | 'image',
          hot: filter.hot || undefined,
          q: filter.q || undefined,
          cursor: pageParam,
          limit: KB_WORK_PAGE_SIZE,
        })
      ).data,
    initialPageParam: 0,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    enabled: enabled && Boolean(platform) && Boolean(creatorId),
    staleTime: 15000,
  })
}

export function useKnowledgeCard(
  platform: KBPlatform | undefined,
  contentId: string | undefined,
) {
  return useQuery({
    queryKey: ['kb', 'card', platform, contentId],
    queryFn: async () =>
      (await knowledgeApi.card(platform as KBPlatform, contentId as string)).data,
    enabled: Boolean(platform) && Boolean(contentId),
    staleTime: 30000,
  })
}

export function useKnowledgeAnalysis(
  platform: KBPlatform | undefined,
  creatorId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: ['kb', 'analysis', platform, creatorId],
    queryFn: async () =>
      (await knowledgeApi.analysis(platform as KBPlatform, creatorId as string)).data,
    enabled: enabled && Boolean(platform) && Boolean(creatorId),
    staleTime: 20000,
  })
}

export function useKnowledgePool() {
  return useQuery({
    queryKey: ['kb', 'pool'],
    queryFn: async () => (await knowledgeApi.pool()).data.items,
    staleTime: 5000,
  })
}

export function useAddKnowledgeCreator() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (payload: KBAddCreatorPayload) =>
      (await knowledgeApi.addCreator(payload)).data,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['kb'] })
    },
  })
}

export function useDeleteKnowledgeCreator() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (target: { platform: KBPlatform; creatorId: string }) =>
      (await knowledgeApi.removeCreator(target.platform, target.creatorId)).data,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['kb'] })
    },
  })
}

export function useSyncKnowledgeCreator() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (target: {
      platform: KBPlatform
      creatorId: string
      scope?: KBScope
      custom?: { days?: number; count?: number }
    }) =>
      (await knowledgeApi.sync(target.platform, target.creatorId, target.scope, target.custom))
        .data,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['kb'] })
    },
  })
}

export interface KBPoolDraft {
  title: string
  creator?: string
  platform?: string
  score?: number
  refs?: { content_id: string; title: string; vs: number; rate: number }[]
  hook?: string
  status?: PoolStatus
}

export function useAddPoolItem() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (payload: KBPoolDraft) =>
      (await knowledgeApi.addPool(payload)).data.item,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['kb', 'pool'] })
    },
  })
}

export function usePatchPoolItem() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (target: {
      id: string
      status?: PoolStatus
      title?: string
      hook?: string
    }) => {
      const { id, ...patch } = target
      return (await knowledgeApi.patchPool(id, patch)).data.item
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['kb', 'pool'] })
    },
  })
}

export function useDeletePoolItem() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => (await knowledgeApi.removePool(id)).data,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['kb', 'pool'] })
    },
  })
}
