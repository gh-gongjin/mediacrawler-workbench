export type SummaryStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
export type SummaryState = 'done' | 'running' | 'failed' | 'none'

export interface SummaryTask {
  id: string
  ref: string
  title: string
  filename: string
  status: SummaryStatus
  stage: string
  progress: number
  duration: number
  model: string
  provider: string
  error: string | null
  /** 失败归类：models 表示模型服务未配置，whisper 表示语音模型未下载 */
  detail?: string
  created_at: string
  finished_at: string | null
}

export interface SummaryTasksResponse {
  tasks: SummaryTask[]
}

export interface SummaryLookupItem {
  state: SummaryState
  task_id?: string | null
  progress: number
  error?: string | null
  detail?: string
  title: string
  created_at: string
  overview: string
}

export type SummaryLookupMap = Record<string, SummaryLookupItem>

export interface SummaryLookupResponse {
  items: SummaryLookupMap
}

export interface SummaryPoint {
  start: number
  title: string
  detail: string
}

export interface SummaryQuote {
  text: string
  start: number
}

export interface SummaryTranscriptCue {
  start: number
  text: string
}

export interface SummaryResult {
  ref: string
  title: string
  model: string
  provider: string
  created_at: string
  duration: number
  transcript_source: 'subtitle' | 'whisper' | ''
  transcript_file: string
  overview: string
  points: SummaryPoint[]
  keywords: string[]
  quote: SummaryQuote | null
  transcript: SummaryTranscriptCue[]
  /** 长视频分段失败数：>0 表示结果由其余分段生成 */
  partial_chunks?: number
}
