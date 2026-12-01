import { useEffect } from 'react'
import { videoComposeApi } from '@/lib/api'
import type { VideoComposeWatermark } from '@/types/videoCompose'

export interface WatermarkFrame {
  left: number
  top: number
  width: number
  height: number
}

/** 与 @font-face 对应的水印字体；和后端随包字体是同一份 */
export const WATERMARK_FONT_FAMILY = "'Watermark Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', sans-serif"

/** 内置字体 id → CSS 字体栈；行楷/隶书与本机图片制作的字体栈保持一致 */
const WATERMARK_FONT_STACKS: Record<string, string> = {
  hei: WATERMARK_FONT_FAMILY,
  song: "'Watermark Noto Serif SC', 'Songti SC', 'STSong', 'SimSun', serif",
  kai: "'Watermark LXGW WenKai', 'Kaiti SC', 'STKaiti', 'KaiTi', serif",
  xingkai: "'Xingkai SC', 'STXingkai', '华文行楷', 'Kaiti SC', serif",
  lishu: "'Libian SC', 'STLiti', 'LiSu', '隶书', serif",
}

const customFontFamilies = new Set<string>()

/** 字体的 CSS 字体栈：导入字体用 FontFace 注册族的名字，加载完成前落到黑体 */
export function watermarkFontFamily(font?: string | null): string {
  const key = (font || 'hei').trim() || 'hei'
  return WATERMARK_FONT_STACKS[key] ?? `'WatermarkCustom-${key}', ${WATERMARK_FONT_FAMILY}`
}

/** 导入字体按需加载一次：后端同一份文件，预览和成片逐字一致 */
export function loadCustomWatermarkFont(fontId?: string | null): void {
  const key = (fontId || '').trim()
  if (!key || WATERMARK_FONT_STACKS[key] || customFontFamilies.has(key)) return
  if (typeof FontFace === 'undefined') return
  customFontFamilies.add(key)
  const face = new FontFace(
    `WatermarkCustom-${key}`,
    `url(${videoComposeApi.watermarkFontUrl(key)})`,
  )
  face
    .load()
    .then((loaded) => {
      document.fonts.add(loaded)
    })
    .catch(() => {
      // 字体被删或网络失败时保持黑体回退，不打断预览
      customFontFamilies.delete(key)
    })
}

/** #rrggbb → 亮度（0–255），与后端描边反差判定同一公式 */
export function watermarkLuminance(color: string): number {
  const raw = (color || '').replace('#', '')
  if (raw.length !== 6) return 255
  const red = parseInt(raw.slice(0, 2), 16)
  const green = parseInt(raw.slice(2, 4), 16)
  const blue = parseInt(raw.slice(4, 6), 16)
  if ([red, green, blue].some((value) => Number.isNaN(value))) return 255
  return Math.round((red * 299 + green * 587 + blue * 114) / 1000)
}

/** 描边色：深色字配白边、浅色字配黑边，任何底色上都看得清 */
export function watermarkStrokeColor(color: string): string {
  return watermarkLuminance(color) < 150 ? 'rgba(255,255,255,.55)' : 'rgba(0,0,0,.55)'
}

/** 描边用四周方向的文字阴影近似；宽度约字号的 7%，与后端 stroke=size/14 对齐 */
export function watermarkTextShadow(color: string, stroke: boolean): string {
  if (!stroke) return 'none'
  const edge = watermarkStrokeColor(color)
  return [
    `-0.055em 0 0 ${edge}`,
    `0.055em 0 0 ${edge}`,
    `0 0.055em 0 ${edge}`,
    `0 -0.055em 0 ${edge}`,
    `-0.04em -0.04em 0 ${edge}`,
    `0.04em -0.04em 0 ${edge}`,
    `-0.04em 0.04em 0 ${edge}`,
    `0.04em 0.04em 0 ${edge}`,
  ].join(', ')
}

