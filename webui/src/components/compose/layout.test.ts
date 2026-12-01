import { describe, expect, it } from 'vitest'
import {
  LAYOUT_SPECS,
  autoLayoutForCount,
  buildScreens,
  describeLayout,
  groupItems,
  matchPreset,
  presetScreens,
  screenDuration,
} from './layout'

const items = (...uids: string[]) => uids.map((uid) => ({ uid }))

describe('LAYOUT_SPECS', () => {
  it('每格的列行与容量一致', () => {
    for (const spec of Object.values(LAYOUT_SPECS)) {
      expect(spec.cap).toBe(spec.cols * spec.rows)
    }
  })

  it('单屏顺序只放 1 段', () => {
    expect(LAYOUT_SPECS.single).toEqual({ cols: 1, rows: 1, cap: 1 })
  })

  it('左右/上下各 2 段，宫格 4/9 段', () => {
    expect(LAYOUT_SPECS.lr.cap).toBe(2)
    expect(LAYOUT_SPECS.tb.cap).toBe(2)
    expect(LAYOUT_SPECS.grid2x2.cap).toBe(4)
    expect(LAYOUT_SPECS.grid3x3.cap).toBe(9)
  })
})

describe('groupItems', () => {
  it('按容量切成整组', () => {
    expect(groupItems([1, 2, 3, 4], 2)).toEqual([
      [1, 2],
      [3, 4],
    ])
  })

  it('最后一组不满时保留剩余片段', () => {
    expect(groupItems(['a', 'b', 'c'], 2)).toEqual([['a', 'b'], ['c']])
  })

  it('容量为 1 时每段一组', () => {
    expect(groupItems([1, 2, 3], 1)).toEqual([[1], [2], [3]])
  })

  it('没有片段时返回空数组', () => {
    expect(groupItems([], 4)).toEqual([])
  })

  it('片段少于容量时只有一组', () => {
    expect(groupItems([1, 2], 9)).toEqual([[1, 2]])
  })
})

describe('buildScreens 逐屏编排', () => {
  it('没有合并标记时一段一屏', () => {
    const screens = buildScreens(items('a', 'b', 'c'), {}, {})
    expect(screens.map((screen) => screen.items.map((item) => item.uid))).toEqual([
      ['a'],
      ['b'],
      ['c'],
    ])
    expect(screens.map((screen) => screen.layout)).toEqual(['single', 'single', 'single'])
  })

  it('前两段同屏、其余顺序播放', () => {
    const screens = buildScreens(items('a', 'b', 'c', 'd'), { a: true }, {})
    expect(screens.map((screen) => screen.items.length)).toEqual([2, 1, 1])
    expect(screens[0].layout).toBe('lr')
    expect(screens[1].layout).toBe('single')
  })

  it('同屏段数决定自动版式：2 段左右、4 段 2×2、9 段 3×3', () => {
    const merged = { a: true, b: true, c: true }
    expect(buildScreens(items('a', 'b', 'c', 'd'), merged, {})[0].layout).toBe('grid2x2')
    const nine = items('a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i')
    const nineMerged = Object.fromEntries(nine.slice(0, -1).map((item) => [item.uid, true]))
    expect(buildScreens(nine, nineMerged, {})[0].layout).toBe('grid3x3')
  })

  it('显式版式优先；并入后超出容量时按实际段数升级', () => {
    const screens = buildScreens(items('a', 'b', 'c'), { a: true, b: true }, { a: 'tb' })
    expect(screens.map((screen) => screen.items.length)).toEqual([3])
    expect(screens[0].layout).toBe('grid2x2')

    const preset = buildScreens(items('a', 'b', 'c'), { a: true }, { a: 'tb' })
    expect(preset.map((screen) => screen.items.length)).toEqual([2, 1])
    expect(preset[0].layout).toBe('tb')
  })

  it('一条合并链最长 9 段', () => {
    const chain = items('a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k')
    const merged = Object.fromEntries(chain.slice(0, -1).map((item) => [item.uid, true]))
    const screens = buildScreens(chain, merged, {})
    expect(screens[0].items).toHaveLength(9)
    expect(screens[0].layout).toBe('grid3x3')
    expect(screens[1].items).toHaveLength(2)
  })
})

