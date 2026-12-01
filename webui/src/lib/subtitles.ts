import type { SubtitleLang } from '@/types/subtitle'

export interface SubtitleCue {
  start: number
  end: number
  text: string
}

export interface SubtitleTrack {
  /** 同一视频内的稳定标识：单语轨用语言码，双语轨用 `bilingual-<目标语言>`。 */
  key: string
  lang: SubtitleLang
  label: string
  src: string
  default: boolean
}

const TIME_RE = /(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})/

function parseTime(raw: string): number | null {
  const match = TIME_RE.exec(raw)
  if (!match) return null
  return (
    Number(match[1]) * 3600 +
    Number(match[2]) * 60 +
    Number(match[3]) +
    Number(match[4]) / 1000
  )
}

export function parseSrt(content: string): SubtitleCue[] {
  const cues: SubtitleCue[] = []
  for (const block of content.replace(/\r\n?/g, '\n').split(/\n\s*\n/)) {
    const lines = block.split('\n').filter((line) => line.trim() !== '')
    if (lines.length === 0) continue
    const timeIndex = lines.findIndex((line) => line.includes('-->'))
    if (timeIndex < 0) continue
    const [rawStart, rawEnd] = lines[timeIndex].split('-->')
    const start = parseTime(rawStart ?? '')
    const end = parseTime((rawEnd ?? '').trim())
    const text = lines
      .slice(timeIndex + 1)
      .join('\n')
      .trim()
    if (start === null || end === null || end <= start || !text) continue
    cues.push({ start, end, text })
  }
  return cues.sort((a, b) => a.start - b.start)
}

function vttTimestamp(seconds: number): string {
  const totalMs = Math.max(0, Math.round(seconds * 1000))
  const hours = Math.floor(totalMs / 3_600_000)
  const minutes = Math.floor((totalMs % 3_600_000) / 60_000)
  const secs = Math.floor((totalMs % 60_000) / 1000)
  const millis = totalMs % 1000
  const pad = (value: number, len = 2) => String(value).padStart(len, '0')
  return `${pad(hours)}:${pad(minutes)}:${pad(secs)}.${pad(millis, 3)}`
}

/** `line` 为 WebVTT cue 的纵向位置百分比（0 顶部、100 底部）；0 表示沿用播放器默认贴底。 */
export function cuesToVtt(cues: SubtitleCue[], line = 0): string {
  const settings = line > 0 ? ` line:${line}%` : ''
  const blocks = cues
    .filter((cue) => cue.text.trim() && cue.end > cue.start)
    .map(
      (cue) =>
        `${vttTimestamp(cue.start)} --> ${vttTimestamp(cue.end)}${settings}\n${cue.text.trim()}`,
    )
  return `WEBVTT\n\n${blocks.join('\n\n')}\n`
}

function srtTimestamp(seconds: number): string {
  return vttTimestamp(seconds).replace('.', ',')
}

export function cuesToSrt(cues: SubtitleCue[]): string {
  const blocks = cues
    .filter((cue) => cue.text.trim() && cue.end > cue.start)
    .map(
      (cue, index) =>
        `${index + 1}\n${srtTimestamp(cue.start)} --> ${srtTimestamp(cue.end)}\n${cue.text.trim()}`,
    )
  return `${blocks.join('\n\n')}\n`
}

/** 双语轨：以目标语言 cue 为基准，把时间上有重叠的原文拼到上一行。 */
export function mergeBilingual(source: SubtitleCue[], target: SubtitleCue[]): SubtitleCue[] {
  return target.map((cue) => {
    const overlap = source
      .filter((line) => line.start < cue.end && line.end > cue.start)
      .map((line) => line.text)
      .join(' ')
    return {
      ...cue,
      text: overlap ? `${overlap}\n${cue.text}` : cue.text,
    }
  })
}

export function srtToVttUrl(content: string): string {
  return URL.createObjectURL(new Blob([cuesToVtt(parseSrt(content))], { type: 'text/vtt' }))
}

/** 播放器默认字幕轨：有中文先给中文，其次英/韩/日。 */
export function pickDefaultSubtitleLang(available: readonly SubtitleLang[]): SubtitleLang | null {
  for (const lang of ['zh', 'en', 'ko', 'ja'] as const) {
    if (available.includes(lang)) return lang
  }
  return null
}