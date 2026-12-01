import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery } from '@tanstack/react-query'
import { Loader2, ScrollText, SearchX } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { crawlerApi } from '@/lib/api'
import { formatLogEntry } from '@/lib/logFormatter'
import { useCrawlerStore } from '@/store/crawlerStore'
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

export interface TaskLogModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  runId: string | null
  taskTitle?: string
  isRunning?: boolean
  /** 传了就在底部多一个「打开日志页」，给「就地看一眼但需要完整视图」的场景留出口 */
  onOpenFullPage?: () => void
}

export function TaskLogModal({
  open,
  onOpenChange,
  runId,
  taskTitle,
  isRunning = false,
  onOpenFullPage,
}: TaskLogModalProps) {
  const { t } = useTranslation('terminal')
  const { t: tt } = useTranslation('tasks')
  const storeLogs = useCrawlerStore((state) => state.logs)

  const [level, setLevel] = useState<LevelFilter>('all')
  const [autoScroll, setAutoScroll] = useState(true)
  const scrollRef = useRef<HTMLDivElement>(null)

  const { data: runLogs, isLoading } = useQuery({
    queryKey: ['crawlRunLogs', runId],
    queryFn: async () => {
      if (!runId) {
        const res = await crawlerApi.getLogs(500)
        return res.data.logs ?? []
      }
      const res = await crawlerApi.getRunLogs(runId, 800)
      return res.data.logs ?? []
    },
    enabled: open,
    refetchInterval: open && isRunning ? 1200 : false,
  })

  const rawLogs = useMemo(() => {
    if (runLogs && runLogs.length > 0) return runLogs
    if (isRunning && storeLogs.length > 0) return storeLogs
    return runLogs ?? []
  }, [runLogs, isRunning, storeLogs])

  const formattedEntries = useMemo(
    () =>
      rawLogs
        .map((log) => {
          const formatted = formatLogEntry(log)
          return {
            ...log,
            level: formatted.level,
            formatted,
          }
        })
        .filter((item) => !item.formatted.skip),
    [rawLogs],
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
    if (open) {
      setLevel('all')
      setAutoScroll(true)
    }
  }, [open, runId])

  useEffect(() => {
    if (!open || !autoScroll) return
    const element = scrollRef.current
    if (element) element.scrollTop = element.scrollHeight
  }, [filteredLogs, autoScroll, open])

  const handleScroll = () => {
    const element = scrollRef.current
    if (!element) return
    const atBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 24
    if (!atBottom) setAutoScroll(false)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[82vh] w-[760px] max-w-[calc(100vw-32px)] flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-line px-5 py-4">
          <div className="flex flex-wrap items-center justify-between gap-2 pr-6">
            <DialogTitle className="flex items-center gap-2 text-[15px] font-semibold text-ink">
              <ScrollText className="h-4 w-4 text-ink-secondary" />
              <span>{taskTitle ? `${taskTitle} · 任务运行日志` : tt('detail.viewLogs')}</span>
            </DialogTitle>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-app-surface-2 px-2.5 py-0.5 text-[11px] text-ink-secondary">
              <span
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  isRunning ? 'bg-good animate-pulse-soft' : 'bg-ink-faint',
                )}
              />
              {isRunning ? t('status.live') : '任务日志记录'}
              {runId && <span className="num ml-1 font-mono text-[10px] text-ink-faint">#{runId}</span>}
            </span>
          </div>
          <DialogDescription className="sr-only">
            查看本条采集任务的运行日志明细
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-app-surface-2 px-5 py-2">
          <div className="flex items-center gap-2.5">
            <Select value={level} onValueChange={(value) => setLevel(value as LevelFilter)}>
              <SelectTrigger className="h-7 w-[112px] text-[11.5px]" aria-label={t('header.filter')}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {LEVELS.map((value) => (
                  <SelectItem key={value} value={value}>
                    {t(`filter.${value}`)}
                    {counts[value] > 0 && (
                      <span className="num ml-1.5 text-[10.5px] text-ink-faint">{counts[value]}</span>
                    )}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <span className="text-[11.5px] text-ink-muted">
              {t('header.entries', { count: filteredLogs.length })}
            </span>
          </div>

          <label className="flex cursor-pointer items-center gap-2 text-[11.5px] text-ink-secondary">
            <Switch
              checked={autoScroll}
              onCheckedChange={setAutoScroll}
              aria-label={t('header.autoScroll')}
            />
            {t('header.autoScroll')}
          </label>
        </div>

        <div
          ref={scrollRef}
          onScroll={handleScroll}
          className="min-h-[320px] max-h-[54vh] flex-1 overflow-y-auto bg-app-surface"
        >
          {isLoading && filteredLogs.length === 0 ? (
            <div className="flex h-[320px] items-center justify-center gap-2 text-[12px] text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载任务日志…
            </div>
          ) : filteredLogs.length === 0 ? (
            <div className="flex h-[320px] flex-col items-center justify-center px-6 py-10 text-center">
              <div className="flex h-9 w-9 items-center justify-center rounded-full border border-line bg-app-surface-2 text-ink-muted">
                {level !== 'all' && rawLogs.length > 0 ? (
                  <SearchX className="h-4 w-4" />
                ) : (
                  <ScrollText className="h-4 w-4" />
                )}
              </div>
              <h3 className="mt-3 text-[13px] font-medium text-ink">
                {level !== 'all' && rawLogs.length > 0 ? t('empty.filtered') : '暂无该任务的日志记录'}
              </h3>
              <p className="mt-1 max-w-sm text-[11.5px] leading-5 text-ink-muted">
                {isRunning
                  ? '采集任务正在启动中，日志产生后将实时显示在这里。'
                  : '该条采集任务没有保留更多日志输出。'}
              </p>
              {level !== 'all' && rawLogs.length > 0 && (
                <Button variant="outline" size="sm" className="mt-3" onClick={() => setLevel('all')}>
                  {t('empty.clearFilter')}
                </Button>
              )}
            </div>
          ) : (
            <div className="py-1.5">
              {filteredLogs.map((log) => (
                <div
                  key={log.id}
                  className="flex items-start gap-3 px-5 py-1.5 transition-colors hover:bg-app-surface-2"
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

        {/* 窄面板下 DialogFooter 默认会竖排，这里固定一行：左「打开日志页」右「关闭」 */}
        <DialogFooter className="flex-row items-center justify-between border-t border-line bg-app-surface px-5 py-3">
          {onOpenFullPage ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                onOpenChange(false)
                onOpenFullPage()
              }}
            >
              {t('footer.openFullPage')}
            </Button>
          ) : (
            <span />
          )}
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
