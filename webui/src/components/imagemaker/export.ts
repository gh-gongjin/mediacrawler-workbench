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

/**
 * 按 2 倍导出：底图原样画满，只叠替换行。
 * 渐变字按行框上下取色画线性渐变，描边用主色压暗，与页面预览一致。
 */
export async function exportItemPng(
  url: string,
  width: number,
  height: number,
  lines: ImageMakerLine[],
  filename: string,
): Promise<{ width: number; height: number }> {
  const image = await loadImage(url)
  const scale = 2
  const canvas = document.createElement('canvas')
  canvas.width = width * scale
  canvas.height = height * scale
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('canvas unavailable')
  ctx.scale(scale, scale)
  ctx.drawImage(image, 0, 0, width, height)
  ctx.shadowColor = 'rgba(0,0,0,0.28)'
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  for (const line of lines) {
    if (!rendersLine(line) || !line.text.trim()) continue
    ctx.font = `${line.weight || 600} ${line.size}px ${fontStack(line.font)}`
    const metrics = line.vertical
      ? verticalMetrics(line.text, line.size)
      : { step: 0, height: line.size * 1.1 }
    const halfHeight = metrics.height / 2
    let fill: string | CanvasGradient = line.color
    if (line.color2 && line.color2 !== line.color) {
      const gradient = ctx.createLinearGradient(
        line.cx,
        line.cy - halfHeight,
        line.cx,
        line.cy + halfHeight,
      )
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
      const start = line.cy - halfHeight + metrics.step / 2
      for (let index = 0; index < line.text.length; index += 1) {
        drawGlyph(painter, line.text[index], line.cx, start + index * metrics.step)
      }
    } else {
      drawGlyph(painter, line.text, line.cx, line.cy)
    }
  }
  ctx.shadowBlur = 0
  ctx.shadowOffsetY = 0
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'))
  if (!blob) throw new Error('canvas toBlob failed')
  const anchor = document.createElement('a')
  const href = URL.createObjectURL(blob)
  anchor.href = href
  anchor.download = `${filename || '图片制作'}.png`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(href), 5000)
  return { width: canvas.width, height: canvas.height }
}
