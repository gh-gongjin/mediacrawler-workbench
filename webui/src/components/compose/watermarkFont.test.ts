import { afterEach, describe, expect, it, vi } from 'vitest'
import { WATERMARK_FONT_FAMILY, loadCustomWatermarkFont, watermarkFontFamily } from './WatermarkStamp'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('watermarkFontFamily', () => {
  it('内置三款各有自己的字体栈，且都回落到黑体兜底', () => {
    const hei = watermarkFontFamily('hei')
    expect(hei).toBe(WATERMARK_FONT_FAMILY)
    expect(watermarkFontFamily('song')).toContain('Watermark Noto Serif SC')
    expect(watermarkFontFamily('kai')).toContain('Watermark LXGW WenKai')
  })

  it('空值与未知字体都落到黑体，不出现空字体栈', () => {
    expect(watermarkFontFamily('')).toBe(WATERMARK_FONT_FAMILY)
    expect(watermarkFontFamily(null)).toBe(WATERMARK_FONT_FAMILY)
    expect(watermarkFontFamily('deadbeefdeadbeef')).toBe(
      `'WatermarkCustom-deadbeefdeadbeef', ${WATERMARK_FONT_FAMILY}`,
    )
  })
})

describe('loadCustomWatermarkFont', () => {
  it('内置字体不需要按需加载', () => {
    const face = vi.fn()
    vi.stubGlobal('FontFace', face)
    loadCustomWatermarkFont('song')
    loadCustomWatermarkFont('')
    expect(face).not.toHaveBeenCalled()
  })

  it('导入字体按 id 只注册一次', async () => {
    const families: string[] = []
    vi.stubGlobal(
      'FontFace',
      class {
        constructor(
          public family: string,
          public src: string,
        ) {}
        load() {
          return Promise.resolve(this)
        }
      },
    )
    vi.stubGlobal('document', { fonts: { add: (f: { family: string }) => families.push(f.family) } })

    loadCustomWatermarkFont('fontabcdef012345')
    loadCustomWatermarkFont('fontabcdef012345')
    await Promise.resolve()
    await Promise.resolve()

    expect(families).toEqual(['WatermarkCustom-fontabcdef012345'])
  })
})
