import axios from 'axios'
import { getPrivateAccessToken, isPrivateApiUrl } from './privateAccess'
import type {
  EbookAiAskResponse,
  EbookAiSummaryResponse,
  EbookBilingualExportJob,
  EbookBookmark,
  EbookDownloadTask,
  EbookItem,
  EbookListResponse,
  EbookSearchResponse,
  EbookTranslateCapabilities,
  EbookTranslateEngine,
  EbookTranslateResponse,
  OpdsBrowseResponse,
  OpdsSource,
} from '@/types/ebook'
import type {
  CrawlerConfig,
  CrawlerStatus,
  CrawlRun,
  LogEntry,
  DataFile,
  DataRun,
  DataSummary,
  NoteRecord,
  CommentRecord,
  RecordKind,
  RecordListResponse,
  RecordSort,
  Platform,
  ConfigOption,
  CreatorFavorite,
  CreatorPostsResult,
  CollectedCreatorPostsResult,
  CreatorResolveResult,
  ContentFavorite,
  ContentCreatorResolve,
  AccountHealthItem,
  AggregateSearchPreviewResult,
  AutoTrackingState,
  AutoTrackingSettings,
  RadarRule,
} from '@/types/crawler'
import type {
  KBAddCreatorPayload,
  KBAnalysis,
  KBCardResponse,
  KBCreator,
  KBIdeaRef,
  KBOverview,
  KBPlatform,
  KBPoolItem,
  KBScope,
  KBSearchCandidate,
  KBWorkList,
  KBWorkQuery,
  PoolStatus,
} from '@/types/knowledge'
import type { HotListResponse } from '@/types/discover'
import type {
  YtInsightsStatus,
  YtOverview,
  YtReport,
  YtRetention,
  YtSyncRequest,
  YtSyncResult,
} from '@/types/youtubeInsights'
import type {
  DownloadQueueResponse,
  DownloadSettings,
  DownloadSettingsResponse,
  LinkDownloadGroup,
  LinkDownloadGroupsResponse,
  LinkDownloadJob,
  LinkDownloadJobsResponse,
  LinkParseResult,
  WatermarkInspect,
  WatermarkLamaStatus,
  WatermarkQuality,
  WatermarkRegion,
  WatermarkSourceKind,
  WatermarkTarget,
  WatermarkTask,
} from '@/types/download'
import type {
  AudioExtractFormat,
  AudioExtractInspect,
  AudioExtractTarget,
  AudioExtractTask,
  AudioExtractTasksResponse,
} from '@/types/audioExtract'
import type {
  MediaOutputsSummary,
  TextExtractFileResponse,
  TextExtractInspect,
  TextExtractTarget,
  TextExtractTask,
  TextExtractTasksResponse,
  TextPolishResponse,
} from '@/types/textExtract'
import type {
  PanChildrenResponse,
  PanDownloadResponse,
  PanDriveFilesResponse,
  PanHistoryResponse,
  PanProviderListResponse,
  PanSettings,
  PanShareResult,
  PanSubscriptionEntry,
} from '@/types/pan'
import type {
  VideoSiteDownloadsResult,
  VideoSiteDownloadTask,
  VideoSiteEpisodesResult,
  VideoSitePlatform,
  VideoSiteQualityId,
  VideoSiteResolveLinkResult,
  VideoSiteSearchAllResult,
  VideoSiteSearchResult,
  VideoSiteWatchlistCheckResponse,
  VideoSiteWatchlistItem,
  VideoSiteWatchlistResponse,
} from '@/types/videoSite'
import type { PlatformAuthEntry, ScanLoginSession } from '@/types/platformAuth'
import type { ObsLyricsOverlayState, ObsSettings, ObsStatus } from '@/types/obs'
import type {
  MusicCategoryPlaylistsResult,
  MusicCollection,
  MusicCollectionPatch,
  MusicCollectionsResult,
  MusicJob,
  MusicPlaylistCategoriesResult,
  MusicToplistsResult,
  MusicLibraryResult,
  MusicLibraryDeleteResult,
  MusicLoginState,
  MusicLyricsDocument,
  MusicLyricsResult,
  MusicPlatformId,
  MusicPlatformInfo,
  MusicPreviewInfo,
  MusicQualityOption,
  MusicResolveResult,
  MusicSearchResult,
  MusicSettings,
  MusicSubscription,
  MusicSwitchResult,
  MusicTrack,
} from '@/types/music'
import type {
  MaterialActionResult,
  MaterialCoverRefresh,
  MaterialCreatorResolve,
  MaterialListResponse,
  MaterialQuery,
  NoteDetail,
  DuplicatesScanResponse,
  LibraryCollection,
} from '@/types/library'
import type {
  PlatformSubtitleResponse,
  SubtitleBurnTask,
  SubtitleFileResponse,
  SubtitleLang,
  SubtitleModelsResponse,
  SubtitleModelSize,
  SubtitleModelTarget,
  SubtitleStatusResponse,
  SubtitleTarget,
  SubtitleTask,
  SubtitleTasksResponse,
} from '@/types/subtitle'
import type {
  SummaryLookupResponse,
  SummaryResult,
  SummaryTask,
  SummaryTasksResponse,
} from '@/types/summary'
import type {
  ModelSettings,
  ModelSettingsTestResponse,
  ModelSettingsUpdate,
} from '@/types/modelSettings'
import type {
  ContentBatchSaveResponse,
  ContentDiscoverResponse,
  ContentExtractResult,
  ContentRecentResponse,
  ContentSaveResult,
  ContentSavedDetail,
} from '@/types/download'
import type {
  LiveDanmakuDensity,
  LiveM3uChannel,
  LivePatrolSnapshot,
  LiveCategoryItem,
  LivePlatformsResponse,
  LiveProbePatrolSnapshot,
  LiveRecommendItem,
  LiveRoom,
  LiveRoomQualities,
  LiveRoomSearchResponse,
  LiveRoomsResponse,
  LiveSession,
  LiveSessionsResponse,
  LiveSettings,
  LiveSettingsResponse,
  LiveStartSessionResponse,
} from '@/types/live'

import type {
  NotificationListResponse,
  NotificationReadResult,
} from '@/types/notification'
import type {
  TtsDialoguePayload,
  TtsGeneratePayload,
  TtsOutputsResponse,
  TtsSegmentsResponse,
  TtsStatusResponse,
  TtsTask,
  TtsTasksResponse,
  TtsRuntimeVariant,
  TtsVoice,
  TtsVoiceClipSuggestion,
  TtsVoiceCreatePayload,
  TtsVoicePreview,
  TtsVoicePreviewProgress,
  TtsVoiceQuality,
  TtsVoiceWaveform,
  TtsPronunciation,
  TtsPronunciationPayload,
  TtsPronunciationTest,
  TtsPronunciationsResponse,
  TtsProviderTestPayload,
  TtsProviderUpdatePayload,
  TtsProvidersResponse,
  TtsVideoDubPayload,
  TtsVideoDubTask,
  TtsVoiceDesignPreset,
  TtsVoiceDesignPreview,
  TtsVoiceDesignPreviewPayload,
  TtsVoiceDesignSavePayload,
} from '@/types/tts'
import type {
  ImageMakerItem,
  ImageMakerItemsResponse,
  ImageMakerLine,
  ImageMakerSaveOutputResponse,
  ImageMakerStatus,
} from '@/types/imageMaker'
import type {
  VideoComposeBgmUpload,
  VideoComposeClipItem,
  VideoComposeClipKind,
  VideoComposeClipListResponse,
  VideoComposeFolderList,
  VideoComposeImportResponse,
  VideoComposeSeriesResponse,
  VideoComposeSettings,
  VideoComposeStartPayload,
  VideoComposeTask,
  VideoComposeTasksResponse,
  VideoComposeWatermarkFontList,
  VideoComposeWatermarkFontUpload,
  VideoComposeWatermarkImage,
} from '@/types/videoCompose'
import type {
  HighlightAutoBundle,
  HighlightAutoJob,
  HighlightAutoJobsResponse,
  HighlightAutoPreview,
  HighlightOutputsResponse,
  HighlightPlatformsResponse,
  HighlightPreset,
  HighlightRecord,
  HighlightRenderTask,
  HighlightRenderTasksResponse,
  HighlightSourcesResponse,
  HighlightSourceSeriesResponse,
  HighlightSubStyle,
  HighlightTask,
  HighlightTasksResponse,
} from '@/types/highlights'
import type {
  OAuthStartResponse,
  OAuthStatusResponse,
  PublishAuthStatusResponse,
  PublishPlatformListResponse,
  PublishTask,
  PublishTaskCreate,
  PublishTaskCreateResponse,
  PublishTaskDeleteResponse,
  PublishTaskListResponse,
  PublishTitleSuggestResponse,
  PublishWorkListResponse,
  PublishWorksParams,
  StudioStatusResponse,
} from '@/types/publish'

// 浏览器里走同源 /api；桌面壳或独立部署可用 VITE_API_BASE 指向完整地址
export const API_BASE = import.meta.env.VITE_API_BASE || '/api'

export type ClientRuntimeMode =
  | 'web_standalone'
  | 'macos_sidecar'
  | 'windows_sidecar'
  | 'ios_companion'

export function detectClientRuntimeMode(): ClientRuntimeMode {
  if (typeof window !== 'undefined') {
    const w = window as unknown as {
      __TAURI_INTERNALS__?: unknown
      __MWB_DESKTOP_HOST__?: unknown
      webkit?: { messageHandlers?: unknown }
    }
    if (w.__TAURI_INTERNALS__ || w.__MWB_DESKTOP_HOST__) {
      return 'macos_sidecar'
    }
    // Electron 壳默认 UA 带 Electron/x.y，按平台区分桌面端身份
    if (typeof navigator !== 'undefined' && /Electron\//.test(navigator.userAgent)) {
      return /Windows/i.test(navigator.userAgent) ? 'windows_sidecar' : 'macos_sidecar'
    }
  }
  return 'web_standalone'
}

const api = axios.create({
  baseURL: API_BASE,
  timeout: 30000,
  headers: {
    'Content-Type': 'application/json',
    'X-MWB-Client-Mode': detectClientRuntimeMode(),
  },
})

api.interceptors.request.use((config) => {
  const token = getPrivateAccessToken()
  if (token && isPrivateApiUrl(String(config.url || ''))) {
    if (config.headers && typeof (config.headers as { set?: unknown }).set === 'function') {
      ;(config.headers as { set: (key: string, value: string) => void }).set(
        'X-MWB-Private-Token',
        token,
      )
    } else {
      config.headers = {
        ...(config.headers as Record<string, string> | undefined),
        'X-MWB-Private-Token': token,
      } as unknown as typeof config.headers
    }
  }
  return config
})

api.interceptors.response.use(
  (res) => res,
  (error) => {
    const status = error?.response?.status
    const detail = error?.response?.data?.detail
    if (status === 428 || (detail && typeof detail === 'object' && detail.code === 'CHROME_BROWSER_REQUIRED')) {
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('mwb:chrome-required', { detail }))
      }
    }
    return Promise.reject(error)
  },
)

export type { CrawlerConfig, CrawlerStatus, LogEntry, DataFile }

export interface FilePreviewResponse {
  data: Record<string, unknown>[]
  total: number
  columns?: string[]
}

export const discoverApi = {
  getHot: (platform: string, limit = 50) =>
    api.get<HotListResponse>('/discover/hot', { params: { platform, limit } }),
}

export interface HomefeedPreviewCandidate {
  aweme_id: string
  title: string
  cover: string
  author: string
  liked_count: number
  duration_ms: number
  aweme_type: string
  kind: 'video' | 'gallery'
  url: string
  /** 素材库已有这条作品（可整条已收录过，不再勾选） */
  collected: boolean
}

export interface HomefeedPreviewResult {
  status: string
  platform: string
  run_id: string
  fetched_at: string | null
  running: boolean
  started_at: string | null
  finished_at: string | null
  candidates: HomefeedPreviewCandidate[]
  totals: { fetched: number; collected: number; skipped: number }
  progress: { fetched: number; target: number; skipped: number }
}

export interface SearchPreviewCandidate extends HomefeedPreviewCandidate {
  /** 搜索响应里的签名播放地址，只用于当场试看；过期后播放失败不影响勾选 */
  play_url?: string
}

export interface SearchPreviewResult
  extends Omit<HomefeedPreviewResult, 'candidates'> {
  keywords: string[]
  candidates: SearchPreviewCandidate[]
}

