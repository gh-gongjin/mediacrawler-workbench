import { beforeEach, describe, expect, it } from 'vitest'
import type { MusicSourceState, MusicTrack } from '@/types/music'
import { useMusicStore } from './musicStore'

// 全局 beforeEach(reset) 会把 platform 显式设回 qq 做用例隔离，
// 所以想在断言里检查「进页面默认视图」必须在模块加载时先记下初始值
const INITIAL_PLATFORM = useMusicStore.getState().platform

function track(id: string, platform = 'qq'): MusicTrack {
  return {
    id,
    songmid: id,
    platform,
    title: `song-${id}`,
    artist: '周杰伦',
    album: '叶惠美',
    duration: 238,
    vip: false,
    cover: '',
    qualities: ['mp3_320'],
    max_quality: 'mp3_320',
    url: '',
  }
}

const sources: MusicSourceState[] = [
  { platform: 'qq', status: 'ok', count: 12, error: '' },
  { platform: 'soda', status: 'error', count: 0, error: '搜索超时（12 秒）' },
  { platform: 'netease', status: 'ok', count: 8, error: '' },
]

const multiPayload = {
  searched: '晴天',
  resolved: null,
  results: [track('r1'), track('r2', 'netease')],
  sources,
  notice: '2/3 源返回结果，汽水音乐 暂不可用',
}

const singlePayload = {
  searched: '晴天',
  resolved: null,
  results: [track('s1')],
}

function reset() {
  useMusicStore.setState({
    platform: 'qq',
    query: '',
    quality: 'auto',
    searched: '',
    resolved: null,
    results: [],
    sources: [],
    notice: '',
    switched: {},
    selected: new Set<string>(),
    searching: false,
    searchToken: 0,
    searchPlatform: null,
    cache: {},
  })
}

beforeEach(reset)

describe('musicStore · 聚合视图', () => {
  it('聚合搜索把 sources/notice/results 一起落进 store', () => {
    useMusicStore.getState().switchPlatform('all')
    const token = useMusicStore.getState().beginSearch()
    expect(useMusicStore.getState().searchPlatform).toBe('all')

    expect(useMusicStore.getState().applyResults(token, multiPayload)).toBe(true)
    const state = useMusicStore.getState()
    expect(state.results.map((item) => item.id)).toEqual(['r1', 'r2'])
    expect(state.sources).toEqual(sources)
    expect(state.notice).toBe(multiPayload.notice)
    expect(state.sources.filter((item) => item.status === 'error')).toHaveLength(1)
    expect(state.searching).toBe(false)
  })

  it('单源搜索不残留聚合状态', () => {
    const token = useMusicStore.getState().beginSearch()
    useMusicStore.getState().applyResults(token, singlePayload)
    const state = useMusicStore.getState()
    expect(state.sources).toEqual([])
    expect(state.notice).toBe('')
    expect(state.switched).toEqual({})
  })

  it('在飞请求切 tab：结果回到发起视图，不污染当前视图', () => {
    useMusicStore.getState().switchPlatform('all')
    const token = useMusicStore.getState().beginSearch()
    // 聚合请求还没回来时切回 QQ音乐
    useMusicStore.getState().switchPlatform('qq')

    expect(useMusicStore.getState().applyResults(token, multiPayload)).toBe(true)
    const switchedAway = useMusicStore.getState()
    expect(switchedAway.platform).toBe('qq')
    expect(switchedAway.results).toEqual([])
    expect(switchedAway.sources).toEqual([])
    expect(switchedAway.searchPlatform).toBeNull()
    expect(switchedAway.cache.all?.results.map((item) => item.id)).toEqual(['r1', 'r2'])
    expect(switchedAway.cache.all?.sources).toEqual(sources)

    // 切回聚合视图，结果与逐源状态都还在
    useMusicStore.getState().switchPlatform('all')
    const back = useMusicStore.getState()
    expect(back.results.map((item) => item.id)).toEqual(['r1', 'r2'])
    expect(back.sources).toEqual(sources)
    expect(back.notice).toBe(multiPayload.notice)
  })

  it('过期 token 的结果直接丢弃', () => {
    const stale = useMusicStore.getState().beginSearch()
    useMusicStore.getState().failSearch(stale)
    const fresh = useMusicStore.getState().beginSearch()
    expect(useMusicStore.getState().applyResults(stale, multiPayload)).toBe(false)
    expect(useMusicStore.getState().results).toEqual([])
    expect(useMusicStore.getState().applyResults(fresh, singlePayload)).toBe(true)
    expect(useMusicStore.getState().results.map((item) => item.id)).toEqual(['s1'])
  })

  it('行内换源的选择随视图快照缓存，恢复后清除', () => {
    useMusicStore.getState().switchPlatform('all')
    const token = useMusicStore.getState().beginSearch()
    useMusicStore.getState().applyResults(token, multiPayload)
    const chosen = track('r1-netease', 'netease')
    useMusicStore.getState().setSwitched('r1', chosen)
    useMusicStore.getState().toggleSelected('r1')

    useMusicStore.getState().switchPlatform('qq')
    expect(useMusicStore.getState().switched).toEqual({})

    useMusicStore.getState().switchPlatform('all')
    expect(useMusicStore.getState().switched.r1?.platform).toBe('netease')
    expect(useMusicStore.getState().selected.has('r1')).toBe(true)

    useMusicStore.getState().setSwitched('r1', null)
    expect(useMusicStore.getState().switched).toEqual({})
  })

  it('新一轮搜索必须清掉上一轮的换源选择和逐源状态', () => {
    useMusicStore.getState().switchPlatform('all')
    const first = useMusicStore.getState().beginSearch()
    useMusicStore.getState().applyResults(first, multiPayload)
    useMusicStore.getState().setSwitched('r1', track('r1-netease', 'netease'))

    const second = useMusicStore.getState().beginSearch()
    useMusicStore.getState().applyResults(second, singlePayload)
    const state = useMusicStore.getState()
    expect(state.switched).toEqual({})
    expect(state.sources).toEqual([])
    expect(state.notice).toBe('')
    expect(state.results.map((item) => item.id)).toEqual(['s1'])
  })

  it('clearResults 只清当前视图的缓存', () => {
    useMusicStore.getState().switchPlatform('all')
    const token = useMusicStore.getState().beginSearch()
    useMusicStore.getState().applyResults(token, multiPayload)
    useMusicStore.getState().switchPlatform('qq')
    const qqToken = useMusicStore.getState().beginSearch()
    useMusicStore.getState().applyResults(qqToken, singlePayload)

    useMusicStore.getState().clearResults()
    expect(useMusicStore.getState().cache.qq).toBeUndefined()
    expect(useMusicStore.getState().cache.all?.results).toHaveLength(2)
    expect(useMusicStore.getState().searchPlatform).toBeNull()
  })
})

describe('音乐页默认视图', () => {
  it('进页面默认落在「全部平台」而不是 QQ音乐', () => {
    expect(INITIAL_PLATFORM).toBe('all')
  })
})
