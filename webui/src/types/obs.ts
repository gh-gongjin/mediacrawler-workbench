export interface ObsSettings {
  enabled: boolean
  host: string
  port: number
  password: string
  auto_import_recordings: boolean
  danmaku_replay_enabled: boolean
  danmaku_replay_threshold: number
  danmaku_replay_keywords: string[]
  danmaku_replay_cooldown_sec: number
}

export interface ObsRecordItem {
  id: string
  kind: 'replay' | 'recording'
  path: string
  title: string
  scene: string
  size: number
  created_at: string
  imported: boolean
}

export interface ObsStatus {
  connected: boolean
  connecting: boolean
  last_error: string
  obs_version: string
  streaming: boolean
  recording: boolean
  replay_buffer_active: boolean
  current_scene: string
  scenes: string[]
  settings: ObsSettings
  recent_records: ObsRecordItem[]
}

export interface ObsLyricsOverlayState {
  playing: boolean
  title: string
  artist: string
  current_time: number
  line_text: string
  line_trans: string
  line_roma: string
  next_text: string
  updated_at?: number
}
