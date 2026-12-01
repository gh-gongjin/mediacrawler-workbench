import { describe, expect, it } from 'vitest'
import {
  DEFAULT_COLOR,
  clamp,
  createLine,
  fitScale,
  normalizeLine,
  rendersLine,
  strokeColor,
} from './utils'

describe('图片制作工具函数', () => {
  it('clamp 把越界值收进区间，非法值退回下限', () => {
    expect(clamp(5, 0, 10)).toBe(5)
    expect(clamp(-1, 0, 10)).toBe(0)
    expect(clamp(11, 0, 10)).toBe(10)
    expect(clamp(Number.NaN, 3, 10)).toBe(3)
  })

  it('fitScale 按可用区域缩放，且最多放大到 2 倍', () => {
    expect(fitScale(1000, 1000, 2000, 1000)).toBe(0.5)
    expect(fitScale(1000, 1000, 100, 100)).toBe(2)
    expect(fitScale(0, 500, 100, 100)).toBe(1)
  })

  it('新建文字行落在图中心，字号随图片高度，初始为空占位', () => {
    const line = createLine(1200, 800)
    expect(line.cx).toBe(600)
    expect(line.cy).toBe(400)
    expect(line.size).toBe(28)
    expect(line.text).toBe('')
    expect(line.color).toBe(DEFAULT_COLOR)
    expect(line.vertical).toBe(false)
  })

  it('normalizeLine 取整坐标、夹字号并只保留 600/700 两档字重', () => {
    const line = normalizeLine({
      ...createLine(200, 200),
      text: '寿宴',
      cx: 12.6,
      cy: -4.2,
      size: 999,
      weight: 500,
    })
    expect(line.cx).toBe(13)
    expect(line.cy).toBe(-4)
    expect(line.size).toBe(600)
    expect(line.weight).toBe(600)
    expect(line.text).toBe('寿宴')
  })

  it('normalizeLine 给旧行补上 box 与 erase：没标过替换的按保留处理', () => {
    const legacy = normalizeLine({
      ...createLine(200, 200),
      box: undefined as never,
      erase: undefined as never,
    })
    expect(legacy.box).toEqual([])
    expect(legacy.erase).toBe(true) // 只认显式 false 为保留
    const kept = normalizeLine({ ...createLine(200, 200), erase: false })
    expect(kept.erase).toBe(false)
  })

  it('rendersLine 只画替换行和手动新增的行', () => {
    const hasBox = [[0, 0], [10, 0], [10, 10], [0, 10]]
    expect(rendersLine({ ...createLine(200, 200), box: hasBox, erase: true })).toBe(true)
    expect(rendersLine({ ...createLine(200, 200), box: hasBox, erase: false })).toBe(false)
    expect(rendersLine({ ...createLine(200, 200), box: [], erase: false })).toBe(true)
  })

  it('strokeColor 把主色压暗成描边色，非法颜色退回默认', () => {
    expect(strokeColor('#ffffff')).toBe('#737373')
    expect(strokeColor('#c0392b')).toBe('#561a13')
    expect(strokeColor('red')).toBe(strokeColor(DEFAULT_COLOR))
  })
})
