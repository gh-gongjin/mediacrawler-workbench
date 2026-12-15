import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  BookDown,
  BookOpen,
  CheckCircle2,
  Download,
  FolderSearch,
  Globe,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Upload,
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
import type { EbookDownloadTask, EbookFormat, EbookItem, EbookSearchResultItem } from '@/types/ebook'
import { cn } from '@/lib/utils'
import { EbookDownloadModal } from './EbookDownloadModal'
import { EbookReaderModal, type EbookPreviewTarget } from './EbookReaderModal'

function formatSize(bytes: number): string {
  if (!bytes) return '0 KB'
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const FORMAT_BADGE: Record<string, string> = {
  epub: 'border-good/25 bg-good-soft text-good',
  pdf: 'border-bad/25 bg-bad-soft text-bad',
  txt: 'border-info/25 bg-info-soft text-info',
  md: 'border-line-strong bg-app-surface-3 text-ink-secondary',
}

const SOURCE_DOT: Record<string, string> = {
  'builtin-gutendex': 'bg-[#31c27c]',
  'builtin-openlibrary': 'bg-[#2ba0f5]',
  'builtin-archive': 'bg-[#f5a623]',
  'builtin-standard-ebooks': 'bg-ink',
}

export function EbooksPage({ onGoVoices }: { onGoVoices?: () => void } = {}) {
  const qc = useQueryClient()
  const fileInputRef = useRef<HTMLInputElement>(null)

  // 主工作区视图：'shelf' 我的书架（默认首屏） | 'search' 全网搜书
  const [workspaceTab, setWorkspaceTab] = useState<'shelf' | 'search'>('shelf')

  // 本地书架筛选
  const [localQuery, setLocalQuery] = useState('')
  const [formatFilter, setFormatFilter] = useState('')
  const [readStatus, setReadStatus] = useState<'all' | 'unread' | 'reading' | 'finished'>('all')
  const [sort, setSort] = useState<'recent' | 'created' | 'title'>('recent')
  const [enrichingId, setEnrichingId] = useState('')

  // 全网搜书 / 直链下载（仅点击搜索或回车时提交，统一并发检索所有已启用书源）
  const [searchInput, setSearchInput] = useState('')
  const [searchFormat, setSearchFormat] = useState('all')
  const [searchLang, setSearchLang] = useState('all')
  const [committedSearch, setCommittedSearch] = useState<{
    q: string
    format: string
    lang: string
    nonce: number
  } | null>(null)

  // 弹窗与阅读器
  const [modalOpen, setModalOpen] = useState(false)
  const [modalTab, setModalTab] = useState<'search' | 'opds' | 'url' | 'scan'>('opds')
  const [readingBook, setReadingBook] = useState<EbookItem | null>(null)
  const [previewTarget, setPreviewTarget] = useState<EbookPreviewTarget | null>(null)
  const [dragOver, setDragOver] = useState(false)

  const { data, isLoading, isFetching } = useQuery({
    queryKey: ['ebooks', localQuery, formatFilter, readStatus, sort],
    queryFn: async () =>
      (
        await ebooksApi.list({
          q: localQuery,
          format: formatFilter,
          read_status: readStatus === 'all' ? '' : readStatus,
          sort,
          page: 1,
          page_size: 120,
        })
      ).data,
  })

  const handleEnrichBook = async (bookId: string) => {
    if (enrichingId) return
    setEnrichingId(bookId)
    try {
      const { data: res } = await ebooksApi.enrich(bookId)
      if (res.updated) {
        toast.success('已补全书籍封面与元数据')
        void qc.invalidateQueries({ queryKey: ['ebooks'] })
      } else {
        toast.info('暂未在开放书库匹配到更多元数据')
      }
    } catch {
      toast.error('补全元数据失败')
    } finally {
      setEnrichingId('')
    }
  }

  const { data: sourcesData } = useQuery({
    queryKey: ['ebookOpdsSources'],
    queryFn: async () => (await ebooksApi.listOpdsSources()).data.items,
    staleTime: 30000,
  })

  const { data: downloadsData } = useQuery({
    queryKey: ['ebookDownloads'],
    queryFn: async () => (await ebooksApi.listDownloads(30)).data.items,
    refetchInterval: (query) => {
      const items = query.state.data as EbookDownloadTask[] | undefined
      const hasActive = items?.some((t) => t.status === 'queued' || t.status === 'downloading')
      return hasActive ? 1500 : 10000
    },
  })

  const completedKey = (downloadsData ?? [])
    .filter((t) => t.status === 'completed' && t.book_id)
    .map((t) => t.book_id)
    .join(',')
  const prevCompletedKeyRef = useRef<string | null>(null)

  useEffect(() => {
    if (prevCompletedKeyRef.current !== null && prevCompletedKeyRef.current !== completedKey) {
      void qc.invalidateQueries({ queryKey: ['ebooks'] })
      void qc.invalidateQueries({ queryKey: ['ebookOnlineSearch'] })
    }
    prevCompletedKeyRef.current = completedKey
  }, [completedKey, qc])

  const {
    data: onlineResult,
    isFetching: onlineLoading,
    error: onlineError,
  } = useQuery({
    queryKey: [
      'ebookOnlineSearch',
      committedSearch?.q ?? '',
      committedSearch?.format ?? 'all',
      committedSearch?.lang ?? 'all',
      committedSearch?.nonce ?? 0,
    ],
    queryFn: async () =>
      (
        await ebooksApi.searchOnline({
          q: committedSearch!.q,
          format: committedSearch!.format === 'all' ? '' : committedSearch!.format,
          lang: committedSearch!.lang === 'all' ? '' : committedSearch!.lang,
        })
      ).data,
    enabled: Boolean(committedSearch?.q),
    retry: false,
  })

  // 切换格式下拉框时，不发新请求，对当前已搜出的结果即时做本地过滤
  const filteredOnlineItems = (onlineResult?.items ?? []).filter((item) => {
    if (searchFormat !== 'all') {
      return item.downloads.some((d) => d.format === searchFormat)
    }
    return true
  })

  const uploadMutation = useMutation({
    mutationFn: (file: File) => ebooksApi.upload(file),
    onSuccess: (res) => {
      toast.success(
        res.data.created
          ? `已入库《${res.data.book.title}》`
          : `书架中已存在《${res.data.book.title}》`,
      )
      qc.invalidateQueries({ queryKey: ['ebooks'] })
    },
    onError: (err: unknown) => {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
      toast.error(msg || '上传失败，仅支持 EPUB / PDF / TXT / MD')
    },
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
      qc.invalidateQueries({ queryKey: ['ebookDownloads'] })
      setTimeout(() => qc.invalidateQueries({ queryKey: ['ebooks'] }), 1500)
    },
    onError: (err: unknown) => {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
      toast.error(msg || '创建下载任务失败')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (bookId: string) => ebooksApi.remove(bookId),
    onSuccess: () => {
      toast.success('已从书架移除')
      qc.invalidateQueries({ queryKey: ['ebooks'] })
    },
  })

  const handleFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    for (const file of Array.from(files)) {
      await uploadMutation.mutateAsync(file)
    }
  }

  const openBookById = async (bookId: string) => {
    try {
      const { data: res } = await ebooksApi.get(bookId)
      setModalOpen(false)
      setPreviewTarget(null)
      setReadingBook(res.book)
    } catch {
      toast.error('打开电子书失败')
    }
  }

  const openSearchPreview = (item: EbookSearchResultItem) => {
    if (item.existing_book_id) {
      void openBookById(item.existing_book_id)
      return
    }
    const order = ['epub', 'txt', 'pdf']
    const chosen =
      order
        .map((f) => item.downloads.find((d) => d.format === f))
        .find(Boolean) ?? item.downloads[0]
    if (!chosen) {
      toast.info('该条目暂无可试读的格式链接')
      return
    }
    setPreviewTarget({
      title: item.title,
      author: item.author,
      format: chosen.format as EbookFormat,
      url: chosen.url,
      cover_url: item.cover_url,
      downloads: item.downloads,
    })
  }

  const triggerManualSearch = (keyword?: string) => {
    const val = (keyword ?? searchInput).trim()
    if (!val) return
    if (/^https?:\/\//i.test(val)) {
      downloadMutation.mutate({ url: val, source_type: 'url' })
      setSearchInput('')
      return
    }
    setCommittedSearch({
      q: val,
      format: searchFormat,
      lang: searchLang,
      nonce: Date.now(),
    })
    setWorkspaceTab('search')
  }

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    triggerManualSearch()
  }

  const items = data?.items ?? []
  const total = data?.total ?? 0
  const formats = data?.formats ?? {}
  const sources = sourcesData ?? []
  const downloads = downloadsData ?? []
  const activeDownloads = downloads.filter(
    (t) => t.status === 'queued' || t.status === 'downloading',
  )
  const completedDownloads = downloads.filter((t) => t.status === 'completed').slice(0, 6)

  return (
    <div
      className={cn(
        'flex h-full min-h-0 w-full flex-col',
        dragOver && 'ring-2 ring-ink ring-inset bg-app-surface-2',
      )}
      onDragOver={(e) => {
        e.preventDefault()
        setDragOver(true)
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault()
        setDragOver(false)
        void handleFiles(e.dataTransfer.files)
      }}
    >
      <input
        ref={fileInputRef}
        type="file"
        multiple
        accept=".epub,.pdf,.txt,.md,.markdown"
        className="hidden"
        onChange={(e) => {
          void handleFiles(e.target.files)
          e.target.value = ''
        }}
      />

      {/* Header（严格对齐音乐内容页头与边距） */}
      <header className="mb-4 flex flex-none flex-col gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-2.5">
            <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-ink text-app-surface">
              <BookOpen className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-[17px] font-semibold tracking-tight text-ink">电子书内容</h1>
                <span className="rounded border border-line bg-app-surface-3 px-1.5 py-0.5 text-[10px] font-medium text-ink-muted">
                  本地阅读 · 多源检索
                </span>
              </div>
              <p className="mt-0.5 text-[11.5px] text-ink-muted">
                支持多源聚合搜书、OPDS 开放书库、直链下载、网盘自动入库，以及 EPUB / PDF / TXT / Markdown 沉浸式阅读
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploadMutation.isPending}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-app-surface px-3 text-[12px] font-medium text-ink hover:border-line-strong hover:bg-app-surface-2 disabled:opacity-50"
            >
              {uploadMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Upload className="h-3.5 w-3.5" />
              )}
              导入本地书籍
            </button>
            <button
              type="button"
              onClick={() => {
                setModalTab('scan')
                setModalOpen(true)
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-app-surface px-3 text-[12px] font-medium text-ink hover:border-line-strong hover:bg-app-surface-2"
            >
              <FolderSearch className="h-3.5 w-3.5" />
              扫描目录
            </button>
            <button
              type="button"
              onClick={() => {
                setModalTab('opds')
                setModalOpen(true)
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-app-surface px-3 text-[12px] font-medium text-ink hover:border-line-strong hover:bg-app-surface-2"
            >
              <Globe className="h-3.5 w-3.5" />
              OPDS 书库
            </button>
          </div>
        </div>

        {/* 顶栏主视图切换：我的书架（默认看书） vs 全网搜书 */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5">
            <button
              type="button"
              onClick={() => setWorkspaceTab('shelf')}
              className={cn(
                'flex items-center gap-1.5 rounded-[6px] px-3.5 py-1.5 text-[12.5px] transition-colors',
                workspaceTab === 'shelf'
                  ? 'bg-ink font-medium text-app-surface'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              <BookOpen className="h-3.5 w-3.5" />
              我的书架 ({total})
            </button>
            <button
              type="button"
              onClick={() => setWorkspaceTab('search')}
              className={cn(
                'flex items-center gap-1.5 rounded-[6px] px-3.5 py-1.5 text-[12.5px] transition-colors',
                workspaceTab === 'search'
                  ? 'bg-ink font-medium text-app-surface'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              <Search className="h-3.5 w-3.5" />
              全网搜书
              {onlineResult && (
                <span className="ml-0.5 rounded bg-app-surface-3 px-1.5 py-0.2 text-[10.5px] text-ink">
                  {onlineResult.total}
                </span>
              )}
            </button>
          </div>
        </div>
      </header>

      {/* 双栏主工作区：与音乐内容完全一致的内边距与卡片间距 */}
      <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 lg:px-7 lg:pb-7">
        <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_332px]">
          {/* 左栏：按 Tab 切换「我的书架」或「全网搜书」 */}
          <div className="flex min-w-0 flex-col gap-4">
          {workspaceTab === 'search' && (
          <div className="rounded-xl border border-line bg-app-surface p-3.5">
            <form onSubmit={handleSearchSubmit} className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[240px] flex-1">
                <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-faint" />
                <input
                  type="text"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder="搜索书名、作者、ISBN，或直接粘贴 .epub / .pdf 直链下载..."
                  className="h-9 w-full rounded-lg border border-line bg-app-surface-2 pl-9 pr-3 text-[13px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
                />
              </div>

              <Select value={searchFormat} onValueChange={setSearchFormat}>
                <SelectTrigger className="h-9 w-[112px] bg-app-surface-2 text-[12.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部格式</SelectItem>
                  <SelectItem value="epub">EPUB</SelectItem>
                  <SelectItem value="pdf">PDF</SelectItem>
                  <SelectItem value="txt">TXT</SelectItem>
                </SelectContent>
              </Select>

              <Select value={searchLang} onValueChange={setSearchLang}>
                <SelectTrigger className="h-9 w-[112px] bg-app-surface-2 text-[12.5px]">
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
                disabled={!searchInput.trim() || onlineLoading}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-ink px-4 text-[13px] font-medium text-app-surface transition-opacity hover:opacity-90 disabled:opacity-40"
              >
                {onlineLoading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Search className="h-3.5 w-3.5" />
                )}
                搜索
              </button>
            </form>

            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-ink-muted">
              <div className="flex flex-wrap items-center gap-1.5">
                <span>试试搜：</span>
                {['Pride and Prejudice', 'Sherlock Holmes', '三体', 'Python', '鲁迅'].map((kw) => (
                  <button
                    key={kw}
                    type="button"
                    onClick={() => {
                      setSearchInput(kw)
                      triggerManualSearch(kw)
                    }}
                    className="rounded-full border border-line bg-app-surface-2 px-2.5 py-0.5 text-[11px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
                  >
                    {kw}
                  </button>
                ))}
              </div>
              <span className="flex items-center gap-1 text-[11px] text-ink-faint">
                <Link2 className="h-3 w-3" />
                支持直链下载与网盘电子书自动入库
              </span>
            </div>

            {/* 在线搜索结果面板（仅在发起搜索后展开） */}
            {(onlineLoading || onlineResult || onlineError) && (
              <div className="mt-3.5 border-t border-line pt-3.5">
                {onlineLoading ? (
                  <div className="flex items-center justify-center py-8 text-[13px] text-ink-secondary">
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    正在并发检索多个开放书源...
                  </div>
                ) : onlineError ? (
                  <div className="rounded-lg border border-bad/25 bg-bad-soft px-3.5 py-2.5 text-[12.5px] text-bad">
                    在线搜书请求失败，请检查网络连接后重试。
                  </div>
                ) : onlineResult ? (
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5 text-[11.5px] text-ink-secondary">
                        <span className="font-medium text-ink">
                          「{onlineResult.query}」共 {onlineResult.total} 条结果：
                        </span>
                        {onlineResult.sources_status.map((st) => (
                          <span
                            key={st.source_id}
                            title={st.error || `${st.elapsed_ms}ms`}
                            className={cn(
                              'rounded border px-2 py-0.5 text-[11px]',
                              st.ok
                                ? 'border-good/25 bg-good-soft text-good'
                                : 'border-warn/25 bg-warn-soft text-warn',
                            )}
                          >
                            {st.source_name.split('（')[0]}:{' '}
                            {st.ok ? `${st.count}本` : '不可达'}
                          </span>
                        ))}
                      </div>
                      <button
                        type="button"
                        onClick={() => setCommittedSearch(null)}
                        className="text-[11.5px] text-ink-muted hover:text-ink"
                      >
                        收起结果
                      </button>
                    </div>

                    {filteredOnlineItems.length === 0 ? (
                      <div className="rounded-lg border border-dashed border-line py-6 text-center text-[12px] text-ink-muted">
                        当前筛选条件下没有匹配的电子书，试试切换「全部书源 / 全部格式」或更换关键词重新搜索。
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 2xl:grid-cols-3">
                        {filteredOnlineItems.map((item, idx) => (
                          <div
                            key={`${item.source_id}-${item.title}-${idx}`}
                            className="flex gap-3 rounded-lg border border-line bg-app-surface-2 p-2.5 transition-colors hover:border-line-strong"
                          >
                            <button
                              type="button"
                              onClick={() => openSearchPreview(item)}
                              title="点击在线试读"
                              className="shrink-0 overflow-hidden rounded bg-app-surface-3"
                            >
                              {item.cover_url ? (
                                <img
                                  src={item.cover_url}
                                  alt={item.title}
                                  className="h-20 w-14 object-cover transition-transform hover:scale-105"
                                  loading="lazy"
                                />
                              ) : (
                                <div className="flex h-20 w-14 items-center justify-center text-[10px] font-medium text-ink-faint">
                                  BOOK
                                </div>
                              )}
                            </button>
                            <div className="flex min-w-0 flex-1 flex-col justify-between">
                              <div>
                                <div className="flex items-start justify-between gap-1.5">
                                  <button
                                    type="button"
                                    onClick={() => openSearchPreview(item)}
                                    className="line-clamp-1 text-left text-[12.5px] font-semibold text-ink hover:underline"
                                    title={`点击试读：${item.title}`}
                                  >
                                    {item.title}
                                  </button>
                                  <span className="shrink-0 rounded border border-line bg-app-surface px-1.5 py-0.5 text-[10px] text-ink-muted">
                                    {item.source_name.split('（')[0]}
                                  </span>
                                </div>
                                {item.author && (
                                  <div className="truncate text-[11.5px] text-ink-secondary">
                                    {item.author}
                                  </div>
                                )}
                                {item.summary && (
                                  <div className="mt-0.5 line-clamp-1 text-[11px] text-ink-muted">
                                    {item.summary}
                                  </div>
                                )}
                              </div>

                              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                                {item.existing_book_id ? (
                                  <button
                                    type="button"
                                    onClick={() => void openBookById(item.existing_book_id!)}
                                    className="inline-flex items-center gap-1 rounded border border-good/30 bg-good-soft px-2 py-0.5 text-[11px] font-medium text-good hover:opacity-90"
                                  >
                                    <CheckCircle2 className="h-3 w-3" />
                                    已在书架 · 阅读
                                  </button>
                                ) : (
                                  <>
                                    <button
                                      type="button"
                                      onClick={() => openSearchPreview(item)}
                                      className="inline-flex items-center gap-1 rounded bg-ink px-2 py-0.5 text-[11px] font-medium text-app-surface hover:opacity-90"
                                    >
                                      <BookOpen className="h-3 w-3" />
                                      试读
                                    </button>
                                    {item.downloads.slice(0, 3).map((dl) => (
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
                                        className="inline-flex items-center gap-1 rounded border border-line bg-app-surface px-2 py-0.5 text-[11px] font-medium uppercase text-ink hover:border-line-strong hover:bg-ink hover:text-app-surface"
                                      >
                                        <BookDown className="h-3 w-3" />
                                        {dl.format}
                                      </button>
                                    ))}
                                  </>
                                )}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ) : null}
              </div>
            )}
          </div>
          )}

          {/* 2. 本地电子书架（我的书架 Tab） */}
          {workspaceTab === 'shelf' && (
          <div className="rounded-xl border border-line bg-app-surface p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-line pb-3">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-[13px] font-semibold text-ink">
                  本地书架 ({total})
                </span>
                {[
                  { key: '', label: `全部 (${total})` },
                  { key: 'epub', label: `EPUB (${formats.epub ?? 0})` },
                  { key: 'pdf', label: `PDF (${formats.pdf ?? 0})` },
                  { key: 'txt', label: `TXT (${formats.txt ?? 0})` },
                  { key: 'md', label: `MD (${formats.md ?? 0})` },
                ].map((pill) => (
                  <button
                    key={pill.key || 'all'}
                    type="button"
                    onClick={() => setFormatFilter(pill.key)}
                    className={cn(
                      'rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors',
                      formatFilter === pill.key
                        ? 'bg-ink text-app-surface'
                        : 'bg-app-surface-2 text-ink-secondary hover:text-ink',
                    )}
                  >
                    {pill.label}
                  </button>
                ))}
              </div>

              <div className="flex items-center gap-2">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-ink-faint" />
                  <input
                    type="text"
                    value={localQuery}
                    onChange={(e) => setLocalQuery(e.target.value)}
                    placeholder="筛选本地书架..."
                    className="h-8 w-44 rounded-lg border border-line bg-app-surface-2 pl-8 pr-3 text-[12px] text-ink outline-none focus:border-line-strong"
                  />
                </div>
                <Select
                  value={readStatus}
                  onValueChange={(v) => setReadStatus(v as 'all' | 'unread' | 'reading' | 'finished')}
                >
                  <SelectTrigger className="h-8 w-[104px] bg-app-surface-2 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部状态</SelectItem>
                    <SelectItem value="unread">未读</SelectItem>
                    <SelectItem value="reading">在读</SelectItem>
                    <SelectItem value="finished">已读完</SelectItem>
                  </SelectContent>
                </Select>
                <Select
                  value={sort}
                  onValueChange={(v) => setSort(v as 'recent' | 'created' | 'title')}
                >
                  <SelectTrigger className="h-8 w-[108px] bg-app-surface-2 text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="recent">最近阅读</SelectItem>
                    <SelectItem value="created">最新添加</SelectItem>
                    <SelectItem value="title">按书名</SelectItem>
                  </SelectContent>
                </Select>
                <button
                  type="button"
                  onClick={() => {
                    void qc.invalidateQueries({ queryKey: ['ebooks'] })
                    void qc.invalidateQueries({ queryKey: ['ebookDownloads'] })
                  }}
                  disabled={isFetching}
                  title="刷新书架"
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink-secondary hover:bg-app-surface-3 hover:text-ink disabled:opacity-50"
                >
                  <RefreshCw className={cn('h-3.5 w-3.5', isFetching && 'animate-spin')} />
                  刷新
                </button>
              </div>
            </div>

            {isLoading ? (
              <div className="flex items-center justify-center py-16 text-[13px] text-ink-secondary">
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                正在加载书架...
              </div>
            ) : items.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-14 text-center">
                <BookOpen className="h-9 w-9 text-ink-faint" />
                <p className="mt-2.5 text-[13.5px] font-medium text-ink">
                  {localQuery.trim() ? `本地书架未找到「${localQuery.trim()}」` : '本地书架还是空的'}
                </p>
                <p className="mt-1 text-[12px] text-ink-muted">
                  将 EPUB / PDF / TXT / MD 文件拖到这里导入，或在上方搜索框输入书名直接全网检索下载。
                </p>
                {localQuery.trim() && (
                  <button
                    type="button"
                    onClick={() => {
                      const kw = localQuery.trim()
                      setSearchInput(kw)
                      triggerManualSearch(kw)
                    }}
                    className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-ink px-3.5 py-1.5 text-[12px] font-medium text-app-surface hover:opacity-90"
                  >
                    <Search className="h-3.5 w-3.5" />
                    去全网搜索《{localQuery.trim()}》
                  </button>
                )}
                {!localQuery.trim() && (
                  <button
                    type="button"
                    onClick={() => setWorkspaceTab('search')}
                    className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-ink px-3.5 py-1.5 text-[12px] font-medium text-app-surface hover:opacity-90"
                  >
                    <Search className="h-3.5 w-3.5" />
                    去全网搜书
                  </button>
                )}
              </div>
            ) : (
              <div className="mt-3.5 grid grid-cols-2 gap-3.5 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 2xl:grid-cols-6">
                {items.map((book) => {
                  const pct = Math.round(book.progress?.percent ?? 0)
                  const hasStarted =
                    pct > 0 ||
                    Boolean(
                      book.progress?.cfi ||
                        book.progress?.page ||
                        book.progress?.scroll_offset ||
                        book.last_read_at,
                    )
                  return (
                    <div
                      key={book.id}
                      className="group flex flex-col overflow-hidden rounded-lg border border-line bg-app-surface-2 transition-shadow hover:border-line-strong hover:shadow-sm"
                    >
                      <button
                        type="button"
                        onClick={() => setReadingBook(book)}
                        className="relative aspect-[3/4] w-full overflow-hidden bg-app-surface-3 text-left"
                      >
                        {book.has_cover ? (
                          <img
                            src={ebooksApi.coverUrl(book.id)}
                            alt={book.title}
                            className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                            loading="lazy"
                          />
                        ) : (
                          <div className="flex h-full w-full flex-col justify-between bg-gradient-to-br from-slate-800 via-slate-700 to-slate-900 p-3.5 text-white">
                            <span className="text-[10px] uppercase tracking-widest opacity-60">
                              {book.format}
                            </span>
                            <div className="line-clamp-4 text-[13px] font-semibold leading-snug">
                              {book.title}
                            </div>
                            <div className="truncate text-[11px] opacity-75">
                              {book.author || '未知作者'}
                            </div>
                          </div>
                        )}

                        <span
                          className={cn(
                            'absolute right-2 top-2 rounded-md px-1.5 py-0.5 text-[10px] font-medium shadow-sm backdrop-blur-sm',
                            pct >= 99
                              ? 'border border-good/30 bg-good-soft text-good'
                              : hasStarted
                                ? 'bg-ink/85 text-app-surface'
                                : 'border border-line bg-app-surface/90 text-ink-secondary',
                          )}
                        >
                          {pct >= 99 ? '已读完' : pct > 0 ? `在读 ${pct}%` : hasStarted ? '在读' : '未读'}
                        </span>

                        {pct > 0 && (
                          <div className="absolute inset-x-0 bottom-0 h-1 bg-black/25">
                            <div className="h-full bg-ink" style={{ width: `${pct}%` }} />
                          </div>
                        )}
                      </button>

                      <div className="flex flex-1 flex-col justify-between p-2.5">
                        <div>
                          <button
                            type="button"
                            onClick={() => setReadingBook(book)}
                            className="line-clamp-2 text-left text-[12.5px] font-semibold leading-snug text-ink hover:underline"
                            title={book.title}
                          >
                            {book.title}
                          </button>
                          <div className="mt-0.5 truncate text-[11px] text-ink-muted">
                            {book.author || '未知作者'}
                          </div>
                        </div>

                        <div className="mt-2 flex items-center justify-between border-t border-line pt-1.5 text-[11px] text-ink-faint">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={cn(
                                'rounded border px-1 py-0.2 text-[9.5px] font-semibold uppercase',
                                FORMAT_BADGE[book.format] || 'border-line bg-app-surface text-ink',
                              )}
                            >
                              {book.format}
                            </span>
                            <span>{pct > 0 ? `${pct}%` : formatSize(book.file_size)}</span>
                            {pct >= 99 && (
                              <span className="rounded bg-good-soft px-1 py-0.2 text-[9.5px] font-medium text-good">
                                已读完
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-1">
                            {(!book.has_cover || !book.author) && (
                              <button
                                type="button"
                                onClick={() => void handleEnrichBook(book.id)}
                                disabled={enrichingId === book.id}
                                title="联网补全封面与作者"
                                className="rounded p-1 text-ink-secondary hover:bg-app-surface-3 hover:text-ink disabled:opacity-50"
                              >
                                {enrichingId === book.id ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <Sparkles className="h-3.5 w-3.5" />
                                )}
                              </button>
                            )}
                            <a
                              href={ebooksApi.fileUrl(book.id, true)}
                              download
                              title="下载原文件"
                              className="rounded p-1 text-ink-secondary hover:bg-app-surface-3 hover:text-ink"
                            >
                              <Download className="h-3.5 w-3.5" />
                            </a>
                            <button
                              type="button"
                              onClick={() => {
                                if (window.confirm(`确定从书架移除《${book.title}》吗？`)) {
                                  deleteMutation.mutate(book.id)
                                }
                              }}
                              title="删除"
                              className="rounded p-1 text-ink-secondary hover:bg-app-surface-3 hover:text-bad"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
          )}
        </div>

        {/* 右栏：书源状态 + 下载队列 + 最近入库（对齐音乐内容右侧边栏） */}
        <aside className="flex flex-col gap-4">
          {/* 开放书源卡片 */}
          <div className="rounded-xl border border-line bg-app-surface">
            <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
              <span className="text-[13px] font-semibold text-ink">开放书源</span>
              <button
                type="button"
                onClick={() => {
                  setModalTab('opds')
                  setModalOpen(true)
                }}
                className="inline-flex items-center gap-1 text-[11.5px] text-ink-secondary hover:text-ink"
              >
                <Plus className="h-3 w-3" />
                管理 / 添加
              </button>
            </div>
            <div className="divide-y divide-line px-3.5">
              {sources.map((src) => (
                <div key={src.id} className="flex items-center justify-between py-2 text-[12px]">
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={cn(
                        'h-1.5 w-1.5 shrink-0 rounded-full',
                        SOURCE_DOT[src.id] || 'bg-ink-muted',
                      )}
                    />
                    <span className="truncate text-ink">{src.name.split('（')[0]}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setModalTab('opds')
                      setModalOpen(true)
                    }}
                    className="shrink-0 rounded border border-line bg-app-surface-2 px-2 py-0.5 text-[11px] text-ink-secondary hover:border-line-strong hover:text-ink"
                  >
                    浏览
                  </button>
                </div>
              ))}
            </div>
          </div>

          {/* 下载队列卡片 */}
          <div className="rounded-xl border border-line bg-app-surface">
            <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
              <span className="text-[13px] font-semibold text-ink">下载队列</span>
              <span className="text-[11px] text-ink-muted">
                {activeDownloads.length > 0 ? `${activeDownloads.length} 进行中` : '空闲'}
              </span>
            </div>
            <div className="p-3">
              {downloads.filter((d) => d.status !== 'completed').length === 0 ? (
                <div className="py-5 text-center text-[12px] text-ink-muted">
                  队列空闲，搜索到电子书后点击格式按钮即可加入下载
                </div>
              ) : (
                <div className="space-y-2">
                  {downloads
                    .filter((d) => d.status !== 'completed')
                    .slice(0, 6)
                    .map((task) => {
                      const pct =
                        task.total_bytes > 0
                          ? Math.min(100, Math.round((task.downloaded_bytes / task.total_bytes) * 100))
                          : 0
                      return (
                        <div
                          key={task.id}
                          className="rounded-lg border border-line bg-app-surface-2 px-2.5 py-2"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-[12px] font-medium text-ink">
                              {task.title || task.url}
                            </span>
                            <div className="flex shrink-0 items-center gap-1">
                              {task.status === 'failed' && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    void ebooksApi.retryDownload(task.id).then(() => {
                                      qc.invalidateQueries({ queryKey: ['ebookDownloads'] })
                                    })
                                  }
                                  title="重试"
                                  className="rounded p-0.5 text-ink-secondary hover:text-ink"
                                >
                                  <RefreshCw className="h-3 w-3" />
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() =>
                                  void ebooksApi.deleteDownload(task.id).then(() => {
                                    qc.invalidateQueries({ queryKey: ['ebookDownloads'] })
                                  })
                                }
                                title="移除"
                                className="rounded p-0.5 text-ink-secondary hover:text-bad"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            </div>
                          </div>
                          <div className="mt-1 flex items-center gap-1.5 text-[11px] text-ink-muted">
                            {task.status === 'failed' ? (
                              <>
                                <AlertCircle className="h-3 w-3 shrink-0 text-bad" />
                                <span className="truncate text-bad">{task.error || '下载失败'}</span>
                              </>
                            ) : (
                              <>
                                <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
                                <span>
                                  {task.total_bytes > 0
                                    ? `${pct}% (${formatSize(task.downloaded_bytes)})`
                                    : formatSize(task.downloaded_bytes)}
                                </span>
                              </>
                            )}
                          </div>
                        </div>
                      )
                    })}
                </div>
              )}
            </div>
          </div>

          {/* 最近入库卡片 */}
          <div className="rounded-xl border border-line bg-app-surface">
            <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
              <span className="text-[13px] font-semibold text-ink">最近完成</span>
              <span className="text-[11px] text-ink-muted">{completedDownloads.length}</span>
            </div>
            <div className="p-3">
              {completedDownloads.length === 0 ? (
                <div className="py-5 text-center text-[12px] text-ink-muted">还没有下载完成的电子书</div>
              ) : (
                <div className="space-y-1.5">
                  {completedDownloads.map((task) => (
                    <div
                      key={task.id}
                      className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-2.5 py-1.5"
                    >
                      <span className="truncate text-[12px] text-ink" title={task.title}>
                        {task.title || task.url}
                      </span>
                      {task.book_id && (
                        <button
                          type="button"
                          onClick={() => void openBookById(task.book_id!)}
                          className="shrink-0 rounded border border-line bg-app-surface px-2 py-0.5 text-[11px] font-medium text-ink hover:bg-ink hover:text-app-surface"
                        >
                          阅读
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </aside>
        </div>
      </div>

      {modalOpen && (
        <EbookDownloadModal
          open={modalOpen}
          initialTab={modalTab}
          initialQuery={searchInput.trim()}
          onClose={() => setModalOpen(false)}
          onBookReady={openBookById}
        />
      )}

      {(readingBook || previewTarget) && (
        <EbookReaderModal
          book={readingBook}
          preview={previewTarget}
          onGoVoices={onGoVoices}
          onSwitchPreview={(dl) => {
            if (!previewTarget) return
            setPreviewTarget({
              ...previewTarget,
              format: dl.format as EbookFormat,
              url: dl.url,
            })
          }}
          onDownloadPreview={
            previewTarget
              ? () => {
                  downloadMutation.mutate({
                    url: previewTarget.url,
                    title: previewTarget.title,
                    author: previewTarget.author,
                    cover_url: previewTarget.cover_url,
                    source_type: 'opds',
                  })
                }
              : undefined
          }
          onClose={() => {
            setReadingBook(null)
            setPreviewTarget(null)
            qc.invalidateQueries({ queryKey: ['ebooks'] })
          }}
        />
      )}
    </div>
  )
}
