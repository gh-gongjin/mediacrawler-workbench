import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  Archive,
  CheckSquare,
  ChevronRight,
  Compass,
  Download,
  FileText,
  Globe,
  ListChecks,
  Loader2,
  RotateCw,
  Save,
  Square,
  Trash2,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { MarkdownContent } from '@/components/ui/markdown-content'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { contentApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatNumber, formatRecordDate } from '@/lib/format'
import { useDownloadParseStore } from '@/store/downloadStore'
import type {
  ContentBatchSaveResponse,
  ContentDiscoverResponse,
  ContentExtractResult,
  ContentSavedDetail,
} from '@/types/download'

type RenderMode = 'auto' | 'always' | 'never'
type InputMode = 'single' | 'batch'

type Preview =
  | { kind: 'fresh'; data: ContentExtractResult }
  | { kind: 'saved'; data: ContentSavedDetail }

export function ContentExtractPage({ onGoLibrary }: { onGoLibrary: () => void }) {
  const { t, i18n } = useTranslation('download')
  const locale = i18n.language
  const queryClient = useQueryClient()
  const url = useDownloadParseStore((state) => state.webContentUrl)
  const setUrl = useDownloadParseStore((state) => state.setWebContentUrl)
  const [inputMode, setInputMode] = useState<InputMode>('single')
  const [renderMode, setRenderMode] = useState<RenderMode>('auto')
  const [batchText, setBatchText] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [savedArticleId, setSavedArticleId] = useState<string | null>(null)
  const [discovered, setDiscovered] = useState<ContentDiscoverResponse | null>(null)
  const [selectedUrls, setSelectedUrls] = useState<string[]>([])
  const [onlySamePath, setOnlySamePath] = useState(true)
  const [batchResult, setBatchResult] = useState<ContentBatchSaveResponse | null>(null)

  const recent = useQuery({
    queryKey: ['contentRecent'],
    queryFn: async () => (await contentApi.recent(6)).data,
    staleTime: 30_000,
  })

  const extract = useMutation({
    mutationFn: async (params: { target: string; force?: boolean }) => {
      const { data } = await contentApi.extract(params.target, {
        render_js: renderMode,
        force: params.force,
      })
      return data
    },
    onSuccess: (data) => {
      setSavedArticleId(null)
      setDiscovered(null)
      setBatchResult(null)
      setPreview({ kind: 'fresh', data })
    },
    onError: (error) =>
      toast.error(t('content.extractFailed'), { description: getApiErrorMessage(error) }),
  })

  const save = useMutation({
    mutationFn: async (target: string) => {
      const { data } = await contentApi.save(target, { render_js: renderMode })
      return data
    },
    onSuccess: (data) => {
      setSavedArticleId(data.article_id)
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

  const discover = useMutation({
    mutationFn: async (target: string) => {
      const { data } = await contentApi.discover(target, { render_js: renderMode })
      return data
    },
    onSuccess: (data) => {
      setPreview(null)
      setBatchResult(null)
      setDiscovered(data)
      const initial = data.items
        .filter((item) => (onlySamePath ? item.same_host : true))
        .slice(0, 20)
        .map((item) => item.url)
      setSelectedUrls(initial)
      if (data.items.length === 0) {
        toast.info('未在该页面发现可提取的文章链接')
      }
    },
    onError: (error) =>
      toast.error('目录嗅探失败', { description: getApiErrorMessage(error) }),
  })

  const batchSave = useMutation({
    mutationFn: async (urls: string[]) => {
      const { data } = await contentApi.batchSave(urls, { render_js: renderMode })
      return data
    },
    onSuccess: (data) => {
      setBatchResult(data)
      void queryClient.invalidateQueries({ queryKey: ['contentRecent'] })
      void queryClient.invalidateQueries({ queryKey: ['contentSavedTotal'] })
      void queryClient.invalidateQueries({ queryKey: ['contentSavedList'] })
      toast.success(`批量保存完成：成功 ${data.succeeded} 篇，失败 ${data.failed} 篇`)
    },
    onError: (error) =>
      toast.error('批量提取失败', { description: getApiErrorMessage(error) }),
  })

  const openSaved = useMutation({
    mutationFn: async (articleId: string) => {
      const { data } = await contentApi.saved(articleId)
      return data
    },
    onSuccess: (data) => {
      setSavedArticleId(data.article_id)
      setDiscovered(null)
      setBatchResult(null)
      setPreview({ kind: 'saved', data })
    },
    onError: (error) =>
      toast.error(t('content.openFailed'), { description: getApiErrorMessage(error) }),
  })

  const removeSaved = useMutation({
    mutationFn: async (articleId: string) => {
      await contentApi.remove(articleId)
      return articleId
    },
    onSuccess: (articleId) => {
      if (
        (preview?.kind === 'saved' && preview.data.article_id === articleId) ||
        savedArticleId === articleId
      ) {
        setPreview(null)
        setSavedArticleId(null)
      }
      void queryClient.invalidateQueries({ queryKey: ['contentRecent'] })
      void queryClient.invalidateQueries({ queryKey: ['contentSavedTotal'] })
      void queryClient.invalidateQueries({ queryKey: ['contentSavedList'] })
      toast.success('已删除文章')
    },
    onError: (error) =>
      toast.error('删除失败', { description: getApiErrorMessage(error) }),
  })

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    const target = url.trim()
    if (!target || extract.isPending) return
    extract.mutate({ target })
  }

  const parsedBatchUrls = batchText
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => /^https?:\/\//i.test(line))

  const visibleDiscovered = (discovered?.items ?? []).filter((item) =>
    onlySamePath ? item.same_host : true,
  )

  const toggleSelectUrl = (targetUrl: string) => {
    setSelectedUrls((prev) =>
      prev.includes(targetUrl)
        ? prev.filter((item) => item !== targetUrl)
        : prev.length >= 30
          ? prev
          : [...prev, targetUrl],
    )
  }

  const items = recent.data?.items ?? []
  const isBusy = extract.isPending || discover.isPending || batchSave.isPending
  const showEmptyState = !isBusy && !preview && !discovered && !batchResult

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
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2">
          <div className="flex items-center gap-1 rounded-md bg-app-surface-2 p-0.5 text-[11.5px]">
            <button
              type="button"
              onClick={() => setInputMode('single')}
              className={`rounded px-2.5 py-1 font-medium transition-colors ${
                inputMode === 'single'
                  ? 'bg-ink text-app-surface'
                  : 'text-ink-muted hover:text-ink'
              }`}
            >
              单篇提取 / 目录嗅探
            </button>
            <button
              type="button"
              onClick={() => setInputMode('batch')}
              className={`rounded px-2.5 py-1 font-medium transition-colors ${
                inputMode === 'batch'
                  ? 'bg-ink text-app-surface'
                  : 'text-ink-muted hover:text-ink'
              }`}
            >
              批量粘贴链接
            </button>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[11px] text-ink-muted">渲染模式</span>
            <Select
              value={renderMode}
              onValueChange={(value) => setRenderMode(value as RenderMode)}
            >
              <SelectTrigger className="h-7 w-[140px] border-line bg-app-surface text-[11.5px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="auto">自动（动态兜底）</SelectItem>
                <SelectItem value="always">强制浏览器渲染</SelectItem>
                <SelectItem value="never">仅静态抓取</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>

        {inputMode === 'single' ? (
          <form
            className="flex flex-wrap items-center gap-2 px-4 py-3"
            onSubmit={handleSubmit}
          >
            <Globe className="h-4 w-4 flex-shrink-0 text-ink-faint" />
            <input
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder={t('content.urlPlaceholder')}
              aria-label={t('content.urlPlaceholder')}
              spellCheck={false}
              className="h-8 min-w-[200px] flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-faint"
            />
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={!url.trim() || isBusy}
              onClick={() => discover.mutate(url.trim())}
            >
              {discover.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Compass className="h-3.5 w-3.5" />
              )}
              嗅探目录
            </Button>
            <Button type="submit" size="sm" disabled={!url.trim() || isBusy}>
              {extract.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileText className="h-3.5 w-3.5" />
              )}
              {extract.isPending ? t('content.extracting') : t('content.extract')}
            </Button>
          </form>
        ) : (
          <div className="space-y-2.5 px-4 py-3">
            <textarea
              value={batchText}
              onChange={(event) => setBatchText(event.target.value)}
              rows={4}
              spellCheck={false}
              placeholder="每行粘贴一个 http(s) 文章链接（单次最多 30 条）"
              className="w-full resize-y rounded-md border border-line bg-app-surface-2 px-3 py-2 text-[12.5px] leading-5 text-ink outline-none placeholder:text-ink-faint focus:border-ink"
            />
            <div className="flex items-center justify-between gap-2">
              <span className="num text-[11px] text-ink-muted">
                已识别 {parsedBatchUrls.length} 个有效链接（最多 30 个）
              </span>
              <Button
                type="button"
                size="sm"
                disabled={parsedBatchUrls.length === 0 || isBusy}
                onClick={() => batchSave.mutate(parsedBatchUrls.slice(0, 30))}
              >
                {batchSave.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <ListChecks className="h-3.5 w-3.5" />
                )}
                {batchSave.isPending ? '批量提取保存中…' : '批量提取并入库'}
              </Button>
            </div>
          </div>
        )}
        <p className="border-t border-line px-4 py-2 text-[11px] leading-4 text-ink-faint">
          预览阶段不提前下载媒体（秒开），点击保存到素材库后再本地化图片与视频；遇到动态渲染页会自动切换无痕离屏浏览器兜底。
        </p>
      </section>

      {isBusy && (
        <section className="panel flex flex-1 items-center justify-center gap-2 py-16 text-[12.5px] text-ink-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          {discover.isPending
            ? '正在嗅探页面文章链接…'
            : batchSave.isPending
              ? '正在批量提取并保存文章（含媒体本地化）…'
              : t('content.extracting')}
        </section>
      )}

      {!isBusy && discovered && (
        <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex flex-none flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
            <div className="min-w-0">
              <h2 className="truncate text-[13px] font-semibold text-ink">
                目录嗅探：{discovered.title}
              </h2>
              <p className="mt-0.5 text-[11px] text-ink-muted">
                共发现 {discovered.total} 个链接，当前显示 {visibleDiscovered.length} 个，已选{' '}
                {selectedUrls.length} 个（单次最多批量 30 个）
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setOnlySamePath((prev) => !prev)}
              >
                {onlySamePath ? '显示全部域名' : '仅看同域名'}
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() =>
                  setSelectedUrls(visibleDiscovered.slice(0, 30).map((item) => item.url))
                }
              >
                全选前 30
              </Button>
              <Button size="sm" variant="outline" onClick={() => setSelectedUrls([])}>
                清空
              </Button>
              <Button
                size="sm"
                disabled={selectedUrls.length === 0}
                onClick={() => batchSave.mutate(selectedUrls)}
              >
                <Save className="h-3.5 w-3.5" />
                批量提取并入库 ({selectedUrls.length})
              </Button>
              <Button size="sm" variant="ghost" className="px-2" onClick={() => setDiscovered(null)}>
                <X className="h-4 w-4" />
              </Button>
            </div>
          </div>
          <ul className="min-h-0 flex-1 divide-y divide-line overflow-y-auto">
            {visibleDiscovered.map((item) => {
              const checked = selectedUrls.includes(item.url)
              return (
                <li
                  key={item.url}
                  className="flex items-center gap-3 px-4 py-2.5 hover:bg-app-surface-2"
                >
                  <button
                    type="button"
                    onClick={() => toggleSelectUrl(item.url)}
                    className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                  >
                    {checked ? (
                      <CheckSquare className="h-4 w-4 flex-none text-ink" />
                    ) : (
                      <Square className="h-4 w-4 flex-none text-ink-faint" />
                    )}
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[12.5px] font-medium text-ink">
                        {item.title}
                      </p>
                      <p className="truncate text-[11px] text-ink-faint">{item.url}</p>
                    </div>
                  </button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 flex-none text-[11.5px]"
                    onClick={() => {
                      setUrl(item.url)
                      extract.mutate({ target: item.url })
                    }}
                  >
                    预览
                  </Button>
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {!isBusy && batchResult && (
        <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex flex-none items-center justify-between gap-2 border-b border-line px-4 py-3">
            <div>
              <h2 className="text-[13px] font-semibold text-ink">
                批量提取结果：成功 {batchResult.succeeded} / {batchResult.total}
              </h2>
              <p className="mt-0.5 text-[11px] text-ink-muted">
                已成功保存的文章已自动进入素材库，可直接打开阅读或导出。
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="outline" onClick={onGoLibrary}>
                {t('content.goLibrary')}
              </Button>
              <Button size="sm" variant="ghost" className="px-2" onClick={() => setBatchResult(null)}>
                <X className="h-4 w-4" />
              </Button>
            </div>
          </div>
          <ul className="min-h-0 flex-1 divide-y divide-line overflow-y-auto">
            {batchResult.results.map((item) => (
              <li key={item.url} className="flex items-center justify-between gap-3 px-4 py-2.5">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[12.5px] font-medium text-ink">
                    {item.ok ? item.title || item.url : item.url}
                  </p>
                  <p className={`truncate text-[11px] ${item.ok ? 'text-good' : 'text-bad'}`}>
                    {item.ok
                      ? `已入库 · ${item.images_saved ?? 0} 张图片，${item.videos_saved ?? 0} 个视频`
                      : item.error}
                  </p>
                </div>
                {item.ok && item.article_id && (
                  <div className="flex flex-none items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 text-[11.5px]"
                      onClick={() => openSaved.mutate(item.article_id!)}
                    >
                      查看
                    </Button>
                    <Button size="sm" variant="outline" className="h-7 text-[11.5px]" asChild>
                      <a href={contentApi.exportUrl(item.article_id, 'zip')} download>
                        ZIP
                      </a>
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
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
                <li key={item.article_id} className="flex items-center hover:bg-app-surface-2">
                  <button
                    type="button"
                    onClick={() => openSaved.mutate(item.article_id)}
                    disabled={openSaved.isPending}
                    className="group flex min-w-0 flex-1 items-center gap-3 px-4 py-3 text-left transition-colors disabled:opacity-60"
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
                  <button
                    type="button"
                    title="删除记录"
                    aria-label="删除记录"
                    disabled={removeSaved.isPending}
                    onClick={() => removeSaved.mutate(item.article_id)}
                    className="mr-3 flex h-7 w-7 flex-none items-center justify-center rounded-md text-ink-faint transition-colors hover:bg-bad-soft hover:text-bad"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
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

      {!isBusy && preview && (
        <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex flex-none flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <h2 className="truncate text-[13.5px] font-semibold tracking-tight text-ink">
                  {previewTitle}
                </h2>
                {preview.kind === 'fresh' && preview.data.rendered_by === 'browser' && (
                  <span className="flex-none rounded bg-app-surface-3 px-1.5 py-0.5 text-[10px] font-medium text-ink-muted">
                    浏览器渲染
                  </span>
                )}
              </div>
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
            <div className="flex flex-none flex-wrap items-center gap-2">
              {preview.kind === 'fresh' && (
                <>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={extract.isPending}
                    onClick={() => extract.mutate({ target: preview.data.url, force: true })}
                  >
                    <RotateCw className="h-3.5 w-3.5" />
                    重抓
                  </Button>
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
                </>
              )}
              {(preview.kind === 'saved' || savedArticleId) && (
                <>
                  <Button size="sm" variant="outline" asChild>
                    <a
                      href={contentApi.exportUrl(
                        preview.kind === 'saved' ? preview.data.article_id : savedArticleId!,
                        'md',
                      )}
                      download
                    >
                      <Download className="h-3.5 w-3.5" />
                      导出 MD
                    </a>
                  </Button>
                  <Button size="sm" variant="outline" asChild>
                    <a
                      href={contentApi.exportUrl(
                        preview.kind === 'saved' ? preview.data.article_id : savedArticleId!,
                        'zip',
                      )}
                      download
                    >
                      <Archive className="h-3.5 w-3.5" />
                      导出 ZIP
                    </a>
                  </Button>
                  {preview.kind === 'saved' && (
                    <>
                      <Button size="sm" variant="outline" onClick={onGoLibrary}>
                        {t('content.goLibrary')}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="text-bad hover:bg-bad-soft hover:text-bad"
                        disabled={removeSaved.isPending}
                        onClick={() => removeSaved.mutate(preview.data.article_id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        删除
                      </Button>
                    </>
                  )}
                </>
              )}
              <Button
                size="sm"
                variant="ghost"
                className="px-2"
                aria-label={t('content.closePreview')}
                onClick={() => {
                  setPreview(null)
                  setSavedArticleId(null)
                }}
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
