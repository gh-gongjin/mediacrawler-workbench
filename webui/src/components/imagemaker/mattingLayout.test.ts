import { describe, expect, it } from 'vitest'
import { computeForegroundRect, computeOutputDimensions } from './mattingLayout'

describe('mattingLayout', () => {
  it('computes original, fixed ID photo, and aspect-ratio output dimensions', () => {
    expect(computeOutputDimensions(1050, 1500, 'original')).toEqual({ width: 1050, height: 1500 })
    expect(computeOutputDimensions(1050, 1500, 'id_1in')).toEqual({ width: 295, height: 413 })
    expect(computeOutputDimensions(1050, 1500, 'id_2in')).toEqual({ width: 413, height: 579 })
    expect(computeOutputDimensions(1050, 1500, 'ratio_1_1')).toEqual({ width: 1050, height: 1050 })
    expect(computeOutputDimensions(1050, 1500, 'ratio_3_4')).toEqual({ width: 1050, height: 1400 })
    expect(computeOutputDimensions(1050, 1500, 'ratio_16_9')).toEqual({ width: 1050, height: 591 })
  })

  it('computes cover-fit foreground rect with scale and normalized offset', () => {
    const rect = computeForegroundRect(1000, 1500, 300, 400, 1.0, 0, 0)
    expect(rect.width).toBeCloseTo(300)
    expect(rect.height).toBeCloseTo(450)
    expect(rect.x).toBeCloseTo(0)
    expect(rect.y).toBeCloseTo(-25)

    const shifted = computeForegroundRect(1000, 1500, 300, 400, 1.2, 0.1, -0.05)
    expect(shifted.width).toBeCloseTo(360)
    expect(shifted.x).toBeCloseTo(-30 + 30)
    expect(shifted.y).toBeCloseTo(-70 - 20)
  })
})
