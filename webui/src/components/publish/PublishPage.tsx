import { useEffect, useMemo, useRef, useState, type UIEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  AlertCircle,
  Ban,
  Check,
  Copy,
  ExternalLink,
  Film,
  Info,
  Loader2,
  Lock,
  LogIn,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Settings2,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Switch } from '@/components/ui/switch'
import { publishApi, summaryApi } from '@/lib/api'
import {
  useCreatePublishTasks,
  useDeletePublishTask,
  usePublishPlatforms,
  usePublishTaskAction,
  usePublishTasks,
  usePublishWorks,
} from '@/hooks/usePublish'
import { summaryItemOf, useSummaryLookup } from '@/hooks/useSummary'
import { cn } from '@/lib/utils'
import { publishWorkPath } from '@/lib/publishHandoff'
import { usePublishStore, type PublishDraft } from '@/store/publishStore'
import type { PublishPlatform, PublishTask, PublishTitleSuggestion, PublishWork } from '@/types/publish'
import type { SummaryResult } from '@/types/summary'
import {
  codecLabel,
  formatDuration,
  formatResolution,
  formatSize,
  needsTranscode,
  shouldReuseTitleSuggestions,
  titleSuggestionCacheKey,
} from './utils'

interface PublishPageProps {
  /** 传平台码时，发布设置页会直接选中该平台的授权面板 */
  onGoSettings: (platform?: string) => void
  onGoLibrary: () => void
}

// 待发布列表的筛选：只按素材自身的客观属性分，平台来源不进筛选
// （那个字段里混着平台代号、站点域名和剧集名，分起来既不整齐也没筛选价值）
const RATIO_FILTERS = ['all', 'tall', 'wide', 'square'] as const
const DURATION_FILTERS = ['all', 's', 'm', 'l'] as const
const RECORD_FILTERS = ['all', 'running', 'done', 'failed'] as const
const TITLE_LIMIT = 100
const DESC_LIMIT = 5000

/** 高光页的平台码 → 发布页的平台码；没有对应发布通道的平台不预选 */
const HANDOFF_PLATFORM: Record<string, string> = {
  douyin: 'douyin',
  bili: 'bilibili',
  xhs: 'xiaohongshu',
  shorts: 'youtube',
}

function toLocalDatetimeInput(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function defaultScheduleInput(): string {
  return toLocalDatetimeInput(new Date(Date.now() + 60 * 60 * 1000))
}

function defaultDraft(work: PublishWork): PublishDraft {
  return {
    // 采集来的原始标题可能带一长串话题标签、超过平台上限；回填先截断，
    // 避免草稿标题超长后美化接口在请求校验阶段被 422 拒掉。
    title: (work.title || '').slice(0, TITLE_LIMIT),
    desc: '',
    topics: '',
    transcode: needsTranscode(work.vcodec),
    subtitle: work.has_subtitle,
  }
}

/** 画幅的简写标记：只写比例，平台怎么归类跟这里无关 */
const RATIO_MARK: Record<string, string> = { tall: '9:16', wide: '16:9', square: '1:1' }

function workSubtitle(work: PublishWork, burnLabel: string): string {
  // 只留素材自身的客观信息；平台来源那个字段混着域名和剧集名，不再往列表里塞
  const parts = [formatResolution(work.width, work.height), formatSize(work.size)].filter(Boolean)
  // 烧录成片和源片分辨率、体积几乎一样，靠副标题最前面的「已烧录字幕」区分
  return work.source === 'burn' ? [burnLabel, ...parts].join(' · ') : parts.join(' · ')
}

function platformChannel(platform: PublishPlatform) {
  return platform.channels[0] ?? null
}

/** 后端 PublishError 统一回 detail{message, detail}，这里取出来给用户看。 */
function apiMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data
    ?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const item = detail as { message?: string; detail?: string }
    return [item.message, item.detail].filter(Boolean).join('：')
  }
  return error instanceof Error ? error.message : String(error)
}

