export function formatNumber(value: number, locale = 'zh-CN'): string {
  return new Intl.NumberFormat(locale).format(value)
}

/** 卡片上的计数按平台习惯压短：简中 1.5万 / 1.2亿，繁中 1.5萬 / 1.2億，日文 1.5万 / 1.2億，英文 15.4K / 1.2M，韩文 1.5만 / 1.2억。 */
export function formatCompactNumber(value: number, locale = 'zh-CN'): string {
  if (!Number.isFinite(value) || Math.abs(value) < 10_000) return formatNumber(value, locale)
  const lang = locale.toLowerCase()
  const isTradZh = lang === 'zh-tw' || lang === 'zh-hk' || lang === 'zh-mo' || lang.includes('hant')
  const units: Array<[number, string]> = isTradZh
    ? [
        [100_000_000, '億'],
        [10_000, '萬'],
      ]
    : lang.startsWith('ja')
      ? [
          [100_000_000, '億'],
          [10_000, '万'],
        ]
      : lang.startsWith('zh')
        ? [
            [100_000_000, '亿'],
            [10_000, '万'],
          ]
        : lang.startsWith('ko')
          ? [
              [100_000_000, '억'],
              [10_000, '만'],
            ]
          : [
              [1_000_000_000, 'B'],
              [1_000_000, 'M'],
              [1_000, 'K'],
            ]
  const sign = value < 0 ? '-' : ''
  const abs = Math.abs(value)
  for (const [base, suffix] of units) {
    if (abs >= base) {
      // 向下取一位小数，避免把 15,425 显示成 1.6万
      const scaled = Math.floor((abs / base) * 10) / 10
      return `${sign}${scaled.toFixed(1)}${suffix}`
    }
  }
  return formatNumber(value, locale)
}

function toDate(value: number | string): Date | null {
  if (typeof value === 'number') {
    const ms = value > 1_000_000_000_000 ? value : value * 1000
    return new Date(ms)
  }
  const text = value.trim()
  if (!text) return null
  if (/^\d+$/.test(text)) return toDate(Number(text))
  const parsed = new Date(text)
  return Number.isNaN(parsed.getTime()) ? null : parsed
}

export function formatRecordDate(value: number | string | null | undefined, locale = 'zh-CN'): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'string' && !/^\d+$/.test(value)) {
    const date = toDate(value)
    if (!date) return value
  }
  const date = toDate(value)
  if (!date || Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString(locale, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  const value = bytes / 1024 ** index
  return `${index === 0 || value >= 10 ? Math.round(value) : value.toFixed(1)} ${units[index]}`
}

export function formatSpeed(bytesPerSecond: number | null | undefined): string {
  if (!bytesPerSecond || bytesPerSecond <= 0) return '—'
  return `${formatBytes(bytesPerSecond)}/s`
}

export function formatEta(seconds: number | null | undefined): string {
  if (!seconds || seconds <= 0) return '—'
  const total = Math.floor(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
  }
  return `${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

export function formatFileTimestamp(seconds: number, locale = 'zh-CN'): string {
  const date = new Date(seconds * 1000)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString(locale, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatDuration(startedAt: string, now: number): string {
  const started = new Date(startedAt).getTime()
  if (Number.isNaN(started)) return '—'
  const total = Math.max(0, Math.floor((now - started) / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
  }
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}