export const crawlerApi = {
  enqueue: (config: CrawlerConfig) => api.post('/crawler/enqueue', config),
  start: (config: CrawlerConfig) => api.post('/crawler/start', config),
  getHomefeedPreview: (platform = 'dy', runId = '') =>
    api.get<HomefeedPreviewResult>('/crawler/homefeed/preview', {
      params: { platform, ...(runId ? { run_id: runId } : {}) },
    }),
  collectHomefeed: (payload: { platform: string; run_id: string; aweme_ids: string[] }) =>
    api.post<{ status: string; run_id: string; count: number; preview_run_id: string }>(
      '/crawler/homefeed/collect',
      payload,
    ),
  getSearchPreview: (platform = 'dy', runId = '') =>
    api.get<SearchPreviewResult>('/crawler/search/preview', {
      params: { platform, ...(runId ? { run_id: runId } : {}) },
    }),
  collectSearch: (payload: {
    platform: string
    run_id: string
    aweme_ids: string[]
    enable_media?: boolean
    enable_comments?: boolean
    enable_sub_comments?: boolean
  }) =>
    api.post<{ status: string; run_id: string; count: number; preview_run_id: string }>(
      '/crawler/search/collect',
      payload,
    ),
  stop: (platform?: string) =>
    api.post('/crawler/stop', null, {
      params: platform ? { platform } : undefined,
    }),
  getStatus: () => api.get<CrawlerStatus>('/crawler/status'),
  getRuns: (limit = 500) => api.get<{ runs: CrawlRun[] }>('/crawler/runs', { params: { limit } }),
  deleteRun: (runId: string) =>
    api.delete<{ status: string; run_id: string }>(`/crawler/runs/${encodeURIComponent(runId)}`),
  retryRun: (runId: string) =>
    api.post<{ status: string; run_id: string; retried_from: string }>(
      `/crawler/runs/${encodeURIComponent(runId)}/retry`,
    ),
  getRunLogs: (runId: string, limit = 500) =>
    api.get<{ run_id: string; logs: LogEntry[] }>(
      `/crawler/runs/${encodeURIComponent(runId)}/logs`,
      { params: { limit } },
    ),
  getLogs: (limit = 100) => api.get<{ logs: LogEntry[] }>('/crawler/logs', { params: { limit } }),
  resolveCreators: (queries: string[], platform = 'dy') =>
    api.post<{ results: CreatorResolveResult[] }>(
      '/crawler/resolve-creators',
      { platform, queries },
      { timeout: 300000 },
    ),
  getCreatorPosts: (platform: string, creatorId: string, cursor = '', limit = 30) =>
    api.post<CreatorPostsResult>(
      '/crawler/creator-posts',
      { platform, creator_id: creatorId, cursor, limit },
      { timeout: 180000 },
    ),
  rememberCreatorAlias: (alias: {
    platform: string
    query: string
    creator_id: string
    nickname?: string
    unique_id?: string
    short_id?: string
  }) => api.post<{ status: string; creator_id: string }>('/crawler/creator-aliases', alias),
  getAccountHealth: (platform?: string) =>
    api.get<{ accounts: AccountHealthItem[] }>('/crawler/account-health', {
      params: platform ? { platform } : undefined,
    }),
  listRadar: () => api.get<{ rules: RadarRule[] }>('/crawler/radar'),
  createRadar: (payload: {
    keyword: string
    platforms: string[]
    interval_hours?: number
    max_notes?: number
    min_likes?: number
    enable_media?: boolean
    enable_comments?: boolean
  }) => api.post<RadarRule>('/crawler/radar', payload),
  updateRadar: (ruleId: string, patch: Partial<RadarRule>) =>
    api.patch<RadarRule>(`/crawler/radar/${encodeURIComponent(ruleId)}`, patch),
  deleteRadar: (ruleId: string) =>
    api.delete<{ status: string; id: string }>(`/crawler/radar/${encodeURIComponent(ruleId)}`),
  runRadar: (ruleId: string) =>
    api.post<{ rule: RadarRule; enqueued: Array<{ platform: string; ok: boolean; error?: string }> }>(
      `/crawler/radar/${encodeURIComponent(ruleId)}/run`,
    ),
  startAggregateSearch: (payload: { platforms: string[]; keywords: string[]; cap?: number }) =>
    api.post<{
      status: string
      keywords: string[]
      runs: Array<{ platform: string; started: boolean; queued: boolean; error: string }>
    }>('/crawler/search-aggregate', payload),
  getAggregateSearchPreview: (platforms: string[]) =>
    api.get<AggregateSearchPreviewResult>('/crawler/search-aggregate/preview', {
      params: { platforms: platforms.join(',') },
    }),
  collectAggregateSearch: (payload: {
    picks: Array<{ platform: string; aweme_ids: string[] }>
    enable_media: boolean
    enable_comments: boolean
  }) => api.post('/crawler/search-aggregate/collect', payload),
}

export interface CreatorFavoriteInput {
  platform: string
  creator_id: string
  nickname?: string
  unique_id?: string
  avatar?: string
  source?: string
  creator_hash?: string
  tags?: string[]
}

export const creatorApi = {
  listFavorites: (platform?: string) =>
    api.get<{ favorites: CreatorFavorite[] }>('/creators/favorites', {
      params: { platform },
    }),
  saveFavorite: (favorite: CreatorFavoriteInput) =>
    api.post<CreatorFavorite>('/creators/favorites', favorite),
  updateFavoriteTags: (platform: string, creatorId: string, tags: string[]) =>
    api.patch<CreatorFavorite>('/creators/favorites/tags', {
      platform,
      creator_id: creatorId,
      tags,
    }),
  rebindFavorite: (payload: {
    platform: string
    old_creator_id: string
    new_creator_id: string
    nickname?: string
    unique_id?: string
    avatar?: string
    source?: string
    creator_hash?: string
  }) => api.post<CreatorFavorite>('/creators/favorites/rebind', payload),
  importFavorites: (platform: string, entries: string[], tags: string[] = []) =>
    api.post<{ saved: number; failed: number; favorites: CreatorFavorite[] }>(
      '/creators/favorites/import',
      { platform, entries, tags },
    ),
  exportFavoritesUrl: (platform?: string, format: 'json' | 'txt' = 'json') => {
    const params = new URLSearchParams({ format })
    if (platform) params.set('platform', platform)
    return `/api/creators/favorites/export?${params.toString()}`
  },
  deleteFavorite: (platform: string, creatorId: string) =>
    api.delete('/creators/favorites', { params: { platform, creator_id: creatorId } }),
  reorderFavorites: (order: { platform: string; creator_id: string }[]) =>
    api.post<{ favorites: CreatorFavorite[] }>('/creators/favorites/reorder', { order }),
  markRead: (platform: string, creatorId: string) =>
    api.post<{ status: string; seen_at: number }>('/creators/favorites/read', {
      platform,
      creator_id: creatorId,
    }),
  collectedPosts: (
    platform: string,
    creatorId: string,
    creatorHash = '',
    page = 1,
    pageSize = 9,
  ) =>
    api.get<CollectedCreatorPostsResult>('/creators/collected', {
      params: {
        platform,
        creator_id: creatorId,
        ...(creatorHash ? { creator_hash: creatorHash } : {}),
        page,
        page_size: pageSize,
      },
    }),
}

export const trackingApi = {
  get: () => api.get<AutoTrackingState>('/tracking'),
  update: (payload: {
    settings: AutoTrackingSettings
    creators: { platform: string; creator_id: string }[]
    /** 'all' 覆盖全部分片；平台码只改该分片；不传保持旧端“只改抖音”语义 */
    platform_scope?: string
  }) => api.put<AutoTrackingState>('/tracking', payload),
}

export const contentFavoriteApi = {
  list: (platform?: string) =>
    api.get<{ favorites: ContentFavorite[]; total: number }>('/contents/favorites', {
      params: { platform },
    }),
  save: (platform: string, noteId: string) =>
    api.post<ContentFavorite>('/contents/favorites', { platform, note_id: noteId }),
  resolveCreator: (platform: string, noteId: string) =>
    api.get<ContentCreatorResolve>('/contents/favorites/creator', {
      params: { platform, note_id: noteId },
      timeout: 180000,
    }),
  collectOnline: (
    platform: string,
    target: string,
    options: { enableComments: boolean; enableSubComments: boolean; maxComments: number | null },
  ) =>
    api.post<ContentFavorite>('/contents/favorites/online', {
      platform,
      target,
      enable_comments: options.enableComments,
      enable_sub_comments: options.enableSubComments,
      ...(options.enableComments && options.maxComments
        ? { max_comments: options.maxComments }
        : {}),
    }),
  remove: (platform: string, noteId: string) =>
    api.delete('/contents/favorites', { params: { platform, note_id: noteId } }),
}

export interface RecordQuery {
  kind: RecordKind
  platform?: string
  q?: string
  run?: string
  note_id?: string
  sort?: RecordSort
  page?: number
  page_size?: number
}

export interface DeleteCounts {
  platform: string
  notes: number
  note_copies: number
  comments: number
  comment_copies: number
  media_files: number
  media_bytes: number
  media_dirs: number
  record_files: number
}

export interface DeletePreview extends DeleteCounts {
  id: string
}

export interface BatchDeletePreview extends DeleteCounts {
  run: string
  kind: 'run' | 'legacy'
  assigned_comments: number
}

export interface DeleteSummary {
  notes: number
  comments: number
  files: number
  media_files: number
  media_bytes: number
}

export interface DeleteResult extends DeleteCounts {
  deleted: DeleteSummary
}

export interface BatchDeleteResult extends BatchDeletePreview {
  deleted: DeleteSummary
}

export const dataApi = {
  getFiles: (platform?: string, fileType?: string) =>
    api.get<{ files: DataFile[] }>('/data/files', { params: { platform, file_type: fileType } }),
  getSummary: () => api.get<DataSummary>('/data/summary'),
  getRuns: () => api.get<{ runs: DataRun[] }>('/data/runs'),
  getRecords: (params: RecordQuery) =>
    api.get<RecordListResponse<NoteRecord | CommentRecord>>('/data/records', { params }),
  getDeletePreview: (platform: string, id: string) =>
    api.get<DeletePreview>('/data/records/delete-preview', { params: { platform, id } }),
  deleteRecord: (platform: string, id: string) =>
    api.post<DeleteResult>('/data/records/delete', { platform, id }),
  getBatchDeletePreview: (run: string) =>
    api.get<BatchDeletePreview>('/data/batches/delete-preview', { params: { run } }),
  deleteBatch: (run: string) => api.post<BatchDeleteResult>('/data/batches/delete', { run }),
  getFileContent: (path: string, limit = 100) =>
    api.get<FilePreviewResponse>('/data/files/' + path, { params: { preview: true, limit } }),
  getStats: () => api.get('/data/stats'),
  getDownloadUrl: (path: string) => `/api/data/download/${path}`,
}

export const libraryApi = {
  getItems: (params: MaterialQuery) =>
    api.get<MaterialListResponse>('/library/items', { params }),
  noteDetail: (platform: string, noteId: string) =>
    api.get<NoteDetail>('/library/note-detail', { params: { platform, note_id: noteId } }),
  reveal: (path: string) =>
    api.post<{ status: string; path: string }>('/library/reveal', { path }),
  remove: (ids: string[]) =>
    api.post<MaterialActionResult>('/library/delete', { ids }, { timeout: 180000 }),
  hide: (ids: string[], hidden: boolean) =>
    api.post<{ changed: number; hidden_total: number }>('/library/hide', { ids, hidden }),
  hiddenIds: () => api.get<{ ids: string[] }>('/library/hidden'),
  queue: (ids: string[]) =>
    api.post<MaterialActionResult>('/library/queue', { ids }),
  // 作品记录里没有平台作者 ID，没收藏过的作者要回平台读一次作品详情
  resolveCreator: (params: { platform: string; note: string; creator_hash?: string; job_id?: string }) =>
    api.get<MaterialCreatorResolve>('/library/creators/resolve', {
      params,
      // 这一步要开浏览器读作品，比普通接口慢得多
      timeout: 120000,
    }),
  // 只重下这一条作品的封面；同样要开浏览器，超时跟创作者反查对齐
  refreshCover: (payload: { platform: string; note_id: string }) =>
    api.post<MaterialCoverRefresh>('/library/refresh-cover', payload, { timeout: 120000 }),
  duplicates: () => api.get<DuplicatesScanResponse>('/library/duplicates', { timeout: 120000 }),
  localImport: (paths: string[], tags: string[] = []) =>
    api.post<{ added: number; skipped: number; errors: string[]; ids: string[] }>(
      '/library/local-import',
      { paths, tags },
    ),
  collections: () => api.get<{ collections: LibraryCollection[] }>('/library/collections'),
  createCollection: (name: string) =>
    api.post<LibraryCollection>('/library/collections', { name }),
  deleteCollection: (colId: string) =>
    api.delete<{ status: string; id: string }>(`/library/collections/${encodeURIComponent(colId)}`),
  updateCollectionItems: (colId: string, ids: string[], action: 'add' | 'remove' = 'add') =>
    api.post<LibraryCollection>(`/library/collections/${encodeURIComponent(colId)}/items`, {
      ids,
      action,
    }),
  autoTag: (ids: string[]) =>
    api.post<{ updated: number; tags: Record<string, string[]> }>('/library/auto-tag', { ids }),
  setTags: (ids: string[], tags: string[]) =>
    api.patch<{ updated: number; tags: Record<string, string[]> }>('/library/tags', { ids, tags }),
  exportZip: (ids: string[]) =>
    api.post<Blob>('/library/export-zip', { ids }, { responseType: 'blob', timeout: 300000 }),
  batchKnowledge: (ids: string[]) =>
    api.post<{ added: number }>('/library/batch-knowledge', { ids }),
}

export const youtubeInsightsApi = {
  status: () => api.get<YtInsightsStatus>('/youtube/insights/status'),
  sync: (payload: YtSyncRequest) =>
    api.post<YtSyncResult>('/youtube/insights/sync', payload, { timeout: 120000 }),
  overview: (days: number) =>
    api.get<YtOverview>('/youtube/insights/overview', { params: { days }, timeout: 60000 }),
  report: (payload: { days: number; locale: string; force?: boolean }) =>
    api.post<YtReport>('/youtube/insights/report', payload, { timeout: 120000 }),
  retention: (videoId: string) =>
    api.get<YtRetention>(
      `/youtube/insights/videos/${encodeURIComponent(videoId)}/retention`,
      { timeout: 60000 },
    ),
}

