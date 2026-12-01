export type TextExtractStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
export type TextExtractSourceKind = 'download' | 'material'
/** subtitle：复用源文件旁已有字幕；whisper：现场跑语音识别 */
export type TextExtractOrigin = 'subtitle' | 'whisper'

export interface TextExtractTarget {
  source_kind: TextExtractSourceKind
  source_ref: string
}

export interface TextOutput {
  task_id: string
  /** 数据目录内的相对路径（data/...） */
  path: string
  name: string
  size: number
  char_count: number
  paragraphs: number
  origin: TextExtractOrigin
  subtitle_file: string
  /** 旁挂的 <stem>.校对.txt 存在时为 true */
  polished: boolean
}

export interface TextExtractTask {
  id: string
  source_kind: TextExtractSourceKind
  source_ref: string
  title: string
  filename: string
  status: TextExtractStatus
  stage: string
  progress: number
  duration: number
  source_size: number
  output_path: string
  output_name: string
  output_size: number | null
  char_count: number
  paragraphs: number
  origin: TextExtractOrigin
  subtitle_file: string
  error: string | null
  created_at: string
  finished_at: string | null
}

export interface TextExtractInspect {
  source_kind: TextExtractSourceKind
  source_ref: string
  title: string
  filename: string
  duration: number
  size: number
  has_audio: boolean
  outputs: TextOutput[]
  task: TextExtractTask | null
}

export interface TextExtractTasksResponse {
  tasks: TextExtractTask[]
}

export interface TextExtractFileResponse {
  path: string
  content: string
  char_count: number
  paragraphs: number
  /** 当前读到的是 AI 校对本 */
  polished: boolean
}

export interface TextPolishDiff {
  /** 原文里被替换/删除的片段 */
  before: string
  /** 校对稿里替换/新增的片段 */
  after: string
  /** 改动点前后的原文上下文，各最多 12 字 */
  prefix: string
  suffix: string
}

export interface TextPolishResponse {
  original: string
  content: string
  /** 与原文不同的片段数 */
  changed: number
  /** 逐处差异，长稿最多 60 条 */
  diffs: TextPolishDiff[]
  /** 原文疑似歌词，前端要额外提示「可能改写押韵/生僻字」 */
  lyrics: boolean
  /** 校验未通过、保留原文的段数 */
  skipped: number
  provider: string
  model: string
}

export interface MediaOutputsSummary {
  audio: number
  text: number
  subtitles: number
  /** 语音合成成品：按输出文件去重，文件还在磁盘上才算 */
  tts: number
}