/** 完整显示时视频的真实画面区域：在容器内按宽高比居中等比缩放，两侧留黑边 */
export function containFrame(box: WatermarkFrame, aspect: number): WatermarkFrame {
  if (!(aspect > 0) || box.width <= 0 || box.height <= 0) return box
  const boxAspect = box.width / box.height
  const width = boxAspect > aspect ? box.height * aspect : box.width
  const height = boxAspect > aspect ? box.height : box.width / aspect
  return {
    left: box.left + (box.width - width) / 2,
    top: box.top + (box.height - height) / 2,
    width,
    height,
  }
}

interface WatermarkStampProps {
  /** 视频真实画面区域；水印贴在这里，而不是整个容器 */
  frame: WatermarkFrame
  watermark: VideoComposeWatermark
  /** 图片水印的宽高比（宽/高），按最大边等比缩放 */
  aspect?: number
}

/** 水印内容块（不含定位）：图标按最大边等于字号缩放，文字按字号/字重/颜色/描边渲染 */
export function WatermarkContent({
  watermark,
  stampSize,
  opacity = watermark.opacity / 100,
}: {
  watermark: VideoComposeWatermark
  stampSize: number
  opacity?: number
}) {
  const gap = Math.max(2, Math.round(stampSize * 0.25))
  const text = watermark.text.trim()

  useEffect(() => {
    if (watermark.type === 'text') loadCustomWatermarkFont(watermark.font)
  }, [watermark.type, watermark.font])

  return (
    <span
      className="flex items-center"
      style={{
        flexDirection: watermark.icon_layout === 'top' ? 'column' : 'row',
        gap,
        maxWidth: '94%',
      }}
    >
      {watermark.icon_id && (
        <img
          src={videoComposeApi.watermarkImageUrl(watermark.icon_id)}
          alt=""
          style={{
            maxWidth: stampSize,
            maxHeight: stampSize,
            width: 'auto',
            height: 'auto',
            objectFit: 'contain',
            opacity,
          }}
        />
      )}
      {text && (
        <span
          className="overflow-hidden whitespace-nowrap"
          style={{
            fontFamily: watermarkFontFamily(watermark.font),
            fontWeight: watermark.weight === 'bold' ? 700 : 400,
            fontSize: stampSize,
            lineHeight: 1,
            color: watermark.color,
            textShadow: watermarkTextShadow(watermark.color, watermark.stroke),
            opacity,
          }}
        >
          {text}
        </span>
      )}
    </span>
  )
}

/** 水印叠层：字号/图片按画面短边百分比换算、贴边 2%，与后端成片渲染同一套规则 */
export function WatermarkStamp({ frame, watermark, aspect }: WatermarkStampProps) {
  const frameShort = Math.max(1, Math.min(frame.width, frame.height))
  const stampSize = Math.max(6, Math.round((frameShort * watermark.size) / 100))
  const stampPad = Math.max(2, Math.round(frameShort * 0.02))
  const isImage = watermark.type === 'image'
  const imageAspect = aspect && aspect > 0 ? aspect : 1
  const imageBox =
    imageAspect >= 1
      ? { width: stampSize, height: Math.max(2, Math.round(stampSize / imageAspect)) }
      : { width: Math.max(2, Math.round(stampSize * imageAspect)), height: stampSize }

  return (
    <div
      className="pointer-events-none absolute flex"
      data-testid="compose-watermark"
      style={{
        ...frame,
        padding: stampPad,
        alignItems:
          watermark.position[0] === 't'
            ? 'flex-start'
            : watermark.position[0] === 'm'
              ? 'center'
              : 'flex-end',
        justifyContent:
          watermark.position[1] === 'l'
            ? 'flex-start'
            : watermark.position[1] === 'c'
              ? 'center'
              : 'flex-end',
      }}
    >
      {isImage ? (
        <img
          src={videoComposeApi.watermarkImageUrl(watermark.image_id)}
          alt=""
          className="rounded-[2px]"
          style={{ ...imageBox, opacity: watermark.opacity / 100 }}
        />
      ) : (
        <WatermarkContent watermark={watermark} stampSize={stampSize} />
      )}
    </div>
  )
}
