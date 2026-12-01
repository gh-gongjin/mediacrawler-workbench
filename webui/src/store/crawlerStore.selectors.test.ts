import { describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/storage', () => ({
  readLocal: () => null,
  writeLocal: () => {},
  removeLocal: () => {},
  migrateLegacyKeys: () => {},
}))

vi.mock('@/lib/api', () => ({
  configApi: { getPlatformRunOptions: vi.fn() },
}))

import { selectAnyCrawlRunning, selectRunStateSignature, useCrawlerStore } from './crawlerStore'

function stateWith(patch: Record<string, unknown>) {
  return { ...useCrawlerStore.getState(), ...patch } as ReturnType<typeof useCrawlerStore.getState>
}

describe('selectRunStateSignature', () => {
  it('空闲时签名稳定', () => {
    const state = stateWith({})
    expect(selectRunStateSignature(state)).toBe(selectRunStateSignature(state))
  })

  it('只更新进度不改签名', () => {
    const runs = {
      dy: {
        status: 'running' as const,
        crawlerType: 'search',
        startedAt: '2026-11-18T10:00:00',
        progress: { current: 1, total: 10 },
      },
    }
    const first = selectRunStateSignature(stateWith({ status: 'running' as const, runs }))
    const second = selectRunStateSignature(
      stateWith({
        status: 'running' as const,
        runs: { dy: { ...runs.dy, progress: { current: 9, total: 10 } } },
      }),
    )
    expect(second).toBe(first)
  })

  it('平台开始或结束都会改签名', () => {
    const idle = selectRunStateSignature(stateWith({}))
    const running = selectRunStateSignature(
      stateWith({
        runs: {
          dy: { status: 'running', crawlerType: 'search', startedAt: '2026-11-18T10:00:00', progress: null },
        },
      }),
    )
    const finished = selectRunStateSignature(
      stateWith({
        runs: {
          dy: { status: 'idle', crawlerType: null, startedAt: null, progress: null },
        },
      }),
    )
    expect(running).not.toBe(idle)
    expect(finished).not.toBe(running)
  })
})

describe('selectAnyCrawlRunning', () => {
  it('任一平台在跑或停止中都算忙', () => {
    expect(selectAnyCrawlRunning(stateWith({}))).toBe(false)
    expect(
      selectAnyCrawlRunning(
        stateWith({
          runs: {
            xhs: { status: 'stopping', crawlerType: null, startedAt: null, progress: null },
          },
        }),
      ),
    ).toBe(true)
  })
})
