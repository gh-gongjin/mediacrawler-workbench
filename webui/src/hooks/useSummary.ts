import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { summaryApi } from '@/lib/api'
import type { SummaryLookupMap } from '@/types/summary'

/** 列表页一次批量查摘要状态；有任务在跑时自动轮询，其余时间不打扰后端。 */
export function useSummaryLookup(refs: string[], enabled = true) {
  const normalized = useMemo(
    () =>
      Array.from(new Set(refs.map((item) => item.trim()).filter(Boolean)))
        .sort()
        .slice(0, 300),
    [refs],
  )

  return useQuery({
    queryKey: ['summaryLookup', normalized],
    queryFn: async () => (await summaryApi.lookup(normalized)).data.items,
    enabled: enabled && normalized.length > 0,
    staleTime: 15_000,
    retry: false,
    refetchInterval: (query) =>
      Object.values(query.state.data ?? {}).some((item) => item.state === 'running')
        ? 2000
        : false,
  })
}

export function summaryItemOf(
  map: SummaryLookupMap | undefined,
  path: string | null | undefined,
) {
  if (!map || !path) return undefined
  return map[path]
}
