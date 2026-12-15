export interface ImageMakerModelFile {
  name: string
  downloaded: boolean
  bytes: number
}

export interface ImageMakerDownloadState {
  status: string
  error: string
  /** 当前下载的文件名 */
  file: string
  file_index: number
  file_total: number
  /** 当前文件已下 / 总字节（total 在拿到 Content-Length 之前为 0） */
  done: number
  total: number
  percent: number
  speed_bps: number
  eta_seconds: number
  /** 盘上留有 .part，点下载可以接着下 */
  resumable: boolean
}

export interface ImageMakerInpaintStatus {
  ready: boolean
  runtime: boolean
  dir: string
  model: string
  bytes: number
  download: ImageMakerDownloadState
}

export type MattingModelId = 'birefnet' | 'ppmattingv2'

export interface ImageMakerMattingModelStatus {
  ready: boolean
  loaded?: boolean
  model: string
  bytes: number
  download: ImageMakerDownloadState
}

export interface ImageMakerMattingStatus extends ImageMakerInpaintStatus {
  loaded?: boolean
  models?: Record<string, ImageMakerMattingModelStatus>
}

export interface ImageMakerStatus {
  ready: boolean
  runtime: boolean
  dir: string
  models: ImageMakerModelFile[]
  downloaded_bytes: number
  download: ImageMakerDownloadState
  inpaint: ImageMakerInpaintStatus
  matting?: ImageMakerMattingStatus
}

export interface ImageMakerLine {
  id: string
  text: string
  cx: number
  cy: number
  size: number
  color: string
  /** 渐变字下端色；单色字为空 */
  color2?: string | null
  weight: number
  vertical: boolean
  angle?: number
  align?: 'left' | 'center' | 'right'
  letter_spacing?: number
  /** song / kai / xingkai / lishu / hei 或自定义 font... */
  font: string
  /** 金属字描边 */
  stroke: boolean
  /** OCR 四点框；手动新增的行为空 */
  box: number[][]
  /** 是否擦掉这块区域的原文并重画；未替换的行保持原样 */
  erase: boolean
}

export interface ImageMakerItem {
  id: string
  name: string
  width: number
  height: number
  prepared: boolean
  erased: boolean
  matted?: boolean
  matte_model?: MattingModelId
  lines: ImageMakerLine[]
  created_at: string
  updated_at: string
  image_stamp: string
  matte_stamp?: string
  matte_roi?: number[] | null
}

export interface ImageMakerItemsResponse {
  items: ImageMakerItem[]
}

export interface ImageMakerSaveOutputResponse {
  job_id: string
  filename: string
  path: string
}
