import type { VideoComposeCellOrder, VideoComposePresetLayout } from '@/types/videoCompose'

export interface LayoutSpec {
  cols: number
  rows: number
  /** 一组几段（一屏的格子数） */
  cap: number
}

export const LAYOUT_SPECS: Record<VideoComposePresetLayout, LayoutSpec> = {
  single: { cols: 1, rows: 1, cap: 1 },
  lr: { cols: 2, rows: 1, cap: 2 },
  tb: { cols: 1, rows: 2, cap: 2 },
  grid2x2: { cols: 2, rows: 2, cap: 4 },
  grid3x3: { cols: 3, rows: 3, cap: 9 },
}

/** 版式按钮的展示顺序，也是批量套用的预设顺序 */
export const LAYOUT_PRESETS: VideoComposePresetLayout[] = [
  'single',
  'lr',
  'tb',
  'grid2x2',
  'grid3x3',
]

export function groupItems<T>(items: T[], cap: number): T[][] {
  const groups: T[][] = []
  for (let index = 0; index < items.length; index += cap) {
    groups.push(items.slice(index, index + cap))
  }
  return groups
}

/** 没指定版式时按这一屏实际放几段自动挑：2 段左右、3–4 段 2×2、5–9 段 3×3 */
export function autoLayoutForCount(count: number): VideoComposePresetLayout {
  if (count <= 1) return 'single'
  if (count === 2) return 'lr'
  if (count <= 4) return 'grid2x2'
  return 'grid3x3'
}

export interface ComposeScreen<T> {
  items: T[]
  layout: VideoComposePresetLayout
}

/** 一屏的时长：同时播放取最长一段，依次播放是各格相加（先左后右） */
export function screenDuration(usedSeconds: number[], cellOrder: VideoComposeCellOrder): number {
  if (usedSeconds.length === 0) return 0
  return cellOrder === 'sequence'
    ? usedSeconds.reduce((sum, value) => sum + value, 0)
    : Math.max(...usedSeconds)
}

/**
 * 按「与上一段同屏」的链推导每一屏。
 * merged[uid] 表示 uid 这一段并入它前面那一屏；layouts[屏首 uid] 覆盖这一屏的版式。
 * 一屏最多 9 段，超过容量自动在满格处断开。
 */
export function buildScreens<T extends { uid: string }>(
  items: T[],
  merged: Record<string, boolean>,
  layouts: Record<string, VideoComposePresetLayout>,
): ComposeScreen<T>[] {
  const screens: ComposeScreen<T>[] = []
  let current: T[] = []

  const flush = () => {
    if (current.length === 0) return
    const declared = layouts[current[0].uid]
    const size = current.length
    const layout =
      size <= 1
        ? 'single'
        : declared && LAYOUT_SPECS[declared].cap >= size
          ? declared
          : autoLayoutForCount(size)
    screens.push({ items: current, layout })
    current = []
  }

  for (const item of items) {
    if (current.length > 0) {
      const previous = current[current.length - 1]
      // 一屏最多 9 段；「并入上一屏」可把单段屏升成双格、四格，版式在 flush 时按实际段数重挑
      if (merged[previous.uid] && current.length < LAYOUT_SPECS.grid3x3.cap) {
        current.push(item)
        continue
      }
      flush()
    }
    current = [item]
  }
  flush()
  return screens
}

/** 成品版式标签：只有多段同屏的屏参与判定，末尾单独一段的屏不改变版式 */
export function describeLayout<T>(
  screens: ComposeScreen<T>[],
): VideoComposePresetLayout | 'mixed' {
  const layouts = screens
    .filter((screen) => screen.items.length > 1)
    .map((screen) => screen.layout)
  if (!layouts.length) return 'single'
  return layouts.every((layout) => layout === layouts[0]) ? layouts[0] : 'mixed'
}

/** 反推批量预设：一段一屏，或每 N 段并成一屏 */
export function presetScreens<T extends { uid: string }>(
  items: T[],
  preset: VideoComposePresetLayout,
): { merged: Record<string, boolean>; layouts: Record<string, VideoComposePresetLayout> } {
  const merged: Record<string, boolean> = {}
  const layouts: Record<string, VideoComposePresetLayout> = {}
  const cap = LAYOUT_SPECS[preset].cap
  if (cap > 1) {
    items.forEach((item, index) => {
      if (index % cap === 0) {
        layouts[item.uid] = preset
      } else {
        merged[items[index - 1].uid] = true
      }
    })
  }
  return { merged, layouts }
}

/** 当前编排恰好等于某个预设时返回 true，否则 false（逐屏自定义） */
export function matchPreset<T extends { uid: string }>(
  screens: ComposeScreen<T>[],
  preset: VideoComposePresetLayout,
): boolean {
  const cap = LAYOUT_SPECS[preset].cap
  const total = screens.reduce((sum, screen) => sum + screen.items.length, 0)
  let offset = 0
  for (const screen of screens) {
    const expected = Math.min(cap, total - offset)
    // 最后一屏不足预设容量时允许只剩一段（一段的屏后端按整屏处理）
    if (screen.items.length !== expected) return false
    if (screen.items.length > 1 && screen.layout !== preset) return false
    offset += screen.items.length
  }
  return true
}
