import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { youtubeInsightsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import type { YtReport, YtSyncRequest } from '@/types/youtubeInsights'

export function useYtInsightsStatus(poll = false) {
  return useQuery({
    queryKey: ['yt-insights', 'status'],
    queryFn: async () => (await youtubeInsightsApi.status()).data,
    refetchInterval: (query) =>
      poll && !query.state.data?.analytics_ready ? 4000 : false,
  })
}

export function useYtInsightsOverview(days: number, enabled: boolean) {
  return useQuery({
    queryKey: ['yt-insights', 'overview', days],
    queryFn: async () => (await youtubeInsightsApi.overview(days)).data,
    enabled,
    staleTime: 5 * 60 * 1000,
  })
}

export function useYtInsightsSync() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (payload: YtSyncRequest) => {
      const result = await youtubeInsightsApi.sync(payload)
      return result.data
    },
    onSuccess: (data) => {
      void client.invalidateQueries({ queryKey: ['yt-insights'] })
      return data
    },
  })
}

export function useYtInsightsReport() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (payload: { days: number; locale: string; force?: boolean }) => {
      try {
        return (await youtubeInsightsApi.report(payload)).data
      } catch (error) {
        throw new Error(getApiErrorMessage(error))
      }
    },
    onSuccess: (data: YtReport) => {
      client.setQueryData(['yt-insights', 'report', data.generated_at], data)
    },
  })
}

export function useYtRetention(videoId: string | null) {
  return useQuery({
    queryKey: ['yt-insights', 'retention', videoId],
    queryFn: async () => (await youtubeInsightsApi.retention(videoId as string)).data,
    enabled: Boolean(videoId),
    staleTime: 30 * 60 * 1000,
  })
}
