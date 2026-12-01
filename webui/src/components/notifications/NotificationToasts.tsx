import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { X } from 'lucide-react'
import { notificationApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import { useNotificationStore } from '@/store/notificationStore'
import type { AppNotification } from '@/types/notification'
import {
  actionLabelKey,
  bodyParams,
  iconFor,
  levelTone,
  titleParams,
} from './notificationUi'

const TOAST_DURATION = 6000

export function NotificationToasts({
  onAction,
}: {
  onAction: (notification: AppNotification) => void
}) {
  const toasts = useNotificationStore((state) => state.toasts)
  if (toasts.length === 0) return null
  return (
    <div className="pointer-events-none fixed bottom-10 right-4 z-[60] flex w-[340px] flex-col gap-2">
      {toasts.map((notification) => (
        <ToastCard
          key={notification.id}
          notification={notification}
          onAction={onAction}
        />
      ))}
    </div>
  )
}

function ToastCard({
  notification,
  onAction,
}: {
  notification: AppNotification
  onAction: (notification: AppNotification) => void
}) {
  const { t } = useTranslation('notifications')
  const dismissToast = useNotificationStore((state) => state.dismissToast)

  useEffect(() => {
    const timer = setTimeout(() => dismissToast(notification.id), TOAST_DURATION)
    return () => clearTimeout(timer)
  }, [notification.id, dismissToast])

  const Icon = iconFor(notification)
  const tone = levelTone[notification.level] ?? levelTone.info
  const title = t(notification.title_key, titleParams(notification, t))
  const body = notification.body_key
    ? t(notification.body_key, bodyParams(notification, t))
    : ''

  const markRead = () => {
    if (notification.read) return
    const store = useNotificationStore.getState()
    store.markReadLocal([notification.id])
    notificationApi
      .markRead([notification.id])
      .then((response) => useNotificationStore.getState().applyReadResult(response.data))
      .catch(() => undefined)
  }

  const handleAction = () => {
    markRead()
    dismissToast(notification.id)
    onAction(notification)
  }

  return (
    <div className="pointer-events-auto relative overflow-hidden rounded-[10px] border border-line bg-app-surface shadow-pop notification-toast-in">
      <div className="flex gap-2.5 py-2.5 pl-3 pr-8">
        <span
          className={cn(
            'mt-0.5 flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full',
            tone.icon,
            tone.iconText,
          )}
        >
          <Icon className="h-3.5 w-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="line-clamp-2 text-[12px] font-semibold leading-[1.35] text-ink">
            {title}
          </div>
          {body && (
            <div className="mt-0.5 line-clamp-2 text-[11px] leading-[1.45] text-ink-muted">
              {body}
            </div>
          )}
          {notification.action && (
            <button
              type="button"
              onClick={handleAction}
              className="mt-1.5 inline-flex h-6 items-center rounded-md border border-line px-2 text-[10.5px] font-medium text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
            >
              {t(actionLabelKey(notification))}
            </button>
          )}
        </div>
      </div>
      <button
        type="button"
        onClick={() => dismissToast(notification.id)}
        aria-label={t('toast.close')}
        className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded text-ink-faint transition-colors hover:bg-ink/[0.06] hover:text-ink"
      >
        <X className="h-3 w-3" />
      </button>
      <span
        className={cn('absolute bottom-0 left-0 right-0 h-[2px] origin-left', tone.bar)}
        style={{ animation: `notification-toast-bar ${TOAST_DURATION}ms linear forwards` }}
      />
    </div>
  )
}
