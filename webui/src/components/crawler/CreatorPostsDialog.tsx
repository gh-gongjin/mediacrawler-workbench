import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import {
  Check,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Heart,
  ListVideo,
  Loader2,
  RotateCw,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { crawlerApi, creatorApi } from '@/lib/api'
import { formatCompactNumber } from '@/lib/format'
import { parseUrl, splitCreatorEntries } from '@/lib/urlParser'
import { cn } from '@/lib/utils'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CreatorFavorite, CreatorPost } from '@/types/crawler'

const DOUYIN_PROFILE = 'https://www.douyin.com/user/'
const PAGE_SIZE = 9

interface CreatorPostsDialogProps {
  favorite: CreatorFavorite | null
  open: boolean
  onOpenChange: (open: boolean) => void
  persistProfile?: boolean
}

export function CreatorPostsDialog({
  favorite,
  open,
  onOpenChange,
  persistProfile = true,
}: CreatorPostsDialogProps) {
  const { t, i18n } = useTranslation('config')
  const queryClient = useQueryClient()
  const config = useCrawlerStore((state) => state.config)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [pageIndex, setPageIndex] = useState(0)
  const gridRef = useRef<HTMLDivElement>(null)

  const {
    data: postsData,
    isLoading,
    isError,
    isFetching,
    error,
    refetch,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useInfiniteQuery({
    queryKey: ['creatorPosts', favorite?.platform ?? '', favorite?.creator_id ?? ''],
    queryFn: async ({ pageParam }) => {
      const { data: result } = await crawlerApi.getCreatorPosts(
        favorite!.platform,
        favorite!.creator_id,
        pageParam,
      )
      return result
    },
    initialPageParam: '',
    getNextPageParam: (lastPage) =>
      lastPage.has_more && lastPage.cursor ? lastPage.cursor : undefined,
    enabled: open && favorite !== null,
    retry: false,
    staleTime: 60000,
    refetchOnWindowFocus: false,
  })

  useEffect(() => {
    setSelected(new Set())
    setPageIndex(0)
  }, [favorite?.creator_id, open])

  useEffect(() => {
    gridRef.current?.scrollTo({ top: 0 })
  }, [pageIndex])

  const data = postsData?.pages[0]

  useEffect(() => {
    if (!persistProfile || !data || !favorite) return
    const canonicalId = data.creator_id || favorite.creator_id
    const nickname = data.nickname || favorite.nickname
    const avatar = data.avatar || favorite.avatar
    const source =
      favorite.platform === 'dy' && canonicalId.startsWith('MS4wLjABAAAA')
        ? `${DOUYIN_PROFILE}${canonicalId}`
        : favorite.source
    if (
      canonicalId === favorite.creator_id &&
      nickname === favorite.nickname &&
      avatar === favorite.avatar &&
      source === favorite.source
    ) {
      return
    }
    creatorApi
      .saveFavorite({
        platform: favorite.platform,
        creator_id: canonicalId,
        nickname,
        avatar,
        source,
      })
      .then(async () => {
        if (canonicalId === favorite.creator_id) return
        await creatorApi
          .deleteFavorite(favorite.platform, favorite.creator_id)
          .catch(() => undefined)
      })
      .then(() =>
        queryClient.invalidateQueries({
          queryKey: ['creatorFavorites', favorite.platform],
        }),
      )
      .catch(() => undefined)
  }, [data, favorite, persistProfile, queryClient])

  const posts = useMemo(() => {
    const seen = new Set<string>()
    const merged: CreatorPost[] = []
    for (const page of postsData?.pages ?? []) {
      for (const post of page.posts) {
        if (seen.has(post.id)) continue
        seen.add(post.id)
        merged.push(post)
      }
    }
    return merged
  }, [postsData])
  const pageCount = Math.max(1, Math.ceil(posts.length / PAGE_SIZE))
  const pagePosts = posts.slice(pageIndex * PAGE_SIZE, (pageIndex + 1) * PAGE_SIZE)
  const pageIds = pagePosts.map((post) => post.id)
  const pageAllSelected = pageIds.length > 0 && pageIds.every((id) => selected.has(id))
  const canGoPrev = pageIndex > 0
  const canGoNext = pageIndex < pageCount - 1 || hasNextPage
  const errorInfo = isError && posts.length === 0 ? getPostsError(error, t) : null
  const displayName =
    favorite?.nickname || data?.nickname || favorite?.creator_id || ''
  const avatar = favorite?.avatar || data?.avatar || ''

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const togglePage = () => {
    setSelected((prev) => {
      const next = new Set(prev)
      for (const id of pageIds) {
        if (pageAllSelected) next.delete(id)
        else next.add(id)
      }
      return next
    })
  }

  const handlePrevPage = () => {
    setPageIndex((index) => Math.max(0, index - 1))
  }

  const handleNextPage = async () => {
    if (isFetchingNextPage) return
    if (pageIndex < pageCount - 1) {
      setPageIndex((index) => index + 1)
      return
    }
    if (!hasNextPage) return
    try {
      const result = await fetchNextPage()
      if ((result.data?.pages.length ?? 0) > (postsData?.pages.length ?? 0)) {
        setPageIndex((index) => index + 1)
      }
    } catch {
      toast.error(t('favorites.postsError'))
    }
  }

  const handleApply = () => {
    if (!favorite || selected.size === 0) return
    const current = splitCreatorEntries(config.specified_ids)
    const existing = new Set(
      current.map((entry) => parseUrl(entry, favorite.platform).id),
    )
    const merged = [...current]
    for (const id of selected) {
      if (!existing.has(id)) {
        existing.add(id)
        merged.push(id)
      }
    }
    updateConfig({ crawler_type: 'detail', specified_ids: merged.join('\n') })
    toast.success(t('favorites.applied', { count: selected.size }))
    onOpenChange(false)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[760px]">
        <DialogHeader>
          <div className="flex items-center gap-3">
            {avatar ? (
              <img
                src={avatar}
                alt=""
                referrerPolicy="no-referrer"
                className="h-9 w-9 flex-shrink-0 rounded-full border border-line object-cover"
              />
            ) : (
              <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full border border-line bg-app-surface-3 text-[13px] font-medium text-ink-muted">
                {(displayName || '?').slice(0, 1)}
              </span>
            )}
            <div className="min-w-0">
              <DialogTitle>{t('favorites.postsTitle', { name: displayName })}</DialogTitle>
              <DialogDescription>{t('favorites.postsDescription')}</DialogDescription>
            </div>
          </div>
        </DialogHeader>

        {isLoading ? (
          <div className="flex h-[220px] items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('favorites.postsLoading')}
          </div>
        ) : errorInfo ? (
          <div className="rounded-lg border border-line bg-app-surface-2 px-4 py-6 text-center">
            <p className="text-[12.5px] font-medium text-ink">{errorInfo.title}</p>
            {errorInfo.detail && (
              <p className="mt-1 break-words text-[11px] leading-[1.6] text-ink-muted">
                {errorInfo.detail}
              </p>
            )}
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="mt-3"
              disabled={isFetching}
              onClick={() => refetch()}
            >
              <RotateCw className={cn(isFetching && 'animate-spin')} />
              {t('favorites.postsRetry')}
            </Button>
          </div>
        ) : posts.length === 0 ? (
          <div className="flex h-[160px] items-center justify-center text-[12px] text-ink-muted">
            {t('favorites.postsEmpty')}
          </div>
        ) : (
          <div
            ref={gridRef}
            className="grid max-h-[calc(100vh-320px)] auto-rows-max grid-cols-2 gap-2.5 overflow-y-auto pr-1 sm:grid-cols-3"
          >
            {pagePosts.map((post) => {
              const isSelected = selected.has(post.id)
              return (
                <div
                  key={post.id}
                  className={cn(
                    'relative overflow-hidden rounded-lg border transition-colors',
                    isSelected
                      ? 'border-ink'
                      : 'border-line hover:border-line-strong',
                  )}
                >
                  <button
                    type="button"
                    aria-pressed={isSelected}
                    onClick={() => toggle(post.id)}
                    className="block w-full text-left"
                  >
                    <span className="relative block aspect-video bg-app-surface-3">
                      {post.cover ? (
                        <img
                          src={post.cover}
                          alt=""
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <span className="flex h-full items-center justify-center text-ink-faint">
                          <ListVideo className="h-5 w-5" />
                        </span>
                      )}
                      <span
                        className={cn(
                          'absolute right-1.5 top-1.5 flex h-4 w-4 items-center justify-center rounded-[5px] border transition-colors',
                          isSelected
                            ? 'border-ink bg-ink text-app-surface'
                            : 'border-white/80 bg-black/25 text-transparent',
                        )}
                      >
                        <Check className="h-3 w-3" />
                      </span>
                    </span>
                    <span className="block px-2.5 py-2">
                      <span className="line-clamp-2 min-h-[2.6em] whitespace-normal break-words text-[12px] font-medium leading-[1.3] text-ink">
                        {post.title || post.id}
                      </span>
                      <span className="mt-1 flex items-center gap-2 pr-6 text-[10.5px] text-ink-faint">
                        <span className="inline-flex items-center gap-0.5">
                          <Heart className="h-3 w-3" />
                          {formatCompactNumber(post.likes, i18n.language)}
                        </span>
                        {post.published_at > 0 && (
                          <span>{formatPostDate(post.published_at, i18n.language)}</span>
                        )}
                      </span>
                    </span>
                  </button>
                  <a
                    href={post.url}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={t('favorites.openOriginal')}
                    title={t('favorites.openOriginal')}
                    className="absolute bottom-1.5 right-1.5 flex h-5 w-5 items-center justify-center rounded text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                  >
                    <ExternalLink className="h-3 w-3" />
                  </a>
                </div>
              )
            })}
          </div>
        )}

        {!isLoading && !errorInfo && posts.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3 text-[11.5px]">
              <button
                type="button"
                onClick={togglePage}
                className="text-ink-secondary transition-colors hover:text-ink"
              >
                {pageAllSelected
                  ? t('favorites.selectNonePage')
                  : t('favorites.selectAllPage')}
              </button>
              <span className="text-ink-faint">
                {t('favorites.loaded', { count: posts.length })}
              </span>
              <span className="text-ink-faint">
                {t('favorites.selected', { count: selected.size })}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 w-7 px-0"
                aria-label={t('favorites.pagePrev')}
                disabled={!canGoPrev || isFetchingNextPage}
                onClick={handlePrevPage}
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </Button>
              <span className="min-w-[46px] text-center text-[11.5px] text-ink-faint">
                {isFetchingNextPage ? (
                  <Loader2 className="mx-auto h-3.5 w-3.5 animate-spin" />
                ) : (
                  t('favorites.pageIndicator', { page: pageIndex + 1 })
                )}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 w-7 px-0"
                aria-label={t('favorites.pageNext')}
                disabled={!canGoNext || isFetchingNextPage}
                onClick={handleNextPage}
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
              <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
                {t('favorites.cancel')}
              </Button>
              <Button
                type="button"
                disabled={selected.size === 0}
                onClick={handleApply}
              >
                {selected.size === 0
                  ? t('favorites.confirmDisabled')
                  : t('favorites.confirm', { count: selected.size })}
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

function formatPostDate(timestamp: number, language: string): string {
  return new Date(timestamp * 1000).toLocaleDateString(
    language.startsWith('zh') ? 'zh-CN' : 'en-US',
    { year: 'numeric', month: '2-digit', day: '2-digit' },
  )
}

function getPostsError(
  error: unknown,
  t: (key: string) => string,
): { title: string; detail?: string } {
  if (isAxiosError(error)) {
    const status = error.response?.status
    const detail =
      typeof error.response?.data?.detail === 'string'
        ? error.response.data.detail
        : undefined
    if (status === 409) return { title: t('favorites.postsErrorBusy') }
    if (status === 503) return { title: t('favorites.postsErrorUnavailable'), detail }
    if (!error.response) return { title: t('favorites.postsErrorNetwork') }
    return { title: t('favorites.postsError'), detail }
  }
  return { title: t('favorites.postsError') }
}
