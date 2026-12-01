import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { trackingApi } from '@/lib/api'
import type {
  AutoTrackingState,
  PlatformTrackingSettings,
  TrackedCreator,
} from '@/types/crawler'

export function trackingKey(creator: Pick<TrackedCreator, 'platform' | 'creator_id'>): string {
  return `${creator.platform}:${creator.creator_id}`
}

const DEFAULT_PLATFORM_TRACKING: PlatformTrackingSettings = {
  interval_hours: 6,
  per_creator: 15,
  comments_enabled: false,
  comments_count: 10,
  media_enabled: true,
}

/** 某平台的追更设置；旧后端没有 per_platform 时退回平铺字段（抖音语义） */
export function platformTrackingSettings(
  state: AutoTrackingState | undefined,
  platform: string,
): PlatformTrackingSettings {
  const shard = state?.settings.per_platform?.[platform]
  if (shard) return shard
  const settings = state?.settings
  if (!settings) return DEFAULT_PLATFORM_TRACKING
  return {
    interval_hours: settings.interval_hours,
    per_creator: settings.per_creator,
    comments_enabled: settings.comments_enabled,
    comments_count: settings.comments_count,
    media_enabled: settings.media_enabled,
  }
}

export function useAutoTracking() {
  return useQuery({
    queryKey: ['tracking'],
    queryFn: async () => {
      const { data } = await trackingApi.get()
      return data
    },
    refetchInterval: 5000,
    staleTime: 2000,
  })
}

export function useUpdateAutoTracking() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: async (payload: Parameters<typeof trackingApi.update>[0]) => {
      const { data } = await trackingApi.update(payload)
      return data
    },
    onSuccess: (state) => {
      queryClient.setQueryData(['tracking'], state)
      void queryClient.invalidateQueries({ queryKey: ['tracking'] })
    },
  })
}

interface ToggleVariables {
  platform: string
  creator_id: string
  name: string
}

export function useToggleTrackedCreator() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('favorites')
  const update = useUpdateAutoTracking()

  return useMutation({
    mutationFn: async (creator: ToggleVariables) => {
      const state = queryClient.getQueryData<AutoTrackingState>(['tracking'])
      if (!state) throw new Error(t('tracking.toast.notReady'))
      const key = trackingKey(creator)
      const wasTracked = state.creators.some((item) => trackingKey(item) === key)
      const creators = wasTracked
        ? state.creators.filter((item) => trackingKey(item) !== key)
        : [...state.creators, { platform: creator.platform, creator_id: creator.creator_id }]
      const settings =
        creators.length === 0 ? { ...state.settings, enabled: false } : state.settings
      // 单平台分片提交：只替换该平台的创作者选择，其他平台原样保留
      const next = await update.mutateAsync({
        settings,
        creators: creators
          .filter((item) => item.platform === creator.platform)
          .map((item) => ({ platform: item.platform, creator_id: item.creator_id })),
        platform_scope: creator.platform,
      })
      return { next, wasTracked, stoppedAll: wasTracked && creators.length === 0 }
    },
    onSuccess: ({ next }) => {
      // 反馈落在页面里：创作者行的「追更」徽标与快捷按钮状态会随 query 数据变化，
      // 失败则由调用方在该行内展开错误条。这里刻意不弹顶部提示条。
      queryClient.setQueryData(['tracking'], next)
    },
  })
}
