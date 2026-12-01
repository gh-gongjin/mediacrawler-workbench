import { ArrowRight } from 'lucide-react'
import { formatLogEntry } from '@/lib/logFormatter'
import { cn } from '@/lib/utils'

const levelDot: Record<string, string> = {
  info: 'bg-ink-faint',
  debug: 'bg-ink-faint',
  success: 'bg-good',
  warning: 'bg-amber-500',
  error: 'bg-bad',
}

const levelBodyText: Record<string, string> = {
  info: 'text-ink',
  debug: 'text-ink-secondary',
  success: 'text-ink',
  warning: 'text-amber-500',
  error: 'text-bad',
}

interface LogBoxProps {
  title: string
  logs: Array<{ id: number; timestamp: string; level: string; message: string }>
  emptyText: string
  viewAllLabel: string
  onViewAll: () => void
  levelLabel: (level: string) => string
  noLogsLabel: string
}

export function LogBox({
  title,
  logs,
  emptyText,
  viewAllLabel,
  onViewAll,
  levelLabel,
  noLogsLabel,
}: LogBoxProps) {
  const formattedLogs = logs
    .map((log) => {
      const formatted = formatLogEntry(log)
      return {
        ...log,
        level: formatted.level,
        formatted,
      }
    })
    .filter((item) => !item.formatted.skip)

  return (
    <div className="mt-3 rounded-lg border border-line bg-app-surface-2">
      <div className="flex items-center justify-between gap-3 px-3 pb-1 pt-2">
        <span className="text-[10.5px] text-ink-muted">{title}</span>
        <button
          type="button"
          onClick={onViewAll}
          className="inline-flex items-center gap-0.5 text-[10.5px] text-ink-muted transition-colors hover:text-ink"
        >
          {viewAllLabel}
          <ArrowRight className="h-3 w-3" />
        </button>
      </div>
      {formattedLogs.length === 0 ? (
        <p className="px-3 pb-2.5 pt-1 text-[11px] text-ink-faint">{emptyText || noLogsLabel}</p>
      ) : (
        <ul className="space-y-1 px-3 pb-2.5 pt-0.5">
          {formattedLogs.map((log) => (
            <li key={log.id} className="flex items-start gap-2">
              <span className={cn('mt-[6px] h-1 w-1 flex-shrink-0 rounded-full', levelDot[log.level])} />
              <div className="min-w-0">
                <div className="text-[9.5px] text-ink-faint">
                  {log.timestamp}
                  {' · '}
                  {levelLabel(log.level)}
                </div>
                <p
                  className={cn(
                    'log-message line-clamp-2 text-[10.5px] leading-[1.55]',
                    levelBodyText[log.level] ?? levelBodyText.info,
                  )}
                >
                  <span>{log.formatted.friendlyText}</span>
                  {log.formatted.rawErrorText && (
                    <span className="ml-1 font-mono text-[10px] opacity-85">
                      （{log.formatted.rawErrorText}）
                    </span>
                  )}
                </p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
