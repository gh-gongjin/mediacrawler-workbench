import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Archive, ChevronRight, Download, FileText, Loader2, RotateCw, Trash2, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { MarkdownContent } from '@/components/ui/markdown-content'
import { contentApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatNumber, formatRecordDate } from '@/lib/format'
import type { ContentSavedDetail } from '@/types/download'
import { LibrarySearch, matchesQuery } from './LibrarySearch'

// /content/recent 的 limit 上限是 30，超出部分只提示总数
const SHOW_LIMIT = 30

/**
 * 「采集结果-网页 → 内容」子页签：已保存文章列表。
 * 数据来自 web_content.jsonl（只有点过「保存到素材库」的文章才会出现），
 * 点行打开正文阅读弹窗。与媒体下载记录通过子页签切换，互不挤压。
 */
export function SavedArticles() {
  const { t, i18n } = useTranslation('download')
  const locale = i18n.language
  const queryClient = useQueryClient()
  const [detail, setDetail] = useState<ContentSavedDetail | null>(null)
  const [openError, setOpenError] = useState<string | null>(null)

  const removeMutation = useMutation({
    mutationFn: async (articleId: string) => {
      await contentApi.remove(articleId)
      return articleId
    },
    onSuccess: (articleId) => {
      if (detail?.article_id === articleId) setDetail(null)
      void queryClient.invalidateQueries({ queryKey: ['contentSavedList'] })
      void queryClient.invalidateQueries({ queryKey: ['contentRecent'] })
      void queryClient.invalidateQueries({ queryKey: ['contentSavedTotal'] })
      toast.success('已删除文章')
    },
    onError: (error) =>
      toast.error('删除失败', { description: getApiErrorMessage(error) }),
  })

  const list = useQuery({
    queryKey: ['contentSavedList'],
    queryFn: async () => (await contentApi.recent(SHOW_LIMIT)).data,
    staleTime: 30_000,
  })

  const openDetail = async (articleId: string) => {
    setOpenError(null)
    try {
      const { data } = await contentApi.saved(articleId)
      setDetail(data)
    } catch (error) {
      setOpenError(getApiErrorMessage(error))
    }
  }

  const total = list.data?.total ?? 0
  const allItems = list.data?.items ?? []
  const [query, setQuery] = useState('')
  const items = allItems.filter((item) =>
    matchesQuery(query, item.title, item.author, item.host),
  )

  return (
    <>
      <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden" data-saved-articles>
        <div className="flex flex-none items-center justify-between gap-3 border-b border-line px-4 py-2.5">
          <h2 className="text-[13px] font-semibold tracking-tight text-ink">
            {t('articles.title')}
          </h2>
          <div className="ml-auto flex flex-none items-center gap-2">
            {query.trim() && (
              <span className="num text-[11px] text-ink-faint">
                {t('search.resultCount', { count: items.length })}
              </span>
            )}
            {total > 0 && (
              <span className="num text-[11px] text-ink-faint">
                {t('articles.total', { count: total })}
              </span>
            )}
            <LibrarySearch
              value={query}
              onChange={setQuery}
              placeholder={t('search.placeholderArticle')}
            />
          </div>
        </div>

        {list.isLoading && (
          <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
          </div>
        )}

        {list.isError && (
          <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 px-4 py-6 text-center">
            <p className="text-[12px] text-ink-muted">{t('articles.loadFailed')}</p>
            <p className="break-all text-[11px] text-ink-faint">
              {getApiErrorMessage(list.error)}
            </p>
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-[11.5px]"
              disabled={list.isFetching}
              onClick={() => void list.refetch()}
            >
              <RotateCw className={list.isFetching ? 'h-3 w-3 animate-spin' : 'h-3 w-3'} />
              {t('content.retry')}
            </Button>
          </div>
        )}

        {openError && (
          <p className="flex-none border-b border-line bg-bad-soft px-4 py-2 text-[11.5px] text-bad">
            {openError}
          </p>
        )}

        {!list.isLoading && !list.isError && items.length > 0 && (
          <ul className="min-h-0 flex-1 divide-y divide-line overflow-y-auto">
            {items.map((item) => (
              <li key={item.article_id}>
                <button
                  type="button"
                  data-article-id={item.article_id}
                  onClick={() => void openDetail(item.article_id)}
                  className="group flex w-full items-center gap-3 px-4 py-3 text-left transition-colors hover:bg-app-surface-2"
                >
                  {item.cover ? (
                    <img
                      src={item.cover}
                      alt=""
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className="h-11 w-16 flex-none rounded-md border border-line bg-app-surface-3 object-cover"
                    />
                  ) : (
                    <span className="flex h-11 w-16 flex-none items-center justify-center rounded-md border border-line bg-app-surface-3 text-ink-faint">
                      <FileText className="h-4 w-4" />
                    </span>
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12.5px] font-medium text-ink">
                      {item.title}
                    </span>
                    <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-ink-muted">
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
                    </span>
                  </span>
                  <ChevronRight className="h-4 w-4 flex-none text-ink-faint transition-transform group-hover:translate-x-0.5" />
                </button>
              </li>
            ))}
          </ul>
        )}

        {!list.isLoading && !list.isError && items.length > 0 && total > items.length && (
          <p className="flex-none border-t border-line px-4 py-2 text-[11px] text-ink-faint">
            {t('articles.moreHint', { shown: items.length, count: total })}
          </p>
        )}

        {!list.isLoading && !list.isError && items.length === 0 && (
          <div className="flex min-h-0 flex-1 items-center justify-center">
            <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
              <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                <FileText className="h-4 w-4" />
              </span>
              <p className="mt-2.5 text-[12.5px] font-medium text-ink">
                {query.trim() ? t('search.empty') : t('articles.emptyTitle')}
              </p>
              <p className="mt-1 max-w-sm text-[11.5px] leading-5 text-ink-muted">
                {query.trim() ? t('search.emptyHint') : t('articles.emptyHint')}
              </p>
              {query.trim() && (
                <button
                  type="button"
                  onClick={() => setQuery('')}
                  className="mt-1 text-[11.5px] font-medium text-ink-muted underline underline-offset-2 hover:text-ink"
                >
                  {t('search.clear')}
                </button>
              )}
            </div>
          </div>
        )}
      </section>

      <Dialog
        open={detail !== null}
        onOpenChange={(open) => {
          if (!open) setDetail(null)
        }}
      >
        <DialogContent className="flex max-h-[85vh] max-w-3xl flex-col overflow-hidden p-0">
          {detail && (
            <>
              <DialogHeader className="flex-none border-b border-line px-5 py-3">
                <DialogTitle className="truncate text-[13.5px]">{detail.title}</DialogTitle>
                <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-ink-muted">
                  {detail.host && (
                    <>
                      <span className="max-w-[200px] truncate">{detail.host}</span>
                      <span className="text-ink-faint">·</span>
                    </>
                  )}
                  <span className="num">
                    {t('content.savedAt', {
                      date: formatRecordDate(detail.saved_at, locale),
                    })}
                  </span>
                  <span className="text-ink-faint">·</span>
                  <span className="num">
                    {t('content.words', { words: formatNumber(detail.word_count, locale) })}
                  </span>
                </p>
              </DialogHeader>
              <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
                <MarkdownContent markdown={detail.markdown} />
              </div>
              <div className="flex flex-none flex-wrap items-center justify-between gap-2 border-t border-line px-5 py-2.5">
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-8 text-[12px]"
                    asChild
                  >
                    <a href={contentApi.exportUrl(detail.article_id, 'md')} download>
                      <Download className="h-3.5 w-3.5" />
                      导出 MD
                    </a>
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-8 text-[12px]"
                    asChild
                  >
                    <a href={contentApi.exportUrl(detail.article_id, 'zip')} download>
                      <Archive className="h-3.5 w-3.5" />
                      导出 ZIP（含图片）
                    </a>
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-8 text-[12px] text-bad hover:bg-bad-soft hover:text-bad"
                    disabled={removeMutation.isPending}
                    onClick={() => removeMutation.mutate(detail.article_id)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    删除
                  </Button>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 text-[12px]"
                  onClick={() => setDetail(null)}
                >
                  <X className="h-3.5 w-3.5" />
                  {t('articles.close')}
                </Button>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}
