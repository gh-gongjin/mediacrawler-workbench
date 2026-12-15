import { describe, expect, it } from 'vitest'
import { activeQualityId, shouldSwitchQuality } from './qualitySelection'

describe('activeQualityId', () => {
  it('起播前高亮用户选的档位（含空串＝自动）', () => {
    expect(activeQualityId('', null)).toBe('')
    expect(activeQualityId('HD1', null)).toBe('HD1')
  })

  it('会话中高亮服务端实给档位，而不是点过的档位', () => {
    // 点了 SD1，平台只给 FULL_HD1：高亮必须落在原画上
    expect(activeQualityId('SD1', 'FULL_HD1')).toBe('FULL_HD1')
  })

  it('会话中实给档位为空串时高亮「自动」，不回落到点过的值', () => {
    expect(activeQualityId('SD1', '')).toBe('')
  })
})

describe('shouldSwitchQuality', () => {
  it('无会话时永远不换流（只是记下选择）', () => {
    expect(shouldSwitchQuality('HD1', null)).toBe(false)
    expect(shouldSwitchQuality('', null)).toBe(false)
  })

  it('点当前实给档位不重开流（连点幂等）', () => {
    expect(shouldSwitchQuality('HD1', 'HD1')).toBe(false)
  })

  it('点不同档位才换流', () => {
    expect(shouldSwitchQuality('SD1', 'HD1')).toBe(true)
    // 从「实给原画」切回自动也要换：自动不等于原画这个档位码
    expect(shouldSwitchQuality('', 'FULL_HD1')).toBe(true)
  })
})