export const knowledgeApi = {
  creators: () => api.get<KBOverview>('/kb/creators'),
  addCreator: (payload: KBAddCreatorPayload) =>
    api.post<{
      creator: KBCreator
      sync: { started: boolean; fetch: boolean; local_works: number } | null
    }>('/kb/creators', payload),
  searchCreators: (platform: KBPlatform, q: string) =>
    api.post<{ platform: KBPlatform; query: string; candidates: KBSearchCandidate[] }>(
      '/kb/creators/search',
      { platform, q },
      // 抖音昵称搜索要起有头浏览器；遇到人机验证会显示窗口等真人拖滑块（后端最多 5 分钟），
      // 超时必须盖住这段等待，否则用户还在拖滑块、界面已经报失败
      { timeout: 330000 },
    ),
  removeCreator: (platform: KBPlatform, creatorId: string) =>
    api.delete<{ deleted: boolean }>(
      `/kb/creators/${platform}/${encodeURIComponent(creatorId)}`,
    ),
  sync: (
    platform: KBPlatform,
    creatorId: string,
    scope?: KBScope,
    custom?: { days?: number; count?: number },
  ) =>
    api.post<{ started: boolean; fetch: boolean; local_works: number; creator: KBCreator }>(
      `/kb/creators/${platform}/${encodeURIComponent(creatorId)}/sync`,
      {
        scope: scope ?? null,
        custom_days: scope === 'custom' ? custom?.days ?? null : null,
        custom_count: scope === 'custom' ? custom?.count ?? null : null,
      },
    ),
  cancelSync: (platform: KBPlatform, creatorId: string) =>
    api.post<{ cancelled: boolean }>(
      `/kb/creators/${platform}/${encodeURIComponent(creatorId)}/cancel`,
    ),
  works: (platform: KBPlatform, creatorId: string, params: KBWorkQuery = {}) =>
    api.get<KBWorkList>(`/kb/creators/${platform}/${encodeURIComponent(creatorId)}/works`, {
      params,
    }),
  card: (platform: KBPlatform, contentId: string) =>
    api.get<KBCardResponse>(
      `/kb/works/${platform}/${encodeURIComponent(contentId)}/card`,
    ),
  cardMarkdownUrl: (platform: KBPlatform, contentId: string) =>
    `/api/kb/works/${platform}/${encodeURIComponent(contentId)}/card.md`,
  analysis: (platform: KBPlatform, creatorId: string, refresh = false) =>
    api.get<KBAnalysis>(`/kb/creators/${platform}/${encodeURIComponent(creatorId)}/analysis`, {
      params: refresh ? { refresh: true } : undefined,
    }),
  pool: () => api.get<{ items: KBPoolItem[] }>('/kb/pool'),
  addPool: (payload: {
    title: string
    creator?: string
    platform?: string
    score?: number
    refs?: KBIdeaRef[]
    hook?: string
    status?: PoolStatus
  }) => api.post<{ item: KBPoolItem }>('/kb/pool', payload),
  patchPool: (
    poolId: string,
    patch: { status?: PoolStatus; title?: string; hook?: string; score?: number },
  ) => api.patch<{ item: KBPoolItem }>(`/kb/pool/${poolId}`, patch),
  removePool: (poolId: string) => api.delete<{ deleted: boolean }>(`/kb/pool/${poolId}`),
  generateScript: (payload: {
    title: string
    hook?: string
    steps?: string[]
    duration_sec?: number
  }) => api.post<{ script: string }>('/kb/script', payload, { timeout: 120000 }),
}

export const videoComposeApi = {
  clips: (
    source = 'all',
    q?: string,
    limit?: number,
    offset?: number,
    series?: string,
    season?: number,
  ) =>
    api.get<VideoComposeClipListResponse>('/video-compose/clips', {
      params: { source, q: q || undefined, limit, offset, series, season },
    }),
  series: () => api.get<VideoComposeSeriesResponse>('/video-compose/clip-series'),
  watermarkImageUrl: (imageId: string) =>
    `${API_BASE}/video-compose/watermark-images/${encodeURIComponent(imageId)}`,
  uploadWatermarkImage: (file: Blob) =>
    api.post<VideoComposeWatermarkImage>('/video-compose/watermark-images', file, {
      // axios 实例默认 JSON，图片要按二进制原样提交
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      timeout: 60000,
    }),
  uploadBgmAudio: (file: Blob, name: string) =>
    api.post<VideoComposeBgmUpload>('/video-compose/bgm-audio', file, {
      params: { name },
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      timeout: 60000,
    }),
  bgmFromPath: (path: string, name = '') =>
    api.post<VideoComposeBgmUpload>(
      '/video-compose/bgm-from-path',
      { path, name },
      { timeout: 60000 },
    ),
  uploadClipImage: (file: Blob, name: string) =>
    api.post<VideoComposeClipItem>('/video-compose/clip-images', file, {
      params: { name },
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      timeout: 60000,
    }),
  fonts: () => api.get<VideoComposeWatermarkFontList>('/video-compose/watermark-fonts'),
  uploadFont: (file: Blob, name: string) =>
    api.post<VideoComposeWatermarkFontUpload>(
      `/video-compose/watermark-fonts?${new URLSearchParams({ name }).toString()}`,
      file,
      {
        headers: { 'Content-Type': file.type || 'application/octet-stream' },
        timeout: 60000,
      },
    ),
  watermarkFontUrl: (fontId: string) =>
    `${API_BASE}/video-compose/watermark-fonts/${encodeURIComponent(fontId)}/file`,
  clipFileUrl: (kind: VideoComposeClipKind, ref: string) =>
    `${API_BASE}/video-compose/clip-file?${new URLSearchParams({ kind, ref }).toString()}`,
  clipThumbUrl: (kind: VideoComposeClipKind, ref: string) =>
    `${API_BASE}/video-compose/clip-thumb?${new URLSearchParams({ kind, ref }).toString()}`,
  scan: (dir: string) =>
    api.post<VideoComposeImportResponse>(
      '/video-compose/imports/scan',
      { dir },
      { timeout: 120000 },
    ),
  settings: () => api.get<VideoComposeSettings>('/video-compose/settings'),
  saveSettings: (outputDir: string) =>
    api.put<VideoComposeSettings>('/video-compose/settings', { output_dir: outputDir }),
  folders: (path?: string) =>
    api.get<VideoComposeFolderList>('/video-compose/folders', {
      params: path ? { path } : undefined,
    }),
  reveal: (payload: { task_id?: string; dir?: string }) =>
    api.post<{ status: string; path: string }>('/video-compose/reveal', payload),
  tasks: () => api.get<VideoComposeTasksResponse>('/video-compose/tasks'),
  task: (taskId: string) =>
    api.get<VideoComposeTask>(`/video-compose/tasks/${encodeURIComponent(taskId)}`),
  start: (payload: VideoComposeStartPayload) =>
    api.post<VideoComposeTask>('/video-compose/tasks', payload, { timeout: 60000 }),
  cancel: (taskId: string) =>
    api.post<VideoComposeTask>(`/video-compose/tasks/${encodeURIComponent(taskId)}/cancel`),
  remove: (taskId: string) =>
    api.delete(`/video-compose/tasks/${encodeURIComponent(taskId)}`),
  fileUrl: (taskId: string) =>
    `${API_BASE}/video-compose/tasks/${encodeURIComponent(taskId)}/file`,
  thumbUrl: (taskId: string) =>
    `${API_BASE}/video-compose/tasks/${encodeURIComponent(taskId)}/thumb`,
}

export const publishApi = {
  platforms: () => api.get<PublishPlatformListResponse>('/publish/platforms'),
  works: (params: PublishWorksParams, q?: string, limit?: number, offset?: number) =>
    api.get<PublishWorkListResponse>('/publish/works', {
      params: {
        ratio: params.ratio,
        duration: params.duration,
        subtitled: params.subtitled || undefined,
        include_published: params.includePublished || undefined,
        q: q || undefined,
        limit,
        offset,
      },
    }),
  thumbUrl: (ref: string) =>
    `${API_BASE}/publish/works/thumb?${new URLSearchParams({ ref }).toString()}`,
  fileUrl: (ref: string) =>
    `${API_BASE}/publish/works/file?${new URLSearchParams({ ref }).toString()}`,
  suggestTitle: (body: { title: string; description?: string; platform?: string }) =>
    api.post<PublishTitleSuggestResponse>('/publish/title/suggest', body, { timeout: 60000 }),

  // --- M3 发布任务 ---
  tasks: (status = '') =>
    api.get<PublishTaskListResponse>('/publish/tasks', { params: { status } }),
  createTasks: (body: PublishTaskCreate) =>
    api.post<PublishTaskCreateResponse>('/publish/tasks', body),
  retryTask: (id: string) => api.post<PublishTask>(`/publish/tasks/${id}/retry`),
  cancelTask: (id: string) => api.post<PublishTask>(`/publish/tasks/${id}/cancel`),
  deleteTask: (id: string) =>
    api.delete<PublishTaskDeleteResponse>(`/publish/tasks/${encodeURIComponent(id)}`),

  // --- M1 发布授权 ---
  authStatus: () => api.get<PublishAuthStatusResponse>('/publish/auth/status'),
  studioStatus: () =>
    api.get<StudioStatusResponse>('/publish/auth/youtube/studio/status'),
  saveYoutubeClient: (clientId: string, clientSecret: string) =>
    api.post<{ ok: boolean; masked_client_id: string }>('/publish/auth/youtube/client', {
      client_id: clientId,
      client_secret: clientSecret,
    }),
  youtubeSecret: () =>
    api.get<{ client_secret: string }>('/publish/auth/youtube/secret'),
  startYoutubeAuth: () =>
    api.post<OAuthStartResponse>('/publish/auth/youtube/start'),
  youtubeOAuthStatus: () =>
    api.get<OAuthStatusResponse>('/publish/auth/youtube/oauth'),
  revokeYoutube: () =>
    api.post<{ ok: boolean }>('/publish/auth/youtube/revoke'),
  saveBilibiliCookies: (cookies: string) =>
    api.post<{ ok: boolean; authorization: PublishAuthStatusResponse['bilibili'] }>(
      '/publish/auth/bilibili/save',
      { cookies },
    ),
}

export interface WordcloudWordStat {
  word: string
  count: number
  works: number
}

export interface WordcloudStatsResponse {
  words: WordcloudWordStat[]
  total_comments: number
  works: number
  platform_counts: Record<string, number>
  scope: { platform: string; since: string; until: string; include_sub: boolean }
  generated_at: number
}

export interface WordcloudRelatedComment {
  id: string
  platform: string
  content: string
  author: string
  likes: number
  create_time: number | null
  note_id: string
}

export interface WordcloudRelatedResponse {
  total: number
  items: WordcloudRelatedComment[]
}

// 评论词云：只读本地已落盘的评论现算，无 run_id 时按时间范围查全部
export const wordcloudApi = {
  stats: (params: { platform?: string; run_id?: string; since?: string; until?: string; include_sub?: boolean; top?: number }) =>
    api.get<WordcloudStatsResponse>('/wordcloud/stats', { params }),
  related: (params: { word: string; platform?: string; run_id?: string; since?: string; until?: string; include_sub?: boolean; limit?: number }) =>
    api.get<WordcloudRelatedResponse>('/wordcloud/related', { params }),
}

// 预览仅提取正文与原链，点击保存后再把图片/视频下载到本地，大视频走长超时
export const contentApi = {
  extract: (
    url: string,
    options?: { render_js?: 'auto' | 'always' | 'never'; force?: boolean },
  ) =>
    api.post<ContentExtractResult>(
      '/content/extract',
      { url, ...options },
      { timeout: 900000 },
    ),
  save: (
    url: string,
    options?: { render_js?: 'auto' | 'always' | 'never'; force?: boolean },
  ) =>
    api.post<ContentSaveResult>(
      '/content/save',
      { url, ...options },
      { timeout: 900000 },
    ),
  discover: (
    url: string,
    options?: { render_js?: 'auto' | 'always' | 'never'; limit?: number },
  ) =>
    api.post<ContentDiscoverResponse>(
      '/content/discover',
      { url, ...options },
      { timeout: 120000 },
    ),
  batchSave: (
    urls: string[],
    options?: { render_js?: 'auto' | 'always' | 'never' },
  ) =>
    api.post<ContentBatchSaveResponse>(
      '/content/batch-save',
      { urls, ...options },
      { timeout: 900000 },
    ),
  recent: (limit = 6) =>
    api.get<ContentRecentResponse>('/content/recent', { params: { limit } }),
  saved: (articleId: string) =>
    api.get<ContentSavedDetail>(`/content/saved/${encodeURIComponent(articleId)}`),
  remove: (articleId: string) =>
    api.delete<{ ok: boolean; article_id: string }>(
      `/content/saved/${encodeURIComponent(articleId)}`,
    ),
  exportUrl: (articleId: string, format: 'md' | 'zip') =>
    `/api/content/saved/${encodeURIComponent(articleId)}/export?format=${format}`,
}

export const configApi = {
  getPlatforms: () => api.get<{ platforms: Platform[] }>('/config/platforms'),
  getOptions: () =>
    api.get<{
      login_types: ConfigOption[]
      crawler_types: ConfigOption[]
      save_options: ConfigOption[]
      limits: {
        max_notes_count: number
        max_comments_count: number
        progress_save_options: string[]
      }
    }>('/config/options'),
  getPlatformRunOptions: () =>
    api.get<{ options: Record<string, PlatformRunOptionsRecord> }>(
      '/config/platform-options',
    ),
  savePlatformRunOptions: (platform: string, options: PlatformRunOptionsRecord) =>
    api.put<{ platform: string; options: PlatformRunOptionsRecord }>(
      '/config/platform-options',
      { platform, options },
    ),
}

// 各平台保存的运行选项（键可选：只存用户改过的项）
export interface PlatformRunOptionsRecord {
  login_type?: string
  headless?: string
  start_page?: number
  save_option?: string
}

export interface EnvCheckResult {
  success: boolean
  runtime_mode?: ClientRuntimeMode
  out_of_the_box?: boolean
  requires_manual_env_setup?: boolean
  message: string
  output?: string
  error?: string
}

export const envApi = {
  check: (clientMode = detectClientRuntimeMode()) =>
    api.get<EnvCheckResult>('/env/check', { params: { client_mode: clientMode } }),
}

