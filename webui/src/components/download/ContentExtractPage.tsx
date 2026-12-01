import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { ChevronRight, FileText, Globe, Loader2, Save, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { MarkdownContent } from '@/components/ui/markdown-content'
import { contentApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatNumber, formatRecordDate } from '@/lib/format'
import { useDownloadParseStore } from '@/store/downloadStore'
import type {
  ContentExtractResult,
  ContentSavedDetail,
} from '@/types/download'

type Preview =
  | { kind: 'fresh'; data: ContentExtractResult }
  | { kind: 'saved'; data: ContentSavedDetail }

export function ContentExtractPage({ onGoLibrary }: { onGoLibrary: () => void }) {
  const { t, i18n } = useTranslation('download')
  const locale = i18n.language
  const queryClient = useQueryClient()
  const url = useDownloadParseStore((state) => state.webContentUrl)
  const setUrl = useDownloadParseStore((state) => state.setWebContentUrl)
  const [preview, setPreview] = useState<Preview | null>(null)

  const recent = useQuery({
    queryKey: ['contentRecent'],
    queryFn: async () => (await contentApi.recent(6)).data,
    staleTime: 30_000,
  })

  const extract = useMutation({
    mutationFn: async (target: string) => {
      const { data } = await contentApi.extract(target)
      return data
    },
    onSuccess: (data) => setPreview({ kind: 'fresh', data }),
    onError: (error) =>
      toast.error(t('content.extractFailed'), { description: getApiErrorMessage(error) }),
  })

  const save = useMutation({
    mutationFn: async (target: string) => {
      const { data } = await contentApi.save(target)
      return data
    },
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: ['contentRecent'] })
      void queryClient.invalidateQueries({ queryKey: ['contentSavedTotal'] })
      void queryClient.invalidateQueries({ queryKey: ['contentSavedList'] })
      toast.success(t('content.saved'), {
        description: t('content.savedDesc', {
          images: data.images_saved,
          videos: data.videos_saved,
        }),
        action: { label: t('content.goLibrary'), onClick: onGoLibrary },
      })
    },
    onError: (error) =>
      toast.error(t('content.saveFailed'), { description: getApiErrorMessage(error) }),
  })

  const openSaved = useMutation({
    mutationFn: async (articleId: string) => {
      const { data } = await contentApi.saved(articleId)
      return data
    },
    onSuccess: (data) => setPreview({ kind: 'saved', data }),
    onError: (error) =>
      toast.error(t('content.openFailed'), { description: getApiErrorMessage(error) }),
  })

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    const target = url.trim()
    if (!target || extract.isPending) return
    extract.mutate(target)
  }

  const items = recent.data?.items ?? []
  const showEmptyState = !extract.isPending && !preview

  const previewTitle = preview?.data.title ?? ''
  const previewAuthor = preview?.data.author ?? ''
  const previewMarkdown = preview?.data.markdown ?? ''
  const previewNotice = preview?.data.notice ?? ''
  const previewWords = preview?.data.word_count ?? 0
  const previewImages = preview
    ? preview.kind === 'fresh'
      ? preview.data.images.length
      : preview.data.image_count
    : 0
  const previewVideos = preview
    ? preview.kind === 'fresh'
      ? preview.data.videos.length
      : preview.data.video_count
    : 0
  const previewStamp =
    preview === null
      ? ''
      : preview.kind === 'fresh'
        ? t('content.elapsed', { seconds: preview.data.elapsed })
        : t('content.savedAt', {
            date: formatRecordDate(preview.data.saved_at, locale),
          })

  return (
    <div className="flex h-full min-h-0 flex-col gap-4">
      <section className="panel flex-none">
        <form
          className="flex items-center gap-2.5 px-4 py-3"
          onSubmit={handleSubmit}
        >
          <Globe className="h-4 w-4 flex-shrink-0 text-ink-faint" />
          <input
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder={t('content.urlPlaceholder')}
            aria-label={t('content.urlPlaceholder')}
            spellCheck={false}
            className="h-8 min-w-0 flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-faint"
          />
          <Button type="submit" size="sm" disabled={!url.trim() || extract.isPending}>
            {extract.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <FileText className="h-3.5 w-3.5" />
            )}
            {extract.isPending ? t('content.extracting') : t('content.extract')}
          </Button>
        </form>
        <p className="border-t border-line px-4 py-2 text-[11px] leading-4 text-ink-faint">
          {t('content.hint')}
        </p>
      </section>

      {extract.isPending && (
        <section className="panel flex flex-1 items-center justify-center gap-2 py-16 text-[12.5px] text-ink-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t('content.extracting')}
        </section>
      )}

      {showEmptyState && (
        <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex flex-none items-center justify-between gap-3 border-b border-line px-4 py-3">
            <div className="min-w-0">
              <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                {t('content.recentTitle')}
              </h2>
              <p className="mt-0.5 text-[11px] text-ink-muted">{t('content.recentHint')}</p>
            </div>
            {(recent.data?.total ?? 0) > 0 && (
              <span className="num flex-none text-[11px] text-ink-faint">
                {t('content.recentTotal', { count: recent.data?.total ?? 0 })}
              </span>
            )}
          </div>

          {recent.isError && (
            <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-2.5 text-[12px] text-ink-muted">
              {t('content.recentFailed')}
              <Button size="sm" variant="outline" onClick={() => void recent.refetch()}>
                {t('content.retry')}
              </Button>
            </div>
          )}

          {recent.isLoading && (
            <div className="flex min-h-0 flex-1 flex-col divide-y divide-line">
              {[0, 1, 2].map((index) => (
                <div key={index} className="flex items-center gap-3 px-4 py-3">
                  <div className="h-11 w-16 flex-none animate-pulse rounded-md bg-app-surface-3" />
                  <div className="flex-1 space-y-1.5">
                    <div className="h-3 w-2/3 animate-pulse rounded bg-app-surface-3" />
                    <div className="h-2.5 w-1/2 animate-pulse rounded bg-app-surface-3" />
                  </div>
                </div>
              ))}
            </div>
          )}

          {!recent.isLoading && !recent.isError && items.length > 0 && (
            <ul className="min-h-0 flex-1 divide-y divide-line overflow-y-auto">
              {items.map((item) => (
                <li key={item.article_id}>
                  <button
                    type="button"
                    onClick={() => openSaved.mutate(item.article_id)}
                    disabled={openSaved.isPending}
                    className="group flex w-full items-center gap-3 px-4 py-3 text-left transition-colors hover:bg-app-surface-2 disabled:opacity-60"
                  >
                    {item.cover ? (
                      <img
                        src={item.cover}
                        alt=""
                        loading="lazy"
                        className="h-11 w-16 flex-none rounded-md border border-line bg-app-surface-3 object-cover"
                      />
                    ) : (
                      <span className="flex h-11 w-16 flex-none items-center justify-center rounded-md border border-line bg-app-surface-3 text-ink-faint">
                        <FileText className="h-4 w-4" />
                      </span>
                    )}
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[12.5px] font-medium text-ink">
                        {item.title}
                      </p>
                      <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-ink-muted">
                        {item.host && (
                          <>
                            <span className="max-w-[140px] truncate">{item.host}</span>
                            <span className="text-ink-faint">·</span>
                          </>
                        )}
                        <span className="num">{formatRecordDate(item.saved_at, locale)}</span>
                        <span className="text-ink-faint">·</span>
                        <span className="num">
                          {t('content.words', {
                            words: formatNumber(item.word_count, locale),
                          })}
                        </span>
                        {item.image_count > 0 && (
                          <>
                            <span className="text-ink-faint">·</span>
                            <span>{t('content.images', { count: item.image_count })}</span>
                          </>
                        )}
                        {item.video_count > 0 && (
                          <>
                            <span className="text-ink-faint">·</span>
                            <span>{t('content.videos', { count: item.video_count })}</span>
                          </>
                        )}
                      </p>
                    </div>
                    <ChevronRight className="h-4 w-4 flex-none text-ink-faint transition-transform group-hover:translate-x-0.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}

          {!recent.isLoading && !recent.isError && items.length === 0 && (
            <div className="flex min-h-0 flex-1 items-center justify-center">
              <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                  <FileText className="h-4 w-4" />
                </span>
                <p className="mt-2.5 text-[12.5px] font-medium text-ink">
                  {t('content.emptyTitle')}
                </p>
                <p className="mt-1 max-w-sm text-[11.5px] leading-5 text-ink-muted">
                  {t('content.emptyHint')}
                </p>
              </div>
            </div>
          )}
        </section>
      )}

      {!extract.isPending && preview && (
        <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex flex-none flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-3">
            <div className="min-w-0 flex-1">
              <h2 className="truncate text-[13.5px] font-semibold tracking-tight text-ink">
                {previewTitle}
              </h2>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-ink-muted">
                {preview.kind === 'saved' && preview.data.host && (
                  <>
                    <span className="max-w-[200px] truncate">{preview.data.host}</span>
                    <span className="text-ink-faint">·</span>
                  </>
                )}
                {previewAuthor && (
                  <>
                    <span className="max-w-[200px] truncate">{previewAuthor}</span>
                    <span className="text-ink-faint">·</span>
                  </>
                )}
                <span className="num">
                  {t('content.words', { words: formatNumber(previewWords, locale) })}
                </span>
                <span className="text-ink-faint">·</span>
                <span>
                  {t('content.images', { count: previewImages })}
                  {previewVideos > 0
                    ? `，${t('content.videos', { count: previewVideos })}`
                    : ''}
                </span>
                <span className="text-ink-faint">·</span>
                <span className="num">{previewStamp}</span>
              </p>
            </div>
            <div className="flex flex-none items-center gap-2">
              {preview.kind === 'fresh' ? (
                <Button
                  size="sm"
                  disabled={save.isPending}
                  onClick={() => save.mutate(preview.data.url)}
                >
                  {save.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Save className="h-3.5 w-3.5" />
                  )}
                  {save.isPending ? t('content.saving') : t('content.save')}
                </Button>
              ) : (
                <Button size="sm" variant="outline" onClick={onGoLibrary}>
                  {t('content.goLibrary')}
                </Button>
              )}
              <Button
                size="sm"
                variant="ghost"
                className="px-2"
                aria-label={t('content.closePreview')}
                onClick={() => setPreview(null)}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
          </div>

          {previewNotice && (
            <p className="flex-none border-b border-line bg-app-surface-2 px-4 py-2 text-[11.5px] text-ink-muted">
              {previewNotice}
            </p>
          )}

          <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
            <MarkdownContent markdown={previewMarkdown} />
          </div>
        </section>
      )}
    </div>
  )
}
