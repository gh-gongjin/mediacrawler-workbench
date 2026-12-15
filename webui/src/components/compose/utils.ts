import type { SyntheticEvent } from 'react'
import { API_BASE } from '@/lib/api'
import type { ComposeClip } from '@/types/videoCompose'

export interface TrimDraft {
  start: string
  end: string
}

/** 秒数转 mm:ss / h:mm:ss；合成台的时长、裁切输入共用一套格式 */
export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds || 0))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  const mm = hours > 0 ? String(minutes).padStart(2, '0') : String(minutes)
  return `${hours > 0 ? `${hours}:` : ''}${mm}:${String(secs).padStart(2, '0')}`
}

/** mm:ss / h:mm:ss / 纯秒数都接受，返回秒或 null */
export function parseTimecode(text: string): number | null {
  const value = String(text ?? '').trim()
  if (!value) return null
  const parts = value.split(':').map((part) => part.trim())
  if (parts.some((part) => part !== '' && !/^\d+(\.\d+)?$/.test(part))) return null
  if (parts.length === 1) {
    const seconds = Number(parts[0])
    return Number.isFinite(seconds) ? Math.max(0, seconds) : null
  }
  if (parts.length === 2) {
    const [minutes, seconds] = parts.map(Number)
    if (!Number.isFinite(minutes) || !Number.isFinite(seconds)) return null
    return Math.max(0, minutes * 60 + seconds)
  }
  if (parts.length === 3) {
    const [hours, minutes, seconds] = parts.map(Number)
    if (![hours, minutes, seconds].every(Number.isFinite)) return null
    return Math.max(0, hours * 3600 + minutes * 60 + seconds)
  }
  return null
}

/** 后端给的封面可能是远端地址或 /api 相对路径，统一补成可请求的地址 */
export function resolveMediaUrl(url: string, fallback = ''): string {
  const value = String(url || '').trim() || fallback
  if (!value) return ''
  if (/^(https?:|blob:|data:)/i.test(value)) return value
  if (value.startsWith('/api/')) return `${API_BASE}${value.slice(4)}`
  return value
}

export function formatResolution(width: number, height: number): string {
  return width > 0 && height > 0 ? `${width}×${height}` : '—'
}

export function formatClipSpec(item: { width: number; height: number; fps: number }): string {
  const size = formatResolution(item.width, item.height)
  return item.fps > 0 ? `${size} · ${Math.round(item.fps * 100) / 100} fps` : size
}

/** 输出文件名默认带时间戳；后端也会兜底，这里只是让界面有可编辑的值 */
export function defaultFilename(now = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}`
  return `合成视频_${stamp}`
}

export function newClipUid(): string {
  return `clip_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`
}

/**
 * 缩略图加载失败时最多换一次地址。
 *
 * 没有现成封面时首图就是 `clip-thumb`，直接在 onError 里设回同一地址会
 * 「失败 → 再请求 → 再失败」无限循环，把后端日志刷爆；二次失败就收手，
 * 让父容器的底色顶替。
 */
export function retryThumbOnce(event: SyntheticEvent<HTMLImageElement>, fallbackSrc: string): void {
  const image = event.currentTarget
  if (image.dataset.thumbRetry === '1') {
    image.onerror = null
    image.removeAttribute('src')
    return
  }
  image.dataset.thumbRetry = '1'
  image.src = fallbackSrc
}

/** 裁切输入框里的草稿优先；解析成功且落在原片范围内才算有效 */
export function resolveClipRange(clip: ComposeClip, draft?: TrimDraft) {
  const current = draft ?? {
    start: formatDuration(clip.start),
    end: formatDuration(clip.end),
  }
  const start = parseTimecode(current.start)
  const endRaw = parseTimecode(current.end)
  const duration = clip.item.duration
  // 输入框按 mm:ss 取整，真实 4.94 秒会写成 0:05；「用整段」落回原片时长，
  // 不把这一秒内的取整误差当成非法裁切（后端也会再夹一次）
  const end =
    endRaw !== null && duration > 0 && endRaw > duration && endRaw - duration < 1
      ? duration
      : endRaw
  const valid = start !== null && end !== null && end > start && (duration <= 0 || end <= duration + 0.05)
  const speed = Math.max(0.5, Math.min(2, clip.speed ?? 1))
  return { draft: current, valid, start, end, used: valid ? (end - start) / speed : 0 }
}