export interface HealthInfo {
  status: string
  /** 历史接口契约里的服务版本，保持 4.0.0 不动 */
  version: string
  /** 应用版本（本项目的版本线），界面显示只认这个 */
  app_version?: string
  runtime_mode: string
  out_of_the_box: boolean
}

export const healthApi = {
  get: () => api.get<HealthInfo>('/health', { timeout: 8000 }),
}

// 直播能力（docs/10 §6）：M1 只有设置 / 平台清单 / 关注房间 / 会话契约
export const liveApi = {
  getSettings: () => api.get<LiveSettingsResponse>('/live/settings'),
  saveSettings: (payload: LiveSettings) =>
    api.put<LiveSettingsResponse>('/live/settings', payload),
  testWebhook: (url = '') => api.post<{ ok: boolean }>('/live/webhook/test', { url }),
  getPlatforms: () => api.get<LivePlatformsResponse>('/live/platforms'),
  getRooms: () => api.get<LiveRoomsResponse>('/live/rooms'),
  searchRooms: (platform: string, q: string) =>
    api.get<LiveRoomSearchResponse>('/live/rooms/search', { params: { platform, q } }),
  addRoom: (payload: { platform?: string; room_id?: string; url?: string; name?: string }) =>
    api.post<LiveRoom>('/live/rooms', payload),
  deleteRoom: (roomId: string) => api.delete<{ removed: string }>(`/live/rooms/${roomId}`),
  setWatch: (roomId: string, enabled: boolean) =>
    api.post<LiveRoom>(`/live/rooms/${roomId}/watch`, { enabled }),
  setAutoRecord: (roomId: string, enabled: boolean) =>
    api.post<LiveRoom>(`/live/rooms/${roomId}/auto-record`, { enabled }),
  setRoomQuality: (roomId: string, qualityId: string) =>
    api.post<{ room: LiveRoom }>(`/live/rooms/${roomId}/quality`, { quality_id: qualityId }),
  setRoomRules: (roomId: string, recordKeywords: string, recordSchedule: string) =>
    api.post<{ room: LiveRoom }>(`/live/rooms/${roomId}/rules`, {
      record_keywords: recordKeywords,
      record_schedule: recordSchedule,
    }),
  burnDanmaku: (sid: string) =>
    api.post<{ ok: boolean; recording: { material_id: string; danmaku_count: number; size: number } }>(
      `/live/recordings/${sid}/burn-danmaku`,
      {},
    ),
  getSessionSubtitles: (sid: string, targetLang = 'zh') =>
    api.get<{ segment: string; lang: string; text: string; translated: string; model_ready?: boolean }>(
      `/live/sessions/${sid}/subtitles`,
      { params: { target_lang: targetLang } },
    ),
  getSessions: () => api.get<LiveSessionsResponse>('/live/sessions'),
  getRoomQualities: (roomId: string, refresh = false) =>
    api.get<LiveRoomQualities>(`/live/rooms/${roomId}/qualities`, {
      params: refresh ? { refresh: true } : undefined,
      // 这个接口要真去问一次平台，起播前的等待由它决定，给足 20 秒
      timeout: 20000,
    }),
  startSession: (roomId: string, qualityId?: string, record = false) =>
    api.post<LiveStartSessionResponse>('/live/sessions', {
      room_id: roomId,
      quality_id: qualityId ?? '',
      // 默认 false = 只看不录；要录必须由界面开关显式打开
      record,
    }),
  stopSession: (sid: string) => api.post(`/live/sessions/${sid}/stop`, {}),
  // 会话内补录：观看 → 录制单向升级（反向被后端拒绝，要停就停会话）
  setSessionRecord: (sid: string) =>
    api.post<{ session: LiveSession | null }>(`/live/sessions/${sid}/record`, {
      record: true,
    }),
  ensureHlsFallback: (sid: string) =>
    api.post<{ session: LiveSession | null }>(`/live/sessions/${sid}/hls-fallback`, {}),
  // 会话中换清晰度：会重开一路拉流（平台不给轨道级切换），但会话/分片目录不变
  setSessionQuality: (sid: string, qualityId: string) =>
    api.post<{ session: LiveSession | null }>(`/live/sessions/${sid}/quality`, {
      quality_id: qualityId,
    }, {
      // 后端要重新向平台取流，抖音那边一次 enter 可能几秒
      timeout: 20000,
    }),
  clipSession: (sid: string, seconds = 60) =>
    api.post<{
      ok: boolean
      clip: { material_id: string; path: string; filename: string; seconds: number; size: number }
    }>(`/live/sessions/${sid}/clip`, { seconds }),
  getPatrol: () => api.get<LivePatrolSnapshot>('/live/patrol'),
  runPatrol: () => api.post<LivePatrolSnapshot>('/live/patrol/run', {}),
  // 平台探针巡检（§25）：与上面的开播巡检是两个独立接口
  getProbePatrol: () => api.get<LiveProbePatrolSnapshot>('/live/probe-patrol'),
  runProbePatrol: () => api.post<LiveProbePatrolSnapshot>('/live/probe-patrol/run', {}),
  parseM3u: (payload: { content?: string; url?: string }) =>
    api.post<{ channels: LiveM3uChannel[]; total: number }>('/live/iptv/parse-m3u', payload, {
      timeout: 20000,
    }),
  getCategories: (platform: string) =>
    api.get<{ platform: string; items: LiveCategoryItem[] }>(
      `/live/platforms/${encodeURIComponent(platform)}/categories`,
      { timeout: 15000 },
    ),
  getRecommend: (platform: string, page = 1, category = '') =>
    api.get<{ platform: string; page: number; category?: string; has_more?: boolean; items: LiveRecommendItem[] }>(
      `/live/platforms/${encodeURIComponent(platform)}/recommend`,
      { params: { page, ...(category ? { category } : {}) }, timeout: 15000 },
    ),
  getDanmakuDensity: (sid: string, bucketSeconds = 10) =>
    api.get<LiveDanmakuDensity>(`/live/sessions/${encodeURIComponent(sid)}/danmaku-density`, {
      params: { bucket_seconds: bucketSeconds },
    }),
  exportBackup: () => api.get<Record<string, unknown>>('/live/backup'),
  restoreBackup: (payload: Record<string, unknown>) =>
    api.post<{ settings_restored: boolean; rooms_restored: number }>('/live/backup/restore', payload),
  syncWebdav: (payload: { action: 'push' | 'pull'; url: string; username?: string; password?: string }) =>
    api.post<{ action: string; status: number; url: string; rooms_restored?: number }>(
      '/live/backup/webdav',
      payload,
      { timeout: 20000 },
    ),
}

export const notificationApi = {
  list: (params?: {
    limit?: number
    before_id?: string
    since_id?: string
    unread_only?: boolean
  }) => api.get<NotificationListResponse>('/notifications', { params }),
  markRead: (ids: string[]) =>
    api.post<NotificationReadResult>('/notifications/read', { ids }),
  markAllRead: () => api.post<NotificationReadResult>('/notifications/read-all'),
}

export const downloadApi = {
  parse: (url: string) =>
    api.post<LinkParseResult>('/download/parse', { url }, { timeout: 150000 }),
  start: (parseId: string, optionId: string) =>
    api.post<LinkDownloadJob>('/download/start', {
      parse_id: parseId,
      option_id: optionId,
    }),
  jobs: (entry?: 'web' | 'video' | 'pan') =>
    api.get<LinkDownloadJobsResponse>('/download/jobs', {
      params: entry ? { entry } : undefined,
    }),
  getSettings: () => api.get<DownloadSettingsResponse>('/download/settings'),
  saveSettings: (payload: DownloadSettings) =>
    api.put<DownloadSettingsResponse>('/download/settings', payload),
  queue: () => api.get<DownloadQueueResponse>('/download/queue'),
  pauseQueue: (paused: boolean) =>
    api.post<DownloadSettingsResponse>('/download/queue/pause', { paused }),
  clearQueue: () => api.post<{ canceled: number }>('/download/queue/clear'),
  requeue: (jobId: string) =>
    api.post<LinkDownloadJob>(`/download/jobs/${encodeURIComponent(jobId)}/requeue`),
  moveToFront: (jobId: string) =>
    api.post<LinkDownloadJob>(`/download/jobs/${encodeURIComponent(jobId)}/front`),
  cancel: (jobId: string) =>
    api.post<LinkDownloadJob>(`/download/jobs/${encodeURIComponent(jobId)}/cancel`),
  pause: (jobId: string) =>
    api.post<LinkDownloadJob>(`/download/jobs/${encodeURIComponent(jobId)}/pause`),
  resume: (jobId: string) =>
    api.post<LinkDownloadJob>(`/download/jobs/${encodeURIComponent(jobId)}/resume`),
  retry: (jobId: string) =>
    api.post<LinkDownloadJob>(`/download/jobs/${encodeURIComponent(jobId)}/retry`),
  remove: (jobId: string, deleteFile = true) =>
    api.delete<{ status: string; removed_file: string; removed_size: number }>(
      `/download/jobs/${encodeURIComponent(jobId)}`,
      { params: { delete_file: deleteFile } },
    ),
  reveal: () => api.post<{ status: string }>('/download/reveal'),
  revealJob: (jobId: string) =>
    api.post<{ status: string }>(`/download/jobs/${encodeURIComponent(jobId)}/reveal`),
  openBrowser: (url = '') =>
    api.post<{ status: string; url: string; reused_crawler_browser: boolean }>(
      '/download/browser',
      url ? { url } : {},
      { timeout: 60000 },
    ),
  groups: (entry?: 'web' | 'video' | 'pan' | 'social') =>
    api.get<LinkDownloadGroupsResponse>('/download/groups', {
      params: entry ? { entry } : undefined,
    }),
  createGroup: (
    name: string,
    parentId: string | null | undefined,
    entry: 'web' | 'video' | 'social',
  ) =>
    api.post<LinkDownloadGroup>('/download/groups', {
      name,
      parent_id: parentId ?? null,
      entry,
    }),
  renameGroup: (groupId: string, name: string) =>
    api.patch<LinkDownloadGroup>(`/download/groups/${encodeURIComponent(groupId)}`, {
      name,
    }),
  moveGroup: (groupId: string, parentId: string | null) =>
    api.patch<LinkDownloadGroup>(
      `/download/groups/${encodeURIComponent(groupId)}/parent`,
      { parent_id: parentId },
    ),
  deleteGroup: (groupId: string) =>
    api.delete<{ status: string; moved: number }>(
      `/download/groups/${encodeURIComponent(groupId)}`,
    ),
  assignGroup: (jobId: string, groupId: string | null) =>
    api.patch<LinkDownloadJob>(
      `/download/jobs/${encodeURIComponent(jobId)}/group`,
      { group_id: groupId },
    ),
  // 自媒体素材的分组归属：采集结果是只读的，归属单独存一份映射
  socialGroups: () =>
    api.get<{ assignments: Record<string, string> }>('/download/social-groups'),
  assignSocialGroup: (payload: { platform: string; note_id: string; group_id: string | null }) =>
    api.post<{ assignments: Record<string, string> }>('/download/social-groups/assign', payload),
}

export const panApi = {
  providers: () => api.get<PanProviderListResponse>('/pan/providers'),
  parse: (url: string, code: string, lazy = true) =>
    api.post<PanShareResult>('/pan/parse', { url, code, lazy }, { timeout: 120000 }),
  children: (parseId: string, fid: string) =>
    api.get<PanChildrenResponse>('/pan/children', {
      params: { parse_id: parseId, fid },
      timeout: 60000,
    }),
  download: (parseId: string, fids: string[]) =>
    api.post<PanDownloadResponse>(
      '/pan/download',
      { parse_id: parseId, fids },
      { timeout: 60000 },
    ),
  history: () => api.get<PanHistoryResponse>('/pan/history'),
  clearHistory: (entryId = '') =>
    api.delete<{ status: string }>('/pan/history', { params: { entry_id: entryId } }),
  previewUrl: (parseId: string, fid: string) =>
    `${API_BASE}/pan/preview?${new URLSearchParams({ parse_id: parseId, fid }).toString()}`,
  batchJobs: (action: 'pause_all' | 'resume_all' | 'retry_failed' | 'clear_finished') =>
    api.post<{ action: string; affected: number }>('/pan/jobs/batch', { action }),
  settings: () => api.get<PanSettings>('/pan/settings'),
  saveSettings: (patch: Partial<PanSettings>) => api.patch<PanSettings>('/pan/settings', patch),
  driveFiles: (provider: string, pdirFid = '0') =>
    api.get<PanDriveFilesResponse>('/pan/drive/files', {
      params: { provider, pdir_fid: pdirFid },
    }),
  saveToDrive: (parseId: string, fids: string[], targetDirFid = '0') =>
    api.post<{ saved: number; target_dir_fid: string }>('/pan/save', {
      parse_id: parseId,
      fids,
      target_dir_fid: targetDirFid,
    }),
  subscriptions: () => api.get<{ items: PanSubscriptionEntry[] }>('/pan/subscriptions'),
  createSubscription: (payload: { url: string; code?: string; title?: string }) =>
    api.post<PanSubscriptionEntry>('/pan/subscriptions', payload),
  deleteSubscription: (id: string) =>
    api.delete<{ status: string; id: string }>(`/pan/subscriptions/${encodeURIComponent(id)}`),
  syncSubscription: (id: string) =>
    api.post<{ subscription: PanSubscriptionEntry; added: number; jobs: unknown[] }>(
      `/pan/subscriptions/${encodeURIComponent(id)}/sync`,
    ),
  extract: (jobId: string, cleanSource = false) =>
    api.post<{ extracted_dir: string; files: number }>('/pan/extract', {
      job_id: jobId,
      clean_source: cleanSource,
    }),
}

