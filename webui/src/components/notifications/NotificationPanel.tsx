import { useMemo, useRef } from 'react'
import type { MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { BellOff, CheckCheck, Settings2 } from 'lucide-react'
import { Switch } from '@/components/ui/switch'
import { notificationApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import {
  isCategoryVisible,
  useNotificationStore,
  visibleUnreadCount,
  type NotificationPrefs,
  type NotificationTab,
} from '@/store/notificationStore'
import type { AppNotification, NotificationCategory } from '@/types/notification'
import {
  actionLabelKey,
  bodyParams,
  dayKey,
  dayLabel,
  formatNotificationTime,
  iconFor,
  levelTone,
  titleParams,
} from './notificationUi'

const TABS: { id: NotificationTab; labelKey: string }[] = [
  { id: 'all', labelKey: 'tabs.all' },
  { id: 'unread', labelKey: 'tabs.unread' },
  { id: 'error', labelKey: 'tabs.error' },
]

const CATEGORY_ROWS: { id: NotificationCategory; labelKey: string }[] = [
  { id: 'crawl', labelKey: 'categories.crawl' },
  { id: 'download', labelKey: 'categories.download' },
  { id: 'publish', labelKey: 'categories.publish' },
  { id: 'account', labelKey: 'categories.account' },
  { id: 'system', labelKey: 'categories.system' },
]

export function NotificationPanel({
  onAction,
}: {
  onAction: (notification: AppNotification) => void
}) {
  const { t, i18n } = useTranslation('notifications')
  const items = useNotificationStore((state) => state.items)
  const prefs = useNotificationStore((state) => state.prefs)
  const tab = useNotificationStore((state) => state.tab)
  const unreadByCategory = useNotificationStore((state) => state.unreadByCategory)
  const hasMore = useNotificationStore((state) => state.hasMore)
  const loadingMore = useNotificationStore((state) => state.loadingMore)
  const settingsOpen = useNotificationStore((state) => state.settingsOpen)
  const setTab = useNotificationStore((state) => state.setTab)
  const setPanelOpen = useNotificationStore((state) => state.setPanelOpen)
  const setSettingsOpen = useNotificationStore((state) => state.setSettingsOpen)
  const listRef = useRef<HTMLDivElement | null>(null)

  const visible = useMemo(
    () => items.filter((item) => isCategoryVisible(item.category, prefs)),
    [items, prefs],
  )
  const unread = visibleUnreadCount(unreadByCategory, prefs)
  const errorCount = visible.filter(
    (item) => item.level === 'warn' || item.level === 'bad',
  ).length

  const filtered = useMemo(() => {
    if (tab === 'unread') return visible.filter((item) => !item.read)
    if (tab === 'error') {
      return visible.filter((item) => item.level === 'warn' || item.level === 'bad')
    }
    return visible
  }, [visible, tab])

  const grouped = useMemo(() => {
    const result: { key: string; label: string; items: AppNotification[] }[] = []
    for (const item of filtered) {
      const key = dayKey(item.created_at)
      const current = result[result.length - 1]
      if (current && current.key === key) {
        current.items.push(item)
      } else {
        result.push({
          key,
          label: dayLabel(item.created_at, t, i18n.language),
          items: [item],
        })
      }
    }
    return result
  }, [filtered, t, i18n.language])

  const markRead = (item: AppNotification) => {
    if (item.read) return
    const store = useNotificationStore.getState()
    store.markReadLocal([item.id])
    notificationApi
      .markRead([item.id])
      .then((response) => useNotificationStore.getState().applyReadResult(response.data))
      .catch(() => undefined)
  }

  const markAllRead = () => {
    if (unread === 0) return
    const store = useNotificationStore.getState()
    store.markAllReadLocal()
    notificationApi
      .markAllRead()
      .then((response) => useNotificationStore.getState().applyReadResult(response.data))
      .catch(async () => {
        try {
          const response = await notificationApi.list({ limit: 50 })
          useNotificationStore.getState().applySnapshot(response.data)
        } catch {
          // 下一轮 catch-up 会再同步
        }
      })
  }

  const handleAction = (event: MouseEvent, item: AppNotification) => {
    event.stopPropagation()
    markRead(item)
    setPanelOpen(false)
    onAction(item)
  }

  const handleScroll = () => {
    const element = listRef.current
    if (!element || !hasMore || loadingMore) return
    if (element.scrollTop + element.clientHeight < element.scrollHeight - 24) return
    const store = useNotificationStore.getState()
    const oldest = store.items[store.items.length - 1]
    if (!oldest) return
    store.setLoadingMore(true)
    notificationApi
      .list({ limit: 50, before_id: oldest.id })
      .then((response) => useNotificationStore.getState().prependOlder(response.data))
      .catch(() => useNotificationStore.getState().setLoadingMore(false))
  }

  const tabCount = (id: NotificationTab) => {
    if (id === 'unread') return unread
    if (id === 'error') return errorCount
    return visible.length
  }

  return (
    <div
      className="absolute right-0 top-[38px] z-50 flex max-h-[min(560px,calc(100vh-76px))] w-[384px] flex-col overflow-hidden rounded-xl border border-line bg-app-surface shadow-pop"
      role="dialog"
      aria-label={t('panel.title')}
      onClick={(event) => event.stopPropagation()}
    >
      <div className="flex flex-shrink-0 items-center gap-2 border-b border-line px-3.5 py-2.5">
        <span className="text-[13px] font-semibold text-ink">{t('panel.title')}</span>
        {unread > 0 && (
          <span className="rounded-full bg-info-soft px-1.5 py-0.5 text-[10px] font-medium text-info">
            {t('panel.unreadCount', { count: unread })}
          </span>
        )}
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            onClick={markAllRead}
            disabled={unread === 0}
            className="inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-[11px] text-ink-muted transition-colors hover:bg-ink/[0.05] hover:text-ink disabled:cursor-default disabled:opacity-40"
          >
            <CheckCheck className="h-3.5 w-3.5" />
            {t('panel.markAllRead')}
          </button>
          <button
            type="button"
            onClick={() => setSettingsOpen(!settingsOpen)}
            aria-label={t('panel.settings')}
            aria-expanded={settingsOpen}
            className={cn(
              'flex h-6 w-6 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-ink/[0.05] hover:text-ink',
              settingsOpen && 'bg-ink/[0.06] text-ink',
            )}
          >
            <Settings2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="relative flex flex-shrink-0 gap-1 border-b border-line px-2 py-1.5">
        {TABS.map((entry) => (
          <button
            key={entry.id}
            type="button"
            onClick={() => setTab(entry.id)}
            aria-pressed={tab === entry.id}
            className={cn(
              'inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[11.5px] transition-colors',
              tab === entry.id
                ? 'bg-ink/[0.06] font-medium text-ink'
                : 'text-ink-muted hover:bg-ink/[0.03] hover:text-ink',
            )}
          >
            {t(entry.labelKey)}
            {tabCount(entry.id) > 0 && (
              <span
                className={cn(
                  'font-mono text-[10px]',
                  entry.id === 'error' ? 'text-warn' : 'text-ink-faint',
                )}
              >
                {tabCount(entry.id)}
              </span>
            )}
          </button>
        ))}
      </div>

      {settingsOpen && (
        <div className="absolute right-2 top-[84px] z-10 w-[272px] overflow-hidden rounded-lg border border-line bg-app-surface shadow-pop">
          <div className="border-b border-line px-3 py-2 text-[11px] font-medium text-ink-muted">
            {t('settings.title')}
          </div>
          <div className="py-1">
            {CATEGORY_ROWS.map((row) => (
              <SettingsRow
                key={row.id}
                label={t(row.labelKey)}
                checked={prefs[row.id] !== false}
                onChange={(checked) =>
                  useNotificationStore.getState().updatePrefs({ [row.id]: checked } as Partial<NotificationPrefs>)
                }
              />
            ))}
          </div>
          <div className="border-t border-line py-1">
            <SettingsRow
              label={t('settings.toast')}
              checked={prefs.toast}
              onChange={(checked) =>
                useNotificationStore.getState().updatePrefs({ toast: checked })
              }
            />
            <SettingsRow
              label={t('settings.sound')}
              checked={prefs.sound}
              onChange={(checked) =>
                useNotificationStore.getState().updatePrefs({ sound: checked })
              }
            />
            <SettingsRow
              label={t('settings.desktop')}
              hint={t('settings.desktopHint')}
              checked={false}
              disabled
              onChange={() => undefined}
            />
          </div>
        </div>
      )}

      <div ref={listRef} onScroll={handleScroll} className="min-h-0 flex-1 overflow-y-auto">
        {filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 px-6 py-12 text-center">
            <BellOff className="h-6 w-6 text-ink-faint" />
            <div className="text-[12px] text-ink-muted">
              {tab === 'unread'
                ? t('empty.unread')
                : tab === 'error'
                  ? t('empty.error')
                  : t('empty.all')}
            </div>
            <div className="text-[11px] text-ink-faint">{t('empty.hint')}</div>
          </div>
        ) : (
          grouped.map((group) => (
            <div key={group.key}>
              <div className="sticky top-0 z-[1] bg-app-surface px-3.5 pb-1 pt-2 text-[10.5px] font-medium text-ink-faint">
                {group.label}
              </div>
              {group.items.map((item) => (
                <NotificationRow
                  key={item.id}
                  item={item}
                  onRead={() => markRead(item)}
                  onAction={(event) => handleAction(event, item)}
                />
              ))}
            </div>
          ))
        )}
        {loadingMore && (
          <div className="px-3.5 py-2 text-center text-[10.5px] text-ink-faint">
            {t('panel.loadingMore')}
          </div>
        )}
      </div>

      <div className="flex-shrink-0 border-t border-line px-3.5 py-2 text-[10.5px] text-ink-faint">
        {t('panel.retention')}
      </div>
    </div>
  )
}

function SettingsRow({
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  label: string
  hint?: string
  checked: boolean
  disabled?: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <label
      className={cn(
        'flex cursor-pointer items-start justify-between gap-3 px-3 py-1.5',
        disabled && 'cursor-default opacity-55',
      )}
    >
      <span className="min-w-0">
        <span className="block text-[11.5px] text-ink-secondary">{label}</span>
        {hint && <span className="mt-0.5 block text-[10px] text-ink-faint">{hint}</span>}
      </span>
      <Switch
        checked={checked}
        disabled={disabled}
        onCheckedChange={onChange}
        aria-label={label}
        className="mt-0.5"
      />
    </label>
  )
}

function NotificationRow({
  item,
  onRead,
  onAction,
}: {
  item: AppNotification
  onRead: () => void
  onAction: (event: MouseEvent) => void
}) {
  const { t, i18n } = useTranslation('notifications')
  const Icon = iconFor(item)
  const tone = levelTone[item.level] ?? levelTone.info
  const title = t(item.title_key, titleParams(item, t))
  const body = item.body_key ? t(item.body_key, bodyParams(item, t)) : ''
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onRead}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onRead()
        }
      }}
      className={cn(
        'flex w-full cursor-pointer gap-2.5 px-3.5 py-2.5 text-left transition-colors hover:bg-ink/[0.035] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/15',
        !item.read && 'bg-info/[0.045]',
      )}
    >
      <span
        className={cn(
          'mt-0.5 flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full',
          tone.icon,
          tone.iconText,
        )}
      >
        <Icon className="h-4 w-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline gap-2">
          <span className="line-clamp-2 min-w-0 flex-1 text-[12.5px] font-semibold leading-[1.35] text-ink">
            {title}
          </span>
          <span className="flex flex-shrink-0 items-center gap-1.5 text-[10.5px] text-ink-faint">
            {formatNotificationTime(item.created_at, t, i18n.language)}
            {!item.read && <span className="h-1.5 w-1.5 rounded-full bg-info" />}
          </span>
        </span>
        {body && (
          <span className="mt-0.5 line-clamp-2 block text-[11.5px] leading-[1.45] text-ink-muted">
            {body}
          </span>
        )}
        {item.detail && item.level === 'bad' && (
          <span className="mt-0.5 line-clamp-2 block text-[10.5px] leading-[1.4] text-ink-faint">
            {item.detail}
          </span>
        )}
        {item.action && (
          <button
            type="button"
            onClick={onAction}
            className="mt-1 inline-flex h-6 items-center rounded-md border border-line px-2 text-[10.5px] font-medium text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
          >
            {t(actionLabelKey(item))}
          </button>
        )}
      </span>
    </div>
  )
}

