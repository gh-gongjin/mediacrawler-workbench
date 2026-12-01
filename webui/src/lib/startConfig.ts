import type { CrawlerConfig } from '@/types/crawler'

const URL_PATTERN =
  /(?:https?:\/\/)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?\/[^\s\u4e00-\u9fff，,。、；;：！!？"'“”‘’<>【】()（）\[\]{}]*/gi
const TRAILING_PUNCTUATION = /[，,。、；;：:！!？?\s"'“”‘’）)\]】》」>]+$/
const PLAIN_ID_PATTERN = /^[A-Za-z0-9_-]+$/

function normalizeUrl(url: string): string {
  const stripped = url.replace(TRAILING_PUNCTUATION, '')
  return /^https?:\/\//i.test(stripped) ? stripped : `https://${stripped}`
}

// Detail input accepts shared posts: keep links/IDs and drop the share copy so
// prose is never sent to the crawler as an ID.
export function extractSpecifiedEntries(value: string): string[] {
  if (!value.trim()) return []
  const entries: string[] = []
  const seen = new Set<string>()
  const push = (entry: string) => {
    if (!entry || seen.has(entry)) return
    seen.add(entry)
    entries.push(entry)
  }

  for (const line of value.split(/\r?\n/)) {
    const urls = line.match(URL_PATTERN)
    if (urls && urls.length > 0) {
      urls.forEach((url) => push(normalizeUrl(url)))
      continue
    }
    for (const part of line.split(/[，,、;；]+/)) {
      const candidate = part.trim()
      if (PLAIN_ID_PATTERN.test(candidate)) push(candidate)
    }
  }
  return entries
}

export function normalizeStartConfig(config: CrawlerConfig): CrawlerConfig {
  const next: CrawlerConfig = { ...config }

  if (next.crawler_type === 'detail') {
    next.specified_ids = extractSpecifiedEntries(next.specified_ids).join('\n')
  }

  // Resume fields are set per run by the favorites page; never let them leak
  // into detail/search or into a plain creator run.
  const keepsResume =
    next.platform === 'dy' &&
    next.crawler_type === 'creator' &&
    (next.creator_resume === 'newer' || next.creator_resume === 'older') &&
    (next.creator_boundary ?? 0) > 0
  if (!keepsResume) {
    next.creator_resume = 'none'
    next.creator_boundary = 0
    next.creator_boundary_id = ''
  }

  // Only an "all" creator run has a meaningful platform total, and it must
  // belong to one of the creators actually being collected now.
  const creatorIds = new Set(
    next.creator_ids
      .replace(/，/g, ',')
      .split(/[,\n]+/)
      .map((item) => item.trim())
      .filter(Boolean),
  )
  const keepsTotals =
    next.platform === 'dy' &&
    next.crawler_type === 'creator' &&
    next.creator_scope === 'all' &&
    next.creator_resume === 'none'
  const keepsSkipCollected = keepsTotals
  next.creator_skip_collected = keepsSkipCollected
    ? Boolean(next.creator_skip_collected)
    : false
  next.creator_totals = keepsTotals
    ? Object.fromEntries(
        Object.entries(next.creator_totals ?? {}).filter(
          ([creatorId, total]) => creatorIds.has(creatorId) && total > 0,
        ),
      )
    : {}

  return next
}
