import type { HighlightKind, HighlightSegment, HighlightTimelineItem } from '@/types/highlights'

export type OutputKind = 'clips' | 'comp'
export type Ratio = 'v' | 'h'
export type SegSort = 'score' | 'time'
export type DurBucket = 'any' | 's' | 'm' | 'l'

export const KIND_ORDER: HighlightKind[] = [
  'claim',
  'method',
  'conclusion',
  'story',
  'action',
  'transition',
]

export const SCORE_STEPS = [0, 4, 4.5, 5] as const
export const BUDGET_STEPS = [60, 90, 120] as const

/** 09:50 这种时钟口径，用于时间码与总时长。 */
export function clock(seconds: number): string {
  const total = Math.max(0, Math.round(Number(seconds) || 0))
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}

/** 18s / 01:02 这种时长口径：短于 1 分钟直接给秒。 */
export function length(seconds: number): string {
  const value = Math.max(0, Number(seconds) || 0)
  return value < 60 ? `${value.toFixed(value < 10 ? 1 : 0)}s` : clock(value)
}

/**
 * 段在整个候选池里的唯一键。
 *
 * 段号只在素材内部唯一，跨素材后 `i=3` 可能同时指向两条片子的第三段，
 * 所以一律带素材 id 做前缀——勾选集、概览锚点、出片入参都用它。
 */
export function segKey(segment: { materialId?: string; i: number }): string {
  return `${segment.materialId ?? ''}:${segment.i}`
}

/** 分数口径跟着产出方式换：切片看钩子与独立性，合集看信息量与情绪。 */
export function segScore(segment: HighlightSegment, kind: OutputKind): number {
  return kind === 'comp' ? segment.comp : segment.shorts
}

/** 默认收窄的候选档位，从紧到松试；都在筛选栏已有的按钮里，不额外造控件。 */
const FLOOR_STEPS = [5, 4.5, 4] as const

/**
 * 老记录的兜底收窄。
 *
 * 现在的分析层打完分就只留够格的高光段（`selection` 有值），候选列表拿到什么
 * 就是什么，不需要再筛。但这个功能上线前分析过的记录是「全片每段都是候选」，
 * 直接摆 20 张卡会让人以为整条片都要剪成 20 个文件——对这类记录仍然从 5.0
 * 往下降，取第一个还能留下至少 3 段的档位。
 *
 * 只影响「看得见什么」，候选池、概览、已选与预算一律按全量算（docs/16 §8）。
 */
export function highlightFloor(segments: HighlightSegment[], kind: OutputKind): number {
  if (!segments.length) return 0
  const need = Math.min(3, segments.length)
  for (const step of FLOOR_STEPS) {
    let kept = 0
    for (const segment of segments) {
      if (segScore(segment, kind) >= step) kept += 1
    }
    if (kept >= need) return step
  }
  return 0
}

/**
 * 概览条的一个色块。
 *
 * 与候选段分开是因为两者粒度不同：分析层筛过之后 ``segments`` 只有几段，而
 * 概览要画全片——没入选的段也得占位，才能看出高光落在片子的哪个位置。
 */
export interface OverviewSeg {
  /** 入选段用 ``segKey``，与勾选集对齐；未入选的用时间轴编号，不可点 */
  key: string
  start: number
  end: number
  dur: number
  shorts: number
  comp: number
  /** false = 全片里被筛掉的段：画淡、不可点 */
  keep: boolean
  segment?: HighlightSegment
}

function spanKey(start: number, end: number): string {
  return `${Number(start).toFixed(2)}|${Number(end).toFixed(2)}`
}

/**
 * 概览色块序列。
 *
 * 有 ``timeline``（新版记录）就按全片画，入选的挂上对应候选段；没有（老记录）
 * 就退化成「每段都是候选」，再由 ``floor`` 决定哪几块算高光——老记录的概览与
 * 候选列表必须用同一个下限，否则上面写「选出 3 段」、下面摆 5 张卡。
 */
export function overviewSegments(
  timeline: HighlightTimelineItem[] | undefined,
  segments: HighlightSegment[],
  kind: OutputKind = 'clips',
  floor = 0,
): OverviewSeg[] {
  if (!timeline?.length) {
    return segments.map((segment) => ({
      key: segKey(segment),
      start: segment.start,
      end: segment.end,
      dur: segment.dur,
      shorts: segment.shorts,
      comp: segment.comp,
      keep: floor <= 0 || segScore(segment, kind) >= floor,
      segment,
    }))
  }
  // 段号筛过之后重编号了，只能按时间边界认段，不能按 i
  const bySpan = new Map(segments.map((segment) => [spanKey(segment.start, segment.end), segment]))
  return timeline.map((row) => {
    const hit = bySpan.get(spanKey(row.start, row.end))
    return {
      key: hit ? segKey(hit) : `t${row.i}`,
      start: row.start,
      end: row.end,
      dur: row.dur,
      shorts: row.shorts,
      comp: row.comp,
      keep: Boolean(hit),
      segment: hit,
    }
  })
}

