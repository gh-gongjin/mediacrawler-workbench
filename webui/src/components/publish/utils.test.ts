import { describe, expect, it } from 'vitest'
import {
  codecLabel,
  formatDuration,
  formatResolution,
  formatSize,
  needsTranscode,
  shouldReuseTitleSuggestions,
  titleSuggestionCacheKey,
} from './utils'

describe('publish utils', () => {
  it('文件大小按 MB / GB 分档', () => {
    expect(formatSize(0)).toBe('—')
    expect(formatSize(5 * 1024 * 1024)).toBe('5.0 MB')
    expect(formatSize(13 * 1024 * 1024)).toBe('13 MB')
    expect(formatSize(2.5 * 1024 * 1024 * 1024)).toBe('2.5 GB')
  })

  it('时长带小时才补足两位分钟', () => {
    expect(formatDuration(149.7)).toBe('2:30')
    expect(formatDuration(3725)).toBe('1:02:05')
    expect(formatDuration(0)).toBe('—')
  })

  it('只有 HEVC 这类源才建议转码', () => {
    expect(codecLabel('hevc')).toBe('HEVC')
    expect(codecLabel('h264')).toBe('H.264')
    expect(needsTranscode('hevc')).toBe(true)
    expect(needsTranscode('h264')).toBe(false)
    expect(needsTranscode('av1')).toBe(false)
    expect(needsTranscode('')).toBe(false)
  })

  it('分辨率缺失时不编造尺寸', () => {
    expect(formatResolution(1920, 1080)).toBe('1920×1080')
    expect(formatResolution(0, 0)).toBe('—')
  })
})

describe('title suggestion cache', () => {
  it('相同标题、描述和平台复用同一个缓存键', () => {
    const first = titleSuggestionCacheKey('  《测试》第1集  ', '同一段描述', 'bilibili')
    const second = titleSuggestionCacheKey('《测试》第1集', '同一段描述', 'bilibili')
    expect(first).toBe(second)
  })

  it('只比较实际发给模型的标题和描述前缀', () => {
    const prefix = '甲'.repeat(1200)
    expect(titleSuggestionCacheKey('标题', `${prefix}后文A`, 'bilibili')).toBe(
      titleSuggestionCacheKey('标题', `${prefix}后文B`, 'bilibili'),
    )
  })

  it('标题、描述或平台变化时缓存键不同', () => {
    const base = titleSuggestionCacheKey('标题', '描述', 'bilibili')
    expect(titleSuggestionCacheKey('新标题', '描述', 'bilibili')).not.toBe(base)
    expect(titleSuggestionCacheKey('标题', '新描述', 'bilibili')).not.toBe(base)
    expect(titleSuggestionCacheKey('标题', '描述', 'youtube')).not.toBe(base)
  })

  it('只有缓存键一致且不在加载中才复用', () => {
    expect(shouldReuseTitleSuggestions('same', 'same', false)).toBe(true)
    expect(shouldReuseTitleSuggestions('', 'same', false)).toBe(false)
    expect(shouldReuseTitleSuggestions('old', 'same', false)).toBe(false)
    expect(shouldReuseTitleSuggestions('same', 'same', true)).toBe(false)
  })
})
