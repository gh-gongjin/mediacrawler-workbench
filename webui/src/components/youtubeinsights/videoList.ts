import type { YtVideoInsight } from '@/types/youtubeInsights'

export type InsightSortKey = 'views' | 'ctr' | 'retention'

export const WEAK_VERDICTS = ['packaging_weak', 'retention_weak', 'both_weak']

export function filterAndSortVideos(
  videos: YtVideoInsight[],
  options: { query: string; weakOnly: boolean; sortKey: InsightSortKey },
): YtVideoInsight[] {
  const keyword = options.query.trim().toLowerCase()
  return videos
    .filter((video) => {
      if (keyword && !(video.title || video.video_id).toLowerCase().includes(keyword)) return false
      if (options.weakOnly && !WEAK_VERDICTS.includes(video.verdict)) return false
      return true
    })
    .sort((a, b) => {
      if (options.sortKey === 'ctr') return (b.ctr || 0) - (a.ctr || 0)
      if (options.sortKey === 'retention') return (b.avg_percentage || 0) - (a.avg_percentage || 0)
      return (b.views || 0) - (a.views || 0)
    })
}
