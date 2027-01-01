import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  BookOpen,
  FileDown,
  FileText,
  Images,
  LibraryBig,
  Loader2,
  Search,
  Sparkles,
  UserRound,
} from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { systemOpsApi, type GlobalSearchHit } from '@/lib/api'
import {
  mcpApi,
  semanticApi,
  triggerBlobDownload,
  type McpCommandResult,
} from '@/lib/semanticMcpApi'
import { useDebouncedValue } from '@/hooks/useCrawler'
import type { AppTab } from '@/lib/nav'
import { cn } from '@/lib/utils'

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

const QUICK_COMMANDS = [
  '统计素材库分布',
  '查看最近采集任务',
  '查看知识库订阅博主',
]

export function CommandPalette({
  open,
  onOpenChange,
  onNavigate,
  initialMode = 'search',
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onNavigate: (tab: AppTab, hit: GlobalSearchHit) => void
  initialMode?: 'search' | 'ai'
}) {
  const [mode, setMode] = useState<'search' | 'ai'>(initialMode)
  const [query, setQuery] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiResult, setAiResult] = useState<McpCommandResult | null>(null)
  const debounced = useDebouncedValue(query, 200)

  useEffect(() => {
    if (open) {
      setMode(initialMode)
    }
  }, [open, initialMode])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        onOpenChange(!open)
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'j') {
        event.preventDefault()
        setMode('ai')
        onOpenChange(true)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onOpenChange])

  const searchQuery = useQuery({
    queryKey: ['globalSearch', debounced],
    queryFn: async () => (await systemOpsApi.globalSearch(debounced, 30)).data,
    enabled: open && mode === 'search' && debounced.trim().length > 0,
    staleTime: 10_000,
  })

  const items = searchQuery.data?.items ?? []

  const handleRunAi = async (promptOverride?: string) => {
    const text = (promptOverride ?? query).trim()
    if (!text) return
    if (promptOverride) setQuery(promptOverride)
    setAiLoading(true)
    try {
      const res = await mcpApi.runCommand(text)
      setAiResult(res)
    } catch {
      toast.error('AI 指挥官执行失败，请确认后端服务运行中')
    } finally {
      setAiLoading(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="!flex max-h-[82vh] w-[calc(100vw-2rem)] max-w-2xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="sr-only">
          <DialogTitle>全局搜索与 AI 指挥官</DialogTitle>
        </DialogHeader>

        <div className="flex shrink-0 items-center gap-2 border-b border-line py-2.5 pl-4 pr-11">
          {mode === 'ai' ? (
            <Sparkles className="h-4 w-4 flex-none text-ink" />
          ) : (
            <Search className="h-4 w-4 flex-none text-ink-muted" />
          )}
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && mode === 'ai') {
                e.preventDefault()
                void handleRunAi()
              }
            }}
            placeholder={
              mode === 'ai'
                ? '输入自然语言指令，回车调用本地 MCP 工具（支持统计/检索/链接解析）…'
                : '搜索素材标题、字幕台词、网页文章、创作者、知识库或电子书…'
            }
            className="h-7 min-w-0 flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-faint"
          />
          <div className="flex shrink-0 items-center rounded-md border border-line bg-app-surface-2 p-0.5">
            <button
              type="button"
              onClick={() => setMode('search')}
              className={cn(
                'rounded px-2 py-0.5 text-[11px] font-medium transition-colors',
                mode === 'search' ? 'bg-ink text-app-surface' : 'text-ink-muted hover:text-ink',
              )}
            >
              全库检索
            </button>
            <button
              type="button"
              onClick={() => setMode('ai')}
              className={cn(
                'flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors',
                mode === 'ai' ? 'bg-ink text-app-surface' : 'text-ink-muted hover:text-ink',
              )}
            >
              <Sparkles className="h-3 w-3" />
              AI 指挥官
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {mode === 'search' ? (
            !debounced.trim() ? (
              <p className="px-3 py-8 text-center text-[12px] text-ink-muted">
                输入关键词即可跨「素材库 / 网页 / 创作者 / 知识库 / 电子书」统一检索，或切换至「AI 指挥官」（Ctrl+K / Cmd+K）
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
              <div className="space-y-1">
                {items.map((hit) => {
                  const Icon = KIND_ICON[hit.kind] ?? FileText
                  return (
                    <button
                      key={`${hit.kind}:${hit.id}`}
                      type="button"
                      onClick={() => {
                        onNavigate(hit.tab as AppTab, hit)
                        onOpenChange(false)
                      }}
                      className="flex w-full items-start gap-2.5 rounded-lg px-3 py-2 text-left transition-colors hover:bg-app-surface-2"
                    >
                      <Icon className="mt-0.5 h-4 w-4 flex-none text-ink-muted" />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-[13px] font-medium text-ink">
                            {hit.title}
                          </span>
                          <span className="flex-none rounded bg-app-surface-3 px-1.5 py-0.5 text-[10px] text-ink-muted">
                            {KIND_LABEL[hit.kind] ?? hit.kind}
                          </span>
                        </div>
                        {hit.subtitle && (
                          <p className="mt-0.5 line-clamp-1 text-[11.5px] text-ink-muted">
                            {hit.subtitle}
                          </p>
                        )}
                      </div>
                    </button>
                  )
                })}
              </div>
            )
          ) : (
            <div className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {QUICK_COMMANDS.map((cmd) => (
                  <button
                    key={cmd}
                    type="button"
                    disabled={aiLoading}
                    onClick={() => void handleRunAi(cmd)}
                    className="rounded-full border border-line bg-app-surface-2 px-2.5 py-1 text-[11.5px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                  >
                    {cmd}
                  </button>
                ))}
              </div>

              {aiLoading ? (
                <div className="flex items-center justify-center gap-2 py-8 text-[12.5px] text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  AI 指挥官正在调用本地 MCP 工具…
                </div>
              ) : aiResult ? (
                <div className="flex flex-col gap-3">
                  <div className="rounded-lg border border-line bg-app-surface-2 p-3">
                    <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                      <Badge className="border-0 bg-good-soft text-[10.5px] font-normal text-good">
                        {aiResult.mode === 'llm' ? 'LLM 规划' : '本地极速路由'}
                      </Badge>
                      {aiResult.tool_calls.map((tc, idx) => (
                        <Badge
                          key={`${tc.tool}-${idx}`}
                          className="border-0 bg-app-surface-3 font-mono text-[10.5px] font-normal text-ink-muted"
                        >
                          {tc.tool}
                        </Badge>
                      ))}
                    </div>
                    <p className="text-[13px] leading-6 text-ink">
                      {aiResult.answer.replace(/\*\*/g, '')}
                    </p>
                  </div>

                  {aiResult.hits.length > 0 && (
                    <div className="flex flex-col gap-2">
                      {aiResult.hits.map((hit) => (
                        <div
                          key={hit.doc_id}
                          className="flex items-start justify-between gap-2 rounded-lg border border-line bg-app-surface px-3 py-2"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-[12.5px] font-medium text-ink">
                              {hit.title || hit.doc_id}
                            </div>
                            {hit.snippet && (
                              <p className="mt-0.5 line-clamp-1 text-[11.5px] text-ink-muted">
                                {hit.snippet}
                              </p>
                            )}
                          </div>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 shrink-0 gap-1 px-2 text-[11px]"
                            onClick={async () => {
                              try {
                                const { blob, filename } = await semanticApi.exportMarkdown({
                                  items: [hit as unknown as Record<string, unknown>],
                                  include_frontmatter: true,
                                })
                                triggerBlobDownload(blob, filename)
                                toast.success(`已导出 ${filename}`)
                              } catch {
                                toast.error('导出 MD 失败')
                              }
                            }}
                          >
                            <FileDown className="h-3 w-3" />
                            导出 MD
                          </Button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <p className="py-6 text-center text-[12px] text-ink-muted">
                  输入指令或点击上方快捷命令，AI 指挥官将直接调用本地 MCP 工具完成检索、解析与统计。
                </p>
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
