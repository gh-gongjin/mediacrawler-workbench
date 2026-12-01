import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import { Check, ExternalLink, Loader2, RotateCw, UserPlus } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { contentFavoriteApi, creatorApi } from '@/lib/api'
import { formatNumber } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { ContentFavorite } from '@/types/crawler'

function errorDetail(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (typeof detail === 'string') return detail
  }
  return ''
}

function profileUrl(source: string, creatorId: string): string {
  if (/^https?:\/\//i.test(source)) return source
  return `https://www.douyin.com/user/${creatorId}`
}

interface ContentCreatorDialogProps {
  favorite: ContentFavorite | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function ContentCreatorDialog({ favorite, open, onOpenChange }: ContentCreatorDialogProps) {
  const { t, i18n } = useTranslation('favorites')
  const queryClient = useQueryClient()
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    if (!open) return
    setSaving(false)
    setSaved(false)
  }, [open, favorite?.platform, favorite?.note_id])

  const resolveQuery = useQuery({
    queryKey: [
      'contentCreatorResolve',
      favorite?.platform ?? '',
      favorite?.note_id ?? '',
    ],
    queryFn: async () => {
      const { data } = await contentFavoriteApi.resolveCreator(
        favorite!.platform,
        favorite!.note_id,
      )
      return data
    },
    enabled: open && favorite !== null,
    retry: false,
    staleTime: 60000,
  })

  const creator = resolveQuery.data
  const favorited = saved || Boolean(creator?.favorited)
  const displayName = creator?.nickname || creator?.creator_id || ''
  const handle = creator?.unique_id || creator?.short_id || creator?.creator_id || ''
  const resolveError = resolveQuery.isError
    ? errorDetail(resolveQuery.error) || t('creatorFind.failedHint')
    : ''

  const handleSave = async () => {
    if (!creator || saving || favorited) return
    setSaving(true)
    try {
      await creatorApi.saveFavorite({
        platform: creator.platform,
        creator_id: creator.creator_id,
        nickname: creator.nickname,
        unique_id: creator.unique_id,
        avatar: creator.avatar,
        source: creator.source || profileUrl('', creator.creator_id),
        creator_hash: creator.creator_hash,
      })
      setSaved(true)
      await queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] })
      await queryClient.invalidateQueries({ queryKey: ['contentFavorites'] })
      toast.success(t('add.creatorSaved', { name: displayName }))
      onOpenChange(false)
    } catch (err) {
      toast.error(errorDetail(err) || t('add.creatorSaveFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[420px]">
        <DialogHeader>
          <DialogTitle>{t('creatorFind.title')}</DialogTitle>
          <DialogDescription>{t('creatorFind.description')}</DialogDescription>
        </DialogHeader>

        {resolveQuery.isLoading ? (
          <div className="flex h-[140px] items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('creatorFind.loading')}
          </div>
        ) : resolveError ? (
          <div className="rounded-lg border border-line bg-app-surface-2 px-4 py-5 text-center">
            <p className="text-[12.5px] font-medium text-ink">{t('creatorFind.failed')}</p>
            <p className="mt-1 break-words text-[11px] leading-[1.6] text-ink-muted">
              {resolveError}
            </p>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="mt-3"
              disabled={resolveQuery.isFetching}
              onClick={() => void resolveQuery.refetch()}
            >
              <RotateCw className={cn(resolveQuery.isFetching && 'animate-spin')} />
              {t('creatorFind.retry')}
            </Button>
          </div>
        ) : creator ? (
          <div className="space-y-3">
            <div className="flex items-center gap-3 rounded-lg border border-line bg-app-surface-2 px-3 py-3">
              {creator.avatar ? (
                <img
                  src={creator.avatar}
                  alt=""
                  referrerPolicy="no-referrer"
                  className="h-11 w-11 flex-shrink-0 rounded-full border border-line object-cover"
                />
              ) : (
                <span className="flex h-11 w-11 flex-shrink-0 items-center justify-center rounded-full border border-line bg-app-surface-3 text-[15px] font-medium text-ink-muted">
                  {(displayName || '?').slice(0, 1)}
                </span>
              )}
              <div className="min-w-0 flex-1">
                <div className="truncate text-[13px] font-medium text-ink">
                  {displayName || '—'}
                </div>
                <div className="mt-0.5 truncate text-[10.5px] text-ink-faint">{handle}</div>
                {creator.follower_count > 0 && (
                  <div className="mt-0.5 text-[10.5px] text-ink-muted">
                    {t('creatorFind.followers', {
                      value: formatNumber(creator.follower_count, i18n.language),
                    })}
                  </div>
                )}
              </div>
              <a
                href={profileUrl(creator.source, creator.creator_id)}
                target="_blank"
                rel="noreferrer noopener"
                className="inline-flex flex-shrink-0 items-center gap-1 text-[11px] text-ink-muted transition-colors hover:text-ink"
              >
                <ExternalLink className="h-3 w-3" />
                {t('creatorFind.openProfile')}
              </a>
            </div>
            {favorited && (
              <p className="text-[11px] text-ink-muted">{t('creatorFind.favoritedHint')}</p>
            )}
          </div>
        ) : null}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('creatorFind.close')}
          </Button>
          {favorited ? (
            <Button disabled>
              <Check />
              {t('creatorFind.favorited')}
            </Button>
          ) : (
            <Button onClick={() => void handleSave()} disabled={!creator || saving}>
              {saving ? <Loader2 className="animate-spin" /> : <UserPlus />}
              {saving ? t('creatorFind.saving') : t('creatorFind.save')}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
