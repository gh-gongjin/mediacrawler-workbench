import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Bell } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  useNotificationStore,
  visibleUnreadCount,
} from '@/store/notificationStore'
import type { AppNotification } from '@/types/notification'
import { NotificationPanel } from './NotificationPanel'

export function NotificationBell({
  onAction,
}: {
  onAction: (notification: AppNotification) => void
}) {
  const { t } = useTranslation('notifications')
  const panelOpen = useNotificationStore((state) => state.panelOpen)
  const settingsOpen = useNotificationStore((state) => state.settingsOpen)
  const prefs = useNotificationStore((state) => state.prefs)
  const unreadByCategory = useNotificationStore((state) => state.unreadByCategory)
  const setPanelOpen = useNotificationStore((state) => state.setPanelOpen)
  const unread = visibleUnreadCount(unreadByCategory, prefs)
  const wrapRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!panelOpen) return
    const onPointerDown = (event: PointerEvent) => {
      if (!wrapRef.current?.contains(event.target as Node)) {
        setPanelOpen(false)
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (settingsOpen) useNotificationStore.getState().setSettingsOpen(false)
        else setPanelOpen(false)
      }
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [panelOpen, settingsOpen, setPanelOpen])

  return (
    <div className="relative flex" ref={wrapRef}>
      <button
        type="button"
        onClick={() => setPanelOpen(!panelOpen)}
        aria-label={t('panel.bell')}
        aria-haspopup="dialog"
        aria-expanded={panelOpen}
        title={t('panel.bell')}
        className={cn(
          'relative inline-flex h-8 w-8 items-center justify-center rounded-lg border border-transparent text-ink-secondary transition-colors hover:bg-ink/[0.06] hover:text-ink',
          panelOpen && 'border-info/20 bg-info-soft text-info',
        )}
      >
        <Bell className="h-4 w-4" />
        {unread > 0 && (
          <span className="absolute right-0 top-px min-w-[16px] rounded-full bg-bad px-1 text-center font-mono text-[10px] font-bold leading-4 text-white ring-2 ring-app-surface">
            {unread > 99 ? '99+' : unread}
          </span>
        )}
      </button>
      {panelOpen && <NotificationPanel onAction={onAction} />}
    </div>
  )
}
