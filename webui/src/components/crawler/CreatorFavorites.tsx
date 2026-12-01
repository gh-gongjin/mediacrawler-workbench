import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import { ListVideo, Loader2, Star, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { crawlerApi, creatorApi } from '@/lib/api'
import { creatorIdOf } from '@/lib/creatorAliases'
import {
  canResolveCreator,
  creatorEntryValue,
  creatorProfileUrl,
  isCreatorResolved,
  splitCreatorEntries,
  toCreatorFavoriteId,
} from '@/lib/urlParser'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CreatorCandidate, CreatorFavorite } from '@/types/crawler'
import { CreatorPostsDialog } from './CreatorPostsDialog'

function pickExactCandidate(
  candidates: CreatorCandidate[],
  query: string,
): CreatorCandidate | null {
  const key = query.trim().toLowerCase()
  return (
    candidates.find((item) =>
      [item.nickname, item.unique_id, item.short_id].some(
        (value) => (value || '').trim().toLowerCase() === key,
      ),
    ) ?? null
  )
}

interface CreatorFavoritesProps {
  disabled: boolean
}

export function CreatorFavorites({ disabled }: CreatorFavoritesProps) {
  const { t } = useTranslation('config')
  const queryClient = useQueryClient()
  const platform = useCrawlerStore((state) => state.config.platform)
  const creatorIds = useCrawlerStore((state) => state.config.creator_ids)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)

  const [saving, setSaving] = useState(false)
  const [postsFavorite, setPostsFavorite] = useState<CreatorFavorite | null>(null)

  const { data: favorites = [] } = useQuery({
    queryKey: ['creatorFavorites', platform],
    queryFn: async () => {
      const { data } = await creatorApi.listFavorites(platform)
      return data.favorites
    },
    staleTime: 15000,
  })

  const entries = splitCreatorEntries(creatorIds)

  const handleSave = async () => {
    if (entries.length === 0) {
      toast.info(t('favorites.saveNone'))
      return
    }
    setSaving(true)
    try {
      const pending = Array.from(
        new Set(
          canResolveCreator(platform)
            ? entries.filter((entry) => !isCreatorResolved(platform, entry))
            : [],
        ),
      )
      const resolved = new Map<string, CreatorCandidate>()
      let resolveError: string | undefined
      if (pending.length > 0) {
        try {
          const { data } = await crawlerApi.resolveCreators(pending, platform)
          for (const result of data.results) {
            const exact = pickExactCandidate(result.candidates, result.query)
            if (exact && creatorIdOf(exact)) resolved.set(result.query, exact)
            else if (!resolveError) resolveError = result.error ?? undefined
          }
        } catch (error) {
          if (isAxiosError(error) && typeof error.response?.data?.detail === 'string') {
            resolveError = error.response.data.detail
          }
        }
      }

      let saved = 0
      let converted = 0
      const unresolved: string[] = []
      for (const entry of entries) {
        const candidate = resolved.get(entry)
        const creatorId = candidate
          ? creatorIdOf(candidate)
          : toCreatorFavoriteId(platform, entry)
        if (!creatorId) continue
        const isSecUid =
          platform === 'dy' && creatorId.startsWith('MS4wLjABAAAA')
        const source = candidate
          ? creatorProfileUrl(platform, creatorId)
          : isSecUid
            ? creatorProfileUrl(platform, creatorId)
            : entry
        await creatorApi.saveFavorite({
          platform,
          creator_id: creatorId,
          nickname: candidate?.nickname ?? '',
          unique_id: candidate?.unique_id ?? '',
          avatar: candidate?.avatar ?? '',
          source,
        })
        if (candidate) {
          converted += 1
          if (entry !== creatorId) {
            await creatorApi
              .deleteFavorite(platform, entry)
              .catch(() => undefined)
          }
        } else if (
          canResolveCreator(platform) &&
          !isCreatorResolved(platform, entry)
        ) {
          unresolved.push(entry)
        }
        saved += 1
      }
      if (saved > 0) {
        toast.success(
          converted > 0
            ? t('favorites.savedConverted', { count: saved, converted })
            : t('favorites.saved', { count: saved }),
        )
        if (unresolved.length > 0) {
          toast.warning(
            t('favorites.convertFailed', {
              count: unresolved.length,
              names: unresolved.join('、'),
            }),
            { description: resolveError },
          )
        }
        await queryClient.invalidateQueries({
          queryKey: ['creatorFavorites', platform],
        })
      }
    } catch {
      toast.error(t('favorites.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleInsert = (favorite: CreatorFavorite) => {
    const value = creatorEntryValue(platform, favorite)
    const existingIds = new Set(
      entries.map((entry) => toCreatorFavoriteId(platform, entry)),
    )
    if (existingIds.has(favorite.creator_id)) {
      toast.info(t('favorites.alreadyInserted'))
      return
    }
    updateConfig({ creator_ids: [...entries, value].join('\n') })
  }

  const handleRemove = async (favorite: CreatorFavorite) => {
    try {
      await creatorApi.deleteFavorite(platform, favorite.creator_id)
      await queryClient.invalidateQueries({
        queryKey: ['creatorFavorites', platform],
      })
    } catch {
      toast.error(t('favorites.removeFailed'))
    }
  }

  return (
    <div className="mt-2.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <p className="min-w-[180px] flex-1 text-[11px] leading-[1.5] text-ink-muted">
          {favorites.length > 0
            ? t('favorites.title', { count: favorites.length })
            : t('favorites.empty')}
        </p>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={disabled || saving}
          onClick={handleSave}
          className="flex-shrink-0"
        >
          {saving ? <Loader2 className="animate-spin" /> : <Star />}
          {saving ? t('favorites.saving') : t('favorites.save')}
        </Button>
      </div>

      {favorites.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {favorites.map((favorite) => (
            <span
              key={`${favorite.platform}:${favorite.creator_id}`}
              className="inline-flex items-center gap-0.5 rounded-md border border-line bg-app-surface py-0.5 pl-1.5 pr-0.5 text-[11px] text-ink-secondary"
            >
              <button
                type="button"
                disabled={disabled}
                onClick={() => handleInsert(favorite)}
                title={t('favorites.insert')}
                className="max-w-[140px] truncate text-left transition-colors hover:text-ink disabled:cursor-not-allowed"
              >
                {favorite.nickname || favorite.creator_id}
              </button>
              {favorite.platform === 'dy' && (
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => setPostsFavorite(favorite)}
                  className="inline-flex items-center gap-1 border-l border-line py-0.5 pl-1.5 pr-1 text-[11px] text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed"
                >
                  <ListVideo className="h-3 w-3" />
                  {t('favorites.loadPosts')}
                </button>
              )}
              <button
                type="button"
                disabled={disabled}
                onClick={() => handleRemove(favorite)}
                title={t('favorites.remove')}
                aria-label={t('favorites.remove')}
                className="rounded-sm p-0.5 text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}

      <CreatorPostsDialog
        favorite={postsFavorite}
        open={postsFavorite !== null}
        onOpenChange={(open) => {
          if (!open) setPostsFavorite(null)
        }}
      />
    </div>
  )
}
