import type { ReactNode } from 'react'
import type { AudioExtractTarget } from '@/types/audioExtract'

/** 统一弹窗里的一个产出面板：状态、卡片摘要、正文与底栏各自独立。 */
export type PanelStage = 'loading' | 'error' | 'empty' | 'progress' | 'ready'

export interface PanelMeta {
  tone: 'idle' | 'has' | 'busy'
  text: string
}

export interface PanelView {
  stage: PanelStage
  /** 三张产出卡上的状态点与文案 */
  meta: PanelMeta
  body: ReactNode
  footer: ReactNode
  /** 首次检查是否已经回来，用来决定默认打开哪张卡 */
  loaded: boolean
  /** 有任务在排队或进行中 */
  busy: boolean
}

export interface MediaOutputsSource {
  /** 字幕接口用的数据目录相对路径（data/… 或 dy/media/… 都可） */
  path: string
  /** 提取音频与提取文字共用的来源标识 */
  target: AudioExtractTarget
  /** 纯音频素材：没有「提取音频」这张卡 */
  audio?: boolean
  title?: string
}
