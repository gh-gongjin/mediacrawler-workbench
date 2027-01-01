import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Check, Loader2, Play } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { crawlerApi, type HomefeedPreviewCandidate } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { platformColor } from '@/lib/platforms'
import { cn } from '@/lib/utils'
import { usePlatformAuthList } from '@/hooks/usePlatformAuth'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { CrawlerConfig } from '@/types/crawler'
import type { DiscoverScope } from '@/types/discover'
import { FEED_PLATFORM_CODES, FEED_SUPPORTED_CODES } from './platforms'

const COUNT_OPTIONS = [5, 15, 30, 60, 100]

interface FeedPanelProps {
  scope: DiscoverScope
  platform: string
  onPlatformChange: (platform: string) => void
  onGoPlatformConfig: (platform?: string) => void
  onGoLibrary: () => void
}

function formatClock(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  const hhmm = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
  if (sameDay) return hhmm
  return `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${hhmm}`
}

function formatDuration(ms: number): string {
  if (!ms || ms <= 0) return ''
  const total = Math.round(ms / 1000)
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${minutes}:${String(seconds).padStart(2, '0')}`
}

function OptionToggle({
  checked,
  onChange,
  children,
}: {
  checked: boolean
  onChange: (next: boolean) => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className="inline-flex items-center gap-1.5 text-[11.5px] text-ink-secondary hover:text-ink"
    >
      <span
        className={cn(
          'flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border transition-colors',
          checked ? 'border-ink bg-ink' : 'border-line-strong bg-app-surface',
        )}
      >
        <Check
          className={cn(
            'h-3 w-3 text-app-surface transition-opacity',
            checked ? 'opacity-100' : 'opacity-0',
          )}
        />
      </span>
      {children}
    </button>
  )
}

function buildFeedConfig(
  platform: string,
  limit: number,
  enableMedia: boolean,
  enableComments: boolean,
): CrawlerConfig {
  const { config, platformInputs } = useCrawlerStore.getState()
  const saved = platformInputs[platform]
  return {
    ...config,
    platform,
    crawler_type: 'homefeed',
    preview_only: true,
    keywords: '',
    specified_ids: '',
    creator_ids: '',
    creator_scope: 'latest',
    creator_resume: 'none',
    creator_boundary: 0,
    creator_boundary_id: '',
    creator_totals: {},
    creator_skip_collected: false,
    account_id: saved?.account_id ?? '',
    login_type: saved?.login_type ?? config.login_type,
    headless: 'auto',
    start_page: 1,
    save_option: saved?.save_option ?? config.save_option,
    cookies: saved?.cookies ?? '',
    enable_media: enableMedia,
    enable_comments: enableComments,
    enable_sub_comments: false,
    max_notes_count: limit,
    max_comments_count: null,
  }
}

export function FeedPanel({
  scope,
  platform,
  onPlatformChange,
  onGoPlatformConfig,
  onGoLibrary,
}: FeedPanelProps) {
  const { t } = useTranslation('discover')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()

  const [limit, setLimit] = useState(30)
  const [enableMedia, setEnableMedia] = useState(true)
  const [enableComments, setEnableComments] = useState(false)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [failedCovers, setFailedCovers] = useState<Set<string>>(new Set())
  const [collectRunId, setCollectRunId] = useState<string | null>(null)

  const { data: platformAuth } = usePlatformAuthList()
  const configured = useMemo(
    () =>
      Boolean(
        (platformAuth ?? []).find((entry) => entry.platform === platform && entry.configured),
      ),
    [platformAuth, platform],
  )

  const run = useCrawlerStore((state) => state.runs[platform])
  const supported = FEED_SUPPORTED_CODES.has(platform)
  const running = run?.status === 'running' || run?.status === 'stopping'
  const runningHomeFeed = running && run?.crawlerType === 'homefeed'
  const collecting =
    Boolean(collectRunId) &&
    running &&
    !runningHomeFeed &&
    run?.progress?.run_id === collectRunId

  const previewQuery = useQuery({
    queryKey: ['discover', 'homefeed-preview', platform],
    queryFn: async () => {
      const { data } = await crawlerApi.getHomefeedPreview(platform)
      return data
    },
    enabled: supported,
    refetchInterval: runningHomeFeed || collecting ? 2000 : false,
  })
  const preview = previewQuery.data
  const candidates = useMemo<HomefeedPreviewCandidate[]>(
    () => preview?.candidates ?? [],
    [preview],
  )

  // 新一轮预览出现时默认全选（已入库的不选）；同一轮里用户的手动改动保留
  const candidateSignature = candidates.map((item) => item.aweme_id).join(',')
  useEffect(() => {
    setPicked(new Set(candidates.filter((item) => !item.collected).map((item) => item.aweme_id)))
    setFailedCovers(new Set())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview?.run_id, candidateSignature])

  const markCoverFailed = (awemeId: string) => {
    setFailedCovers((current) => {
      if (current.has(awemeId)) return current
      const next = new Set(current)
      next.add(awemeId)
      return next
    })
  }

  const selectable = useMemo(
    () => candidates.filter((item) => !item.collected),
    [candidates],
  )
  const selectedIds = useMemo(
    () => selectable.filter((item) => picked.has(item.aweme_id)).map((item) => item.aweme_id),
    [selectable, picked],
  )
  const allPicked = selectable.length > 0 && selectedIds.length === selectable.length

  // 运行状态由推送驱动：转成空闲时最后一次轮询可能还没读到采集进程落盘的候选/入库标记，
  // 因此停止后主动补拉一次。
  const wasRunningHomeFeed = useRef(runningHomeFeed)
  useEffect(() => {
    if (wasRunningHomeFeed.current && !runningHomeFeed) {
      void queryClient.invalidateQueries({ queryKey: ['discover', 'homefeed-preview', platform] })
    }
    wasRunningHomeFeed.current = runningHomeFeed
  }, [runningHomeFeed, platform, queryClient])

  const wasCollecting = useRef(collecting)
  useEffect(() => {
    if (wasCollecting.current && !collecting) {
      setCollectRunId(null)
      void queryClient.invalidateQueries({ queryKey: ['discover', 'homefeed-preview', platform] })
    }
    wasCollecting.current = collecting
  }, [collecting, platform, queryClient])

  const invalidateRunState = () => {
    void queryClient.invalidateQueries({ queryKey: ['crawlerStatus'] })
    void queryClient.invalidateQueries({ queryKey: ['crawlRuns'] })
    void queryClient.invalidateQueries({ queryKey: ['discover', 'homefeed-preview'] })
  }

  const fetchMutation = useMutation({
    mutationFn: async () => {
      const config = buildFeedConfig(platform, limit, enableMedia, enableComments)
      return crawlerApi.start(config)
    },
    onSuccess: () => {
      toast.success(t('feed.fetchStarted'))
      invalidateRunState()
    },
    onError: (error: Error) => {
      toast.error(t('feed.fetchFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const collectMutation = useMutation({
    mutationFn: async () => {
      return crawlerApi.collectHomefeed({
        platform,
        run_id: preview?.run_id ?? '',
        aweme_ids: selectedIds,
      })
    },
    onSuccess: (response) => {
      setCollectRunId(response.data.run_id || null)
      toast.success(t('feed.collectStarted', { count: selectedIds.length }))
      invalidateRunState()
    },
    onError: (error: Error) => {
      toast.error(t('feed.collectFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const stopMutation = useMutation({
    mutationFn: () => crawlerApi.stop(platform),
    onSuccess: () => {
      toast.success(t('feed.stopped'))
      invalidateRunState()
    },
    onError: (error: Error) => {
      toast.error(t('feed.stopFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const fetchProgress = preview?.running ? preview.progress : null
  const collectProgress = collecting ? run?.progress : null
  const collectDone = collectProgress?.counts.contents ?? 0
  const collectTotal = collectProgress?.targets?.max_contents || selectedIds.length

  const estimateKey =
    enableMedia && enableComments
      ? 'feed.estimateBoth'
      : enableMedia
        ? 'feed.estimateMedia'
        : enableComments
          ? 'feed.estimateComments'
          : 'feed.estimate'

  const metaTime = preview?.finished_at || preview?.fetched_at
  const meta = metaTime
    ? t('feed.lastRunLabel', {
        time: formatClock(metaTime),
        count: preview?.totals.fetched ?? candidates.length,
      })
    : ''

  const toggleAll = () => {
    setPicked(allPicked ? new Set() : new Set(selectable.map((item) => item.aweme_id)))
  }

  const toggleOne = (awemeId: string) => {
    setPicked((current) => {
      const next = new Set(current)
      if (next.has(awemeId)) next.delete(awemeId)
      else next.add(awemeId)
      return next
    })
  }

  return (
    <section className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-line bg-app-surface shadow-sm max-xl:min-h-[460px]">
      <div className="flex items-start justify-between gap-2.5 px-3.5 pb-2.5 pt-3">
        <div className="flex min-w-0 flex-wrap items-baseline gap-2">
          <h2 className="text-[13.5px] font-semibold text-ink">{t('feed.title')}</h2>
          <span className="text-[11.5px] text-ink-muted">{t('feed.subtitle')}</span>
        </div>
        <span className="shrink-0 text-[11px] text-ink-faint">{meta}</span>
      </div>

      <div className="flex flex-wrap items-center gap-1.5 px-3.5 pb-2.5">
        {FEED_PLATFORM_CODES[scope].map((code) => {
          const isSupported = FEED_SUPPORTED_CODES.has(code)
          const isConfigured = Boolean(
            (platformAuth ?? []).find(
              (entry) => entry.platform === code && entry.configured,
            ),
          )
          return (
            <button
              key={code}
              type="button"
              disabled={!isSupported}
              aria-pressed={code === platform}
              onClick={() => onPlatformChange(code)}
              title={isSupported ? undefined : t('feed.unsupportedHint')}
              className={cn(
                'inline-flex h-[26px] items-center gap-1.5 rounded-full border px-2.5 text-[12px] transition-colors',
                code === platform
                  ? 'border-line-strong bg-app-surface-2 font-medium text-ink'
                  : 'border-transparent text-ink-secondary hover:bg-ink/[0.04] hover:text-ink',
                !isSupported &&
                  'cursor-not-allowed opacity-45 hover:bg-transparent hover:text-ink-secondary',
              )}
            >
              <span
                className="h-1.5 w-1.5 shrink-0 rounded-full"
                style={{ background: platformColor(code) }}
              />
              {tc(`platform.${code}`)}
              {!isSupported ? (
                <span className="rounded bg-app-surface-3 px-1 text-[10px] font-medium text-ink-muted">
                  {t('feed.notSupported')}
                </span>
              ) : !isConfigured ? (
                <span className="rounded bg-warn-soft px-1 text-[10px] font-medium text-warn">
                  {t('feed.notLoggedIn')}
                </span>
              ) : null}
            </button>
          )
        })}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-3.5 pb-3.5">
        {!supported ? (
          <div className="flex min-h-[120px] items-center justify-center rounded-lg border border-line bg-app-surface-2 px-4 text-center text-[12px] text-ink-faint">
            {t('feed.unsupportedHint')}
          </div>
        ) : (
          <>
            {!configured && (
              <div className="mb-2.5 flex items-center justify-between gap-2 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11.5px] text-warn">
                <span className="min-w-0">
                  {t('feed.loginRequired', { platform: tc(`platform.${platform}`) })}
                </span>
                <button
                  type="button"
                  className="shrink-0 font-semibold underline underline-offset-2"
                  onClick={() => onGoPlatformConfig(platform)}
                >
                  {t('feed.goLogin')}
                </button>
              </div>
            )}

            <div className="flex flex-col gap-2.5 rounded-[10px] border border-line bg-app-surface-2 px-3 py-2.5">
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="w-14 shrink-0 text-[12px] text-ink-secondary">
                  {t('feed.count')}
                </span>
                <div className="inline-flex rounded-lg border border-line bg-app-surface p-0.5">
                  {COUNT_OPTIONS.map((value) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => setLimit(value)}
                      className={cn(
                        'h-6 rounded-md px-2.5 text-[11.5px] transition-colors',
                        limit === value
                          ? 'bg-app-surface-3 font-medium text-ink'
                          : 'text-ink-muted hover:text-ink',
                      )}
                    >
                      {t('feed.countOption', { count: value })}
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="w-14 shrink-0 text-[12px] text-ink-secondary">
                  {t('feed.alsoCollect')}
                </span>
                <OptionToggle checked={enableMedia} onChange={setEnableMedia}>
                  {t('feed.media')}
                </OptionToggle>
                <OptionToggle checked={enableComments} onChange={setEnableComments}>
                  {t('feed.comments')}
                </OptionToggle>
              </div>
              <div className="text-[11px] text-ink-faint">
                {t(estimateKey, { count: limit })}
              </div>
            </div>

            <div className="mt-2.5">
              <Button
                className="h-[34px] w-full"
                disabled={!configured || running || fetchMutation.isPending || !supported}
                onClick={() => fetchMutation.mutate()}
              >
                {runningHomeFeed ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                {runningHomeFeed ? t('feed.fetching') : t('feed.fetch')}
              </Button>
              {running && !runningHomeFeed && !collecting && (
                <div className="mt-2 text-[11px] text-warn">{t('feed.runningOther')}</div>
              )}
              {fetchProgress && (
                <div className="mt-2.5">
                  <div className="flex items-center justify-between text-[11.5px] text-ink-secondary">
                    <span>
                      {t('feed.fetchProgress', {
                        done: fetchProgress.fetched,
                        total: fetchProgress.target || limit,
                      })}
                    </span>
                    <button
                      type="button"
                      className="text-[11.5px] text-ink-muted underline-offset-2 hover:text-ink hover:underline"
                      onClick={() => stopMutation.mutate()}
                    >
                      {t('feed.stop')}
                    </button>
                  </div>
                  <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-app-surface-3">
                    <i
                      className="block h-full rounded-full bg-info transition-[width] duration-300"
                      style={{
                        width: `${
                          (fetchProgress.target || limit) > 0
                            ? Math.min(
                                100,
                                (fetchProgress.fetched / (fetchProgress.target || limit)) * 100,
                              )
                            : 0
                        }%`,
                      }}
                    />
                  </div>
                  <div className="mt-1.5 text-[11px] text-ink-faint">
                    {t('feed.fetchNote')}
                  </div>
                </div>
              )}
              {collectProgress && (
                <div className="mt-2.5">
                  <div className="text-[11.5px] text-ink-secondary">
                    {t('feed.collectProgress', { done: collectDone, total: collectTotal })}
                  </div>
                  <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-app-surface-3">
                    <i
                      className="block h-full rounded-full bg-success transition-[width] duration-300"
                      style={{
                        width: `${
                          collectTotal > 0
                            ? Math.min(100, (collectDone / collectTotal) * 100)
                            : 0
                        }%`,
                      }}
                    />
                  </div>
                </div>
              )}
            </div>

            {candidates.length > 0 ? (
              <>
                <div className="mt-3 mb-2 flex flex-wrap items-center gap-2">
                  <label className="inline-flex items-center gap-1.5 text-[11.5px] text-ink-secondary">
                    <input
                      type="checkbox"
                      className="h-3.5 w-3.5 accent-ink"
                      checked={allPicked}
                      disabled={selectable.length === 0 || collecting}
                      onChange={toggleAll}
                    />
                    {t('feed.pickAll')}
                  </label>
                  <span className="flex-1 text-center text-[11.5px] text-ink-muted">
                    {t('feed.picksSummary', {
                      total: candidates.length,
                      selected: selectedIds.length,
                    })}
                  </span>
                  <Button
                    className="h-7 px-2.5 text-[11.5px]"
                    disabled={selectedIds.length === 0 || collecting || collectMutation.isPending}
                    onClick={() => collectMutation.mutate()}
                  >
                    {collecting
                      ? t('feed.collecting')
                      : selectedIds.length > 0
                        ? t('feed.collectSelectedCount', { count: selectedIds.length })
                        : t('feed.collectSelected')}
                  </Button>
                </div>
                {failedCovers.size > 0 && (
                  <div className="mb-2.5 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-1.5 text-[11.5px] text-warn">
                    {t('feed.coverExpiredHint', { count: failedCovers.size })}
                  </div>
                )}
                <div className="grid grid-cols-3 gap-2.5">
                  {candidates.map((item) => {
                    const isPicked = picked.has(item.aweme_id)
                    const duration = formatDuration(item.duration_ms)
                    const showCover = Boolean(item.cover) && !failedCovers.has(item.aweme_id)
                    return (
                      <div
                        key={item.aweme_id}
                        className={cn(
                          'group relative min-w-0 cursor-pointer text-left transition-opacity',
                          !isPicked && !item.collected && 'opacity-45',
                        )}
                        onClick={() => {
                          if (item.url) window.open(item.url, '_blank', 'noreferrer')
                        }}
                      >
                        <span
                          className="relative flex aspect-video items-center justify-center overflow-hidden rounded-lg"
                          style={{
                            background: showCover
                              ? undefined
                              : `linear-gradient(135deg, ${platformColor(platform)}d9, ${platformColor(platform)}59)`,
                          }}
                        >
                          {showCover ? (
                            <img
                              src={item.cover}
                              alt=""
                              referrerPolicy="no-referrer"
                              onError={() => markCoverFailed(item.aweme_id)}
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <Play className="h-4 w-4 text-white/90 drop-shadow" />
                          )}
                          {item.kind === 'gallery' && (
                            <span className="absolute bottom-1 left-1 rounded bg-black/55 px-1 text-[10px] text-white">
                              {t('feed.galleryBadge')}
                            </span>
                          )}
                          {duration && (
                            <span className="absolute bottom-1 right-1 rounded bg-black/55 px-1 text-[10px] text-white">
                              {duration}
                            </span>
                          )}
                          {item.collected && (
                            <span className="absolute right-1 top-1 rounded bg-success px-1 text-[10px] font-medium text-white">
                              {t('feed.collectedBadge')}
                            </span>
                          )}
                          {!item.collected && (
                            <label
                              className={cn(
                                'absolute left-1 top-1 flex h-[18px] w-[18px] cursor-pointer items-center justify-center rounded-[5px] border transition-colors',
                                isPicked
                                  ? 'border-ink bg-ink'
                                  : 'border-white/80 bg-black/25 hover:bg-black/40',
                              )}
                              title={t('feed.pickHint')}
                              onClick={(event) => event.stopPropagation()}
                            >
                              <input
                                type="checkbox"
                                className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                                checked={isPicked}
                                disabled={collecting}
                                onChange={() => toggleOne(item.aweme_id)}
                              />
                              <Check
                                className={cn(
                                  'h-3 w-3 text-app-surface transition-opacity',
                                  isPicked ? 'opacity-100' : 'opacity-0',
                                )}
                              />
                            </label>
                          )}
                        </span>
                        <span className="mt-1 line-clamp-2 block text-[11.5px] leading-[1.4] text-ink group-hover:text-info">
                          {item.title || '—'}
                        </span>
                        <span className="mt-0.5 block truncate text-[10.5px] text-ink-faint">
                          {item.author || tc(`platform.${platform}`)}
                          {item.liked_count > 0
                            ? ` · ${t('feed.likes', { count: item.liked_count })}`
                            : ''}
                        </span>
                      </div>
                    )
                  })}
                </div>
                <div className="mt-2.5 flex items-center justify-between gap-2 text-[11px] text-ink-faint">
                  <span className="min-w-0">{t('feed.previewNote')}</span>
                  <button
                    type="button"
                    className="shrink-0 text-[11px] text-ink-muted hover:text-ink"
                    onClick={onGoLibrary}
                  >
                    {t('feed.goLibrary')}
                  </button>
                </div>
              </>
            ) : (
              <div className="mt-3.5 flex min-h-[96px] items-center justify-center rounded-lg border border-dashed border-line px-4 text-center text-[12px] text-ink-faint">
                {t('feed.emptyPreview')}
              </div>
            )}
          </>
        )}
      </div>
    </section>
  )
}
