import { describe, expect, it } from 'vitest'

import { isYouTubePlatform } from './platforms'

describe('isYouTubePlatform', () => {
  it('素材库真实的平台代号 yt 应判定为 YouTube', () => {
    expect(isYouTubePlatform('yt')).toBe(true)
  })

  it('全称与域名写法也认', () => {
    expect(isYouTubePlatform('YouTube')).toBe(true)
    expect(isYouTubePlatform(' youtube.com ')).toBe(true)
  })

  it('其他平台与空值不应误判', () => {
    expect(isYouTubePlatform('dy')).toBe(false)
    expect(isYouTubePlatform('youtube.com.evil')).toBe(false)
    expect(isYouTubePlatform('')).toBe(false)
    expect(isYouTubePlatform(undefined)).toBe(false)
  })
})