/** 概览色块的分数口径，与候选段同一套。 */
export function overviewScore(segment: OverviewSeg, kind: OutputKind): number {
  return kind === 'comp' ? segment.comp : segment.shorts
}

export function scoreLevel(score: number, max?: number): 1 | 2 | 3 | 4 {
  const ceiling = max && max > 0 ? max : 10
  const ratio = Math.min(1, Math.max(0, score / ceiling))
  if (ratio < 0.3) return 1
  if (ratio < 0.5) return 2
  if (ratio < 0.72) return 3
  return 4
}

/**
 * 时间轴色块用它而不是绝对分档：一条片子的分数往往集中在 4–7 分，
 * 按绝对值分档会整条一个颜色，色块就失去「哪段更好」的信息量。
 */
export function relativeLevel(score: number, lo: number, hi: number): 1 | 2 | 3 | 4 {
  const span = hi - lo
  if (span <= 0.01) return 2
  const ratio = Math.min(1, Math.max(0, (score - lo) / span))
  if (ratio < 0.25) return 1
  if (ratio < 0.5) return 2
  if (ratio < 0.75) return 3
  return 4
}

export function durBucket(duration: number): Exclude<DurBucket, 'any'> {
  if (duration <= 20) return 's'
  if (duration <= 40) return 'm'
  return 'l'
}

export interface SegFilter {
  min: number
  kinds: Set<HighlightKind>
  dur: DurBucket
  onlyPicked: boolean
  /** 只看这些素材的段；空集 = 全部 */
  srcs: Set<string>
}

export function emptyFilter(): SegFilter {
  return { min: 0, kinds: new Set(KIND_ORDER), dur: 'any', onlyPicked: false, srcs: new Set() }
}

export function matchSegment(
  segment: HighlightSegment,
  filter: SegFilter,
  kind: OutputKind,
  picked: boolean,
): boolean {
  if (filter.min > 0 && segScore(segment, kind) < filter.min) return false
  if (filter.kinds.size > 0 && !filter.kinds.has(segment.kind)) return false
  if (filter.dur !== 'any' && durBucket(segment.dur) !== filter.dur) return false
  if (filter.onlyPicked && !picked) return false
  if (filter.srcs.size > 0 && !filter.srcs.has(segment.materialId ?? '')) return false
  return true
}

/**
 * 切片默认按分数降序（挑的是哪条最值得发）；合集锁时序（顺序即片序）。
 *
 * 合集跨素材时先按素材在左栏的出现顺序、再按片内时间——「顺序即片序」这条
 * 不变量要求界面显示的顺序和成片拼接顺序完全一致，不能交给后端再排一次。
 */
export function sortSegments(
  segments: HighlightSegment[],
  kind: OutputKind,
  sort: SegSort,
  materialOrder: string[] = [],
): HighlightSegment[] {
  const rows = [...segments]
  if (kind === 'comp' || sort === 'time') {
    const rankOf = (segment: HighlightSegment) => {
      const index = materialOrder.indexOf(segment.materialId ?? '')
      return index < 0 ? Number.MAX_SAFE_INTEGER : index
    }
    rows.sort((left, right) => rankOf(left) - rankOf(right) || left.start - right.start)
    return rows
  }
  rows.sort(
    (left, right) =>
      segScore(right, 'clips') - segScore(left, 'clips') || left.start - right.start,
  )
  return rows
}

export function totalDuration(segments: HighlightSegment[]): number {
  return segments.reduce((sum, segment) => sum + segment.dur, 0)
}

export function durationRange(segments: HighlightSegment[]): { min: number; max: number } {
  if (!segments.length) return { min: 0, max: 0 }
  const values = segments.map((segment) => segment.dur)
  return { min: Math.min(...values), max: Math.max(...values) }
}

export interface GapInfo {
  /** first = 本片第一段；gap = 紧邻；jump = 相隔较远；switch = 换到另一条素材 */
  kind: 'first' | 'gap' | 'jump' | 'switch'
  seconds: number
}

/**
 * 相邻段的间距提示。
 *
 * 两处都容易写错，别按列表顺序算：
 * - 切片默认按分数排序，列表第一张卡可能是片尾段落，按位置算就会标成「本片首段」；
 * - 跨素材时同一素材内的第一段不是「首段」，观众感受到的是「换了一条片子」。
 */
