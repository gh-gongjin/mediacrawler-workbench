import { create } from 'zustand'
import type {
  PublishWorkDuration,
  PublishWorkRatio,
} from '@/types/publish'

export type PublishView = 'works' | 'records'

/** 待发布列表的筛选状态：只有画幅、时长和「有字幕」，没有平台来源 */
export interface PublishWorkFilter {
  ratio: PublishWorkRatio | 'all'
  duration: PublishWorkDuration | 'all'
  subtitled: boolean
  /** 把已发布过的成品也列进来（默认只看待发布） */
  includePublished: boolean
}

export interface PublishDraft {
  title: string
  desc: string
  topics: string
  transcode: boolean
  subtitle: boolean
  scheduleEnabled?: boolean
  scheduledAt?: string
}

/**
 * 「填入发布」的交接单：高光页把要发的作品和现成物料放这里，发布页消费一次。
 *
 * 不直接跳路由再拼参数，是因为目标作品要先被列表加载出来才选得中——交给发布页
 * 在数据到位后自己定位，找不到就翻页找。
 */
export interface PublishHandoff {
  /** 待发布作品 ID；素材库等能直接拿到 ID 的入口传，下载/记录详情可只传 workPath */
  workId?: string
  /** 本地视频路径，发布页按 path 兜底定位（会自动去掉 data/ 前缀） */
  workPath?: string
  title?: string
  desc?: string
  topics?: string
  /** 高光页的平台码，发布页按映射表预选对应发布平台 */
  platform?: string
  /** 素材库直接点「发布」时连已发布过的作品也列出来，保证一定能定位到 */
  includePublished?: boolean
}

const EMPTY_FILTER: PublishWorkFilter = {
  ratio: 'all',
  duration: 'all',
  subtitled: false,
  includePublished: false,
}

interface PublishState {
  view: PublishView
  filter: PublishWorkFilter
  keyword: string
  currentId: string
  consent: boolean
  recordFilter: string
  drafts: Record<string, PublishDraft>
  handoff: PublishHandoff | null
  setView: (view: PublishView) => void
  setFilter: (patch: Partial<PublishWorkFilter>) => void
  setKeyword: (keyword: string) => void
  setCurrentId: (id: string) => void
  setConsent: (consent: boolean) => void
  setRecordFilter: (filter: string) => void
  initDraft: (id: string, draft: PublishDraft) => void
  updateDraft: (id: string, patch: Partial<PublishDraft>) => void
  handoffTo: (payload: PublishHandoff) => void
  consumeHandoff: () => void
}

// 切走页签再回来，筛选、选中项和填了一半的作品信息都还在
export const usePublishStore = create<PublishState>((set) => ({
  view: 'works',
  filter: EMPTY_FILTER,
  keyword: '',
  currentId: '',
  consent: false,
  recordFilter: 'all',
  drafts: {},
  handoff: null,
  setView: (view) => set({ view }),
  setFilter: (patch) => set((state) => ({ filter: { ...state.filter, ...patch } })),
  setKeyword: (keyword) => set({ keyword }),
  setCurrentId: (currentId) => set({ currentId }),
  setConsent: (consent) => set({ consent }),
  setRecordFilter: (recordFilter) => set({ recordFilter }),
  initDraft: (id, draft) =>
    set((state) => (state.drafts[id] ? state : { drafts: { ...state.drafts, [id]: draft } })),
  updateDraft: (id, patch) =>
    set((state) => ({
      drafts: {
        ...state.drafts,
        [id]: { ...(state.drafts[id] as PublishDraft), ...patch },
      },
    })),
  // 交接单总是覆盖上一条：用户最后点的那次才算数
  handoffTo: (payload) =>
    set({
      handoff: payload,
      view: 'works',
      filter: {
        ...EMPTY_FILTER,
        includePublished: Boolean(payload.includePublished),
      },
      keyword: '',
    }),
  consumeHandoff: () => set({ handoff: null }),
}))
