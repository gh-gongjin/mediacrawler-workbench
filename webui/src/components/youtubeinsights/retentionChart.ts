import type { YtRetentionPoint } from '@/types/youtubeInsights'

/** 只保留 ratio 在 0–1 之间的点，并按进度排序，供曲线与悬停共用。 */
export function usableRetentionPoints(points: YtRetentionPoint[]): YtRetentionPoint[] {
  return points
    .filter((point) => Number.isFinite(point.ratio) && point.ratio >= 0 && point.ratio <= 1)
    .sort((left, right) => left.ratio - right.ratio)
}

function clampRatio(ratio: number): number {
  if (!Number.isFinite(ratio)) return 0
  return Math.min(1, Math.max(0, ratio))
}

/** 找进度最接近 ratio 的数据点；空列表返回 null。 */
export function nearestRetentionPoint(
  points: YtRetentionPoint[],
  ratio: number,
): YtRetentionPoint | null {
  if (!points.length) return null
  const target = clampRatio(ratio)
  let best = points[0]
  let bestDistance = Math.abs(best.ratio - target)
  for (const point of points) {
    const distance = Math.abs(point.ratio - target)
    if (distance < bestDistance) {
      best = point
      bestDistance = distance
    }
  }
  return best
}

/** 留存百分比换算成 SVG 视野里的纵坐标（8 = 100%，92 = 0%）。 */
export function retentionYPercent(audience: number): number {
  const value = Number.isFinite(audience) ? Math.min(100, Math.max(0, audience)) : 0
  return 92 - (value / 100) * 84
}

/** 秒数格式化成 m:ss，给悬停提示显示「看到哪儿 / 总时长」。 */
export function formatRetentionClock(seconds: number): string {
  const total = Math.max(0, Math.round(Number.isFinite(seconds) ? seconds : 0))
  const minutes = Math.floor(total / 60)
  return `${minutes}:${String(total % 60).padStart(2, '0')}`
}
