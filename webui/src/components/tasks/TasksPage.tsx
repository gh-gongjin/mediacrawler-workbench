import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Check,
  ChevronsUp,
  Clock,
  Download,
  FolderOpen,
  ListChecks,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  ScrollText,
  Settings2,
  Square,
  Trash2,
  X,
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
import { Pagination } from '@/components/ui/pagination'
import { SummaryDialog } from '@/components/summary/SummaryDialog'
import {
  contentsTarget,
  creatorLabel,
  isDiscoveredTarget,
  isWarnReason,
  linkLabel,
  queryLabel,
} from '@/components/crawler/runText'
import { TaskLogModal } from './TaskLogModal'
import { JobDetailDrawer, errorCopyKey } from '@/components/download/JobDetailDrawer'
import {
  useCrawlRuns,
  useDeleteCrawlRun,
  useNow,
  useRetryCrawlRun,
  useStopCrawler,
} from '@/hooks/useCrawler'
import {
  useCancelDownloadJob,
  useCancelVideoTask,
  useClearDownloadQueue,
  useDeleteVideoTask,
  useDownloadQueue,
  useDownloadSettings,
  useFrontDownloadJob,
  useLinkDownloads,
  usePauseDownloadJob,
  usePauseDownloadQueue,
  usePauseVideoTask,
  useRemoveDownloadJob,
  useRequeueDownloadJob,
  useResumeDownloadJob,
  useResumeVideoTask,
  useRetryDownloadJob,
  useVideoSiteTasks,
} from '@/hooks/useDownloads'
import { creatorApi, musicApi, subtitleApi, summaryApi, ttsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes, formatDuration, formatEta, formatNumber, formatRecordDate, formatSpeed } from '@/lib/format'
import { modeLabelKey } from '@/lib/platforms'
import { cn } from '@/lib/utils'
import type { CrawlRun } from '@/types/crawler'
import type { LinkDownloadJob } from '@/types/download'
import type { MusicJob } from '@/types/music'
import type { SubtitleTask } from '@/types/subtitle'
import type { SummaryTask } from '@/types/summary'
import type { TtsTask } from '@/types/tts'
import type { VideoSiteDownloadTask, VideoSiteItemStatus } from '@/types/videoSite'

type ModuleKey = 'all' | TaskModule
type TaskModule = 'social' | 'video' | 'web' | 'music' | 'subtitle' | 'summary' | 'tts'
type Filter = 'all' | 'running' | 'completed' | 'failed'
type Bucket = Exclude<Filter, 'all'>
type SourceFilter = 'all' | 'auto' | 'manual'
type TaskState =
  | 'running'
  | 'stopping'
  | 'downloading'
  | 'merging'
  | 'generating'
  | 'queued'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'stopped'
  | 'retried'
  | 'canceled'
  | 'rejected'

const FILTERS: Filter[] = ['all', 'running', 'completed', 'failed']
const MODULES: ModuleKey[] = ['all', 'social', 'video', 'web', 'music', 'subtitle', 'summary', 'tts']
const SOURCE_FILTERS: SourceFilter[] = ['all', 'auto', 'manual']
const PAGE_SIZES = [20, 50, 100] as const
const DEFAULT_PAGE_SIZE = 50

const MODULE_DOTS: Record<TaskModule, string> = {
  social: 'bg-info',
  video: 'bg-warn',
  web: 'bg-good',
  music: 'bg-ink',
  subtitle: 'bg-info',
  summary: 'bg-good',
  tts: 'bg-warn',
}

interface UnifiedTask {
  key: string
  module: TaskModule
  /** 详情面板实际使用的模块：自媒体链接下载仍按下载详情渲染 */
  rawModule?: TaskModule
  id: string
  title: string
  subtitle: string
  state: TaskState
  bucket: Bucket
  startedAt: string | null
  finishedAt: string | null
  progress: number | null
  source?: 'auto' | 'manual'
  rowMeta: string
  raw: CrawlRun | VideoSiteDownloadTask | LinkDownloadJob | MusicJob | SubtitleTask | SummaryTask | TtsTask
}

const STATE_VARIANTS: Record<TaskState, 'info' | 'warning' | 'success' | 'destructive' | 'idle'> = {
  running: 'info',
  stopping: 'warning',
  downloading: 'info',
  merging: 'info',
  generating: 'info',
  queued: 'info',
  paused: 'warning',
  completed: 'success',
  failed: 'destructive',
  stopped: 'idle',
  retried: 'idle',
  canceled: 'idle',
  rejected: 'destructive',
}

const PULSING_STATES: TaskState[] = ['running', 'stopping', 'downloading', 'merging', 'generating']

function TaskStateBadge({ state }: { state: TaskState }) {
  const { t } = useTranslation('tasks')
  const pulsing = PULSING_STATES.includes(state)
  return (
    <Badge variant={STATE_VARIANTS[state]}>
      {pulsing && <span className="h-1.5 w-1.5 rounded-full bg-current animate-pulse-soft" />}
      {state === 'completed' && <Check className="h-3 w-3" strokeWidth={2.5} />}
      {state === 'failed' && <X className="h-3 w-3" strokeWidth={2.5} />}
      {(state === 'stopped' || state === 'canceled') && (
        <Square className="h-2.5 w-2.5" strokeWidth={2.5} />
      )}
      {state === 'retried' && <RotateCcw className="h-3 w-3" strokeWidth={2.5} />}
      {state === 'rejected' && <X className="h-3 w-3" strokeWidth={2.5} />}
      {t(`state.${state}`)}
    </Badge>
  )
}

function sourceOf(run: CrawlRun): 'auto' | 'manual' {
  return run.origin === 'auto' ? 'auto' : 'manual'
}

function SourceBadge({ run }: { run: CrawlRun }) {
  const { t } = useTranslation('tasks')
  if (run.origin === 'auto') {
    return (
      <span className="mr-1.5 inline-flex items-center gap-1 rounded border border-line bg-app-surface-2 px-1.5 py-px align-[1px] text-[10px] text-ink-secondary">
        <Clock className="h-2.5 w-2.5 text-info" />
        {run.crawler_type === 'creator' ? t('source.tracking') : t('source.auto')}
      </span>
    )
  }
  return <span className="mr-1.5 text-[10.5px] text-ink-faint">{t('source.manual')}</span>
}

function bucketOf(run: CrawlRun): Bucket {
  if (run.state === 'running') return 'running'
  if (run.state === 'failed') return 'failed'
  // 已自动重跑的那次尝试不需要用户处理，别混进「失败」筛选里
  return 'completed'
}

function stateKey(run: CrawlRun): TaskState {
  if (run.state === 'running') return run.stopping ? 'stopping' : 'running'
  return run.state
}

function bucketOfState(state: TaskState): Bucket {
  if (
    state === 'running' ||
    state === 'stopping' ||
    state === 'downloading' ||
    state === 'merging' ||
    state === 'generating' ||
    state === 'queued' ||
    state === 'paused'
  ) {
    return 'running'
  }
  if (state === 'failed' || state === 'rejected') return 'failed'
  return 'completed'
}

function railClass(task: UnifiedTask): string {
  if (task.bucket === 'running') {
    return task.state === 'paused' || task.state === 'stopping' ? 'border-l-warn' : 'border-l-info'
  }
  if (task.bucket === 'failed') return 'border-l-bad'
  if (task.state === 'stopped' || task.state === 'canceled' || task.state === 'retried') {
    return 'border-l-line-strong'
  }
  return 'border-l-good'
}

function rowToneClass(task: UnifiedTask, active: boolean): string {
  if (active) return 'bg-app-surface-2'
  if (task.bucket === 'running') {
    return task.state === 'paused' || task.state === 'stopping'
      ? 'bg-warn-soft/60 hover:bg-warn-soft'
      : 'bg-info-soft/60 hover:bg-info-soft'
  }
  if (task.bucket === 'failed') return 'bg-bad-soft/60 hover:bg-bad-soft'
  if (task.state === 'stopped' || task.state === 'canceled' || task.state === 'retried') {
    return 'hover:bg-warn-soft/40'
  }
  return 'bg-good-soft/40 hover:bg-good-soft/70'
}

function progressText(value: number, limit: number | null | undefined, locale: string): string {
  const shown = formatNumber(value, locale)
  return limit && limit > 0 ? `${shown}/${formatNumber(limit, locale)}` : shown
}

function elapsedText(run: CrawlRun, now: number): string {
  if (!run.started_at) return '—'
  if (!run.finished_at) {
    if (run.state !== 'running') return '—'
    return formatDuration(run.started_at, now)
  }
  const end = new Date(run.finished_at).getTime()
  if (Number.isNaN(end)) return '—'
  return formatDuration(run.started_at, end)
}

function unifiedElapsed(task: UnifiedTask, now: number): string {
  if (!task.startedAt) return '—'
  if (!task.finishedAt) {
    if (task.bucket !== 'running') return '—'
    return formatDuration(task.startedAt, now)
  }
  const end = new Date(task.finishedAt).getTime()
  if (Number.isNaN(end)) return '—'
  return formatDuration(task.startedAt, end)
}

function runPercent(run: CrawlRun): number | null {
  if (run.state !== 'running' || !run.targets) return null
  const targets = run.targets
  const maxContents = isDiscoveredTarget(targets)
    ? (targets.discovered_contents ?? 0)
    : targets.max_contents
  if (maxContents <= 0) return null

  const savedContents = Math.max(0, run.counts.contents)
  const effectiveContents =
    savedContents > 0
      ? Math.max(0, Math.min(maxContents, savedContents) - 1) + 0.55
      : 0
  const contentRatio = Math.min(0.92, effectiveContents / maxContents)

  if (targets.comments_enabled && targets.max_comments > 0) {
    const commentRatio = Math.min(1, Math.max(0, run.counts.comments) / targets.max_comments)
    const combined = contentRatio * 0.75 + commentRatio * 0.25
    return Math.max(0, Math.min(92, Math.round(combined * 100)))
  }

  return Math.max(0, Math.min(92, Math.round(contentRatio * 100)))
}

function hasNoNewPosts(run: CrawlRun): boolean {
  return (
    run.state === 'completed' &&
    run.counts.contents + run.counts.comments === 0 &&
    run.targets?.creator_resume === 'newer'
  )
}

function queryList(
  run: CrawlRun,
  separator: string,
  creatorName: (value: string, platform: string | null) => string,
): string {
  const shown = run.queries
    .slice(0, 2)
    .map((query) =>
      run.crawler_type === 'creator'
        ? creatorName(query, run.platform)
        : queryLabel(query, run.titles),
    )
  return run.queries.length > 2
    ? `${shown.join(separator)} +${run.queries.length - 2}`
    : shown.join(separator)
}

