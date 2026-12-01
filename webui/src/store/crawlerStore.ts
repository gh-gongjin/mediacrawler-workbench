import { create } from 'zustand'
import { readLocal, removeLocal, writeLocal } from '@/lib/storage'
import { PLATFORM_CODES, supportsSearch } from '@/lib/platforms'
import { configApi, type PlatformRunOptionsRecord } from '@/lib/api'
import type { LogEntry, CrawlerConfig, CrawlerProgress, HeadlessMode } from '@/types/crawler'

export interface PlatformRunState {
  status: CrawlerState['status']
  crawlerType: string | null
  startedAt: string | null
  progress: CrawlerProgress | null
}

function emptyRunState(): PlatformRunState {
  return { status: 'idle', crawlerType: null, startedAt: null, progress: null }
}

interface CrawlerState {
  status: 'idle' | 'running' | 'stopping' | 'error'
  platform: string | null
  crawlerType: string | null
  startedAt: string | null
  progress: CrawlerProgress | null
  startError: string | null

  // 跨平台并发：每个平台一份运行状态；status/platform/progress 等顶层字段
  // 始终是「当前选中平台」的投影，老组件按现状读取即可。
  runs: Record<string, PlatformRunState>

  logs: LogEntry[]
  clearedAfterLogId: number | null

  config: CrawlerConfig
  platformInputs: Record<string, PlatformInputs>

  applyRunState: (platform: string, patch: Partial<PlatformRunState>) => void
  setStatus: (status: CrawlerState['status']) => void
  setRunningInfo: (platform: string | null, crawlerType: string | null, startedAt: string | null) => void
  setProgress: (progress: CrawlerProgress | null) => void
  setStartError: (message: string | null) => void
  addLog: (log: LogEntry) => void
  setLogs: (logs: LogEntry[]) => void
  clearLogs: () => void
  restoreLogs: () => void
  updateConfig: (config: Partial<CrawlerConfig>) => void
  setPlatformOptions: (platform: string, patch: PlatformOptionsPatch) => void
  hydratePlatformOptions: (optionsMap: Record<string, PlatformRunOptionsRecord>) => void
  switchPlatform: (platform: string) => void
  reset: () => void
}

export interface PlatformInputs {
  keywords: string
  specified_ids: string
  creator_ids: string
  cookies: string
  login_type?: string
  // 该平台上次选中的账号槽（空串 = 平台默认账号）
  account_id?: string
  // 运行选项按平台各存一份（设置页里改，切平台随投影切回）
  headless?: HeadlessMode
  start_page?: number
  save_option?: string
}

/** 运行选项补丁：平台设置页按平台写入 */
export type PlatformOptionsPatch = Partial<
  Pick<
    PlatformInputs,
    'login_type' | 'headless' | 'start_page' | 'save_option' | 'account_id'
  >
>

const CLEARED_LOG_ID_KEY = 'cleared_log_id'

// 账号选择按平台各存一份：账号 ID 是平台内的，跨平台混用没有意义；
// 刷新后仍沿用上次选的账号，避免悄悄回落到默认账号。
const ACCOUNT_IDS_KEY = 'crawl_account_ids'

function readAccountIds(): Record<string, string> {
  const raw = readLocal(ACCOUNT_IDS_KEY)
  if (!raw) return {}
  try {
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return {}
    return Object.fromEntries(
      Object.entries(parsed).filter(
        ([platform, accountId]) =>
          typeof platform === 'string' && typeof accountId === 'string',
      ),
    ) as Record<string, string>
  } catch {
    return {}
  }
}

function rememberAccount(platform: string, accountId: string): void {
  const map = readAccountIds()
  if (accountId) {
    map[platform] = accountId
  } else {
    delete map[platform]
  }
  writeLocal(ACCOUNT_IDS_KEY, JSON.stringify(map))
}

// 运行选项持久化：本会话里改过的平台不再被 hydration 覆盖
const dirtyPlatforms = new Set<string>()
const persistTimers = new Map<string, ReturnType<typeof setTimeout>>()

