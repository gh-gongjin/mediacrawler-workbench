import axios from 'axios'
import { getPrivateAccessToken, isPrivateApiUrl } from './privateAccess'

const extApi = axios.create({
  baseURL: '/api',
  timeout: 30000,
  headers: { 'Content-Type': 'application/json' },
})

extApi.interceptors.request.use((config) => {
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

export interface TagFilterConfig {
  enabled: boolean
  match_title: boolean
  strong_enabled: boolean
  rules: string[]
  strong_rules: string[]
  aliases: Record<string, string[]>
  tag_translations: Record<string, string>
  invalid_rules?: string[]
}

export interface BackupImportReport {
  version: number
  exported_at: string
  content_favorites: { added: number; updated: number }
  creator_favorites: { added: number; skipped: number }
  tag_filter: { rules_added: number }
  reading_progress: { merged: number }
  private_favorites?: { added: number; skipped: number }
  source_plugin_configs?: { merged: number }
  source_plugins?: { added: number; skipped: number }
  credentials_restored: boolean
}

export const tagFilterApi = {
  getConfig: async (): Promise<TagFilterConfig> => {
    const { data } = await extApi.get<TagFilterConfig>('/tag-filter/config')
    return data
  },
  updateConfig: async (payload: Omit<TagFilterConfig, 'invalid_rules'>): Promise<TagFilterConfig> => {
    const { data } = await extApi.put<TagFilterConfig>('/tag-filter/config', payload)
    return data
  },
  testFilter: async (
    items: Array<Record<string, unknown>>,
    config?: Omit<TagFilterConfig, 'invalid_rules'>,
  ) => {
    const { data } = await extApi.post<{
      items: Array<Record<string, unknown>>
      filtered_count: number
      invalid_rules: string[]
    }>('/tag-filter/test', { items, config })
    return data
  },
  translateTags: async (tags: string[]) => {
    const { data } = await extApi.post<{
      items: Array<{ tag: string; translated: string; matched: boolean }>
    }>('/tag-filter/translate', { tags })
    return data.items ?? []
  },
}

export const backupApi = {
  exportBackup: async (password?: string, includeCredentials = false) => {
    const res = await extApi.post<Blob>(
      '/data/backup/export',
      { password: password || null, include_credentials: includeCredentials },
      { responseType: 'blob' },
    )
    const disposition = String(res.headers['content-disposition'] || '')
    const match = disposition.match(/filename="?([^"]+)"?/)
    const filename = match?.[1] || 'media-workbench-backup.mwbak'
    return { blob: res.data, filename }
  },
  importBackup: async (
    file: File,
    password?: string,
    restoreCredentials = false,
  ): Promise<BackupImportReport> => {
    const buffer = await file.arrayBuffer()
    const bytes = new Uint8Array(buffer)
    let binary = ''
    for (let i = 0; i < bytes.length; i++) {
      binary += String.fromCharCode(bytes[i])
    }
    const archive_b64 = btoa(binary)
    const { data } = await extApi.post<{ ok: boolean; report: BackupImportReport }>(
      '/data/backup/import',
      { archive_b64, password: password || null, restore_credentials: restoreCredentials },
    )
    return data.report
  },
}

export interface SourcePluginManifest {
  id?: string
  name?: string
  version?: string
  kind?: string
  description?: string
  category?: string
  homepage?: string
  domains?: string[]
  linkPatterns?: string[]
  idPattern?: string
  metadataOnly?: boolean
  networkMode?: string
  hasReverseSearch?: boolean
  hasComments?: boolean
  feeds?: Array<{ key: string; label: string }>
  defaultFeed?: string
}

export interface SourcePluginHealth {
  status: 'ok' | 'fail' | 'unknown'
  latency_ms: number
  error: string
  checked_at: string
}

export interface SourceHealthStatus {
  running: boolean
  checking_now: boolean
  interval_sec: number
  total: number
  completed: number
  ok_count: number
  fail_count: number
  active_ids: string[]
  started_at: string
  finished_at: string
}

export interface SourcePluginInfo {
  id: string
  manifest: SourcePluginManifest
  valid: boolean
  enabled?: boolean
  pinned?: boolean
  is_popular?: boolean
  is_frequent?: boolean
  popularity_score?: number
  description?: string
  category_label?: string
  health?: SourcePluginHealth
  error?: string
}

export interface MobileTunnelStatus {
  status: 'stopped' | 'downloading' | 'starting' | 'running' | 'error'
  base_url: string
  public_url: string
  port: number
  started_at: string
  error: string
  binary_ready: boolean
}

export function normalizeDomainUrl(domain: string): string {
  const raw = String(domain || '').trim()
  if (!raw) return ''
  if (/^https?:\/\//i.test(raw)) return raw
  const clean = raw.replace(/^\*+\./, '').replace(/^\.+/, '').trim()
  if (!clean || clean.includes(' ')) return ''
  return `https://${clean}`
}

export function getPluginSiteUrl(manifest?: SourcePluginManifest): string {
  if (!manifest) return ''
  const homepage = String(manifest.homepage || '').trim()
  if (/^https?:\/\//i.test(homepage)) return homepage
  for (const domain of manifest.domains ?? []) {
    const url = normalizeDomainUrl(domain)
    if (url) return url
  }
  return ''
}

export function proxySourceImageUrl(sourceId: string, url?: string): string {
  const raw = String(url || '').trim()
  if (!raw || !sourceId || !/^https?:\/\//i.test(raw)) return raw
  return `/api/sources/${encodeURIComponent(sourceId)}/image?url=${encodeURIComponent(raw)}`
}

function buildHeaderQuerySuffix(headers?: Record<string, string>): string {
  if (!headers) return ''
  let suffix = ''
  const referer = headers.Referer || headers.referer || ''
  const origin = headers.Origin || headers.origin || ''
  if (referer) suffix += `&referer=${encodeURIComponent(referer)}`
  if (origin) suffix += `&origin=${encodeURIComponent(origin)}`
  return suffix
}

export function proxySourceHlsUrl(
  sourceId: string,
  url: string,
  headers?: Record<string, string>,
): string {
  const raw = String(url || '').trim()
  const lower = raw.toLowerCase()
  if (!raw || !sourceId || !/^https?:\/\//i.test(raw) || (!lower.includes('.m3u8') && !lower.includes('/hls/'))) {
    return raw
  }
  return `/api/sources/${encodeURIComponent(sourceId)}/hls?url=${encodeURIComponent(raw)}${buildHeaderQuerySuffix(headers)}`
}

export function proxySourceMediaUrl(
  sourceId: string,
  url: string,
  headers?: Record<string, string>,
): string {
  const raw = String(url || '').trim()
  if (!raw || !sourceId || !/^https?:\/\//i.test(raw)) return raw
  return `/api/sources/${encodeURIComponent(sourceId)}/media?url=${encodeURIComponent(raw)}${buildHeaderQuerySuffix(headers)}`
}

export const sourcePluginsApi = {
  list: async (): Promise<SourcePluginInfo[]> => {
    const { data } = await extApi.get<{ plugins: SourcePluginInfo[] }>('/sources')
    return data.plugins ?? []
  },
  install: async (id: string, code: string) => {
    const { data } = await extApi.post<{ id: string; manifest: SourcePluginManifest }>(
      '/sources/install',
      { id, code },
    )
    return data
  },
  exportBundle: async (includeConfigs = true, includeCookies = false) => {
    const res = await extApi.get<Blob>('/sources/export-bundle', {
      params: { include_configs: includeConfigs, include_cookies: includeCookies },
      responseType: 'blob',
    })
    const disposition = String(res.headers['content-disposition'] || '')
    const match = disposition.match(/filename="?([^"]+)"?/)
    const filename = match?.[1] || 'shiliu-source-plugins.zip'
    return { blob: res.data, filename }
  },
  importBundle: async (file: File, restoreConfigs = true, restoreCookies = false) => {
    const buffer = await file.arrayBuffer()
    const bytes = new Uint8Array(buffer)
    let binary = ''
    for (let i = 0; i < bytes.length; i++) {
      binary += String.fromCharCode(bytes[i])
    }
    const { data } = await extApi.post<{
      ok: boolean
      imported_count: number
      failed_count: number
      config_restored_count: number
      failed: Array<{ id: string; error: string }>
    }>(
      '/sources/import-bundle',
      {
        archive_b64: btoa(binary),
        restore_configs: restoreConfigs,
        restore_cookies: restoreCookies,
      },
      { timeout: 120000 },
    )
    return data
  },
  remove: async (id: string) => {
    await extApi.delete(`/sources/${encodeURIComponent(id)}`)
  },
  invoke: async (
    id: string,
    action:
      | 'search'
      | 'detail'
      | 'media'
      | 'reverseSearch'
      | 'comments'
      | 'textChapter'
      | 'chapter'
      | 'resolveImage'
      | 'onlineGame'
      | 'gameResources'
      | 'resolveGameResource'
      | 'tavernAsset',
    params: Record<string, unknown> = {},
  ) => {
    const { data } = await extApi.post<{ ok: boolean; result: unknown }>(
      `/sources/${encodeURIComponent(id)}/invoke`,
      { action, params },
    )
    return data.result
  },
  getGlobalConfig: async () => {
    const { data } = await extApi.get<{
      default_proxy_url: string
      health_interval_sec: number
      detected_system_proxy?: string
    }>('/sources/global-config')
    return data
  },
  detectSystemProxy: async () => {
    const { data } = await extApi.get<{
      proxy_url: string
      source: 'system' | 'env' | 'local_port' | 'none'
    }>('/sources/detect-proxy')
    return data
  },
  getLanAccess: async () => {
    const { data } = await extApi.get<{
      primary_url: string
      urls: string[]
      mdns_url?: string
      mdns_display?: string
      port: number
      token_required?: boolean
    }>('/sources/lan-access')
    return data
  },
  getMobileTunnel: async (): Promise<MobileTunnelStatus> => {
    const { data } = await extApi.get<MobileTunnelStatus>('/sources/mobile-tunnel')
    return data
  },
  startMobileTunnel: async (): Promise<MobileTunnelStatus> => {
    const { data } = await extApi.post<MobileTunnelStatus>(
      '/sources/mobile-tunnel/start',
      {},
      { timeout: 210000 },
    )
    return data
  },
  stopMobileTunnel: async (): Promise<MobileTunnelStatus> => {
    const { data } = await extApi.post<MobileTunnelStatus>('/sources/mobile-tunnel/stop')
    return data
  },
  saveGlobalConfig: async (payload: {
    default_proxy_url?: string
    health_interval_sec?: number
  }) => {
    const { data } = await extApi.put<{
      default_proxy_url: string
      health_interval_sec: number
    }>('/sources/global-config', payload)
    return data
  },
  testProxy: async (proxyUrl?: string) => {
    const { data } = await extApi.post<{
      ok: boolean
      status: number
      latency_ms: number
      used_proxy?: string
      error: string
    }>('/sources/test-proxy', { proxy_url: proxyUrl || null }, { timeout: 15000 })
    return data
  },
  getPluginConfig: async (id: string) => {
    const { data } = await extApi.get<{
      cookie: string
      proxy_url: string
      enabled: boolean
      pinned?: boolean
    }>(`/sources/${encodeURIComponent(id)}/config`)
    return data
  },
  savePluginConfig: async (
    id: string,
    payload: { cookie?: string; proxy_url?: string; enabled?: boolean; pinned?: boolean },
  ) => {
    const { data } = await extApi.put<{
      cookie: string
      proxy_url: string
      enabled: boolean
      pinned?: boolean
    }>(`/sources/${encodeURIComponent(id)}/config`, payload)
    return data
  },
  browserLogin: async (id: string) => {
    const { data } = await extApi.post<{
      ok: boolean
      cookie: string
      cookie_count: number
      url: string
    }>(`/sources/${encodeURIComponent(id)}/browser-login`, {}, { timeout: 200000 })
    return data
  },
  resolveLink: async (input: string) => {
    const { data } = await extApi.post<{
      matched: boolean
      match_type?: 'url' | 'code'
      plugin_id?: string
      plugin_name?: string
      item_id?: string
      code_kind?: string
      code?: string
      preferred_kind?: string
    }>('/sources/resolve-link', { input })
    return data
  },
  importManifest: async (manifestUrl: string) => {
    const { data } = await extApi.post<{
      ok: boolean
      total: number
      imported_count: number
      failed_count: number
    }>('/sources/import-remote-manifest', { manifest_url: manifestUrl }, { timeout: 120000 })
    return data
  },
  getHealthStatus: async (): Promise<SourceHealthStatus> => {
    const { data } = await extApi.get<SourceHealthStatus>('/sources/health-status')
    return data
  },
  checkAllHealth: async (onlyEnabled = true, background = false) => {
    const { data } = await extApi.post<{
      ok: boolean
      checked?: number
      total?: number
      ok_count?: number
      fail_count?: number
      checked_at?: string
      started?: boolean
      busy?: boolean
      checking_now?: boolean
    }>('/sources/health-check', { only_enabled: onlyEnabled, background }, { timeout: background ? 15000 : 180000 })
    return data
  },
  checkOneHealth: async (id: string) => {
    const { data } = await extApi.post<{ ok: boolean; health: SourcePluginHealth }>(
      `/sources/${encodeURIComponent(id)}/health-check`,
      {},
      { timeout: 20000 },
    )
    return data.health
  },
}

export interface OfflineGalleryItem {
  id: string
  title: string
  source_id?: string
  source_name?: string
  media_kind?: 'gallery' | 'video' | 'audio' | 'novel'
  media_path?: string
  media_url?: string
  image_paths: string[]
  preview_urls: string[]
  page_count: number
  char_count?: number
  created_at: string
}

export interface PrivateFavoriteItem {
  source_id: string
  source_name: string
  item_id: string
  title: string
  author: string
  cover: string
  kind: string
  tags: string[]
  pages: string[]
  group?: string
  last_chapter_count?: number
  latest_chapter_title?: string
  unread_updates?: number
  last_checked_at?: string
  saved_at: string
}

export interface PrivateHistoryItem {
  source_id: string
  source_name: string
  item_id: string
  title: string
  author: string
  cover: string
  kind: string
  tags: string[]
  pages: string[]
  viewed_at: string
}

export interface ReadingProgressRecord {
  page: number
  total_pages: number
  mode: 'single' | 'double' | 'webtoon'
  chapter_index?: number
  scroll_ratio?: number
  updated_at: string
}

export const galleryApi = {
  listAllProgress: async (): Promise<Record<string, ReadingProgressRecord>> => {
    const { data } = await extApi.get<{ items: Record<string, ReadingProgressRecord> }>(
      '/gallery/progress',
    )
    return data.items ?? {}
  },
  getProgress: async (itemKey: string) => {
    const { data } = await extApi.get<ReadingProgressRecord>(
      `/gallery/progress/${encodeURIComponent(itemKey)}`,
    )
    return data
  },
  saveProgress: async (
    itemKey: string,
    payload: {
      page: number
      total_pages: number
      mode: 'single' | 'double' | 'webtoon'
      chapter_index?: number
      scroll_ratio?: number
    },
  ) => {
    const { data } = await extApi.put(`/gallery/progress/${encodeURIComponent(itemKey)}`, payload)
    return data
  },
  exportArchive: async (payload: {
    title: string
    image_paths: string[]
    format: 'cbz' | 'pdf'
  }) => {
    const res = await extApi.post<Blob>('/gallery/export', payload, { responseType: 'blob' })
    return res.data
  },
  listOffline: async (): Promise<OfflineGalleryItem[]> => {
    const { data } = await extApi.get<{ items: OfflineGalleryItem[] }>('/gallery/offline')
    return data.items ?? []
  },
  deleteOffline: async (itemId: string) => {
    await extApi.delete(`/gallery/offline/${encodeURIComponent(itemId)}`)
  },
  downloadOffline: async (payload: {
    item_key: string
    title: string
    urls: string[]
    source_id?: string
  }) => {
    const { data } = await extApi.post<{ ok: boolean; item: OfflineGalleryItem }>(
      '/gallery/download',
      payload,
      { timeout: 120000 },
    )
    return data.item
  },
  importCbz: async (title: string, file: File) => {
    const buffer = await file.arrayBuffer()
    const bytes = new Uint8Array(buffer)
    let binary = ''
    for (let i = 0; i < bytes.length; i++) {
      binary += String.fromCharCode(bytes[i])
    }
    const { data } = await extApi.post<{ ok: boolean; item: OfflineGalleryItem }>(
      '/gallery/import-cbz',
      { title, archive_b64: btoa(binary) },
      { timeout: 60000 },
    )
    return data.item
  },
  listFavorites: async (): Promise<PrivateFavoriteItem[]> => {
    const { data } = await extApi.get<{ items: PrivateFavoriteItem[] }>('/gallery/favorites')
    return data.items ?? []
  },
  addFavorite: async (payload: Omit<PrivateFavoriteItem, 'saved_at'>) => {
    const { data } = await extApi.post<{ ok: boolean; item: PrivateFavoriteItem }>(
      '/gallery/favorites',
      payload,
    )
    return data.item
  },
  removeFavorite: async (sourceId: string, itemId: string) => {
    await extApi.delete(
      `/gallery/favorites/${encodeURIComponent(sourceId)}/${encodeURIComponent(itemId)}`,
    )
  },
  checkFavoriteUpdates: async () => {
    const { data } = await extApi.post<{
      ok: boolean
      checked: number
      updated_count: number
      items: PrivateFavoriteItem[]
    }>('/gallery/favorites/check-updates', {}, { timeout: 60000 })
    return data
  },
  markFavoriteRead: async (sourceId: string, itemId: string) => {
    await extApi.post(
      `/gallery/favorites/${encodeURIComponent(sourceId)}/${encodeURIComponent(itemId)}/mark-read`,
    )
  },
  updateFavoriteGroup: async (sourceId: string, itemId: string, group: string) => {
    await extApi.patch(
      `/gallery/favorites/${encodeURIComponent(sourceId)}/${encodeURIComponent(itemId)}/group`,
      { group },
    )
  },
  downloadMedia: async (payload: {
    item_key: string
    title: string
    url: string
    media_kind: 'video' | 'audio'
    source_id?: string
  }) => {
    const { data } = await extApi.post<{ ok: boolean; item: OfflineGalleryItem }>(
      '/gallery/download-media',
      payload,
      { timeout: 190000 },
    )
    return data.item
  },
  downloadNovel: async (payload: {
    source_id: string
    item_id: string
    item_key?: string
    title?: string
    max_chapters?: number
  }) => {
    const { data } = await extApi.post<{ ok: boolean; item: OfflineGalleryItem }>(
      '/gallery/download-novel',
      payload,
      { timeout: 180000 },
    )
    return data.item
  },
  listHistory: async (): Promise<PrivateHistoryItem[]> => {
    const { data } = await extApi.get<{ items: PrivateHistoryItem[] }>('/gallery/history')
    return data.items ?? []
  },
  recordHistory: async (payload: Omit<PrivateHistoryItem, 'viewed_at'>) => {
    await extApi.post('/gallery/history', payload)
  },
  clearHistory: async () => {
    await extApi.delete('/gallery/history')
  },
  generateSubtitleForPath: async (relPath: string) => {
    const { data } = await extApi.post('/subtitles/generate', {
      path: relPath,
      target: 'zh',
    })
    return data
  },
  listTasks: async (): Promise<OfflineTaskListResponse> => {
    const { data } = await extApi.get<OfflineTaskListResponse>('/gallery/tasks')
    return data
  },
  enqueueTask: async (payload: {
    kind: 'gallery' | 'novel' | 'video' | 'audio'
    title: string
    item_key?: string
    source_id?: string
    source_name?: string
    item_id?: string
    episode_id?: string
    urls?: string[]
    media_url?: string
    stream_headers?: Record<string, string>
    max_pages?: number
    max_chapters?: number
  }): Promise<OfflineDownloadTask> => {
    const { data } = await extApi.post<{ ok: boolean; task: OfflineDownloadTask }>(
      '/gallery/tasks',
      payload,
    )
    return data.task
  },
  enqueueSeriesMediaTasks: async (payload: {
    source_id: string
    source_name?: string
    item_id: string
    title: string
    media_kind: 'video' | 'audio'
    episodes: Array<{ id: string; title?: string; url?: string }>
  }): Promise<{ tasks: OfflineDownloadTask[]; count: number }> => {
    const { data } = await extApi.post<{
      ok: boolean
      tasks: OfflineDownloadTask[]
      count: number
    }>('/gallery/tasks/media-series', payload)
    return { tasks: data.tasks ?? [], count: data.count ?? 0 }
  },
  retryTask: async (taskId: string): Promise<OfflineDownloadTask> => {
    const { data } = await extApi.post<{ ok: boolean; task: OfflineDownloadTask }>(
      `/gallery/tasks/${taskId}/retry`,
    )
    return data.task
  },
  cancelTask: async (taskId: string) => {
    await extApi.post(`/gallery/tasks/${encodeURIComponent(taskId)}/cancel`)
  },
  deleteTask: async (taskId: string) => {
    await extApi.delete(`/gallery/tasks/${encodeURIComponent(taskId)}`)
  },
  clearFinishedTasks: async () => {
    const { data } = await extApi.post<{ ok: boolean; removed: number }>('/gallery/tasks/clear-finished')
    return data.removed
  },
  getTranslateConfig: async (): Promise<ComicTranslateConfig> => {
    const { data } = await extApi.get<ComicTranslateConfig>('/gallery/translate-config')
    return data
  },
  saveTranslateConfig: async (payload: Partial<ComicTranslateConfig>): Promise<ComicTranslateConfig> => {
    const { data } = await extApi.put<ComicTranslateConfig>('/gallery/translate-config', payload)
    return data
  },
  translatePage: async (payload: {
    image_path?: string
    image_url?: string
    source_id?: string
    target_lang?: 'zh-CN' | 'zh-TW' | 'en'
    layout_mode?: 'auto' | 'vertical' | 'horizontal'
    style?: 'natural' | 'faithful' | 'literary'
    force?: boolean
  }): Promise<ComicTranslatePageResult> => {
    const { data } = await extApi.post<ComicTranslatePageResult>('/gallery/translate-page', payload, {
      timeout: 150000,
    })
    return data
  },
  translateBook: async (payload: {
    offline_item_id: string
    target_lang?: 'zh-CN' | 'zh-TW' | 'en'
    layout_mode?: 'auto' | 'vertical' | 'horizontal'
    style?: 'natural' | 'faithful' | 'literary'
  }): Promise<ComicTranslateJob> => {
    const { data } = await extApi.post<{ ok: boolean; job: ComicTranslateJob }>(
      '/gallery/translate-book',
      payload,
    )
    return data.job
  },
  listTranslateJobs: async (): Promise<ComicTranslateJob[]> => {
    const { data } = await extApi.get<{ jobs: ComicTranslateJob[] }>('/gallery/translate-jobs')
    return data.jobs ?? []
  },
}

export interface ComicTranslateConfig {
  use_custom_vision: boolean
  provider: string
  base_url: string
  model: string
  api_key: string
  api_key_configured?: boolean
  target_lang: 'zh-CN' | 'zh-TW' | 'en'
  layout_mode: 'auto' | 'vertical' | 'horizontal'
  style: 'natural' | 'faithful' | 'literary'
  global_model?: string
  global_provider?: string
  global_configured?: boolean
}

export interface ComicTranslateRegion {
  box: [number, number, number, number]
  source_text: string
  translated_text: string
  orientation: string
}

export interface ComicTranslatePageResult {
  ok: boolean
  cached: boolean
  cache_key: string
  translated_path: string
  translated_url: string
  region_count: number
  regions: ComicTranslateRegion[]
  model: string
  elapsed_ms: number
}

export interface ComicTranslateJob {
  id: string
  offline_item_id: string
  title: string
  status: 'running' | 'completed' | 'failed'
  total: number
  completed: number
  translated_regions: number
  result_item_id: string
  error: string
  created_at: string
  updated_at: string
}

export interface OfflineDownloadTask {
  task_id: string
  item_key: string
  source_id: string
  source_name: string
  item_id: string
  title: string
  kind: 'gallery' | 'novel' | 'video' | 'audio'
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
  stage: string
  completed: number
  total: number
  failed?: number
  percent: number
  error: string
  created_at: string
  updated_at: string
  finished_at: string
}

export interface OfflineTaskListResponse {
  tasks: OfflineDownloadTask[]
  running_count: number
  queued_count: number
  active_count: number
  completed_count: number
  failed_count: number
}
