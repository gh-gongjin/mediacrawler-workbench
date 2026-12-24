import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import { ArrowUpRight, Globe, Radar } from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useConfigOptions, usePlatforms, useRetryCrawlRun, useStartCrawler } from '@/hooks/useCrawler'
import { usePlatformAuthList, useStartScanLogin } from '@/hooks/usePlatformAuth'
import { useCrawlerStore } from '@/store/crawlerStore'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useNavTabsStore, type CrawlScope } from '@/store/navTabsStore'
import { crawlerApi, platformAuthApi } from '@/lib/api'
import { creatorIdOf, lookupCreatorAlias, rememberCreatorAlias, useCreatorAliasStore } from '@/lib/creatorAliases'
import { getCrawlValidationIssue } from '@/lib/crawlValidation'
import { canResolveCreator, getUnresolvedCreators } from '@/lib/urlParser'
import { extractSpecifiedEntries, normalizeStartConfig } from '@/lib/startConfig'
import { formatNumber } from '@/lib/format'
import { FEED_PLATFORM_CODES, FOREIGN_PLATFORM_CODES, PLATFORM_CODES, allowedModes, isNoBrowserPlatform, loginTypesFor, supportsComments, unitLabelKey } from '@/lib/platforms'
import { cn } from '@/lib/utils'
import { ContentFields } from './ContentFields'
import { ModeTabs } from './ModeTabs'
import { PlatformTabs } from './PlatformTabs'
import { SearchPreviewPanel } from './SearchPreviewPanel'
import { QuantityFields } from './QuantityFields'
import { RecentRuns } from './RecentRuns'
import { RunPanel } from './RunPanel'
import { splitValues } from './runText'
import type { RunEstimate, RunValidation } from './runTypes'
import {
  CreatorResolveDialog,
  type CreatorResolveGroup,
} from './CreatorResolveDialog'
import { ReloginResumeDialog } from './ReloginResumeDialog'
import { RadarAndAggregatePanel } from './RadarAndAggregatePanel'
import { TaskLogModal } from '@/components/tasks/TaskLogModal'
import type { CreatorCandidate, DataRun } from '@/types/crawler'

const fallbackPlatforms = PLATFORM_CODES
const fallbackModes = ['search', 'detail', 'creator']
const fallbackLogins = ['qrcode', 'cookie']

const CRAWL_SCOPES: { id: CrawlScope; labelKey: string }[] = [
  { id: 'domestic', labelKey: 'page.scopeDomestic' },
  { id: 'foreign', labelKey: 'page.scopeForeign' },
]

interface CrawlPageProps {
  scope?: CrawlScope
  onShowLogs: () => void
  onShowData: (runId?: string) => void
  onGoPlatformConfig?: (platform?: string) => void
}

interface ResolvePick {
  query: string
  candidate: CreatorCandidate
}