/** 摘要要点的时间戳：发布描述里带 `0:00` 这类行时，YouTube 会自动识别成章节。 */
function summaryClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
    : `${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

/** 把 AI 摘要整理成可直接发布的描述：概述 + 带时间点的要点 + 关键词行。 */
function summaryToDescription(result: SummaryResult, keywordsLine: string): string {
  const lines: string[] = []
  if (result.overview.trim()) lines.push(result.overview.trim())
  const points = result.points.filter((point) => point.title.trim())
  if (points.length > 0) {
    lines.push('')
    for (const point of points) {
      lines.push(`${summaryClock(point.start)} ${point.title.trim()}`)
    }
  }
  if (result.keywords.length > 0 && keywordsLine) {
    lines.push('', keywordsLine)
  }
  return lines.join('\n').trim()
}

export function PublishPage({ onGoSettings, onGoLibrary }: PublishPageProps) {
  const { t } = useTranslation('publish')
  const { t: tAi } = useTranslation('ai')
  const queryClient = useQueryClient()

  const view = usePublishStore((state) => state.view)
  const setView = usePublishStore((state) => state.setView)
  const filter = usePublishStore((state) => state.filter)
  const setFilter = usePublishStore((state) => state.setFilter)
  const keyword = usePublishStore((state) => state.keyword)
  const setKeyword = usePublishStore((state) => state.setKeyword)
  const currentId = usePublishStore((state) => state.currentId)
  const setCurrentId = usePublishStore((state) => state.setCurrentId)
  const consent = usePublishStore((state) => state.consent)
  const setConsent = usePublishStore((state) => state.setConsent)
  const drafts = usePublishStore((state) => state.drafts)
  const initDraft = usePublishStore((state) => state.initDraft)
  const updateDraft = usePublishStore((state) => state.updateDraft)
  const recordFilter = usePublishStore((state) => state.recordFilter)
  const setRecordFilter = usePublishStore((state) => state.setRecordFilter)
  const handoff = usePublishStore((state) => state.handoff)
  const consumeHandoff = usePublishStore((state) => state.consumeHandoff)

  const [debouncedKeyword, setDebouncedKeyword] = useState(keyword)
  const [brokenThumbs, setBrokenThumbs] = useState<Record<string, boolean>>({})
  const [selectedPlatforms, setSelectedPlatforms] = useState<string[]>([])
  const [channelByPlatform, setChannelByPlatform] = useState<Record<string, string>>({})
  const [visibilityByPlatform, setVisibilityByPlatform] = useState<Record<string, string>>({})
  const [confirmOpen, setConfirmOpen] = useState(false)
  // 发布前的本地播放预览：可直接从列表点开任意一条，不改变当前选中
  const [previewId, setPreviewId] = useState<string | null>(null)
  // 待删除的发布记录：删除只动本地记录，弹窗里要把这一点写清楚
  const [deleteTarget, setDeleteTarget] = useState<PublishTask | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [summaryFetching, setSummaryFetching] = useState(false)
  // 用户点过「AI 摘要」、正在等生成完成：完成后自动把摘要填进描述
  const [summaryPending, setSummaryPending] = useState(false)
  // 描述已有内容时先弹覆盖确认，这里放待写入的摘要文本
  const [summaryOverwrite, setSummaryOverwrite] = useState<string | null>(null)
  // 标题美化：候选只预览，用户点「使用」才写回草稿
  const [titlePolishOpen, setTitlePolishOpen] = useState(false)
  const [titleSuggestions, setTitleSuggestions] = useState<PublishTitleSuggestion[]>([])
  const [titleSuggestLoading, setTitleSuggestLoading] = useState(false)
  const [titleSuggestUsedAi, setTitleSuggestUsedAi] = useState(false)
  const [titleSuggestNote, setTitleSuggestNote] = useState('')
  const [titleSuggestCacheKey, setTitleSuggestCacheKey] = useState('')
  // 本轮待处理的任务：lookup 还没刷到 running 时，上一轮的 failed 记录不能被当成本轮失败
  const summaryTaskRef = useRef('')
  const summarySawRunningRef = useRef(false)
  const tasksQuery = usePublishTasks(recordFilter)
  const createTasks = useCreatePublishTasks()
  const taskAction = usePublishTaskAction()
  const deleteTask = useDeletePublishTask()

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedKeyword(keyword), 250)
    return () => clearTimeout(timer)
  }, [keyword])

  const platformsQuery = usePublishPlatforms()
  const worksQuery = usePublishWorks(filter, debouncedKeyword)

  const refreshAll = async () => {
    if (refreshing) return
    setRefreshing(true)
    try {
      // 待发布成品、发布记录、平台授权状态一起重取：新下载 / 新授权的平台立即反映到本页
      await Promise.all([
        worksQuery.refetch(),
        tasksQuery.refetch(),
        platformsQuery.refetch(),
      ])
    } finally {
      setRefreshing(false)
    }
  }

  const workPages = worksQuery.data?.pages
  const items = useMemo(
    () => workPages?.flatMap((page) => page.items) ?? [],
    [workPages],
  )
  const counts = workPages?.[0]?.counts ?? {}
  // 发布记录的四档计数由后端 list_tasks 直接下发（all/running/done/failed），
  // 前端只负责显示；别再拿作品分面的 counts 冒充任务数。
  const taskCounts = tasksQuery.data?.counts ?? {}
  const total = workPages?.[0]?.total ?? 0
  const current = items.find((work) => work.id === currentId) ?? items[0] ?? null
  const previewWork = items.find((work) => work.id === previewId) ?? null
  const draft = current ? drafts[current.id] ?? defaultDraft(current) : null
  const summaryLookupQuery = useSummaryLookup(current?.path ? [current.path] : [])
  const summaryItem = summaryItemOf(summaryLookupQuery.data, current?.path)

  // 从素材库「发布」跳进来时，当前作品可能已被翻页挤到列表下方，选中后把它滚进视野
  useEffect(() => {
    if (!current?.id) return
    const node = document.querySelector(
      `[data-publish-work-id="${CSS.escape(current.id)}"]`,
    )
    node?.scrollIntoView({ block: 'nearest' })
  }, [current?.id, items.length])

  useEffect(() => {
    if (current) initDraft(current.id, defaultDraft(current))
  }, [current?.id, initDraft])

  // 换作品时不沿用上一件的摘要状态
  useEffect(() => {
    setSummaryFetching(false)
    setSummaryPending(false)
    setSummaryOverwrite(null)
    summaryTaskRef.current = ''
    summarySawRunningRef.current = false
  }, [current?.id])

  // 换作品时关掉预览；Esc 由 Dialog 处理
  useEffect(() => {
    setPreviewId(null)
  }, [current?.id])

  const platforms = platformsQuery.data?.platforms ?? []

  // 「填入发布」：高光页把成品 ID 和现成物料放在 store 里，等列表把它加载出来再选中。
  // 目标不一定在第一页（成品按出片记录排在前面，但也可能被翻页挤出），所以边等边翻。
  useEffect(() => {
    if (!handoff || worksQuery.isLoading) return
    const wantedPath = handoff.workPath ? publishWorkPath(handoff.workPath) : ''
    const found = items.find(
      (work) =>
        (Boolean(handoff.workId) && work.id === handoff.workId) ||
        (Boolean(wantedPath) && publishWorkPath(work.path) === wantedPath),
    )
    if (!found) {
      if (worksQuery.hasNextPage && !worksQuery.isFetchingNextPage && (workPages?.length ?? 0) < 12) {
        void worksQuery.fetchNextPage()
      } else {
        toast.error(t('assets.handoffMissing'))
        consumeHandoff()
      }
      return
    }
    setCurrentId(found.id)
    initDraft(found.id, defaultDraft(found))
    const draftPatch: Partial<PublishDraft> = {}
    if (handoff.title?.trim()) draftPatch.title = handoff.title.trim()
    if (handoff.desc !== undefined) draftPatch.desc = handoff.desc
    if (handoff.topics !== undefined) draftPatch.topics = handoff.topics
    if (Object.keys(draftPatch).length > 0) updateDraft(found.id, draftPatch)
    const target = HANDOFF_PLATFORM[handoff.platform ?? '']
    if (target && platforms.some((item) => item.code === target && item.publish_ready)) {
      setSelectedPlatforms([target])
    }
    setView('works')
    consumeHandoff()
    toast.success(t('assets.handoffDone'))
  }, [
    handoff,
    items,
    platforms,
    worksQuery.isLoading,
    worksQuery.hasNextPage,
    worksQuery.isFetchingNextPage,
    workPages?.length,
    consumeHandoff,
    initDraft,
    updateDraft,
    setCurrentId,
    setView,
    t,
  ])

  const notice = platformsQuery.data?.notice ?? ''
  const readyPlatforms = platforms.filter((platform) => platform.publish_ready)
  const implementedChannels = platformsQuery.data?.implemented_channels ?? 0
  const targets = readyPlatforms.filter((platform) => selectedPlatforms.includes(platform.code))
  const scheduleValid =
    !draft?.scheduleEnabled ||
    (Boolean(draft.scheduledAt) && new Date(draft.scheduledAt || '').getTime() > Date.now() - 30_000)
  const canPublish =
    targets.length > 0 && Boolean(current?.ready) && consent && scheduleValid && !createTasks.isPending

  const chosenChannel = (platform: PublishPlatform) => {
    const code =
      channelByPlatform[platform.code] ??
      platform.channels.find((item) => item.default)?.code
    return platform.channels.find((item) => item.code === code) ?? platform.channels[0] ?? null
  }

  /** 通道真正支持的可见性档位；后端没下发就退回平台级清单。 */
  const channelVisibilities = (platform: PublishPlatform): string[] => {
    const channel = chosenChannel(platform)
    const codes = channel?.visibilities?.length
      ? channel.visibilities
      : platform.visibilities.map((item) => item.code)
    return codes
  }

  const chosenVisibility = (platform: PublishPlatform): string => {
    const codes = channelVisibilities(platform)
    const wanted = visibilityByPlatform[platform.code] ?? platform.default_visibility
    if (codes.includes(wanted)) return wanted
    // 切了通道（例如从官方 API 切到 Studio）后原来选的「公开」不再支持：
    // 自动落到这一档通道支持的第一个，别把不可用的值传给后端。
    return codes[0] ?? platform.default_visibility
  }

  const setVisibility = (platform: PublishPlatform, code: string) => {
    setVisibilityByPlatform((prev) => ({ ...prev, [platform.code]: code }))
  }
  const activeChannels = targets.map(chosenChannel).filter(Boolean)
  const subtitleCapable = activeChannels.some((channel) => channel?.capabilities.subtitles)
  const outputPlatforms = targets.length > 0 ? targets : readyPlatforms

  const lockedOutput =
    outputPlatforms
      .map((platform) => {
        const wanted = chosenVisibility(platform)
        const visibility = platform.visibilities.find((item) => item.code === wanted)
        return `${platform.name} ${visibility?.label ?? wanted}`
      })
      .join(' · ') || '—'

  const patchDraft = (patch: Partial<PublishDraft>) => {
    if (!current) return
    updateDraft(current.id, patch)
  }

  const fillSummaryIntoDesc = async () => {
    if (!current?.path) return
    setSummaryFetching(true)
    try {
      const { data } = await summaryApi.result(current.path)
      const text = summaryToDescription(
        data,
        t('composer.aiSummary.keywords', {
          list: data.keywords.join(t('composer.aiSummary.keywordSep')),
        }),
      )
      if (!text) {
        toast.info(t('composer.aiSummary.empty'))
        return
      }
      if (draft?.desc.trim()) {
        setSummaryOverwrite(text)
        return
      }
      patchDraft({ desc: text })
      toast.success(t('composer.aiSummary.filled'))
    } catch (error) {
      toast.error(t('composer.aiSummary.readFailed'), { description: apiMessage(error) })
    } finally {
      setSummaryFetching(false)
    }
  }

  const applyAiSummary = async () => {
    if (!current?.path || summaryFetching || summaryItem?.state === 'running') return
    setSummaryFetching(true)
    try {
      // 先现查一次：别的页面刚生成好时直接取用，不重复发起任务
      const { data } = await summaryApi.lookup([current.path])
      const item = data.items[current.path]
      if (item?.state === 'done') {
        await fillSummaryIntoDesc()
        return
      }
      if (item?.state === 'running') {
        summaryTaskRef.current = item.task_id ?? ''
        summarySawRunningRef.current = true
        setSummaryPending(true)
        toast.info(t('composer.aiSummary.waiting'))
        return
      }
      const generated = await summaryApi.generate(current.path, item?.state === 'failed', current.title)
      summaryTaskRef.current = generated.data.id
      summarySawRunningRef.current = false
      setSummaryPending(true)
      toast.info(t('composer.aiSummary.started'))
      void queryClient.invalidateQueries({ queryKey: ['summaryLookup'] })
    } catch (error) {
      toast.error(t('composer.aiSummary.startFailed'), { description: apiMessage(error) })
    } finally {
      setSummaryFetching(false)
    }
  }

  const titleSuggestInput = () => {
    const title = (draft?.title || current?.title || '').trim().slice(0, TITLE_LIMIT)
    const description = (draft?.desc || '').slice(0, 1200)
    const platform = targets[0]?.code || ''
    return {
      title,
      description,
      platform,
      cacheKey: titleSuggestionCacheKey(title, description, platform),
    }
  }

  const loadTitleSuggestions = async () => {
    const input = titleSuggestInput()
    if (!input.title) {
      toast.info(t('composer.titlePolish.emptyTitle'))
      return
    }
    setTitleSuggestLoading(true)
    setTitleSuggestNote('')
    try {
      const { data } = await publishApi.suggestTitle({
        title: input.title,
        description: input.description,
        platform: input.platform,
      })
      setTitleSuggestions(data.items || [])
      setTitleSuggestUsedAi(Boolean(data.used_ai))
      setTitleSuggestNote(data.note || '')
      setTitleSuggestCacheKey(input.cacheKey)
      if (!data.items?.length) toast.info(t('composer.titlePolish.empty'))
    } catch (error) {
      setTitleSuggestions([])
      setTitleSuggestNote('')
      setTitleSuggestCacheKey('')
      toast.error(t('composer.titlePolish.failed'), { description: apiMessage(error) })
    } finally {
      setTitleSuggestLoading(false)
    }
  }

  const openTitlePolish = () => {
    const input = titleSuggestInput()
    if (!input.title) {
      toast.info(t('composer.titlePolish.emptyTitle'))
      return
    }
    setTitlePolishOpen(true)
    if (shouldReuseTitleSuggestions(titleSuggestCacheKey, input.cacheKey, titleSuggestLoading)) {
      return
    }
    void loadTitleSuggestions()
  }

  const applyTitleSuggestion = (title: string) => {
    patchDraft({ title: title.slice(0, TITLE_LIMIT) })
    setTitlePolishOpen(false)
    toast.success(t('composer.titlePolish.applied'))
  }

  // 标题框单行显示，长标题看不全；提供整段复制（剪贴板不可用时走 execCommand 兜底）
  const copyTitle = async () => {
    const text = draft?.title ?? ''
    if (!text.trim()) return
    try {
      await navigator.clipboard.writeText(text)
      toast.success(t('composer.titleCopied'))
    } catch {
      toast.error(t('composer.copyFailed'))
    }
  }

  // 生成完成后自动填入描述；只推进一次，填入时用的是点击那一刻的 draft
  useEffect(() => {
    if (!summaryPending || !summaryItem) return
    if (summaryItem.state === 'running') {
      summarySawRunningRef.current = true
      return
    }
    if (summaryItem.state === 'done') {
      setSummaryPending(false)
      void fillSummaryIntoDesc()
      return
    }
    if (summaryItem.state === 'failed') {
      // 「重试」前 lookup 里还留着上一轮的 failed：等本轮任务真正跑过再判断
      const taskId = summaryItem.task_id || ''
      const thisRound = summarySawRunningRef.current || (taskId !== '' && taskId === summaryTaskRef.current)
      if (!thisRound) return
      setSummaryPending(false)
      const detail = summaryItem.detail || ''
      toast.error(tAi('summary.failedTitle'), {
        description:
          detail === 'models'
            ? tAi('summary.modelsMissing')
            : detail === 'whisper'
              ? tAi('summary.whisperMissing')
              : summaryItem.error || tAi('summary.errorFallback'),
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summaryPending, summaryItem?.state, summaryItem?.detail])

  const summaryState = summaryItem?.state ?? 'none'
  const summaryRunning = summaryState === 'running' || summaryPending
  const summaryProgress = Math.max(0, Math.min(100, Math.round(summaryItem?.progress ?? 0)))
  const summaryLabel = summaryFetching
    ? t('composer.aiSummary.reading')
    : summaryRunning
      ? t('composer.aiSummary.running', { progress: summaryProgress })
      : summaryState === 'done'
        ? t('composer.aiSummary.use')
        : summaryState === 'failed'
          ? t('composer.aiSummary.retry')
          : t('composer.aiSummary.generate')

  const blockReason = (platform: PublishPlatform): string => {
    if (platform.planned) return platform.unavailable_reason
    const channel = platformChannel(platform)
    if (!channel) return platform.unavailable_reason
    const parts = [channel.reason, channel.auth.note].filter(Boolean)
    return parts.join('；') || platform.unavailable_reason
  }

  // 通道已落地但没登录：让整张卡片成为「去发布设置登录」的入口，而不是点了没反应
  const needsLogin = (platform: PublishPlatform): boolean =>
    !platform.planned &&
    !platform.publish_ready &&
    Boolean(platformChannel(platform)?.implemented)

  const handlePlatformClick = (platform: PublishPlatform) => {
    if (!platform.publish_ready) {
      if (needsLogin(platform)) {
        onGoSettings(platform.code)
        return
      }
      toast(t('composer.channelUnavailable'), { description: blockReason(platform) })
      return
    }
    setSelectedPlatforms((prev) =>
      prev.includes(platform.code)
        ? prev.filter((code) => code !== platform.code)
        : [...prev, platform.code],
    )
  }

  const handlePublish = () => {
    if (!canPublish) {
      toast.info(t('bar.summaryBlocked'), { description: t('bar.summaryBlockedHint') })
      return
    }
    setConfirmOpen(true)
  }

  const submitPublish = async () => {
    if (!current || !draft || targets.length === 0) return
    try {
      const result = await createTasks.mutateAsync({
        work_id: current.id,
        platforms: targets.map((platform) => platform.code),
        channels: channelByPlatform,
        visibilities: Object.fromEntries(
          targets.map((platform) => [platform.code, chosenVisibility(platform)]),
        ),
        title: draft.title,
        description: draft.desc,
        tags: draft.topics.split(/[,，]/).map((tag) => tag.trim()).filter(Boolean),
        duration: current.duration,
        options: {
          transcode: draft.transcode,
          subtitle: draft.subtitle && current.has_subtitle && subtitleCapable,
        },
        scheduled_at:
          draft.scheduleEnabled && draft.scheduledAt
            ? new Date(draft.scheduledAt).toISOString()
            : undefined,
      })
      setConfirmOpen(false)
      toast.success(t('bar.submitted', { count: result.task_ids.length }), {
        description: result.duplicates.length
          ? t('bar.duplicates', { count: result.duplicates.length })
          : undefined,
      })
      setView('records')
      setRecordFilter('all')
    } catch (error) {
      toast.error(t('bar.submitFailed'), { description: apiMessage(error) })
    }
  }

  const handleTaskAction = (task: PublishTask, action: 'retry' | 'cancel') => {
    taskAction.mutate(
      { id: task.id, action },
      {
        onError: (error) => toast.error(t('bar.submitFailed'), { description: apiMessage(error) }),
      },
    )
  }

  const confirmDeleteTask = () => {
    if (!deleteTarget) return
    deleteTask.mutate(deleteTarget.id, {
      onSuccess: () => {
        setDeleteTarget(null)
        toast.success(t('records.deleted'))
      },
      onError: (error) => toast.error(t('bar.submitFailed'), { description: apiMessage(error) }),
    })
  }

  // 滚到接近底部就取下一页：素材上千条时不必一次全拉
  const handleListScroll = (event: UIEvent<HTMLDivElement>) => {
    const target = event.currentTarget
    if (!worksQuery.hasNextPage || worksQuery.isFetchingNextPage) return
    if (target.scrollHeight - target.scrollTop - target.clientHeight < 160) {
      void worksQuery.fetchNextPage()
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col px-5 py-5 lg:px-7 lg:py-6">
      <header className="flex flex-none flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('title')}</h1>
          <p className="mt-1 text-[12px] text-ink-muted">{t('subtitle')}</p>
        </div>
        <div className="flex flex-none items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            onClick={() => void refreshAll()}
            disabled={refreshing}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
            {t('refresh')}
          </Button>
          <Button variant="outline" size="sm" className="gap-1.5" onClick={() => onGoSettings()}>
            <Settings2 className="h-3.5 w-3.5" />
            {t('composer.manageAuth')}
          </Button>
        </div>
      </header>

      {notice && (
        <div className="mt-3 flex flex-none items-start gap-2 rounded-lg border border-warn/25 bg-warn-soft px-3 py-2 text-[12px] leading-5 text-ink-secondary">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 flex-none text-warn" />
          <span>{notice}</span>
        </div>
      )}

      <div className="mt-3 flex flex-none items-center gap-1 border-b border-line">
        {(['works', 'records'] as const).map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setView(key)}
            aria-selected={view === key}
            className={cn(
              'relative flex items-center gap-1.5 px-3 py-2 text-[12.5px] transition-colors',
              view === key
                ? 'font-semibold text-ink after:absolute after:inset-x-2 after:-bottom-px after:h-[2px] after:bg-ink'
                : 'text-ink-muted hover:text-ink-secondary',
            )}
          >
            {t(`tabs.${key}`)}
            <em className="rounded-full bg-app-surface-2 px-1.5 py-[1px] font-mono text-[10px] not-italic text-ink-muted">
              {/* 待发布只统计没发过的；已发布的算进「发布记录」 */}
              {key === 'works' ? counts.todo ?? 0 : taskCounts.all ?? 0}
            </em>
          </button>
        ))}
      </div>

      {view === 'works' ? (
        <div className="mt-3 grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto lg:grid-cols-[334px_minmax(0,1fr)] lg:overflow-hidden">
          <aside className="flex min-h-[320px] flex-col overflow-hidden rounded-xl border border-line bg-app-surface lg:min-h-0">
            <div className="flex flex-none items-center gap-2 px-3.5 pb-2 pt-3">
              <span className="text-[13px] font-semibold text-ink">{t('assets.title')}</span>
              <em className="rounded-full bg-app-surface-2 px-1.5 py-[1px] font-mono text-[10px] not-italic text-ink-muted">
                {total}
              </em>
            </div>

            <div className="mx-3.5 flex flex-none items-center gap-1.5 rounded-lg border border-line bg-app-surface-2 px-2.5 py-1.5">
              <Search className="h-3.5 w-3.5 flex-none text-ink-faint" />
              <input
                value={keyword}
                onChange={(event) => setKeyword(event.target.value)}
                placeholder={t('assets.search')}
                className="min-w-0 flex-1 bg-transparent text-[12px] text-ink placeholder:text-ink-faint focus:outline-none"
              />
            </div>

            <div className="flex flex-none flex-wrap items-center gap-1.5 px-3.5 pb-2 pt-1">
              <span className="mr-0.5 text-[10.5px] text-ink-faint">{t('assets.ratioTitle')}</span>
              {RATIO_FILTERS.map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setFilter({ ratio: key })}
                  className={cn(
                    'rounded-full border px-2.5 py-[3px] text-[11.5px] transition-colors',
                    filter.ratio === key
                      ? 'border-ink bg-ink text-app-surface'
                      : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong hover:text-ink',
                  )}
                >
                  {t(`assets.ratio.${key}`)}
                </button>
              ))}
            </div>

            <div className="flex flex-none flex-wrap items-center gap-1.5 px-3.5 pb-2">
              <span className="mr-0.5 text-[10.5px] text-ink-faint">{t('assets.durationTitle')}</span>
              {DURATION_FILTERS.map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setFilter({ duration: key })}
                  className={cn(
                    'rounded-full border px-2.5 py-[3px] text-[11.5px] transition-colors',
                    filter.duration === key
                      ? 'border-ink bg-ink text-app-surface'
                      : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong hover:text-ink',
                  )}
                >
                  {t(`assets.duration.${key}`)}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setFilter({ subtitled: !filter.subtitled })}
                className={cn(
                  'rounded-full border px-2.5 py-[3px] text-[11.5px] transition-colors',
                  filter.subtitled
                    ? 'border-ink bg-ink text-app-surface'
                    : 'border-line bg-app-surface-2 text-ink-muted hover:border-line-strong hover:text-ink',
                )}
              >
                {t('assets.subOnly')}
                <span className="ml-1 font-mono text-[10px] opacity-70">{counts.sub ?? 0}</span>
              </button>
            </div>

            <div
              className="min-h-0 flex-1 overflow-y-auto px-1.5 pb-1.5"
              onScroll={handleListScroll}
            >
              {worksQuery.isLoading ? (
                <div className="flex h-32 items-center justify-center text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin" />
                </div>
              ) : worksQuery.isError && items.length === 0 ? (
                <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
                  <AlertCircle className="h-5 w-5 text-bad" />
                  <span className="text-[12px] text-ink-secondary">{t('error.title')}</span>
                  <Button variant="outline" size="sm" onClick={() => void worksQuery.refetch()}>
                    <RefreshCw className="h-3.5 w-3.5" />
                    {t('error.retry')}
                  </Button>
                </div>
              ) : items.length === 0 ? (
                <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
                  <Film className="h-5 w-5 text-ink-faint" />
                  <span className="text-[12px] font-medium text-ink-secondary">{t('assets.empty')}</span>
                  <span className="text-[11px] leading-4 text-ink-faint">{t('assets.emptyHint')}</span>
                  <Button variant="outline" size="sm" onClick={onGoLibrary}>
                    {t('assets.goLibrary')}
                  </Button>
                </div>
              ) : (
                <div className="flex flex-col gap-0.5">
                  {items.map((work) => {
                    const active = current?.id === work.id
                    return (
                      <div
                        key={work.id}
                        data-publish-work-id={work.id}
                        role="button"
                        tabIndex={0}
                        onClick={() => setCurrentId(work.id)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            setCurrentId(work.id)
                          }
                        }}
                        className={cn(
                          'flex items-center gap-2.5 rounded-lg border border-transparent px-2 py-2 text-left transition-colors',
                          active
                            ? 'border-line bg-app-surface-2'
                            : 'hover:bg-app-surface-2',
                        )}
                      >
                        <span className="relative h-[38px] w-[62px] flex-none overflow-hidden rounded-md bg-app-surface-3">
                          {brokenThumbs[work.id] ? (
                            <span className="flex h-full w-full items-center justify-center text-ink-faint">
                              <Film className="h-3.5 w-3.5" />
                            </span>
                          ) : (
                            <img
                              src={work.cover || publishApi.thumbUrl(work.id)}
                              alt=""
                              loading="lazy"
                              decoding="async"
                              referrerPolicy="no-referrer"
                              className="h-full w-full object-cover"
                              onError={() =>
                                setBrokenThumbs((state) => ({ ...state, [work.id]: true }))
                              }
                            />
                          )}
                          <button
                            type="button"
                            aria-label={t('composer.play')}
                            title={t('composer.play')}
                            onClick={(event) => {
                              event.stopPropagation()
                              setPreviewId(work.id)
                            }}
                            className="absolute inset-0 m-auto flex h-6 w-6 items-center justify-center rounded-full bg-black/55 text-white transition-colors hover:bg-black/75"
                          >
                            <Play className="h-3 w-3" />
                          </button>
                          <span className="absolute bottom-0.5 right-0.5 rounded bg-black/65 px-1 font-mono text-[9px] leading-[13px] text-white">
                            {formatDuration(work.duration)}
                          </span>
                        </span>
                        <span className="flex min-w-0 flex-1 flex-col">
                          <span
                            className="truncate text-[12.5px] font-medium text-ink"
                            title={work.title}
                          >
                            {work.title}
                          </span>
                          <span className="mt-0.5 truncate text-[10.5px] text-ink-muted">
                            {workSubtitle(work, t('assets.burnTag'))}
                          </span>
                        </span>
                        <span className="flex flex-none flex-col items-end gap-1">
                          {/* 画幅是客观属性；「本地就绪」那种恒为真的标签不再显示 */}
                          {work.ratio ? (
                            <span className="rounded border border-line bg-app-surface-2 px-1.5 py-[1px] text-[10px] text-ink-muted">
                              {RATIO_MARK[work.ratio]} · {t(`assets.ratio.${work.ratio}`)}
                            </span>
                          ) : null}
                          {work.published && work.published_count > 0 ? (
                            <span className="text-[10px] text-ink-faint">
                              {t('assets.publishedTimes', { count: work.published_count })}
                            </span>
                          ) : null}
                          {work.has_subtitle ? (
                            <span className="text-[10px] text-info">{t('assets.subTag')}</span>
                          ) : null}
                        </span>
                      </div>
                    )
                  })}
                  <div className="flex items-center justify-center gap-1.5 py-2.5 text-[10.5px] text-ink-faint">
                    {worksQuery.isFetchingNextPage ? (
                      <>
                        <Loader2 className="h-3 w-3 animate-spin" />
                        {t('assets.loadingMore')}
                      </>
                    ) : worksQuery.hasNextPage ? (
                      <button
                        type="button"
                        className="text-info hover:underline"
                        onClick={() => void worksQuery.fetchNextPage()}
                      >
                        {t('assets.loadMore')}
                      </button>
                    ) : (
                      <span>{t('assets.allLoaded', { count: items.length })}</span>
                    )}
                  </div>
                </div>
              )}
            </div>

            <div className="flex flex-none items-center gap-2 border-t border-line px-3.5 py-2 text-[10.5px] leading-4 text-ink-faint">
              <span className="min-w-0 flex-1">{t('assets.foot')}</span>
              <button
                type="button"
                role="switch"
                aria-checked={filter.includePublished}
                onClick={() => setFilter({ includePublished: !filter.includePublished })}
                className="flex-none rounded-full border border-line bg-app-surface-2 px-2 py-[2px] text-[10.5px] text-ink-muted transition-colors hover:border-line-strong hover:text-ink"
              >
                {filter.includePublished
                  ? t('assets.hidePublished')
                  : t('assets.showPublished', { count: counts.published ?? 0 })}
              </button>
            </div>
          </aside>

          <section className="flex min-h-0 flex-col gap-3">
            {current && draft ? (
              <>
                <div className="flex min-h-0 flex-1 flex-col overflow-y-auto rounded-xl border border-line bg-app-surface">
                  <div className="flex flex-none items-center gap-3 border-b border-line px-4 py-3.5">
                    <span className="relative h-[58px] w-[92px] flex-none overflow-hidden rounded-lg bg-app-surface-3">
                      {brokenThumbs[current.id] ? (
                        <span className="flex h-full w-full items-center justify-center text-ink-faint">
                          <Film className="h-4 w-4" />
                        </span>
                      ) : (
                        <img
                          src={current.cover || publishApi.thumbUrl(current.id)}
                          alt=""
                          decoding="async"
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover"
                          onError={() =>
                            setBrokenThumbs((state) => ({ ...state, [current.id]: true }))
                          }
                        />
                      )}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[14px] font-semibold text-ink">{current.title}</div>
                      <div className="mt-0.5 truncate font-mono text-[10.5px] text-ink-faint" title={current.path}>
                        {current.path}
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {[
                          formatResolution(current.width, current.height),
                          formatDuration(current.duration),
                          formatSize(current.size),
                          codecLabel(current.vcodec),
                        ]
                          .filter(Boolean)
                          .map((tag) => (
                            <span
                              key={tag}
                              className="rounded border border-line bg-app-surface-2 px-1.5 py-[1px] text-[10px] text-ink-muted"
                            >
                              {tag}
                            </span>
                          ))}
                        {current.has_subtitle && (
                          <span className="rounded border border-good/25 bg-good-soft px-1.5 py-[1px] text-[10px] text-good">
                            {current.subtitle_langs.join(' + ')}
                          </span>
                        )}
                      </div>
                    </div>
                    <span className="flex flex-none items-center gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        className="gap-1.5"
                        onClick={() => setPreviewId(current?.id ?? null)}
                      >
                        <Play className="h-3 w-3" fill="currentColor" />
                        {t('composer.play')}
                      </Button>
                      <span className="flex items-center gap-1.5 text-[11px] text-good">
                        <span className="h-1.5 w-1.5 rounded-full bg-good" />
                        {t('composer.ready')}
                      </span>
                    </span>
                  </div>

                  <div className="border-b border-line px-4 py-3.5">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h2 className="text-[13px] font-semibold text-ink">{t('composer.platforms')}</h2>
                        <p className="mt-0.5 text-[11px] text-ink-muted">{t('composer.platformsHint')}</p>
                      </div>
                      <button
                        type="button"
                        onClick={() => onGoSettings()}
                        className="flex-none text-[11.5px] text-info hover:underline"
                      >
                        {t('composer.manageAuth')}
                      </button>
                    </div>

                    {platformsQuery.isError ? (
                      <div className="mt-3 flex items-center gap-2 rounded-lg border border-bad/20 bg-bad-soft px-3 py-2 text-[11.5px] text-ink-secondary">
                        <AlertCircle className="h-3.5 w-3.5 flex-none text-bad" />
                        <span className="flex-1">{t('error.title')}</span>
                        <button
                          type="button"
                          className="text-info hover:underline"
                          onClick={() => void platformsQuery.refetch()}
                        >
                          {t('error.retry')}
                        </button>
                      </div>
                    ) : platformsQuery.isLoading ? (
                      <div className="mt-3 flex h-16 items-center justify-center text-ink-muted">
                        <Loader2 className="h-4 w-4 animate-spin" />
                      </div>
                    ) : (
                      <div className="mt-2.5 grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {platforms.map((platform) => {
                          const channel = chosenChannel(platform)
                          const usable = platform.publish_ready
                          const login = needsLogin(platform)
                          const selected = selectedPlatforms.includes(platform.code)
                          const stateText = platform.planned
                            ? t('composer.planned')
                            : !channel || !channel.implemented
                              ? t('composer.channelUnavailable')
                              : selected
                                ? channel.name
                                : channel.auth.label
                          return (
                            <button
                              key={platform.code}
                              type="button"
                              aria-pressed={selected}
                              aria-disabled={!usable && !login}
                              onClick={() => handlePlatformClick(platform)}
                              title={usable ? '' : login ? t('composer.loginHint') : blockReason(platform)}
                              className={cn(
                                'flex items-center gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-colors',
                                !usable && !login
                                  ? 'cursor-not-allowed border-line bg-app-surface opacity-55'
                                  : !usable
                                    ? 'border-dashed border-line-strong bg-app-surface hover:border-info'
                                    : selected
                                      ? 'border-info bg-info-soft'
                                      : 'border-line bg-app-surface hover:border-line-strong',
                              )}
                            >
                              <span className="flex h-7 w-7 flex-none items-center justify-center rounded-md bg-app-surface-2 text-ink-muted">
                                {platform.code === 'youtube' ? (
                                  <Upload className="h-3.5 w-3.5" />
                                ) : (
                                  <Film className="h-3.5 w-3.5" />
                                )}
                              </span>
                              <span className="flex min-w-0 flex-1 flex-col">
                                <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
                                  {platform.name}
                                  {channel && (
                                    <span className="rounded border border-line bg-app-surface-2 px-1 py-[1px] text-[9.5px] font-normal text-ink-muted">
                                      {channel.label}
                                    </span>
                                  )}
                                </span>
                                <span
                                  className={cn(
                                    'mt-0.5 truncate text-[10.5px]',
                                    !platform.planned && !channel?.implemented
                                      ? 'text-warn'
                                      : 'text-ink-muted',
                                  )}
                                >
                                  {stateText}
                                </span>
                              </span>
                              {usable && (
                                <span
                                  className={cn(
                                    'flex h-4 w-4 flex-none items-center justify-center rounded border',
                                    selected
                                      ? 'border-ink bg-ink text-app-surface'
                                      : 'border-line-strong bg-app-surface text-transparent',
                                  )}
                                >
                                  <Check className="h-2.5 w-2.5" />
                                </span>
                              )}
                              {!usable && login && (
                                <span className="flex flex-none items-center gap-0.5 text-[10.5px] text-info">
                                  <LogIn className="h-3 w-3" />
                                  {t('composer.goLogin')}
                                </span>
                              )}
                            </button>
                          )
                        })}
                      </div>
                    )}

                    {targets.some((platform) => platform.channels.length > 1) && (
                      <div className="mt-2.5 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
                        <div className="text-[11.5px] font-semibold text-ink">
                          {t('composer.channelTitle')}
                        </div>
                        {targets
                          .filter((platform) => platform.channels.length > 1)
                          .map((platform) => (
                            <div key={platform.code} className="mt-2">
                              <div className="text-[10.5px] text-ink-muted">{platform.name}</div>
                              <div className="mt-1 flex flex-wrap gap-1.5">
                                {platform.channels.map((channel) => {
                                  const active = chosenChannel(platform)?.code === channel.code
                                  return (
                                    <button
                                      key={channel.code}
                                      type="button"
                                      disabled={!channel.ready}
                                      onClick={() =>
                                        setChannelByPlatform((prev) => ({
                                          ...prev,
                                          [platform.code]: channel.code,
                                        }))
                                      }
                                      className={cn(
                                        'rounded-md border px-2 py-1 text-[10.5px] transition-colors',
                                        !channel.ready
                                          ? 'cursor-not-allowed border-line text-ink-faint opacity-60'
                                          : active
                                            ? 'border-info bg-info-soft text-ink'
                                            : 'border-line bg-app-surface text-ink-muted hover:border-line-strong',
                                      )}
                                      title={channel.ready ? '' : channel.reason}
                                    >
                                      {channel.name}
                                      {channel.default && ` · ${t('composer.defaultTag')}`}
                                      {channel.capabilities.zero_config &&
                                        ` · ${t('composer.zeroConfig')}`}
                                      {!channel.ready && ` · ${t('composer.notReady')}`}
                                    </button>
                                  )
                                })}
                              </div>
                            </div>
                          ))}
                        <p className="mt-2 text-[10.5px] leading-4 text-ink-faint">
                          {activeChannels.some((channel) => channel?.capabilities.zero_config)
                            ? t('composer.studioNote')
                            : t('composer.apiNote')}
                        </p>
                      </div>
                    )}

                    {targets.length > 0 && (
                      <div className="mt-2.5 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
                        <div className="text-[11.5px] font-semibold text-ink">
                          {t('composer.visibilityTitle')}
                        </div>
                        {[
                          targets.some((platform) => platform.code === 'youtube')
                            ? t('composer.visibilityHint')
                            : '',
                          targets.some((platform) => platform.code === 'bilibili')
                            ? t('composer.visibilityHintBili')
                            : '',
                          targets.some((platform) => platform.code === 'douyin')
                            ? t('composer.visibilityHintDouyin')
                            : '',
                        ]
                          .filter(Boolean)
                          .map((line) => (
                            <p key={line} className="mt-0.5 text-[10.5px] leading-4 text-ink-faint">
                              {line}
                            </p>
                          ))}
                        {targets.map((platform) => (
                          <div key={platform.code} className="mt-2">
                            {targets.length > 1 && (
                              <div className="text-[10.5px] text-ink-muted">{platform.name}</div>
                            )}
                            <div className="mt-1 flex flex-wrap gap-1.5">
                              {platform.visibilities
                                // 只列当前通道真支持的档位：B站没接投稿接口就只留「草稿」
                                .filter((item) => channelVisibilities(platform).includes(item.code))
                                .map((item) => {
                                  const active = chosenVisibility(platform) === item.code
                                  return (
                                    <button
                                      key={item.code}
                                      type="button"
                                      onClick={() => setVisibility(platform, item.code)}
                                      title={item.hint}
                                      className={cn(
                                        'rounded-md border px-2 py-1 text-[10.5px] transition-colors',
                                        active
                                          ? 'border-info bg-info-soft text-ink'
                                          : 'border-line bg-app-surface text-ink-muted hover:border-line-strong',
                                      )}
                                    >
                                      {item.label}
                                    </button>
                                  )
                                })}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {platformsQuery.data?.notes && platformsQuery.data.notes.length > 0 && (
                      <p className="mt-2 text-[10.5px] leading-4 text-ink-faint">
                        {platformsQuery.data.notes[0]}
                      </p>
                    )}
                  </div>

                  <div className="border-b border-line px-4 py-3.5">
                    <h2 className="text-[13px] font-semibold text-ink">{t('composer.fields')}</h2>
                    <p className="mt-0.5 text-[11px] text-ink-muted">{t('composer.fieldsHint')}</p>

                    <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div className="sm:col-span-2">
                        <label className="mb-1 flex items-center gap-1 text-[11px] text-ink-muted" htmlFor="publish-title">
                          {t('composer.title')}
                          <em className="not-italic text-bad">*</em>
                          <button
                            type="button"
                            title={t('composer.titlePolish.hint')}
                            disabled={!draft.title.trim() || titleSuggestLoading}
                            onClick={openTitlePolish}
                            className="ml-2 inline-flex items-center gap-1 rounded px-1 py-0.5 text-[11px] text-info transition-colors hover:bg-info-soft disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {titleSuggestLoading ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Sparkles className="h-3 w-3" />
                            )}
                            {t('composer.titlePolish.action')}
                          </button>
                          <button
                            type="button"
                            title={t('composer.copyTitleHint')}
                            disabled={!draft.title.trim()}
                            onClick={() => void copyTitle()}
                            className="inline-flex items-center gap-1 rounded px-1 py-0.5 text-[11px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Copy className="h-3 w-3" />
                            {t('composer.copyTitle')}
                          </button>
                          <span className="ml-auto font-mono text-[10px] text-ink-faint">
                            {draft.title.length} / {TITLE_LIMIT}
                          </span>
                        </label>
                        <input
                          id="publish-title"
                          value={draft.title}
                          maxLength={TITLE_LIMIT}
                          onChange={(event) => patchDraft({ title: event.target.value })}
                          className="h-8 w-full rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
                        />
                      </div>

                      <div className="sm:col-span-2">
                        <div className="mb-1 flex items-center text-[11px] text-ink-muted">
                          <label htmlFor="publish-desc">{t('composer.desc')}</label>
                          <button
                            type="button"
                            title={
                              current?.path
                                ? t('composer.aiSummary.hint')
                                : t('composer.aiSummary.noPath')
                            }
                            disabled={
                              summaryFetching ||
                              summaryRunning ||
                              !current?.path ||
                              !current?.ready
                            }
                            onClick={() => void applyAiSummary()}
                            className="ml-3 inline-flex items-center gap-1 rounded px-1 py-0.5 text-[11px] text-info transition-colors hover:bg-info-soft disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {summaryFetching || summaryRunning ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Sparkles className="h-3 w-3" />
                            )}
                            {summaryLabel}
                          </button>
                          <span className="ml-auto font-mono text-[10px] text-ink-faint">
                            {draft.desc.length} / {DESC_LIMIT}
                          </span>
                        </div>
                        <textarea
                          id="publish-desc"
                          value={draft.desc}
                          maxLength={DESC_LIMIT}
                          rows={3}
                          placeholder={t('composer.descPlaceholder')}
                          onChange={(event) => patchDraft({ desc: event.target.value })}
                          className="w-full resize-y rounded-lg border border-line bg-app-surface-2 px-2.5 py-2 text-[12px] leading-5 text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
                        />
                      </div>

                      <div>
                        <label className="mb-1 block text-[11px] text-ink-muted" htmlFor="publish-topics">
                          {t('composer.topics')}
                        </label>
                        <input
                          id="publish-topics"
                          value={draft.topics}
                          placeholder={t('composer.topicsPlaceholder')}
                          onChange={(event) => patchDraft({ topics: event.target.value })}
                          className="h-8 w-full rounded-lg border border-line bg-app-surface-2 px-2.5 text-[12px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10"
                        />
                      </div>

                      <div>
                        <span className="mb-1 block text-[11px] text-ink-muted">{t('composer.cover')}</span>
                        <div
                          className="flex h-8 items-center gap-2 rounded-lg border border-line bg-app-surface-2 px-2.5 text-[11.5px] text-ink-secondary"
                          title={t('composer.coverAuto')}
                        >
                          <img
                            src={current.cover || publishApi.thumbUrl(current.id)}
                            alt=""
                            className="h-6 w-[38px] flex-none rounded-[3px] object-cover"
                            onError={(event) => {
                              event.currentTarget.style.display = 'none'
                            }}
                          />
                          <span className="truncate">{t('composer.coverAuto')}</span>
                        </div>
                      </div>
                    </div>
                  </div>

                  <div className="px-4 py-3.5">
                    <h2 className="text-[13px] font-semibold text-ink">{t('composer.advanced')}</h2>
                    <p className="mt-0.5 text-[11px] text-ink-muted">{t('composer.advancedHint')}</p>

                    {targets.length === 0 && (
                      <p className="mt-2 flex items-center gap-1.5 text-[10.5px] leading-4 text-ink-faint">
                        <Info className="h-3 w-3 flex-none" />
                        {t('composer.pendingChannel')}
                      </p>
                    )}

                    <div className="mt-2.5 flex flex-col gap-1.5">
                      {needsTranscode(current.vcodec) && (
                        <div className="flex items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
                          <span className="min-w-0">
                            <span className="block text-[12px] text-ink">{t('composer.transcode')}</span>
                            <span className="mt-0.5 block text-[10.5px] leading-4 text-ink-faint">
                              {t('composer.transcodeHint', { codec: codecLabel(current.vcodec) })}
                            </span>
                          </span>
                          <Switch
                            checked={draft.transcode}
                            disabled={targets.length === 0}
                            onCheckedChange={(checked) => patchDraft({ transcode: checked })}
                            aria-label={t('composer.transcode')}
                          />
                        </div>
                      )}

                      <div
                        className={cn(
                          'flex items-center justify-between gap-3 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5',
                          (!current.has_subtitle || !subtitleCapable) && 'opacity-55',
                        )}
                      >
                        <span className="min-w-0">
                          <span className="block text-[12px] text-ink">{t('composer.subtitle')}</span>
                          <span className="mt-0.5 block text-[10.5px] leading-4 text-ink-faint">
                            {current.source === 'burn'
                              ? t('composer.subtitleHintBurned')
                              : !current.has_subtitle
                                ? t('composer.subtitleHintOff')
                                : activeChannels.length > 0 && !subtitleCapable
                                  ? t('composer.subtitleBlocked')
                                  : t('composer.subtitleHintOn')}
                          </span>
                        </span>
                        <Switch
                          checked={draft.subtitle && current.has_subtitle && subtitleCapable}
                          disabled={!current.has_subtitle || !subtitleCapable}
                          onCheckedChange={(checked) => patchDraft({ subtitle: checked })}
                          aria-label={t('composer.subtitle')}
                        />
                      </div>

                      <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
                        <div className="flex items-center justify-between gap-3">
                          <span className="min-w-0">
                            <span className="block text-[12px] text-ink">{t('composer.schedule')}</span>
                            <span className="mt-0.5 block text-[10.5px] leading-4 text-ink-faint">
                              {draft.scheduleEnabled
                                ? '到达设定时间后自动入队上传，排队期间可随时取消'
                                : '开启后可指定未来的自动发布时间'}
                            </span>
                          </span>
                          <Switch
                            checked={Boolean(draft.scheduleEnabled)}
                            onCheckedChange={(checked) =>
                              patchDraft({
                                scheduleEnabled: checked,
                                scheduledAt: checked
                                  ? draft.scheduledAt || defaultScheduleInput()
                                  : draft.scheduledAt,
                              })
                            }
                            aria-label={t('composer.schedule')}
                          />
                        </div>
                        {draft.scheduleEnabled && (
                          <div className="mt-2.5 flex items-center gap-2 border-t border-line/70 pt-2">
                            <input
                              type="datetime-local"
                              value={draft.scheduledAt || ''}
                              min={toLocalDatetimeInput(new Date())}
                              onChange={(event) => patchDraft({ scheduledAt: event.target.value })}
                              aria-label="定时发布时间"
                              className="h-8 flex-1 rounded-md border border-line bg-app-surface px-2.5 text-[11.5px] text-ink outline-none focus:border-ink/40"
                            />
                            {!scheduleValid && (
                              <span className="text-[10.5px] text-bad">请选择未来时间</span>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                </div>

                <div className="flex flex-none flex-wrap items-center gap-3 rounded-xl border border-line bg-app-surface px-3.5 py-3 shadow-card">
                  <div className="flex min-w-0 items-center gap-1.5 text-[11px] text-ink-muted">
                    <Lock className="h-3 w-3 flex-none" />
                    <span className="flex-none">{t('bar.locked')}</span>
                    <b className="truncate font-medium text-ink-secondary" title={lockedOutput}>
                      {lockedOutput}
                    </b>
                  </div>

                  <label className="flex cursor-pointer items-center gap-2 text-[11.5px] text-ink-secondary">
                    <Checkbox checked={consent} onCheckedChange={setConsent} />
                    {t('bar.consent')}
                  </label>

                  <div className="ml-auto flex items-center gap-3">
                    <div className="text-right text-[11px] leading-4">
                      <b className="block font-medium text-ink">
                        {canPublish
                          ? t('bar.publish', { count: targets.length })
                          : t('bar.summaryBlocked')}
                      </b>
                      <span className="text-ink-faint">
                        {canPublish ? '' : t('bar.summaryBlockedHint')}
                      </span>
                    </div>
                    <Button
                      className="min-w-[160px]"
                      disabled={!canPublish}
                      onClick={handlePublish}
                    >
                      {implementedChannels === 0
                        ? t('bar.noChannel')
                        : targets.length === 0
                          ? t('bar.selectPlatform')
                          : t('bar.publish', { count: targets.length })}
                    </Button>
                  </div>
                </div>
              </>
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-line bg-app-surface px-6 py-12 text-center">
                <Film className="h-6 w-6 text-ink-faint" />
                <p className="mt-2 text-[13px] font-medium text-ink-secondary">{t('assets.empty')}</p>
                <p className="mt-1 text-[11.5px] text-ink-faint">{t('assets.emptyHint')}</p>
                <Button variant="outline" size="sm" className="mt-3" onClick={onGoLibrary}>
                  {t('assets.goLibrary')}
                </Button>
              </div>
            )}
          </section>
        </div>
      ) : (
        <div className="mt-3 flex min-h-0 flex-1 flex-col overflow-y-auto rounded-xl border border-line bg-app-surface">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
            <div>
              <h2 className="text-[13px] font-semibold text-ink">{t('records.title')}</h2>
              <p className="mt-0.5 text-[11px] text-ink-muted">{t('records.hint')}</p>
            </div>
            <div className="flex gap-0.5 rounded-lg border border-line bg-app-surface-2 p-0.5">
              {RECORD_FILTERS.map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setRecordFilter(key)}
                  className={cn(
                    'rounded-md px-2 py-1 text-[11.5px] transition-colors',
                    recordFilter === key
                      ? 'bg-app-surface font-medium text-ink shadow-card'
                      : 'text-ink-muted hover:text-ink',
                  )}
                >
                  {t(`records.filters.${key}`)}
                  <span className="ml-1 font-mono text-[10px] opacity-70">
                    {taskCounts[key] ?? 0}
                  </span>
                </button>
              ))}
            </div>
          </div>
          {tasksQuery.isLoading ? (
            <div className="flex flex-1 items-center justify-center text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
            </div>
          ) : tasksQuery.isError ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
              <AlertCircle className="h-5 w-5 text-bad" />
              <p className="text-[12px] text-ink-secondary">{t('error.title')}</p>
              <Button variant="outline" size="sm" onClick={() => void tasksQuery.refetch()}>
                <RefreshCw className="h-3.5 w-3.5" />
                {t('error.retry')}
              </Button>
            </div>
          ) : (tasksQuery.data?.items.length ?? 0) > 0 ? (
            <div className="flex flex-col">
              {tasksQuery.data?.items.map((task) => (
                <div
                  key={task.id}
                  className="flex flex-wrap items-start gap-3 border-b border-line px-4 py-3 last:border-b-0"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-[12.5px] font-semibold text-ink">
                        {task.title || task.work_id}
                      </span>
                      <span className="rounded border border-line bg-app-surface-2 px-1.5 py-[1px] text-[10px] text-ink-muted">
                        {task.platform_name} · {task.channel_label}
                      </span>
                      <span
                        className={cn(
                          'flex-none rounded-full border px-2 py-[1px] text-[10px]',
                          task.status === 'succeeded'
                            ? 'border-good/25 bg-good-soft text-good'
                            : task.status === 'failed' || task.status === 'canceled'
                              ? 'border-bad/20 bg-bad-soft text-bad'
                              : 'border-line bg-app-surface-2 text-ink-muted',
                        )}
                      >
                        {t(`records.status.${task.status}`)}
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10.5px] text-ink-muted">
                      <span>{task.created_at}</span>
                      {task.scheduled_at && (
                        <span className="rounded bg-info-soft px-1.5 py-[1px] text-[10px] text-info">
                          定时 {task.scheduled_at}
                        </span>
                      )}
                      {['queued', 'preparing', 'uploading', 'verifying'].includes(task.status) && (
                        <span>
                          {task.stage} · {task.progress}%
                        </span>
                      )}
                      {task.platform_item_id && (
                        <span>
                          {t('records.visibility')}{' '}
                          {task.actual_visibility === 'unknown'
                            ? t('records.unknown')
                            : task.actual_visibility}
                        </span>
                      )}
                      {task.status === 'succeeded' && !task.verified && (
                        <span className="text-warn">{t('records.unverified')}</span>
                      )}
                    </div>
                    {task.warnings.length > 0 && (
                      <p className="mt-1 text-[10.5px] leading-4 text-warn">
                        {task.warnings.join('；')}
                      </p>
                    )}
                    {task.error && (
                      <p className="mt-1 text-[10.5px] leading-4 text-bad">{task.error}</p>
                    )}
                  </div>
                  <div className="flex flex-none items-center gap-1.5">
                    {task.platform_url && (
                      <a
                        href={task.platform_url}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center gap-1 rounded-md border border-line px-2 py-1 text-[10.5px] text-info hover:underline"
                      >
                        <ExternalLink className="h-3 w-3" />
                        {t('records.view')}
                      </a>
                    )}
                    {(task.status === 'failed' || task.status === 'canceled') && (
                      <Button
                        variant="outline"
                        size="sm"
                        className="gap-1"
                        onClick={() => handleTaskAction(task, 'retry')}
                      >
                        <RotateCcw className="h-3 w-3" />
                        {t('records.retry')}
                      </Button>
                    )}
                    {task.status === 'queued' && (
                      <Button
                        variant="outline"
                        size="sm"
                        className="gap-1"
                        onClick={() => handleTaskAction(task, 'cancel')}
                      >
                        <Ban className="h-3 w-3" />
                        {t('records.cancel')}
                      </Button>
                    )}
                    {['succeeded', 'failed', 'canceled'].includes(task.status) && (
                      <button
                        type="button"
                        onClick={() => setDeleteTarget(task)}
                        aria-label={t('records.delete')}
                        title={t('records.delete')}
                        className="rounded-md p-1.5 text-ink-muted transition-colors hover:bg-bad-soft hover:text-bad focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/15"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center px-6 py-14 text-center">
              <Upload className="h-6 w-6 text-ink-faint" />
              <p className="mt-2 text-[13px] font-medium text-ink-secondary">{t('records.empty')}</p>
              <p className="mt-1 text-[11.5px] text-ink-faint">{t('records.emptyHint')}</p>
            </div>
          )}
        </div>
      )}

      <Dialog open={Boolean(previewWork)} onOpenChange={(open) => !open && setPreviewId(null)}>
        <DialogContent className="max-w-[860px]">
          <DialogHeader>
            <DialogTitle className="truncate text-[14px]">{previewWork?.title ?? ''}</DialogTitle>
          </DialogHeader>
          {previewWork && (
            <div className="relative overflow-hidden rounded-lg bg-black">
              <video
                key={previewWork.id}
                src={publishApi.fileUrl(previewWork.id)}
                controls
                autoPlay
                playsInline
                className="block max-h-[70vh] w-full object-contain"
              />
            </div>
          )}
        </DialogContent>
      </Dialog>
      {deleteTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4"
          onClick={() => !deleteTask.isPending && setDeleteTarget(null)}
        >
          <div
            className="w-full max-w-md rounded-xl border border-line bg-app-surface p-4 shadow-card"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <h3 className="text-[14px] font-semibold text-ink">
                {t('records.deleteTitle')}
              </h3>
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                className="text-ink-muted hover:text-ink"
                aria-label={t('records.deleteCancel')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mt-2 text-[11.5px] leading-5 text-ink-muted">
              {t('records.deleteBody', {
                title: deleteTarget.title || deleteTarget.work_id,
              })}
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={() => setDeleteTarget(null)}>
                {t('records.deleteCancel')}
              </Button>
              <Button
                variant="destructive"
                size="sm"
                className="gap-1.5"
                disabled={deleteTask.isPending}
                onClick={confirmDeleteTask}
              >
                {deleteTask.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                {t('records.deleteConfirm')}
              </Button>
            </div>
          </div>
        </div>
      )}
      {confirmOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4"
          onClick={() => setConfirmOpen(false)}
        >
          <div
            className="w-full max-w-md rounded-xl border border-line bg-app-surface p-4 shadow-card"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <h3 className="text-[14px] font-semibold text-ink">{t('confirm.title')}</h3>
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="text-ink-muted hover:text-ink"
                aria-label={t('confirm.cancel')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="mt-3 flex flex-col gap-1.5 text-[11.5px]">
              <div className="flex justify-between gap-3">
                <span className="flex-none text-ink-muted">{t('confirm.work')}</span>
                <span className="truncate text-right text-ink">{current?.title}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="flex-none text-ink-muted">{t('confirm.channels')}</span>
                <span className="text-right text-ink">
                  {targets
                    .map(
                      (platform) =>
                        `${platform.name} · ${chosenChannel(platform)?.name ?? ''}`,
                    )
                    .join(' / ')}
                </span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="flex-none text-ink-muted">{t('confirm.visibility')}</span>
                <span className="text-right text-ink">{lockedOutput}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="flex-none text-ink-muted">{t('confirm.options')}</span>
                <span className="text-right text-ink">
                  {[
                    draft?.transcode && t('composer.transcode'),
                    draft?.subtitle && subtitleCapable && t('composer.subtitle'),
                  ]
                    .filter(Boolean)
                    .join(' · ') || t('confirm.noOptions')}
                </span>
              </div>
              {draft?.scheduleEnabled && draft.scheduledAt && (
                <div className="flex justify-between gap-3">
                  <span className="flex-none text-ink-muted">定时发布</span>
                  <span className="text-right font-medium text-info">
                    {draft.scheduledAt.replace('T', ' ')}
                  </span>
                </div>
              )}
            </div>
            <p className="mt-3 rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2 text-[10.5px] leading-4 text-ink-secondary">
              {t('confirm.warn')}
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={() => setConfirmOpen(false)}>
                {t('confirm.cancel')}
              </Button>
              <Button
                size="sm"
                className="gap-1.5"
                disabled={createTasks.isPending}
                onClick={() => void submitPublish()}
              >
                {createTasks.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Upload className="h-3.5 w-3.5" />
                )}
                {t('confirm.ok', { count: targets.length })}
              </Button>
            </div>
          </div>
        </div>
      )}
      {summaryOverwrite !== null && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4"
          onClick={() => setSummaryOverwrite(null)}
        >
          <div
            className="w-full max-w-md rounded-xl border border-line bg-app-surface p-4 shadow-card"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <h3 className="text-[14px] font-semibold text-ink">
                {t('composer.aiSummary.overwriteTitle')}
              </h3>
              <button
                type="button"
                onClick={() => setSummaryOverwrite(null)}
                className="text-ink-muted hover:text-ink"
                aria-label={t('composer.aiSummary.overwriteCancel')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="mt-2 text-[11.5px] leading-5 text-ink-muted">
              {t('composer.aiSummary.overwriteHint')}
            </p>
            <pre className="mt-2 max-h-40 overflow-y-auto whitespace-pre-wrap rounded-lg border border-line bg-app-surface-2 px-2.5 py-2 font-sans text-[11px] leading-5 text-ink-secondary">
              {summaryOverwrite}
            </pre>
            <div className="mt-4 flex justify-end gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setSummaryOverwrite(null)}
              >
                {t('composer.aiSummary.overwriteCancel')}
              </Button>
              <Button
                size="sm"
                className="gap-1.5"
                onClick={() => {
                  patchDraft({ desc: summaryOverwrite })
                  setSummaryOverwrite(null)
                  toast.success(t('composer.aiSummary.filled'))
                }}
              >
                <Sparkles className="h-3.5 w-3.5" />
                {t('composer.aiSummary.overwrite')}
              </Button>
            </div>
          </div>
        </div>
      )}
      {titlePolishOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4"
          onClick={() => setTitlePolishOpen(false)}
        >
          <div
            className="w-full max-w-2xl rounded-xl border border-line bg-app-surface p-4 shadow-card"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-[14px] font-semibold text-ink">
                  {t('composer.titlePolish.title')}
                </h3>
                <p className="mt-1 text-[11px] leading-5 text-ink-muted">
                  {t('composer.titlePolish.hint')}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setTitlePolishOpen(false)}
                className="text-ink-muted hover:text-ink"
                aria-label={t('composer.titlePolish.close')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-3 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10.5px] text-ink-faint">
                  {t('composer.titlePolish.original')}
                </span>
                <span className="font-mono text-[10px] text-ink-faint">
                  {(draft?.title || '').length} / {TITLE_LIMIT}
                </span>
              </div>
              <p className="mt-1 text-[12px] leading-5 text-ink-secondary">
                {draft?.title || current?.title || '—'}
              </p>
            </div>

            <div className="mt-2 flex items-center gap-2 text-[10.5px] text-ink-faint">
              {titleSuggestLoading ? (
                <>
                  <Loader2 className="h-3 w-3 animate-spin" />
                  {t('composer.titlePolish.generating')}
                </>
              ) : (
                <>
                  <Sparkles className="h-3 w-3 text-info" />
                  {titleSuggestUsedAi
                    ? t('composer.titlePolish.aiGenerated')
                    : titleSuggestNote || t('composer.titlePolish.localGenerated')}
                </>
              )}
            </div>

            <div className="mt-2 max-h-[52vh] space-y-2 overflow-y-auto pr-1">
              {titleSuggestLoading &&
                [0, 1, 2].map((index) => (
                  <div
                    key={index}
                    className="h-[62px] animate-pulse rounded-lg border border-line bg-app-surface-2"
                  />
                ))}
              {!titleSuggestLoading &&
                titleSuggestions.map((item, index) => (
                  <div
                    key={`${item.title}-${index}`}
                    className="flex items-start gap-3 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="rounded border border-info/30 bg-info-soft px-1.5 py-0.5 text-[10px] text-info">
                          {item.style}
                        </span>
                        <span className="font-mono text-[10px] text-ink-faint">
                          {item.title.length} / {TITLE_LIMIT}
                        </span>
                      </div>
                      <p className="mt-1 break-words text-[12.5px] font-medium leading-5 text-ink">
                        {item.title}
                      </p>
                      {item.reason && (
                        <p className="mt-0.5 text-[10.5px] leading-4 text-ink-muted">
                          {item.reason}
                        </p>
                      )}
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-0.5 flex-none"
                      onClick={() => applyTitleSuggestion(item.title)}
                    >
                      {t('composer.titlePolish.use')}
                    </Button>
                  </div>
                ))}
              {!titleSuggestLoading && titleSuggestions.length === 0 && (
                <p className="rounded-lg border border-dashed border-line px-3 py-6 text-center text-[11px] text-ink-faint">
                  {titleSuggestNote || t('composer.titlePolish.empty')}
                </p>
              )}
            </div>

            <div className="mt-3 flex items-center justify-between gap-2">
              <span className="text-[10.5px] text-ink-faint">
                {t('composer.titlePolish.tip')}
              </span>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={titleSuggestLoading}
                  onClick={() => void loadTitleSuggestions()}
                >
                  {titleSuggestLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  {t('composer.titlePolish.again')}
                </Button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
