export type AudioExtractFormat = 'm4a' | 'mp3' | 'wav'
export type AudioExtractStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'canceled'
export type AudioExtractSourceKind = 'download' | 'material'
export type AudioExtractMode = 'copy' | 'transcode'

export interface AudioExtractTarget {
  source_kind: AudioExtractSourceKind
  source_ref: string
}

export interface AudioTrack {
  index: number
  codec: string
  channels: number
  sample_rate: number
  bit_rate: number
  language: string
  title: string
  default: boolean
}

export interface AudioOutput {
  task_id: string
  /** 数据目录内的相对路径（data/...），素材库按同一口径收录 */
  path: string
  name: string
  format: AudioExtractFormat
  size: number
  mode: AudioExtractMode
}

export interface AudioExtractTask {
  id: string
  source_kind: AudioExtractSourceKind
  source_ref: string
  title: string
  filename: string
  format: AudioExtractFormat
  track_index: number
  codec: string
  mode: AudioExtractMode
  status: AudioExtractStatus
  stage: string
  progress: number
  duration: number
  source_size: number
  output_path: string
  output_name: string
  output_size: number | null
  error: string | null
  created_at: string
  finished_at: string | null
}

export interface AudioExtractInspect {
  source_kind: AudioExtractSourceKind
  source_ref: string
  title: string
  filename: string
  duration: number
  size: number
  tracks: AudioTrack[]
  outputs: AudioOutput[]
  task: AudioExtractTask | null
}

export interface AudioExtractTasksResponse {
  tasks: AudioExtractTask[]
}
