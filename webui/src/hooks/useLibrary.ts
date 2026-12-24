import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { libraryApi } from '@/lib/api'
import type {
  MaterialListResponse,
  MaterialQuery,
} from '@/types/library'

export function useMaterials(params: MaterialQuery) {
  return useQuery<MaterialListResponse>({
    queryKey: [
      'libraryItems',
      params.source ?? 'all',
      params.platform ?? 'all',
      params.type ?? 'all',
      params.local ?? 'all',
      params.favorited ?? 'all',
      params.batch ?? 'all',
      params.author ?? 'all',
      params.hidden ?? 'hide',
      params.broken ?? 'all',
      params.min_duration ?? '',
      params.max_duration ?? '',
      params.min_size ?? '',
      params.max_size ?? '',
      params.collection ?? 'all',
      params.tag ?? 'all',
      params.q ?? '',
      params.since ?? '',
      params.until ?? '',
      params.sort ?? 'time',
      params.page ?? 1,
      params.page_size ?? 24,
    ],
    queryFn: async () => {
      const { data } = await libraryApi.getItems(params)
      return data
    },
    placeholderData: (previousData) => previousData,
    staleTime: 15000,
  })
}

export function useLibraryActions() {
  const queryClient = useQueryClient()

  const reveal = useMutation({
    mutationFn: (path: string) => libraryApi.reveal(path),
  })

  const remove = useMutation({
    mutationFn: (ids: string[]) => libraryApi.remove(ids),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['libraryItems'] })
    },
  })

  const queue = useMutation({
    mutationFn: (ids: string[]) => libraryApi.queue(ids),
  })

  return { reveal, remove, queue }
}
