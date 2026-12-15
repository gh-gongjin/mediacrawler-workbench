import type { ImageMakerLine } from '@/types/imageMaker'
import { loadCustomWatermarkFont } from '@/components/compose/WatermarkStamp'

/**
 * 复用随包内置 WOFF2 字体（Watermark Noto Serif / LXGW WenKai / Noto Sans SC）
 * 作为优先字体栈，避免跨系统缺少字体时回退走样；也支持已上传的自定义字体 ID。
 */
export const FONT_STACKS = {
  song: '"Watermark Noto Serif SC","Noto Serif SC","Source Han Serif SC","Songti SC","STZhongsong","SimSun",serif',
  kai: '"Watermark LXGW WenKai","Kaiti SC","STKaiti","KaiTi","楷体",serif',
  xingkai: '"Xingkai SC","STXingkai","华文行楷","Watermark LXGW WenKai","Kaiti SC",serif',
  lishu: '"Libian SC","STLiti","LiSu","隶书","Watermark Noto Serif SC",serif',
  hei: '"Watermark Noto Sans SC","PingFang SC","Microsoft YaHei","Noto Sans SC","Source Han Sans SC",sans-serif',
} as const

export type FontKey = keyof typeof FONT_STACKS

export const FONT_KEYS = Object.keys(FONT_STACKS) as FontKey[]

export function isCustomFontKey(key?: string | null): boolean {
  return Boolean(key && /^font[0-9a-f]{12,24}$/.test(key))
}

export function fontStack(key?: string | null): string {
  if (key && isCustomFontKey(key)) {
    loadCustomWatermarkFont(key)
    return `'WatermarkCustom-${key}', ${FONT_STACKS.hei}`
  }
  return FONT_STACKS[(key ?? 'song') as FontKey] ?? FONT_STACKS.song
}

/** 与导出共用一套字体：未指定字体的旧数据沿用宋体栈 */
export const SERIF_STACK = FONT_STACKS.song

export const COLOR_PRESETS = ['#fbe2a8', '#ffffff', '#f2c94c', '#e8a0a0', '#c0392b', '#1c1c1a']

export const DEFAULT_COLOR = '#fbe2a8'
/** 描边色：主色压暗，金属字两侧的深色边 */
export function strokeColor(color: string): string {
  const hex = /^#[0-9a-fA-F]{6}$/.test(color) ? color.slice(1) : 'fbe2a8'
  const [r, g, b] = [0, 2, 4].map((index) => parseInt(hex.slice(index, index + 2), 16))
  const shade = (value: number) => Math.round(value * 0.45)
  return `#${[shade(r), shade(g), shade(b)].map((v) => v.toString(16).padStart(2, '0')).join('')}`
}

export const MAX_LINES = 200
export const MAX_TEXT = 200
export const MAX_UPLOAD_BYTES = 24 * 1024 * 1024

export function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.min(max, Math.max(min, value))
}

export function fitScale(
  boxWidth: number,
  boxHeight: number,
  imageWidth: number,
  imageHeight: number,
): number {
  if (boxWidth <= 0 || boxHeight <= 0 || imageWidth <= 0 || imageHeight <= 0) return 1
  return clamp(Math.min(boxWidth / imageWidth, boxHeight / imageHeight), 0.02, 2)
}

function lineId(): string {
  return `l${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`
}

export function createLine(width: number, height: number, text = ''): ImageMakerLine {
  return {
    id: lineId(),
    text,
    cx: Math.round(width / 2),
    cy: Math.round(height / 2),
    size: Math.max(18, Math.round(height * 0.035)),
    color: DEFAULT_COLOR,
    color2: null,
    weight: 600,
    vertical: false,
    angle: 0,
    align: 'center',
    letter_spacing: 0,
    font: 'song',
    stroke: false,
    box: [],
    erase: true,
  }
}

export function createEraseBoxLine(box: number[][]): ImageMakerLine {
  const xs = box.map((p) => p[0])
  const ys = box.map((p) => p[1])
  const x0 = Math.min(...xs)
  const x1 = Math.max(...xs)
  const y0 = Math.min(...ys)
  const y1 = Math.max(...ys)
  return {
    id: lineId(),
    text: '',
    cx: Math.round((x0 + x1) / 2),
    cy: Math.round((y0 + y1) / 2),
    size: Math.max(18, Math.round((y1 - y0) * 0.72)),
    color: DEFAULT_COLOR,
    color2: null,
    weight: 600,
    vertical: false,
    angle: 0,
    align: 'center',
    letter_spacing: 0,
    font: 'song',
    stroke: false,
    box,
    erase: true,
  }
}

export function normalizeLine(line: ImageMakerLine): ImageMakerLine {
  const align = line.align === 'left' || line.align === 'right' ? line.align : 'center'
  const angle = Math.round(clamp(Number(line.angle ?? 0), -180, 180) * 10) / 10
  const letterSpacing = Math.round(clamp(Number(line.letter_spacing ?? 0), -5, 40) * 10) / 10
  return {
    ...line,
    text: line.text.slice(0, MAX_TEXT),
    cx: Math.round(line.cx),
    cy: Math.round(line.cy),
    size: Math.round(clamp(line.size, 6, 600)),
    weight: line.weight === 700 ? 700 : 600,
    angle,
    align,
    letter_spacing: letterSpacing,
    font:
      FONT_KEYS.includes(line.font as FontKey) || isCustomFontKey(line.font)
        ? line.font
        : 'song',
    box: Array.isArray(line.box) ? line.box : [],
    erase: line.erase !== false,
  }
}

/** 这一行是否会覆盖到画布上：替换行或手动新增行 */
export function rendersLine(line: ImageMakerLine): boolean {
  return line.erase || line.box.length === 0
}

/** 仅擦除区域（框选擦除且尚未填入新文字） */
export function isEraseOnlyLine(line: ImageMakerLine): boolean {
  return line.box.length > 0 && line.erase && line.text.trim() === ''
}
