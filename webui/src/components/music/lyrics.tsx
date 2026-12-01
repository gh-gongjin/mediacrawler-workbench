import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Lrc } from 'lrc-kit'
import { musicApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { MusicLyricLine, MusicLyricsDocument } from '@/types/music'

/**
 * M2-c1 统一歌词：后端返回逐字 / 译文 / 罗马音文档；旧后端忽略 format 时
 * 只给 {content}，这里回落 lrc-kit 解析，保证用户没重启服务也不会空白。
 */
export function useLyrics(path: string, enabled: boolean) {
  return useQuery({
    queryKey: ['musicLyricsDocument', path],
    queryFn: async () => (await musicApi.lyricsDocument(path)).data,
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  })
}

export function lyricsFromDocument(
  data: MusicLyricsDocument | undefined,
): MusicLyricLine[] {
  if (!data) return []
  const raw = Array.isArray(data.lines) ? data.lines : []
  if (raw.length > 0) {
    return raw
      .filter((line) => line && Number.isFinite(line.t) && line.text?.trim())
      .map((line) => ({
        t: line.t,
        text: line.text,
        trans: line.trans ?? '',
        roma: line.roma ?? '',
        words: Array.isArray(line.words)
          ? line.words.filter(
              (word) => word && Number.isFinite(word.t) && word.text,
            )
          : [],
      }))
      .sort((a, b) => a.t - b.t)
  }
  if (!data.content) return []
  try {
    return Lrc.parse(data.content).lyrics
      .filter((line) => line.content.trim())
      .map((line) => ({
        t: line.timestamp,
        text: line.content.trim(),
        trans: '',
        roma: '',
        words: [],
      }))
      .sort((a, b) => a.t - b.t)
  } catch {
    return []
  }
}

interface LyricLineContentProps {
  line: MusicLyricLine
  currentTime: number
}

/** 行内逐字高亮 + 译文 / 罗马音副行；没有 word 时间戳时回落整行文本。 */
export function LyricLineContent({ line, currentTime }: LyricLineContentProps) {
  const words = line.words ?? []
  const sungUntil = useMemo(() => {
    if (words.length === 0) return -1
    let index = -1
    for (let i = 0; i < words.length; i += 1) {
      if (words[i].t <= currentTime + 0.15) index = i
      else break
    }
    return index
  }, [words, currentTime])

  return (
    <span
      className="block min-w-0"
      data-lyric-line=""
      data-words={words.length > 0 ? 'true' : 'false'}
    >
      <span className="block truncate">
        {words.length > 0
          ? words.map((word, index) => (
              <span
                key={`${word.t}-${index}`}
                data-word=""
                data-sung={index <= sungUntil ? 'true' : 'false'}
                data-current={index === sungUntil ? 'true' : 'false'}
                className={cn(
                  'transition-colors',
                  index < sungUntil && 'text-ink',
                  index === sungUntil && 'font-medium text-info',
                  index > sungUntil && 'text-ink-faint',
                )}
              >
                {word.text}
              </span>
            ))
          : line.text}
      </span>
      {line.trans ? (
        <span
          data-lyric-sub="trans"
          className="block truncate text-[10.5px] font-normal leading-snug text-ink-faint"
        >
          {line.trans}
        </span>
      ) : null}
      {line.roma ? (
        <span
          data-lyric-sub="roma"
          className="block truncate text-[10.5px] font-normal leading-snug text-ink-faint"
        >
          {line.roma}
        </span>
      ) : null}
    </span>
  )
}
