import { describe, expect, it } from 'vitest'
import type { ComposeClip, VideoComposeClipItem } from '@/types/videoCompose'
import { resolveClipRange, retryThumbOnce } from './utils'

function makeClip(duration: number): ComposeClip {
  const item: VideoComposeClipItem = {
    id: 'vi_1',
    kind: 'import',
    title: '测试片段',
    source: 'local',
    platform_label: '本机',
    author: '',
    local_path: '',
    local_dir: '',
    duration,
    width: 1920,
    height: 1080,
    fps: 30,
    size: 0,
    has_audio: true,
    cover: '',
    preview_url: '',
    thumb_url: '',
  }
  return { uid: 'clip_1', item, start: 0, end: duration }
}

describe('resolveClipRange', () => {
  it('「用整段」按秒取整后不会判成超出原片', () => {
    const result = resolveClipRange(makeClip(4.94), { start: '0:00', end: '0:05' })
    expect(result.valid).toBe(true)
    expect(result.end).toBeCloseTo(4.94)
    expect(result.used).toBeCloseTo(4.94)
  })

  it('真的超过原片仍判非法', () => {
    const result = resolveClipRange(makeClip(4.94), { start: '0:00', end: '0:06' })
    expect(result.valid).toBe(false)
  })

  it('结束时间不大于开始时间仍判非法', () => {
    const result = resolveClipRange(makeClip(10), { start: '0:05', end: '0:05' })
    expect(result.valid).toBe(false)
  })

  it('原片时长未知时不限制结束时间', () => {
    const result = resolveClipRange(makeClip(0), { start: '0:00', end: '1:00' })
    expect(result.valid).toBe(true)
  })
})

describe('retryThumbOnce', () => {
  function fakeImage() {
    const image = {
      dataset: {} as DOMStringMap,
      src: 'http://localhost/api/video-compose/clip-thumb?ref=gone',
      onerror: null as unknown,
      removeAttribute: (name: string) => {
        if (name === 'src') image.src = ''
      },
    }
    const event = { currentTarget: image } as unknown as Parameters<typeof retryThumbOnce>[0]
    return { image, event }
  }

  it('首次失败换一次兜底地址', () => {
    const { image, event } = fakeImage()
    retryThumbOnce(event, 'fallback-url')
    expect(image.dataset.thumbRetry).toBe('1')
    expect(image.src).toBe('fallback-url')
  })

  it('二次失败就停手，不再无限重试', () => {
    const { image, event } = fakeImage()
    retryThumbOnce(event, 'fallback-url')
    retryThumbOnce(event, 'fallback-url')
    expect(image.onerror).toBeNull()
    expect(image.src).toBe('')
  })
})
