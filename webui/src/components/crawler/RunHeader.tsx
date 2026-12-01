import { useTranslation } from 'react-i18next'
import { Loader2, Square } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { RunStage, Tone } from './runTypes'

const toneClasses: Record<Tone, { pill: string; dot: string }> = {
  neutral: { pill: 'border-line bg-app-surface-2 text-ink-secondary', dot: 'bg-ink-faint' },
  live: { pill: 'border-good/25 bg-good-soft text-good', dot: 'bg-good animate-pulse-soft' },
  warn: { pill: 'border-warn/25 bg-warn-soft text-warn', dot: 'bg-warn' },
  good: { pill: 'border-good/25 bg-good-soft text-good', dot: 'bg-good' },
  bad: { pill: 'border-bad/25 bg-bad-soft text-bad', dot: 'bg-bad' },
}

interface RunHeaderProps {
  statusInfo: { label: string; tone: Tone }
  elapsed: string | null
  stage: RunStage
  isLive: boolean
  isStopping: boolean
  isBusy: boolean
  onStop: () => void
}

export function RunHeader({
  statusInfo,
  elapsed,
  stage,
  isLive,
  isStopping,
  isBusy,
  onStop,
}: RunHeaderProps) {
  const { t } = useTranslation('config')

  return (
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <h2 className="text-[13.5px] font-semibold text-ink">{t('run.title')}</h2>
        <span
          className={cn(
            'inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-[10.5px]',
            toneClasses[statusInfo.tone].pill,
          )}
        >
          <span className={cn('h-1.5 w-1.5 rounded-full', toneClasses[statusInfo.tone].dot)} />
          {statusInfo.label}
        </span>
      </div>
      <div className="flex flex-shrink-0 items-center gap-2">
        {elapsed && (
          <span className="num font-mono text-[11.5px] text-ink-muted">
            {stage === 'done' ? t('run.elapsedDone', { value: elapsed }) : elapsed}
          </span>
        )}
        {isLive && (
          <Button
            type="button"
            size="sm"
            variant="destructive"
            disabled={isBusy}
            onClick={onStop}
            className="h-7 px-2.5"
          >
            {isStopping ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Square className="h-3 w-3 fill-current" />
            )}
            {isStopping ? t('button.stopping') : t('run.stopShort')}
          </Button>
        )}
      </div>
    </header>
  )
}
