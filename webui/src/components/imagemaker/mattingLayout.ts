export type MatteSizePreset =
  | 'original'
  | 'id_1in'
  | 'id_2in'
  | 'id_small2in'
  | 'ratio_1_1'
  | 'ratio_3_4'
  | 'ratio_16_9'
  | 'ratio_9_16'

export interface MattePresetDef {
  id: MatteSizePreset
  labelKey: string
  spec?: string
  width?: number
  height?: number
  ratio?: readonly [number, number]
}

export const MATTE_SIZE_PRESETS: readonly MattePresetDef[] = [
  { id: 'original', labelKey: 'mattingSizeOriginal' },
  { id: 'id_1in', labelKey: 'mattingSize1In', spec: '295×413', width: 295, height: 413 },
  { id: 'id_2in', labelKey: 'mattingSize2In', spec: '413×579', width: 413, height: 579 },
  { id: 'id_small2in', labelKey: 'mattingSizeSmall2In', spec: '390×567', width: 390, height: 567 },
  { id: 'ratio_1_1', labelKey: 'mattingSize1_1', spec: '1:1', ratio: [1, 1] },
  { id: 'ratio_3_4', labelKey: 'mattingSize3_4', spec: '3:4', ratio: [3, 4] },
  { id: 'ratio_16_9', labelKey: 'mattingSize16_9', spec: '16:9', ratio: [16, 9] },
  { id: 'ratio_9_16', labelKey: 'mattingSize9_16', spec: '9:16', ratio: [9, 16] },
]

export function computeOutputDimensions(
  srcW: number,
  srcH: number,
  preset: MatteSizePreset,
): { width: number; height: number } {
  if (!srcW || !srcH) return { width: 0, height: 0 }
  const def = MATTE_SIZE_PRESETS.find((p) => p.id === preset)
  if (!def || def.id === 'original') return { width: srcW, height: srcH }
  if (def.width && def.height) return { width: def.width, height: def.height }
  if (def.ratio) {
    const [rw, rh] = def.ratio
    const targetAspect = rw / rh
    const srcAspect = srcW / srcH
    if (srcAspect > targetAspect) {
      const h = srcH
      const w = Math.max(1, Math.round(h * targetAspect))
      return { width: w, height: h }
    }
    const w = srcW
    const h = Math.max(1, Math.round(w / targetAspect))
    return { width: w, height: h }
  }
  return { width: srcW, height: srcH }
}

export function computeForegroundRect(
  srcW: number,
  srcH: number,
  outW: number,
  outH: number,
  subjectScale = 1,
  offsetX = 0,
  offsetY = 0,
): { x: number; y: number; width: number; height: number } {
  if (!srcW || !srcH || !outW || !outH) {
    return { x: 0, y: 0, width: outW, height: outH }
  }
  const coverScale = Math.max(outW / srcW, outH / srcH) * subjectScale
  const width = srcW * coverScale
  const height = srcH * coverScale
  const x = (outW - width) / 2 + offsetX * outW
  const y = (outH - height) / 2 + offsetY * outH
  return { x, y, width, height }
}
