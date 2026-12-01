import { describe, expect, it } from 'vitest'
import type { MusicLyricLine, MusicLyricsDocument } from '@/types/music'
import { lyricsFromDocument } from './lyrics'

function doc(overrides: Partial<MusicLyricsDocument> = {}): MusicLyricsDocument {
  return { filename: 'song.lrc', content: '', ...overrides }
}

describe('lyricsFromDocument', () => {
  it('prefersUnifiedLinesAndSortsByTime', () => {
    const lines = lyricsFromDocument(
      doc({
        has_word_timing: true,
        lines: [
          { t: 12, text: '世界', trans: '', roma: '', words: [] },
          {
            t: 3,
            text: '你好',
            trans: 'Hello',
            roma: 'ni hao',
            words: [
              { t: 3, text: '你' },
              { t: 3.4, text: '好' },
            ],
          },
        ],
      }),
    )
    expect(lines).toHaveLength(2)
    expect(lines[0]).toEqual({
      t: 3,
      text: '你好',
      trans: 'Hello',
      roma: 'ni hao',
      words: [
        { t: 3, text: '你' },
        { t: 3.4, text: '好' },
      ],
    })
    expect(lines[1]).toEqual({ t: 12, text: '世界', trans: '', roma: '', words: [] })
  })

  it('fillsMissingSubtitleFieldsForUnifiedLines', () => {
    const lines = lyricsFromDocument(
      doc({
        lines: [
          { t: 1, text: '晴', trans: '', roma: '', words: [] },
          // 运行时旧文档可能缺 trans/roma/words，必须补空而不炸
          { t: 2, text: '天' } as unknown as MusicLyricLine,
        ],
      }),
    )
    expect(lines).toHaveLength(2)
    expect(lines[1]).toEqual({ t: 2, text: '天', trans: '', roma: '', words: [] })
  })

  it('skipsDirtyLinesWithoutCrashing', () => {
    const lines = lyricsFromDocument(
      doc({
        lines: [
          { t: 1, text: '有效', trans: '', roma: '', words: [] },
          { t: Number.NaN, text: '坏时间', trans: '', roma: '', words: [] },
          { t: 2, text: '   ', trans: '', roma: '', words: [] },
          null,
        ] as unknown as NonNullable<MusicLyricsDocument['lines']>,
        content: '[00:05.00]不该被用到',
      }),
    )
    expect(lines).toEqual([{ t: 1, text: '有效', trans: '', roma: '', words: [] }])
  })

  it('fallsBackToLrcWhenOldBackendIgnoresFormat', () => {
    const lines = lyricsFromDocument(
      doc({
        content: '[00:03.00]你好\n[00:12.50]世界\n',
      }),
    )
    expect(lines).toEqual([
      { t: 3, text: '你好', trans: '', roma: '', words: [] },
      { t: 12.5, text: '世界', trans: '', roma: '', words: [] },
    ])
  })

  it('fallsBackWhenLinesIsEmptyArray', () => {
    const lines = lyricsFromDocument(
      doc({ lines: [], content: '[00:07.00]回落' }),
    )
    expect(lines).toEqual([{ t: 7, text: '回落', trans: '', roma: '', words: [] }])
  })

  it('neverInventsWordTimingFromPlainLrc', () => {
    const lines = lyricsFromDocument(
      doc({ content: '[00:03.00]今天我\n' }),
    )
    expect(lines).toHaveLength(1)
    expect(lines[0].words).toEqual([])
  })

  it('returnsEmptyWhenBothSourcesMissing', () => {
    expect(lyricsFromDocument(undefined)).toEqual([])
    expect(lyricsFromDocument(doc())).toEqual([])
    expect(lyricsFromDocument(doc({ lines: [] }))).toEqual([])
  })

  it('returnsEmptyOnMalformedLrcInsteadOfThrowing', () => {
    expect(lyricsFromDocument(doc({ content: '不是 LRC 的纯文本' }))).toEqual([])
  })
})
