export type NotificationCategory = 'crawl' | 'download' | 'account' | 'publish' | 'system'

export type NotificationLevel = 'info' | 'good' | 'warn' | 'bad'

export interface NotificationAction {
  kind: 'crawl_run' | 'download_job' | 'video_task' | 'watermark_task' | 'platform_login' | 'subscription' | string
  ref: string
}

export interface AppNotification {
  id: string
  type: string
  category: NotificationCategory
  level: NotificationLevel
  created_at: string
  title_key: string
  title_params: Record<string, string | number>
  body_key: string
  body_params: Record<string, string | number>
  detail: string
  dedupe_key: string
  action: NotificationAction | null
  origin: string
  toast: boolean
  read: boolean
}

export interface NotificationListResponse {
  items: AppNotification[]
  unread_count: number
  unread_counts: Record<string, number>
  last_id: string | null
  has_more: boolean
}

export interface NotificationReadResult {
  unread_count: number
  unread_counts: Record<string, number>
}