/** 防抖 600ms 把某平台的运行选项存到后端（best-effort，失败不打扰用户） */
function queuePersistPlatformOptions(platform: string) {
  dirtyPlatforms.add(platform)
  const timer = persistTimers.get(platform)
  if (timer) clearTimeout(timer)
  persistTimers.set(
    platform,
    setTimeout(() => {
      persistTimers.delete(platform)
      const saved = useCrawlerStore.getState().platformInputs[platform]
      if (!saved) return
      const options: PlatformRunOptionsRecord = {
        login_type: saved.login_type,
        headless: saved.headless,
        start_page: saved.start_page,
        save_option: saved.save_option,
      }
      configApi.savePlatformRunOptions(platform, options).catch(() => {
        // 保存失败静默：下一次改动会再试，本地 store 里的值仍然生效
      })
    }, 600),
  )
}

function getClearedLogIdFromStorage(): number | null {
  const stored = readLocal(CLEARED_LOG_ID_KEY)
  if (stored === null) return null
  const value = parseInt(stored, 10)
  return isNaN(value) ? null : value
}

function saveClearedLogIdToStorage(id: number | null): void {
  if (id === null) {
    removeLocal(CLEARED_LOG_ID_KEY)
  } else {
    writeLocal(CLEARED_LOG_ID_KEY, id.toString())
  }
}

/** 任一平台在跑（含停止中）就算忙——顶栏/侧栏的全局「采集中」标记用 */
export function selectAnyCrawlRunning(state: CrawlerState): boolean {
  if (state.status === 'running' || state.status === 'stopping') return true
  return Object.values(state.runs).some(
    (run) => run.status === 'running' || run.status === 'stopping',
  )
}

/**
 * 运行态签名：平台开始 / 结束 / 重试 / 切换时才变，进度更新不会变。
 * 任务列表与数据汇总据此事件驱动刷新，替代无脑高频轮询。
 */
export function selectRunStateSignature(state: CrawlerState): string {
  const runs = Object.entries(state.runs)
    .map(([platform, run]) => `${platform}:${run.status}:${run.startedAt ?? ''}`)
    .sort()
    .join('|')
  return `${state.status}:${state.startedAt ?? ''}|${runs}`
}

/**
 * 某平台当前生效的运行选项：优先取该平台在设置页保存的值；
 * 没存过且恰好是当前平台时取 config；都没存过则用默认值。
 * 供收藏页等「代平台发起」的启动路径合并配置用。
 */
export function getPlatformRunOptions(platform: string): {
  headless: HeadlessMode
  start_page: number
  save_option: string
} {
  const state = useCrawlerStore.getState()
  const saved = state.platformInputs[platform]
  const isCurrent = state.config.platform === platform
  const cfg = state.config
  return {
    headless: 'auto',
    start_page:
      saved?.start_page ?? (isCurrent ? cfg.start_page : defaultConfig.start_page),
    save_option:
      saved?.save_option ?? (isCurrent ? cfg.save_option : defaultConfig.save_option),
  }
}

// 平台选择是「用户最近一次用过的那一个」：刷新后回到上次待的地方，
// 没有记录（或记录里是个已经不存在的平台）时回到默认平台。
const LAST_PLATFORM_KEY = 'crawl_last_platform'
const DEFAULT_PLATFORM = 'dy'

function readLastPlatform(): string {
  const saved = readLocal(LAST_PLATFORM_KEY)
  if (saved && (PLATFORM_CODES as readonly string[]).includes(saved)) return saved
  return DEFAULT_PLATFORM
}

function rememberPlatform(platform: string): void {
  if ((PLATFORM_CODES as readonly string[]).includes(platform)) {
    writeLocal(LAST_PLATFORM_KEY, platform)
  }
}

const defaultConfig: CrawlerConfig = {
  // 抖音是默认落在的平台：它是平台列表里的第一个，也是这个产品最早跑通的采集链路。
  // 以前这里写死 xhs（上游 MediaCrawler 的历史默认值），刷新后总落在小红书那一格，
  // 和界面上把抖音排在第一的次序对不上。
  platform: DEFAULT_PLATFORM,
  login_type: 'qrcode',
  crawler_type: 'search',
  keywords: '',
  specified_ids: '',
  creator_ids: '',
  account_id: '',
  creator_scope: 'latest',
  creator_since_date: '',
  start_page: 1,
  enable_comments: true,
  enable_sub_comments: false,
  enable_media: true,
  subtitle_langs: '',
  save_option: 'jsonl',
  cookies: '',
  headless: 'auto',
  max_notes_count: null,
  max_comments_count: null,
}

