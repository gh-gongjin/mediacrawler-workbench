import { useTranslation } from 'react-i18next'
import { isActiveJob, useLinkDownloads } from '@/hooks/useDownloads'
import { selectAnyCrawlRunning, useCrawlerStore } from '@/store/crawlerStore'
import type { AppNotification } from '@/types/notification'
import { cn } from '@/lib/utils'
import { NotificationBell } from '@/components/notifications/NotificationBell'
import { LanguageSwitch } from './LanguageSwitch'
import { ThemeToggle } from './ThemeToggle'

const crawlTone: Record<string, { dot: string; text: string; key: string }> = {
  idle: { dot: 'bg-ink-faint', text: 'text-ink-muted', key: 'brand.crawlIdle' },
  running: { dot: 'bg-info', text: 'text-info', key: 'brand.crawlRunning' },
  stopping: { dot: 'bg-warn', text: 'text-warn', key: 'brand.crawlStopping' },
  error: { dot: 'bg-bad', text: 'text-bad', key: 'brand.crawlError' },
}

function StatusPill({ dot, text, label }: { dot: string; text: string; label: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-[12px] font-semibold', text)}>
      <span className={cn('h-[7px] w-[7px] rounded-full', dot)} />
      {label}
    </span>
  )
}

export function BrandBar({
  onNotificationAction,
}: {
  onNotificationAction: (notification: AppNotification) => void
}) {
  const { t } = useTranslation()
  // 全局胶囊：任一平台在跑都显示「采集中」
  const anyRunning = useCrawlerStore(selectAnyCrawlRunning)
  const status = anyRunning ? 'running' : 'idle'
  const { data } = useLinkDownloads()
  const activeDownloads = (data?.jobs ?? []).filter(isActiveJob).length
  const crawl = crawlTone[status] ?? crawlTone.idle

  return (
    <header className="flex h-[58px] flex-shrink-0 items-center gap-3 border-b border-line bg-app-surface pl-5 pr-5">
      <span className="flex h-[34px] w-[34px] flex-shrink-0 items-center justify-center rounded-[9px] bg-ink">
        <svg viewBox="0 0 24 24" className="h-[18px] w-[18px]" fill="none" aria-hidden="true">
          <path
            d="M12 4.5v10.5M6 6.2c0 4.3 6 4.8 6 8.8M18 6.2c0 4.3-6 4.8-6 8.8"
            stroke="rgb(var(--app-surface))"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <rect
            x="5"
            y="17.8"
            width="14"
            height="2.2"
            rx="1.1"
            fill="rgb(var(--app-surface))"
          />
        </svg>
      </span>
      <div className="min-w-0 leading-none">
        <div className="text-[21px] font-bold leading-[1.15] tracking-[-0.02em] text-ink">
          {t('app.name')}
        </div>
        <div className="mt-[3px] text-[11.5px] tracking-[0.04em] text-ink-muted">
          {t('app.subtitle')}
        </div>
      </div>

      <div className="ml-auto flex items-center gap-3.5 text-[12px] text-ink-muted">
        <StatusPill dot={crawl.dot} text={crawl.text} label={t(crawl.key)} />
        <span className="h-4 w-px bg-line" />
        {activeDownloads > 0 ? (
          <StatusPill
            dot="bg-info"
            text="text-info"
            label={t('brand.downloadActive', { count: activeDownloads })}
          />
        ) : (
          <StatusPill dot="bg-ink-faint" text="text-ink-muted" label={t('brand.downloadIdle')} />
        )}

        <span className="h-4 w-px bg-line" />
        <NotificationBell onAction={onNotificationAction} />
        <span className="h-4 w-px bg-line" />
        <ThemeToggle className="h-8 w-[104px] px-2 text-[11.5px]" />
        <LanguageSwitch className="h-8 w-[82px] px-2 text-[11.5px]" />
      </div>
    </header>
  )
}
