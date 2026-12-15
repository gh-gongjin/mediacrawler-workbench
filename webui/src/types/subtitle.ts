export type SubtitleStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
export type SubtitleTarget = 'en' | 'ko' | 'ja' | 'zh'
export type SubtitleLang = 'zh' | 'en' | 'ko' | 'ja'
export type SubtitleModelSize = 'small' | 'medium' | 'large-v3'

export interface SubtitleTask {
  id: string
  source_ref: string
  title: string
  filename: string
  target: SubtitleTarget
  keep_source: boolean
  /** 只出英文的快速模式：单遍翻译、不保留原文 */
  fast?: boolean
  /** 翻译走设置页配置的大模型；关闭时用本地离线模型 */
  high_quality?: boolean
  model: SubtitleModelSize
  status: SubtitleStatus
  stage: string
  progress: number
  duration: number
  outputs: string[]
  error: string | null
  created_at: string
  finished_at: string | null
}

export interface SubtitleBurnTask {
  id: string
  source_ref: string
  title: string
  filename: string
  langs: SubtitleLang[]
  status: SubtitleStatus
  progress: number
  duration: number
  output_path: string
  output_name: string
  output_bytes: number
  error: string | null
  created_at: string
  finished_at: string | null
}

export interface SubtitleBurnOutput {
  /** 数据目录相对路径，可直接拼 /api/data/media 下载 */
  path: string
  filename: string
  langs: SubtitleLang[]
  bytes: number
  created_at: string
}

export interface SubtitleStatusResponse {
  path: string
  duration: number
  has_en: boolean
  has_zh: boolean
  has_ko: boolean
  has_ja: boolean
  models_dir: string
  model_ready: boolean
  translate_model_ready: boolean
  task: SubtitleTask | null
  burns: SubtitleBurnOutput[]
  burn_task: SubtitleBurnTask | null
}

export interface SubtitleModelFile {
  ready: boolean
  /** SenseVoice 专用：权重齐了但推理组件没装时也是 false，实际会退回 Whisper */
  runtime?: boolean
  bytes: number
  expected_bytes: number
  size?: SubtitleModelSize
}

export type SubtitleModelTarget = 'whisper' | 'translate' | 'sense_voice' | 'all'

export interface SubtitleModelTier {
  size: SubtitleModelSize
  ready: boolean
  bytes: number
  expected_bytes: number
}

export interface SubtitleModelDownload {
  status: 'idle' | 'downloading' | 'completed' | 'failed'
  target: string
  model: SubtitleModelSize | null
  progress: number
  bytes: number
  expected_bytes: number
  error: string | null
  finished_at: string | null
}

export interface SubtitleModelsResponse {
  models_dir: string
  /** cuda 表示识别与翻译走显卡，cpu 表示本机 CUDA 运行库不齐、已回退 */
  device: 'cuda' | 'cpu'
  whisper: SubtitleModelFile
  whisper_tiers: SubtitleModelTier[]
  translate: SubtitleModelFile
  sense_voice: SubtitleModelFile
  download: SubtitleModelDownload
}

export interface SubtitleTasksResponse {
  tasks: SubtitleTask[]
}

export interface SubtitleFileResponse {
  path: string
  lang: SubtitleLang
  content: string
}

export interface PlatformSubtitleItem {
  lang: SubtitleLang
  status: 'saved' | 'exists' | 'missing'
  filename: string
  /** 平台自动生成（非手动上传）的字幕 */
  auto: boolean
  bytes: number
}

export interface PlatformSubtitleResponse {
  items: PlatformSubtitleItem[]
  /** HTTP 429 只提示、不自动重试 */
  rate_limited: boolean
  error: string
}
