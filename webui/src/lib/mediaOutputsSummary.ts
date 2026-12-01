import { mediaOutputsApi } from '@/lib/api'
import type { MediaOutputsSummary, TextExtractTarget } from '@/types/textExtract'

export type MediaOutputsSummaryTarget = Partial<TextExtractTarget> & { path?: string }

const EMPTY: MediaOutputsSummary = { audio: 0, text: 0, subtitles: 0, tts: 0 }
/** 等一小会儿，把同一屏几十张卡各自发起的汇总并成一条请求 */
const FLUSH_DELAY_MS = 25

interface Pending {
  target: MediaOutputsSummaryTarget
  resolvers: Array<(summary: MediaOutputsSummary) => void>
  rejecters: Array<(error: unknown) => void>
}

const pending = new Map<string, Pending>()
let timer: ReturnType<typeof setTimeout> | null = null

const keyOf = (target: MediaOutputsSummaryTarget) =>
  [target.source_kind || '', target.source_ref || '', target.path || ''].join('\u0000')

async function flush() {
  timer = null
  const batch = Array.from(pending.values())
  pending.clear()
  try {
    const { data } = await mediaOutputsApi.summaryBatch(batch.map((entry) => entry.target))
    batch.forEach((entry, index) => {
      const summary = data.items?.[index] ?? EMPTY
      entry.resolvers.forEach((resolve) => resolve(summary))
    })
  } catch (error) {
    batch.forEach((entry) => entry.rejecters.forEach((reject) => reject(error)))
  }
}

/** 「提取内容」入口的批量汇总：同一轮渲染里的所有入口共用一次请求。 */
export function fetchMediaOutputsSummary(
  target: MediaOutputsSummaryTarget,
): Promise<MediaOutputsSummary> {
  const key = keyOf(target)
  return new Promise((resolve, reject) => {
    const entry = pending.get(key)
    if (entry) {
      entry.resolvers.push(resolve)
      entry.rejecters.push(reject)
    } else {
      pending.set(key, { target, resolvers: [resolve], rejecters: [reject] })
    }
    if (!timer) timer = setTimeout(() => void flush(), FLUSH_DELAY_MS)
  })
}
