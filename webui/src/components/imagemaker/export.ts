import type { ImageMakerLine } from '@/types/imageMaker'
import { fontStack, rendersLine, strokeColor } from './utils'

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('image load failed'))
    image.src = url
  })
}

interface Painter {
  ctx: CanvasRenderingContext2D
  fill: string | CanvasGradient
  stroke: boolean
  size: number
  color: string
}

function drawGlyph(painter: Painter, text: string, x: number, y: number) {
  const { ctx } = painter
  if (painter.stroke) {
    ctx.strokeStyle = strokeColor(painter.color)
    ctx.lineWidth = Math.max(1, painter.size * 0.035)
    ctx.strokeText(text, x, y)
  }
  ctx.fillStyle = painter.fill
  ctx.fillText(text, x, y)
}

function verticalMetrics(text: string, size: number) {
  const step = size * 1.12
  return { step, height: text.length * step }
}

const MAX_EXPORT_PIXELS = 64_000_000

function drawSpacedText(
  painter: Painter,
  text: string,
  cx: number,
  cy: number,
  align: CanvasTextAlign,
  spacing: number,
) {
  const { ctx } = painter
  if (!spacing) {
    ctx.textAlign = align
    drawGlyph(painter, text, cx, cy)
    return
  }
  const chars = Array.from(text)
  const widths = chars.map((ch) => ctx.measureText(ch).width)
  const totalWidth =
    widths.reduce((acc, w) => acc + w, 0) + spacing * Math.max(0, chars.length - 1)
  let x = align === 'left' ? cx : align === 'right' ? cx - totalWidth : cx - totalWidth / 2
  ctx.textAlign = 'left'
  for (let i = 0; i < chars.length; i += 1) {
    drawGlyph(painter, chars[i], x, cy)
    x += widths[i] + spacing
  }
}

export interface ExportOptions {
  scale?: 1 | 2
  format?: 'png' | 'jpeg'
  download?: boolean
}

/**
 * 渲染导出：等待随包及自定义字体就绪，支持 1x/2x（超大分辨率自动降倍防 OOM）、
 * PNG/JPG 格式、斜排角度（angle）、对齐锚点（align）与字间距（letter_spacing）。
 */
export async function exportItemImage(
  url: string,
  width: number,
  height: number,
  lines: ImageMakerLine[],
  filename: string,
  options: ExportOptions = {},
): Promise<{ width: number; height: number; blob: Blob; scale: 1 | 2; format: 'png' | 'jpeg' }> {
  await (document.fonts?.ready ?? Promise.resolve())
  const image = await loadImage(url)
  const requestedScale: 1 | 2 = options.scale === 1 ? 1 : 2
  const scale: 1 | 2 =
    requestedScale === 2 && width * 2 * height * 2 > MAX_EXPORT_PIXELS ? 1 : requestedScale
  const format: 'png' | 'jpeg' = options.format === 'jpeg' ? 'jpeg' : 'png'
  const canvas = document.createElement('canvas')
  canvas.width = width * scale
  canvas.height = height * scale
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('canvas unavailable')
  ctx.scale(scale, scale)
  ctx.drawImage(image, 0, 0, width, height)
  ctx.shadowColor = 'rgba(0,0,0,0.28)'
  ctx.textBaseline = 'middle'
  for (const line of lines) {
    if (!rendersLine(line) || !line.text.trim()) continue
    const align: CanvasTextAlign =
      line.align === 'left' || line.align === 'right' ? line.align : 'center'
    const spacing = Number(line.letter_spacing ?? 0)
    const angleRad = ((Number(line.angle ?? 0) || 0) * Math.PI) / 180
    ctx.save()
    ctx.translate(line.cx, line.cy)
    if (angleRad) ctx.rotate(angleRad)
    ctx.font = `${line.weight || 600} ${line.size}px ${fontStack(line.font)}`
    const metrics = line.vertical
      ? verticalMetrics(line.text, line.size)
      : { step: 0, height: line.size * 1.1 }
    const halfHeight = metrics.height / 2
    let fill: string | CanvasGradient = line.color
    if (line.color2 && line.color2 !== line.color) {
      const gradient = ctx.createLinearGradient(0, -halfHeight, 0, halfHeight)
      gradient.addColorStop(0, line.color)
      gradient.addColorStop(1, line.color2)
      fill = gradient
    }
    ctx.shadowBlur = line.size * 0.05
    ctx.shadowOffsetY = line.size * 0.035
    const painter: Painter = {
      ctx,
      fill,
      stroke: line.stroke,
      size: line.size,
      color: line.color,
    }
    if (line.vertical) {
      ctx.textAlign = 'center'
      const step = line.size * 1.12 + spacing * 0.5
      const start = -(line.text.length * step) / 2 + step / 2
      const chars = Array.from(line.text)
      for (let index = 0; index < chars.length; index += 1) {
        drawGlyph(painter, chars[index], 0, start + index * step)
      }
    } else {
      drawSpacedText(painter, line.text, 0, 0, align, spacing)
    }
    ctx.restore()
  }
  ctx.shadowBlur = 0
  ctx.shadowOffsetY = 0
  const mime = format === 'jpeg' ? 'image/jpeg' : 'image/png'
  const blob = await new Promise<Blob | null>((resolve) =>
    canvas.toBlob(resolve, mime, format === 'jpeg' ? 0.94 : undefined),
  )
  if (!blob) throw new Error('canvas toBlob failed')
  if (options.download !== false) {
    const anchor = document.createElement('a')
    const href = URL.createObjectURL(blob)
    anchor.href = href
    anchor.download = `${filename || '图片制作'}.${format === 'jpeg' ? 'jpg' : 'png'}`
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(href), 5000)
  }
  return { width: canvas.width, height: canvas.height, blob, scale, format }
}

export async function exportItemPng(
  url: string,
  width: number,
  height: number,
  lines: ImageMakerLine[],
  filename: string,
): Promise<{ width: number; height: number }> {
  const result = await exportItemImage(url, width, height, lines, filename, {
    scale: 2,
    format: 'png',
    download: true,
  })
  return { width: result.width, height: result.height }
}

export async function copyPngToClipboard(blob: Blob): Promise<void> {
  if (typeof ClipboardItem === 'undefined' || !navigator.clipboard?.write) {
    throw new Error('clipboard_unsupported')
  }
  let pngBlob = blob
  if (pngBlob.type !== 'image/png') {
    const url = URL.createObjectURL(blob)
    try {
      const img = await loadImage(url)
      const canvas = document.createElement('canvas')
      canvas.width = img.width
      canvas.height = img.height
      const ctx = canvas.getContext('2d')
      if (!ctx) throw new Error('canvas unavailable')
      ctx.drawImage(img, 0, 0)
      const converted = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'))
      if (!converted) throw new Error('canvas toBlob failed')
      pngBlob = converted
    } finally {
      URL.revokeObjectURL(url)
    }
  }
  await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngBlob })])
}
