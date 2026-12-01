export interface RunValidation {
  message: string
  targetId: string
}

export interface RunEstimate {
  ready: boolean
  contents: number
  comments: number
  commentsEnabled: boolean
  breakdown: string
  pendingReason: string
  repliesNote: boolean
  overshoot: boolean
  unlimited?: boolean
}

export interface TaskInfo {
  platform: string
  mode: string
  queries: string[]
  count: number
  resume?: 'newer' | 'older' | null
}

export type Tone = 'neutral' | 'live' | 'warn' | 'good' | 'bad'
export type RunStage = 'idle' | 'live' | 'done'
