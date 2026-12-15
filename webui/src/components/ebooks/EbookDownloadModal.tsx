import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookDown,
  CheckCircle2,
  FolderSearch,
  Globe,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
  AlertCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { ebooksApi } from '@/lib/api'
import type { EbookDownloadTask, OpdsEntry } from '@/types/ebook'
import { cn } from '@/lib/utils'

interface EbookDownloadModalProps {
  open: boolean
  initialTab?: 'search' | 'url' | 'opds' | 'scan'
  initialQuery?: string
  onClose: () => void
  onBookReady?: (bookId: string) => void
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let idx = 0
  let val = bytes
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx += 1
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`
}

export function EbookDownloadModal({
  open,
  initialTab = 'search',
  initialQuery = '',
  onClose,
  onBookReady,
}: EbookDownloadModalProps) {
  const qc = useQueryClient()
  const [activeTab, setActiveTab] = useState<'search' | 'url' | 'opds' | 'scan'>(initialTab)
  const [urlInput, setUrlInput] = useState('')
  const [titleInput, setTitleInput] = useState('')

  // Aggregated search state
  const [aggQuery, setAggQuery] = useState(initialQuery)
  const [aggSubmitted, setAggSubmitted] = useState(initialQuery)
  const [aggFormat, setAggFormat] = useState('all')
  const [aggLang, setAggLang] = useState('all')
  const [selectedSources, setSelectedSources] = useState<string[]>([])

  // OPDS state
  const [selectedSourceId, setSelectedSourceId] = useState<string>('builtin-gutendex')
  const [opdsUrl, setOpdsUrl] = useState<string | undefined>(undefined)
  const [opdsQuery, setOpdsQuery] = useState('')
  const [submittedQuery, setSubmittedQuery] = useState('')
  const [showAddSource, setShowAddSource] = useState(false)
  const [newSourceName, setNewSourceName] = useState('')
  const [newSourceUrl, setNewSourceUrl] = useState('')
  const [newSourceUser, setNewSourceUser] = useState('')
  const [newSourcePass, setNewSourcePass] = useState('')

  // Scan state
  const [scanDir, setScanDir] = useState('')
  const [scanRecursive, setScanRecursive] = useState(true)

  const { data: downloadsData } = useQuery({
    queryKey: ['ebookDownloads'],
    queryFn: async () => (await ebooksApi.listDownloads(30)).data.items,
    enabled: open,
    refetchInterval: (query) => {
      const items = query.state.data as EbookDownloadTask[] | undefined
      const hasActive = items?.some((t) => t.status === 'queued' || t.status === 'downloading')
      return hasActive ? 1500 : 8000
    },
  })

  const { data: sourcesData } = useQuery({
    queryKey: ['ebookOpdsSources'],
    queryFn: async () => (await ebooksApi.listOpdsSources()).data.items,
    enabled: open,
  })

  const {
    data: aggResult,
    isFetching: aggLoading,
    error: aggError,
  } = useQuery({
    queryKey: ['ebookOnlineSearch', aggSubmitted, aggFormat, aggLang, selectedSources.join(',')],
    queryFn: async () =>
      (
        await ebooksApi.searchOnline({
          q: aggSubmitted,
          format: aggFormat === 'all' ? '' : aggFormat,
          lang: aggLang === 'all' ? '' : aggLang,
          sources: selectedSources.length > 0 ? selectedSources.join(',') : undefined,
        })
      ).data,
    enabled: open && activeTab === 'search' && Boolean(aggSubmitted.trim()),
    retry: false,
  })

  const {
    data: opdsFeed,
    isFetching: opdsLoading,
    error: opdsError,
  } = useQuery({
    queryKey: ['ebookOpdsBrowse', selectedSourceId, opdsUrl ?? '', submittedQuery],
    queryFn: async () =>
      (
        await ebooksApi.browseOpds({
          source_id: selectedSourceId,
          url: opdsUrl,
          q: submittedQuery,
        })
      ).data,
    enabled: open && activeTab === 'opds' && Boolean(selectedSourceId),
    retry: false,
  })

  const downloadMutation = useMutation({
    mutationFn: (payload: {
      url: string
      title?: string
      author?: string
      cover_url?: string
      source_type?: 'url' | 'opds'
    }) => ebooksApi.startDownload(payload),
    onSuccess: () => {
      toast.success('已加入电子书下载队列')
      setUrlInput('')
      setTitleInput('')
      qc.invalidateQueries({ queryKey: ['ebookDownloads'] })
      setTimeout(() => qc.invalidateQueries({ queryKey: ['ebooks'] }), 1500)
    },
    onError: (err: unknown) => {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
      toast.error(msg || '创建下载任务失败')
    },
  })

  const addSourceMutation = useMutation({
    mutationFn: () =>
      ebooksApi.createOpdsSource({
        name: newSourceName,
        url: newSourceUrl,
        username: newSourceUser || undefined,
        password: newSourcePass || undefined,
      }),
    onSuccess: (res) => {
      toast.success('已添加 OPDS 书源')
      setShowAddSource(false)
      setNewSourceName('')
      setNewSourceUrl('')
      setNewSourceUser('')
      setNewSourcePass('')
      setSelectedSourceId(res.data.source.id)
      setOpdsUrl(undefined)
      qc.invalidateQueries({ queryKey: ['ebookOpdsSources'] })
    },
    onError: () => toast.error('添加 OPDS 书源失败，请检查链接格式'),
  })

  const scanMutation = useMutation({
    mutationFn: () => ebooksApi.scan(scanDir.trim(), scanRecursive),
    onSuccess: (res) => {
      const { added_count, skipped_count } = res.data
      toast.success(`扫描完成：新增 ${added_count} 本，跳过重复 ${skipped_count} 本`)
      qc.invalidateQueries({ queryKey: ['ebooks'] })
    },
    onError: (err: unknown) => {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
      toast.error(msg || '扫描目录失败')
    },
  })

  if (!open) return null

  const downloads = downloadsData ?? []
  const sources = sourcesData ?? []

  const handleDownloadOpdsEntry = (entry: OpdsEntry, dlUrl: string) => {
    downloadMutation.mutate({
      url: dlUrl,
      title: entry.title,
      author: entry.author,
      cover_url: entry.cover_url,
      source_type: 'opds',
    })
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs">
      <div className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-line bg-app-surface shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <BookDown className="h-5 w-5 text-ink" />
            <h2 className="text-[16px] font-semibold text-ink">获取与下载电子书</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-ink-secondary hover:bg-app-surface-2 hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Tabs */}
        <div className="flex gap-1 border-b border-line bg-app-surface-2 px-5 pt-2">
          {[
            { id: 'search' as const, label: '全网聚合搜书', icon: Search },
            { id: 'opds' as const, label: 'OPDS 目录浏览', icon: Globe },
            { id: 'url' as const, label: '直链下载', icon: Link2 },
            { id: 'scan' as const, label: '本地目录导入', icon: FolderSearch },
          ].map((item) => {
            const Icon = item.icon
            const active = activeTab === item.id
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={cn(
                  'flex items-center gap-1.5 border-b-2 px-3.5 py-2 text-[13px] font-medium transition-colors',
                  active
                    ? 'border-ink text-ink'
                    : 'border-transparent text-ink-secondary hover:text-ink',
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                {item.label}
              </button>
            )
          })}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5">
          {activeTab === 'search' && (
            <div className="space-y-4">
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  if (!aggQuery.trim()) return
                  setAggSubmitted(aggQuery.trim())
                }}
                className="space-y-3 rounded-xl border border-line bg-app-surface-2 p-4"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative min-w-[220px] flex-1">
                    <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-faint" />
                    <input
                      type="text"
                      value={aggQuery}
                      onChange={(e) => setAggQuery(e.target.value)}
                      placeholder="输入书名、作者、ISBN 或主题关键词（支持中英文）..."
                      className="h-9 w-full rounded-lg border border-line bg-app-surface pl-9 pr-3 text-[13px] text-ink outline-none focus:border-line-strong"
                    />
                  </div>
                  <Select value={aggFormat} onValueChange={setAggFormat}>
                    <SelectTrigger className="h-9 w-[112px] text-[12px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">全部格式</SelectItem>
                      <SelectItem value="epub">EPUB</SelectItem>
                      <SelectItem value="pdf">PDF</SelectItem>
                      <SelectItem value="txt">TXT</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select value={aggLang} onValueChange={setAggLang}>
                    <SelectTrigger className="h-9 w-[112px] text-[12px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">全部语言</SelectItem>
                      <SelectItem value="zh">中文优先</SelectItem>
                      <SelectItem value="en">英文优先</SelectItem>
                    </SelectContent>
                  </Select>
                  <button
                    type="submit"
                    disabled={!aggQuery.trim() || aggLoading}
                    className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-ink px-4 text-[13px] font-medium text-app-surface hover:opacity-90 disabled:opacity-50"
                  >
                    {aggLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
                    聚合搜书
                  </button>
                </div>

                {/* Source selector pills */}
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="text-ink-secondary">检索书源：</span>
                  <button
                    type="button"
                    onClick={() => setSelectedSources([])}
                    className={cn(
                      'rounded-md px-2 py-0.5 font-medium',
                      selectedSources.length === 0
                        ? 'bg-ink text-app-surface'
                        : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
                    )}
                  >
                    全部书源
                  </button>
                  {sources.map((s) => {
                    const checked = selectedSources.includes(s.id)
                    return (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() =>
                          setSelectedSources((prev) =>
                            prev.includes(s.id) ? prev.filter((x) => x !== s.id) : [...prev, s.id],
                          )
                        }
                        className={cn(
                          'rounded-md px-2 py-0.5 font-medium transition-colors',
                          checked
                            ? 'bg-app-surface-3 text-ink ring-1 ring-line-strong'
                            : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
                        )}
                      >
                        {s.name.split('（')[0]}
                      </button>
                    )
                  })}
                </div>
              </form>

              {aggLoading ? (
                <div className="flex items-center justify-center py-10 text-[13px] text-ink-secondary">
                  <Loader2 className="mr-2 h-4 w-4 animate-spin text-ink" />
                  正在并发检索多个开放书源...
                </div>
              ) : aggError ? (
                <div className="rounded-xl border border-rose-200 bg-rose-50/70 p-4 text-[13px] text-rose-700">
                  聚合搜书请求失败，请检查网络连接后重试。
                </div>
              ) : aggResult ? (
                <div className="space-y-3">
                  {/* Source status strip */}
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-secondary">
                    <span>共找到 {aggResult.total} 条可下载结果：</span>
                    {aggResult.sources_status.map((st) => (
                      <span
                        key={st.source_id}
                        title={st.error || `${st.elapsed_ms}ms`}
                        className={cn(
                          'rounded-md border px-2 py-0.5',
                          st.ok
                            ? 'border-emerald-200 bg-emerald-50/60 text-emerald-700'
                            : 'border-amber-200 bg-amber-50/60 text-amber-700',
                        )}
                      >
                        {st.source_name.split('（')[0]}:{' '}
                        {st.ok ? `${st.count}本 (${st.elapsed_ms}ms)` : '超时/不可达'}
                      </span>
                    ))}
                  </div>

                  {aggResult.items.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-line py-10 text-center text-[12px] text-ink-faint">
                      未找到匹配的电子书，试试更换英文书名或放宽格式/语言筛选。
                    </div>
                  ) : (
                    <div className="grid gap-2.5 sm:grid-cols-2">
                      {aggResult.items.map((item, idx) => (
                        <div
                          key={`${item.source_id}-${item.title}-${idx}`}
                          className="flex gap-3 rounded-xl border border-line bg-app-surface p-3"
                        >
                          {item.cover_url ? (
                            <img
                              src={item.cover_url}
                              alt={item.title}
                              className="h-22 w-15 shrink-0 rounded-md bg-app-surface-2 object-cover"
                              loading="lazy"
                            />
                          ) : (
                            <div className="flex h-22 w-15 shrink-0 items-center justify-center rounded-md bg-app-surface-2 text-[11px] text-ink-faint">
                              BOOK
                            </div>
                          )}
                          <div className="flex min-w-0 flex-1 flex-col justify-between">
                            <div>
                              <div className="flex items-start justify-between gap-2">
                                <div className="line-clamp-1 text-[13px] font-semibold text-ink" title={item.title}>
                                  {item.title}
                                </div>
                                <span className="shrink-0 rounded bg-app-surface-2 px-1.5 py-0.5 text-[10px] text-ink-faint">
                                  {item.source_name.split('（')[0]}
                                </span>
                              </div>
                              {item.author && (
                                <div className="truncate text-[12px] text-ink-secondary">{item.author}</div>
                              )}
                              {item.summary && (
                                <div className="mt-1 line-clamp-2 text-[11px] text-ink-faint">
                                  {item.summary}
                                </div>
                              )}
                            </div>

                            <div className="mt-2 flex flex-wrap items-center gap-1.5">
                              {item.existing_book_id && onBookReady ? (
                                <button
                                  type="button"
                                  onClick={() => onBookReady(item.existing_book_id!)}
                                  className="inline-flex items-center gap-1 rounded-md bg-emerald-500/15 px-2.5 py-1 text-[11px] font-medium text-emerald-600 hover:bg-emerald-500 hover:text-white"
                                >
                                  <CheckCircle2 className="h-3 w-3" />
                                  已在书架 · 阅读
                                </button>
                              ) : (
                                item.downloads.slice(0, 3).map((dl) => (
                                  <button
                                    key={`${dl.format}-${dl.url}`}
                                    type="button"
                                    onClick={() =>
                                      downloadMutation.mutate({
                                        url: dl.url,
                                        title: item.title,
                                        author: item.author,
                                        cover_url: item.cover_url,
                                        source_type: 'opds',
                                      })
                                    }
                                    className="inline-flex items-center gap-1 rounded-md border border-line bg-app-surface-2 px-2.5 py-1 text-[11px] font-medium uppercase text-ink hover:bg-ink hover:text-app-surface"
                                  >
                                    <BookDown className="h-3 w-3" />
                                    {dl.format}
                                  </button>
                                ))
                              )}
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-line py-10 text-center text-[12px] text-ink-faint">
                  输入关键词后将并发搜索 Project Gutenberg、Open Library、Internet Archive、Standard Ebooks 及自定义 OPDS 书源。
                </div>
              )}
            </div>
          )}

          {activeTab === 'url' && (
            <div className="space-y-4">
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  if (!urlInput.trim()) return
                  downloadMutation.mutate({
                    url: urlInput.trim(),
                    title: titleInput.trim() || undefined,
                    source_type: 'url',
                  })
                }}
                className="space-y-3 rounded-xl border border-line bg-app-surface-2 p-4"
              >
                <div className="text-[13px] font-medium text-ink">
                  输入电子书直链（支持 EPUB / PDF / TXT / MD）
                </div>
                <div className="grid gap-2.5 sm:grid-cols-[1fr_200px_auto]">
                  <input
                    type="url"
                    required
                    value={urlInput}
                    onChange={(e) => setUrlInput(e.target.value)}
                    placeholder="https://example.com/book.epub"
                    className="h-9 rounded-lg border border-line bg-app-surface px-3 text-[13px] text-ink outline-none focus:border-line-strong"
                  />
                  <input
                    type="text"
                    value={titleInput}
                    onChange={(e) => setTitleInput(e.target.value)}
                    placeholder="自定义书名（可选）"
                    className="h-9 rounded-lg border border-line bg-app-surface px-3 text-[13px] text-ink outline-none focus:border-line-strong"
                  />
                  <button
                    type="submit"
                    disabled={downloadMutation.isPending}
                    className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-ink px-4 text-[13px] font-medium text-app-surface hover:opacity-90 disabled:opacity-50"
                  >
                    {downloadMutation.isPending ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <BookDown className="h-3.5 w-3.5" />
                    )}
                    下载并入库
                  </button>
                </div>
              </form>
            </div>
          )}

          {activeTab === 'opds' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  value={selectedSourceId}
                  onValueChange={(val) => {
                    setSelectedSourceId(val)
                    setOpdsUrl(undefined)
                  }}
                >
                  <SelectTrigger className="h-9 w-[240px] text-[13px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {sources.map((s) => (
                      <SelectItem key={s.id} value={s.id}>
                        {s.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <form
                  onSubmit={(e) => {
                    e.preventDefault()
                    setOpdsUrl(undefined)
                    setSubmittedQuery(opdsQuery.trim())
                  }}
                  className="flex flex-1 items-center gap-2"
                >
                  <div className="relative flex-1">
                    <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-ink-faint" />
                    <input
                      type="text"
                      value={opdsQuery}
                      onChange={(e) => setOpdsQuery(e.target.value)}
                      placeholder="搜索书名或作者（Gutendex 支持直接检索）"
                      className="h-9 w-full rounded-lg border border-line bg-app-surface pl-8 pr-3 text-[13px] text-ink outline-none focus:border-line-strong"
                    />
                  </div>
                  <button
                    type="submit"
                    className="h-9 rounded-lg border border-line bg-app-surface-2 px-3 text-[13px] text-ink hover:bg-app-surface"
                  >
                    检索
                  </button>
                </form>
                <button
                  type="button"
                  onClick={() => setShowAddSource((v) => !v)}
                  className="inline-flex h-9 items-center gap-1 rounded-lg border border-line px-3 text-[12px] text-ink-secondary hover:bg-app-surface-2 hover:text-ink"
                >
                  <Plus className="h-3.5 w-3.5" />
                  添加 OPDS 源
                </button>
              </div>

              {showAddSource && (
                <div className="grid gap-2 rounded-xl border border-line bg-app-surface-2 p-3 sm:grid-cols-2">
                  <input
                    type="text"
                    value={newSourceName}
                    onChange={(e) => setNewSourceName(e.target.value)}
                    placeholder="书源名称（如：我的 Calibre 书库）"
                    className="h-8 rounded-lg border border-line bg-app-surface px-2.5 text-[12px]"
                  />
                  <input
                    type="url"
                    value={newSourceUrl}
                    onChange={(e) => setNewSourceUrl(e.target.value)}
                    placeholder="OPDS 地址（如：http://127.0.0.1:8083/opds）"
                    className="h-8 rounded-lg border border-line bg-app-surface px-2.5 text-[12px]"
                  />
                  <input
                    type="text"
                    value={newSourceUser}
                    onChange={(e) => setNewSourceUser(e.target.value)}
                    placeholder="用户名（可选）"
                    className="h-8 rounded-lg border border-line bg-app-surface px-2.5 text-[12px]"
                  />
                  <div className="flex gap-2">
                    <input
                      type="password"
                      value={newSourcePass}
                      onChange={(e) => setNewSourcePass(e.target.value)}
                      placeholder="密码（可选）"
                      className="h-8 flex-1 rounded-lg border border-line bg-app-surface px-2.5 text-[12px]"
                    />
                    <button
                      type="button"
                      onClick={() => addSourceMutation.mutate()}
                      disabled={!newSourceName.trim() || !newSourceUrl.trim() || addSourceMutation.isPending}
                      className="h-8 rounded-lg bg-ink px-3 text-[12px] font-medium text-app-surface disabled:opacity-50"
                    >
                      保存
                    </button>
                  </div>
                </div>
              )}

              {opdsLoading ? (
                <div className="flex items-center justify-center py-10 text-[13px] text-ink-secondary">
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  正在加载书库目录...
                </div>
              ) : opdsError ? (
                <div className="rounded-xl border border-rose-200 bg-rose-50/70 p-4 text-[13px] text-rose-700">
                  书源加载失败，请检查网络连接或书源地址是否可用。
                </div>
              ) : (
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between text-[12px] text-ink-secondary">
                    <span className="font-medium text-ink">{opdsFeed?.title}</span>
                    <div className="flex items-center gap-2">
                      {opdsUrl && (
                        <button
                          type="button"
                          onClick={() => setOpdsUrl(undefined)}
                          className="rounded border border-line px-2 py-0.5 hover:bg-app-surface-2"
                        >
                          返回根目录
                        </button>
                      )}
                      {opdsFeed?.links?.prev && (
                        <button
                          type="button"
                          onClick={() => setOpdsUrl(opdsFeed.links.prev)}
                          className="rounded border border-line px-2 py-0.5 hover:bg-app-surface-2"
                        >
                          上一页
                        </button>
                      )}
                      {opdsFeed?.links?.next && (
                        <button
                          type="button"
                          onClick={() => setOpdsUrl(opdsFeed.links.next)}
                          className="rounded border border-line px-2 py-0.5 hover:bg-app-surface-2"
                        >
                          下一页
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="grid gap-2.5 sm:grid-cols-2">
                    {(opdsFeed?.entries ?? []).map((entry, idx) => (
                      <div
                        key={`${entry.title}-${idx}`}
                        className="flex gap-3 rounded-xl border border-line bg-app-surface p-3"
                      >
                        {entry.cover_url ? (
                          <img
                            src={entry.cover_url}
                            alt={entry.title}
                            className="h-20 w-14 shrink-0 rounded-md object-cover bg-app-surface-2"
                            loading="lazy"
                          />
                        ) : (
                          <div className="flex h-20 w-14 shrink-0 items-center justify-center rounded-md bg-app-surface-2 text-[11px] text-ink-faint">
                            BOOK
                          </div>
                        )}
                        <div className="flex min-w-0 flex-1 flex-col justify-between">
                          <div>
                            <div className="truncate text-[13px] font-medium text-ink" title={entry.title}>
                              {entry.title}
                            </div>
                            {entry.author && (
                              <div className="truncate text-[12px] text-ink-secondary">{entry.author}</div>
                            )}
                            {entry.summary && (
                              <div className="mt-1 line-clamp-2 text-[11px] text-ink-faint">
                                {entry.summary}
                              </div>
                            )}
                          </div>
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {entry.is_navigation && entry.nav_url ? (
                              <button
                                type="button"
                                onClick={() => setOpdsUrl(entry.nav_url)}
                                className="rounded-md border border-line bg-app-surface-2 px-2.5 py-1 text-[11px] font-medium text-ink hover:border-line-strong hover:text-ink"
                              >
                                打开目录 →
                              </button>
                            ) : (
                              entry.downloads.slice(0, 3).map((dl) => (
                                <button
                                  key={`${dl.format}-${dl.url}`}
                                  type="button"
                                  onClick={() => handleDownloadOpdsEntry(entry, dl.url)}
                                  className="inline-flex items-center gap-1 rounded-md border border-line bg-app-surface-2 px-2.5 py-1 text-[11px] font-medium uppercase text-ink hover:bg-ink hover:text-app-surface"
                                >
                                  <BookDown className="h-3 w-3" />
                                  {dl.format}
                                </button>
                              ))
                            )}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {activeTab === 'scan' && (
            <div className="space-y-3 rounded-xl border border-line bg-app-surface-2 p-4">
              <div className="text-[13px] font-medium text-ink">
                扫描本机文件夹中的 EPUB / PDF / TXT / MD 文件并批量归档到书架（自动按 SHA-256 去重）
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                <input
                  type="text"
                  value={scanDir}
                  onChange={(e) => setScanDir(e.target.value)}
                  placeholder="例如：D:\Books 或 /Users/name/Documents/Books"
                  className="h-9 min-w-[260px] flex-1 rounded-lg border border-line bg-app-surface px-3 text-[13px] text-ink outline-none focus:border-line-strong"
                />
                <label className="flex items-center gap-1.5 text-[12px] text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={scanRecursive}
                    onChange={(e) => setScanRecursive(e.target.checked)}
                  />
                  包含子目录
                </label>
                <button
                  type="button"
                  disabled={!scanDir.trim() || scanMutation.isPending}
                  onClick={() => scanMutation.mutate()}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-ink px-4 text-[13px] font-medium text-app-surface disabled:opacity-50"
                >
                  {scanMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  开始扫描
                </button>
              </div>
            </div>
          )}

          {/* Download Queue */}
          <div className="mt-6 border-t border-line pt-4">
            <div className="mb-2.5 flex items-center justify-between">
              <h3 className="text-[13px] font-semibold text-ink">下载队列 ({downloads.length})</h3>
            </div>
            {downloads.length === 0 ? (
              <div className="rounded-xl border border-dashed border-line py-6 text-center text-[12px] text-ink-faint">
                暂无下载任务，可在上方输入直链或从开放书库选择电子书下载。
              </div>
            ) : (
              <div className="space-y-2">
                {downloads.map((task) => {
                  const pct =
                    task.total_bytes > 0
                      ? Math.min(100, Math.round((task.downloaded_bytes / task.total_bytes) * 100))
                      : task.status === 'completed'
                        ? 100
                        : 0
                  return (
                    <div
                      key={task.id}
                      className="flex items-center gap-3 rounded-xl border border-line bg-app-surface px-3.5 py-2.5"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-[13px] font-medium text-ink">
                            {task.title || task.url}
                          </span>
                          {task.status === 'completed' && (
                            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-500" />
                          )}
                          {task.status === 'downloading' && (
                            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-ink" />
                          )}
                          {task.status === 'failed' && (
                            <AlertCircle className="h-3.5 w-3.5 shrink-0 text-rose-500" />
                          )}
                        </div>
                        <div className="mt-0.5 flex items-center gap-2 text-[11px] text-ink-faint">
                          <span>
                            {task.status === 'completed'
                              ? '已入库'
                              : task.status === 'failed'
                                ? task.error || '下载失败'
                                : task.total_bytes > 0
                                  ? `${formatBytes(task.downloaded_bytes)} / ${formatBytes(task.total_bytes)} (${pct}%)`
                                  : `已下载 ${formatBytes(task.downloaded_bytes)}`}
                          </span>
                        </div>
                        {task.status === 'downloading' && task.total_bytes > 0 && (
                          <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-app-surface-2">
                            <div
                              className="h-full bg-ink transition-all"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        )}
                      </div>
                      <div className="flex items-center gap-1.5">
                        {task.status === 'completed' && task.book_id && onBookReady && (
                          <button
                            type="button"
                            onClick={() => {
                              qc.invalidateQueries({ queryKey: ['ebooks'] })
                              onBookReady(task.book_id!)
                            }}
                            className="rounded-lg bg-ink px-2.5 py-1 text-[11px] font-medium text-app-surface hover:opacity-90"
                          >
                            立即阅读
                          </button>
                        )}
                        {task.status === 'failed' && (
                          <button
                            type="button"
                            onClick={() =>
                              ebooksApi.retryDownload(task.id).then(() => {
                                qc.invalidateQueries({ queryKey: ['ebookDownloads'] })
                              })
                            }
                            title="重试"
                            className="rounded-lg p-1.5 text-ink-secondary hover:bg-app-surface-2 hover:text-ink"
                          >
                            <RefreshCw className="h-3.5 w-3.5" />
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            ebooksApi.deleteDownload(task.id).then(() => {
                              qc.invalidateQueries({ queryKey: ['ebookDownloads'] })
                            })
                          }
                          title="删除记录"
                          className="rounded-lg p-1.5 text-ink-secondary hover:bg-app-surface-2 hover:text-rose-500"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