function secUidOf(value: string): string {
  if (!/^https?:\/\//i.test(value)) return value.trim()
  return value.split(/[?#]/)[0].split('/').filter(Boolean).pop() ?? value
}

function reasonClass(run: CrawlRun): string {
  if (run.state === 'failed') {
    return isWarnReason(run.stop_reason)
      ? 'border-warn/25 bg-warn-soft text-warn'
      : 'border-bad/25 bg-bad-soft text-bad'
  }
  return 'border-line bg-app-surface-2 text-ink-secondary'
}

function hostOf(value: string): string {
  if (!value) return ''
  try {
    return new URL(value).hostname.replace(/^www\./i, '')
  } catch {
    return ''
  }
}

function timeOnly(value: string | null, locale: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
}

const HOST_PLATFORMS: Array<[string, string]> = [
  ['youtube.com', 'yt'],
  ['youtu.be', 'yt'],
  ['instagram.com', 'ig'],
  ['tiktok.com', 'tk'],
  ['facebook.com', 'fb'],
  ['fb.watch', 'fb'],
  ['twitter.com', 'x'],
  ['x.com', 'x'],
  ['bilibili.com', 'bili'],
  ['douyin.com', 'dy'],
  ['kuaishou.com', 'ks'],
  ['xiaohongshu.com', 'xhs'],
  ['weibo.com', 'wb'],
  ['zhihu.com', 'zhihu'],
  ['tieba.baidu.com', 'tieba'],
  ['toutiao.com', 'tt'],
]

function platformOfUrl(value: string): string | undefined {
  const host = hostOf(value)
  if (!host) return undefined
  return HOST_PLATFORMS.find(
    ([suffix]) => host === suffix || host.endsWith(`.${suffix}`),
  )?.[1]
}

const PHASE_CHIP_INFO =
  'flex-none rounded-full border border-info/25 bg-info-soft px-1.5 py-px text-[10px] text-info'
const PHASE_CHIP_WARN =
  'flex-none rounded-full border border-warn/25 bg-warn-soft px-1.5 py-px text-[10px] text-warn'

function JobPhaseChip({ job }: { job: LinkDownloadJob }) {
  const { t } = useTranslation('tasks')
  if (job.status === 'paused') {
    return <span className={PHASE_CHIP_WARN}>{t('state.paused')}</span>
  }
  if (job.status !== 'downloading' && job.status !== 'merging') return null
  if (job.phase === 'parsing') {
    return <span className={PHASE_CHIP_INFO}>{t('queue.phase.parsing')}</span>
  }
  if (job.phase === 'merging' || job.status === 'merging') {
    return <span className={PHASE_CHIP_INFO}>{t('queue.phase.merging')}</span>
  }
  if (job.phase === 'verifying') {
    return <span className={PHASE_CHIP_INFO}>{t('queue.phase.verifying')}</span>
  }
  const fragments = job.fragment_concurrency ?? 4
  if (fragments < 4) {
    return <span className={PHASE_CHIP_WARN}>{t('queue.phaseThrottle')}</span>
  }
  if (job.track_total && job.track_total > 1) {
    return (
      <span className={PHASE_CHIP_INFO}>
        {t('queue.phaseTrack', {
          label: job.track_label || t('queue.detailTrackDefault'),
          index: job.track_index ?? 1,
          total: job.track_total,
        })}
      </span>
    )
  }
  return <span className={PHASE_CHIP_INFO}>{t('queue.phaseFrag', { count: fragments })}</span>
}

function videoState(status: VideoSiteDownloadTask['status']): TaskState {
  if (status === 'running') return 'downloading'
  if (status === 'paused') return 'paused'
  if (status === 'failed') return 'failed'
  if (status === 'completed') return 'completed'
  return 'canceled'
}

const WEB_STATE: Record<LinkDownloadJob['status'], TaskState> = {
  queued: 'queued',
  downloading: 'downloading',
  merging: 'merging',
  paused: 'paused',
  completed: 'completed',
  failed: 'failed',
  canceled: 'canceled',
  rejected: 'rejected',
}

function musicState(status: MusicJob['status']): TaskState {
  if (status === 'waiting') return 'queued'
  if (status === 'downloading') return 'downloading'
  if (status === 'completed') return 'completed'
  if (status === 'failed') return 'failed'
  return 'canceled'
}

function musicProgress(job: MusicJob): number | null {
  if (job.status === 'completed') return 100
  if (job.status === 'downloading') return Math.max(0, Math.min(99, Math.round(job.progress)))
  return null
}

function subtitleState(status: SubtitleTask['status']): TaskState {
  if (status === 'processing') return 'generating'
  if (status === 'completed') return 'completed'
  if (status === 'failed') return 'failed'
  if (status === 'canceled') return 'canceled'
  return 'queued'
}

function subtitleProgress(task: SubtitleTask): number | null {
  if (task.status === 'completed') return 100
  if (task.status === 'processing') return Math.max(0, Math.min(99, task.progress))
  return null
}

const SUBTITLE_STAGES = [
  'extracting',
  'loading_model',
  'transcribing',
  'loading_translate',
  'translating',
  'writing',
] as const

function summaryState(status: SummaryTask['status']): TaskState {
  if (status === 'processing') return 'generating'
  if (status === 'completed') return 'completed'
  if (status === 'failed') return 'failed'
  if (status === 'canceled') return 'canceled'
  return 'queued'
}

function summaryProgress(task: SummaryTask): number | null {
  if (task.status === 'completed') return 100
  if (task.status === 'processing') return Math.max(0, Math.min(99, task.progress))
  return null
}

const SUMMARY_STAGES = [
  'locating',
  'extracting',
  'transcribing',
  'summarizing',
  'writing',
] as const

function ttsState(status: TtsTask['status']): TaskState {
  if (status === 'processing') return 'generating'
  if (status === 'completed') return 'completed'
  if (status === 'failed') return 'failed'
  if (status === 'canceled') return 'canceled'
  return 'queued'
}

function ttsProgress(task: TtsTask): number | null {
  if (task.status === 'completed') return 100
  if (task.status === 'processing' || task.status === 'queued') {
    return Math.max(0, Math.min(99, task.progress))
  }
  return null
}

const TTS_STAGES = ['loading', 'synthesizing', 'writing'] as const

/** 与后端素材库音乐条目 id 同规则：music: + data 下正斜杠路径。 */
function musicMaterialTarget(path: string): string {
  const normalized = path.replace(/\\/g, '/').trim()
  const localPath = normalized.startsWith('data/') ? normalized : `data/${normalized}`
  return `music:${localPath}`
}

function videoProgress(task: VideoSiteDownloadTask): number | null {
  if (task.status === 'completed') return 100
  const values = task.items
    .map((item) => item.progress)
    .filter((value): value is number => typeof value === 'number')
  if (values.length > 0) {
    const avg = Math.round(values.reduce((sum, value) => sum + value, 0) / values.length)
    return Math.max(0, Math.min(99, avg))
  }
  if (task.total > 0) return Math.max(0, Math.min(99, Math.round((task.finished / task.total) * 100)))
  return null
}

function videoSize(task: VideoSiteDownloadTask): number {
  return task.items.reduce((sum, item) => sum + (item.size || 0), 0)
}

function webProgress(job: LinkDownloadJob): number | null {
  if (job.status === 'completed') return 100
  if (typeof job.progress === 'number') return Math.max(0, Math.min(99, Math.round(job.progress)))
  if (job.size && job.size > 0) return Math.max(0, Math.min(99, Math.round((job.downloaded / job.size) * 100)))
  return null
}

function timeOf(task: UnifiedTask): number {
  const raw = task.startedAt
  if (!raw) return 0
  const value = new Date(raw).getTime()
  return Number.isNaN(value) ? 0 : value
}

function videoItemStatusKey(status: VideoSiteItemStatus): string {
  const map: Record<VideoSiteItemStatus, string> = {
    pending: 'statusPending',
    running: 'statusRunning',
    merging: 'statusMerging',
    paused: 'statusPaused',
    completed: 'statusCompleted',
    failed: 'statusFailed',
    canceled: 'statusCanceled',
  }
  return map[status]
}

interface MetaRowProps {
  label: string
  value: string
}

function MetaRow({ label, value }: MetaRowProps) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="flex-shrink-0 text-ink-muted">{label}</dt>
      <dd className="min-w-0 truncate text-right text-ink-secondary" title={value}>
        {value}
      </dd>
    </div>
  )
}

interface DetailShellProps {
  state: TaskState
  percent: number | null
  progressTitle: string
  children: React.ReactNode
}

function DetailShell({ state, percent, progressTitle, children }: DetailShellProps) {
  const { t } = useTranslation('tasks')
  return (
    <section className="panel overflow-hidden">
      <header className="panel-header">
        <h2 className="text-[13px] font-semibold text-ink">{t('detail.title')}</h2>
        <div className="flex items-center gap-2">
          <TaskStateBadge state={state} />
          {percent !== null && (
            <span className="num text-[11px] font-medium text-info" title={progressTitle}>
              {percent}%
            </span>
          )}
        </div>
      </header>
      {children}
    </section>
  )
}

interface SocialDetailProps {
  run: CrawlRun
  live: boolean
  creatorName: (value: string, platform: string | null) => string
  onShowLogs: (run: CrawlRun) => void
  onShowData: (runId?: string) => void
  onRemove: (run: CrawlRun) => void
}

function SocialDetail({ run, live, creatorName, onShowLogs, onShowData, onRemove }: SocialDetailProps) {
  const { t, i18n } = useTranslation('tasks')
  const { t: tc } = useTranslation()
  const { t: tn } = useTranslation('config')
  const { mutate: stopCrawler, isPending: isStopping } = useStopCrawler()
  const { mutate: retryRun, isPending: isRetrying } = useRetryCrawlRun()
  const now = useNow(live)

  const platformName = (value: string | null) =>
    value ? tc(`platform.${value}`, { defaultValue: value }) : tc('platform.unknown')
  const modeName = (value: string | null, platform: string | null, run?: CrawlRun | null) => {
    if (!value) return '—'
    const preview = Boolean(
      (run?.settings as { preview?: boolean } | null | undefined)?.preview,
    )
    return tn(preview ? 'mode.homefeedPreview' : modeLabelKey(platform ?? '', value), {
      defaultValue: value,
    })
  }

  const isPreview = Boolean(run.settings?.preview)
  const previewCount = Number(run.targets?.discovered_contents ?? 0)
  let reasonText = ''
  if (run.state === 'stopped') reasonText = t('reason.stopped')
  else if (run.state === 'retried') reasonText = t('reason.retried')
  else if (run.stop_reason === 'interrupted') reasonText = t('reason.interrupted')
  else if (run.stop_reason) {
    const resume = run.targets?.creator_resume
    const nothingCollected = run.counts.contents + run.counts.comments === 0
    // 0 条结果不是失败：续采说「已是最新」，推荐流说「本次没有新增」，
    // 其余才回到平台原因（关键词无匹配之类）。
    if (run.stop_reason === 'no_results' && nothingCollected) {
      reasonText = resume
        ? tn(resume === 'newer' ? 'run.noUpdates' : 'run.noOlder')
        : run.crawler_type === 'homefeed'
          ? tn('run.noResults')
          : tn('run.stopReason.no_results')
    } else {
      reasonText = tn(`run.stopReason.${run.stop_reason}`, {
        defaultValue: tn('run.stopReason.unknown'),
      })
    }
  } else if (isPreview && previewCount > 0 && run.state === 'completed') {
    reasonText = tn('run.previewReady', { count: previewCount })
  } else if ((run.state === 'completed' || run.state === 'failed') && run.counts.contents + run.counts.comments === 0) {
    reasonText = tn('run.noResults')
  }

  const targetCount = isPreview
    ? previewCount
    : (run.targets?.units ?? run.queries.length ?? 0)
  const saveLabel = run.save_option
    ? tn(`save.${run.save_option}`, { defaultValue: run.save_option })
    : '—'
  const hasRecords = run.state === 'completed' && run.counts.contents > 0
  const percent = runPercent(run)
  const contentLimit = contentsTarget(run.targets)
  const commentLimit = run.targets?.max_comments ?? 0
  const failures = run.failures ?? []
  // 搜索任务中断时带着断点：按钮从「重试」变成「续跑」，从断点页的下一页继续
  const resumePage = run.crawler_type === 'search' ? Math.max(0, run.checkpoint?.page ?? 0) : 0
  const resumeKeyword = run.checkpoint?.keyword ?? ''

  return (
    <DetailShell state={stateKey(run)} percent={percent} progressTitle={t('row.progressTitle')}>
      <div className="px-4 py-3.5">
        <div className="text-[13px] font-medium text-ink">
          {platformName(run.platform)}
          <span className="text-ink-secondary"> · {modeName(run.crawler_type, run.platform, run)}</span>
        </div>
        <div className="num mt-0.5 text-[10.5px] text-ink-faint">{run.run_id}</div>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {formatNumber(isPreview ? previewCount : run.counts.contents, i18n.language)}
              {!isPreview && contentLimit > 0 && (
                <span
                  className="text-[13px] font-normal text-ink-faint"
                  title={isDiscoveredTarget(run.targets) ? tn('run.discoveredHint') : undefined}
                >
                  /{formatNumber(contentLimit, i18n.language)}
                </span>
              )}
            </div>
            <div className="text-[10.5px] text-ink-muted">
              {isPreview ? t('row.candidates') : t('row.contents')}
            </div>
          </div>
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {formatNumber(run.counts.comments, i18n.language)}
              {commentLimit > 0 && (
                <span className="text-[13px] font-normal text-ink-faint">
                  /{formatNumber(commentLimit, i18n.language)}
                </span>
              )}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('row.comments')}</div>
          </div>
        </div>

        <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px]">
          <MetaRow label={t('detail.module')} value={t('module.social')} />
          <MetaRow label={t('row.started')} value={formatRecordDate(run.started_at, i18n.language)} />
          <MetaRow
            label={t('row.finished')}
            value={run.finished_at ? formatRecordDate(run.finished_at, i18n.language) : '—'}
          />
          <MetaRow label={t('row.elapsed')} value={elapsedText(run, now)} />
          <MetaRow label={t('row.source')} value={t(`source.${sourceOf(run)}`)} />
          <MetaRow label={t('row.format')} value={saveLabel} />
          <MetaRow
            label={t('row.targets')}
            value={
              run.targets?.unit === 'content'
                ? t('row.detailCount', { count: targetCount })
                : t('row.targetCount', { count: targetCount })
            }
          />
        </dl>

        {reasonText && (
          <p
            className={cn(
              'mt-3 rounded-md border px-2.5 py-2 text-[11.5px] leading-5',
              reasonClass(run),
            )}
          >
            {reasonText}
            {run.stop_detail && run.state !== 'retried' && (
              <span className="ml-1 opacity-70">({run.stop_detail})</span>
            )}
          </p>
        )}

        <div className="mt-3 border-t border-line pt-3">
          <div className="text-[11px] text-ink-muted">{t('detail.queries')}</div>
          {run.queries.length > 0 ? (
            <ul className="mt-1.5 max-h-32 space-y-1 overflow-y-auto pr-1">
              {run.queries.map((query, index) => {
                const title = String(run.titles?.[query] ?? '').trim()
                return (
                  <li key={`${query}-${index}`} className="min-w-0">
                    {run.crawler_type === 'creator' ? (
                      <div
                        title={query}
                        className="truncate text-[11.5px] leading-5 text-ink-secondary"
                      >
                        {creatorName(query, run.platform)}
                      </div>
                    ) : (
                      <>
                        <div
                          title={title ? `${title}\n${query}` : query}
                          className="truncate text-[11.5px] leading-5 text-ink-secondary"
                        >
                          {title || linkLabel(query)}
                        </div>
                        {title && (
                          <div
                            title={query}
                            className="truncate font-mono text-[10px] leading-4 text-ink-faint"
                          >
                            {linkLabel(query)}
                          </div>
                        )}
                      </>
                    )}
                  </li>
                )
              })}
            </ul>
          ) : (
            <p className="mt-1 text-[11.5px] text-ink-faint">{t('row.noQueries')}</p>
          )}
        </div>

        {failures.length > 0 && (
          <div className="mt-3 border-t border-line pt-3">
            <div className="text-[11px] text-ink-muted">
              {t('detail.failures', { count: failures.length })}
            </div>
            <ul className="mt-1.5 max-h-40 space-y-1.5 overflow-y-auto pr-1">
              {failures.map((failure, index) => (
                <li key={`${failure.target}-${index}`}>
                  <div
                    title={failure.target}
                    className="truncate font-mono text-[10.5px] leading-4 text-ink-faint"
                  >
                    {failure.target}
                  </div>
                  <div className="text-[11.5px] leading-5">
                    <span className="text-warn">
                      {t(`detail.reason.${failure.reason}`, { defaultValue: failure.reason })}
                    </span>
                    {failure.detail ? (
                      <span className="ml-1 text-ink-muted">({failure.detail})</span>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-stretch gap-2">
          {run.state === 'running' ? (
            <>
              <Button
                variant="destructive"
                size="sm"
                className="h-8 flex-1"
                onClick={() => stopCrawler(run.platform ?? undefined)}
                disabled={isStopping || Boolean(run.stopping)}
              >
                {isStopping ? <Loader2 className="animate-spin" /> : <Square />}
                {t('detail.stop')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="h-8 flex-1"
                onClick={() => onShowLogs(run)}
              >
                <ScrollText />
                {t('detail.viewLogs')}
              </Button>
            </>
          ) : (
            <>
              {(run.state === 'failed' || run.state === 'completed') && (
                <Button
                  size="sm"
                  className="h-8 flex-1"
                  onClick={() => retryRun(run.run_id)}
                  disabled={isRetrying || live}
                  title={
                    resumePage > 0
                      ? t('detail.resumeHint', { page: resumePage, keyword: resumeKeyword })
                      : undefined
                  }
                >
                  {isRetrying ? <Loader2 className="animate-spin" /> : <RotateCcw />}
                  {resumePage > 0
                    ? t('detail.resume')
                    : run.state === 'completed'
                      ? t('detail.runAgain')
                      : t('detail.retry')}
                </Button>
              )}
              {hasRecords && (
                <Button
                  variant="default"
                  size="sm"
                  className="h-8 flex-1"
                  onClick={() => onShowData(run.library_material_id || `run:${run.run_id}`)}
                >
                  {t('detail.viewData')}
                  <ArrowUpRight />
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                className="h-8 flex-1"
                onClick={() => onShowLogs(run)}
              >
                <ScrollText />
                {t('detail.viewLogs')}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto h-8 text-ink-muted hover:bg-bad-soft hover:text-bad"
                onClick={() => onRemove(run)}
              >
                <Trash2 />
                {t('detail.remove')}
              </Button>
            </>
          )}
        </div>
        {(run.state === 'failed' || run.state === 'completed') && live && (
          <p className="mt-2 text-[11px] text-ink-muted">{t('detail.retryBusy')}</p>
        )}
      </div>
    </DetailShell>
  )
}

function VideoDetail({
  task,
  onShowData,
  onRemove,
}: {
  task: VideoSiteDownloadTask
  onShowData: (target?: string) => void
  onRemove: (task: VideoSiteDownloadTask) => void
}) {
  const { t, i18n } = useTranslation('tasks')
  const { t: tv } = useTranslation('videoSite')
  const { mutate: pause, isPending: pausing } = usePauseVideoTask()
  const { mutate: resume, isPending: resuming } = useResumeVideoTask()
  const { mutate: cancel, isPending: canceling } = useCancelVideoTask()
  const active = task.status === 'running'
  const now = useNow(active)
  const platform = tv(`platform.${task.platform}`, { defaultValue: task.platform })
  const percent = videoProgress(task)
  const size = videoSize(task)
  const started = task.started_at || task.created_at
  const finished = task.finished_at
  const elapsed = started
    ? formatDuration(started, finished ? new Date(finished).getTime() : now)
    : '—'
  const finishedCount = `${task.finished}/${task.total}`
  const firstCompletedJobId =
    task.status === 'completed' && task.finished > 0
      ? task.items.find((item) => item.status === 'completed' && item.job_id)?.job_id
      : undefined

  return (
    <DetailShell state={videoState(task.status)} percent={percent} progressTitle={t('row.progressTitle')}>
      <div className="px-4 py-3.5">
        <div className="text-[13px] font-medium text-ink">
          {platform}
          <span className="text-ink-secondary"> · {task.title}</span>
        </div>
        <div className="num mt-0.5 text-[10.5px] text-ink-faint">{task.id}</div>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {task.finished}
              <span className="text-[13px] font-normal text-ink-faint">/{task.total}</span>
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('video.episodes')}</div>
          </div>
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {formatBytes(size)}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('web.size')}</div>
          </div>
        </div>

        {percent !== null && (task.status === 'running' || task.status === 'paused') && (
          <div className="mt-3">
            <div className="h-1.5 overflow-hidden rounded-full bg-app-surface-3">
              <div className="h-full rounded-full bg-info" style={{ width: `${percent}%` }} />
            </div>
            <div className="num mt-1 flex justify-between text-[10.5px] text-ink-faint">
              <span>{finishedCount}</span>
              <span>{percent}%</span>
            </div>
          </div>
        )}

        <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px]">
          <MetaRow label={t('detail.module')} value={t('module.video')} />
          <MetaRow label={t('row.started')} value={formatRecordDate(started, i18n.language)} />
          <MetaRow
            label={t('row.finished')}
            value={finished ? formatRecordDate(finished, i18n.language) : '—'}
          />
          <MetaRow label={t('row.elapsed')} value={elapsed} />
          <MetaRow label={t('video.failedCount')} value={String(task.failed)} />
        </dl>

        {task.notice && (
          <p className="mt-3 rounded-md border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11.5px] leading-5 text-warn">
            {task.notice}
          </p>
        )}

        <div className="mt-3 border-t border-line pt-3">
          <div className="text-[11px] text-ink-muted">
            {t('video.targets')} · {t('video.targetCount', { count: task.total })}
          </div>
          <ul className="mt-1.5 max-h-44 space-y-1 overflow-y-auto pr-1">
            {task.items.map((item) => (
              <li
                key={`${item.index}-${item.job_id}`}
                className="flex items-center justify-between gap-2 text-[11.5px] leading-5"
              >
                <span className="min-w-0 truncate text-ink-secondary" title={item.title}>
                  {item.title || t('video.episodeFallback', { index: item.index })}
                </span>
                <span
                  className={cn(
                    'flex-shrink-0 text-[10.5px]',
                    item.status === 'failed'
                      ? 'text-bad'
                      : item.status === 'completed'
                        ? 'text-good'
                        : 'text-ink-faint',
                  )}
                  title={item.error || undefined}
                >
                  {t(`video.${videoItemStatusKey(item.status)}`)}
                </span>
              </li>
            ))}
          </ul>
        </div>

        <div className="mt-3 flex items-stretch gap-2">
          {task.status === 'running' && (
            <>
              <Button
                variant="destructive"
                size="sm"
                className="h-8 flex-1"
                onClick={() => cancel(task.id)}
                disabled={canceling}
              >
                {canceling ? <Loader2 className="animate-spin" /> : <Square />}
                {t('video.cancel')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="h-8 flex-1"
                onClick={() => pause(task.id)}
                disabled={pausing}
              >
                {pausing ? <Loader2 className="animate-spin" /> : <Pause />}
                {t('video.pause')}
              </Button>
            </>
          )}
          {task.status === 'paused' && (
            <>
              <Button
                size="sm"
                className="h-8 flex-1"
                onClick={() => resume(task.id)}
                disabled={resuming}
              >
                {resuming ? <Loader2 className="animate-spin" /> : <Play />}
                {t('video.resume')}
              </Button>
              <Button
                variant="destructive"
                size="sm"
                className="h-8 flex-1"
                onClick={() => cancel(task.id)}
                disabled={canceling}
              >
                {canceling ? <Loader2 className="animate-spin" /> : <Square />}
                {t('video.cancel')}
              </Button>
            </>
          )}
          {task.status !== 'running' && task.status !== 'paused' && (
            <>
              {firstCompletedJobId && (
                <Button
                  variant="default"
                  size="sm"
                  className="h-8 flex-1"
                  onClick={() => onShowData(`video:${firstCompletedJobId}`)}
                >
                  {t('detail.viewData')}
                  <ArrowUpRight />
                </Button>
              )}
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto h-8 text-ink-muted hover:bg-bad-soft hover:text-bad"
                onClick={() => onRemove(task)}
              >
                <Trash2 />
                {t('video.remove')}
              </Button>
            </>
          )}
        </div>
      </div>
    </DetailShell>
  )
}

function WebDetail({
  job,
  onShowData,
  onRemove,
}: {
  job: LinkDownloadJob
  onShowData: (target?: string) => void
  onRemove: (job: LinkDownloadJob) => void
}) {
  const { t, i18n } = useTranslation('tasks')
  const { mutate: cancel, isPending: canceling } = useCancelDownloadJob()
  const { mutate: pause, isPending: pausing } = usePauseDownloadJob()
  const { mutate: resume, isPending: resuming } = useResumeDownloadJob()
  const { mutate: retry, isPending: retrying } = useRetryDownloadJob()
  const { mutate: requeue, isPending: requeueing } = useRequeueDownloadJob()
  const { mutate: front, isPending: fronting } = useFrontDownloadJob()
  const state = WEB_STATE[job.status]
  const percent = webProgress(job)
  const active = job.status === 'downloading' || job.status === 'merging' || job.status === 'queued'
  const now = useNow(active)
  const started = job.created_at
  const elapsed = started
    ? formatDuration(job.created_at, job.finished_at ? new Date(job.finished_at).getTime() : now)
    : '—'
  const busy = canceling || pausing || resuming || retrying || requeueing || fronting
  const canViewDetail =
    job.status === 'completed' &&
    ((job.size ?? 0) > 0 || (job.downloaded ?? 0) > 0) &&
    !job.vault_deleted

  return (
    <DetailShell state={state} percent={percent} progressTitle={t('row.progressTitle')}>
      <div className="px-4 py-3.5">
        <div className="text-[13px] font-medium text-ink">{job.title}</div>
        <div className="num mt-0.5 text-[10.5px] text-ink-faint">
          {job.id}
          {hostOf(job.url) ? ` · ${hostOf(job.url)}` : ''}
        </div>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {percent !== null ? `${percent}%` : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('row.contents')}</div>
          </div>
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {formatBytes(job.size || job.downloaded)}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('web.size')}</div>
          </div>
        </div>

        {percent !== null && (job.status === 'downloading' || job.status === 'merging') && (
          <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
            <div className="h-full rounded-full bg-info" style={{ width: `${percent}%` }} />
          </div>
        )}

        <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px]">
          <MetaRow label={t('detail.module')} value={job.catalog === 'social' ? t('module.social') : t('web.module')} />
          <MetaRow label={t('row.started')} value={formatRecordDate(started, i18n.language)} />
          <MetaRow
            label={t('row.finished')}
            value={job.finished_at ? formatRecordDate(job.finished_at, i18n.language) : '—'}
          />
          <MetaRow label={t('row.elapsed')} value={elapsed} />
          <MetaRow label={t('web.quality')} value={job.quality || '—'} />
          <MetaRow label={t('web.file')} value={job.filename || t('web.noFile')} />
          <MetaRow label={t('web.target')} value={job.url || '—'} />
        </dl>

        {job.status === 'queued' && (
          <p className="mt-3 rounded-md border border-info/25 bg-info-soft px-2.5 py-2 text-[11.5px] leading-5 text-info">
            {t('web.queuedHint')}
          </p>
        )}
        {job.status === 'rejected' && (
          <p className="mt-3 rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11.5px] leading-5 text-bad">
            {t('web.rejectedHint', { reason: job.error || t('queue.full') })}
          </p>
        )}
        {job.status === 'failed' && (job.error || errorCopyKey(job)) && (() => {
          const key = errorCopyKey(job)
          return (
            <div className="mt-3 rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11.5px] leading-5 text-bad">
              <p>{key ? t(key) : job.error}</p>
              {key && <p className="mt-0.5 opacity-80">{t(`${key}Hint`)}</p>}
            </div>
          )
        })()}
        {job.attempts > 0 && job.status !== 'rejected' && (
          <p className="mt-2 text-[11px] text-ink-muted">
            {t('rules.retry', { ns: 'settings' })} · {job.attempts}
          </p>
        )}

        <div className="mt-3 flex items-stretch gap-2">
          {(job.status === 'downloading' || job.status === 'merging') && (
            <>
              <Button
                variant="destructive"
                size="sm"
                className="h-8 flex-1"
                onClick={() => cancel(job.id)}
                disabled={busy}
              >
                {canceling ? <Loader2 className="animate-spin" /> : <Square />}
                {t('web.cancel')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="h-8 flex-1"
                onClick={() => pause(job.id)}
                disabled={busy}
              >
                {pausing ? <Loader2 className="animate-spin" /> : <Pause />}
                {t('web.pause')}
              </Button>
            </>
          )}
          {job.status === 'paused' && (
            <>
              <Button
                size="sm"
                className="h-8 flex-1"
                onClick={() => resume(job.id)}
                disabled={busy}
              >
                {resuming ? <Loader2 className="animate-spin" /> : <Play />}
                {t('web.resume')}
              </Button>
              <Button
                variant="destructive"
                size="sm"
                className="h-8 flex-1"
                onClick={() => cancel(job.id)}
                disabled={busy}
              >
                {canceling ? <Loader2 className="animate-spin" /> : <Square />}
                {t('web.cancel')}
              </Button>
            </>
          )}
          {job.status === 'queued' && (
            <>
              <Button
                size="sm"
                className="h-8 flex-1"
                onClick={() => front(job.id)}
                disabled={busy}
              >
                {fronting ? <Loader2 className="animate-spin" /> : <ChevronsUp />}
                {t('web.front')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="h-8 flex-1"
                onClick={() => cancel(job.id)}
                disabled={busy}
              >
                {canceling ? <Loader2 className="animate-spin" /> : <Square />}
                {t('web.cancel')}
              </Button>
            </>
          )}
          {job.status === 'rejected' && (
            <Button
              size="sm"
              className="h-8 flex-1"
              onClick={() => requeue(job.id)}
              disabled={busy}
            >
              {requeueing ? <Loader2 className="animate-spin" /> : <RotateCcw />}
              {t('web.requeue')}
            </Button>
          )}
          {job.status === 'failed' && (
            <>
              <Button
                size="sm"
                className="h-8 flex-1"
                onClick={() => retry(job.id)}
                disabled={busy}
              >
                {retrying ? <Loader2 className="animate-spin" /> : <RotateCcw />}
                {t('web.retry')}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto h-8 text-ink-muted hover:bg-bad-soft hover:text-bad"
                onClick={() => onRemove(job)}
              >
                <Trash2 />
                {t('web.remove')}
              </Button>
            </>
          )}
          {(job.status === 'completed' || job.status === 'canceled') && (
            <>
              {canViewDetail && (
                <Button
                  variant="default"
                  size="sm"
                  className="h-8 flex-1"
                  onClick={() => onShowData(`web:${job.id}`)}
                >
                  {t('detail.viewData')}
                  <ArrowUpRight />
                </Button>
              )}
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto h-8 text-ink-muted hover:bg-bad-soft hover:text-bad"
                onClick={() => onRemove(job)}
              >
                <Trash2 />
                {t('web.remove')}
              </Button>
            </>
          )}
        </div>
      </div>
    </DetailShell>
  )
}

function MusicDetail({
  job,
  onRemove,
  onShowData,
}: {
  job: MusicJob
  onRemove: (job: MusicJob) => void
  onShowData: (target?: string) => void
}) {
  const { t, i18n } = useTranslation('tasks')
  const { t: tm } = useTranslation('music')
  const queryClient = useQueryClient()
  const [canceling, setCanceling] = useState(false)
  const [opening, setOpening] = useState(false)
  const state = musicState(job.status)
  const percent = musicProgress(job)
  const active = job.status === 'waiting' || job.status === 'downloading'
  const now = useNow(active)
  const started = job.started_at || job.created_at
  const elapsed = started
    ? formatDuration(started, job.finished_at ? new Date(job.finished_at).getTime() : now)
    : '—'
  const size = job.size || job.downloaded
  const quality =
    job.quality && job.quality !== 'unknown'
      ? tm(`quality.${job.quality}`, { defaultValue: job.quality.toUpperCase() })
      : job.quality
        ? tm('queue.unknownQuality')
        : '—'

  const cancelJob = async () => {
    setCanceling(true)
    try {
      await musicApi.cancelJob(job.id)
      await queryClient.invalidateQueries({ queryKey: ['musicJobs'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setCanceling(false)
    }
  }

  const openFile = async () => {
    setOpening(true)
    try {
      await musicApi.openFolder(job.path)
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setOpening(false)
    }
  }

  return (
    <DetailShell state={state} percent={percent} progressTitle={t('row.progressTitle')}>
      <div className="px-4 py-3.5">
        <div className="text-[13px] font-medium text-ink">{job.title}</div>
        <div className="mt-0.5 text-[10.5px] text-ink-faint">
          {[job.artist, tm(`tab.${job.platform}`)].filter(Boolean).join(' · ')}
        </div>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {percent !== null ? `${percent}%` : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('music.progress')}</div>
          </div>
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {size > 0 ? formatBytes(size) : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('music.size')}</div>
          </div>
        </div>

        {job.status === 'downloading' && (
          <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
            <div className="h-full rounded-full bg-info" style={{ width: `${percent ?? 0}%` }} />
          </div>
        )}

        <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px]">
          <MetaRow label={t('detail.module')} value={t('module.music')} />
          <MetaRow label={t('music.platform')} value={tm(`tab.${job.platform}`)} />
          <MetaRow label={t('music.quality')} value={quality} />
          <MetaRow
            label={t('row.started')}
            value={started ? formatRecordDate(started, i18n.language) : '—'}
          />
          <MetaRow
            label={t('row.finished')}
            value={job.finished_at ? formatRecordDate(job.finished_at, i18n.language) : '—'}
          />
          <MetaRow label={t('row.elapsed')} value={elapsed} />
          <MetaRow label={t('music.file')} value={job.path || t('music.noFile')} />
          {job.has_lyrics && <MetaRow label={t('music.lyrics')} value={t('music.included')} />}
          {job.has_cover && <MetaRow label={t('music.cover')} value={t('music.included')} />}
        </dl>

        {job.status === 'waiting' && (
          <p className="mt-3 rounded-md border border-info/25 bg-info-soft px-2.5 py-2 text-[11.5px] leading-5 text-info">
            {t('music.waitingHint')}
          </p>
        )}
        {job.status === 'failed' && job.error && (
          <p className="mt-3 rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11.5px] leading-5 text-bad">
            {job.error}
          </p>
        )}

        <div className="mt-3 flex items-stretch gap-2">
          {active && (
            <Button
              variant="destructive"
              size="sm"
              className="h-8 flex-1"
              onClick={() => void cancelJob()}
              disabled={canceling}
            >
              {canceling ? <Loader2 className="animate-spin" /> : <Square />}
              {t('music.cancel')}
            </Button>
          )}
          {job.status === 'completed' && job.path && (
            <>
              <Button
                variant="default"
                size="sm"
                className="h-8 flex-1"
                onClick={() => onShowData(musicMaterialTarget(job.path))}
              >
                {t('detail.viewData')}
                <ArrowUpRight />
              </Button>
              <Button size="sm" className="h-8 flex-1" onClick={() => void openFile()} disabled={opening}>
                {opening ? <Loader2 className="animate-spin" /> : <FolderOpen />}
                {t('music.openFolder')}
              </Button>
            </>
          )}
          {!active && (
            <Button
              variant="ghost"
              size="sm"
              className="ml-auto h-8 text-ink-muted hover:bg-bad-soft hover:text-bad"
              onClick={() => onRemove(job)}
            >
              <Trash2 />
              {t('music.remove')}
            </Button>
          )}
        </div>
      </div>
    </DetailShell>
  )
}

function SubtitleDetail({ task }: { task: SubtitleTask }) {
  const { t, i18n } = useTranslation('tasks')
  const { t: tl } = useTranslation('library')
  const queryClient = useQueryClient()
  const [canceling, setCanceling] = useState(false)
  const state = subtitleState(task.status)
  const percent = subtitleProgress(task)
  const active = task.status === 'processing' || task.status === 'queued'
  const now = useNow(active)
  const elapsed = formatDuration(
    task.created_at,
    task.finished_at ? new Date(task.finished_at).getTime() : now,
  )
  const stageKey = (SUBTITLE_STAGES as readonly string[]).includes(task.stage)
    ? `subtitle.stage.${task.stage}`
    : 'subtitle.stage.queued'

  const cancelTask = async () => {
    setCanceling(true)
    try {
      await subtitleApi.cancel(task.id)
      await queryClient.invalidateQueries({ queryKey: ['subtitleTasks'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setCanceling(false)
    }
  }

  return (
    <DetailShell state={state} percent={percent} progressTitle={t('row.progressTitle')}>
      <div className="px-4 py-3.5">
        <div className="text-[13px] font-medium text-ink">{task.title || task.filename}</div>
        <div
          className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint"
          title={task.filename}
        >
          {task.filename}
        </div>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {percent !== null ? `${percent}%` : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('subtitle.progress')}</div>
          </div>
          <div>
            <div className="text-[24px] font-semibold leading-7 text-ink">
              {tl(`subtitle.lang.${task.target}`)}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('subtitle.target')}</div>
          </div>
        </div>

        {active && (
          <div className="mt-3">
            <div className="text-[11.5px] text-ink-secondary">{tl(stageKey)}</div>
            <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
              <div
                className="h-full rounded-full bg-info transition-[width] duration-500"
                style={{ width: `${percent ?? 0}%` }}
              />
            </div>
          </div>
        )}

        <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px]">
          <MetaRow label={t('detail.module')} value={t('module.subtitle')} />
          <MetaRow label={t('subtitle.model')} value={tl(`subtitle.modelShort.${task.model}`)} />
          <MetaRow
            label={t('subtitle.keepSource')}
            value={task.keep_source ? t('subtitle.keepYes') : t('subtitle.keepNo')}
          />
          {task.duration > 0 && (
            <MetaRow
              label={t('subtitle.videoDuration')}
              value={tl('subtitle.duration', { seconds: Math.round(task.duration) })}
            />
          )}
          <MetaRow
            label={t('row.started')}
            value={formatRecordDate(task.created_at, i18n.language)}
          />
          <MetaRow
            label={t('row.finished')}
            value={task.finished_at ? formatRecordDate(task.finished_at, i18n.language) : '—'}
          />
          <MetaRow label={t('row.elapsed')} value={elapsed} />
          <MetaRow
            label={t('subtitle.files')}
            value={task.outputs.length > 0 ? task.outputs.join(', ') : t('subtitle.noFiles')}
          />
        </dl>

        {task.status === 'failed' && task.error && (
          <p className="mt-3 rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11.5px] leading-5 text-bad">
            {task.error}
          </p>
        )}

        <div className="mt-3 flex items-stretch gap-2">
          {active && (
            <Button
              variant="destructive"
              size="sm"
              className="h-8 flex-1"
              onClick={() => void cancelTask()}
              disabled={canceling}
            >
              {canceling ? <Loader2 className="animate-spin" /> : <Square />}
              {t('subtitle.cancel')}
            </Button>
          )}
        </div>
      </div>
    </DetailShell>
  )
}

function SummaryDetail({ task }: { task: SummaryTask }) {
  const { t, i18n } = useTranslation('tasks')
  const queryClient = useQueryClient()
  const [canceling, setCanceling] = useState(false)
  const [open, setOpen] = useState(false)
  const state = summaryState(task.status)
  const percent = summaryProgress(task)
  const active = task.status === 'processing' || task.status === 'queued'
  const now = useNow(active)
  const elapsed = formatDuration(
    task.created_at,
    task.finished_at ? new Date(task.finished_at).getTime() : now,
  )
  const stageKey = (SUMMARY_STAGES as readonly string[]).includes(task.stage)
    ? `summary.stage.${task.stage}`
    : 'summary.stage.queued'

  const cancelTask = async () => {
    setCanceling(true)
    try {
      await summaryApi.cancel(task.id)
      await queryClient.invalidateQueries({ queryKey: ['summaryTasks'] })
      await queryClient.invalidateQueries({ queryKey: ['summaryLookup'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setCanceling(false)
    }
  }

  return (
    <DetailShell state={state} percent={percent} progressTitle={t('row.progressTitle')}>
      <div className="px-4 py-3.5">
        <div className="text-[13px] font-medium text-ink">
          {/^\d{6,}$/.test(task.title || '')
            ? t('summary.fallbackTitle')
            : task.title || task.filename}
        </div>
        <div
          className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint"
          title={task.filename}
        >
          {task.filename}
        </div>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {percent !== null ? `${percent}%` : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('summary.progress')}</div>
          </div>
          <div>
            <div className="num font-mono text-[18px] font-semibold leading-7 text-ink">
              {task.duration > 0 ? formatEta(task.duration) : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('summary.videoDuration')}</div>
          </div>
        </div>

        {active && (
          <div className="mt-3">
            <div className="text-[11.5px] text-ink-secondary">{t(stageKey)}</div>
            <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
              <div
                className="h-full rounded-full bg-good transition-[width] duration-500"
                style={{ width: `${percent ?? 0}%` }}
              />
            </div>
          </div>
        )}

        <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px]">
          <MetaRow label={t('detail.module')} value={t('module.summary')} />
          {task.provider && <MetaRow label={t('summary.provider')} value={task.provider} />}
          {task.model && <MetaRow label={t('summary.model')} value={task.model} />}
          <MetaRow
            label={t('row.started')}
            value={formatRecordDate(task.created_at, i18n.language)}
          />
          <MetaRow
            label={t('row.finished')}
            value={task.finished_at ? formatRecordDate(task.finished_at, i18n.language) : '—'}
          />
          <MetaRow label={t('row.elapsed')} value={elapsed} />
        </dl>

        {task.status === 'failed' && task.error && (
          <p className="mt-3 rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11.5px] leading-5 text-bad">
            {task.error}
          </p>
        )}

        <div className="mt-3 flex items-stretch gap-2">
          {active && (
            <Button
              variant="destructive"
              size="sm"
              className="h-8 flex-1"
              onClick={() => void cancelTask()}
              disabled={canceling}
            >
              {canceling ? <Loader2 className="animate-spin" /> : <Square />}
              {t('summary.cancel')}
            </Button>
          )}
          {task.status === 'completed' && (
            <Button size="sm" className="h-8 flex-1" onClick={() => setOpen(true)}>
              <ScrollText />
              {t('summary.open')}
            </Button>
          )}
        </div>
      </div>
      <SummaryDialog
        path={task.ref}
        title={task.title || task.filename}
        open={open}
        onOpenChange={setOpen}
      />
    </DetailShell>
  )
}

function TtsDetail({ task }: { task: TtsTask }) {
  const { t, i18n } = useTranslation('tasks')
  const queryClient = useQueryClient()
  const [canceling, setCanceling] = useState(false)
  const [playing, setPlaying] = useState(false)
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const state = ttsState(task.status)
  const percent = ttsProgress(task)
  const active = task.status === 'processing' || task.status === 'queued'
  const playable = task.sentence_done > 0 && (task.output_size ?? 0) > 0
  const now = useNow(active)
  const elapsed = formatDuration(
    task.created_at,
    task.finished_at ? new Date(task.finished_at).getTime() : now,
  )
  const stageKey = (TTS_STAGES as readonly string[]).includes(task.stage)
    ? `tts.stage.${task.stage}`
    : 'tts.stage.queued'

  const togglePlay = () => {
    const audio = audioRef.current
    if (!audio) return
    if (playing) {
      audio.pause()
      return
    }
    audio.src = ttsApi.audioUrl(task.id)
    audio.play().then(
      () => setPlaying(true),
      () => setPlaying(false),
    )
  }

  const cancelTask = async () => {
    setCanceling(true)
    try {
      await ttsApi.cancel(task.id)
      await queryClient.invalidateQueries({ queryKey: ['ttsTasks'] })
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setCanceling(false)
    }
  }

  return (
    <DetailShell state={state} percent={percent} progressTitle={t('row.progressTitle')}>
      <audio ref={audioRef} className="hidden" onEnded={() => setPlaying(false)} />
      <div className="px-4 py-3.5">
        <div className="text-[13px] font-medium text-ink">
          {task.title || task.output_name || t('module.tts')}
        </div>
        <div
          className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint"
          title={task.output_path}
        >
          {task.output_path || t('tts.noOutput')}
        </div>

        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {percent !== null ? `${percent}%` : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('tts.progress')}</div>
          </div>
          <div>
            <div className="num font-mono text-[24px] font-semibold leading-7 text-ink">
              {task.sentence_total > 0 ? `${task.sentence_done}/${task.sentence_total}` : '—'}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('tts.sentences')}</div>
          </div>
        </div>

        {active && (
          <div className="mt-3">
            <div className="text-[11.5px] text-ink-secondary">{t(stageKey)}</div>
            <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-app-surface-3">
              <div
                className="h-full rounded-full bg-info transition-[width] duration-500"
                style={{ width: `${percent ?? 0}%` }}
              />
            </div>
            {task.current_sentence && (
              <p className="mt-2 line-clamp-2 rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5 text-[11.5px] leading-5 text-ink-secondary">
                {task.current_sentence}
              </p>
            )}
          </div>
        )}

        <dl className="mt-3 space-y-1.5 border-t border-line pt-3 text-[11.5px]">
          <MetaRow label={t('detail.module')} value={t('module.tts')} />
          {task.voice_name && <MetaRow label={t('tts.voice')} value={task.voice_name} />}
          <MetaRow label={t('tts.format')} value={task.format.toUpperCase()} />
          {task.speed !== 1 && <MetaRow label={t('tts.speed')} value={`${task.speed}x`} />}
          <MetaRow
            label={t('row.started')}
            value={formatRecordDate(task.created_at, i18n.language)}
          />
          <MetaRow
            label={t('row.finished')}
            value={task.finished_at ? formatRecordDate(task.finished_at, i18n.language) : '—'}
          />
          <MetaRow label={t('row.elapsed')} value={elapsed} />
          <MetaRow
            label={t('tts.size')}
            value={task.output_size ? formatBytes(task.output_size) : '—'}
          />
        </dl>

        {task.status === 'failed' && task.error && (
          <p className="mt-3 rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11.5px] leading-5 text-bad">
            {task.error}
          </p>
        )}

        {playable && (
          <div className="mt-3 flex items-stretch gap-2">
            <Button variant="outline" size="sm" className="h-8 flex-1" onClick={togglePlay}>
              {playing ? <Pause /> : <Play />}
              {t('tts.listen')}
            </Button>
            {task.status === 'completed' && (
              <Button variant="ghost" size="sm" className="h-8 flex-1" asChild>
                <a href={`${ttsApi.audioUrl(task.id)}?download=1`} download>
                  <Download />
                  {t('tts.export')}
                </a>
              </Button>
            )}
          </div>
        )}

        {active && playable && (
          <p className="mt-2 text-[10.5px] leading-5 text-ink-muted">{t('tts.liveHint')}</p>
        )}

        {active && (
          <div className="mt-3 flex items-stretch gap-2">
            <Button
              variant="destructive"
              size="sm"
              className="h-8 flex-1"
              onClick={() => void cancelTask()}
              disabled={canceling}
            >
              {canceling ? <Loader2 className="animate-spin" /> : <Square />}
              {t('tts.cancel')}
            </Button>
          </div>
        )}
      </div>
    </DetailShell>
  )
}

function DownloadQueuePanel({
  onGoPlatformConfig,
}: {
  onGoPlatformConfig?: (platform?: string) => void
}) {
  const { t, i18n } = useTranslation('tasks')
  const { data, isLoading, isError } = useDownloadQueue()
  const { mutate: setPaused, isPending: pausing } = usePauseDownloadQueue()
  const { mutate: clearQueue, isPending: clearing } = useClearDownloadQueue()
  const { mutate: requeue, isPending: requeueing } = useRequeueDownloadJob()
  const { mutate: front, isPending: fronting } = useFrontDownloadJob()
  const { mutate: cancel, isPending: canceling } = useCancelDownloadJob()
  const { mutate: pauseJob, isPending: pausingJob } = usePauseDownloadJob()
  const { mutate: resumeJob, isPending: resumingJob } = useResumeDownloadJob()
  const [tab, setTab] = useState<'run' | 'queue' | 'rejected'>('run')
  const [detailId, setDetailId] = useState<string | null>(null)
  const detailRef = useRef<LinkDownloadJob | null>(null)
  const now = useNow(Boolean(data && (data.stats.running > 0 || data.stats.queued > 0)))

  const stats = data?.stats
  const capacity = stats?.capacity ?? 0
  const queued = stats?.queued ?? 0
  const paused = data?.paused ?? false
  const full = capacity > 0 && queued >= capacity
  const mode = paused
    ? { label: t('queue.paused'), tone: 'warn' as const }
    : capacity === 0
      ? { label: t('queue.closed'), tone: 'muted' as const }
      : full
        ? { label: t('queue.full'), tone: 'warn' as const }
        : { label: t('queue.live'), tone: 'live' as const }

  const queueCells = Math.min(capacity, 24)
  const filledCells = capacity > 0 ? Math.min(queueCells, Math.round((queued / capacity) * queueCells)) : 0

  const list = tab === 'run' ? data?.running ?? [] : tab === 'queue' ? data?.queued ?? [] : data?.rejected ?? []
  const allJobs = useMemo(
    () => [...(data?.running ?? []), ...(data?.queued ?? []), ...(data?.rejected ?? [])],
    [data],
  )
  const resolvedDetail = detailId ? allJobs.find((job) => job.id === detailId) : undefined
  useEffect(() => {
    if (resolvedDetail) detailRef.current = resolvedDetail
  }, [resolvedDetail])
  const detailJob = resolvedDetail ?? (detailId ? detailRef.current : null)

  const sourceLabel = (job: LinkDownloadJob) =>
    job.entry === 'video'
      ? t('queue.sourceVideo')
      : job.manual
        ? t('queue.sourceManual')
        : t('queue.sourceWeb')

  const emptyText =
    tab === 'run'
      ? t('queue.emptyRunning')
      : tab === 'queue'
        ? t('queue.emptyQueued')
        : t('queue.emptyRejected')

  return (
    <>
      <section className="panel p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-[13.5px] font-semibold text-ink">{t('queue.title')}</h2>
        <span
          className={cn(
            'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10.5px]',
            mode.tone === 'warn'
              ? 'border-warn/25 bg-warn-soft text-warn'
              : 'border-line bg-app-surface-2 text-ink-secondary',
          )}
        >
          <span
            className={cn(
              'h-1.5 w-1.5 rounded-full',
              mode.tone === 'warn' ? 'bg-warn' : mode.tone === 'live' ? 'bg-good animate-pulse-soft' : 'bg-ink-faint',
            )}
          />
          {mode.label}
        </span>
        <span className="rounded border border-line bg-app-surface-3 px-1.5 py-px text-[10px] text-ink-muted">
          {t('queue.shared')}
        </span>
        <div className="ml-auto flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setPaused(!paused)}
            disabled={pausing || !data}
          >
            {paused ? <Play /> : <Pause />}
            {paused ? t('queue.resume') : t('queue.pause')}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => clearQueue()}
            disabled={clearing || !data || queued === 0}
          >
            {clearing ? <Loader2 className="animate-spin" /> : <X />}
            {t('queue.clear')}
          </Button>
        </div>
      </div>

      {paused && (
        <div className="mt-3 flex items-center gap-2 rounded-md border border-warn/25 bg-warn-soft px-2.5 py-1.5 text-[11.5px] text-ink-secondary">
          <span className="h-1.5 w-1.5 rounded-full bg-warn" />
          <span className="text-warn">{t('queue.pausedNote')}</span>
        </div>
      )}

      {isError ? (
        <p className="mt-4 text-[11.5px] text-ink-muted">{t('queue.loadFailed')}</p>
      ) : isLoading || !data || !stats ? (
        <div className="flex items-center justify-center gap-2 py-8 text-[11.5px] text-ink-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          {t('action.loading', { ns: 'common' })}
        </div>
      ) : (
        <>
          <div className="mt-3 grid overflow-hidden rounded-lg border border-line bg-app-surface-2 sm:grid-cols-2 lg:grid-cols-4">
            <div className="border-b border-line px-3.5 py-2.5 sm:border-r lg:border-b-0">
              <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                <span className="h-1.5 w-1.5 rounded-full bg-good" />
                {t('queue.channel')}
              </div>
              <div className="num mt-0.5 flex items-baseline gap-1 font-mono text-[19px] font-semibold leading-6 text-ink">
                {stats.running}
                <s className="text-[12px] font-normal text-ink-faint no-underline">/ {stats.concurrency}</s>
              </div>
              <div className="mt-1.5 flex gap-0.5">
                {Array.from({ length: Math.max(stats.concurrency, 1) }).map((_, index) => (
                  <span
                    key={index}
                    className={cn(
                      'h-1.5 flex-1 rounded-sm border',
                      index < stats.running
                        ? 'border-good bg-good opacity-70'
                        : 'border-line bg-app-surface-3',
                    )}
                  />
                ))}
              </div>
            </div>

            <div className="border-b border-line px-3.5 py-2.5 lg:border-b-0 lg:border-r">
              <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                <span className="h-1.5 w-1.5 rounded-full bg-info" />
                {t('queue.queued')}
              </div>
              <div
                className={cn(
                  'num mt-0.5 flex items-baseline gap-1 font-mono text-[19px] font-semibold leading-6',
                  full ? 'text-warn' : 'text-ink',
                )}
              >
                {queued}
                <s className="text-[12px] font-normal text-ink-faint no-underline">/ {capacity}</s>
              </div>
              {capacity === 0 ? (
                <div className="mt-1.5 text-[10.5px] text-ink-faint">{t('queue.closedHint')}</div>
              ) : (
                <div className="mt-1.5 flex gap-px">
                  {Array.from({ length: queueCells }).map((_, index) => (
                    <span
                      key={index}
                      className={cn(
                        'h-1.5 flex-1 rounded-sm',
                        index < filledCells ? 'bg-info opacity-70' : 'bg-app-surface-3',
                      )}
                    />
                  ))}
                </div>
              )}
            </div>

            <div className="border-b border-line px-3.5 py-2.5 sm:border-r sm:border-b-0">
              <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                <span className="h-1.5 w-1.5 rounded-full bg-bad" />
                {t('queue.rejectedToday')}
              </div>
              <div className="num mt-0.5 flex items-baseline gap-1 font-mono text-[19px] font-semibold leading-6 text-ink">
                {stats.rejected_today}
              </div>
              <div className="mt-1.5 truncate text-[10.5px] text-ink-faint">{t('queue.rejectedHint')}</div>
            </div>

            <div className="px-3.5 py-2.5">
              <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                <span className="h-1.5 w-1.5 rounded-full bg-ink-faint" />
                {t('queue.mode')}
              </div>
              <div
                className={cn(
                  'mt-0.5 text-[15px] font-semibold leading-6',
                  mode.tone === 'warn' ? 'text-warn' : 'text-ink-secondary',
                )}
              >
                {mode.label}
              </div>
              <div className="mt-1 truncate text-[10.5px] text-ink-faint">
                {stats.same_site === 0
                  ? t('queue.modeSubUnlimited', { concurrency: stats.concurrency })
                  : t('queue.modeSub', {
                      concurrency: stats.concurrency,
                      same: stats.same_site,
                    })}
              </div>
            </div>
          </div>

          <div className="mt-3 flex items-center gap-1 border-b border-line">
            {(
              [
                { key: 'run' as const, label: t('queue.tabRunning'), count: data.running.length },
                { key: 'queue' as const, label: t('queue.tabQueued'), count: data.queued.length },
                {
                  key: 'rejected' as const,
                  label: t('queue.tabRejected'),
                  count: data.rejected.length,
                },
              ]
            ).map((item) => {
              const active = tab === item.key
              return (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setTab(item.key)}
                  aria-pressed={active}
                  className={cn(
                    '-mb-px flex items-center gap-1.5 border-b-2 px-2.5 py-2 text-[12px] transition-colors',
                    active
                      ? 'border-ink font-medium text-ink'
                      : 'border-transparent text-ink-muted hover:text-ink',
                  )}
                >
                  {item.label}
                  <span className="num text-[10.5px] tabular-nums text-ink-faint">{item.count}</span>
                </button>
              )
            })}
          </div>

          <div className="mt-1">
            {list.length === 0 ? (
              <p className="py-6 text-center text-[12px] text-ink-muted">{emptyText}</p>
            ) : (
              list.map((job, index) => {
                const progress = webProgress(job) ?? 0
                const site = hostOf(job.url)
                const errorKey = errorCopyKey(job)
                return (
                  <div
                    key={job.id}
                    className="flex flex-wrap items-center gap-2.5 border-b border-line px-1 py-2 last:border-b-0"
                  >
                    <span className="num w-4 flex-shrink-0 text-right font-mono text-[10.5px] text-ink-faint">
                      {tab === 'rejected' ? '' : index + 1}
                    </span>
                    <span
                      className={cn(
                        'h-2 w-2 flex-shrink-0 rounded-full',
                        tab === 'run'
                          ? 'bg-good shadow-[0_0_0_3px_rgb(34_139_84/0.13)]'
                          : tab === 'rejected'
                            ? 'bg-bad'
                            : 'bg-info',
                      )}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setDetailId(job.id)}
                          title={job.title}
                          className="min-w-0 truncate text-left text-[12.5px] font-medium text-ink underline-offset-2 hover:underline"
                        >
                          {job.title}
                        </button>
                        {tab === 'run' && <JobPhaseChip job={job} />}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-ink-faint">
                        <span className="rounded-full border border-line bg-app-surface px-1.5 py-px text-[10px] text-ink-muted">
                          {sourceLabel(job)}
                        </span>
                        {site && <span className="truncate">{site}</span>}
                        {tab === 'rejected' ? (
                          <span
                            title={job.error || t('queue.full')}
                            className="truncate rounded-full border border-bad/25 bg-bad-soft px-1.5 py-px text-[10px] text-bad"
                          >
                            {errorKey ? t(errorKey) : job.error || t('queue.full')}
                          </span>
                        ) : (
                          <>
                            <span>·</span>
                            <span>{job.quality || '—'}</span>
                          </>
                        )}
                      </div>
                    </div>

                    {tab === 'run' ? (
                      <div className="w-[186px] flex-shrink-0 max-[760px]:order-last max-[760px]:mt-1 max-[760px]:w-full">
                        <div className="h-1 overflow-hidden rounded-full bg-app-surface-3">
                          <div
                            className={cn(
                              'h-full rounded-full transition-[width] duration-500',
                              job.phase === 'merging' ? 'bg-info' : 'bg-good',
                            )}
                            style={{ width: `${Math.max(0, Math.min(100, progress))}%` }}
                          />
                        </div>
                        <div className="num mt-1 flex justify-between gap-1.5 font-mono text-[10px] text-ink-faint">
                          <span>{progress}%</span>
                          <span className="truncate">
                            {formatBytes(job.downloaded)}
                            <span className="text-ink-faint/70"> / </span>
                            {job.size ? formatBytes(job.size) : '—'}
                          </span>
                        </div>
                        <div className="mt-0.5 flex items-center gap-1">
                          <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] text-ink-secondary">
                            {formatSpeed(job.speed_bps)}
                          </span>
                          <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] text-ink-secondary">
                            {t('queue.phaseEta', { eta: formatEta(job.eta_seconds) })}
                          </span>
                        </div>
                      </div>
                    ) : (
                      <div className="w-20 flex-shrink-0 text-right font-mono text-[10.5px] text-ink-faint">
                        {tab === 'queue'
                          ? t('queue.waiting', {
                              time: job.queued_at ? formatDuration(job.queued_at, now) : '—',
                            })
                          : timeOnly(job.finished_at, i18n.language)}
                      </div>
                    )}

                    <div className="flex w-28 flex-shrink-0 items-center justify-end gap-0.5">
                      {tab === 'run' && (
                        <>
                          {job.status === 'downloading' && (
                            <button
                              type="button"
                              disabled={pausingJob}
                              onClick={() => pauseJob(job.id)}
                              className="rounded-md px-1.5 py-1 text-[11px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:opacity-40"
                            >
                              {t('queue.pauseJob')}
                            </button>
                          )}
                          {job.status === 'paused' && (
                            <button
                              type="button"
                              disabled={resumingJob}
                              onClick={() => resumeJob(job.id)}
                              className="rounded-md px-1.5 py-1 text-[11px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:opacity-40"
                            >
                              {t('queue.resumeJob')}
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={canceling}
                            onClick={() => cancel(job.id)}
                            className="rounded-md px-1.5 py-1 text-[11px] text-ink-muted transition-colors hover:bg-bad-soft hover:text-bad disabled:opacity-40"
                          >
                            {t('queue.cancel')}
                          </button>
                        </>
                      )}
                      {tab === 'queue' && (
                        <>
                          <button
                            type="button"
                            disabled={fronting}
                            onClick={() => front(job.id)}
                            className="rounded-md px-1.5 py-1 text-[11px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:opacity-40"
                          >
                            {t('queue.top')}
                          </button>
                          <button
                            type="button"
                            disabled={canceling}
                            onClick={() => cancel(job.id)}
                            className="rounded-md px-1.5 py-1 text-[11px] text-ink-muted transition-colors hover:bg-bad-soft hover:text-bad disabled:opacity-40"
                          >
                            {t('queue.cancel')}
                          </button>
                        </>
                      )}
                      {tab === 'rejected' && (
                        <>
                          {job.error_code === 'login_required' && onGoPlatformConfig && (
                            <button
                              type="button"
                              onClick={() => onGoPlatformConfig(platformOfUrl(job.url))}
                              className="rounded-md px-1.5 py-1 text-[11px] text-warn transition-colors hover:bg-warn-soft disabled:opacity-40"
                            >
                              {t('queue.actionLogin')}
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={requeueing}
                            onClick={() => requeue(job.id)}
                            className="rounded-md px-1.5 py-1 text-[11px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:opacity-40"
                          >
                            {t('queue.requeue')}
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                )
              })
            )}
          </div>
        </>
      )}
      </section>
      {detailJob && (
        <JobDetailDrawer
          job={detailJob}
          settings={data?.settings}
          platform={platformOfUrl(detailJob.url)}
          onGoPlatformConfig={onGoPlatformConfig}
          onClose={() => {
            setDetailId(null)
            detailRef.current = null
          }}
        />
      )}
    </>
  )
}

interface RemoveTarget {
  module: TaskModule
  label: string
  run?: CrawlRun
  task?: VideoSiteDownloadTask
  job?: LinkDownloadJob
  music?: MusicJob
}

interface TasksPageProps {
  onGoToCrawl: () => void
  onGoToSettings: () => void
  onGoPlatformConfig?: (platform?: string) => void
  onShowLogs: () => void
  onShowData: (runId?: string) => void
}

export function TasksPage({
  onGoToCrawl,
  onGoToSettings,
  onGoPlatformConfig,
  onShowLogs: _onShowLogs,
  onShowData,
}: TasksPageProps) {
  const { t, i18n } = useTranslation('tasks')
  const { t: tc } = useTranslation()
  const { t: tn } = useTranslation('config')
  const { t: tv } = useTranslation('videoSite')
  const { t: tm } = useTranslation('music')
  const { t: tl } = useTranslation('library')
  const { data: settings } = useDownloadSettings()
  const { data, isLoading, isError, refetch } = useCrawlRuns(settings?.history_limit ?? 500)
  const { data: videoData } = useVideoSiteTasks()
  const { data: webData } = useLinkDownloads('web')
  const musicQuery = useQuery({
    queryKey: ['musicJobs'],
    queryFn: async () => (await musicApi.jobs()).data.jobs,
    refetchInterval: (query) =>
      query.state.data?.some((job) => job.status === 'waiting' || job.status === 'downloading')
        ? 2000
        : 15000,
  })
  const subtitleQuery = useQuery({
    queryKey: ['subtitleTasks'],
    queryFn: async () => (await subtitleApi.tasks()).data.tasks,
    refetchInterval: (query) =>
      query.state.data?.some((task) => task.status === 'queued' || task.status === 'processing')
        ? 2000
        : false,
  })
  const summaryQuery = useQuery({
    queryKey: ['summaryTasks'],
    queryFn: async () => (await summaryApi.tasks()).data.tasks,
    refetchInterval: (query) =>
      query.state.data?.some((task) => task.status === 'queued' || task.status === 'processing')
        ? 2000
        : false,
  })
  const ttsQuery = useQuery({
    queryKey: ['ttsTasks'],
    queryFn: async () => (await ttsApi.tasks()).data.tasks,
    refetchInterval: (query) =>
      query.state.data?.some((task) => task.status === 'queued' || task.status === 'processing')
        ? 2000
        : false,
  })
  const { data: favorites } = useQuery({
    queryKey: ['creatorFavorites', 'all'],
    queryFn: async () => (await creatorApi.listFavorites()).data.favorites,
    staleTime: 60000,
  })
  const { mutate: deleteRun, isPending: isRemovingRun } = useDeleteCrawlRun()
  const { mutate: deleteVideoTask, isPending: isRemovingVideo } = useDeleteVideoTask()
  const { mutate: removeWebJob, isPending: isRemovingWeb } = useRemoveDownloadJob()
  const [module, setModule] = useState<ModuleKey>('all')
  const [filter, setFilter] = useState<Filter>('all')
  const [source, setSource] = useState<SourceFilter>('all')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState<number>(DEFAULT_PAGE_SIZE)
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [removeTarget, setRemoveTarget] = useState<RemoveTarget | null>(null)
  const [logModalRunId, setLogModalRunId] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [removingMusic, setRemovingMusic] = useState(false)
  const queryClient = useQueryClient()
  const listRef = useRef<HTMLUListElement>(null)

  const refreshAll = async () => {
    setRefreshing(true)
    try {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['crawlRuns'] }),
        queryClient.invalidateQueries({ queryKey: ['videoSiteDownloads'] }),
        queryClient.invalidateQueries({ queryKey: ['linkDownloads'] }),
        queryClient.invalidateQueries({ queryKey: ['downloadQueue'] }),
        queryClient.invalidateQueries({ queryKey: ['musicJobs'] }),
        queryClient.invalidateQueries({ queryKey: ['subtitleTasks'] }),
        queryClient.invalidateQueries({ queryKey: ['summaryTasks'] }),
        queryClient.invalidateQueries({ queryKey: ['ttsTasks'] }),
        queryClient.invalidateQueries({ queryKey: ['creatorFavorites'] }),
      ])
    } finally {
      setRefreshing(false)
    }
  }

  const runs = useMemo(() => data ?? [], [data])
  const logModalRun = useMemo(
    () => (logModalRunId ? runs.find((item) => item.run_id === logModalRunId) ?? null : null),
    [runs, logModalRunId],
  )
  const videoTasks = useMemo(() => videoData?.tasks ?? [], [videoData])
  const webJobs = useMemo(() => webData?.jobs ?? [], [webData])
  const musicJobs = useMemo(() => musicQuery.data ?? [], [musicQuery.data])
  const subtitleTasks = useMemo(() => subtitleQuery.data ?? [], [subtitleQuery.data])
  const summaryTasks = useMemo(() => summaryQuery.data ?? [], [summaryQuery.data])
  const ttsTasks = useMemo(() => ttsQuery.data ?? [], [ttsQuery.data])
  const locale = i18n.language
  const separator = locale.startsWith('zh') ? '、' : ', '

  const nicknames = useMemo(() => {
    const map = new Map<string, string>()
    for (const favorite of favorites ?? []) {
      if (favorite.nickname) map.set(favorite.creator_id, favorite.nickname)
    }
    return map
  }, [favorites])

  const creatorName = (value: string, platform: string | null = null) =>
    nicknames.get(secUidOf(value)) ?? creatorLabel(value, platform ?? undefined)

  const platformName = (value: string | null) =>
    value ? tc(`platform.${value}`, { defaultValue: value }) : tc('platform.unknown')
  const modeName = (value: string | null, platform: string | null, run?: CrawlRun | null) => {
    if (!value) return '—'
    const preview = Boolean(
      (run?.settings as { preview?: boolean } | null | undefined)?.preview,
    )
    return tn(preview ? 'mode.homefeedPreview' : modeLabelKey(platform ?? '', value), {
      defaultValue: value,
    })
  }
  const videoPlatformName = (value: string) => tv(`platform.${value}`, { defaultValue: value })

  const tasks = useMemo<UnifiedTask[]>(() => {
    const social: UnifiedTask[] = runs.map((run) => ({
      key: `social:${run.run_id}`,
      module: 'social',
      id: run.run_id,
      title: platformName(run.platform),
      subtitle: [
        modeName(run.crawler_type, run.platform, run),
        run.queries.length > 0 ? queryList(run, separator, creatorName) : '',
      ]
        .filter(Boolean)
        .join(' '),
      state: stateKey(run),
      bucket: bucketOf(run),
      startedAt: run.started_at,
      finishedAt: run.finished_at,
      progress: runPercent(run),
      source: sourceOf(run),
      rowMeta: '',
      raw: run,
    }))

    const video: UnifiedTask[] = videoTasks.map((task) => {
      const size = videoSize(task)
      const progress = videoProgress(task)
      return {
        key: `video:${task.id}`,
        module: 'video',
        id: task.id,
        title: videoPlatformName(task.platform),
        subtitle: task.title,
        state: videoState(task.status),
        bucket: bucketOfState(videoState(task.status)),
        startedAt: task.started_at || task.created_at,
        finishedAt: task.finished_at,
        progress,
        rowMeta: [
          `${task.finished}/${task.total} ${t('video.episodes')}`,
          size > 0 ? formatBytes(size) : '',
        ]
          .filter(Boolean)
          .join(' · '),
        raw: task,
      }
    })

    const web: UnifiedTask[] = webJobs.map((job) => {
      const state = WEB_STATE[job.status]
      const host = hostOf(job.url)
      const size = job.size || job.downloaded
      // 手机投递的自媒体作品走的是下载通道，但归属应是「自媒体」+ 平台名
      const social = job.catalog === 'social'
      return {
        key: `web:${job.id}`,
        module: social ? 'social' : 'web',
        rawModule: social ? 'web' : undefined,
        id: job.id,
        title: job.title,
        subtitle: social ? job.platform || host : host,
        source: social ? 'manual' : undefined,
        state,
        bucket: bucketOfState(state),
        startedAt: job.created_at,
        finishedAt: job.finished_at,
        progress: webProgress(job),
        rowMeta: [job.quality, size > 0 ? formatBytes(size) : ''].filter(Boolean).join(' · '),
        raw: job,
      }
    })

    const music: UnifiedTask[] = musicJobs.map((job) => {
      const state = musicState(job.status)
      const size = job.size || job.downloaded
      const quality =
        job.quality && job.quality !== 'unknown'
          ? tm(`quality.${job.quality}`, { defaultValue: job.quality.toUpperCase() })
          : job.quality
            ? tm('queue.unknownQuality')
            : ''
      return {
        key: `music:${job.id}`,
        module: 'music',
        id: job.id,
        title: job.title,
        subtitle: [job.artist, tm(`tab.${job.platform}`)].filter(Boolean).join(' · '),
        state,
        bucket: bucketOfState(state),
        startedAt: job.started_at || job.created_at,
        finishedAt: job.finished_at,
        progress: musicProgress(job),
        rowMeta:
          [quality, size > 0 ? formatBytes(size) : ''].filter(Boolean).join(' · ') ||
          (job.status === 'waiting' ? tm('queue.waiting') : '—'),
        raw: job,
      }
    })

    const subtitles: UnifiedTask[] = subtitleTasks.map((task) => {
      const state = subtitleState(task.status)
      const stageLabel =
        task.status === 'processing' &&
        (SUBTITLE_STAGES as readonly string[]).includes(task.stage)
          ? tl(`subtitle.stage.${task.stage}`)
          : ''
      return {
        key: `subtitle:${task.id}`,
        module: 'subtitle',
        id: task.id,
        title: task.title || task.filename,
        subtitle: [tl(`subtitle.lang.${task.target}`), tl(`subtitle.modelShort.${task.model}`)]
          .filter(Boolean)
          .join(' · '),
        state,
        bucket: bucketOfState(state),
        startedAt: task.created_at,
        finishedAt: task.finished_at,
        progress: subtitleProgress(task),
        rowMeta: [stageLabel, task.outputs.length > 0 ? task.outputs.join(', ') : '']
          .filter(Boolean)
          .join(' · '),
        raw: task,
      }
    })

    const summaries: UnifiedTask[] = summaryTasks.map((task) => {
      const state = summaryState(task.status)
      const stageLabel =
        task.status === 'processing' &&
        (SUMMARY_STAGES as readonly string[]).includes(task.stage)
          ? t(`summary.stage.${task.stage}`)
          : ''
      // 旧任务只存了作品 id 或 video.mp4，拿不出可读名字就退回通用任务名
      const rawTitle = task.title || task.filename
      const readableTitle = /^\d{6,}$/.test(rawTitle) ? t('summary.fallbackTitle') : rawTitle
      const durationLabel = task.duration > 0 ? formatEta(task.duration) : ''
      return {
        key: `summary:${task.id}`,
        module: 'summary',
        id: task.id,
        title: readableTitle,
        subtitle: '',
        state,
        bucket: bucketOfState(state),
        startedAt: task.created_at,
        finishedAt: task.finished_at,
        progress: summaryProgress(task),
        rowMeta: stageLabel || durationLabel,
        raw: task,
      }
    })

    const speech: UnifiedTask[] = ttsTasks.map((task) => {
      const state = ttsState(task.status)
      const stageLabel =
        task.status === 'processing' && (TTS_STAGES as readonly string[]).includes(task.stage)
          ? t(`tts.stage.${task.stage}`)
          : ''
      const sentenceLabel =
        task.sentence_total > 0
          ? t('tts.rowMeta', { done: task.sentence_done, total: task.sentence_total })
          : ''
      return {
        key: `tts:${task.id}`,
        module: 'tts',
        id: task.id,
        title: task.title || task.output_name || t('module.tts'),
        subtitle: [task.voice_name, task.format.toUpperCase()].filter(Boolean).join(' · '),
        state,
        bucket: bucketOfState(state),
        startedAt: task.created_at,
        finishedAt: task.finished_at,
        progress: ttsProgress(task),
        rowMeta: [stageLabel, sentenceLabel].filter(Boolean).join(' · '),
        raw: task,
      }
    })

    return [...social, ...video, ...web, ...music, ...subtitles, ...summaries, ...speech].sort(
      (a, b) => timeOf(b) - timeOf(a),
    )
  }, [
    runs,
    videoTasks,
    webJobs,
    musicJobs,
    subtitleTasks,
    summaryTasks,
    ttsTasks,
    separator,
    nicknames,
    i18n.language,
    t,
    tn,
    tc,
    tv,
    tm,
    tl,
  ])

  const moduleCounts = useMemo(() => {
    const next: Record<ModuleKey, number> = {
      all: tasks.length,
      social: 0,
      video: 0,
      web: 0,
      music: 0,
      subtitle: 0,
      summary: 0,
      tts: 0,
    }
    for (const task of tasks) next[task.module] += 1
    return next
  }, [tasks])

  const moduleTasks = useMemo(
    () => tasks.filter((task) => module === 'all' || task.module === module),
    [tasks, module],
  )

  const counts = useMemo(() => {
    const next: Record<Filter, number> = {
      all: moduleTasks.length,
      running: 0,
      completed: 0,
      failed: 0,
    }
    for (const task of moduleTasks) next[task.bucket] += 1
    return next
  }, [moduleTasks])

  const visible = useMemo(
    () =>
      moduleTasks.filter(
        (task) =>
          (filter === 'all' || task.bucket === filter) &&
          (source === 'all' || task.module !== 'social' || task.source === source),
      ),
    [moduleTasks, filter, source],
  )

  const pageCount = Math.max(1, Math.ceil(visible.length / pageSize))
  const safePage = Math.min(page, pageCount)
  const pageTasks = useMemo(
    () => visible.slice((safePage - 1) * pageSize, safePage * pageSize),
    [visible, safePage, pageSize],
  )

  useEffect(() => {
    setPage(1)
  }, [module, filter, source, pageSize])

  useEffect(() => {
    listRef.current?.scrollTo({ top: 0 })
  }, [safePage])

  const selected = visible.find((task) => task.key === selectedKey) ?? visible[0] ?? null

  const emptyCopy =
    module !== 'all' && moduleTasks.length === 0
      ? { title: t('module.emptyTitle'), hint: t('module.emptyHint') }
      : source !== 'all'
        ? { title: t('source.emptyTitle'), hint: t('source.emptyHint') }
        : filter === 'running'
          ? { title: t('empty.runningTitle'), hint: t('empty.runningHint') }
          : filter === 'completed'
            ? { title: t('empty.completedTitle'), hint: t('empty.completedHint') }
            : filter === 'failed'
              ? { title: t('empty.failedTitle'), hint: t('empty.failedHint') }
              : { title: t('empty.allTitle'), hint: t('empty.allHint') }

  const handleModule = (next: ModuleKey) => {
    setModule(next)
    if (next !== 'social') setSource('all')
  }

  const openRemove = (target: RemoveTarget) => setRemoveTarget(target)

  const removeMusicJob = (id: string, onSuccess: () => void) => {
    setRemovingMusic(true)
    void musicApi
      .dismissJob(id)
      .then(async () => {
        await queryClient.invalidateQueries({ queryKey: ['musicJobs'] })
        onSuccess()
      })
      .catch((error) => toast.error(getApiErrorMessage(error)))
      .finally(() => setRemovingMusic(false))
  }

  const removeIsPending = isRemovingRun || isRemovingVideo || isRemovingWeb || removingMusic

  const confirmRemove = () => {
    if (!removeTarget) return
    const target = removeTarget
    const done = () => {
      if (target.run && selectedKey === `social:${target.run.run_id}`) setSelectedKey(null)
      if (target.task && selectedKey === `video:${target.task.id}`) setSelectedKey(null)
      if (target.job && selectedKey === `web:${target.job.id}`) setSelectedKey(null)
      if (target.music && selectedKey === `music:${target.music.id}`) setSelectedKey(null)
      setRemoveTarget(null)
    }
    if (target.run) {
      deleteRun(target.run.run_id, { onSuccess: done })
    } else if (target.task) {
      deleteVideoTask(target.task.id, { onSuccess: done })
    } else if (target.job) {
      removeWebJob(target.job.id, { onSuccess: done })
    } else if (target.music) {
      removeMusicJob(target.music.id, done)
    }
  }

  const socialDetail = (run: CrawlRun) => (
    <SocialDetail
      run={run}
      live={runs.some((item) => item.state === 'running')}
      creatorName={creatorName}
      onShowLogs={(targetRun) => setLogModalRunId(targetRun.run_id)}
      onShowData={onShowData}
      onRemove={(item) =>
        openRemove({
          module: 'social',
          label: [platformName(item.platform), modeName(item.crawler_type, item.platform), queryList(item, separator, creatorName)]
            .filter(Boolean)
            .join(' · '),
          run: item,
        })
      }
    />
  )

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-5 py-5 lg:px-7 lg:py-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('nav.tasks', { ns: 'common' })}
            </h1>
            <p className="mt-1 max-w-2xl text-[12px] leading-5 text-ink-muted">{t('page.description')}</p>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => void refreshAll()} disabled={refreshing}>
              <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
              {tc('action.refresh')}
            </Button>
            <Button variant="outline" size="sm" onClick={onGoToSettings}>
              <Settings2 />
              {t('nav.settings', { ns: 'common' })}
            </Button>
          </div>
        </header>

        <div className="mt-4">
          <DownloadQueuePanel onGoPlatformConfig={onGoPlatformConfig} />
        </div>

        <div className="mt-5 flex flex-wrap items-center gap-2">
          <h2 className="text-[14px] font-semibold text-ink">{t('module.heading')}</h2>
          <span className="num font-mono text-[11.5px] text-ink-faint">
            {t('module.recent', { count: visible.length })}
          </span>
          <div className="ml-auto flex items-center gap-2">
            <span className="text-[11.5px] text-ink-muted">{t('module.label')}</span>
            <div
              role="group"
              aria-label={t('module.label')}
              className="inline-flex items-center gap-0.5 rounded-lg bg-app-surface-3 p-0.5"
            >
              {MODULES.map((value) => {
                const active = module === value
                return (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => handleModule(value)}
                    className={cn(
                      'h-6 rounded-md px-2.5 text-[11px] transition-colors',
                      active
                        ? 'bg-app-surface font-medium text-ink shadow-card'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {t(`module.${value}`)}
                    <span className="num ml-1 font-mono text-[10px] text-ink-faint">
                      {moduleCounts[value]}
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        </div>

        <div className="mt-2 flex items-center gap-1 border-b border-line">
          {FILTERS.map((value) => {
            const active = filter === value
            return (
              <button
                key={value}
                type="button"
                onClick={() => setFilter(value)}
                aria-pressed={active}
                className={cn(
                  '-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-[12.5px] transition-colors',
                  active
                    ? 'border-ink font-medium text-ink'
                    : 'border-transparent text-ink-muted hover:text-ink',
                )}
              >
                {t(`filter.${value}`)}
                <span className="num text-[10.5px] tabular-nums text-ink-faint">{counts[value]}</span>
              </button>
            )
          })}
          {module === 'social' && (
            <div
              role="group"
              aria-label={t('source.label')}
              className="mb-1.5 ml-auto flex items-center gap-0.5 rounded-lg bg-app-surface-3 p-0.5"
            >
              {SOURCE_FILTERS.map((value) => {
                const active = source === value
                return (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSource(value)}
                    className={cn(
                      'h-6 rounded-md px-2.5 text-[11px] transition-colors',
                      active
                        ? 'bg-app-surface font-medium text-ink shadow-card'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {t(`source.${value}`)}
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {isLoading ? (
          <div className="flex items-center justify-center gap-2 py-16 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {tc('action.loading')}
          </div>
        ) : isError ? (
          <div className="panel mt-4 flex flex-col items-center px-5 py-12 text-center">
            <p className="text-[12.5px] text-ink-secondary">{tc('api.disconnected')}</p>
            <Button variant="outline" size="sm" className="mt-3" onClick={() => void refetch()}>
              {tc('action.retry')}
            </Button>
          </div>
        ) : visible.length === 0 ? (
          <div className="panel mt-4 flex flex-col items-center px-5 py-14 text-center">
            <ListChecks className="h-6 w-6 text-ink-faint" />
            <p className="mt-3 text-[13px] font-medium text-ink">{emptyCopy.title}</p>
            <p className="mt-1 max-w-sm text-[11.5px] leading-5 text-ink-muted">{emptyCopy.hint}</p>
            {module !== 'all' && moduleTasks.length === 0 ? (
              <Button variant="outline" size="sm" className="mt-4" onClick={() => handleModule('all')}>
                {t('module.clear')}
              </Button>
            ) : source !== 'all' ? (
              <Button variant="outline" size="sm" className="mt-4" onClick={() => setSource('all')}>
                {t('source.clear')}
              </Button>
            ) : filter !== 'failed' ? (
              <Button variant="outline" size="sm" className="mt-4" onClick={onGoToCrawl}>
                {t('empty.goCrawl')}
              </Button>
            ) : null}
          </div>
        ) : (
          <div className="mt-4 grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
            <section className="panel overflow-hidden">
              <ul
                ref={listRef}
                className="max-h-[calc(100vh-18rem)] min-h-[180px] overflow-y-auto"
              >
                {pageTasks.map((task) => {
                  const active = selected?.key === task.key
                  const isSocialRun = task.module === 'social' && task.rawModule !== 'web'
                  const run = isSocialRun ? (task.raw as CrawlRun) : null
                  const videoTask = task.module === 'video' ? (task.raw as VideoSiteDownloadTask) : null
                  const webJob =
                    task.module === 'web' || task.rawModule === 'web'
                      ? (task.raw as LinkDownloadJob)
                      : null
                  const detailTarget: string | null = (() => {
                    if (run) {
                      return run.state === 'completed' && run.counts.contents > 0
                        ? run.library_material_id || `run:${run.run_id}`
                        : null
                    }
                    if (videoTask) {
                      if (videoTask.status !== 'completed' || videoTask.finished <= 0) return null
                      const firstJobId = videoTask.items.find(
                        (item) => item.status === 'completed' && item.job_id,
                      )?.job_id
                      return firstJobId ? `video:${firstJobId}` : null
                    }
                    if (webJob) {
                      const hasSize = (webJob.size ?? 0) > 0 || (webJob.downloaded ?? 0) > 0
                      return webJob.status === 'completed' && hasSize && !webJob.vault_deleted
                        ? `web:${webJob.id}`
                        : null
                    }
                    if (task.module === 'music') {
                      const musicJob = task.raw as MusicJob
                      return musicJob.status === 'completed' && musicJob.path
                        ? musicMaterialTarget(musicJob.path)
                        : null
                    }
                    if (task.module === 'summary') {
                      const summaryTask = task.raw as SummaryTask
                      return summaryTask.status === 'completed' && summaryTask.ref
                        ? `local:${summaryTask.ref}`
                        : null
                    }
                    return null
                  })()
                  return (
                    <li
                      key={task.key}
                      className={cn(
                        'flex items-start border-b border-l-[3px] border-line transition-colors last:border-b-0',
                        railClass(task),
                        rowToneClass(task, active),
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => setSelectedKey(task.key)}
                        aria-current={active ? 'true' : undefined}
                        className="flex min-w-0 flex-1 items-start px-4 py-3 text-left"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-[12.5px] leading-5 text-ink">
                            <span className="mr-1.5 inline-flex items-center gap-1 rounded border border-line bg-app-surface-2 px-1.5 py-px align-[1px] text-[10px] text-ink-secondary">
                              <span className={cn('h-1 w-1 rounded-full', MODULE_DOTS[task.module])} />
                              {t(`module.${task.module}`)}
                            </span>
                            {run && <SourceBadge run={run} />}
                            <span className="font-medium">{task.title}</span>
                            {task.subtitle && (
                              <span className="text-ink-secondary"> · {task.subtitle}</span>
                            )}
                          </div>
                          <div className="num mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[10.5px] text-ink-faint">
                            <span>{formatRecordDate(task.startedAt, locale)}</span>
                            <span>·</span>
                            {run ? (
                              run.settings?.preview ? (
                                <span>
                                  {t('row.previewMeta', {
                                    count: Number(run.targets?.discovered_contents ?? 0),
                                  })}
                                </span>
                              ) : (
                              <>
                                <span>
                                  {progressText(run.counts.contents, contentsTarget(run.targets), locale)}{' '}
                                  {t('row.contents')}
                                </span>
                                <span>·</span>
                                <span>
                                  {progressText(run.counts.comments, run.targets?.max_comments, locale)}{' '}
                                  {t('row.comments')}
                                </span>
                                {hasNoNewPosts(run) && (
                                  <>
                                    <span>·</span>
                                    <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-ink-secondary">
                                      {t('row.noNewPosts')}
                                    </span>
                                  </>
                                )}
                                {(run.failures?.length ?? 0) > 0 && (
                                  <>
                                    <span>·</span>
                                    <span className="text-warn" title={t('row.failuresTitle')}>
                                      {t('row.failures', { count: run.failures?.length })}
                                    </span>
                                  </>
                                )}
                              </>
                              )
                            ) : (
                              <span>{task.rowMeta || '—'}</span>
                            )}
                          </div>
                        </div>
                        <div className="flex flex-shrink-0 flex-col items-end gap-1">
                          <TaskStateBadge state={task.state} />
                          <span className="num inline-flex items-center gap-1 text-[10.5px] tabular-nums text-ink-faint">
                            {task.progress !== null && (
                              <>
                                <span
                                  className="font-medium text-info"
                                  title={
                                    isSocialRun && run
                                      ? isDiscoveredTarget(run.targets)
                                        ? t('row.progressDiscoveredTitle')
                                        : t('row.progressTitle')
                                      : t('row.progressTitle')
                                  }
                                >
                                  {task.progress}%
                                </span>
                                <span>·</span>
                              </>
                            )}
                            <span>{unifiedElapsed(task, Date.now())}</span>
                          </span>
                        </div>
                      </button>
                      {detailTarget && (
                        <button
                          type="button"
                          onClick={() => onShowData(detailTarget)}
                          title={t('detail.viewData')}
                          className="mr-1 mt-2.5 inline-flex flex-shrink-0 items-center gap-1 rounded-md border border-info/30 bg-info-soft px-2 py-1 text-[11px] font-medium text-info transition-colors hover:bg-info/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-info/30"
                        >
                          <span>{t('detail.viewData')}</span>
                          <ArrowUpRight className="h-3 w-3" />
                        </button>
                      )}
                      {run && run.state !== 'running' ? (
                        <button
                          type="button"
                          onClick={() =>
                            openRemove({
                              module: 'social',
                              label: [
                                platformName(run.platform),
                                modeName(run.crawler_type, run.platform, run),
                                queryList(run, separator, creatorName),
                              ]
                                .filter(Boolean)
                                .join(' · '),
                              run,
                            })
                          }
                          aria-label={t('detail.remove')}
                          title={t('detail.remove')}
                          className="mr-1.5 mt-2.5 flex-shrink-0 rounded-md p-1.5 text-ink-muted transition-colors hover:bg-bad-soft hover:text-bad focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/15"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      ) : (
                        <span aria-hidden="true" className="mr-1.5 mt-2.5 h-[26px] w-[26px] flex-shrink-0" />
                      )}
                    </li>
                  )
                })}
              </ul>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-4 py-2">
                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-ink-muted">{t('pager.pageSize')}</span>
                  <div
                    role="group"
                    aria-label={t('pager.pageSize')}
                    className="inline-flex items-center gap-0.5 rounded-lg bg-app-surface-3 p-0.5"
                  >
                    {PAGE_SIZES.map((size) => {
                      const active = pageSize === size
                      return (
                        <button
                          key={size}
                          type="button"
                          aria-pressed={active}
                          onClick={() => setPageSize(size)}
                          className={cn(
                            'num h-6 rounded-md px-2 font-mono text-[11px] tabular-nums transition-colors',
                            active
                              ? 'bg-app-surface font-medium text-ink shadow-card'
                              : 'text-ink-muted hover:text-ink',
                          )}
                        >
                          {size}
                        </button>
                      )
                    })}
                  </div>
                  <span className="num text-[11px] text-ink-faint">
                    {t('pager.total', { count: visible.length })}
                  </span>
                </div>
                <Pagination page={safePage} pageCount={pageCount} onPageChange={setPage} />
              </div>
            </section>

            <aside className="min-w-0 xl:sticky xl:top-5">
              {!selected ? (
                <section className="panel overflow-hidden">
                  <header className="panel-header">
                    <h2 className="text-[13px] font-semibold text-ink">{t('detail.title')}</h2>
                  </header>
                  <p className="px-4 py-5 text-[11.5px] text-ink-muted">{t('detail.select')}</p>
                </section>
              ) : selected.module === 'social' && selected.rawModule !== 'web' ? (
                socialDetail(selected.raw as CrawlRun)
              ) : selected.module === 'social' || selected.module === 'web' ? (
                <WebDetail
                  job={selected.raw as LinkDownloadJob}
                  onShowData={onShowData}
                  onRemove={(job) =>
                    openRemove({ module: 'web', label: job.title, job })
                  }
                />
              ) : selected.module === 'video' ? (
                <VideoDetail
                  task={selected.raw as VideoSiteDownloadTask}
                  onShowData={onShowData}
                  onRemove={(task) =>
                    openRemove({
                      module: 'video',
                      label: `${videoPlatformName(task.platform)} · ${task.title}`,
                      task,
                    })
                  }
                />
              ) : selected.module === 'music' ? (
                <MusicDetail
                  job={selected.raw as MusicJob}
                  onShowData={onShowData}
                  onRemove={(job) =>
                    openRemove({ module: 'music', label: `${job.title} · ${job.artist}`, music: job })
                  }
                />
              ) : selected.module === 'summary' ? (
                <SummaryDetail task={selected.raw as SummaryTask} />
              ) : selected.module === 'tts' ? (
                <TtsDetail task={selected.raw as TtsTask} />
              ) : (
                <SubtitleDetail task={selected.raw as SubtitleTask} />
              )}
            </aside>
          </div>
        )}
      </div>

      <Dialog
        open={removeTarget !== null}
        onOpenChange={(open) => {
          if (!open && !removeIsPending) setRemoveTarget(null)
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('detail.removeTitle')}</DialogTitle>
            <DialogDescription>
              {t('detail.removeDescription', { label: removeTarget?.label ?? '' })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setRemoveTarget(null)}
              disabled={removeIsPending}
            >
              {t('detail.removeCancel')}
            </Button>
            <Button variant="destructive" disabled={removeIsPending} onClick={confirmRemove}>
              {removeIsPending && <Loader2 className="animate-spin" />}
              {removeIsPending ? t('detail.removing') : t('detail.removeConfirm')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <TaskLogModal
        open={logModalRunId !== null}
        onOpenChange={(open) => {
          if (!open) setLogModalRunId(null)
        }}
        runId={logModalRunId}
        taskTitle={
          logModalRun
            ? [
                platformName(logModalRun.platform),
                modeName(logModalRun.crawler_type, logModalRun.platform, logModalRun),
                logModalRun.queries.length > 0 ? queryList(logModalRun, separator, creatorName) : '',
              ]
                .filter(Boolean)
                .join(' · ')
            : undefined
        }
        isRunning={logModalRun?.state === 'running'}
      />
    </div>
  )
}
