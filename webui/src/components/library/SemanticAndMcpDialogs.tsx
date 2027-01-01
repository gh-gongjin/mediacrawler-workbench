import { useEffect, useState } from 'react'
import {
  Check,
  Copy,
  Database,
  ExternalLink,
  FileDown,
  Loader2,
  Plug,
  RefreshCw,
  Search,
  Sparkles,
  Wrench,
} from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import {
  mcpApi,
  semanticApi,
  triggerBlobDownload,
  type McpStatus,
  type SemanticSearchHit,
  type SemanticStatus,
} from '@/lib/semanticMcpApi'
import { cn } from '@/lib/utils'

const SOURCE_OPTIONS = [
  { value: 'all', label: '全部来源' },
  { value: 'social', label: '自媒体' },
  { value: 'video', label: '视频站' },
  { value: 'web', label: '网页' },
  { value: 'knowledge', label: '知识库' },
]

const PLATFORM_OPTIONS = [
  { value: 'all', label: '全部平台' },
  { value: 'dy', label: '抖音' },
  { value: 'xhs', label: '小红书' },
  { value: 'bili', label: 'B 站' },
  { value: 'zhihu', label: '知乎' },
  { value: 'yt', label: 'YouTube' },
  { value: 'web', label: '网页' },
]

export function SemanticSearchDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const [status, setStatus] = useState<SemanticStatus | null>(null)
  const [query, setQuery] = useState('')
  const [source, setSource] = useState('all')
  const [platform, setPlatform] = useState('all')
  const [searching, setSearching] = useState(false)
  const [reindexing, setReindexing] = useState(false)
  const [includeOcr, setIncludeOcr] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [searched, setSearched] = useState(false)
  const [results, setResults] = useState<SemanticSearchHit[]>([])

  const loadStatus = async () => {
    try {
      const data = await semanticApi.getStatus()
      setStatus(data)
    } catch {
      toast.error('获取语义索引状态失败')
    }
  }

  useEffect(() => {
    if (open) {
      void loadStatus()
    }
  }, [open])

  const handleReindex = async () => {
    setReindexing(true)
    try {
      const res = await semanticApi.reindex(true, includeOcr)
      toast.success(
        `索引已重建，共 ${res.indexed_count} 条内容（更新 ${res.updated_count} 条${includeOcr ? '，含图文 OCR' : ''}）`,
      )
      await loadStatus()
    } catch {
      toast.error('重建语义索引失败')
    } finally {
      setReindexing(false)
    }
  }

  const handleSearch = async () => {
    const q = query.trim()
    if (!q) {
      toast.error('请输入检索词或自然语言问题')
      return
    }
    setSearching(true)
    setSearched(true)
    try {
      const data = await semanticApi.search({ q, source, platform, limit: 30 })
      setResults(data.results)
      await loadStatus()
    } catch {
      toast.error('语义检索失败，请确认后端服务运行中')
    } finally {
      setSearching(false)
    }
  }

  const handleExportSingle = async (hit: SemanticSearchHit) => {
    try {
      const { blob, filename } = await semanticApi.exportMarkdown({
        items: [hit as unknown as Record<string, unknown>],
        include_frontmatter: true,
      })
      triggerBlobDownload(blob, filename)
      toast.success(`已导出 ${filename}`)
    } catch {
      toast.error('导出 Markdown 失败')
    }
  }

  const handleExportAllZip = async () => {
    if (results.length === 0) return
    setExporting(true)
    try {
      const { blob, filename } = await semanticApi.exportMarkdown({
        items: results as unknown as Array<Record<string, unknown>>,
        as_zip: true,
        include_frontmatter: true,
      })
      triggerBlobDownload(blob, filename)
      toast.success(`已导出 ${results.length} 条素材至 Obsidian ZIP`)
    } catch {
      toast.error('批量导出 Obsidian ZIP 失败')
    } finally {
      setExporting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="!flex max-h-[85vh] w-[calc(100vw-2rem)] max-w-3xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="shrink-0 border-b border-line px-6 py-4 pr-12">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <DialogTitle className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-ink" />
              本地语义搜索（sqlite-vec）
            </DialogTitle>
            <div className="flex flex-wrap items-center gap-2">
              {status && (
                <Badge
                  className={cn(
                    'border-0 font-normal',
                    status.sqlite_vec_available
                      ? 'bg-good-soft text-good'
                      : 'bg-warn-soft text-warn',
                  )}
                >
                  <Database className="mr-1 h-3 w-3" />
                  {status.sqlite_vec_available ? 'sqlite-vec 已启用' : '余弦回退模式'}
                </Badge>
              )}
              {status?.ocr_available && (
                <Badge className="border-0 bg-app-surface-3 font-normal text-ink-muted">
                  RapidOCR 就绪
                </Badge>
              )}
              {status?.ocr_available && (
                <label className="flex cursor-pointer items-center gap-1.5 text-[11.5px] text-ink-muted">
                  <Switch checked={includeOcr} onCheckedChange={setIncludeOcr} />
                  含图文 OCR
                </label>
              )}
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2.5 text-[11.5px]"
                disabled={reindexing}
                onClick={() => void handleReindex()}
              >
                {reindexing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                重建索引
              </Button>
            </div>
          </div>
          <DialogDescription>
            离线混合检索素材标题、正文、知识卡与逐字稿
            {status ? `（当前已索引 ${status.indexed_count} 条，${status.dim} 维向量）` : ''}
          </DialogDescription>
        </DialogHeader>

        <div className="flex shrink-0 flex-col gap-2 border-b border-line px-6 py-3 sm:flex-row">
          <div className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleSearch()
              }}
              placeholder="输入关键词或自然语言描述，例如：Python 异步爬虫实战…"
              className="pl-8"
            />
          </div>
          <Select value={source} onValueChange={setSource}>
            <SelectTrigger className="w-full sm:w-[116px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SOURCE_OPTIONS.map((opt) => (
                <SelectItem key={opt.value} value={opt.value}>
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={platform} onValueChange={setPlatform}>
            <SelectTrigger className="w-full sm:w-[116px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {PLATFORM_OPTIONS.map((opt) => (
                <SelectItem key={opt.value} value={opt.value}>
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            type="button"
            disabled={searching}
            className="bg-ink text-app-surface hover:bg-ink/90"
            onClick={() => void handleSearch()}
          >
            {searching ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
            搜索
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto bg-app-surface-2/40 px-6 py-4">
          {searching ? (
            <div className="flex items-center justify-center gap-2 py-12 text-[13px] text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在检索本地向量索引…
            </div>
          ) : results.length === 0 ? (
            <div className="py-12 text-center text-[13px] text-ink-muted">
              {searched ? '没有找到匹配的素材，试试换个关键词或点击「重建索引」。' : '输入你想找的内容描述，按回车开始语义检索。'}
            </div>
          ) : (
            <div className="flex flex-col gap-2.5">
              {results.map((hit) => (
                <div
                  key={hit.doc_id}
                  className="rounded-lg border border-line bg-app-surface p-3 transition-colors hover:bg-app-surface-2"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-[13.5px] font-medium text-ink">
                          {hit.title || hit.doc_id}
                        </span>
                        <Badge className="border-0 bg-good-soft text-[11px] font-normal text-good">
                          匹配 {(hit.score * 100).toFixed(0)}%
                        </Badge>
                        {hit.platform && (
                          <span className="rounded bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                            {hit.platform}
                          </span>
                        )}
                        {hit.source && (
                          <span className="rounded bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                            {hit.source}
                          </span>
                        )}
                      </div>
                      {hit.author && (
                        <div className="mt-0.5 text-[11.5px] text-ink-muted">作者：{hit.author}</div>
                      )}
                      {hit.snippet && (
                        <p className="mt-1.5 line-clamp-2 text-[12.5px] leading-5 text-ink-muted">
                          {hit.snippet}
                        </p>
                      )}
                      {hit.tags && hit.tags.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1">
                          {hit.tags.slice(0, 6).map((tag) => (
                            <span
                              key={tag}
                              className="rounded bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-muted"
                            >
                              #{tag}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {hit.url && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          className="h-7 px-2"
                          asChild
                        >
                          <a href={hit.url} target="_blank" rel="noreferrer" title="打开原链接">
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        </Button>
                      )}
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 gap-1 px-2.5 text-[11.5px]"
                        onClick={() => void handleExportSingle(hit)}
                      >
                        <FileDown className="h-3.5 w-3.5" />
                        导出 MD
                      </Button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <DialogFooter className="shrink-0 items-center border-t border-line px-6 py-3.5 sm:justify-between">
          <span className="text-[12px] text-ink-muted">
            {results.length > 0 ? `共找到 ${results.length} 条相关内容` : '支持 Obsidian Frontmatter 格式导出'}
          </span>
          <div className="flex items-center gap-2">
            {results.length > 0 && (
              <Button
                type="button"
                variant="outline"
                disabled={exporting}
                onClick={() => void handleExportAllZip()}
              >
                {exporting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <FileDown className="h-3.5 w-3.5" />
                )}
                批量导出 Obsidian ZIP
              </Button>
            )}
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              关闭
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function McpConfigDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const [status, setStatus] = useState<McpStatus | null>(null)
  const [loading, setLoading] = useState(false)
  const [savingPerm, setSavingPerm] = useState(false)
  const [copiedKey, setCopiedKey] = useState<'' | 'json' | 'http' | 'stdio'>('')

  useEffect(() => {
    if (!open) return
    setLoading(true)
    mcpApi
      .getStatus()
      .then((data) => setStatus(data))
      .catch(() => toast.error('获取 MCP 服务状态失败'))
      .finally(() => setLoading(false))
  }, [open])

  const handleToggleWrite = async (next: boolean) => {
    setSavingPerm(true)
    try {
      const updated = await mcpApi.updateSettings({ allow_write: next })
      setStatus((prev) => (prev ? { ...prev, allow_write: updated.allow_write } : prev))
      toast.success(updated.allow_write ? '已允许 MCP 执行写入动作' : '已切换为 MCP 只读模式')
    } catch {
      toast.error('更新 MCP 权限失败')
    } finally {
      setSavingPerm(false)
    }
  }

  const copyText = async (text: string, key: 'json' | 'http' | 'stdio') => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedKey(key)
      toast.success('已复制到剪贴板')
      window.setTimeout(() => setCopiedKey(''), 1800)
    } catch {
      toast.error('复制失败，请手动选择复制')
    }
  }

  const httpUrl = status
    ? `${window.location.origin}${status.http_endpoint}`
    : `${window.location.origin}/mcp`
  const stdioCmd = status ? status.stdio_command.join(' ') : ''
  const mcpJson = status ? JSON.stringify({ mcpServers: status.mcpServers }, null, 2) : ''

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="!flex max-h-[85vh] w-[calc(100vw-2rem)] max-w-2xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="shrink-0 border-b border-line px-6 py-4 pr-12">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <DialogTitle className="flex items-center gap-2">
              <Plug className="h-4 w-4 text-ink" />
              MCP 接入配置
            </DialogTitle>
            {status && (
              <Badge className="border-0 bg-good-soft font-normal text-good">
                协议 {status.protocol_version} · {status.engine}
              </Badge>
            )}
          </div>
          <DialogDescription>
            将拾流Pro 作为本地 MCP Server 接入 Claude Desktop、Cursor 或其他 AI Agent 客户端。
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
        {loading || !status ? (
          <div className="flex items-center justify-center gap-2 py-10 text-[13px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在读取 MCP 状态…
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            <div className="flex items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 p-3">
              <div>
                <div className="flex items-center gap-2 text-[12.5px] font-medium text-ink">
                  允许 MCP 写入动作
                  <Badge
                    className={cn(
                      'border-0 text-[10.5px] font-normal',
                      status.allow_write ? 'bg-warn-soft text-warn' : 'bg-good-soft text-good',
                    )}
                  >
                    {status.allow_write ? '已允许写入' : '仅只读'}
                  </Badge>
                </div>
                <p className="mt-0.5 text-[11.5px] text-ink-muted">
                  控制 AI Agent 是否可调用投递下载、重建语义索引等写操作工具。
                </p>
              </div>
              <Switch
                checked={Boolean(status.allow_write)}
                disabled={savingPerm}
                onCheckedChange={(checked) => void handleToggleWrite(checked)}
              />
            </div>

            <div className="rounded-lg border border-line bg-app-surface-2 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-ink">Streamable HTTP 端点</span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2.5 text-[11.5px]"
                  onClick={() => void copyText(httpUrl, 'http')}
                >
                  {copiedKey === 'http' ? <Check className="h-3.5 w-3.5 text-good" /> : <Copy className="h-3.5 w-3.5" />}
                  复制 URL
                </Button>
              </div>
              <code className="mt-1.5 block break-all rounded bg-app-surface px-2.5 py-1.5 font-mono text-[12px] text-ink">
                {httpUrl}
              </code>
            </div>

            <div className="rounded-lg border border-line bg-app-surface-2 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-ink">
                  mcpServers 配置（stdio 模式，粘贴到客户端配置）
                </span>
                <Button
                  type="button"
                  size="sm"
                  className="h-7 gap-1 bg-ink px-2.5 text-[11.5px] text-app-surface hover:bg-ink/90"
                  onClick={() => void copyText(mcpJson, 'json')}
                >
                  {copiedKey === 'json' ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  复制配置 JSON
                </Button>
              </div>
              <pre className="mt-1.5 min-w-0 overflow-x-auto rounded border border-line bg-app-surface p-2.5 font-mono text-[11.5px] leading-5 text-ink">
                {mcpJson}
              </pre>
              <div className="mt-2 flex min-w-0 items-center justify-between gap-2 text-[11.5px] text-ink-muted">
                <span className="min-w-0 flex-1 truncate font-mono">{stdioCmd}</span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-6 shrink-0 gap-1 px-2 text-[11px]"
                  onClick={() => void copyText(stdioCmd, 'stdio')}
                >
                  {copiedKey === 'stdio' ? <Check className="h-3 w-3 text-good" /> : <Copy className="h-3 w-3" />}
                  复制命令
                </Button>
              </div>
            </div>

            <div>
              <div className="mb-2 flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                <Wrench className="h-3.5 w-3.5 text-ink-muted" />
                已注册工具（{status.tools.length}）
              </div>
              <div className="flex flex-col gap-2 rounded-lg border border-line bg-app-surface-2/60 p-2.5">
                  {status.tools.map((tool) => {
                    const params = Object.keys(tool.inputSchema?.properties || {})
                    return (
                      <div key={tool.name} className="rounded-md border border-line bg-app-surface p-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <code className="font-mono text-[12px] font-semibold text-ink">
                            {tool.name}
                          </code>
                          {params.length > 0 && (
                            <span className="text-[11px] text-ink-muted">
                              ({params.join(', ')})
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-[12px] text-ink-muted">{tool.description}</p>
                      </div>
                    )
                  })}
              </div>
            </div>
          </div>
        )}
        </div>

        <DialogFooter className="shrink-0 border-t border-line px-6 py-3.5">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
