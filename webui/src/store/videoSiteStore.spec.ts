import { beforeEach, describe, expect, it } from 'vitest'
import type { VideoSiteItem } from '@/types/videoSite'
import { useVideoSiteStore } from './videoSiteStore'

function item(id: string): VideoSiteItem {
  return {
    id,
    platform: 'hongguo',
    title: `剧-${id}`,
    subtitle: '',
    cover: '',
    description: '',
    episode_total: 100,
    source: '红果短剧',
    url: '',
  }
}

const reset = () => useVideoSiteStore.getState().clearSearchResults()

describe('videoSiteStore 搜索结果分页', () => {
  beforeEach(() => {
    reset()
    useVideoSiteStore.getState().setPlatform('qq')
  })

  it('首屏结果记成第 1 页并带上是否还有更多', () => {
    const store = useVideoSiteStore.getState()
    store.setSearchResult([item('a'), item('b')], '持械入宋', '', 'qq', true)

    const state = useVideoSiteStore.getState()
    expect(state.page).toBe(1)
    expect(state.hasMore).toBe(true)
    expect(state.items.map((entry) => entry.id)).toEqual(['a', 'b'])
  })

  it('加载更多按页追加并去重', () => {
    const store = useVideoSiteStore.getState()
    store.setSearchResult([item('a'), item('b')], '持械入宋', '', 'qq', true)
    useVideoSiteStore.getState().appendSearchResult([item('b'), item('c')], '', 'qq', true)

    const state = useVideoSiteStore.getState()
    expect(state.items.map((entry) => entry.id)).toEqual(['a', 'b', 'c'])
    expect(state.page).toBe(2)
    expect(state.hasMore).toBe(true)

    useVideoSiteStore.getState().appendSearchResult([], '没有更多结果了', 'qq', false)
    expect(useVideoSiteStore.getState().hasMore).toBe(false)
    expect(useVideoSiteStore.getState().notice).toBe('没有更多结果了')
  })

  it('切平台再切回来保留页码与加载更多状态', () => {
    const store = useVideoSiteStore.getState()
    store.setSearchResult([item('a')], '持械入宋', '', 'qq', true)
    useVideoSiteStore.getState().appendSearchResult([item('b')], '', 'qq', true)

    useVideoSiteStore.getState().setPlatform('bili')
    expect(useVideoSiteStore.getState().page).toBe(0)
    expect(useVideoSiteStore.getState().hasMore).toBe(false)

    useVideoSiteStore.getState().setPlatform('qq')
    const state = useVideoSiteStore.getState()
    expect(state.page).toBe(2)
    expect(state.hasMore).toBe(true)
    expect(state.items).toHaveLength(2)
  })

  it('清空与搜索失败都会把分页状态归零', () => {
    const store = useVideoSiteStore.getState()
    store.setSearchResult([item('a')], '持械入宋', '', 'qq', true)
    store.setSearchError('搜索失败')

    expect(useVideoSiteStore.getState().page).toBe(0)
    expect(useVideoSiteStore.getState().hasMore).toBe(false)

    useVideoSiteStore.getState().setSearchResult([item('a')], '持械入宋', '', 'qq', true)
    useVideoSiteStore.getState().clearSearchResults()
    expect(useVideoSiteStore.getState().page).toBe(0)
    expect(useVideoSiteStore.getState().hasMore).toBe(false)
  })
})
