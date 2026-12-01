import type { Material } from '@/types/library'

/**
 * 素材的时间轴基准：采集入库 / 下载完成时间（`collected_at`）。
 *
 * 素材库的排序列叫「采集时间」、排序项叫「最新采集」，所以排序与展示都必须用它，
 * 而不是作品发布时间——抖音上一条 10-30 发的作品今天才采到，按发布时间排会掉到
 * 一堆旧素材后面，看起来就是乱的。老数据没有 `collected_at` 时才退回发布时间。
 */
export function materialDate(material: Material): number | null {
  return material.collected_at ?? material.published_at ?? null
}

/** 同上，但给排序用：没有时间的一律沉底。 */
export function materialTime(material: Material): number {
  return materialDate(material) ?? Number.NEGATIVE_INFINITY
}
