import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { Eraser, RotateCcw, ScrollText, SearchX, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useCrawlerStore, selectAnyCrawlRunning } from '@/store/crawlerStore'
import { formatLogEntry } from '@/lib/logFormatter'
import { cn } from '@/lib/utils'

type LevelFilter = 'all' | 'info' | 'success' | 'warning' | 'error' | 'debug'

const LEVELS: LevelFilter[] = ['all', 'info', 'success', 'warning', 'error', 'debug']

const levelDot: Record<string, string> = {
  info: 'bg-ink-faint',
  debug: 'bg-ink-faint',
  success: 'bg-good',
  warning: 'bg-amber-500',
  error: 'bg-bad',
}

const levelText: Record<string, string> = {
  info: 'text-ink-muted',
  debug: 'text-ink-faint',
  success: 'text-good',
  warning: 'text-amber-500',
  error: 'text-bad',
}

const levelBodyText: Record<string, string> = {
  info: 'text-ink',
  debug: 'text-ink-secondary',
  success: 'text-ink',
  warning: 'text-amber-500',
  error: 'text-bad',
}

const statusDot: Record<string, string> = {
  idle: 'bg-ink-faint',
  running: 'bg-good',
  stopping: 'bg-amber-500',
  error: 'bg-bad',
}

export function LogsPage() {
  const { t } = useTranslation('terminal')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()

  const logs = useCrawlerStore((state) => state.logs)
  const status = useCrawlerStore(selectAnyCrawlRunning) ? 'running' : 'idle'
  const clearedAfterLogId = useCrawlerStore((state) => state.clearedAfterLogId)
  const clearLogs = useCrawlerStore((state) => state.clearLogs)
  const restoreLogs = useCrawlerStore((state) => state.restoreLogs)

  const [level, setLevel] = useState<LevelFilter>('all')
  const [autoScroll, setAutoScroll] = useState(true)
  const scrollRef = useRef<HTMLDivElement>(null)

  const formattedEntries = useMemo(
    () =>
      logs
        .map((log) => {
          const formatted = formatLogEntry(log)
          return {
            ...log,
            level: formatted.level,
            formatted,
          }
        })
        .filter((item) => !item.formatted.skip),
    [logs],
  )

  const counts = useMemo(() => {
    const result: Record<LevelFilter, number> = {
      all: formattedEntries.length,
      info: 0,
      success: 0,
      warning: 0,
      error: 0,
      debug: 0,
    }
    for (const log of formattedEntries) {
      if (log.level in result) result[log.level] += 1
    }
    return result
  }, [formattedEntries])

  const filteredLogs = useMemo(
    () =>
      level === 'all'
        ? formattedEntries
        : formattedEntries.filter((log) => log.level === level),
    [formattedEntries, level],
  )

  useEffect(() => {
    if (!autoScroll) return
    const element = scrollRef.current
    if (element) element.scrollTop = element.scrollHeight
  }, [filteredLogs, autoScroll])

  const handleScroll = () => {
    const element = scrollRef.current
    if (!element) return
    const atBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 24
    if (!atBottom) setAutoScroll(false)
  }

  const handleRestore = async () => {
    restoreLogs()
    await queryClient.invalidateQueries({ queryKey: ['crawlerLogs'] })
  }

  const isCleared = clearedAfterLogId !== null

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="flex min-h-0 w-full flex-1 flex-col px-5 py-6 lg:px-7 lg:py-7">
        <header className="mb-5 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('nav.logs', { ns: 'common' })}
            </h1>
          </div>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-app-surface px-2.5 py-1 text-[11px] text-ink-secondary">
            <span
              className={cn(
                'h-1.5 w-1.5 rounded-full',
                statusDot[status],
                status === 'running' && 'animate-pulse-soft',
              )}
            />
            {status === 'running' ? t('status.live') : tc(`status.${status}`)}
          </span>
        </header>

        <section className="panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-2.5">
            <div className="flex items-center gap-2.5">
              <Select value={level} onValueChange={(value) => setLevel(value as LevelFilter)}>
                <SelectTrigger className="h-8 w-[118px] text-[12px]" aria-label={t('header.filter')}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {LEVELS.map((value) => (
                    <SelectItem key={value} value={value}>
                      {t(`filter.${value}`)}
                      {counts[value] > 0 && (
                        <span className="num ml-1.5 text-[11px] text-ink-faint">{counts[value]}</span>
                      )}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <span className="text-[11.5px] text-ink-muted">
                {t('header.entries', { count: filteredLogs.length })}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <label className="flex cursor-pointer items-center gap-2 text-[11.5px] text-ink-secondary">
                <Switch
                  checked={autoScroll}
                  onCheckedChange={setAutoScroll}
                  aria-label={t('header.autoScroll')}
                />
                {t('header.autoScroll')}
              </label>

              {isCleared && (
                <Button variant="outline" size="sm" onClick={() => void handleRestore()}>
                  <RotateCcw className="h-3.5 w-3.5" />
                  {t('header.restore')}
                </Button>
              )}

              <Button
                variant="ghost"
                size="sm"
                onClick={clearLogs}
                disabled={logs.length === 0}
              >
                <Trash2 className="h-3.5 w-3.5" />
                {t('header.clear')}
              </Button>
            </div>
          </div>

          <div
            ref={scrollRef}
            onScroll={handleScroll}
            className="min-h-0 flex-1 overflow-y-auto bg-app-surface"
          >
            {filteredLogs.length === 0 ? (
              <div className="flex h-full min-h-[280px] flex-col items-center justify-center px-6 py-12 text-center">
                <div className="flex h-10 w-10 items-center justify-center rounded-full border border-line bg-app-surface-2 text-ink-muted">
                  {isCleared ? (
                    <Eraser className="h-4 w-4" />
                  ) : level !== 'all' && logs.length > 0 ? (
                    <SearchX className="h-4 w-4" />
                  ) : (
                    <ScrollText className="h-4 w-4" />
                  )}
                </div>
                <h3 className="mt-3 text-[13.5px] font-medium text-ink">
                  {isCleared
                    ? t('clearedHint')
                    : level !== 'all' && logs.length > 0
                      ? t('empty.filtered')
                      : t('empty.title')}
                </h3>
                {!isCleared && level === 'all' && (
                  <p className="mt-1 max-w-sm text-[12px] leading-5 text-ink-muted">
                    {t('empty.description')}
                  </p>
                )}
                {isCleared ? (
                  <Button variant="outline" size="sm" className="mt-4" onClick={() => void handleRestore()}>
                    <RotateCcw className="h-3.5 w-3.5" />
                    {t('header.restore')}
                  </Button>
                ) : level !== 'all' && logs.length > 0 ? (
                  <Button variant="outline" size="sm" className="mt-4" onClick={() => setLevel('all')}>
                    {t('empty.clearFilter')}
                  </Button>
                ) : null}
              </div>
            ) : (
              <div className="py-1">
                {filteredLogs.map((log) => (
                  <div
                    key={log.id}
                    className="flex items-start gap-3 px-4 py-1.5 transition-colors hover:bg-app-surface-2"
                  >
                    <span className="w-[58px] flex-shrink-0 font-mono text-[10.5px] leading-5 text-ink-faint">
                      {log.timestamp}
                    </span>
                    <span
                      className={cn(
                        'mt-[7px] h-1.5 w-1.5 flex-shrink-0 rounded-full',
                        levelDot[log.level] ?? levelDot.info,
                      )}
                    />
                    <span
                      className={cn(
                        'w-[52px] flex-shrink-0 text-[10px] font-medium leading-5',
                        levelText[log.level] ?? levelText.info,
                      )}
                    >
                      {t(`filter.${log.level}`)}
                    </span>
                    <span
                      className={cn(
                        'log-message min-w-0 flex-1 text-[12.5px] leading-5',
                        levelBodyText[log.level] ?? levelBodyText.info,
                      )}
                    >
                      <span>{log.formatted.friendlyText}</span>
                      {log.formatted.rawErrorText && (
                        <span className="ml-1 font-mono text-[11.5px] opacity-85">
                          （{log.formatted.rawErrorText}）
                        </span>
                      )}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  )
}
