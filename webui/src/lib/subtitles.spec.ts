import { describe, expect, it } from 'vitest'
import {
  cuesToSrt,
  cuesToVtt,
  mergeBilingual,
  parseSrt,
  pickDefaultSubtitleLang,
} from './subtitles'

describe('parseSrt', () => {
  it('shouldParseCuesWhenGivenValidSrt', () => {
    const cues = parseSrt(
      '1\n00:00:01,000 --> 00:00:02,500\n你好\n\n2\n00:00:03,000 --> 00:00:04,000\n世界\n',
    )
    expect(cues).toEqual([
      { start: 1, end: 2.5, text: '你好' },
      { start: 3, end: 4, text: '世界' },
    ])
  })

  it('shouldKeepMultilineTextAndHandleCrlf', () => {
    const cues = parseSrt('1\r\n00:00:01,000 --> 00:00:02,000\r\n第一行\r\n第二行\r\n')
    expect(cues).toHaveLength(1)
    expect(cues[0].text).toBe('第一行\n第二行')
  })

  it('shouldSkipInvalidBlocksWhenTimeMissingOrReversed', () => {
    const cues = parseSrt(
      '1\n没有箭头\n正文\n\n2\n00:00:05,000 --> 00:00:04,000\n倒序\n\n3\n00:00:01,000 --> 00:00:02,000\n\n',
    )
    expect(cues).toEqual([])
  })
})

describe('cuesToVtt', () => {
  it('shouldUseWebVttHeaderAndDotMillisWhenConverting', () => {
    const vtt = cuesToVtt([{ start: 3661.5, end: 3662.25, text: 'Hello' }])
    expect(vtt).toBe('WEBVTT\n\n01:01:01.500 --> 01:01:02.250\nHello\n')
  })

  it('shouldWriteLineSettingWhenPositionGiven', () => {
    const vtt = cuesToVtt([{ start: 0, end: 1, text: 'Hi' }], 65)
    expect(vtt).toContain('00:00:00.000 --> 00:00:01.000 line:65%\nHi')
  })

  it('shouldOmitLineSettingWhenPositionIsDefault', () => {
    const vtt = cuesToVtt([{ start: 0, end: 1, text: 'Hi' }], 0)
    expect(vtt).toContain('00:00:00.000 --> 00:00:01.000\nHi')
  })
})

describe('cuesToSrt', () => {
  it('shouldNumberSequentiallyAndSkipEmptyCues', () => {
    const srt = cuesToSrt([
      { start: 1, end: 2.5, text: ' 你好 ' },
      { start: 2.5, end: 2.5, text: '零时长' },
      { start: 3, end: 4, text: '  ' },
      { start: 5, end: 6, text: '世界\nHello' },
    ])
    expect(srt).toBe('1\n00:00:01,000 --> 00:00:02,500\n你好\n\n2\n00:00:05,000 --> 00:00:06,000\n世界\nHello\n')
  })

  it('shouldRoundTripThroughParseSrtWhenMerged', () => {
    const merged = mergeBilingual(
      [{ start: 0, end: 2, text: '你好' }],
      [{ start: 0, end: 2, text: 'Hello' }],
    )
    expect(parseSrt(cuesToSrt(merged))).toEqual([{ start: 0, end: 2, text: '你好\nHello' }])
  })
})

describe('mergeBilingual', () => {
  it('shouldPrependOverlappingChineseWhenMerging', () => {
    const zh = [
      { start: 0, end: 2, text: '你好' },
      { start: 2, end: 4, text: '世界' },
    ]
    const en = [
      { start: 0, end: 2, text: 'Hello' },
      { start: 2, end: 4, text: 'World' },
    ]
    expect(mergeBilingual(zh, en)).toEqual([
      { start: 0, end: 2, text: '你好\nHello' },
      { start: 2, end: 4, text: '世界\nWorld' },
    ])
  })

  it('shouldKeepEnglishOnlyWhenNoChineseOverlaps', () => {
    const merged = mergeBilingual([{ start: 10, end: 12, text: '无关' }], [
      { start: 0, end: 2, text: 'Hello' },
    ])
    expect(merged[0].text).toBe('Hello')
  })
})

describe('pickDefaultSubtitleLang', () => {
  it('shouldPreferChineseWhenPresent', () => {
    expect(pickDefaultSubtitleLang(['en', 'ko', 'zh'])).toBe('zh')
  })

  it('shouldFallBackToEnglishWhenNoChinese', () => {
    expect(pickDefaultSubtitleLang(['ko', 'en'])).toBe('en')
  })

  it('shouldReturnNullWhenNothingAvailable', () => {
    expect(pickDefaultSubtitleLang([])).toBeNull()
  })
})