export function gapForSegment(
  all: HighlightSegment[],
  segment: HighlightSegment,
): GapInfo {
  const sameSource = all.filter(
    (item) => (item.materialId ?? '') === (segment.materialId ?? ''),
  )
  let previous: HighlightSegment | null = null
  for (const item of sameSource) {
    if (item.end > segment.start + 0.01) continue
    if (!previous || item.end > previous.end) previous = item
  }
  if (previous) {
    const seconds = Math.max(0, Math.round(segment.start - previous.end))
    return { kind: seconds > 90 ? 'jump' : 'gap', seconds }
  }
  const hasOtherSource = all.some(
    (item) => (item.materialId ?? '') !== (segment.materialId ?? ''),
  )
  return hasOtherSource ? { kind: 'switch', seconds: 0 } : { kind: 'first', seconds: 0 }
}

export interface PackResult {
  picked: HighlightSegment[]
  total: number
  rest: number
}

/**
 * 合集「装满预算」：按合集分从高到低贪心装入，装完再按时序返回。
 * 分数最优不等于成片最好——这里只负责装箱，跳跃提示交给界面暴露。
 */
export function packByBudget(
  segments: HighlightSegment[],
  budget: number,
  already: HighlightSegment[] = [],
): PackResult {
  const taken = new Set(already.map((segment) => segKey(segment)))
  let used = totalDuration(already)
  const result = [...already]
  const candidates = [...segments]
    .filter((segment) => !taken.has(segKey(segment)))
    .sort((left, right) => right.comp - left.comp || left.start - right.start)
  for (const segment of candidates) {
    if (used + segment.dur <= budget + 0.01) {
      result.push(segment)
      used += segment.dur
    }
  }
  return {
    picked: result,
    total: used,
    rest: segments.length - result.length,
  }
}

export interface MaterialGroup {
  materialId: string
  title: string
  segments: HighlightSegment[]
}

/** 概览按素材分轨：跨素材时把不同片子画在同一条时间轴上会读不出来。 */
export function groupByMaterial(
  segments: HighlightSegment[],
  order: string[] = [],
): MaterialGroup[] {
  const map = new Map<string, MaterialGroup>()
  for (const segment of segments) {
    const materialId = segment.materialId ?? ''
    let group = map.get(materialId)
    if (!group) {
      group = { materialId, title: segment.materialTitle ?? '', segments: [] }
      map.set(materialId, group)
    }
    group.segments.push(segment)
  }
  const groups = [...map.values()]
  groups.sort((left, right) => {
    const leftRank = order.indexOf(left.materialId)
    const rightRank = order.indexOf(right.materialId)
    return (leftRank < 0 ? 999 : leftRank) - (rightRank < 0 ? 999 : rightRank)
  })
  return groups
}

export const RESOLUTIONS: { value: string; ratio: Ratio | 'both'; label: string; note?: string }[] = [
  { value: '1080x1920', ratio: 'v', label: '1080×1920', note: '竖屏' },
  { value: '1920x1080', ratio: 'h', label: '1920×1080', note: '横屏' },
  { value: '720x1280', ratio: 'v', label: '720×1280', note: '竖屏省空间' },
  { value: 'source', ratio: 'both', label: '跟随源片', note: '不缩放' },
]

export function defaultResolution(kind: OutputKind): string {
  return kind === 'comp' ? '1920x1080' : '1080x1920'
}

export function resolutionLabel(value: string): string {
  const found = RESOLUTIONS.find((item) => item.value === value)
  if (!found) return value
  return `${found.label} · ${found.value === 'source' ? '原样' : '30fps'}`
}

/** 成品体积口径，1 位小数就够读。 */
export function fileSize(bytes: number): string {
  const value = Math.max(0, Number(bytes) || 0)
  if (value < 1024 * 1024) return `${Math.max(1, Math.round(value / 1024))} KB`
  if (value < 1024 * 1024 * 1024) return `${(value / 1048576).toFixed(1)} MB`
  return `${(value / 1073741824).toFixed(2)} GB`
}

/**
 * 五个分析阶段的耗时估算，顺序与 `ANALYZE_STAGES` 一致。
 * 转写按实测 12.8× 实时，其余与预估段数挂钩；只用于给用户一个量级，
 * 真实进度一律以后端 `progress` 为准。
 */
export function stageSeconds(duration: number): number[] {
  const seconds = Math.max(0, Number(duration) || 0)
  const segments = Math.max(8, Math.round(seconds / 27))
  return [
    Math.max(1, Math.round(seconds / 12.8)),
    Math.max(1, Math.round(segments / 12)),
    Math.max(2, Math.round(segments / 2)),
    1,
    Math.max(1, Math.round(segments / 8)),
  ]
}

/** 整条素材的分析总耗时量级，空态文案用。与逐阶段估算同源，避免两处口径打架。 */
export function estimateSeconds(duration: number): number {
  return stageSeconds(duration).reduce((sum, value) => sum + value, 0)
}
