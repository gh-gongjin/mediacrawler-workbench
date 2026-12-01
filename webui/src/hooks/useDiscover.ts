import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { discoverApi } from '@/lib/api'

export function useHotList(
  platform: string,
  limit = 50,
  options: { enabled?: boolean; refetchInterval?: number | false } = {},
) {
  return useQuery({
    queryKey: ['discover', 'hot', platform, limit],
    queryFn: async () => (await discoverApi.getHot(platform, limit)).data,
    // 后端缓存 4 分钟，前端最短轮询 5 分钟，保证每轮都能取到新数据。
    staleTime: 240_000,
    // 榜单失败由面板内状态条呈现，自动重试只会放大上游频控。
    retry: 0,
    placeholderData: keepPreviousData,
    enabled: options.enabled ?? true,
    refetchInterval: options.refetchInterval ?? false,
  })
}
