import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Check, Download, ExternalLink, Loader2, Play, Search, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { API_BASE, crawlerApi, type SearchPreviewCandidate } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { platformColor } from '@/lib/platforms'
import { cn } from '@/lib/utils'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CrawlerConfig } from '@/types/crawler'

const PREVIEW_PAGE = 20
const CAP_OPTIONS = [20, 40, 60]
const MAX_CAP = 100

function formatDuration(ms: number): string {
  if (!ms || ms <= 0) return ''
  const total = Math.round(ms / 1000)
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${minutes}:${String(seconds).padStart(2, '0')}`
}

function buildSearchPreviewConfig(
  platform: string,
  keywords: string[],
  cap: number,
): CrawlerConfig {
  const { config, platformInputs } = useCrawlerStore.getState()
  const saved = platformInputs[platform]
  return {
    ...config,
    platform,
    crawler_type: 'search',
    preview_only: true,
    keywords: keywords.join(','),
    specified_ids: '',
    creator_ids: '',
    creator_scope: 'latest',
    creator_resume: 'none',
    creator_boundary: 0,
    creator_boundary_id: '',
    creator_totals: {},
    creator_skip_collected: false,
    account_id: saved?.account_id ?? config.account_id ?? '',
    login_type: saved?.login_type ?? config.login_type,
    headless: 'auto',
    start_page: 1,
    save_option: saved?.save_option ?? config.save_option,
    cookies: saved?.cookies ?? '',
    enable_media: false,
    enable_comments: false,
    enable_sub_comments: false,
    max_notes_count: Math.min(MAX_CAP, Math.max(1, cap)),
    max_comments_count: null,
  }
}

interface SearchPreviewPanelProps {
  platform: string
  configured: boolean
  disabled: boolean
  onGoPlatformConfig?: (platform?: string) => void
  onSelectionChange?: (count: number) => void
}

export function SearchPreviewPanel({
  platform,
  configured,
  disabled,
  onGoPlatformConfig,
  onSelectionChange,
}: SearchPreviewPanelProps) {
  const { t } = useTranslation('config')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()

  const configKeywords = useCrawlerStore((state) => state.config.keywords)
  const [keywords, setKeywords] = useState<string[]>(() =>
    configKeywords
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean),
  )
  const [keywordInput, setKeywordInput] = useState('')
  const [cap, setCap] = useState(60)
  const [customCap, setCustomCap] = useState('')
  const [customOpen, setCustomOpen] = useState(false)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [visible, setVisible] = useState(PREVIEW_PAGE)
  const [playItem, setPlayItem] = useState<SearchPreviewCandidate | null>(null)
  const [playFailed, setPlayFailed] = useState(false)
  const [proxyFailed, setProxyFailed] = useState(false)
  const [enableMedia, setEnableMedia] = useState(true)
  const [enableComments, setEnableComments] = useState(true)
  const [collectRunId, setCollectRunId] = useState<string | null>(null)
  const [kindFilter, setKindFilter] = useState<'all' | 'video' | 'gallery'>('all')
  const [minLikes, setMinLikes] = useState<string>('0')
  const [sortBy, setSortBy] = useState<'default' | 'likes' | 'duration' | 'uncollected'>('default')
  const [textFilter, setTextFilter] = useState('')

  const run = useCrawlerStore((state) => state.runs[platform])
  const supported = platform === 'dy'
  const running = disabled
  const runningPreview = running && run?.crawlerType === 'search'
  const collecting =
    Boolean(collectRunId) && running && !runningPreview && run?.progress?.run_id === collectRunId

  const previewQuery = useQuery({
    queryKey: ['crawler', 'search-preview', platform],
    queryFn: async () => {
      const { data } = await crawlerApi.getSearchPreview(platform)
      return data
    },
    enabled: supported,
    refetchInterval: runningPreview || collecting ? 1500 : false,
  })
  const preview = previewQuery.data
  const candidates = useMemo<SearchPreviewCandidate[]>(
    () => preview?.candidates ?? [],
    [preview],
  )

  // 新一轮预览落盘时清空上一轮的勾选与「已经加载到第几屏」
  const candidateSignature = candidates.map((item) => item.aweme_id).join(',')
  useEffect(() => {
    setVisible(PREVIEW_PAGE)
    setPicked(new Set())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview?.run_id, candidateSignature])

  useEffect(() => {
    onSelectionChange?.(picked.size)
  }, [picked, onSelectionChange])

  // 预览跑完（running → false）时补拉一次，避免最后一次轮询早于候选文件落盘
  const wasRunning = useRef(runningPreview)
  useEffect(() => {
    if (wasRunning.current && !runningPreview) {
      void queryClient.invalidateQueries({ queryKey: ['crawler', 'search-preview', platform] })
    }
    wasRunning.current = runningPreview
  }, [runningPreview, platform, queryClient])

  const collectDoneRef = useRef(collecting)
  useEffect(() => {
    if (collectDoneRef.current && !collecting) {
      setCollectRunId(null)
      void queryClient.invalidateQueries({ queryKey: ['crawler', 'search-preview', platform] })
    }
    collectDoneRef.current = collecting
  }, [collecting, platform, queryClient])

  const invalidateRunState = () => {
    void queryClient.invalidateQueries({ queryKey: ['crawlerStatus'] })
    void queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
    void queryClient.invalidateQueries({ queryKey: ['crawler', 'search-preview'] })
  }

  const addKeyword = () => {
    const value = keywordInput.trim()
    if (!value) return
    if (!keywords.includes(value)) {
      setKeywords((current) => [...current, value])
    }
    setKeywordInput('')
  }

  // 草稿还没回车 / 失焦时也纳入可搜索范围：避免「打完字按钮还是灰的」
  const effectiveKeywords = useMemo(() => {
    const list = [...keywords]
    const draft = keywordInput.trim()
    if (draft && !list.includes(draft)) list.push(draft)
    return list
  }, [keywords, keywordInput])

  const searchMutation = useMutation({
    mutationFn: async () => {
      if (!effectiveKeywords.length) throw new Error(t('searchPreview.keywordRequired'))
      return crawlerApi.start(buildSearchPreviewConfig(platform, effectiveKeywords, cap))
    },
    onSuccess: () => {
      toast.success(t('searchPreview.searchStarted', { count: cap }))
      invalidateRunState()
    },
    onError: (error: Error) => {
      toast.error(t('searchPreview.searchFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const collectMutation = useMutation({
    mutationFn: async () => {
      const ids = Array.from(picked)
      return crawlerApi.collectSearch({
        platform,
        run_id: preview?.run_id ?? '',
        aweme_ids: ids,
        enable_media: enableMedia,
        enable_comments: enableComments,
        enable_sub_comments: false,
      })
    },
    onSuccess: (response) => {
      setCollectRunId(response.data.run_id || null)
      toast.success(t('searchPreview.collectStarted', { count: picked.size }))
      invalidateRunState()
    },
    onError: (error: Error) => {
      toast.error(t('searchPreview.collectFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const stopMutation = useMutation({
    mutationFn: () => crawlerApi.stop(platform),
    onSuccess: () => {
      toast.success(t('searchPreview.stopped'))
      invalidateRunState()
    },
    onError: (error: Error) => {
      toast.error(getApiErrorMessage(error))
    },
  })

  const filteredCandidates = useMemo(() => {
    const min = Number(minLikes) || 0
    const q = textFilter.trim().toLowerCase()
    const list = candidates.filter((item) => {
      if (kindFilter !== 'all' && item.kind !== kindFilter) return false
      if (min > 0 && (item.liked_count || 0) < min) return false
      if (q) {
        const hay = `${item.title || ''} ${item.author || ''}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
    if (sortBy === 'likes') {
      return [...list].sort((a, b) => (b.liked_count || 0) - (a.liked_count || 0))
    }
    if (sortBy === 'duration') {
      return [...list].sort((a, b) => (b.duration_ms || 0) - (a.duration_ms || 0))
    }
    if (sortBy === 'uncollected') {
      return [...list].sort((a, b) => Number(a.collected) - Number(b.collected))
    }
    return list
  }, [candidates, kindFilter, minLikes, sortBy, textFilter])

  const selectable = candidates.filter((item) => !item.collected)
  const selectedIds = selectable
    .filter((item) => picked.has(item.aweme_id))
    .map((item) => item.aweme_id)
  const shown = filteredCandidates.slice(0, visible)
  const allShownPicked =
    shown.length > 0 &&
    shown.every((item) => item.collected || picked.has(item.aweme_id))

  const toggleOne = (id: string) => {
    setPicked((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleAllShown = () => {
    setPicked((current) => {
      const next = new Set(current)
      if (allShownPicked) {
        shown.forEach((item) => next.delete(item.aweme_id))
      } else {
        shown.forEach((item) => {
          if (!item.collected) next.add(item.aweme_id)
        })
      }
      return next
    })
  }

  const applyCap = (value: number) => {
    setCap(Math.min(MAX_CAP, Math.max(1, value)))
  }

  const confirmCustomCap = () => {
    const value = Number(customCap)
    if (!value || value < 1 || value > MAX_CAP) {
      toast.error(t('searchPreview.capInvalid', { max: MAX_CAP }))
      return
    }
    applyCap(value)
    setCustomOpen(false)
  }

  const progress = preview?.running ? preview.progress : null
  const meta = preview?.finished_at
    ? t('searchPreview.lastRunLabel', {
        count: preview.totals.fetched,
        time: new Date(preview.finished_at).toLocaleTimeString('zh-CN', {
          hour: '2-digit',
          minute: '2-digit',
        }),
      })
    : ''

  return (
    <div className="flex min-w-0 flex-col">
      {!supported && (
        <div className="m-4 rounded-lg border border-line bg-app-surface-2 px-4 py-6 text-center text-[12px] text-ink-muted">
          {t('searchPreview.unsupported')}
        </div>
      )}

      {supported && (
        <>
          <div className="border-b border-line-soft px-4 py-3.5 sm:px-5">
            {!configured && (
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/25 bg-warn-soft px-3 py-2 text-[11.5px] text-warn">
                <span>{t('searchPreview.loginRequired', { platform: tc(`platform.${platform}`) })}</span>
                {onGoPlatformConfig && (
                  <button
                    type="button"
                    className="shrink-0 font-semibold underline underline-offset-2"
                    onClick={() => onGoPlatformConfig(platform)}
                  >
                    {t('searchPreview.goLogin')}
                  </button>
                )}
              </div>
            )}
            <div className="flex items-start gap-2.5">
              <div
                className={cn(
                  'flex min-h-[42px] flex-1 flex-wrap items-center gap-1.5 rounded-lg border border-line-strong bg-app-surface px-2.5 py-1.5',
                  'focus-within:border-line-strong focus-within:ring-2 focus-within:ring-ink/5',
                )}
              >
                {keywords.map((keyword) => (
                  <span
                    key={keyword}
                    className="inline-flex items-center gap-1 rounded-md bg-app-surface-3 py-1 pl-2 pr-1 text-[11.5px] text-ink"
                  >
                    {keyword}
                    <button
                      type="button"
                      aria-label={t('searchPreview.removeKeyword')}
                      className="rounded p-0.5 text-ink-muted hover:bg-ink/5 hover:text-ink"
                      onClick={() =>
                        setKeywords((current) => current.filter((item) => item !== keyword))
                      }
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
                <input
                  value={keywordInput}
                  onChange={(event) => setKeywordInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault()
                      addKeyword()
                    }
                  }}
                  onBlur={addKeyword}
                  placeholder={t('searchPreview.keywordPlaceholder')}
                  className="min-w-[120px] flex-1 bg-transparent py-1 text-[12px] outline-none placeholder:text-ink-faint"
                />
              </div>
              <Button
                className="h-[38px] shrink-0 px-3.5"
                disabled={
                  !configured ||
                  running ||
                  searchMutation.isPending ||
                  effectiveKeywords.length === 0
                }
                onClick={() => {
                  addKeyword()
                  searchMutation.mutate()
                }}
              >
                {runningPreview || searchMutation.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Search className="h-3.5 w-3.5" />
                )}
                {runningPreview ? t('searchPreview.searching') : t('searchPreview.search')}
              </Button>
            </div>

            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-[11.5px]">
              <span className="text-ink-secondary">{t('searchPreview.capLabel')}</span>
              <div className="inline-flex rounded-lg border border-line bg-app-surface p-0.5">
                {CAP_OPTIONS.map((value) => (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={cap === value}
                    disabled={runningPreview}
                    onClick={() => applyCap(value)}
                    className={cn(
                      'h-6 rounded-md px-2.5 text-[11.5px] transition-colors',
                      cap === value
                        ? 'bg-app-surface-3 font-medium text-ink'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {value}
                  </button>
                ))}
                {customOpen ? (
                  <span className="inline-flex items-center gap-1 px-1">
                    <input
                      autoFocus
                      value={customCap}
                      inputMode="numeric"
                      onChange={(event) => setCustomCap(event.target.value.replace(/\D/g, ''))}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') confirmCustomCap()
                      }}
                      onBlur={() => {
                        if (customCap) confirmCustomCap()
                        else setCustomOpen(false)
                      }}
                      className="h-6 w-10 rounded-md border border-line-strong px-1 text-center text-[11px] outline-none"
                    />
                  </span>
                ) : (
                  <button
                    type="button"
                    disabled={runningPreview}
                    onClick={() => {
                      setCustomCap(String(cap))
                      setCustomOpen(true)
                    }}
                    className={cn(
                      'h-6 rounded-md px-2.5 text-[11.5px] transition-colors',
                      ![20, 40, 60].includes(cap)
                        ? 'bg-app-surface-3 font-medium text-ink'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {t('searchPreview.capCustom')}
                  </button>
                )}
              </div>
              <span className="text-ink-faint">
                {t('searchPreview.capHint', { max: MAX_CAP })}
              </span>
              {meta && <span className="ml-auto text-ink-faint">{meta}</span>}
            </div>

            {progress && (
              <div className="mt-3">
                <div className="flex items-center justify-between text-[11.5px] text-ink-secondary">
                  <span>
                    {t('searchPreview.fetchProgress', {
                      done: progress.fetched,
                      total: progress.target || cap,
                    })}
                  </span>
                  <button
                    type="button"
                    className="text-[11.5px] text-ink-muted underline-offset-2 hover:text-ink hover:underline"
                    onClick={() => stopMutation.mutate()}
                  >
                    {t('searchPreview.stop')}
                  </button>
                </div>
                <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-app-surface-3">
                  <i
                    className="block h-full rounded-full bg-info transition-[width] duration-300"
                    style={{
                      width: `${
                        (progress.target || cap) > 0
                          ? Math.min(100, (progress.fetched / (progress.target || cap)) * 100)
                          : 0
                      }%`,
                    }}
                  />
                </div>
                <div className="mt-1.5 text-[11px] text-ink-faint">
                  {t('searchPreview.fetchNote')}
                </div>
              </div>
            )}
          </div>
          {candidates.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 border-b border-line-soft bg-app-surface-2 px-4 py-2 text-[11px] sm:px-5">
              <input
                value={textFilter}
                onChange={(e) => setTextFilter(e.target.value)}
                placeholder="筛选标题 / 作者…"
                className="h-7 w-36 rounded-md border border-line bg-app-surface px-2 text-[11.5px] text-ink outline-none placeholder:text-ink-faint"
              />
              <Select
                value={kindFilter}
                onValueChange={(v) => setKindFilter(v as 'all' | 'video' | 'gallery')}
              >
                <SelectTrigger className="h-7 w-[92px] border-line bg-app-surface text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部类型</SelectItem>
                  <SelectItem value="video">仅视频</SelectItem>
                  <SelectItem value="gallery">仅图文</SelectItem>
                </SelectContent>
              </Select>
              <Select value={minLikes} onValueChange={setMinLikes}>
                <SelectTrigger className="h-7 w-[104px] border-line bg-app-surface text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="0">不限点赞</SelectItem>
                  <SelectItem value="100">点赞 ≥ 100</SelectItem>
                  <SelectItem value="1000">点赞 ≥ 1千</SelectItem>
                  <SelectItem value="10000">点赞 ≥ 1万</SelectItem>
                </SelectContent>
              </Select>
              <Select
                value={sortBy}
                onValueChange={(v) =>
                  setSortBy(v as 'default' | 'likes' | 'duration' | 'uncollected')
                }
              >
                <SelectTrigger className="h-7 w-[104px] border-line bg-app-surface text-[11.5px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="default">默认排序</SelectItem>
                  <SelectItem value="likes">点赞最高</SelectItem>
                  <SelectItem value="duration">时长最长</SelectItem>
                  <SelectItem value="uncollected">未采优先</SelectItem>
                </SelectContent>
              </Select>
              <span className="ml-auto num text-[11px] text-ink-faint">
                匹配 {filteredCandidates.length} / {candidates.length}
              </span>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-line-soft bg-app-surface px-4 py-2.5 sm:px-5">
            <span className="text-[11.5px] text-ink-secondary">
              {t('searchPreview.selected', { count: selectedIds.length })}
            </span>
            {selectedIds.length > 0 && (
              <span className="text-[10.5px] text-ink-faint">
                {t('searchPreview.estimate', {
                  count: Math.round(
                    candidates
                      .filter((item) => picked.has(item.aweme_id))
                      .reduce((sum, item) => sum + (item.duration_ms || 0) / 1000, 0) / 60,
                  ),
                })}
              </span>
            )}
            <div className="ml-auto flex flex-wrap items-center gap-3">
              <label className="inline-flex items-center gap-1 text-[11px] text-ink-secondary">
                <input
                  type="checkbox"
                  className="h-3.5 w-3.5 accent-ink"
                  checked={enableMedia}
                  onChange={(event) => setEnableMedia(event.target.checked)}
                />
                {t('searchPreview.media')}
              </label>
              <label className="inline-flex items-center gap-1 text-[11px] text-ink-secondary">
                <input
                  type="checkbox"
                  className="h-3.5 w-3.5 accent-ink"
                  checked={enableComments}
                  onChange={(event) => setEnableComments(event.target.checked)}
                />
                {t('searchPreview.comments')}
              </label>
              <Button
                className="h-8 px-3 text-[11.5px]"
                disabled={
                  selectedIds.length === 0 || running || collectMutation.isPending
                }
                onClick={() => collectMutation.mutate()}
              >
                {collecting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                {collecting
                  ? t('searchPreview.collecting')
                  : selectedIds.length > 0
                    ? t('searchPreview.collectCount', { count: selectedIds.length })
                    : t('searchPreview.collect')}
              </Button>
            </div>
          </div>
          <div className="flex items-center gap-2 border-b border-line-soft px-4 py-2.5 sm:px-5">
            <span className="text-[12px] font-medium text-ink">{t('searchPreview.results')}</span>
            <span className="text-[11px] text-ink-muted">
              {preview
                ? t('searchPreview.resultCount', {
                    loaded: shown.length,
                    total: candidates.length,
                  })
                : ''}
            </span>
            {candidates.length > 0 && (
              <div className="ml-auto flex items-center gap-1">
                <button
                  type="button"
                  className="rounded px-1.5 py-0.5 text-[11px] text-ink-secondary hover:bg-ink/5"
                  onClick={toggleAllShown}
                >
                  {allShownPicked ? t('searchPreview.unpickAll') : t('searchPreview.pickAll')}
                </button>
                <button
                  type="button"
                  className="rounded px-1.5 py-0.5 text-[11px] text-ink-muted hover:bg-ink/5"
                  onClick={() => setPicked(new Set())}
                >
                  {t('searchPreview.clear')}
                </button>
              </div>
            )}
          </div>
          <div className="min-h-[280px] px-4 pb-3 pt-3 sm:px-5">
            {candidates.length === 0 ? (
              <div className="flex min-h-[240px] flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-line text-center text-[12px] text-ink-faint">
                <Search className="h-6 w-6 text-ink-faint" />
                <span>
                  {preview?.finished_at
                    ? t('searchPreview.emptyResult')
                    : t('searchPreview.emptyHint')}
                </span>
              </div>
            ) : (
              <>
                <div className="grid grid-cols-3 gap-2.5 lg:grid-cols-4">
                  {shown.map((item) => {
                    const isPicked = picked.has(item.aweme_id)
                    const duration = formatDuration(item.duration_ms)
                    return (
                      <article
                        key={item.aweme_id}
                        className={cn(
                          'group relative min-w-0 cursor-pointer overflow-hidden rounded-lg border bg-app-surface transition-all',
                          isPicked
                            ? 'border-ink shadow-[0_0_0_2px_rgba(28,28,26,0.12)]'
                            : 'border-line hover:border-line-strong',
                        )}
                        onClick={() => {
                          setPlayItem(item)
                          setPlayFailed(false)
                          setProxyFailed(false)
                        }}
                      >
                        <div className="relative aspect-[3/4] overflow-hidden bg-app-surface-3">
                          {item.cover ? (
                            <img
                              src={item.cover}
                              alt=""
                              referrerPolicy="no-referrer"
                              className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                            />
                          ) : (
                            <div
                              className="flex h-full w-full items-center justify-center"
                              style={{
                                background: `linear-gradient(135deg, ${platformColor(platform)}d9, ${platformColor(platform)}59)`,
                              }}
                            >
                              <Play className="h-5 w-5 text-white/90" />
                            </div>
                          )}
                          <label
                            className={cn(
                              'absolute left-1.5 top-1.5 flex h-[22px] w-[22px] cursor-pointer items-center justify-center rounded-md border transition-colors',
                              isPicked
                                ? 'border-ink bg-ink'
                                : 'border-white/80 bg-black/25 hover:bg-black/40',
                            )}
                            onClick={(event) => event.stopPropagation()}
                            title={t('searchPreview.pickHint')}
                          >
                            <input
                              type="checkbox"
                              className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                              checked={isPicked}
                              disabled={item.collected || collecting}
                              onChange={() => toggleOne(item.aweme_id)}
                            />
                            <Check
                              className={cn(
                                'h-3 w-3 text-white transition-opacity',
                                isPicked ? 'opacity-100' : 'opacity-0',
                              )}
                            />
                          </label>
                          {item.kind === 'video' && (
                            <span className="pointer-events-none absolute inset-0 flex items-center justify-center opacity-0 transition-opacity group-hover:opacity-100">
                              <span className="flex h-9 w-9 items-center justify-center rounded-full bg-white/90 shadow">
                                <Play className="h-3.5 w-3.5 fill-ink text-ink" />
                              </span>
                            </span>
                          )}
                          {item.collected && (
                            <span className="absolute right-1.5 top-1.5 rounded bg-good px-1.5 py-0.5 text-[10px] font-medium text-white">
                              {t('searchPreview.collectedBadge')}
                            </span>
                          )}
                          {item.kind === 'gallery' && (
                            <span className="absolute bottom-1.5 left-1.5 rounded bg-white/90 px-1 text-[10px] font-medium text-ink">
                              {t('searchPreview.galleryBadge')}
                            </span>
                          )}
                          {item.kind === 'video' && duration && (
                            <span className="absolute bottom-1.5 right-1.5 rounded bg-black/60 px-1 text-[10px] text-white">
                              {duration}
                            </span>
                          )}
                        </div>
                        <div className="px-2 py-1.5">
                          <p className="line-clamp-2 min-h-[31px] text-[11.5px] leading-[1.4] text-ink group-hover:text-info">
                            {item.title || '—'}
                          </p>
                          <p className="mt-0.5 flex items-center gap-1 truncate text-[10.5px] text-ink-faint">
                            <span className="truncate">{item.author || tc(`platform.${platform}`)}</span>
                            {item.liked_count > 0 && (
                              <span className="ml-auto shrink-0">
                                ♥ {t('searchPreview.likes', { count: item.liked_count })}
                              </span>
                            )}
                          </p>
                        </div>
                      </article>
                    )
                  })}
                </div>
                {visible < candidates.length && (
                  <div className="mt-3 flex justify-center">
                    <Button
                      variant="outline"
                      className="h-8 px-3 text-[11.5px]"
                      onClick={() => setVisible((current) => current + PREVIEW_PAGE)}
                    >
                      {t('searchPreview.loadMore', {
                        count: Math.min(PREVIEW_PAGE, candidates.length - visible),
                      })}
                    </Button>
                  </div>
                )}
              </>
            )}
          </div>
        </>
      )}

      {playItem && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-6 backdrop-blur-sm"
          onClick={() => setPlayItem(null)}
        >
          <div
            className="grid w-full max-w-4xl overflow-hidden rounded-xl bg-app-surface shadow-2xl md:grid-cols-[1.25fr_1fr]"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="relative min-h-[320px] bg-black">
              {playItem.play_url && !playFailed ? (
                <video
                  key={playItem.aweme_id}
                  src={
                    proxyFailed || !preview?.run_id
                      ? playItem.play_url
                      : `${API_BASE}/crawler/search/media?platform=${encodeURIComponent(
                          platform,
                        )}&run_id=${encodeURIComponent(preview.run_id)}&aweme_id=${encodeURIComponent(
                          playItem.aweme_id,
                        )}`
                  }
                  poster={playItem.cover}
                  controls
                  autoPlay
                  playsInline
                  className="h-full w-full object-contain"
                  onError={() => {
                    // 先退回直链再判定失败：代理失败可能是上游签名地址已失效
                    if (!proxyFailed) setProxyFailed(true)
                    else setPlayFailed(true)
                  }}
                />
              ) : (
                <>
                  {playItem.cover && (
                    <img
                      src={playItem.cover}
                      alt=""
                      referrerPolicy="no-referrer"
                      className="h-full w-full object-cover opacity-90"
                    />
                  )}
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/35 px-4 text-center text-[11.5px] text-white">
                    <Play className="h-7 w-7" />
                    {t('searchPreview.playFailed')}
                  </div>
                </>
              )}
            </div>
            <div className="flex flex-col p-4">
              <div className="flex items-start gap-2">
                <h3 className="min-w-0 flex-1 text-[14px] font-semibold leading-6 text-ink">
                  {playItem.title || '—'}
                </h3>
                <button
                  type="button"
                  aria-label={t('searchPreview.close')}
                  className="rounded p-1 text-ink-muted hover:bg-ink/5 hover:text-ink"
                  onClick={() => setPlayItem(null)}
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <p className="mt-1 text-[11.5px] text-ink-muted">
                {playItem.author}
                {playItem.liked_count > 0
                  ? ` · ${t('searchPreview.likes', { count: playItem.liked_count })}`
                  : ''}
                {playItem.duration_ms > 0 ? ` · ${formatDuration(playItem.duration_ms)}` : ''}
              </p>
              <p className="mt-3 rounded-lg border border-line-soft bg-app-surface-2 px-3 py-2 text-[11px] leading-5 text-ink-muted">
                {t('searchPreview.playNote')}
              </p>
              <div className="mt-auto flex gap-2 pt-4">
                {playItem.url && (
                  <Button
                    variant="outline"
                    className="h-8 flex-1 text-[11.5px]"
                    onClick={() => window.open(playItem.url, '_blank', 'noreferrer')}
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    {t('searchPreview.openOnPlatform')}
                  </Button>
                )}
                <Button
                  className="h-8 flex-1 text-[11.5px]"
                  disabled={playItem.collected}
                  onClick={() => {
                    toggleOne(playItem.aweme_id)
                    setPlayItem(null)
                  }}
                >
                  {picked.has(playItem.aweme_id)
                    ? t('searchPreview.unpickThis')
                    : t('searchPreview.pickThis')}
                </Button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