export const useCrawlerStore = create<CrawlerState>((set, get) => ({
  status: 'idle',
  platform: null,
  crawlerType: null,
  startedAt: null,
  progress: null,
  startError: null,
  runs: {},
  logs: [],
  clearedAfterLogId: getClearedLogIdFromStorage(),
  config: {
    ...defaultConfig,
    platform: readLastPlatform(),
    account_id: readAccountIds()[readLastPlatform()] ?? '',
  },
  platformInputs: {},

  applyRunState: (platform, patch) => {
    const key = platform || get().config.platform
    set((state) => {
      const prev = state.runs[key] ?? emptyRunState()
      const next: PlatformRunState = { ...prev, ...patch }
      const mirrored = state.config.platform === key
      const updates: Partial<CrawlerState> = {
        runs: { ...state.runs, [key]: next },
      }
      if (mirrored) {
        updates.status = next.status
        updates.crawlerType = next.crawlerType
        updates.startedAt = next.startedAt
        updates.progress = next.progress
      }
      // 新一轮采集开始时清掉「已清空日志」的水位线，保证新日志可见
      if (next.status === 'running' && state.clearedAfterLogId !== null) {
        updates.clearedAfterLogId = null
        saveClearedLogIdToStorage(null)
      }
      return updates
    })
  },

  setStatus: (status) => {
    get().applyRunState(get().config.platform, { status })
  },

  setRunningInfo: (platform, crawlerType, startedAt) => {
    get().applyRunState(platform ?? get().config.platform, {
      crawlerType,
      startedAt,
    })
  },

  setProgress: (progress) => {
    get().applyRunState(get().config.platform, { progress })
  },

  setStartError: (message) => {
    set({ startError: message })
  },

  addLog: (log) => {
    const { clearedAfterLogId, logs } = get()
    if (clearedAfterLogId !== null && log.id <= clearedAfterLogId) {
      return
    }
    if (logs.length > 0 && logs[logs.length - 1].id === log.id) {
      return
    }
    if (logs.some((existing) => existing.id === log.id)) {
      return
    }
    set((state) => ({
      logs: [...state.logs.slice(-499), log],
    }))
  },

  setLogs: (logs) => {
    const { clearedAfterLogId } = get()
    const filteredLogs = clearedAfterLogId !== null
      ? logs.filter((log) => log.id > clearedAfterLogId)
      : logs
    set({ logs: filteredLogs })
  },

  clearLogs: () => {
    const { logs } = get()
    const maxLogId = logs.length > 0 ? Math.max(...logs.map((log) => log.id)) : 0
    set({ logs: [], clearedAfterLogId: maxLogId })
    saveClearedLogIdToStorage(maxLogId)
  },

  restoreLogs: () => {
    set({ clearedAfterLogId: null })
    saveClearedLogIdToStorage(null)
  },

  updateConfig: (config) =>
    set((state) => ({
      config: { ...state.config, ...config },
    })),

  // 运行选项按平台写入：存进该平台的 inputs；恰好是当前平台时同步进 config
  setPlatformOptions: (platform, patch) => {
    set((state) => {
      const prev = state.platformInputs[platform]
      const saved: PlatformInputs = {
        keywords: prev?.keywords ?? '',
        specified_ids: prev?.specified_ids ?? '',
        creator_ids: prev?.creator_ids ?? '',
        cookies: prev?.cookies ?? '',
        login_type: prev?.login_type,
        account_id: prev?.account_id,
        headless: prev?.headless,
        start_page: prev?.start_page,
        save_option: prev?.save_option,
        ...patch,
      }
      const isCurrent = state.config.platform === platform
      return {
        platformInputs: { ...state.platformInputs, [platform]: saved },
        ...(isCurrent
          ? {
              config: {
                ...state.config,
                ...(patch.login_type !== undefined ? { login_type: patch.login_type } : {}),
                ...(patch.account_id !== undefined ? { account_id: patch.account_id } : {}),
                ...(patch.headless !== undefined ? { headless: patch.headless } : {}),
                ...(patch.start_page !== undefined ? { start_page: patch.start_page } : {}),
                ...(patch.save_option !== undefined ? { save_option: patch.save_option } : {}),
              },
            }
          : {}),
      }
    })
    if (patch.account_id !== undefined) {
      rememberAccount(platform, patch.account_id)
    }
    queuePersistPlatformOptions(platform)
  },

  // 启动时把后端存档灌进各平台的 inputs；本会话已改过的平台不动
  hydratePlatformOptions: (optionsMap) => {
    const state = get()
    const updates: Record<string, PlatformInputs> = {}
    for (const [platform, options] of Object.entries(optionsMap ?? {})) {
      if (!options || typeof options !== 'object') continue
      if (dirtyPlatforms.has(platform)) continue
      updates[platform] = {
        ...state.platformInputs[platform],
        ...(options.login_type !== undefined ? { login_type: options.login_type } : {}),
        ...(options.headless !== undefined ? { headless: options.headless as HeadlessMode } : {}),
        ...(options.start_page !== undefined ? { start_page: options.start_page } : {}),
        ...(options.save_option !== undefined ? { save_option: options.save_option } : {}),
      }
    }
    if (Object.keys(updates).length === 0) return
    set((prev) => {
      const hydrated = updates[prev.config.platform]
      return {
        platformInputs: { ...prev.platformInputs, ...updates },
        ...(hydrated
          ? {
              config: {
                ...prev.config,
                ...(hydrated.login_type !== undefined
                  ? { login_type: hydrated.login_type }
                  : {}),
                ...(hydrated.headless !== undefined ? { headless: hydrated.headless } : {}),
                ...(hydrated.start_page !== undefined
                  ? { start_page: hydrated.start_page }
                  : {}),
                ...(hydrated.save_option !== undefined
                  ? { save_option: hydrated.save_option }
                  : {}),
              },
            }
          : {}),
      }
    })
  },

  switchPlatform: (platform) => {
    set((state) => {
      const { config, platformInputs } = state
      if (config.platform === platform) return state
      const saved = platformInputs[platform]
      const runState = state.runs[platform] ?? emptyRunState()
      return {
        platformInputs: {
          ...platformInputs,
          [config.platform]: {
            ...platformInputs[config.platform],
            keywords: config.keywords,
            specified_ids: config.specified_ids,
            creator_ids: config.creator_ids,
            cookies: config.cookies,
            account_id: config.account_id,
            headless: config.headless,
            start_page: config.start_page,
            save_option: config.save_option,
          },
        },
        config: {
          ...config,
          platform,
          keywords: saved?.keywords ?? '',
          specified_ids: saved?.specified_ids ?? '',
          creator_ids: saved?.creator_ids ?? '',
          cookies: saved?.cookies ?? '',
          account_id: saved?.account_id ?? readAccountIds()[platform] ?? '',
          login_type: saved?.login_type ?? config.login_type,
          headless: saved?.headless ?? defaultConfig.headless,
          start_page: saved?.start_page ?? defaultConfig.start_page,
          save_option: saved?.save_option ?? defaultConfig.save_option,
          // 切到不支持搜索的平台时不能留在搜索档，否则界面会停在一个后端拒绝的档位
          crawler_type: supportsSearch(platform) ? config.crawler_type : 'creator',
        },
        // 顶层状态切到新平台的投影
        status: runState.status,
        crawlerType: runState.crawlerType,
        startedAt: runState.startedAt,
        progress: runState.progress,
      }
    })
    // 记住这次选的平台，刷新后回到这里而不是回到写死的默认平台
    rememberPlatform(platform)
  },

  reset: () =>
    set({
      status: 'idle',
      platform: null,
      crawlerType: null,
      startedAt: null,
      progress: null,
      startError: null,
    }),
}))
