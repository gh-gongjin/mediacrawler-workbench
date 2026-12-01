import { useTranslation } from 'react-i18next'
import { ArrowRight, ArrowUpRight, Loader2, Play } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { formatNumber } from '@/lib/format'
import { LogBox } from './LogBox'
import { TaskSentence } from './TaskSentence'
import { contentsTarget, isDiscoveredTarget, isFailureReason, isWarnReason } from './runText'
import type { CrawlerProgress } from '@/types/crawler'
import type { TaskInfo } from './runTypes'

interface RunDoneViewProps {
  progress: CrawlerProgress
  taskInfo: TaskInfo
  browsable: boolean
  hasSavedRecords: boolean
  commentsTracked: boolean
  isStarting: boolean
  recentLogs: Array<{ id: number; timestamp: string; level: string; message: string }>
  onStart: () => void
  onShowLogs: () => void
  onShowData: (runId?: string) => void
  onGoPlatformConfig?: () => void
}

export function RunDoneView({
  progress,
  taskInfo,
  browsable,
  hasSavedRecords,
  commentsTracked,
  isStarting,
  recentLogs,
  onStart,
  onShowLogs,
  onShowData,
  onGoPlatformConfig,
}: RunDoneViewProps) {
  const { t, i18n } = useTranslation('config')
  const { t: tl } = useTranslation('terminal')
  const canBrowse = browsable && hasSavedRecords
  const reason = progress.stop_reason
  const noRecords = progress.counts.contents === 0 && progress.counts.comments === 0
  const resume = progress.targets?.creator_resume
  const platformBlocked = isFailureReason(reason)
  // A resume run that returns nothing is "up to date", not a keyword problem.
  const zeroNoteKey =
    noRecords && !progress.stopped && !platformBlocked && reason !== 'unavailable'
      ? resume === 'newer'
        ? 'run.noUpdates'
        : resume === 'older'
          ? 'run.noOlder'
          : 'run.noResults'
      : null
  const contentLimit = contentsTarget(progress.targets)
  const commentLimit = progress.targets?.max_comments ?? 0
  const visibleReason = reason === 'no_results' && zeroNoteKey ? null : reason
  const reasonTone = isWarnReason(visibleReason)
    ? 'warn'
    : visibleReason === 'error'
      ? 'bad'
      : 'neutral'
  const needsAuthUpdate =
    visibleReason === 'login_expired' || visibleReason === 'risk_control'
  const reasonClasses: Record<string, string> = {
    warn: 'border-warn/25 bg-warn-soft text-warn',
    bad: 'border-bad/25 bg-bad-soft text-bad',
    neutral: 'border-line bg-app-surface-2 text-ink-secondary',
  }

  return (
    <div className="mt-2.5">
      <p className="text-[11.5px] leading-5 text-ink-muted">
        <TaskSentence info={taskInfo} />
      </p>
      <div className="mt-2.5 grid grid-cols-2 gap-3">
        <div>
          <div className="num font-mono text-[26px] font-semibold leading-8 text-ink">
            {formatNumber(progress.counts.contents, i18n.language)}
            {contentLimit > 0 && (
              <span
                className="text-[14px] font-normal text-ink-faint"
                title={isDiscoveredTarget(progress.targets) ? t('run.discoveredHint') : undefined}
              >
                /{formatNumber(contentLimit, i18n.language)}
              </span>
            )}
          </div>
          <div className="text-[10.5px] text-ink-muted">{t('run.crawledContents')}</div>
        </div>
        {commentsTracked && (
          <div>
            <div className="num font-mono text-[26px] font-semibold leading-8 text-ink">
              {formatNumber(progress.counts.comments, i18n.language)}
              {commentLimit > 0 && (
                <span className="text-[14px] font-normal text-ink-faint">
                  /{formatNumber(commentLimit, i18n.language)}
                </span>
              )}
            </div>
            <div className="text-[10.5px] text-ink-muted">{t('run.crawledComments')}</div>
          </div>
        )}
      </div>

      {zeroNoteKey && (
        <p className="mt-2.5 rounded-md border border-line bg-app-surface-2 px-2.5 py-2 text-[11.5px] leading-5 text-ink-secondary">
          {t(zeroNoteKey)}
        </p>
      )}

      {visibleReason && (
        <div
          className={`mt-2.5 rounded-md border px-2.5 py-2 text-[11.5px] leading-5 ${reasonClasses[reasonTone]}`}
        >
          <p>
            {t(`run.stopReason.${visibleReason}`, { defaultValue: t('run.stopReason.unknown') })}
            {progress.stop_detail && (
              <span className="ml-1 opacity-75">({progress.stop_detail})</span>
            )}
          </p>
          {needsAuthUpdate && onGoPlatformConfig && (
            <button
              type="button"
              onClick={onGoPlatformConfig}
              className="mt-1.5 inline-flex items-center gap-1 font-semibold underline underline-offset-2 hover:opacity-80"
            >
              {t('platformAuth.relogin')}
              <ArrowUpRight className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-stretch gap-2">
        <Button
          onClick={() => (canBrowse ? onShowData(`run:${progress.run_id}`) : onShowLogs())}
          className="h-9 min-w-[140px] flex-1"
        >
          {canBrowse ? t('run.viewBatch') : t('run.viewLogs')}
          {canBrowse ? (
            <ArrowUpRight className="h-3.5 w-3.5" />
          ) : (
            <ArrowRight className="h-3.5 w-3.5" />
          )}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={onStart}
          disabled={isStarting}
          className="h-9 flex-shrink-0"
        >
          {isStarting ? <Loader2 className="animate-spin" /> : <Play className="fill-current" />}
          {t('run.rerun')}
        </Button>
      </div>

      <LogBox
        title={t('run.runLogs')}
        logs={recentLogs}
        emptyText={t('run.noLogs')}
        viewAllLabel={t('run.viewAll')}
        onViewAll={onShowLogs}
        levelLabel={(level) => tl(`filter.${level}`)}
        noLogsLabel={t('run.noLogs')}
      />
    </div>
  )
}
