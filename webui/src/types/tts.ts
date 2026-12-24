export type TtsTaskStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
export type TtsFormat = 'wav' | 'mp3'
export type TtsRuntimeVariant = 'cpu' | 'cuda'
export type TtsDownloadStatus = 'idle' | 'downloading' | 'completed' | 'failed'

export interface TtsDownload {
  status: TtsDownloadStatus
  progress: number
  bytes: number
  expected_bytes: number
  message: string
  error: string | null
  started_at: string | null
  finished_at: string | null
}

export interface TtsRuntimeStatus {
  ready: boolean
  variant: TtsRuntimeVariant | null
  python: string
  version: string
  /** 例如「CUDA · GTX 1660 · fp32」 */
  device: string
  installed_at: string | null
  download: TtsDownload
}

export interface TtsModelsStatus {
  ready: boolean
  bytes: number
  expected_bytes: number
  missing: string[]
  download: TtsDownload
}

export interface TtsGpu {
  cuda: boolean
  name: string
  total_mb: number
  free_mb: number
}

/** 参考音频质检；issues 是问题码，文案在前端翻译 */
export interface TtsVoiceQuality {
  score: number
  level: 'good' | 'fair' | 'poor'
  duration: number
  sample_rate: number
  channels: number
  peak_dbfs: number
  clip_ratio: number
  silence_ratio: number
  /** 没有停顿就量不出噪声底，此时为 null */
  snr_db: number | null
  issues: string[]
}

export interface TtsVoice {
  id: string
  name: string
  duration: number
  prompt_text: string
  /** 数据目录内的相对路径（data/voices/…/ref.wav） */
  ref_path: string
  source: string
  created_at: string
  tags?: string[]
  default_speed?: number
  default_instruct?: string
  has_original?: boolean
  quality?: TtsVoiceQuality | null
}

export interface TtsVoiceClipSuggestion {
  start: number
  duration: number
  score: number
  level: 'good' | 'fair' | 'poor'
  silence_ratio: number
  snr_db: number | null
}

export interface TtsDialogueLine {
  voice_id: string
  text: string
  speed?: number
  instruct?: string
}

export interface TtsDialoguePayload {
  lines: TtsDialogueLine[]
  format?: TtsFormat
  title?: string
}

export interface TtsTask {
  id: string
  status: TtsTaskStatus
  stage: string
  progress: number
  text_preview: string
  voice_id: string
  voice_name: string
  format: TtsFormat
  speed: number
  /** 语气指令；引擎不支持时为空 */
  instruct?: string
  sentence_total: number
  sentence_done: number
  current_sentence: string
  output_path: string
  output_name: string
  output_size: number | null
  duration: number
  source_kind: 'download' | 'material' | null
  source_ref: string | null
  title: string
  error: string | null
  created_at: string
  finished_at: string | null
}

export interface TtsStatusResponse {
  runtime: TtsRuntimeStatus
  models: TtsModelsStatus
  gpu: TtsGpu
  models_dir: string
  runtimes_dir: string
  voices: TtsVoice[]
  task: TtsTask | null
  active_task: TtsTask | null
  /** 引擎是否支持语气指令；null 表示还没探测出来 */
  instruct?: boolean | null
  active_provider?: string
  external_ready?: boolean
  engines?: TtsProviderMeta[]
  openai_api_path?: string
}

export interface TtsProviderMeta {
  id: string
  name: string
  category: 'local' | 'free' | 'custom' | 'cloud' | string
  description: string
  configured?: boolean
}

export interface TtsEdgeVoice {
  id: string
  name: string
  lang: string
}

export interface TtsProvidersResponse {
  active_provider: string
  providers_config: Record<string, Record<string, string>>
  providers: TtsProviderMeta[]
  edge_voices: TtsEdgeVoice[]
}

export interface TtsProviderUpdatePayload {
  active_provider?: string
  providers?: Record<string, Record<string, string>>
}

export interface TtsProviderTestPayload {
  provider_id?: string
  config?: Record<string, string>
  text?: string
  speed?: number
}

