import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { MarkdownContent } from '@/components/ui/markdown-content'
import { libraryApi } from '@/lib/api'

/**
 * 文章类素材的正文：按 ref 从 note-detail 拉原始记录，
 * 网页文章是 Markdown，RSS 条目是纯文本，都走同一套渲染。
 */
export function ArticleBody({ platform, noteId }: { platform: string; noteId: string }) {
  const { t } = useTranslation('library')
  const query = useQuery({
    queryKey: ['noteDetail', platform, noteId],
    queryFn: async () => {
      const { data } = await libraryApi.noteDetail(platform, noteId)
      return data
    },
    staleTime: 60000,
  })

  if (query.isLoading) {
    return (
      <p className="flex items-center gap-2 py-3 text-[12px] text-ink-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        {t('detail.bodyLoading')}
      </p>
    )
  }
  if (query.isError || !query.data?.content_markdown) {
    return <p className="py-2 text-[12px] text-ink-muted">{t('detail.bodyEmpty')}</p>
  }
  if (query.data.notice) {
    return (
      <div>
        <p className="mb-2 rounded-md border border-line bg-app-surface-2 px-3 py-1.5 text-[11.5px] text-ink-muted">
          {query.data.notice}
        </p>
        <MarkdownContent markdown={query.data.content_markdown} />
      </div>
    )
  }
  return <MarkdownContent markdown={query.data.content_markdown} />
}
