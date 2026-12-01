import type { TFunction } from 'i18next'
import type { CrawlerProgressTargets } from '@/types/crawler'

/** 与后端 run_history.FAILURE_REASONS 一致：这些原因结束的任务算失败，不算完成。 */
const FAILURE_REASONS = new Set([
  'error',
  'risk_control',
  'unavailable',
  'login_required',
  'login_expired',
  'human_verification',
  'blocked',
])

/** 平台挡下来的失败：提示用户改账号 / 改网络 / 补登录，不是程序崩了。 */
const WARN_REASONS = new Set([
  'risk_control',
  'unavailable',
  'login_required',
  'login_expired',
  'human_verification',
])

export function isFailureReason(reason: string | null | undefined): boolean {
  return FAILURE_REASONS.has(String(reason || ''))
}

export function isWarnReason(reason: string | null | undefined): boolean {
  return WARN_REASONS.has(String(reason || ''))
}

/** Denominator for content progress: the configured cap, else what the platform reported. */
export function contentsTarget(targets: CrawlerProgressTargets | null | undefined): number {
  if (!targets) return 0
  if (targets.max_contents > 0) return targets.max_contents
  return targets.discovered_contents ?? 0
}

/** True when the denominator is the platform's work count rather than the user's cap. */
export function isDiscoveredTarget(targets: CrawlerProgressTargets | null | undefined): boolean {
  return !!targets && targets.max_contents <= 0 && (targets.discovered_contents ?? 0) > 0
}

export function splitValues(value: string): string[] {
  return value
    .split(/[,\n，]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

export function shortQuery(value: string, max = 24): string {
  return value.length > max ? `${value.slice(0, max)}…` : value
}

/** 链接去掉协议与末尾斜杠，短链在列表里至少能一眼认出是哪个平台的作品。 */
export function linkLabel(value: string): string {
  return value
    .replace(/^https?:\/\/(www\.)?/i, '')
    .replace(/[?#].*$/, '')
    .replace(/\/+$/, '')
}

/**
 * 详情任务的目标是分享链接。采集器拿到作品后会把「链接 -> 标题」写进运行记录，
 * 有标题就显示标题；没有（老任务、解析失败）才退回链接本身。
 */
export function queryLabel(
  value: string,
  titles?: Record<string, string> | null,
  max = 36,
): string {
  const title = String(titles?.[value] ?? '').trim()
  return title ? shortQuery(title, max) : shortQuery(linkLabel(value), max)
}

export function creatorLabel(value: string, platform?: string): string {
  // 订阅源的身份就是地址本身，主机名也是身份的一部分，不能只留路径
  if (platform === 'feed') {
    return shortQuery(value.replace(/^https?:\/\//i, ''), 24)
  }
  if (!/^https?:\/\//i.test(value)) return shortQuery(value, 18)
  return shortQuery(
    value.replace(/^https?:\/\/[^/]+\/(?:user\/profile\/|user\/)?/, '').split('?')[0],
    18,
  )
}

export function isFileFormat(value: string): boolean {
  return ['jsonl', 'json', 'csv', 'excel'].includes(value)
}

export function platformParam(value: string, t: TFunction, locale: string): string {
  const name = t(`platform.${value}`, { defaultValue: value })
  const cjk = /[\u4e00-\u9fff]/.test(name)
  return locale.startsWith('zh') && cjk ? name : ` ${name} `
}
