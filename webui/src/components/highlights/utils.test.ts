import { describe, expect, it } from 'vitest'
import type { HighlightSegment } from '@/types/highlights'
import {
  estimateSeconds,
  highlightFloor,
  overviewSegments,
  stageSeconds,
} from './utils'

/** 只喂分数，其余字段对判定无影响 */
function seg(shorts: number, comp = shorts): HighlightSegment {
  return { i: 0, start: 0, end: 30, dur: 30, shorts, comp } as unknown as HighlightSegment
}

function pool(shortsList: number[]): HighlightSegment[] {
  return shortsList.map((value, index) => {
    const row = seg(value)
    return { ...row, i: index + 1, start: index * 30 }
  })
}

describe('高光剪辑 分析耗时估算', () => {
  it('五阶段顺序对应转写/切段/打分/修边/缩略图，且都是正整数秒', () => {
    const rows = stageSeconds(493)
    expect(rows).toHaveLength(5)
    for (const value of rows) {
      expect(Number.isInteger(value)).toBe(true)
      expect(value).toBeGreaterThanOrEqual(1)
    }
    // 转写是最大头，12.8× 实时
    expect(rows[0]).toBe(39)
    expect(rows[0]).toBeGreaterThan(rows[2])
  })

  it('段数从 8 起，短素材不会算出一堆 0 秒', () => {
    const rows = stageSeconds(6)
    expect(rows[0]).toBe(1)
    expect(rows[2]).toBe(4)
    expect(rows.every((value) => value >= 1)).toBe(true)
  })

  it('打分随素材时长增长，修边固定 1 秒', () => {
    expect(stageSeconds(600)[2]).toBeGreaterThan(stageSeconds(120)[2])
    expect(stageSeconds(600)[3]).toBe(1)
    expect(stageSeconds(60)[3]).toBe(1)
  })

  it('时长缺失时按 0 兜底，不返回 NaN', () => {
    for (const input of [0, -5, Number.NaN]) {
      const rows = stageSeconds(input)
      expect(rows.every((value) => Number.isFinite(value) && value >= 1)).toBe(true)
    }
  })

  it('总耗时与逐阶段估算同源', () => {
    const total = stageSeconds(493).reduce((sum, value) => sum + value, 0)
    expect(estimateSeconds(493)).toBe(total)
    // 极短素材也要有个几秒的说法，不能是 0
    expect(estimateSeconds(0)).toBeGreaterThan(0)
  })
})

describe('高光剪辑 默认分数下限', () => {
  it('长素材优先按 ≥5.0 收窄，只留够格的几条', () => {
    // 实测 590 秒素材的切片分：20 段里 ≥5.0 的正好 6 条
    const scores = [6.2, 5.7, 5.55, 5.3, 5.3, 5.1, 4.8, 4.3, 4.2, 4.15, 4.15, 4.15, 4.15, 4.05,
      3.8, 3.8, 3.8, 3.65, 3.5, 2.8]
    expect(highlightFloor(pool(scores), 'clips')).toBe(5)
    expect(scores.filter((score) => score >= 5)).toHaveLength(6)
  })

  it('高分不够 3 条时降到 4.5，保证列表不是一两条', () => {
    expect(highlightFloor(pool([6.15, 5.95, 4.85, 4.15, 3.55]), 'clips')).toBe(4.5)
  })

  it('整条素材都平淡时返回 0，不收窄成空列表', () => {
    expect(highlightFloor(pool([3.2, 3.0, 2.6, 2.4]), 'clips')).toBe(0)
  })

  it('短素材不足 3 段时按实际段数要，不会硬塞 3 条', () => {
    expect(highlightFloor(pool([5.9, 4.7]), 'clips')).toBe(4.5)
    expect(highlightFloor(pool([5.9]), 'clips')).toBe(5)
  })

  it('口径跟着产出方式：合集看 comp 分', () => {
    const rows = [seg(3.0, 6.2), seg(3.1, 5.9), seg(3.2, 5.8)]
    expect(highlightFloor(rows, 'clips')).toBe(0)
    expect(highlightFloor(rows, 'comp')).toBe(5)
  })

  it('空池返回 0，不炸', () => {
    expect(highlightFloor([], 'clips')).toBe(0)
  })
})

