import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useCrawlerStore } from '@/store/crawlerStore'
import { useNow, useStartCrawler, useStopCrawler } from '@/hooks/useCrawler'
import { getCrawlValidationIssue } from '@/lib/crawlValidation'
import { extractSpecifiedEntries, normalizeStartConfig } from '@/lib/startConfig'
import { formatDuration } from '@/lib/format'
import { RunDoneView } from './RunDoneView'
import { RunHeader } from './RunHeader'
import { RunIdleView } from './RunIdleView'
import { RunLiveView } from './RunLiveView'
import { isFailureReason, splitValues } from './runText'
import type { RunEstimate, RunStage, RunValidation, TaskInfo, Tone } from './runTypes'

interface RunPanelProps {
  validation: RunValidation | null
  estimate: RunEstimate
  hasStoredAuth?: boolean
  authExpiredOrIncomplete?: boolean
  authExpiredReason?: string
  /** 该平台没有匿名入口，未登录时应先弹浏览器登录，而不是直接起一次注定失败的采集 */
  needsBrowserLogin?: boolean
  onBrowserLogin?: () => void
  onShowLogs: () => void
  onShowData: (runId?: string) => void
  onGoPlatformConfig?: () => void
}

export function RunPanel({
  validation,
  estimate,
  hasStoredAuth = false,
  authExpiredOrIncomplete = false,
  authExpiredReason,
  needsBrowserLogin = false,
  onBrowserLogin,
  onShowLogs,
  onShowData,
  onGoPlatformConfig,
}: RunPanelProps) {
  const { t } = useTranslation('config')
  const config = useCrawlerStore((state) => state.config)
  const status = useCrawlerStore((state) => state.status)
  const platform = useCrawlerStore((state) => state.platform)
  const crawlerType = useCrawlerStore((state) => state.crawlerType)
  const startedAt = useCrawlerStore((state) => state.startedAt)
  const progress = useCrawlerStore((state) => state.progress)
  const startError = useCrawlerStore((state) => state.startError)
  const setStartError = useCrawlerStore((state) => state.setStartError)
  const updateConfig = useCrawlerStore((state) => state.updateConfig)
  const logs = useCrawlerStore((state) => state.logs)

  const { mutate: startCrawler, isPending: isStarting } = useStartCrawler()
  const { mutate: stopCrawler, isPending: isStopPending } = useStopCrawler()

  const isRunning = status === 'running'
  const isStopping = status === 'stopping'
  const isLive = isRunning || isStopping
  const isBusy = isStarting || isStopPending
  const now = useNow(isLive)

  // A rejected/failed start must not fall back to the previous finished run.
  const failed = Boolean(startError) || status === 'error'
  const liveProgress = isLive && progress ? progress : null
  const lastProgress = !isLive && progress?.finished_at ? progress : null
  const configSignature = JSON.stringify(config)
  const [doneSignature, setDoneSignature] = useState<string | null>(null)
  const wasLive = useRef(false)
  const stage: RunStage = isLive
    ? 'live'
    : !failed && lastProgress && doneSignature === configSignature
      ? 'done'
      : 'idle'

  useEffect(() => {
    if (isLive) {
      wasLive.current = true
      setDoneSignature(null)
      return
    }
    if (wasLive.current && lastProgress) {
      wasLive.current = false
      setDoneSignature(configSignature)
    }
  }, [isLive, lastProgress, configSignature])
  const recentLogs = logs.slice(-4).reverse()

  const startStamp = isLive
    ? startedAt ?? liveProgress?.started_at ?? null
    : lastProgress?.started_at ?? null
  const elapsed = isLive
    ? startStamp
      ? formatDuration(startStamp, now)
      : null
    : stage === 'done' && lastProgress?.started_at && lastProgress.finished_at
      ? formatDuration(lastProgress.started_at, new Date(lastProgress.finished_at).getTime())
      : null

  const statusInfo = getStatusInfo()
  const activeProgress = liveProgress ?? (stage === 'done' ? lastProgress : null)
  const taskInfo: TaskInfo = activeProgress
    ? {
        platform: activeProgress.platform ?? platform ?? config.platform,
        mode: activeProgress.crawler_type ?? crawlerType ?? config.crawler_type,
        queries: activeProgress.queries ?? [],
        count: activeProgress.targets?.units ?? (activeProgress.queries ?? []).length,
        resume: activeProgress.targets?.creator_resume ?? null,
      }
    : {
        platform: config.platform,
        mode: config.crawler_type,
        queries: currentQueries(),
        count:
          config.crawler_type === 'detail'
            ? extractSpecifiedEntries(config.specified_ids).length
            : splitValues(
                config.crawler_type === 'search' ? config.keywords : config.creator_ids,
              ).length,
        resume:
          config.crawler_type === 'creator' &&
          config.creator_resume &&
          config.creator_resume !== 'none'
            ? config.creator_resume
            : null,
      }

  const counting = activeProgress?.counting ?? activeProgress?.tracking ?? false
  const browsable = activeProgress?.tracking ?? false
  const commentsTracked = activeProgress?.targets?.comments_enabled ?? true
  const hasSavedRecords =
    ((activeProgress?.counts.contents ?? 0) + (activeProgress?.counts.comments ?? 0)) > 0

  const handleStart = () => {
    const normalized = normalizeStartConfig(useCrawlerStore.getState().config)
    const issue = getCrawlValidationIssue(normalized, hasStoredAuth)
    if (issue && issue.key !== 'validation.cookies') {
      focusField(issue.targetId)
      return
    }
    if (authExpiredOrIncomplete || issue?.key === 'validation.cookies') {
      // 就地报错：原因写在运行面板里，由用户自己决定要不要去更新登录态。
      // 这里不再弹提示条、也不把人强制带到平台配置页。
      setStartError(authExpiredReason || t('platformAuth.expired'))
      return
    }
    if (needsBrowserLogin && onBrowserLogin) {
      // 登录成功后由采集页轮询到 saved，再自动接着跑本次采集
      onBrowserLogin()
      return
    }
    updateConfig(normalized)
    startCrawler(normalized)
  }

  function currentQueries(): string[] {
    if (config.crawler_type === 'search') return splitValues(config.keywords)
    if (config.crawler_type === 'detail') return extractSpecifiedEntries(config.specified_ids)
    return splitValues(config.creator_ids)
  }

  function focusField(targetId: string) {
    // 采集页自己的校验只在采集页里解决。`crawl-cookies` 这个目标在采集页上并没有对应输入框
    // （凭证统一在配置中心维护），所以这里不再借它把人带到平台配置页——那等于用一条校验
    // 劫持导航。改为在本面板就地说明原因，并把视线带回本页的配置卡片。
    if (targetId === 'crawl-cookies') {
      setStartError(authExpiredReason || t('platformAuth.expired'))
      document.getElementById('crawl-config')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      return
    }
    const element = document.getElementById(targetId)
    if (!element) return
    element.scrollIntoView({ behavior: 'smooth', block: 'center' })
    element.focus({ preventScroll: true })
  }

  function getStatusInfo(): { label: string; tone: Tone } {
    if (isStopping) return { label: t('run.statusStopping'), tone: 'warn' }
    if (isRunning) return { label: t('run.statusRunning'), tone: 'live' }
    if (startError) return { label: t('run.statusFailed'), tone: 'bad' }
    if (status === 'error') return { label: t('run.statusError'), tone: 'bad' }
    if (stage === 'done' && lastProgress) {
      if (lastProgress.stopped) {
        return { label: t('run.statusStopped'), tone: 'warn' }
      }
      const noRecords = lastProgress.counts.contents + lastProgress.counts.comments === 0
      const noSkipped = (lastProgress.skipped ?? 0) <= 0
      // 「一条没采到」本身不是失败：首页推荐流这轮没新作品、关键词暂时无匹配都算正常收尾。
      // 只有真的记下了失败条目才算失败，否则用户会把「跑完了但没新增」当成程序挂掉。
      const isEmptyNonResumeFailure =
        noRecords &&
        noSkipped &&
        !lastProgress.targets?.creator_resume &&
        (lastProgress.failures?.length ?? 0) > 0
      if (isFailureReason(lastProgress.stop_reason) || isEmptyNonResumeFailure) {
        return { label: t('run.statusRunFailed'), tone: 'bad' }
      }
      return { label: t('run.statusDone'), tone: 'good' }
    }
    return validation
      ? { label: t('run.needsConfig'), tone: 'warn' }
      : { label: t('run.ready'), tone: 'neutral' }
  }

  return (
    <section className="panel p-4">
      <RunHeader
        statusInfo={statusInfo}
        elapsed={elapsed}
        stage={stage}
        isLive={isLive}
        isStopping={isStopping}
        isBusy={isBusy}
        onStop={() => stopCrawler(config.platform)}
      />

      {stage === 'idle' && (
        <RunIdleView
          status={status}
          startError={startError}
          validation={validation}
          estimate={estimate}
          taskInfo={taskInfo}
          isStarting={isStarting}
          onStart={handleStart}
          onFocusField={focusField}
          onShowLogs={onShowLogs}
        />
      )}

      {stage === 'live' && (
        <RunLiveView
          taskInfo={taskInfo}
          liveProgress={liveProgress}
          counting={counting}
          commentsTracked={commentsTracked}
          recentLogs={recentLogs}
          onShowLogs={onShowLogs}
        />
      )}

      {stage === 'done' && lastProgress && (
        <RunDoneView
          progress={lastProgress}
          taskInfo={taskInfo}
          browsable={browsable}
          hasSavedRecords={hasSavedRecords}
          commentsTracked={commentsTracked}
          isStarting={isStarting}
          recentLogs={recentLogs}
          onStart={handleStart}
          onShowLogs={onShowLogs}
          onShowData={onShowData}
          onGoPlatformConfig={onGoPlatformConfig}
        />
      )}
    </section>
  )
}