export const subtitleApi = {
  status: (path: string) =>
    api.get<SubtitleStatusResponse>('/subtitles/status', { params: { path } }),
  models: () => api.get<SubtitleModelsResponse>('/subtitles/models'),
  tasks: () => api.get<SubtitleTasksResponse>('/subtitles/tasks'),
  downloadModels: (
    target: SubtitleModelTarget | SubtitleModelTarget[] = 'all',
    model?: SubtitleModelSize,
  ) =>
    api.post<SubtitleModelsResponse>(
      '/subtitles/models/download',
      { target: Array.isArray(target) ? target.join(',') : target, model },
      { timeout: 30000 },
    ),
  generate: (
    path: string,
    target: SubtitleTarget,
    keepSource: boolean,
    model?: SubtitleModelSize,
    fast = false,
    highQuality = false,
  ) =>
    api.post<SubtitleTask>(
      '/subtitles/generate',
      {
        path,
        target,
        keep_source: keepSource,
        model,
        fast,
        high_quality: highQuality,
      },
      { timeout: 30000 },
    ),
  task: (taskId: string) =>
    api.get<SubtitleTask>(`/subtitles/tasks/${encodeURIComponent(taskId)}`),
  cancel: (taskId: string) =>
    api.post<SubtitleTask>(`/subtitles/tasks/${encodeURIComponent(taskId)}/cancel`),
  file: (path: string, lang: SubtitleLang) =>
    api.get<SubtitleFileResponse>('/subtitles/file', { params: { path, lang } }),
  platform: (path: string, url: string, langs: SubtitleLang[]) =>
    api.post<PlatformSubtitleResponse>(
      '/subtitles/platform',
      { path, url, langs },
      { timeout: 180000 },
    ),
  burn: (path: string, langs: SubtitleLang[]) =>
    api.post<SubtitleBurnTask>('/subtitles/burn', { path, langs }, { timeout: 30000 }),
  burnTask: (taskId: string) =>
    api.get<SubtitleBurnTask>(`/subtitles/burn/${encodeURIComponent(taskId)}`),
  cancelBurn: (taskId: string) =>
    api.post<SubtitleBurnTask>(`/subtitles/burn/${encodeURIComponent(taskId)}/cancel`),
  downloadUrl: (path: string, lang: SubtitleLang) =>
    `${API_BASE}/subtitles/file?${new URLSearchParams({ path, lang, download: '1' }).toString()}`,
}

export const summaryApi = {
  lookup: (refs: string[]) =>
    api.post<SummaryLookupResponse>('/summaries/lookup', { refs }, { timeout: 30000 }),
  generate: (ref: string, force = false, title?: string) =>
    // 任务名后端限 120 字符；作品标题可能超长，截断避免整单被 422 拒掉
    api.post<SummaryTask>('/summaries', { ref, force, title: title?.slice(0, 120) }, { timeout: 30000 }),
  result: (ref: string) =>
    api.get<SummaryResult>('/summaries/result', { params: { ref } }),
  tasks: () => api.get<SummaryTasksResponse>('/summaries/tasks'),
  task: (taskId: string) =>
    api.get<SummaryTask>(`/summaries/tasks/${encodeURIComponent(taskId)}`),
  cancel: (taskId: string) =>
    api.post<SummaryTask>(`/summaries/tasks/${encodeURIComponent(taskId)}/cancel`),
}

export const modelSettingsApi = {
  get: () => api.get<ModelSettings>('/model-settings'),
  save: (payload: ModelSettingsUpdate) =>
    api.put<ModelSettings>('/model-settings', payload),
  test: (payload: Partial<ModelSettingsUpdate>) =>
    api.post<ModelSettingsTestResponse>('/model-settings/test', payload, { timeout: 60000 }),
  upsertSaved: (payload: {
    id?: string
    label?: string
    provider: string
    base_url: string
    model: string
    api_key: string
    activate?: boolean
  }) => api.post<ModelSettings>('/model-settings/saved', payload),
  deleteSaved: (modelId: string) =>
    api.delete<ModelSettings>(`/model-settings/saved/${encodeURIComponent(modelId)}`),
  activateSaved: (modelId: string) =>
    api.post<ModelSettings>(`/model-settings/saved/${encodeURIComponent(modelId)}/activate`),
}

export const audioExtractApi = {
  inspect: (target: AudioExtractTarget) =>
    api.get<AudioExtractInspect>('/audio-extract/inspect', {
      params: {
        source_kind: target.source_kind,
        source_ref: target.source_ref,
      },
    }),
  start: (payload: AudioExtractTarget & {
    format: AudioExtractFormat
    track_index?: number
    force?: boolean
  }) => api.post<AudioExtractTask>('/audio-extract/start', payload),
  tasks: (target?: AudioExtractTarget) =>
    api.get<AudioExtractTasksResponse>('/audio-extract/tasks', {
      params: target
        ? { source_kind: target.source_kind, source_ref: target.source_ref }
        : undefined,
    }),
  task: (taskId: string) =>
    api.get<AudioExtractTask>(`/audio-extract/tasks/${encodeURIComponent(taskId)}`),
  cancel: (taskId: string) =>
    api.post<AudioExtractTask>(
      `/audio-extract/tasks/${encodeURIComponent(taskId)}/cancel`,
    ),
}

export const textExtractApi = {
  inspect: (target: TextExtractTarget) =>
    api.get<TextExtractInspect>('/text-extract/inspect', {
      params: {
        source_kind: target.source_kind,
        source_ref: target.source_ref,
      },
    }),
  start: (payload: TextExtractTarget & { force?: boolean }) =>
    api.post<TextExtractTask>('/text-extract/start', payload, { timeout: 30000 }),
  tasks: (target?: TextExtractTarget) =>
    api.get<TextExtractTasksResponse>('/text-extract/tasks', {
      params: target
        ? { source_kind: target.source_kind, source_ref: target.source_ref }
        : undefined,
    }),
  task: (taskId: string) =>
    api.get<TextExtractTask>(`/text-extract/tasks/${encodeURIComponent(taskId)}`),
  cancel: (taskId: string) =>
    api.post<TextExtractTask>(`/text-extract/tasks/${encodeURIComponent(taskId)}/cancel`),
  file: (target: TextExtractTarget) =>
    api.get<TextExtractFileResponse>('/text-extract/file', {
      params: {
        source_kind: target.source_kind,
        source_ref: target.source_ref,
      },
    }),
  downloadUrl: (target: TextExtractTarget) =>
    `${API_BASE}/text-extract/file?${new URLSearchParams({
      source_kind: target.source_kind,
      source_ref: target.source_ref,
      download: '1',
    }).toString()}`,
  /** 交给「模型设置」里的服务校对，只在服务端返回结果，不落盘 */
  polish: (target: TextExtractTarget) =>
    api.post<TextPolishResponse>('/text-extract/polish', target, { timeout: 300000 }),
  applyPolish: (payload: TextExtractTarget & { content: string }) =>
    api.post<TextExtractFileResponse>('/text-extract/polish/apply', payload, {
      timeout: 30000,
    }),
  revertPolish: (target: TextExtractTarget) =>
    api.delete<TextExtractFileResponse>('/text-extract/polish', {
      params: {
        source_kind: target.source_kind,
        source_ref: target.source_ref,
      },
    }),
}

export const mediaOutputsApi = {
  /** 入口小圆点用的轻量汇总：只数已有成品，不探测媒体 */
  summary: (
    params: Partial<TextExtractTarget> & { path?: string },
  ) => api.get<MediaOutputsSummary>('/media-outputs/summary', { params }),
  /** 列表一屏几十个入口合并成一次请求，顺序与入参一致 */
  summaryBatch: (items: Array<Partial<TextExtractTarget> & { path?: string }>) =>
    api.post<{ items: MediaOutputsSummary[] }>('/media-outputs/summary-batch', { items }),
}

export const watermarkApi = {
  inspect: (target: WatermarkTarget) =>
    api.get<WatermarkInspect>('/watermark/inspect', {
      params: {
        source_kind: target.source_kind,
        source_ref: target.source_ref,
      },
    }),
  previewUrl: (target: WatermarkTarget) =>
    `${API_BASE}/watermark/preview?${new URLSearchParams({
      source_kind: target.source_kind,
      source_ref: target.source_ref,
    }).toString()}`,
  start: (payload: {
    source_kind: WatermarkSourceKind
    source_ref: string
    quality: WatermarkQuality
    region?: WatermarkRegion
    regions?: WatermarkRegion[]
  }) => api.post<WatermarkTask>('/watermark/start', payload),
  lamaStatus: () => api.get<WatermarkLamaStatus>('/watermark/lama/status'),
  downloadLama: () => api.post<WatermarkLamaStatus>('/watermark/lama/download'),
  tasks: (target?: WatermarkTarget) =>
    api.get<{ tasks: WatermarkTask[] }>('/watermark/tasks', {
      params: target
        ? { source_kind: target.source_kind, source_ref: target.source_ref }
        : undefined,
    }),
  task: (taskId: string) =>
    api.get<WatermarkTask>(`/watermark/tasks/${encodeURIComponent(taskId)}`),
  cancel: (taskId: string) =>
    api.post<WatermarkTask>(
      `/watermark/tasks/${encodeURIComponent(taskId)}/cancel`,
    ),
}

export const platformAuthApi = {
  list: () => api.get<{ platforms: PlatformAuthEntry[] }>('/platform-auth'),
  saveCookies: (platform: string, cookies: string, account = '', accountId = '') =>
    api.post<PlatformAuthEntry>(`/platform-auth/${encodeURIComponent(platform)}/cookies`, {
      cookies,
      account,
      account_id: accountId,
    }),
  createAccount: (
    platform: string,
    payload: { name?: string; account?: string; cookies?: string },
  ) =>
    api.post<PlatformAuthEntry>(
      `/platform-auth/${encodeURIComponent(platform)}/accounts`,
      payload,
    ),
  updateAccount: (
    platform: string,
    accountId: string,
    payload: { name?: string; account?: string; cookies?: string },
  ) =>
    api.patch<PlatformAuthEntry>(
      `/platform-auth/${encodeURIComponent(platform)}/accounts/${encodeURIComponent(accountId)}`,
      payload,
    ),
  deleteAccount: (platform: string, accountId: string) =>
    api.delete<{ status: string; platform: string; removed: boolean }>(
      `/platform-auth/${encodeURIComponent(platform)}/accounts/${encodeURIComponent(accountId)}`,
    ),
  setDefaultAccount: (platform: string, accountId: string) =>
    api.post<PlatformAuthEntry>(
      `/platform-auth/${encodeURIComponent(platform)}/accounts/${encodeURIComponent(accountId)}/default`,
    ),
  checkAccount: (platform: string, accountId: string) =>
    api.post<PlatformAuthEntry>(
      `/platform-auth/${encodeURIComponent(platform)}/accounts/${encodeURIComponent(accountId)}/check`,
      null,
      { timeout: 120000 },
    ),
  remove: (platform: string) =>
    api.delete<{ status: string; platform: string; removed: boolean }>(
      `/platform-auth/${encodeURIComponent(platform)}`,
    ),
  check: (platform: string) =>
    api.post<PlatformAuthEntry>(`/platform-auth/${encodeURIComponent(platform)}/check`, null, {
      timeout: 120000,
    }),
  checkAll: () =>
    api.post<{ platforms: PlatformAuthEntry[] }>('/platform-auth/check-all', null, {
      timeout: 300000,
    }),
  sniff: () =>
    api.post<{ platforms: PlatformAuthEntry[] }>('/platform-auth/sniff', null, {
      timeout: 30000,
    }),
  startScanLogin: (platform: string, accountId = '') =>
    api.post<ScanLoginSession>(
      `/platform-auth/${encodeURIComponent(platform)}/scan-login`,
      null,
      {
        params: accountId ? { account_id: accountId } : undefined,
        timeout: 60000,
      },
    ),
  scanLoginStatus: (sessionId: string) =>
    api.get<ScanLoginSession>(
      `/platform-auth/scan-login/${encodeURIComponent(sessionId)}`,
      { timeout: 20000 },
    ),
  confirmScanLogin: (sessionId: string) =>
    api.post<ScanLoginSession>(
      `/platform-auth/scan-login/${encodeURIComponent(sessionId)}/confirm`,
      null,
      { timeout: 30000 },
    ),
  cancelScanLogin: (sessionId: string) =>
    api.delete<ScanLoginSession>(
      `/platform-auth/scan-login/${encodeURIComponent(sessionId)}`,
      { timeout: 30000 },
    ),
}

export const videoSiteApi = {
  platforms: () => api.get<{ platforms: VideoSitePlatform[] }>('/video-site/platforms'),
  search: (platform: string, keyword: string, page = 1) =>
    api.post<VideoSiteSearchResult>(
      '/video-site/search',
      { platform, keyword, page },
      { timeout: 120000 },
    ),
  searchAll: (keyword: string, page = 1, platforms?: string[]) =>
    api.post<VideoSiteSearchAllResult>(
      '/video-site/search-all',
      { keyword, page, platforms },
      { timeout: 120000 },
    ),
  resolveLink: (url: string) =>
    api.post<VideoSiteResolveLinkResult>(
      '/video-site/resolve-link',
      { url },
      { timeout: 120000 },
    ),
  episodes: (platform: string, itemId: string) =>
    api.post<VideoSiteEpisodesResult>(
      '/video-site/episodes',
      { platform, item_id: itemId },
      { timeout: 120000 },
    ),
  download: (
    platform: string,
    itemId: string,
    indexes: number[],
    options?: { quality?: VideoSiteQualityId; concurrency?: number },
  ) =>
    api.post<VideoSiteDownloadTask>('/video-site/download', {
      platform,
      item_id: itemId,
      indexes,
      ...options,
    }),
  downloads: () => api.get<VideoSiteDownloadsResult>('/video-site/downloads'),
  cancelDownload: (taskId: string) =>
    api.post<VideoSiteDownloadTask>(
      `/video-site/downloads/${encodeURIComponent(taskId)}/cancel`,
    ),
  pauseDownload: (taskId: string) =>
    api.post<VideoSiteDownloadTask>(
      `/video-site/downloads/${encodeURIComponent(taskId)}/pause`,
    ),
  resumeDownload: (taskId: string) =>
    api.post<VideoSiteDownloadTask>(
      `/video-site/downloads/${encodeURIComponent(taskId)}/resume`,
    ),
  retryFailedDownload: (taskId: string) =>
    api.post<VideoSiteDownloadTask>(
      `/video-site/downloads/${encodeURIComponent(taskId)}/retry-failed`,
    ),
  deleteDownload: (taskId: string) =>
    api.delete<{ status: string; task_id: string }>(
      `/video-site/downloads/${encodeURIComponent(taskId)}`,
    ),
  watchlist: () => api.get<VideoSiteWatchlistResponse>('/video-site/watchlist'),
  addWatchlist: (payload: {
    platform: string
    item_id: string
    title?: string
    cover?: string
    quality?: VideoSiteQualityId
    auto_download?: boolean
  }) => api.post<VideoSiteWatchlistItem>('/video-site/watchlist', payload),
  removeWatchlist: (entryId: string) =>
    api.delete<{ status: string; id: string }>(
      `/video-site/watchlist/${encodeURIComponent(entryId)}`,
    ),
  checkWatchlist: () =>
    api.post<VideoSiteWatchlistCheckResponse>('/video-site/watchlist/check', {}, { timeout: 120000 }),
}

