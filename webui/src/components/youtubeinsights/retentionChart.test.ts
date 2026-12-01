import { describe, expect, it } from 'vitest'

import {
  formatRetentionClock,
  nearestRetentionPoint,
  retentionYPercent,
  usableRetentionPoints,
} from '@/components/youtubeinsights/retentionChart'

describe('usableRetentionPoints', () => {
  it('过滤掉超出 0–1 与非法比例并保持进度升序', () => {
    const points = [
      { ratio: 0.5, audience: 60, relative: 1 },
      { ratio: 1.2, audience: 10, relative: 1 },
      { ratio: 0.1, audience: 90, relative: 1 },
      { ratio: Number.NaN, audience: 50, relative: 1 },
      { ratio: -0.1, audience: 80, relative: 1 },
    ]
    expect(usableRetentionPoints(points).map((point) => point.ratio)).toEqual([0.1, 0.5])
  })
})

describe('nearestRetentionPoint', () => {
  const points = [
    { ratio: 0.1, audience: 90, relative: 1 },
    { ratio: 0.4, audience: 55, relative: 1 },
    { ratio: 0.9, audience: 20, relative: 1 },
  ]

  it('返回进度最接近的数据点', () => {
    expect(nearestRetentionPoint(points, 0.45)?.audience).toBe(55)
    expect(nearestRetentionPoint(points, 0.88)?.audience).toBe(20)
  })

  it('超出范围的比例按 0–1 截断后再取点', () => {
    expect(nearestRetentionPoint(points, -2)?.audience).toBe(90)
    expect(nearestRetentionPoint(points, 3)?.audience).toBe(20)
  })

  it('空列表返回 null', () => {
    expect(nearestRetentionPoint([], 0.5)).toBeNull()
  })
})

describe('retentionYPercent', () => {
  it('100% 落在顶部 8，0% 落在底部 92，50% 居中', () => {
    expect(retentionYPercent(100)).toBe(8)
    expect(retentionYPercent(0)).toBe(92)
    expect(retentionYPercent(50)).toBe(50)
  })

  it('超界与非法值被夹到 0–100', () => {
    expect(retentionYPercent(160)).toBe(8)
    expect(retentionYPercent(-20)).toBe(92)
    expect(retentionYPercent(Number.NaN)).toBe(92)
  })
})

describe('formatRetentionClock', () => {
  it('秒数格式化为 m:ss', () => {
    expect(formatRetentionClock(0)).toBe('0:00')
    expect(formatRetentionClock(42)).toBe('0:42')
    expect(formatRetentionClock(162)).toBe('2:42')
    expect(formatRetentionClock(3601)).toBe('60:01')
  })

  it('负数与非法值归零', () => {
    expect(formatRetentionClock(-5)).toBe('0:00')
    expect(formatRetentionClock(Number.NaN)).toBe('0:00')
  })
})
