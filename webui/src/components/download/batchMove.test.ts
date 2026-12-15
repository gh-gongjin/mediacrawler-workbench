import { describe, expect, it } from 'vitest'

import { pickJobsToMove } from './batchMove'

const job = (id: string, group_id?: string | null) => ({ id, group_id })

describe('pickJobsToMove', () => {
  it('没有选中任何条目时什么都不做', () => {
    expect(pickJobsToMove([], 'g1')).toEqual({ todo: [], skipped: 0 })
  })

  it('已经在目标分组里的条目不会重复发请求', () => {
    const targets = [job('a', 'g1'), job('b', 'g1')]
    expect(pickJobsToMove(targets, 'g1')).toEqual({ todo: [], skipped: 2 })
  })

  it('把选中项整批移进目标分组时，只挑不在这个组里的', () => {
    const targets = [job('a', 'g1'), job('b', 'g2'), job('c', null)]
    const { todo, skipped } = pickJobsToMove(targets, 'g2')
    expect(todo.map((item) => item.id)).toEqual(['a', 'c'])
    expect(skipped).toBe(1)
  })

  it('移出分组时，未分组的条目算已到位', () => {
    // group_id 缺失 / null 都表示未分组，目标是 null 时它们不该再发一次
    const targets = [job('a', null), job('b'), job('c', 'g1')]
    const { todo, skipped } = pickJobsToMove(targets, null)
    expect(todo.map((item) => item.id)).toEqual(['c'])
    expect(skipped).toBe(2)
  })

  it('移出分组时，缺省的 group_id 不能和目标 null 混过去', () => {
    // 这条盯的是 `?? null` 归一化：少了它，undefined !== null 会把 a 误判成待移动
    expect(pickJobsToMove([job('a')], null).todo).toHaveLength(0)
    // 反过来，目标是具体分组时缺省值必须算「待移动」
    expect(pickJobsToMove([job('a')], 'g1').todo.map((item) => item.id)).toEqual(['a'])
  })

  it('不动入参', () => {
    const targets = [job('a', 'g1'), job('b', 'g2')]
    pickJobsToMove(targets, 'g2')
    expect(targets.map((item) => item.group_id)).toEqual(['g1', 'g2'])
  })
})