export const musicApi = {
  platforms: () => api.get<{ platforms: MusicPlatformInfo[] }>('/music/platforms'),
  status: () =>
    api.get<{ platforms: Record<MusicPlatformId, MusicLoginState> }>('/music/status'),
  login: (platform: MusicPlatformId) =>
    api.post<{ status: string; url: string }>('/music/login', { platform }, { timeout: 120000 }),
  search: (platform: MusicPlatformId, keyword: string, page = 1, limit = 30) =>
    api.get<MusicSearchResult>('/music/search', {
      params: { platform, q: keyword, page, limit },
      timeout: 60000,
    }),
  // 聚合搜索复用 /music/search：后端按 platforms 分派；platform 只作必填占位
  searchMulti: (
    platforms: MusicPlatformId[],
    keyword: string,
    page = 1,
    limit = 30,
  ) =>
    api.get<MusicSearchResult>('/music/search', {
      params: {
        platform: platforms[0] ?? 'qq',
        q: keyword,
        page,
        limit,
        platforms: platforms.join(','),
      },
      timeout: 60000,
    }),
  switchSource: (
    platform: MusicPlatformId,
    name: string,
    artist = '',
    duration = 0,
    target = '',
  ) =>
    api.get<MusicSwitchResult>('/music/switch-source', {
      params: { platform, name, artist, duration, target },
      timeout: 60000,
    }),
  resolve: (platform: MusicPlatformId, url: string) =>
    api.post<MusicResolveResult>('/music/resolve', { platform, url }, { timeout: 180000 }),
  // M2-a 榜单 / 分类歌单入口：三个只读接口，返回的是服务端内置链接表
  toplists: (platform: string) =>
    api.get<MusicToplistsResult>('/music/toplists', { params: { platform } }),
  playlistCategories: (platform: string) =>
    api.get<MusicPlaylistCategoriesResult>('/music/playlist-categories', {
      params: { platform },
    }),
  categoryPlaylists: (platform: string, category = '', limit = 24) =>
    api.get<MusicCategoryPlaylistsResult>('/music/category-playlists', {
      params: { platform, category, limit },
    }),
  enqueue: (platform: MusicPlatformId, quality: MusicQualityOption, tracks: MusicTrack[]) =>
    api.post<{ jobs: MusicJob[] }>('/music/jobs', { platform, quality, tracks }),
  jobs: () => api.get<{ jobs: MusicJob[] }>('/music/jobs'),
  library: () => api.get<MusicLibraryResult>('/music/library'),
  // 删除成品：后端连同 .lrc / .lyrics.json / .json / 封面一起删，并移出本地歌单
  deleteTracks: (paths: string[]) =>
    api.post<MusicLibraryDeleteResult>('/music/library/delete', { paths }),
  embedTracks: (paths: string[]) =>
    api.post<{ updated: number; skipped: number; failed: Array<{ path: string; reason: string }> }>(
      '/music/library/embed',
      { paths },
    ),
  transcodeTracks: (paths: string[], targetFormat: 'mp3' | 'm4a' = 'mp3', bitrate = '320k') =>
    api.post<{ converted: number; skipped: number; failed: Array<{ path: string; reason: string }> }>(
      '/music/library/transcode',
      { paths, target_format: targetFormat, bitrate },
    ),
  // M2-b 本地歌单：只存相对路径引用，删除歌单不动音频成品
  collections: () => api.get<MusicCollectionsResult>('/music/collections'),
  createCollection: (name: string) =>
    api.post<{ collection: MusicCollection }>('/music/collections', { name }),
  updateCollection: (id: string, patch: MusicCollectionPatch) =>
    api.patch<{ collection: MusicCollection }>(
      `/music/collections/${encodeURIComponent(id)}`,
      patch,
    ),
  deleteCollection: (id: string) =>
    api.delete<{ status: string; collection_id: string }>(
      `/music/collections/${encodeURIComponent(id)}`,
    ),
  exportCollectionUrl: (id: string, format: 'm3u8' | 'zip' = 'm3u8') =>
    `${API_BASE}/music/collections/${encodeURIComponent(id)}/export?format=${format}`,
  subscriptions: () => api.get<{ items: MusicSubscription[] }>('/music/subscriptions'),
  createSubscription: (payload: {
    platform: MusicPlatformId
    url: string
    title?: string
    quality?: MusicQualityOption
    known_ids?: string[]
  }) => api.post<MusicSubscription>('/music/subscriptions', payload),
  deleteSubscription: (id: string) =>
    api.delete<{ status: string; id: string }>(`/music/subscriptions/${encodeURIComponent(id)}`),
  syncSubscription: (id: string) =>
    api.post<{ subscription: MusicSubscription; added: number; jobs: MusicJob[] }>(
      `/music/subscriptions/${encodeURIComponent(id)}/sync`,
    ),
  cancelJob: (jobId: string) =>
    api.post<MusicJob>(`/music/jobs/${encodeURIComponent(jobId)}/cancel`),
  retryJob: (jobId: string) =>
    api.post<MusicJob>(`/music/jobs/${encodeURIComponent(jobId)}/retry`),
  retryFailedJobs: () => api.post<{ jobs: MusicJob[] }>('/music/jobs/retry-failed'),
  dismissJob: (jobId: string) =>
    api.delete<{ status: string; job_id: string }>(
      `/music/jobs/${encodeURIComponent(jobId)}`,
    ),
  clearFinished: () => api.post<{ removed: number }>('/music/jobs/clear-finished'),
  openFolder: (path = '') => api.post('/music/open-folder', { path }),
  lyrics: (path: string) =>
    api.get<MusicLyricsResult>('/music/lyrics', { params: { path } }),
  // M2-c1：统一文档；旧后端忽略 format 时仍返回 {content}，前端会回落 LRC
  lyricsDocument: (path: string) =>
    api.get<MusicLyricsDocument>('/music/lyrics', { params: { path, format: 'json' } }),
  lyricsDownloadUrl: (path: string) =>
    `${API_BASE}/music/lyrics?path=${encodeURIComponent(path)}&download=1`,
  coverUrl: (url: string) => `${API_BASE}/music/cover?u=${encodeURIComponent(url)}`,
  // 试听：先听再决定要不要下载。两条走同一份后端解析缓存，第二次是瞬时的
  previewInfo: (platform: MusicPlatformId, id: string, vip = false, duration = 0) =>
    api.get<MusicPreviewInfo>('/music/preview', {
      params: { platform, id, vip, duration, info: 1 },
      timeout: 40000,
    }),
  previewUrl: (platform: MusicPlatformId, id: string, vip = false, duration = 0) =>
    `${API_BASE}/music/preview?${new URLSearchParams({
      platform,
      id,
      vip: vip ? '1' : '0',
      duration: String(duration || 0),
    }).toString()}`,
  // 音乐成品设置：页面开关写入后即时生效，不要求重启服务
  settings: () => api.get<MusicSettings>('/music/settings'),
  saveSettings: (patch: Partial<MusicSettings>) =>
    api.patch<MusicSettings>('/music/settings', patch),
}

export interface LocalTokenResponse {
  lan_ip: string
  lan_port: number
  local_token: string
  device_id: string
  device_name?: string
  mac_device_name?: string
  os_platform: string
}

export interface ModelsConfigResponse {
  data_home: string
  models_dir: string
  default_models_dir: string
  is_models_custom: boolean
  picked?: boolean
  error?: string
}

export const companionApi = {
  localToken: () => api.get<LocalTokenResponse>('/companion/local-token'),
  getModelsConfig: () =>
    api.get<ModelsConfigResponse>('/companion/storage-config'),
  updateModelsDir: (modelsDir: string) =>
    api.put<ModelsConfigResponse>(
      '/companion/models-config',
      { models_dir: modelsDir },
      { timeout: 300000 },
    ),
  pickModelsDir: () =>
    api.post<ModelsConfigResponse>('/companion/models-config/pick', undefined, {
      timeout: 300000,
    }),
  revealModelsDir: () =>
    api.post<{ status: string; path: string }>('/companion/models-config/reveal'),
}

export interface QuickSubmitPayload {
  raw_text: string
  extracted_url?: string
  platform?: string
  action: string
  options?: Record<string, unknown>
  source_device?: string
}

export interface QuickSubmitResponse {
  status: string
  task_id: string
  platform: string
  extracted_url: string
  action: string
  message?: string
}

export const quickSubmitApi = {
  submit: (payload: QuickSubmitPayload) =>
    api.post<QuickSubmitResponse>('/quick-submit', payload, { timeout: 60000 }),
}

