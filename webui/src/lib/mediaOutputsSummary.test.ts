import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { summaryBatch } = vi.hoisted(() => ({ summaryBatch: vi.fn() }))

vi.mock('@/lib/api', () => ({
  mediaOutputsApi: { summaryBatch },
}))

import { fetchMediaOutputsSummary } from '@/lib/mediaOutputsSummary'

describe('fetchMediaOutputsSummary', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    summaryBatch.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('同一轮多条请求合并成一次批量调用并按顺序回填', async () => {
    summaryBatch.mockResolvedValue({
      data: {
        items: [
          { audio: 1, text: 0, subtitles: 0 },
          { audio: 0, text: 1, subtitles: 1 },
        ],
      },
    })
    const first = fetchMediaOutputsSummary({
      source_kind: 'material',
      source_ref: 'a.mp4',
      path: 'a.mp4',
    })
    const second = fetchMediaOutputsSummary({ source_kind: 'download', source_ref: 'dl_1' })

    await vi.advanceTimersByTimeAsync(30)

    expect(summaryBatch).toHaveBeenCalledTimes(1)
    expect(summaryBatch.mock.calls[0][0]).toHaveLength(2)
    await expect(first).resolves.toEqual({ audio: 1, text: 0, subtitles: 0 })
    await expect(second).resolves.toEqual({ audio: 0, text: 1, subtitles: 1 })
  })

  it('相同目标只占一个位置，所有调用方拿到同一份结果', async () => {
    summaryBatch.mockResolvedValue({ data: { items: [{ audio: 3, text: 0, subtitles: 0 }] } })
    const first = fetchMediaOutputsSummary({ source_kind: 'material', source_ref: 'a.mp4' })
    const second = fetchMediaOutputsSummary({ source_kind: 'material', source_ref: 'a.mp4' })

    await vi.advanceTimersByTimeAsync(30)

    expect(summaryBatch.mock.calls[0][0]).toHaveLength(1)
    await expect(first).resolves.toEqual({ audio: 3, text: 0, subtitles: 0 })
    await expect(second).resolves.toEqual({ audio: 3, text: 0, subtitles: 0 })
  })

  it('批量请求失败时调用方一起失败，下一轮可以重新发起', async () => {
    summaryBatch.mockRejectedValueOnce(new Error('boom'))
    const failed = fetchMediaOutputsSummary({ source_kind: 'material', source_ref: 'x.mp4' })
    const failedAssertion = expect(failed).rejects.toThrow('boom')

    await vi.advanceTimersByTimeAsync(30)
    await failedAssertion

    summaryBatch.mockResolvedValueOnce({ data: { items: [{ audio: 0, text: 0, subtitles: 1 }] } })
    const retried = fetchMediaOutputsSummary({ source_kind: 'material', source_ref: 'y.mp4' })
    await vi.advanceTimersByTimeAsync(30)
    await expect(retried).resolves.toEqual({ audio: 0, text: 0, subtitles: 1 })
  })
})
