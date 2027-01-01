import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 30000,
  headers: { 'Content-Type': 'application/json' },
})

export interface SemanticStatus {
  sqlite_vec_available: boolean
  markitdown_available: boolean
  ocr_available?: boolean
  indexed_count: number
  embedding_mode: string
  dim: number
  db_path: string
}

export interface SemanticReindexResult {
  sqlite_vec_available: boolean
  embedding_mode: string
  indexed_count: number
  updated_count: number
  deleted_count: number
}

export interface SemanticSearchHit {
  doc_id: string
  source: string
  platform: string
  title: string
  author: string
  url: string
  tags: string[]
  file_path: string
  score: number
  vec_score: number
  keyword_score: number
  snippet: string
}

export interface SemanticSearchResponse {
  query: string
  count: number
  results: SemanticSearchHit[]
}

export interface McpToolInfo {
  name: string
  description: string
  inputSchema?: {
    type?: string
    properties?: Record<string, { type?: string; default?: unknown }>
    required?: string[]
  }
}

export interface McpStatus {
  available: boolean
  engine: string
  protocol_version: string
  server_name: string
  server_version: string
  allow_write?: boolean
  tools: McpToolInfo[]
  tool_names: string[]
  http_endpoint: string
  stdio_command: string[]
  mcpServers: Record<string, { command: string; args: string[] }>
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

function parseFilename(contentDisposition: string, fallback: string): string {
  const match = contentDisposition.match(/filename="?([^";]+)"?/i)
  return match?.[1]?.trim() || fallback
}

export const semanticApi = {
  getStatus: async (): Promise<SemanticStatus> => {
    const { data } = await api.get<SemanticStatus>('/semantic/status')
    return data
  },

  reindex: async (force = false, include_ocr = false): Promise<SemanticReindexResult> => {
    const { data } = await api.post<SemanticReindexResult>('/semantic/reindex', {
      force,
      include_ocr,
    })
    return data
  },

  search: async (params: {
    q: string
    source?: string
    platform?: string
    limit?: number
  }): Promise<SemanticSearchResponse> => {
    const { data } = await api.get<SemanticSearchResponse>('/semantic/search', {
      params: {
        q: params.q,
        source: params.source === 'all' ? '' : (params.source ?? ''),
        platform: params.platform === 'all' ? '' : (params.platform ?? ''),
        limit: params.limit ?? 20,
      },
    })
    return data
  },

  exportMarkdown: async (payload: {
    item_ids?: string[]
    items?: Array<Record<string, unknown>>
    file_path?: string
    include_frontmatter?: boolean
    as_zip?: boolean
  }): Promise<{ blob: Blob; filename: string }> => {
    const res = await api.post<Blob>('/semantic/export-markdown', payload, {
      responseType: 'blob',
    })
    const isZip = Boolean(
      payload.as_zip || (payload.items && payload.items.length > 1) || (payload.item_ids && payload.item_ids.length > 1),
    )
    const fallback = isZip ? 'obsidian_export.zip' : 'material.md'
    const filename = parseFilename(String(res.headers['content-disposition'] || ''), fallback)
    return { blob: res.data, filename }
  },
}

export interface McpCommandResult {
  answer: string
  mode: 'llm' | 'local_intent'
  tool_calls: Array<{ tool: string; arguments: Record<string, unknown>; ok: boolean; error?: string }>
  hits: SemanticSearchHit[]
  raw?: unknown
}

export const mcpApi = {
  getStatus: async (): Promise<McpStatus> => {
    const { data } = await api.get<McpStatus>('/mcp/status')
    return data
  },
  updateSettings: async (payload: { allow_write: boolean }): Promise<{ allow_write: boolean }> => {
    const { data } = await api.put<{ allow_write: boolean }>('/mcp/settings', payload)
    return data
  },
  runCommand: async (prompt: string): Promise<McpCommandResult> => {
    const { data } = await api.post<McpCommandResult>('/mcp/command', { prompt })
    return data
  },
}

export interface EngineSettings {
  browser_engine: 'auto' | 'patchright' | 'camoufox' | 'playwright'
  http_engine: 'auto' | 'curl_cffi' | 'httpx'
  m3u8dl_enabled: boolean
  m3u8dl_path: string
  semantic_embedding_mode: 'auto' | 'local_hash' | 'fastembed' | 'remote'
  semantic_embedding_model: string
  subtitle_refine_mode: 'auto' | 'standard' | 'netflix_3step'
}

export interface EngineCapabilities {
  patchright: boolean
  camoufox: boolean
  curl_cffi: boolean
  n_m3u8dl_re: boolean
  n_m3u8dl_re_path: string | null
  sqlite_vec: boolean
  fastembed: boolean
  rapidocr: boolean
  kokoro_onnx: boolean
  vocal_separator_onnx: boolean
}

export interface EnginesStatusResponse {
  settings: EngineSettings
  capabilities: EngineCapabilities
  active: {
    browser_engine: string
    http_engine: string
    embedding_mode: string
    subtitle_refine_mode?: string
    m3u8dl_enabled: boolean
  }
  ocr_cache: {
    entries: number
    size_bytes: number
    db_path: string
  }
}

export const enginesApi = {
  getStatus: async (): Promise<EnginesStatusResponse> => {
    const { data } = await api.get<EnginesStatusResponse>('/engines/status')
    return data
  },
  updateSettings: async (
    payload: Partial<EngineSettings>,
  ): Promise<{ settings: EngineSettings; active: EnginesStatusResponse['active'] }> => {
    const { data } = await api.put('/engines/settings', payload)
    return data
  },
  resetSettings: async (): Promise<{
    settings: EngineSettings
    active: EnginesStatusResponse['active']
  }> => {
    const { data } = await api.post('/engines/reset')
    return data
  },
  clearOcrCache: async (): Promise<{ cleared: number }> => {
    const { data } = await api.post<{ cleared: number }>('/engines/ocr-cache/clear')
    return data
  },
}

export interface VideoDubVoiceOption {
  id: string
  name: string
}

export interface VideoDubTask {
  id: string
  title: string
  media_path: string
  voice_id: string
  target_lang: string
  status: string
  stage: string
  progress: number
  glossary?: Record<string, string>
  bgm_engine?: string
  bilingual_srt_path?: string
  output_path?: string
  error?: string | null
  created_at?: string
  finished_at?: string | null
}

export interface CreateVideoDubPayload {
  media_path: string
  voice_id: string
  target_lang: string
  keep_bgm?: boolean
  original_volume?: number
  speed?: number
  title?: string
  use_llm_refine?: boolean
  separate_bgm?: boolean
  burn_subtitles?: boolean
  bilingual_subtitles?: boolean
  custom_glossary?: Record<string, string>
}

export const videoDubApi = {
  listVoices: async (): Promise<VideoDubVoiceOption[]> => {
    const { data } = await api.get<{ voices?: VideoDubVoiceOption[] }>('/tts/voices')
    return data.voices ?? []
  },
  createTask: async (payload: CreateVideoDubPayload): Promise<VideoDubTask> => {
    const { data } = await api.post<VideoDubTask>('/tts/video-dub', payload)
    return data
  },
  getTask: async (taskId: string): Promise<VideoDubTask> => {
    const { data } = await api.get<VideoDubTask>(`/tts/video-dub/tasks/${encodeURIComponent(taskId)}`)
    return data
  },
  retryTask: async (taskId: string): Promise<VideoDubTask> => {
    const { data } = await api.post<VideoDubTask>(`/tts/video-dub/tasks/${encodeURIComponent(taskId)}/retry`)
    return data
  },
}