export const ttsApi = {
  status: () => api.get<TtsStatusResponse>('/tts/status', { timeout: 20000 }),
  installRuntime: (variant: TtsRuntimeVariant) =>
    api.post<TtsStatusResponse>('/tts/runtime/install', { variant }, { timeout: 60000 }),
  downloadModels: () =>
    api.post<TtsStatusResponse>('/tts/models/download', undefined, { timeout: 60000 }),
  providers: () => api.get<TtsProvidersResponse>('/tts/providers'),
  saveProviders: (payload: TtsProviderUpdatePayload) =>
    api.put<TtsProvidersResponse>('/tts/providers', payload),
  testProvider: (payload: TtsProviderTestPayload) =>
    api.post<{ ok: boolean; provider_id: string; size: number }>(
      '/tts/providers/test',
      payload,
      { timeout: 120000 },
    ),
  testProviderAudioUrl: (stamp: number) => `${API_BASE}/tts/providers/test/audio?v=${stamp}`,
  voices: () => api.get<{ voices: TtsVoice[] }>('/tts/voices'),
  createVoice: (payload: TtsVoiceCreatePayload) =>
    api.post<TtsVoice>('/tts/voices', payload, { timeout: 180000 }),
  uploadVoice: (
    file: File,
    name: string,
    promptText = '',
    start = 0,
    duration = 10,
  ) =>
    api.post<TtsVoice>('/tts/voices/upload', file, {
      params: {
        name,
        filename: file.name,
        prompt_text: promptText,
        start,
        duration,
      },
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      timeout: 300000,
    }),
  updateVoice: (
    voiceId: string,
    payload: {
      name?: string
      prompt_text?: string
      tags?: string[]
      default_speed?: number
      default_instruct?: string
    },
  ) =>
    api.patch<TtsVoice>(`/tts/voices/${encodeURIComponent(voiceId)}`, payload),
  deleteVoice: (voiceId: string) =>
    api.delete<{ ok: boolean }>(`/tts/voices/${encodeURIComponent(voiceId)}`),
  transcribeVoice: (voiceId: string) =>
    api.post<{ text: string }>(
      `/tts/voices/${encodeURIComponent(voiceId)}/transcribe`,
      undefined,
      { timeout: 120000 },
    ),
  previewVoice: (voiceId: string, payload: { text?: string; speed?: number; instruct?: string }) =>
    api.post<TtsVoicePreview>(
      `/tts/voices/${encodeURIComponent(voiceId)}/preview`,
      payload,
      { timeout: 300000 },
    ),
  previewAudioUrl: (voiceId: string, stamp: number) =>
    `${API_BASE}/tts/voices/${encodeURIComponent(voiceId)}/preview/audio?v=${stamp}`,
  voicePreviewProgress: (voiceId: string) =>
    api.get<TtsVoicePreviewProgress>(
      `/tts/voices/${encodeURIComponent(voiceId)}/preview/progress`,
    ),
  voiceWaveform: (voiceId: string) =>
    api.get<TtsVoiceWaveform>(`/tts/voices/${encodeURIComponent(voiceId)}/waveform`),
  voiceQuality: (voiceId: string, refresh = false) =>
    api.get<TtsVoiceQuality>(`/tts/voices/${encodeURIComponent(voiceId)}/quality`, {
      params: refresh ? { refresh: true } : undefined,
    }),
  optimizeVoice: (
    voiceId: string,
    payload: {
      start?: number
      end?: number
      trim_silence?: boolean
      normalize?: boolean
      denoise?: boolean
    },
  ) =>
    api.post<TtsVoice>(`/tts/voices/${encodeURIComponent(voiceId)}/optimize`, payload, {
      timeout: 120000,
    }),
  restoreVoice: (voiceId: string) =>
    api.post<TtsVoice>(`/tts/voices/${encodeURIComponent(voiceId)}/restore`),
  suggestClips: (path: string, duration = 8) =>
    api.post<{ clips: TtsVoiceClipSuggestion[] }>(
      '/tts/voices/suggest-clips',
      { path, duration },
      { timeout: 60000 },
    ),
  materialWaveform: (path: string) =>
    api.get<TtsVoiceWaveform>('/tts/voices/material-waveform', {
      params: { path },
      timeout: 60000,
    }),
  exportVoiceUrl: (voiceId: string) =>
    `${API_BASE}/tts/voices/${encodeURIComponent(voiceId)}/export`,
  importVoice: (file: File) =>
    api.post<TtsVoice>('/tts/voices/import', file, {
      headers: { 'Content-Type': 'application/zip' },
      timeout: 60000,
    }),
  restoreBuiltins: () =>
    api.post<{ voices: TtsVoice[] }>('/tts/voices/restore-builtins'),
  generate: (payload: TtsGeneratePayload) =>
    api.post<TtsTask>('/tts/generate', payload, { timeout: 30000 }),
  generateDialogue: (payload: TtsDialoguePayload) =>
    api.post<TtsTask>('/tts/generate-dialogue', payload, { timeout: 30000 }),
  tasks: () => api.get<TtsTasksResponse>('/tts/tasks'),
  outputs: (sourceKind: string, sourceRef: string) =>
    api.get<TtsOutputsResponse>('/tts/outputs', {
      params: { source_kind: sourceKind, source_ref: sourceRef },
    }),
  task: (taskId: string) =>
    api.get<TtsTask>(`/tts/tasks/${encodeURIComponent(taskId)}`),
  cancel: (taskId: string) =>
    api.post<TtsTask>(`/tts/tasks/${encodeURIComponent(taskId)}/cancel`),
  segments: (taskId: string) =>
    api.get<TtsSegmentsResponse>(`/tts/tasks/${encodeURIComponent(taskId)}/segments`),
  regenerateSegment: (taskId: string, index: number, text: string) =>
    api.post<TtsTask>(
      `/tts/tasks/${encodeURIComponent(taskId)}/segments/${index}/regenerate`,
      { text },
      { timeout: 300000 },
    ),
  pronunciations: (voiceId = '') =>
    api.get<TtsPronunciationsResponse>('/tts/pronunciations', {
      params: voiceId ? { voice_id: voiceId } : undefined,
    }),
  createPronunciation: (payload: TtsPronunciationPayload) =>
    api.post<TtsPronunciation>('/tts/pronunciations', payload),
  updatePronunciation: (entryId: string, payload: Partial<TtsPronunciationPayload>) =>
    api.patch<TtsPronunciation>(
      `/tts/pronunciations/${encodeURIComponent(entryId)}`,
      payload,
    ),
  deletePronunciation: (entryId: string) =>
    api.delete<{ ok: boolean }>(`/tts/pronunciations/${encodeURIComponent(entryId)}`),
  testPronunciation: (text: string, voiceId = '') =>
    api.post<TtsPronunciationTest>('/tts/pronunciations/test', {
      text,
      voice_id: voiceId,
    }),
  audioUrl: (taskId: string) =>
    `${API_BASE}/tts/tasks/${encodeURIComponent(taskId)}/audio`,
  designPresets: () =>
    api.get<{ presets: TtsVoiceDesignPreset[]; default_sample_text: string }>(
      '/tts/voices/design/presets',
    ),
  designPreview: (payload: TtsVoiceDesignPreviewPayload) =>
    api.post<TtsVoiceDesignPreview>('/tts/voices/design/preview', payload, {
      timeout: 300000,
    }),
  designPreviewAudioUrl: (previewId: string) =>
    `${API_BASE}/tts/voices/design/preview/${encodeURIComponent(previewId)}/audio`,
  designSave: (payload: TtsVoiceDesignSavePayload) =>
    api.post<TtsVoice>('/tts/voices/design', payload, { timeout: 300000 }),
  createVideoDub: (payload: TtsVideoDubPayload) =>
    api.post<TtsVideoDubTask>('/tts/video-dub', payload),
  videoDubTasks: () => api.get<{ tasks: TtsVideoDubTask[] }>('/tts/video-dub/tasks'),
  videoDubTask: (taskId: string) =>
    api.get<TtsVideoDubTask>(`/tts/video-dub/tasks/${encodeURIComponent(taskId)}`),
  videoDubVideoUrl: (taskId: string, download = false) =>
    `${API_BASE}/tts/video-dub/tasks/${encodeURIComponent(taskId)}/video${download ? '?download=true' : ''}`,
  srtUrl: (taskId: string) =>
    `${API_BASE}/tts/tasks/${encodeURIComponent(taskId)}/srt`,
  segmentUrl: (taskId: string, index: number) =>
    `${API_BASE}/tts/tasks/${encodeURIComponent(taskId)}/segments/${index}/audio`,
  fileUrl: (path: string) =>
    `${API_BASE}/tts/file?path=${encodeURIComponent(path)}`,
}

export const highlightsApi = {
  sources: (
    q?: string,
    only: 'all' | 'analyzed' | 'pending' = 'all',
    limit = 60,
    offset = 0,
    series?: string,
    season?: number,
  ) =>
    api.get<HighlightSourcesResponse>('/highlights/sources', {
      params: {
        q: q || undefined,
        only,
        limit,
        offset,
        series: series || undefined,
        season: season ?? undefined,
      },
      timeout: 60000,
    }),
  // 「按剧分组」目录：剧 → 季 → 集数，逐集明细仍走 sources(series, season)
  sourceSeries: () =>
    api.get<HighlightSourceSeriesResponse>('/highlights/source-series', { timeout: 60000 }),
  // 源素材本体是二进制流，直接拼 URL 给 <video>，Range 由后端处理
  sourceUrl: (materialId: string) =>
    `${API_BASE}/highlights/sources/${encodeURIComponent(materialId)}/file`,
  record: (materialId: string) =>
    api.get<HighlightRecord>(`/highlights/${encodeURIComponent(materialId)}`),
  analyze: (materialId: string, force = false) =>
    api.post<HighlightTask>('/highlights/analyze', { material_id: materialId, force }),
  tasks: () => api.get<HighlightTasksResponse>('/highlights/tasks'),
  task: (taskId: string) =>
    api.get<HighlightTask>(`/highlights/tasks/${encodeURIComponent(taskId)}`),
  cancel: (taskId: string) =>
    api.post<HighlightTask>(`/highlights/tasks/${encodeURIComponent(taskId)}/cancel`),
  remove: (materialId: string) => api.delete(`/highlights/${encodeURIComponent(materialId)}`),
  // 缩略图是二进制流，直接拼 URL 给 <img>，不走 axios
  thumbUrl: (materialId: string, index: number) =>
    `${API_BASE}/highlights/thumb?${new URLSearchParams({
      material_id: materialId,
      i: String(index),
    }).toString()}`,

  render: (payload: {
    picks: { material_id: string; i: number }[]
    kind: 'clips' | 'comp'
    ratio: 'v' | 'h'
    resolution: string
    mix: string
    subs: boolean
    hook_first: boolean
    budget: number
    title?: string
  }) => api.post<HighlightRenderTask>('/highlights/render', payload, { timeout: 60000 }),
  renderTasks: () => api.get<HighlightRenderTasksResponse>('/highlights/render/tasks'),
  renderTask: (taskId: string) =>
    api.get<HighlightRenderTask>(`/highlights/render/tasks/${encodeURIComponent(taskId)}`),
  cancelRender: (taskId: string) =>
    api.post<HighlightRenderTask>(
      `/highlights/render/tasks/${encodeURIComponent(taskId)}/cancel`,
    ),
  outputs: () => api.get<HighlightOutputsResponse>('/highlights/outputs', { timeout: 60000 }),
  deleteOutput: (outputId: string) =>
    api.delete(`/highlights/outputs/${encodeURIComponent(outputId)}`),
  revealOutput: (outputId: string, index = 0) =>
    api.post(`/highlights/outputs/${encodeURIComponent(outputId)}/reveal`, null, {
      params: { n: index },
    }),
  openOutputs: () => api.post('/highlights/open-outputs'),
  // 成品是二进制流，同样直接拼 URL 给 <video>，Range 由后端处理
  outputUrl: (outputId: string, index = 0) =>
    `${API_BASE}/highlights/outputs/${encodeURIComponent(outputId)}/file?n=${index}`,

  // ---- 一键出片
  platforms: () => api.get<HighlightPlatformsResponse>('/highlights/platforms'),
  autoPreview: (payload: {
    material_id: string
    platforms: string[]
    per: number
    limit: number
    kind?: 'clips' | 'comp'
    hook_first?: boolean
    preset?: HighlightPreset
  }) =>
    api.post<HighlightAutoPreview>('/highlights/auto/preview', payload, { timeout: 60000 }),
  startAuto: (payload: {
    material_id: string
    platforms: string[]
    per: number
    limit: number
    kind?: 'clips' | 'comp'
    hook_first?: boolean
    preset?: HighlightPreset
    subs: boolean
    sub_style?: HighlightSubStyle
    bundle: boolean
    mix: 'skip' | 'blur' | 'black'
  }) => api.post<HighlightAutoJob>('/highlights/auto', payload, { timeout: 60000 }),
  startAutoBatch: (payload: {
    material_ids: string[]
    platforms: string[]
    per: number
    limit: number
    kind?: 'clips' | 'comp'
    hook_first?: boolean
    preset?: HighlightPreset
    subs: boolean
    sub_style?: HighlightSubStyle
    bundle: boolean
    mix: 'skip' | 'blur' | 'black'
  }) => api.post<HighlightAutoJobsResponse>('/highlights/auto/batch', payload, { timeout: 60000 }),
  autoJobs: () => api.get<HighlightAutoJobsResponse>('/highlights/auto/jobs', { timeout: 60000 }),
  autoJob: (jobId: string) =>
    api.get<HighlightAutoJob>(`/highlights/auto/jobs/${encodeURIComponent(jobId)}`),
  cancelAuto: (jobId: string) =>
    api.post<HighlightAutoJob>(`/highlights/auto/jobs/${encodeURIComponent(jobId)}/cancel`),
  deleteAuto: (jobId: string) =>
    api.delete(`/highlights/auto/jobs/${encodeURIComponent(jobId)}`),
  applyAuto: (jobId: string, payload: {
    picks: { material_id: string; i: number; start_offset?: number; dur: number }[]
    platforms: string[]
  }) =>
    api.post<HighlightAutoJob>(
      `/highlights/auto/jobs/${encodeURIComponent(jobId)}/apply`,
      payload,
      { timeout: 60000 },
    ),
  autoBundle: (jobId: string) =>
    api.post<HighlightAutoBundle & { path: string; size: number; url: string }>(
      `/highlights/auto/jobs/${encodeURIComponent(jobId)}/bundle`,
      null,
      { timeout: 120000 },
    ),
  updateAutoBundle: (
    jobId: string,
    payload: {
      titles: string[]
      desc: string
      tags: string[]
      items: { i: number; title: string; desc: string }[]
    },
  ) =>
    api.patch<HighlightAutoJob>(
      `/highlights/auto/jobs/${encodeURIComponent(jobId)}/bundle`,
      payload,
    ),
  polishAutoBundle: (jobId: string) =>
    api.post<HighlightAutoJob>(
      `/highlights/auto/jobs/${encodeURIComponent(jobId)}/bundle/polish`,
      null,
      { timeout: 120000 },
    ),
  autoBundleUrl: (jobId: string) =>
    `${API_BASE}/highlights/auto/jobs/${encodeURIComponent(jobId)}/bundle.zip`,
  autoJobFileUrl: (jobId: string, index = 0) =>
    `${API_BASE}/highlights/auto/jobs/${encodeURIComponent(jobId)}/file?n=${index}`,
  revealAuto: (jobId: string, index = 0) =>
    api.post(`/highlights/auto/jobs/${encodeURIComponent(jobId)}/reveal`, null, {
      params: { n: index },
    }),
  autoCoverUrl: (jobId: string) =>
    `${API_BASE}/highlights/auto/jobs/${encodeURIComponent(jobId)}/cover`,
}

export const localCapabilityApi = {
  request: (payload: {
    method: string
    path: string
    query?: Record<string, unknown>
    body?: unknown
    /** 单次代理请求超时，缺省 60s；WAN 视频分片由调用方下压到 25s */
    timeout?: number
  }) =>
    api.request({
      method: payload.method,
      // 云端代理的 path 自带 /api，而 axios baseURL 已经是 /api，去掉一层避免重复
      url: payload.path.replace(/^\/api(?=\/|$)/, '') || '/',
      params: payload.query,
      data: payload.body,
      timeout: payload.timeout ?? 60000,
    }),
}

