import type { ImageMakerLine } from '@/types/imageMaker'

/**
 * 可选的字体栈：海报类图片以宋/楷/行楷/隶书为主，黑体用于现代排版。
 * 只挑各系统自带的字体，不随包分发字体文件，缺字时由后面的栈顶替。
 */
export const FONT_STACKS = {
  song: '"Noto Serif SC","Source Han Serif SC","Songti SC","STZhongsong","SimSun",serif',
  kai: '"Kaiti SC","STKaiti","KaiTi","楷体",serif',
  xingkai: '"Xingkai SC","STXingkai","华文行楷","Kaiti SC",serif',
  lishu: '"Libian SC","STLiti","LiSu","隶书",serif',
  hei: '"PingFang SC","Microsoft YaHei","Noto Sans SC","Source Han Sans SC",sans-serif',
} as const

export type FontKey = keyof typeof FONT_STACKS

export const FONT_KEYS = Object.keys(FONT_STACKS) as FontKey[]

export function fontStack(key?: string | null): string {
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
    font: 'song',
    stroke: false,
    box: [],
    erase: true,
  }
}

export function normalizeLine(line: ImageMakerLine): ImageMakerLine {
  return {
    ...line,
    text: line.text.slice(0, MAX_TEXT),
    cx: Math.round(line.cx),
    cy: Math.round(line.cy),
    size: Math.round(clamp(line.size, 6, 600)),
    weight: line.weight === 700 ? 700 : 600,
    font: FONT_KEYS.includes(line.font as FontKey) ? line.font : 'song',
    box: Array.isArray(line.box) ? line.box : [],
    erase: line.erase !== false,
  }
}

/** 这一行是否会覆盖到画布上：替换行或手动新增行 */
export function rendersLine(line: ImageMakerLine): boolean {
  return line.erase || line.box.length === 0
}
