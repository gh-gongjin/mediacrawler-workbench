import { useTranslation } from 'react-i18next'
import { Loader2 } from 'lucide-react'
import type { CrawlerProgress } from '@/types/crawler'
import { LogBox } from './LogBox'
import { LiveCount } from './RunFigures'
import { TaskSentence } from './TaskSentence'
import { contentsTarget, isDiscoveredTarget } from './runText'
import type { TaskInfo } from './runTypes'

interface RunLiveViewProps {
  taskInfo: TaskInfo
  liveProgress: CrawlerProgress | null
  counting: boolean
  commentsTracked: boolean
  recentLogs: Array<{ id: number; timestamp: string; level: string; message: string }>
  onShowLogs: () => void
}

export function RunLiveView({
  taskInfo,
  liveProgress,
  counting,
  commentsTracked,
  recentLogs,
  onShowLogs,
}: RunLiveViewProps) {
  const { t, i18n } = useTranslation('config')
  const { t: tl } = useTranslation('terminal')
  const counts = liveProgress?.counts
  const targets = liveProgress?.targets ?? null

  return (
    <div className="mt-2.5">
      <p className="text-[11.5px] leading-5 text-ink-muted">
        <TaskSentence info={taskInfo} />
      </p>

      {liveProgress ? (
        counting ? (
          <div className="mt-2.5 space-y-2.5">
            <LiveCount
              label={t('run.crawledContents')}
              value={counts?.contents ?? 0}
              max={contentsTarget(targets)}
              locale={i18n.language}
              noLimit={t('run.noLimit')}
              maxHint={isDiscoveredTarget(targets) ? t('run.discoveredHint') : undefined}
            />
            {commentsTracked && (
              <LiveCount
                label={t('run.crawledComments')}
                value={counts?.comments ?? 0}
                max={targets?.max_comments ?? 0}
                locale={i18n.language}
                noLimit={t('run.noLimit')}
              />
            )}
          </div>
        ) : (
          <p className="mt-2.5 rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[11px] leading-[1.6] text-ink-muted">
            {t('run.trackingUnavailable')}
          </p>
        )
      ) : (
        <p className="mt-2.5 flex items-center gap-1.5 text-[11.5px] text-ink-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          {t('run.waitingProgress')}
        </p>
      )}

      <LogBox
        title={t('run.liveOutput')}
        logs={recentLogs}
        emptyText={t('run.waitingLogs')}
        viewAllLabel={t('run.viewAll')}
        onViewAll={onShowLogs}
        levelLabel={(level) => tl(`filter.${level}`)}
        noLogsLabel={t('run.noLogs')}
      />
      <p className="mt-2 text-[10.5px] leading-[1.6] text-ink-faint">{t('run.leaveHint')}</p>
    </div>
  )
}
