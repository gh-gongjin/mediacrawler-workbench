import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  BookOpen,
  FileText,
  Images,
  LibraryBig,
  Loader2,
  Search,
  UserRound,
} from 'lucide-react'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { systemOpsApi, type GlobalSearchHit } from '@/lib/api'
import { useDebouncedValue } from '@/hooks/useCrawler'
import type { AppTab } from '@/lib/nav'

const KIND_ICON: Record<string, typeof Images> = {
  material: Images,
  article: FileText,
  creator: UserRound,
  knowledge: LibraryBig,
  ebook: BookOpen,
}

const KIND_LABEL: Record<string, string> = {
  material: '素材',
  article: '网页',
  creator: '创作者',
  knowledge: '知识库',
  ebook: '电子书',
}

export function CommandPalette({
  open,
  onOpenChange,
  onNavigate,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onNavigate: (tab: AppTab, hit: GlobalSearchHit) => void
}) {
  const [query, setQuery] = useState('')
  const debounced = useDebouncedValue(query, 200)

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        onOpenChange(!open)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onOpenChange])

  const searchQuery = useQuery({
    queryKey: ['globalSearch', debounced],
    queryFn: async () => (await systemOpsApi.globalSearch(debounced, 30)).data,
    enabled: open && debounced.trim().length > 0,
    staleTime: 10_000,
  })

  const items = searchQuery.data?.items ?? []

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl overflow-hidden p-0">
        <DialogHeader className="sr-only">
          <DialogTitle>全局搜索</DialogTitle>
        </DialogHeader>
        <div className="flex items-center gap-2.5 border-b border-line py-3 pl-4 pr-11">
          <Search className="h-4 w-4 flex-none text-ink-muted" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索素材标题、字幕台词、网页文章、创作者、知识库或电子书…"
            className="h-7 min-w-0 flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-faint"
          />
        </div>

        <div className="max-h-[380px] overflow-y-auto p-2">
          {!debounced.trim() ? (
            <p className="px-3 py-8 text-center text-[12px] text-ink-muted">
              输入关键词即可跨「素材库 / 网页 / 创作者 / 知识库 / 电子书」统一检索（快捷键 Ctrl+K / Cmd+K）
            </p>
          ) : searchQuery.isFetching ? (
            <div className="flex items-center justify-center gap-2 py-8 text-[12px] text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在检索全库…
            </div>
          ) : items.length === 0 ? (
            <p className="px-3 py-8 text-center text-[12px] text-ink-muted">
              未找到匹配「{debounced}」的内容
            </p>
          ) : (
            <ul className="space-y-0.5">
              {items.map((hit) => {
                const Icon = KIND_ICON[hit.kind] ?? Images
                return (
                  <li key={`${hit.kind}:${hit.id}`}>
                    <button
                      type="button"
                      onClick={() => {
                        onNavigate(hit.tab as AppTab, hit)
                        onOpenChange(false)
                      }}
                      className="flex w-full items-center gap-3 rounded-md px-3 py-2 text-left transition-colors hover:bg-app-surface-2"
                    >
                      <Icon className="h-4 w-4 flex-none text-ink-muted" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[12.5px] font-medium text-ink">
                          {hit.title}
                        </p>
                        {hit.subtitle && (
                          <p className="truncate text-[11px] text-ink-faint">{hit.subtitle}</p>
                        )}
                      </div>
                      <span className="flex-none rounded bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                        {KIND_LABEL[hit.kind] ?? hit.kind}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
