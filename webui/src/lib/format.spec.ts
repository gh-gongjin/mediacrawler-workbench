import { describe, expect, it } from 'vitest'

import { formatCompactNumber, formatDuration } from './format'

describe('formatCompactNumber', () => {
  it('keeps exact counts below ten thousand', () => {
    expect(formatCompactNumber(0, 'zh-CN')).toBe('0')
    expect(formatCompactNumber(9999, 'zh-CN')).toBe('9,999')
  })

  it('uses 万/亿 with one truncated decimal in Chinese', () => {
    expect(formatCompactNumber(15_425, 'zh-CN')).toBe('1.5万')
    expect(formatCompactNumber(10_000, 'zh-CN')).toBe('1.0万')
    expect(formatCompactNumber(593_860, 'zh-CN')).toBe('59.3万')
    expect(formatCompactNumber(120_000_000, 'zh-CN')).toBe('1.2亿')
  })

  it('uses K/M/B in English', () => {
    expect(formatCompactNumber(15_425, 'en-US')).toBe('15.4K')
    expect(formatCompactNumber(1_250_000, 'en-US')).toBe('1.2M')
    expect(formatCompactNumber(2_000_000_000, 'en-US')).toBe('2.0B')
  })

  it('uses 만/억 in Korean', () => {
    expect(formatCompactNumber(15_425, 'ko-KR')).toBe('1.5만')
    expect(formatCompactNumber(120_000_000, 'ko-KR')).toBe('1.2억')
  })

  it('uses 萬/億 in Traditional Chinese and 万/億 in Japanese', () => {
    expect(formatCompactNumber(15_425, 'zh-TW')).toBe('1.5萬')
    expect(formatCompactNumber(120_000_000, 'zh-TW')).toBe('1.2億')
    expect(formatCompactNumber(15_425, 'ja-JP')).toBe('1.5万')
    expect(formatCompactNumber(120_000_000, 'ja-JP')).toBe('1.2億')
  })
})

describe('formatDuration', () => {
  // 后端 created_at 是不带时区的本机时间，按本地时钟解析
  const started = '2026-11-11T10:00:00'
  const startMs = new Date(started).getTime()

  it('ticks up from the task creation time', () => {
    expect(formatDuration(started, startMs)).toBe('00:00')
    expect(formatDuration(started, startMs + 42_000)).toBe('00:42')
    expect(formatDuration(started, startMs + 3_725_000)).toBe('1:02:05')
  })

  it('clamps clock skew to zero instead of showing a negative time', () => {
    expect(formatDuration(started, startMs - 5_000)).toBe('00:00')
  })

  it('returns a dash when the timestamp cannot be parsed', () => {
    expect(formatDuration('', startMs)).toBe('—')
  })
})