describe('高光剪辑 概览色块', () => {
  it('有 timeline 时按全片画，入选的挂上候选段', () => {
    // 全片 5 段，只有第 2、4 段入选；入选段重编号成 1、2
    const timeline = [
      { i: 1, start: 0, end: 30, dur: 30, shorts: 3.2, comp: 3.0, keep: false },
      { i: 2, start: 30, end: 60, dur: 30, shorts: 6.1, comp: 5.8, keep: true },
      { i: 3, start: 60, end: 90, dur: 30, shorts: 3.4, comp: 3.1, keep: false },
      { i: 4, start: 90, end: 120, dur: 30, shorts: 5.7, comp: 6.0, keep: true },
      { i: 5, start: 120, end: 150, dur: 30, shorts: 3.0, comp: 2.8, keep: false },
    ]
    const segments: HighlightSegment[] = [
      { ...seg(6.1, 5.8), i: 1, start: 30, end: 60, materialId: 'm1' },
      { ...seg(5.7, 6.0), i: 2, start: 90, end: 120, materialId: 'm1' },
    ]

    const rows = overviewSegments(timeline, segments)
    expect(rows).toHaveLength(5)
    expect(rows.filter((row) => row.keep)).toHaveLength(2)
    // 只有入选色块能点，且挂的必须是候选段本身
    expect(rows[1].segment?.i).toBe(1)
    expect(rows[3].segment?.i).toBe(2)
    expect(rows[0].segment).toBeUndefined()
    // key 与勾选集对齐，被筛掉的用独立 key 不会误勾
    expect(rows[1].key).toBe('m1:1')
    expect(rows[0].key).not.toBe('m1:1')
  })

  it('段号筛过之后重编号了，仍按时间边界认段而不是按 i', () => {
    // timeline 第 7 段（全片序号）对应重编号后的第 1 段
    const timeline = [
      { i: 7, start: 240, end: 270, dur: 30, shorts: 6.4, comp: 6.1, keep: true },
    ]
    const segments: HighlightSegment[] = [
      { ...seg(6.4, 6.1), i: 1, start: 240, end: 270, materialId: 'm2' },
    ]
    const rows = overviewSegments(timeline, segments)
    expect(rows[0].keep).toBe(true)
    expect(rows[0].segment?.i).toBe(1)
  })

  it('老记录没有 timeline，退化成每段都是候选', () => {
    const segments = pool([5.9, 4.2, 3.1])
    const rows = overviewSegments(undefined, segments)
    expect(rows).toHaveLength(3)
    expect(rows.every((row) => row.keep)).toBe(true)
    expect(rows[2].segment).toBe(segments[2])
  })

  it('老记录传了下限时，低于下限的块不算高光', () => {
    // 与候选列表同一个下限，否则上面写「选出 3 段」、下面摆 5 张卡
    const segments = pool([6.2, 5.6, 5.1, 4.3, 3.4])
    const rows = overviewSegments(undefined, segments, 'clips', 5)
    expect(rows.filter((row) => row.keep)).toHaveLength(3)
    expect(rows[3].keep).toBe(false)
    expect(rows[4].keep).toBe(false)
  })

  it('有 timeline 时不受下限影响：入选与否以分析层为准', () => {
    const timeline = [
      { i: 1, start: 0, end: 30, dur: 30, shorts: 6.0, comp: 6.0, keep: true },
      { i: 2, start: 30, end: 60, dur: 30, shorts: 6.0, comp: 6.0, keep: false },
    ]
    const segments: HighlightSegment[] = [
      { ...seg(6.0, 6.0), i: 1, start: 0, end: 30, materialId: 'm1' },
    ]
    const rows = overviewSegments(timeline, segments, 'clips', 5)
    expect(rows.map((row) => row.keep)).toEqual([true, false])
  })
})