export const imageMakerApi = {
  status: () => api.get<ImageMakerStatus>('/image-maker/status', { timeout: 30000 }),
  downloadOcrModels: () =>
    api.post<ImageMakerStatus>('/image-maker/models/download', undefined, { timeout: 60000 }),
  downloadInpaintModels: () =>
    api.post<ImageMakerStatus>('/image-maker/inpaint/models/download', undefined, {
      timeout: 60000,
    }),
  downloadMattingModels: (model: 'birefnet' | 'ppmattingv2' = 'birefnet') =>
    api.post<ImageMakerStatus>('/image-maker/matting/models/download', undefined, {
      params: { model },
      timeout: 60000,
    }),
  items: () => api.get<ImageMakerItemsResponse>('/image-maker/items'),
  getItem: (itemId: string) =>
    api.get<ImageMakerItem>(`/image-maker/items/${encodeURIComponent(itemId)}`),
  // 图片字节直接走 body，与 /analyze 一致，不组 multipart
  createItem: (file: File, name: string) =>
    api.post<ImageMakerItem>('/image-maker/items', file, {
      params: { name },
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      timeout: 120000,
    }),
  createFromSource: (payload: { source_kind: 'download' | 'material'; source_ref: string }) =>
    api.post<ImageMakerItem>('/image-maker/items/from-source', payload, { timeout: 120000 }),
  saveOutput: (itemId: string, blob: Blob, format: 'png' | 'jpeg', name: string) =>
    api.post<ImageMakerSaveOutputResponse>(`/image-maker/items/${encodeURIComponent(itemId)}/save-output`, blob, {
      params: { format, name },
      headers: { 'Content-Type': blob.type || 'application/octet-stream' },
      timeout: 60000,
    }),
  prepareItem: (itemId: string, force = false) =>
    api.post<ImageMakerItem>(`/image-maker/items/${encodeURIComponent(itemId)}/prepare`, undefined, {
      // 首次要建 LaMa 会话，实测可到一分钟以上
      params: force ? { force: true } : undefined,
      timeout: 300000,
    }),
  // 按当前标记为替换的行重算底图；其余区域保持原图像素
  eraseItem: (itemId: string) =>
    api.post<ImageMakerItem>(`/image-maker/items/${encodeURIComponent(itemId)}/erase`, undefined, {
      timeout: 300000,
    }),
  brushEraseItem: (itemId: string, maskBlob: Blob) =>
    api.post<ImageMakerItem>(`/image-maker/items/${encodeURIComponent(itemId)}/brush-erase`, maskBlob, {
      headers: { 'Content-Type': maskBlob.type || 'image/png' },
      timeout: 300000,
    }),
  matteItem: (
    itemId: string,
    payload: {
      model?: 'birefnet' | 'ppmattingv2'
      roi?: number[] | null
      decontaminate?: boolean
      feather?: number
      erode?: number
      force?: boolean
    },
  ) =>
    api.post<ImageMakerItem>(`/image-maker/items/${encodeURIComponent(itemId)}/matting`, payload, {
      timeout: 300000,
    }),
  updateItem: (itemId: string, payload: { name?: string; lines?: ImageMakerLine[] }) =>
    api.patch<ImageMakerItem>(`/image-maker/items/${encodeURIComponent(itemId)}`, payload, {
      timeout: 30000,
    }),
  deleteItem: (itemId: string) =>
    api.delete<{ ok: boolean }>(`/image-maker/items/${encodeURIComponent(itemId)}`),
  rotateItem: (itemId: string, degrees: 90 | 180 | 270) =>
    api.post<ImageMakerItem>(`/image-maker/items/${encodeURIComponent(itemId)}/rotate`, {
      degrees,
    }),
  itemFileUrl: (itemId: string, stage: 'source' | 'base' | 'matte', stamp: string) =>
    `${API_BASE}/image-maker/items/${encodeURIComponent(itemId)}/file?${new URLSearchParams({
      stage,
      v: stamp,
    }).toString()}`,
}

export const ebooksApi = {
  list: (params?: {
    q?: string
    format?: string
    source_type?: string
    read_status?: string
    sort?: string
    page?: number
    page_size?: number
  }) => api.get<EbookListResponse>('/ebooks', { params }),
  get: (bookId: string) => api.get<{ book: EbookItem }>(`/ebooks/${encodeURIComponent(bookId)}`),
  update: (
    bookId: string,
    payload: { title?: string; author?: string; publisher?: string; description?: string; tags?: string[] },
  ) => api.patch<{ book: EbookItem }>(`/ebooks/${encodeURIComponent(bookId)}`, payload),
  remove: (bookId: string) => api.delete<{ ok: boolean }>(`/ebooks/${encodeURIComponent(bookId)}`),
  enrich: (bookId: string) =>
    api.post<{ book: EbookItem; updated: boolean }>(`/ebooks/${encodeURIComponent(bookId)}/enrich`, undefined, {
      timeout: 30000,
    }),
  upload: (file: File) =>
    api.post<{ book: EbookItem; created: boolean }>('/ebooks/upload', file, {
      params: { filename: file.name },
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      timeout: 120000,
    }),
  scan: (directory: string, recursive = true) =>
    api.post<{ added: EbookItem[]; added_count: number; skipped_count: number; errors: string[] }>(
      '/ebooks/scan',
      { directory, recursive },
      { timeout: 120000 },
    ),
  saveProgress: (
    bookId: string,
    payload: { cfi?: string | null; page?: number | null; scroll_offset?: number | null; percent: number },
  ) => api.put<{ book: EbookItem }>(`/ebooks/${encodeURIComponent(bookId)}/progress`, payload),
  listBookmarks: (bookId: string) =>
    api.get<{ items: EbookBookmark[] }>(`/ebooks/${encodeURIComponent(bookId)}/bookmarks`),
  addBookmark: (
    bookId: string,
    payload: { location: string; label?: string; excerpt?: string; note?: string; color?: string },
  ) => api.post<{ bookmark: EbookBookmark }>(`/ebooks/${encodeURIComponent(bookId)}/bookmarks`, payload),
  removeBookmark: (bookId: string, bookmarkId: string) =>
    api.delete<{ ok: boolean }>(
      `/ebooks/${encodeURIComponent(bookId)}/bookmarks/${encodeURIComponent(bookmarkId)}`,
    ),
  listDownloads: (limit = 50) =>
    api.get<{ items: EbookDownloadTask[] }>('/ebooks/downloads', { params: { limit } }),
  startDownload: (payload: {
    url: string
    title?: string
    author?: string
    cover_url?: string
    source_type?: 'url' | 'opds'
  }) => api.post<{ task: EbookDownloadTask }>('/ebooks/download', payload),
  retryDownload: (taskId: string) =>
    api.post<{ task: EbookDownloadTask }>(`/ebooks/downloads/${encodeURIComponent(taskId)}/retry`),
  deleteDownload: (taskId: string) =>
    api.delete<{ ok: boolean }>(`/ebooks/downloads/${encodeURIComponent(taskId)}`),
  listOpdsSources: () => api.get<{ items: OpdsSource[] }>('/ebooks/opds/sources'),
  createOpdsSource: (payload: { name: string; url: string; username?: string; password?: string }) =>
    api.post<{ source: OpdsSource }>('/ebooks/opds/sources', payload),
  deleteOpdsSource: (sourceId: string) =>
    api.delete<{ ok: boolean }>(`/ebooks/opds/sources/${encodeURIComponent(sourceId)}`),
  browseOpds: (params: { source_id: string; url?: string; q?: string }) =>
    api.get<OpdsBrowseResponse>('/ebooks/opds/browse', { params, timeout: 30000 }),
  searchOnline: (params: { q: string; sources?: string; format?: string; lang?: string }) =>
    api.get<EbookSearchResponse>('/ebooks/search', { params, timeout: 35000 }),
  translateCapabilities: () =>
    api.get<EbookTranslateCapabilities>('/ebooks/translate/capabilities'),
  translate: (payload: {
    texts: string[]
    source_lang?: string
    target_lang?: string
    engine?: EbookTranslateEngine
    glossary?: Record<string, string>
  }) => api.post<EbookTranslateResponse>('/ebooks/translate', payload, { timeout: 90000 }),
  startBilingualExport: (
    bookId: string,
    payload: {
      source_lang?: string
      target_lang?: string
      engine?: EbookTranslateEngine
      auto_ingest?: boolean
      glossary?: Record<string, string>
    },
  ) =>
    api.post<{ job: EbookBilingualExportJob }>(
      `/ebooks/${encodeURIComponent(bookId)}/export-bilingual`,
      payload,
    ),
  listBilingualExports: (bookId?: string) =>
    api.get<{ items: EbookBilingualExportJob[] }>('/ebooks/bilingual-exports', {
      params: bookId ? { book_id: bookId } : undefined,
    }),
  getBilingualExport: (jobId: string) =>
    api.get<{ job: EbookBilingualExportJob }>(
      `/ebooks/bilingual-exports/${encodeURIComponent(jobId)}`,
    ),
  cancelBilingualExport: (jobId: string) =>
    api.post<{ job: EbookBilingualExportJob }>(
      `/ebooks/bilingual-exports/${encodeURIComponent(jobId)}/cancel`,
    ),
  bilingualExportDownloadUrl: (jobId: string) =>
    `${API_BASE}/ebooks/bilingual-exports/${encodeURIComponent(jobId)}/download`,
  aiSummary: (bookId: string, payload: { mode: 'page' | 'book'; content?: string }) =>
    api.post<EbookAiSummaryResponse>(
      `/ebooks/${encodeURIComponent(bookId)}/ai/summary`,
      payload,
      { timeout: 90000 },
    ),
  aiAsk: (
    bookId: string,
    payload: { question: string; history?: Array<{ role: 'user' | 'assistant'; content: string }> },
  ) =>
    api.post<EbookAiAskResponse>(
      `/ebooks/${encodeURIComponent(bookId)}/ai/ask`,
      payload,
      { timeout: 90000 },
    ),
  fileUrl: (bookId: string, download = false) =>
    `${API_BASE}/ebooks/${encodeURIComponent(bookId)}/file${download ? '?download=1' : ''}`,
  previewUrl: (url: string, format?: string) =>
    `${API_BASE}/ebooks/preview?${new URLSearchParams({
      url,
      ...(format ? { format } : {}),
    }).toString()}`,
  coverUrl: (bookId: string) => `${API_BASE}/ebooks/${encodeURIComponent(bookId)}/cover`,
}

export interface WorkflowRule {
  id: string
  name: string
  trigger: string
  filter_platform: string
  filter_type: string
  filter_keyword: string
  actions: string[]
  collection_id: string
  enabled: boolean
  total_runs: number
  total_processed: number
  last_run_at: string
  created_at: string
}

export interface WorkflowRunRecord {
  id: string
  rule_id: string
  rule_name: string
  trigger: string
  matched_count: number
  items: Array<{
    id: string
    title: string
    outcomes: Record<string, string>
  }>
  ran_at: string
}

export const workflowApi = {
  list: () =>
    api.get<{
      rules: WorkflowRule[]
      runs: WorkflowRunRecord[]
      presets: Array<{ id: string; name: string; trigger: string; actions: string[] }>
    }>('/workflows'),
  create: (payload: {
    name: string
    trigger: string
    filter_platform?: string
    filter_type?: string
    filter_keyword?: string
    actions: string[]
    collection_id?: string
  }) => api.post<WorkflowRule>('/workflows', payload),
  createFromPreset: (presetId: string) =>
    api.post<WorkflowRule>(`/workflows/presets/${encodeURIComponent(presetId)}`),
  update: (ruleId: string, patch: Partial<WorkflowRule>) =>
    api.patch<WorkflowRule>(`/workflows/${encodeURIComponent(ruleId)}`, patch),
  delete: (ruleId: string) =>
    api.delete<{ status: string; id: string }>(`/workflows/${encodeURIComponent(ruleId)}`),
  run: (ruleId: string, ignoreSeen = false) =>
    api.post<WorkflowRunRecord>(`/workflows/${encodeURIComponent(ruleId)}/run`, null, {
      params: { ignore_seen: ignoreSeen },
      timeout: 120000,
    }),
}

export interface GlobalSearchHit {
  id: string
  kind: 'material' | 'article' | 'creator' | 'knowledge' | 'ebook'
  tab: string
  title: string
  subtitle: string
  url: string
}

export interface SystemHealthResponse {
  tools: Record<string, unknown>
  storage: {
    data_dir: string
    data_bytes: number
    data_files: number
    runtime_dir: string
    runtime_bytes: number
    runtime_files: number
    cleanable_files: number
    cleanable_bytes: number
  }
  backup_files: string[]
}

export const systemOpsApi = {
  health: () => api.get<SystemHealthResponse>('/system-ops/health'),
  cleanup: () =>
    api.post<{ removed_files: number; freed_bytes: number }>('/system-ops/cleanup'),
  exportBackupUrl: () => `${API_BASE}/system-ops/backup/export`,
  restoreBackup: (file: File) =>
    api.post<{ restored: string[]; skipped: string[] }>(
      '/system-ops/backup/restore',
      file,
      { headers: { 'Content-Type': 'application/zip' } },
    ),
  globalSearch: (q: string, limit = 30) =>
    api.get<{ query: string; total: number; items: GlobalSearchHit[] }>(
      '/system-ops/global-search',
      { params: { q, limit } },
    ),
  recreateScript: (id: string, style: 'spoken' | 'summary' | 'thread' = 'spoken') =>
    api.post<{
      id: string
      title: string
      style: string
      used_llm: boolean
      script: string
      char_count: number
    }>('/system-ops/recreate-script', { id, style }, { timeout: 60000 }),
}

export const obsApi = {
  status: () => api.get<ObsStatus>('/obs/status'),
  settings: () => api.get<ObsSettings>('/obs/settings'),
  saveSettings: (payload: Partial<ObsSettings>) =>
    api.put<{ settings: ObsSettings; status: ObsStatus }>('/obs/settings', payload),
  connect: () => api.post<ObsStatus>('/obs/connect', {}, { timeout: 15000 }),
  disconnect: () => api.post<ObsStatus>('/obs/disconnect', {}),
  controlStream: (action: 'start' | 'stop') =>
    api.post<ObsStatus>('/obs/stream', { action }),
  controlRecord: (action: 'start' | 'stop') =>
    api.post<ObsStatus>('/obs/record', { action }),
  controlReplayBuffer: (action: 'start' | 'stop' | 'save') =>
    api.post<ObsStatus>('/obs/replay-buffer', { action }),
  switchScene: (scene_name: string) =>
    api.post<ObsStatus>('/obs/scene', { scene_name }),
  removeRecord: (recordId: string) =>
    api.delete<{ ok: boolean }>(`/obs/records/${encodeURIComponent(recordId)}`),
  getLyricsOverlay: () => api.get<ObsLyricsOverlayState>('/obs/overlay/lyrics'),
  updateLyricsOverlay: (payload: Partial<ObsLyricsOverlayState>) =>
    api.post<ObsLyricsOverlayState>('/obs/overlay/lyrics', payload),
}

export default api
