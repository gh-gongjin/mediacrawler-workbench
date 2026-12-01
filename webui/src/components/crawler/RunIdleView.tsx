import { useTranslation } from 'react-i18next'
import { AlertTriangle, Loader2, Play } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { formatNumber } from '@/lib/format'
import { EstimateFigure } from './RunFigures'
import { TaskSentence } from './TaskSentence'
import type { RunEstimate, RunValidation, TaskInfo } from './runTypes'

interface RunIdleViewProps {
  status: string
  startError: string | null
  validation: RunValidation | null
  estimate: RunEstimate
  taskInfo: TaskInfo
  isStarting: boolean
  onStart: () => void
  onFocusField: (targetId: string) => void
  onShowLogs: () => void
}

export function RunIdleView({
  status,
  startError,
  validation,
  estimate,
  taskInfo,
  isStarting,
  onStart,
  onFocusField,
  onShowLogs,
}: RunIdleViewProps) {
  const { t, i18n } = useTranslation('config')

  return (
    <div className="mt-3">
      {startError ? (
        <div className="mb-3 rounded-lg border border-bad/25 bg-bad-soft px-3 py-2">
          <p className="flex items-center gap-1.5 text-[11.5px] font-medium text-bad">
            <AlertTriangle className="h-3.5 w-3.5 flex-shrink-0" />
            {t('run.statusFailed')}
          </p>
          <p className="mt-1 break-words text-[11px] leading-[1.6] text-bad">{startError}</p>
          <button
            type="button"
            onClick={onShowLogs}
            className="mt-1 text-[11px] font-medium text-bad underline underline-offset-2 transition-opacity hover:opacity-75"
          >
            {t('run.viewLogs')}
          </button>
        </div>
      ) : status === 'error' ? (
        <button
          type="button"
          onClick={onShowLogs}
          className="mb-3 flex items-start gap-1.5 text-left text-[11.5px] leading-[1.6] text-bad transition-opacity hover:opacity-75"
        >
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
          {t('run.startError')}
        </button>
      ) : null}
      <p className="text-[15px] font-medium leading-6 text-ink">
        <TaskSentence info={taskInfo} />
      </p>

      <div className="mt-4 rounded-lg border border-line bg-app-surface-2 px-3.5 py-3">
        {estimate.unlimited ? (
          <>
            <div className="grid grid-cols-2 gap-3">
              <EstimateFigure value={t('run.noLimit')} label={t('run.capContents')} />
              <EstimateFigure value="—" label={t('run.capComments')} />
            </div>
            <p className="mt-1.5 text-[10.5px] leading-[1.6] text-ink-faint">
              {estimate.pendingReason}
            </p>
          </>
        ) : estimate.ready ? (
          <>
            <div className={cn('grid gap-3', estimate.commentsEnabled && 'grid-cols-2')}>
              <EstimateFigure
                value={formatNumber(estimate.contents, i18n.language)}
                label={t('run.capContents')}
              />
              {estimate.commentsEnabled && (
                <EstimateFigure
                  value={formatNumber(estimate.comments, i18n.language)}
                  label={t('run.capComments')}
                />
              )}
            </div>
            <p className="mt-1.5 text-[10.5px] leading-[1.6] text-ink-faint">
              {estimate.breakdown}
            </p>
            {estimate.repliesNote && (
              <p className="mt-0.5 text-[10.5px] leading-[1.6] text-ink-faint">
                {t('quantity.repliesNote')}
              </p>
            )}
            {estimate.overshoot && (
              <p className="mt-0.5 text-[10.5px] leading-[1.6] text-ink-faint">
                {t('quantity.overshoot')}
              </p>
            )}
          </>
        ) : (
          <p className="text-[11.5px] leading-[1.6] text-ink-muted">{estimate.pendingReason}</p>
        )}
      </div>

      {validation && (
        <button
          type="button"
          onClick={() => onFocusField(validation.targetId)}
          className="mt-2.5 flex items-start gap-1.5 text-left text-[11.5px] leading-[1.6] text-bad transition-opacity hover:opacity-75"
        >
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
          <span>
            {validation.message}
            <span className="ml-1 font-medium underline underline-offset-2">{t('run.fix')}</span>
          </span>
        </button>
      )}

      <Button
        onClick={onStart}
        onMouseDown={() => {
          const active = document.activeElement
          if (active instanceof HTMLElement) active.blur()
        }}
        variant={validation ? 'secondary' : 'default'}
        disabled={isStarting}
        className="mt-3 h-10 w-full"
      >
        {isStarting ? <Loader2 className="animate-spin" /> : <Play className="fill-current" />}
        {isStarting ? t('button.starting') : t('button.start')}
      </Button>
    </div>
  )
}