export interface TtsGeneratePayload {
  text: string
  voice_id: string
  speed?: number
  /** 语气指令，例如「用轻快的语气说」 */
  instruct?: string
  format?: TtsFormat
  source_kind?: 'download' | 'material' | null
  source_ref?: string | null
  title?: string
}

export interface TtsVoiceCreatePayload {
  name: string
  /** 素材库内的相对路径（data/…） */
  path: string
  prompt_text?: string
  start?: number
  duration?: number
}

export interface TtsVoicePreview {
  voice_id: string
  text: string
  duration: number
}

/** 参考音频的峰值柱（已归一 0–1），画波形用 */
export interface TtsVoiceWaveform {
  voice_id: string
  duration: number
  peaks: number[]
}

/** 合成试听的实时进度；合成期间轮询 */
export interface TtsVoicePreviewProgress {
  voice_id: string
  stage: 'idle' | 'loading' | 'synthesizing' | 'merging' | 'done' | 'failed'
  done: number
  total: number
  percent: number
  error: string | null
}

export interface TtsTasksResponse {
  tasks: TtsTask[]
}

/** 同一个成品文件的其它尝试：失败、取消或旧版本 */
export interface TtsOutputAttempt {
  task_id: string
  status: TtsTaskStatus
  created_at: string
  duration: number
  size: number
  error: string | null
}

/** 某个素材已落盘的合成成品；按输出文件去重 */
export interface TtsOutput {
  task_id: string
  name: string
  path: string
  size: number
  duration: number
  format: TtsFormat
  voice_id: string
  voice_name: string
  title: string
  created_at: string
  finished_at: string | null
  versions: number
  history: TtsOutputAttempt[]
}

export interface TtsOutputsResponse {
  outputs: TtsOutput[]
  active_task: TtsTask | null
}

export interface TtsSegment {
  index: number
  text: string
  seconds: number
  size: number
}

export interface TtsSegmentsResponse {
  segments: TtsSegment[]
}

export interface TtsSegmentRegeneratePayload {
  text: string
}

/** 发音词典条目；voice_id 为空是全局，否则只对该音色生效 */
export interface TtsPronunciation {
  id: string
  from: string
  to: string
  voice_id: string
  enabled: boolean
  created_at: string
}

export interface TtsPronunciationPayload {
  from: string
  to: string
  voice_id?: string
  enabled?: boolean
}

export interface TtsPronunciationHit {
  from: string
  to: string
  count: number
}

/** dry-run 结果：替换后的文本与每条命中次数，不产生任务 */
export interface TtsPronunciationTest {
  text: string
  result: string
  hits: TtsPronunciationHit[]
}

export interface TtsPronunciationsResponse {
  entries: TtsPronunciation[]
}

export interface TtsVoiceDesignPreset {
  id: string
  label: string
  description: string
  gender: 'male' | 'female' | 'child' | 'auto'
  age: 'child' | 'young' | 'mature' | 'elder' | 'auto'
  pitch_shift: number
  speed: number
  sample_text: string
}

export interface TtsVoiceDesignPreviewPayload {
  description: string
  sample_text?: string
  gender?: string
  age?: string
  pitch_shift?: number
  speed?: number
}

export interface TtsVoiceDesignPreview {
  preview_id: string
  description: string
  sample_text: string
  base_voice_id: string
  duration: number
  audio_url: string
  profile: {
    lang: string
    gender: string
    age: string
    pitch_shift: number
    speed: number
    eq_preset: string
    instruct: string
  }
}

export interface TtsVoiceDesignSavePayload extends TtsVoiceDesignPreviewPayload {
  name: string
  preview_id?: string
}

export interface TtsVideoDubPayload {
  media_path: string
  voice_id: string
  target_lang?: string
  keep_bgm?: boolean
  original_volume?: number
  speed?: number
  title?: string
}

export interface TtsVideoDubTask {
  id: string
  title: string
  media_path: string
  voice_id: string
  target_lang: string
  keep_bgm: boolean
  original_volume: number
  speed: number
  status: 'queued' | 'processing' | 'completed' | 'failed'
  stage: string
  progress: number
  transcript: string
  translated_text: string
  output_path: string
  tts_task_id: string
  error: string | null
  created_at: string
  finished_at: string | null
}