describe('presetScreens / matchPreset', () => {
  it('批量预设按容量切块并记录每屏版式', () => {
    const { merged, layouts } = presetScreens(items('a', 'b', 'c', 'd', 'e'), 'lr')
    expect(merged).toEqual({ a: true, c: true })
    expect(layouts).toEqual({ a: 'lr', c: 'lr', e: 'lr' })
  })

  it('顺序播放清空所有合并', () => {
    expect(presetScreens(items('a', 'b'), 'single')).toEqual({ merged: {}, layouts: {} })
  })

  it('推导结果与预设一致时 matchPreset 为真，改一屏版式后为假', () => {
    const list = items('a', 'b', 'c', 'd')
    const { merged, layouts } = presetScreens(list, 'grid2x2')
    const screens = buildScreens(list, merged, layouts)
    expect(matchPreset(screens, 'grid2x2')).toBe(true)
    expect(matchPreset(screens, 'lr')).toBe(false)

    const custom = buildScreens(list, merged, { ...layouts, a: 'grid3x3' })
    expect(matchPreset(custom, 'grid2x2')).toBe(false)
    expect(matchPreset(custom, 'single')).toBe(false)
  })

  it('末屏只剩一段时不计较版式', () => {
    const list = items('a', 'b', 'c', 'd', 'e')
    const { merged, layouts } = presetScreens(list, 'grid2x2')
    expect(matchPreset(buildScreens(list, merged, layouts), 'grid2x2')).toBe(true)
  })
})

describe('describeLayout', () => {
  it('全是单段屏时按顺序播放', () => {
    expect(describeLayout(buildScreens(items('a', 'b'), {}, {}))).toBe('single')
  })

  it('末尾单独一段的屏不影响整体版式', () => {
    const screenList = buildScreens(items('a', 'b', 'c'), { a: true }, {})
    expect(describeLayout(screenList)).toBe('lr')
  })

  it('多段屏版式一致时取该版式，不一致才是混合', () => {
    const same = buildScreens(items('a', 'b', 'c', 'd'), { a: true, c: true }, {})
    expect(describeLayout(same)).toBe('lr')
    const mixed = buildScreens(items('a', 'b', 'c', 'd'), { a: true, c: true }, { a: 'tb' })
    expect(describeLayout(mixed)).toBe('mixed')
  })

  it('没有片段时返回顺序播放', () => {
    expect(describeLayout([])).toBe('single')
  })
})

describe('autoLayoutForCount', () => {
  it('按段数选择最合适的版式', () => {
    expect(autoLayoutForCount(1)).toBe('single')
    expect(autoLayoutForCount(2)).toBe('lr')
    expect(autoLayoutForCount(3)).toBe('grid2x2')
    expect(autoLayoutForCount(4)).toBe('grid2x2')
    expect(autoLayoutForCount(5)).toBe('grid3x3')
    expect(autoLayoutForCount(9)).toBe('grid3x3')
  })
})

describe('screenDuration', () => {
  it('同时播放取最长的一段', () => {
    expect(screenDuration([8, 3, 5], 'together')).toBe(8)
  })

  it('依次播放按各格相加，先左后右', () => {
    expect(screenDuration([8, 3, 5], 'sequence')).toBe(16)
  })

  it('单格屏两种播放方式结果相同', () => {
    expect(screenDuration([4.5], 'together')).toBe(4.5)
    expect(screenDuration([4.5], 'sequence')).toBe(4.5)
  })

  it('空屏时长为 0', () => {
    expect(screenDuration([], 'sequence')).toBe(0)
    expect(screenDuration([], 'together')).toBe(0)
  })
})
