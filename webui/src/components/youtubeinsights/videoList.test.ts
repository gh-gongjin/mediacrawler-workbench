import { describe, expect, it } from 'vitest'

import { filterAndSortVideos } from './videoList'
import type { YtVideoInsight } from '@/types/youtubeInsights'

function video(partial: Partial<YtVideoInsight>): YtVideoInsight {
  return {
    video_id: 'v0',
    title: '',
    thumbnail: '',
    published_at: '',
    duration_sec: 0,
    views: 0,
    likes: 0,
    comments: 0,
    impressions: 0,
    ctr: 0,
    avg_duration: 0,
    avg_percentage: 0,
    shares: 0,
    subscribers: 0,
    engagement_rate: 0,
    flags: [],
    verdict: 'steady',
    action: 'none',
    ...partial,
  }
}

const videos = [
  video({ video_id: 'a', title: '战·南荒【第一集】', views: 5739, ctr: 4.8, avg_percentage: 40.6, verdict: 'steady' }),
  video({ video_id: 'b', title: '幕后：南荒的世界观', views: 1205, ctr: 5.9, avg_percentage: 52.1, verdict: 'winner' }),
  video({ video_id: 'c', title: '战·南荒【第四集】', views: 4715, ctr: 4.1, avg_percentage: 38.1, verdict: 'retention_weak' }),
  video({ video_id: 'd', title: '短视频预告', views: 986, ctr: 3.0, avg_percentage: 35.5, verdict: 'both_weak' }),
]

describe('filterAndSortVideos', () => {
  it('默认按播放降序', () => {
    const result = filterAndSortVideos(videos, { query: '', weakOnly: false, sortKey: 'views' })
    expect(result.map((item) => item.video_id)).toEqual(['a', 'c', 'b', 'd'])
  })

  it('按 CTR 与留存排序', () => {
    expect(filterAndSortVideos(videos, { query: '', weakOnly: false, sortKey: 'ctr' })[0].video_id).toBe('b')
    expect(filterAndSortVideos(videos, { query: '', weakOnly: false, sortKey: 'retention' })[0].video_id).toBe('b')
  })

  it('标题搜索不区分大小写，空结果返回空数组', () => {
    expect(filterAndSortVideos(videos, { query: '幕后', weakOnly: false, sortKey: 'views' }).map((item) => item.video_id)).toEqual(['b'])
    expect(filterAndSortVideos(videos, { query: '不存在', weakOnly: false, sortKey: 'views' })).toEqual([])
  })

  it('只看偏弱只保留三种弱判断', () => {
    const result = filterAndSortVideos(videos, { query: '', weakOnly: true, sortKey: 'views' })
    expect(result.map((item) => item.video_id)).toEqual(['c', 'd'])
  })

  it('不修改入参数组', () => {
    const snapshot = videos.map((item) => item.video_id)
    filterAndSortVideos(videos, { query: '', weakOnly: false, sortKey: 'ctr' })
    expect(videos.map((item) => item.video_id)).toEqual(snapshot)
  })
})
