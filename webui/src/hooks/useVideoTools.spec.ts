import { describe, expect, it } from 'vitest'
import {
  buildCaptureFilename,
  formatRecordDuration,
  pickSupportedMimeType,
} from './useVideoTools'

describe('useVideoTools helpers', () => {
  it('formats recording duration as MM:SS', () => {
    expect(formatRecordDuration(0)).toBe('00:00')
    expect(formatRecordDuration(9)).toBe('00:09')
    expect(formatRecordDuration(65)).toBe('01:05')
    expect(formatRecordDuration(3605)).toBe('60:05')
  })

  it('builds sanitized screenshot and clip filenames', () => {
    const fixed = new Date(2026, 11, 4, 9, 5, 7)
    expect(buildCaptureFilename('千面曦之 / 直播间:测试', 'shot', 'png', fixed)).toBe(
      '千面曦之_直播间_测试_shot_20261204_090507.png',
    )
    expect(buildCaptureFilename('', 'clip', 'webm', fixed)).toBe(
      'video_clip_20261204_090507.webm',
    )
  })

  it('picks the first supported MediaRecorder mime type', () => {
    expect(pickSupportedMimeType((m) => m === 'video/webm')).toBe('video/webm')
    expect(pickSupportedMimeType(() => false)).toBe('')
  })
})
