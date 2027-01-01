import type { TFunction } from 'i18next'
import {
  CheckCircle2,
  CircleX,
  Download,
  Eraser,
  Info,
  KeyRound,
  Loader2,
  Radar,
  ShieldAlert,
} from 'lucide-react'
import { formatBytes } from '@/lib/format'
import type { AppNotification, NotificationLevel } from '@/types/notification'

export const levelTone: Record<
  NotificationLevel,
  { icon: string; iconText: string; bar: string }
> = {
  info: { icon: 'bg-info-soft', iconText: 'text-info', bar: 'bg-info' },
  good: { icon: 'bg-good-soft', iconText: 'text-good', bar: 'bg-good' },
  warn: { icon: 'bg-warn-soft', iconText: 'text-warn', bar: 'bg-warn' },
  bad: { icon: 'bg-bad-soft', iconText: 'text-bad', bar: 'bg-bad' },
}

export function iconFor(item: AppNotification) {
  if (item.type === 'briefing_ready' || item.type === 'briefing_video_ready') {
    return item.level === 'bad' ? CircleX : CheckCircle2
  }
  if (item.type === 'crawl.started') return Loader2
  if (item.type.startsWith('crawl.')) {
    return item.level === 'good' ? CheckCircle2 : item.level === 'bad' ? CircleX : Radar
  }
  if (item.type.includes('login')) return KeyRound
  if (item.type.includes('watermark')) return item.level === 'bad' ? CircleX : Eraser
  if (item.category === 'download') return item.level === 'bad' ? CircleX : Download
  if (item.category === 'account') return ShieldAlert
  return Info
}

function localizeParams(
  params: Record<string, string | number>,
  t: TFunction,
): Record<string, string | number> {
  const next = { ...params }
  const platform = typeof next.platform === 'string' ? next.platform.trim() : ''
  next.platform = platform
    ? t(`platform.${platform}`, { ns: 'common', defaultValue: platform })
    : t('platform.unknown', { ns: 'common' })
  if (typeof next.mode === 'string') {
    next.mode = t(`mode.${next.mode}`, { defaultValue: next.mode })
  }
  if ('target' in next) {
    const target = typeof next.target === 'string' ? next.target.trim() : ''
    next.target = target || t('target.crawlFallback')
  }
  const extra = Number(next.target_more)
  next.target_more_text =
    Number.isFinite(extra) && extra > 0 ? t('target.more', { count: extra }) : ''
  if ('title' in next && !String(next.title ?? '').trim()) {
    next.title = t('target.downloadFallback')
  }
  return next
}

export function titleParams(item: AppNotification, t: TFunction) {
  return localizeParams(item.title_params, t)
}

export function bodyParams(item: AppNotification, t: TFunction) {
  const next = localizeParams(item.body_params, t)
  if (typeof next.elapsed === 'number') {
    next.elapsed_text = formatElapsed(next.elapsed, t)
  }
  if (typeof next.size === 'number') {
    next.size_text = formatBytes(next.size)
  }
  if (typeof next.reason === 'string') {
    next.reason_text = t(`reason.${next.reason}`, { defaultValue: t('reason.error') })
  }
  return next
}

function formatElapsed(seconds: number, t: TFunction): string {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  const rest = total % 60
  if (minutes > 0) return t('duration.minutes', { minutes, seconds: rest })
  return t('duration.seconds', { seconds: rest })
}

export function actionLabelKey(item: AppNotification): string {
  switch (item.type) {
    case 'download.completed':
    case 'watermark.completed':
      return 'actions.openFile'
    case 'download.failed':
      return 'actions.retryDownload'
    case 'download.rejected':
      return 'actions.viewQueue'
    case 'platform.login_expired':
      return 'actions.goLogin'
    default:
      return 'actions.viewTask'
  }
}

export function formatNotificationTime(
  iso: string,
  t: TFunction,
  locale: string,
): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  const diff = now.getTime() - date.getTime()
  if (diff < 60_000) return t('time.justNow')
  if (diff < 3_600_000) {
    return t('time.minutesAgo', { count: Math.floor(diff / 60_000) })
  }
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  if (sameDay && diff < 12 * 3_600_000) {
    return t('time.hoursAgo', { count: Math.floor(diff / 3_600_000) })
  }
  const time = date.toLocaleTimeString(locale, {
    hour: '2-digit',
    minute: '2-digit',
  })
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  if (
    date.getFullYear() === yesterday.getFullYear() &&
    date.getMonth() === yesterday.getMonth() &&
    date.getDate() === yesterday.getDate()
  ) {
    return t('time.yesterday', { time })
  }
  return `${date.toLocaleDateString(locale, { month: '2-digit', day: '2-digit' })} ${time}`
}

export function dayKey(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`
}

export function dayLabel(iso: string, t: TFunction, locale: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  if (dayKey(iso) === dayKey(now.toISOString())) return t('group.today')
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  if (dayKey(iso) === dayKey(yesterday.toISOString())) return t('group.yesterday')
  return date.toLocaleDateString(locale, { month: 'long', day: 'numeric' })
}

let audioContext: AudioContext | null = null

/** 提示音：短促单音，浏览器不允许自动播放时静默跳过。 */
export function playNotificationSound(): void {
  try {
    const Ctor =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
    if (!Ctor) return
    audioContext = audioContext ?? new Ctor()
    if (audioContext.state === 'suspended') void audioContext.resume()
    const now = audioContext.currentTime
    const oscillator = audioContext.createOscillator()
    const gain = audioContext.createGain()
    oscillator.type = 'sine'
    oscillator.frequency.value = 880
    gain.gain.setValueAtTime(0.0001, now)
    gain.gain.exponentialRampToValueAtTime(0.06, now + 0.01)
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.16)
    oscillator.connect(gain)
    gain.connect(audioContext.destination)
    oscillator.start(now)
    oscillator.stop(now + 0.18)
  } catch {
    // 音频被策略拦截时不影响通知本身
  }
}