export function CrawlPage({
  scope: scopeProp,
  onShowLogs,
  onShowData,
  onGoPlatformConfig,
}: CrawlPageProps) {
  const { t, i18n } = useTranslation('config')
  const { t: tc } = useTranslation('common')
  const storedScope = useNavTabsStore((state) => state.crawlScope)
  // RSS 源页签暂时隐藏：残留的 feed 选中态回落到国内平台，避免页面悬空
  const scope =
    scopeProp ??
    (CRAWL_SCOPES.some((item) => item.id === storedScope) ? storedScope : 'domestic')
  const setCrawlScope = useNavTabsStore((state) => state.setCrawlScope)
  const config = useCrawlerStore((state) => state.config)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)
  const setPlatformOptions = useCrawlerStore((state) => state.setPlatformOptions)
  const switchPlatform = useCrawlerStore((state) => state.switchPlatform)
  const status = useCrawlerStore((state) => state.status)
  const progress = useCrawlerStore((state) => state.progress)

  const { data: platforms } = usePlatforms()
  const { data: options } = useConfigOptions()
  const { data: authList, refetch: refetchAuthList } = usePlatformAuthList()
  const { data: healthData } = useQuery({
    queryKey: ['crawlerAccountHealth', config.platform],
    queryFn: async () => (await crawlerApi.getAccountHealth(config.platform)).data,
    refetchInterval: 15_000,
    staleTime: 10_000,
  })
  const unhealthyAccounts = (healthData?.accounts ?? []).filter(
    (item) => item.status !== 'healthy',
  )

  useEffect(() => {
    if (status === 'idle') {
      void refetchAuthList()
    }
  }, [status, refetchAuthList])

  const isDisabled = status === 'running' || status === 'stopping'
  const defaultsApplied = useRef(false)

  const { mutate: startCrawler } = useStartCrawler()
  const startScan = useStartScanLogin()
  const queryClient = useQueryClient()
  // 「免浏览器平台先登录再自动开跑」的会话轮询状态（与失效续采对话框相互独立）
  const [reloginSessionId, setReloginSessionId] = useState<string | null>(null)
  const [reloginWaiting, setReloginWaiting] = useState(false)

  const [resolving, setResolving] = useState(false)
  const [resolveOpen, setResolveOpen] = useState(false)
  const [resolveGroups, setResolveGroups] = useState<CreatorResolveGroup[]>([])
  const [resolveSelections, setResolveSelections] = useState<Record<string, string>>({})
  // 搜索的两种入口：直接按关键词批量采集（现状）/ 先搜作品试看勾选后再采
  const [searchWay, setSearchWay] = useState<'direct' | 'preview'>('direct')
  const [previewSelected, setPreviewSelected] = useState(0)
  const [extraPanel, setExtraPanel] = useState<'none' | 'radar' | 'aggregate'>('none')

  // 先搜后选目前只接了抖音；切到其他平台或非搜索模式时回到原表单
  useEffect(() => {
    if (config.crawler_type !== 'search' || config.platform !== 'dy') {
      setSearchWay('direct')
    }
    setPreviewSelected(0)
  }, [config.crawler_type, config.platform])

  const isDyCreator = config.crawler_type === 'creator' && config.platform === 'dy'
  const isCreatorInput = config.crawler_type === 'creator'
  const creatorScope = config.creator_scope ?? 'latest'
  const unknownCreatorScope = isDyCreator && creatorScope !== 'latest'
  const creatorAliases = useCreatorAliasStore((state) => state.aliases)
  const unresolvedCreators = useMemo(
    () =>
      isCreatorInput
        ? getUnresolvedCreators(config.platform, config.creator_ids).filter(
            (entry) => !lookupCreatorAlias(config.platform, entry, creatorAliases),
          )
        : [],
    [isCreatorInput, config.platform, config.creator_ids, creatorAliases],
  )
  const creatorScopeHint =
    creatorScope === 'latest'
      ? t('field.creatorScopeLatestHint')
      : creatorScope === 'all'
        ? t('field.creatorScopeAllHint')
        : t('field.creatorScopeSinceHint')

  const authEntry = useMemo(
    () => authList?.find((item) => item.platform === config.platform),
    [authList, config.platform],
  )
  // 多账号时以「本次选中的账号」为准判断登录态；没选（自动轮换）就按最健康的
  // 账号做参照——有可用 Cookie 的优先，避免一个失效账号把整页拖成警告
  const authAccounts = authEntry?.accounts ?? []
  const activeAccount = useMemo(() => {
    if (!authEntry) return undefined
    if (authAccounts.length === 0) return authEntry
    if (config.account_id) {
      return authAccounts.find((item) => item.account_id === config.account_id) ?? authEntry
    }
    return (
      authAccounts.find((item) => item.state === 'saved' && (item.cookie_length ?? 0) > 0) ??
      authAccounts.find((item) => item.state === 'saved') ??
      authAccounts[0]
    )
  }, [authEntry, authAccounts, config.account_id])

  // 账号语义：留空 = 采集时系统自动轮换，是默认值；只有选中的账号被删掉时
  // 才清空回自动，不再强制填上默认账号
  useEffect(() => {
    if (!authEntry || isDisabled) return
    if (!config.account_id) return
    const ids = new Set(authAccounts.map((item) => item.account_id))
    if (ids.has(config.account_id)) return
    setPlatformOptions(config.platform, { account_id: '' })
  }, [
    authEntry,
    authAccounts,
    config.account_id,
    config.platform,
    isDisabled,
    setPlatformOptions,
  ])

  const hasStoredAuth = Boolean(activeAccount && activeAccount.state === 'saved')
  const authExpiredOrIncomplete = Boolean(
    activeAccount &&
      (activeAccount.state === 'expired' || activeAccount.state === 'incomplete'),
  )
  const storedCookiePlatforms = useMemo(
    () =>
      new Set(
        (authList ?? [])
          .filter((item) => item.configured && item.state === 'saved')
          .map((item) => item.platform),
      ),
    [authList],
  )
  const expiredPlatforms = useMemo(
    () =>
      new Set(
        (authList ?? [])
          .filter((item) => item.state === 'expired' || item.state === 'incomplete')
          .map((item) => item.platform),
      ),
    [authList],
  )

  // 自动从配置中心读取当前平台的登录凭证状态：
  // 已保存有效 Cookie 串时走 cookie 注入 + CDP 会话复用；未配置或仅浏览器会话时走 qrcode
  useEffect(() => {
    if (!authList) return
    if (config.cookies.trim()) return
    if (activeAccount?.state === 'saved' && (activeAccount?.cookie_length ?? 0) > 0) {
      if (config.login_type !== 'cookie') {
        updateConfig({ login_type: 'cookie' })
      }
    } else if (
      activeAccount?.state !== 'saved' &&
      config.login_type === 'cookie' &&
      config.platform !== 'tt'
    ) {
      updateConfig({ login_type: 'qrcode' })
    }
  }, [authList, config.platform, config.cookies, config.login_type, activeAccount?.state, activeAccount?.cookie_length, updateConfig])

  // 上一轮采集若因登录凭证失效中止，这里只负责把平台登录态刷新到最新，
  // 让页面内的状态条如实反映现状。不跳转、不拿历史运行记录劫持导航：进页面
  // 就强行把人踹到平台配置，等于用户只是来看一眼采集页也会被带走。
  //
  // 但「本次停留期间，眼看着正在跑的任务因登录失效收尾」是另一回事 —— 那是用户
  // 当下正在等的活，就地给一个「重新扫码并续采」的出口，比让他自己摸回平台配置
  // 再点一次开始少三步。所以只认 start 时记下来的那一轮 run_id，历史轮次不弹。
  const notifiedExpiredRunRef = useRef<string | null>(null)
  const liveRunRef = useRef<{ runId: string; platform: string } | null>(null)
  const [relogin, setRelogin] = useState<{
    runId: string
    platform: string
    reason: string
  } | null>(null)
  const [logModalOpen, setLogModalOpen] = useState(false)
  const { mutateAsync: retryRun } = useRetryCrawlRun({ silent: true })

  useEffect(() => {
    const runId = progress?.run_id
    if (!runId) return
    if (!progress?.finished_at) {
      liveRunRef.current = { runId, platform: progress.platform || config.platform }
      return
    }
    const reason = progress.stop_reason ?? ''
    if (reason !== 'login_expired' && reason !== 'login_required' && reason !== 'risk_control') {
      return
    }
    if (notifiedExpiredRunRef.current === runId) return
    notifiedExpiredRunRef.current = runId
    void refetchAuthList()
    // 只有本页看着它从「跑着」变成「失效收尾」的那一轮才弹；进页面时已经结束的不弹
    if (liveRunRef.current?.runId !== runId) return
    liveRunRef.current = null
    setRelogin({
      runId,
      platform: progress.platform || config.platform,
      reason: progress.stop_detail || '',
    })
  }, [
    progress?.run_id,
    progress?.finished_at,
    progress?.stop_reason,
    progress?.stop_detail,
    progress?.platform,
    config.platform,
    refetchAuthList,
  ])

  // 续采走「按这一轮的记录重试」：配置、账号和断点都由服务端按该 run 还原，
  // 不拿当前表单上的值凑一份新配置，也不走「手动开始」那条先预扣配额的路子。
  const handleResume = useCallback(
    async (failedRunId: string) => {
      await retryRun(failedRunId)
    },
    [retryRun],
  )

  // 打开浏览器登录后轮询等待登录完成，完成后自动同步凭证并接着跑本次采集
  useEffect(() => {
    if (!reloginSessionId || !reloginWaiting) return
    const timer = window.setInterval(async () => {
      try {
        const { data: next } = await platformAuthApi.scanLoginStatus(reloginSessionId)
        if (next.status === 'saved') {
          setReloginWaiting(false)
          setReloginSessionId(null)
          await queryClient.invalidateQueries({ queryKey: ['platformAuth'] })
          await refetchAuthList()
          toast.success('登录凭证已更新并同步，正在继续执行采集任务…')
          const normalized = normalizeStartConfig(useCrawlerStore.getState().config)
          startCrawler(normalized)
        } else if (next.status === 'failed' || next.status === 'cancelled') {
          setReloginWaiting(false)
          setReloginSessionId(null)
        }
      } catch {
        // ignore transient poll error
      }
    }, 1500)
    return () => window.clearInterval(timer)
  }, [reloginSessionId, reloginWaiting, queryClient, refetchAuthList, startCrawler])

  // 不开浏览器的平台（X 等）没有凭证时，先弹浏览器登录，登录保存后自动接着跑
  const handleLoginBeforeStart = () => {
    if (reloginWaiting) return
    setReloginWaiting(true)
    startScan.mutate(config.platform, {
      onSuccess: (session) => {
        setReloginSessionId(session.session_id)
        toast.info('已打开浏览器窗口，完成登录后会自动开始采集')
      },
      onError: (error) => {
        setReloginWaiting(false)
        const message = isAxiosError<{ detail?: string }>(error)
          ? error.response?.data?.detail
          : undefined
        toast.error(message || '打开登录窗口失败，请稍后重试或改用粘贴 Cookie')
      },
    })
  }

  const authNote = useMemo<{
    tone: 'info' | 'warn'
    text: string
    action: string
    kind: 'config' | 'login'
  } | null>(() => {
    if (!activeAccount) return null
    const manual = config.cookies.trim().length > 0
    if (manual) {
      return activeAccount.configured
        ? { tone: 'info', text: t('platformAuth.manual'), action: t('platformAuth.goConfig'), kind: 'config' }
        : null
    }
    if (activeAccount.state === 'expired') {
      return {
        tone: 'warn',
        text: activeAccount.expired_reason || t('platformAuth.expired'),
        action: t('platformAuth.relogin'),
        kind: 'config',
      }
    }
    if (activeAccount.state === 'incomplete') {
      return {
        tone: 'warn',
        text: t('platformAuth.incomplete'),
        action: t('platformAuth.relogin'),
        kind: 'config',
      }
    }
    // 采集器不启动浏览器的平台（如 X）没有匿名入口，必须先登录：直接在采集页拉起登录窗口
    if (
      authEntry?.supports_scan &&
      isNoBrowserPlatform(config.platform) &&
      (!activeAccount.configured || activeAccount.state !== 'saved')
    ) {
      return {
        tone: 'warn',
        text: t('platformAuth.loginRequired'),
        action: t('platformAuth.browserLogin'),
        kind: 'login',
      }
    }
    if (!activeAccount.configured) return null
    return {
      tone: 'info' as const,
      text:
        activeAccount.source === 'scan'
          ? '已从配置中心读取该平台的扫码登录凭证，本次采集将自动复用（免重复扫码）'
          : t('platformAuth.reused'),
      action: t('platformAuth.goConfig'),
      kind: 'config',
    }
  }, [activeAccount, authEntry, config.cookies, config.platform, t])

  useEffect(() => {
    if (defaultsApplied.current || !options?.limits) return
    defaultsApplied.current = true
    const current = useCrawlerStore.getState().config
    if (current.max_notes_count === null) {
      updateConfig({ max_notes_count: options.limits.max_notes_count })
    }
    if (current.max_comments_count === null) {
      updateConfig({ max_comments_count: options.limits.max_comments_count })
    }
  }, [options, updateConfig])

  const platformValues = useMemo(() => {
    const all = platforms?.length
      ? platforms.map((item) => item.value)
      : scope === 'feed'
        ? FEED_PLATFORM_CODES
        : fallbackPlatforms
    if (scope === 'feed') {
      return all.filter((value) => FEED_PLATFORM_CODES.includes(value))
    }
    if (scope === 'foreign') {
      // 后端平台清单缺失海外平台时兜底到全量海外 codes，保证海外页签始终可达
      const filtered = FOREIGN_PLATFORM_CODES.filter((value) => all.includes(value))
      return filtered.length > 0 ? filtered : FOREIGN_PLATFORM_CODES
    }
    const domestic = all.filter(
      (value) =>
        !FOREIGN_PLATFORM_CODES.includes(value) && !FEED_PLATFORM_CODES.includes(value),
    )
    return domestic.length > 0
      ? domestic
      : PLATFORM_CODES.filter((value) => !FOREIGN_PLATFORM_CODES.includes(value))
  }, [platforms, scope])

  const scopeCounts = useMemo(() => {
    const all = platforms?.length ? platforms.map((item) => item.value) : PLATFORM_CODES
    return {
      domestic: all.filter(
        (value) => !FOREIGN_PLATFORM_CODES.includes(value) && !FEED_PLATFORM_CODES.includes(value),
      ).length,
      foreign: all.filter((value) => FOREIGN_PLATFORM_CODES.includes(value)).length,
      feed: FEED_PLATFORM_CODES.length,
    }
  }, [platforms])

  useEffect(() => {
    if (isDisabled || platformValues.length === 0) return
    if (!platformValues.includes(config.platform)) {
      switchPlatform(platformValues[0])
    }
  }, [isDisabled, platformValues, config.platform, switchPlatform])

  const modeValues = options?.crawler_types?.length
    ? options.crawler_types.map((item) => item.value)
    : fallbackModes
  const availableModes = useMemo(
    () => allowedModes(config.platform, modeValues),
    [modeValues, config.platform],
  )
  const loginValues = useMemo(() => {
    const all = options?.login_types?.length
      ? options.login_types.map((item) => item.value)
      : fallbackLogins
    return loginTypesFor(config.platform, all)
  }, [options, config.platform])

  useEffect(() => {
    if (loginValues.length === 0) return
    if (loginValues.includes(config.login_type)) return
    updateConfig({ login_type: loginValues[0] })
  }, [loginValues, config.login_type, updateConfig])

  const units = useMemo(() => {
    if (config.crawler_type === 'search') return splitValues(config.keywords).length
    if (config.crawler_type === 'detail') {
      return extractSpecifiedEntries(config.specified_ids).length
    }
    return splitValues(config.creator_ids).length
  }, [config.crawler_type, config.keywords, config.specified_ids, config.creator_ids])

  const perUnitLimit = config.max_notes_count ?? 0
  const perContentCommentLimit = config.max_comments_count ?? 0
  const hasComments = supportsComments(config.platform)
  const estimatedContents = unknownCreatorScope
    ? 0
    : config.crawler_type === 'detail'
      ? units
      : units * perUnitLimit
  const estimatedComments =
    unknownCreatorScope || !hasComments || !config.enable_comments
      ? 0
      : estimatedContents * perContentCommentLimit
  const estimateReady =
    !unknownCreatorScope &&
    units > 0 &&
    (config.crawler_type === 'detail' || perUnitLimit > 0) &&
    (!hasComments || !config.enable_comments || perContentCommentLimit > 0)

  const breakdown = useMemo(() => {
    if (units === 0) return t('quantity.breakdownEmpty')
    const parts: string[] = []
    if (config.crawler_type === 'search') {
      parts.push(t('quantity.breakdownKeywords', { units, perUnit: perUnitLimit }))
    } else if (config.crawler_type === 'creator') {
      parts.push(
        t(unitLabelKey(config.platform, 'breakdown', 'quantity.breakdownCreators'), {
          units,
          perUnit: perUnitLimit,
        }),
      )
    } else {
      parts.push(t('quantity.breakdownDetail', { units }))
    }
    if (hasComments && config.enable_comments && perContentCommentLimit > 0) {
      parts.push(t('quantity.breakdownComments', { perContent: perContentCommentLimit }))
    }
    return parts.join(' · ')
  }, [units, config.crawler_type, config.enable_comments, hasComments, perUnitLimit, perContentCommentLimit, t])

  const estimate = useMemo<RunEstimate>(
    () => ({
      ready: estimateReady,
      contents: estimatedContents,
      comments: estimatedComments,
      commentsEnabled: hasComments && config.enable_comments,
      breakdown,
      pendingReason: unknownCreatorScope
        ? creatorScope === 'all'
          ? t('quantity.estimateAllScope')
          : t('quantity.estimateSinceScope', {
              date: config.creator_since_date || t('quantity.dateUnset'),
            })
        : units === 0
          ? t('quantity.breakdownEmpty')
          : t('quantity.estimateNeedsLimit'),
      repliesNote: hasComments && config.enable_comments && config.enable_sub_comments,
      overshoot: config.crawler_type !== 'detail' && !unknownCreatorScope,
      unlimited: unknownCreatorScope,
    }),
    [
      estimateReady,
      estimatedContents,
      estimatedComments,
      config.enable_comments,
      config.enable_sub_comments,
      hasComments,
      config.crawler_type,
      config.creator_since_date,
      breakdown,
      units,
      unknownCreatorScope,
      creatorScope,
      t,
    ],
  )

  const validation = useMemo<RunValidation | null>(() => {
    const issue = getCrawlValidationIssue(config, hasStoredAuth)
    return issue ? { message: t(issue.key), targetId: issue.targetId } : null
  }, [config, hasStoredAuth, t])

  const rememberResolvedCreators = (picks: ResolvePick[]) => {
    if (picks.length === 0) return
    void Promise.all(
      picks.map(({ query, candidate }) =>
        rememberCreatorAlias(config.platform, query, candidate),
      ),
    ).catch(() => {
      toast.warning(t('resolve.aliasFailed'))
    })
  }

  const handleResolveCreators = async () => {
    if (!canResolveCreator(config.platform)) return
    const queries = getUnresolvedCreators(
      config.platform,
      useCrawlerStore.getState().config.creator_ids,
    )
    if (queries.length === 0) return

    setResolving(true)
    try {
      const { data } = await crawlerApi.resolveCreators(queries, config.platform)
      const auto: ResolvePick[] = []
      const groups: CreatorResolveGroup[] = []
      const missing: string[] = []
      const failed: string[] = []
      let failureDetail = ''

      for (const result of data.results) {
        if (result.error) {
          failed.push(result.query)
          if (!failureDetail) failureDetail = result.error
          continue
        }
        if (result.candidates.length === 0) {
          missing.push(result.query)
          continue
        }
        const picked = pickAutoCandidate(result.query, result.candidates)
        if (picked) {
          auto.push({ query: result.query, candidate: picked })
        } else {
          groups.push({ query: result.query, candidates: result.candidates })
        }
      }

      rememberResolvedCreators(auto)
      setResolveGroups(groups)
      setResolveSelections({})

      if (groups.length > 0) {
        setResolveOpen(true)
      } else if (auto.length > 0) {
        toast.success(t('resolve.resolved', { count: auto.length }))
      }

      const separator = i18n.language.startsWith('zh') ? '、' : ', '
      if (missing.length > 0) {
        toast.warning(t('resolve.notFound', { names: missing.join(separator) }))
      }
      if (failed.length > 0) {
        toast.error(t('resolve.failed', { names: failed.join(separator) }), {
          description: failureDetail || undefined,
        })
      }
    } catch (error) {
      const { title, description } = getResolveErrorMessage(error, t)
      toast.error(title, description ? { description } : undefined)
    } finally {
      setResolving(false)
    }
  }

  const handleResolveConfirm = () => {
    if (!resolveGroups.every((group) => Boolean(resolveSelections[group.query]))) return
    const picks: ResolvePick[] = []
    for (const group of resolveGroups) {
      const candidate = group.candidates.find(
        (item) => creatorIdOf(item) === resolveSelections[group.query],
      )
      if (candidate) picks.push({ query: group.query, candidate })
    }
    rememberResolvedCreators(picks)
    setResolveOpen(false)
    toast.success(t('resolve.resolved', { count: resolveGroups.length }))
  }

  const handleLoadRun = (run: DataRun) => {
    const targets = run.targets
    if (!targets || run.queries.length === 0) return
    switchPlatform(run.platform)

    const patch: Record<string, unknown> = {
      crawler_type: run.crawler_type,
      keywords: run.crawler_type === 'search' ? run.queries.join(',') : config.keywords,
      specified_ids:
        run.crawler_type === 'detail' ? run.queries.join('\n') : config.specified_ids,
      creator_ids:
        run.crawler_type === 'creator' ? run.queries.join('\n') : config.creator_ids,
      enable_comments: targets.comments_enabled,
      enable_sub_comments: targets.comments_enabled ? config.enable_sub_comments : false,
    }
    if (run.crawler_type !== 'detail' && targets.max_contents_per_unit > 0) {
      patch.max_notes_count = targets.max_contents_per_unit
    }
    if (targets.creator_scope) {
      patch.creator_scope = targets.creator_scope
      if (targets.creator_scope === 'since') {
        patch.creator_since_date = targets.creator_since_date ?? ''
      }
    }
    if (targets.comments_enabled && targets.max_comments_per_content > 0) {
      patch.max_comments_count = targets.max_comments_per_content
    }
    updateConfig(patch)

    toast.success(t('recent.loaded'))
    requestAnimationFrame(() => {
      document.getElementById('crawl-config')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    })
  }

  const lastRun = progress
  const lastRunHasRecords = Boolean(
    lastRun &&
      lastRun.tracking &&
      lastRun.counts.contents + lastRun.counts.comments > 0,
  )
  const lastRunLabel = lastRun
    ? t('page.lastRun', {
        platform: tc(`platform.${lastRun.platform ?? ''}`, {
          defaultValue: lastRun.platform ?? '',
        }),
        contents: formatNumber(lastRun.counts.contents, i18n.language),
        comments: formatNumber(lastRun.counts.comments, i18n.language),
      })
    : ''

  return (
    <div className="crawl-page-container h-full overflow-y-auto">
      <div className="w-full px-4 py-4 sm:px-5 sm:py-5 lg:px-6 lg:py-6">
        <header className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('nav.crawl', { ns: 'common' })}
            </h1>
          </div>
          <div className="flex flex-shrink-0 flex-wrap items-center gap-x-3 gap-y-1 pt-0.5 text-[11.5px] sm:flex-col sm:items-end">
            <button
              type="button"
              onClick={() => onShowData()}
              className="inline-flex items-center gap-0.5 text-ink-secondary transition-colors hover:text-ink"
            >
              {t('page.viewData')}
              <ArrowUpRight className="h-3 w-3" />
            </button>
            {lastRun &&
              (lastRunHasRecords ? (
                <button
                  type="button"
                  onClick={() => onShowData(`run:${lastRun.run_id}`)}
                  className="inline-flex items-center gap-0.5 text-ink-muted transition-colors hover:text-ink"
                >
                  {lastRunLabel}
                  <ArrowUpRight className="h-3 w-3" />
                </button>
              ) : (
                <span className="text-ink-muted">{lastRunLabel}</span>
              ))}
          </div>
        </header>

        <div
          className="mb-4 inline-flex flex-wrap items-center gap-1 rounded-lg bg-app-surface-3 p-1"
          role="tablist"
          aria-label={t('nav.crawl', { ns: 'common' })}
        >
          {CRAWL_SCOPES.map(({ id, labelKey }) => {
            const active = scope === id
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setCrawlScope(id)}
                className={cn(
                  'flex items-center gap-1.5 whitespace-nowrap rounded-[7px] px-3 py-1.5 text-[12.5px] transition-colors',
                  active
                    ? 'bg-app-surface font-medium text-ink shadow-sm'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                {t(labelKey)}
                <span className="num text-[11px] text-ink-faint">{scopeCounts[id]}</span>
              </button>
            )
          })}
        </div>

        {/* 平台切换永远可用：其他平台没在跑就能直接操作，这是跨平台并发的入口 */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <PlatformTabs
            values={platformValues}
            selected={config.platform}
            configuredPlatforms={storedCookiePlatforms}
            expiredPlatforms={expiredPlatforms}
            onSelect={switchPlatform}
          />
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() =>
                setExtraPanel((prev) => (prev === 'radar' ? 'none' : 'radar'))
              }
              className={cn(
                'inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors',
                extraPanel === 'radar'
                  ? 'border-ink bg-ink text-app-surface'
                  : 'border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
              )}
            >
              <Radar className="h-3.5 w-3.5" />
              关键词雷达
            </button>
            <button
              type="button"
              onClick={() =>
                setExtraPanel((prev) => (prev === 'aggregate' ? 'none' : 'aggregate'))
              }
              className={cn(
                'inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors',
                extraPanel === 'aggregate'
                  ? 'border-ink bg-ink text-app-surface'
                  : 'border-line bg-app-surface-2 text-ink-secondary hover:text-ink',
              )}
            >
              <Globe className="h-3.5 w-3.5" />
              跨平台聚合搜索
            </button>
          </div>
        </div>

        <RadarAndAggregatePanel
          activePanel={extraPanel}
          onClose={() => setExtraPanel('none')}
        />

        {unhealthyAccounts.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2 rounded-lg border border-warn/25 bg-warn-soft px-3.5 py-2 text-[11.5px] text-warn">
            <span className="font-medium">账号状态提示：</span>
            {unhealthyAccounts.map((acc) => (
              <span
                key={`${acc.platform}:${acc.account_id || 'default'}`}
                className="inline-flex items-center gap-1 rounded bg-app-surface px-2 py-0.5 text-[11px] text-ink"
              >
                <span>{acc.account_id || '默认账号'}</span>
                <span className="text-warn">
                  {acc.status === 'cooldown'
                    ? `风控冷却中（剩余 ${acc.cooldown_remaining}s）`
                    : acc.status === 'verify_required'
                      ? '需完成人机验证'
                      : '凭证已失效'}
                </span>
              </span>
            ))}
          </div>
        )}

        <div className="crawl-workspace-grid mt-5">
          <div className="min-w-0">
            <section id="crawl-config" className="panel crawl-config-card scroll-mt-5 overflow-hidden">
              {isDisabled && (
                <div className="flex items-center gap-1.5 border-b border-line bg-app-surface-2 px-4 py-2 text-[11.5px] text-ink-muted">
                  <span className="h-1.5 w-1.5 rounded-full bg-good animate-pulse-soft" />
                  {t('run.locked')}
                </div>
              )}

              {/* 凭证复用与失效引导状态条：所有登录凭证与运行选项均在配置中心统一维护 */}
              {authNote && (
                <div
                  className={cn(
                    'flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5 text-[12px] leading-5 sm:px-5',
                    authNote.tone === 'warn'
                      ? 'border-warn/25 bg-warn-soft font-medium text-warn'
                      : 'border-line bg-app-surface-2 text-ink-muted',
                  )}
                >
                  <span className="min-w-0 flex-1">{authNote.text}</span>
                  {(authNote.kind === 'login' || onGoPlatformConfig) && (
                    <button
                      type="button"
                      disabled={authNote.kind === 'login' && (startScan.isPending || reloginWaiting)}
                      onClick={() => {
                        if (authNote.kind === 'login') {
                          handleLoginBeforeStart()
                        } else {
                          onGoPlatformConfig?.(config.platform)
                        }
                      }}
                      className={cn(
                        'shrink-0 transition-colors disabled:cursor-not-allowed disabled:opacity-60',
                        authNote.tone === 'warn'
                          ? 'rounded-md border border-warn/30 bg-white/80 px-2.5 py-1 text-[11.5px] font-semibold text-warn hover:bg-white'
                          : 'underline underline-offset-2 hover:text-ink',
                      )}
                    >
                      {authNote.kind === 'login' && reloginWaiting
                        ? t('platformAuth.loginWaiting')
                        : authNote.action}
                    </button>
                  )}
                </div>
              )}

              {config.crawler_type === 'search' && (
                <div className="flex flex-wrap items-center gap-3 border-b border-line-soft bg-app-surface-2 px-4 py-2.5 sm:px-5">
                  <span className="text-[11.5px] text-ink-muted">
                    {t('searchPreview.wayLabel')}
                  </span>
                  <div
                    className="inline-flex gap-0.5 rounded-lg bg-app-surface-3 p-0.5"
                    role="group"
                    aria-label={t('searchPreview.wayLabel')}
                  >
                    {([
                      ['direct', t('searchPreview.wayDirect')],
                      ['preview', t('searchPreview.wayPreview')],
                    ] as const).map(([value, label]) => (
                      <button
                        key={value}
                        type="button"
                        aria-pressed={searchWay === value}
                        disabled={isDisabled || (value === 'preview' && config.platform !== 'dy')}
                        title={
                          value === 'preview' && config.platform !== 'dy'
                            ? t('searchPreview.unsupported')
                            : undefined
                        }
                        onClick={() => setSearchWay(value)}
                        className={cn(
                          'inline-flex h-7 items-center gap-1 rounded-md px-3 text-[12px] transition-colors disabled:cursor-not-allowed',
                          searchWay === value
                            ? 'bg-app-surface font-medium text-ink shadow-sm'
                            : 'text-ink-muted hover:text-ink',
                        )}
                      >
                        {label}
                        {value === 'preview' && (
                          <span className="rounded bg-warn-soft px-1 text-[9.5px] font-semibold text-warn">
                            {t('searchPreview.newBadge')}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                  <span className="text-[11px] text-ink-faint">
                    {searchWay === 'preview'
                      ? t('searchPreview.wayPreviewHint')
                      : t('searchPreview.wayDirectHint')}
                  </span>
                </div>
              )}

              {searchWay === 'preview' && config.crawler_type === 'search' ? (
                <SearchPreviewPanel
                  platform={config.platform}
                  configured={hasStoredAuth}
                  disabled={isDisabled}
                  onGoPlatformConfig={onGoPlatformConfig}
                  onSelectionChange={setPreviewSelected}
                />
              ) : (
                <>
                  <div className={cn(isDisabled && 'opacity-55')}>
                    <ModeTabs values={availableModes} disabled={isDisabled} />
                    <ContentFields
                      disabled={isDisabled}
                      isDyCreator={isDyCreator}
                      unresolvedCreators={unresolvedCreators}
                      resolving={resolving}
                      invalidField={validation?.targetId}
                      onResolveCreators={handleResolveCreators}
                    />
                    <QuantityFields
                      disabled={isDisabled}
                      isDyCreator={isDyCreator}
                      units={units}
                      creatorScope={creatorScope}
                      creatorScopeHint={creatorScopeHint}
                    />
                  </div>

                  {authAccounts.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 border-t border-line bg-app-surface-2/50 px-4 py-2.5 sm:px-5">
                      <span className="text-[11.5px] text-ink-muted">{t('account.label')}</span>
                      <Select
                        value={config.account_id || 'auto'}
                        onValueChange={(value) =>
                          setPlatformOptions(config.platform, {
                            account_id: value === 'auto' ? '' : value,
                          })
                        }
                        disabled={isDisabled}
                      >
                        <SelectTrigger className="h-8 w-auto min-w-[170px] text-[12px]">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="auto">{t('account.auto')}</SelectItem>
                          {authAccounts.map((item) => (
                            <SelectItem key={item.account_id} value={item.account_id}>
                              {item.name || item.account_id}
                              {item.is_default ? ` · ${t('account.defaultTag')}` : ''}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      {!config.account_id && authAccounts.length > 1 ? (
                        <span className="rounded-full border border-line bg-app-surface-2 px-2 py-[1px] text-[11px] text-ink-muted">
                          {t('account.autoTag')}
                        </span>
                      ) : (
                        activeAccount && (
                          <span
                            className={cn(
                              'rounded-full border px-2 py-[1px] text-[11px]',
                              activeAccount.state === 'saved'
                                ? activeAccount.api_check === 'blocked'
                                  ? 'border-warn/25 bg-warn-soft text-warn'
                                  : 'border-good/25 bg-good-soft text-good'
                                : activeAccount.state === 'missing'
                                  ? 'border-line bg-app-surface-2 text-ink-muted'
                                  : 'border-warn/25 bg-warn-soft text-warn',
                            )}
                          >
                            {activeAccount.api_check === 'blocked'
                              ? t('account.apiBlocked')
                              : t(`account.${activeAccount.state}`)}
                          </span>
                        )
                      )}
                      {onGoPlatformConfig && (
                        <button
                          type="button"
                          onClick={() => onGoPlatformConfig(config.platform)}
                          className="ml-auto text-[11.5px] text-ink-muted underline underline-offset-2 transition-colors hover:text-ink"
                        >
                          {t('account.manage')}
                        </button>
                      )}
                    </div>
                  )}
                </>
              )}
            </section>
          </div>

          <aside className="crawl-workspace-aside min-w-0">
            <div className="crawl-aside-stack">
              {searchWay === 'preview' && config.crawler_type === 'search' ? (
                <div className="panel p-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-[12.5px] font-semibold text-ink">
                      {t('searchPreview.asideTitle')}
                    </h3>
                    <span className="rounded-full bg-warn-soft px-2 py-[1px] text-[10px] font-semibold text-warn">
                      {t('searchPreview.selectedShort', { count: previewSelected })}
                    </span>
                  </div>
                  <div className="mt-3 rounded-lg border border-dashed border-line bg-app-surface-2 px-3 py-3 text-[11.5px] leading-5 text-ink-muted">
                    {previewSelected > 0
                      ? t('searchPreview.asidePicked')
                      : t('searchPreview.asideEmpty')}
                  </div>
                  <div className="mt-3 space-y-1.5 text-[11px] text-ink-muted">
                    <div className="flex justify-between">
                      <span>{t('searchPreview.selectedLabel')}</span>
                      <b className="font-medium text-ink">{previewSelected}</b>
                    </div>
                    <div className="flex justify-between">
                      <span>{t('searchPreview.collectMode')}</span>
                      <b className="font-medium text-ink">{t('searchPreview.collectModeValue')}</b>
                    </div>
                  </div>
                  <p className="mt-3 text-[10.5px] leading-5 text-ink-faint">
                    {t('searchPreview.asideNote')}
                  </p>
                </div>
              ) : (
                <RunPanel
                  validation={validation}
                  estimate={estimate}
                  hasStoredAuth={hasStoredAuth}
                  authExpiredOrIncomplete={authExpiredOrIncomplete}
                  authExpiredReason={activeAccount?.expired_reason}
                  needsBrowserLogin={authNote?.kind === 'login'}
                  onBrowserLogin={handleLoginBeforeStart}
                  onShowLogs={() => setLogModalOpen(true)}
                  onShowData={onShowData}
                  onGoPlatformConfig={
                    onGoPlatformConfig ? () => onGoPlatformConfig(config.platform) : undefined
                  }
                />
              )}
              <RecentRuns
                running={isDisabled}
                live={isDisabled ? progress : null}
                onLoad={handleLoadRun}
                onShowData={onShowData}
                onShowLogs={() => setLogModalOpen(true)}
              />
            </div>
          </aside>
        </div>
      </div>

      <CreatorResolveDialog
        open={resolveOpen}
        groups={resolveGroups}
        selections={resolveSelections}
        platform={config.platform}
        onOpenChange={setResolveOpen}
        onSelect={(query, creatorId) =>
          setResolveSelections((prev) => ({ ...prev, [query]: creatorId }))
        }
        onConfirm={handleResolveConfirm}
      />

      {/* 日志就地弹窗：看一眼最近输出不用离开采集页，需要完整视图时再跳「日志」页 */}
      <TaskLogModal
        open={logModalOpen}
        onOpenChange={setLogModalOpen}
        runId={progress?.run_id ?? null}
        taskTitle={tc(`platform.${progress?.platform || config.platform}`)}
        isRunning={isDisabled}
        onOpenFullPage={onShowLogs}
      />

      {/* 本次停留期间因登录失效中止的那一轮：就地重新扫码，成功后按该轮记录续采 */}
      <ReloginResumeDialog
        open={Boolean(relogin)}
        platform={relogin?.platform ?? config.platform}
        runId={relogin?.runId ?? null}
        reasonText={relogin?.reason}
        onOpenChange={(next) => {
          if (!next) setRelogin(null)
        }}
        onResume={handleResume}
      />
    </div>
  )
}

function pickAutoCandidate(
  query: string,
  candidates: CreatorCandidate[],
): CreatorCandidate | null {
  const needle = query.trim().toLowerCase()
  const exact = candidates.find((candidate) =>
    [candidate.nickname, candidate.unique_id, candidate.short_id].some(
      (value) => value.trim().toLowerCase() === needle,
    ),
  )
  if (exact) return exact
  return candidates.length === 1 ? candidates[0] : null
}

function getResolveErrorMessage(
  error: unknown,
  t: (key: string) => string,
): { title: string; description?: string } {
  if (isAxiosError(error)) {
    const status = error.response?.status
    const detail =
      typeof error.response?.data?.detail === 'string' ? error.response.data.detail : undefined
    if (status === 400) return { title: t('resolve.errorPlatform') }
    if (status === 409) return { title: t('resolve.errorBusy') }
    if (status === 503) return { title: t('resolve.errorUnavailable'), description: detail }
    if (!error.response) return { title: t('resolve.errorNetwork') }
    return { title: t('resolve.errorGeneric'), description: detail }
  }
  return { title: t('resolve.errorGeneric') }
}
