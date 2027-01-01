import { useTranslation } from 'react-i18next'
import { Menu, Search, Sparkles } from 'lucide-react'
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
  onOpenSearch,
  onOpenAiCommander,
  onToggleMobileMenu,
}: {
  onNotificationAction: (notification: AppNotification) => void
  onOpenSearch?: () => void
  onOpenAiCommander?: () => void
  onToggleMobileMenu?: () => void
}) {
  const { t } = useTranslation()
  // 全局胶囊：任一平台在跑都显示「采集中」
  const anyRunning = useCrawlerStore(selectAnyCrawlRunning)
  const status = anyRunning ? 'running' : 'idle'
  const { data } = useLinkDownloads()
  const activeDownloads = (data?.jobs ?? []).filter(isActiveJob).length
  const crawl = crawlTone[status] ?? crawlTone.idle

  return (
    <header className="flex h-[52px] flex-shrink-0 items-center gap-2 border-b border-line bg-app-surface px-3 md:h-[58px] md:gap-3 md:px-5">
      {onToggleMobileMenu && (
        <button
          type="button"
          onClick={onToggleMobileMenu}
          aria-label="打开导航菜单"
          className="inline-flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-md border border-line bg-app-surface-2 text-ink md:hidden"
        >
          <Menu className="h-4 w-4" />
        </button>
      )}
      <span className="flex h-[30px] w-[30px] flex-shrink-0 items-center justify-center rounded-[8px] bg-ink md:h-[34px] md:w-[34px] md:rounded-[9px]">
        <svg viewBox="0 0 24 24" className="h-[16px] w-[16px] md:h-[18px] md:w-[18px]" fill="none" aria-hidden="true">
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
        <div className="truncate text-[16px] font-bold leading-[1.15] tracking-[-0.02em] text-ink md:text-[21px]">
          {t('app.name')}
        </div>
        <div className="mt-[3px] hidden text-[11.5px] tracking-[0.04em] text-ink-muted sm:block">
          {t('app.subtitle')}
        </div>
      </div>

      <div className="ml-auto flex items-center gap-2 text-[12px] text-ink-muted md:gap-3.5">
        {onOpenSearch && (
          <button
            type="button"
            onClick={onOpenSearch}
            className="hidden items-center gap-1.5 rounded-md border border-line bg-app-surface-2 px-2.5 py-1 text-[11.5px] text-ink-muted transition-colors hover:border-line-strong hover:text-ink md:inline-flex"
          >
            <Search className="h-3 w-3" />
            <span>全局搜索</span>
            <kbd className="rounded bg-app-surface-3 px-1 text-[10px]">Ctrl+K</kbd>
          </button>
        )}
        {onOpenAiCommander && (
          <button
            type="button"
            onClick={onOpenAiCommander}
            className="inline-flex items-center gap-1.5 rounded-md bg-ink px-2.5 py-1 text-[11.5px] font-medium text-app-surface transition-opacity hover:opacity-90"
            title="打开 AI 指挥官（Ctrl+J）"
          >
            <Sparkles className="h-3 w-3" />
            <span>AI 指挥官</span>
            <kbd className="hidden rounded bg-app-surface/20 px-1 text-[10px] sm:inline">Ctrl+J</kbd>
          </button>
        )}
        <div className="hidden items-center gap-3.5 lg:flex">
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
        </div>

        <NotificationBell onAction={onNotificationAction} />
        <span className="hidden h-4 w-px bg-line md:inline-block" />
        <ThemeToggle className="hidden h-8 w-[104px] px-2 text-[11.5px] md:inline-flex" />
        <LanguageSwitch className="hidden h-8 w-[82px] px-2 text-[11.5px] md:inline-flex" />
      </div>
    </header>
  )
}
